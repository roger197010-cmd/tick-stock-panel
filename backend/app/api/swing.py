"""波段关键位卡 API。薄层：校验后交给 swing_cards / swing_alerts。"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.market_time import cn_today, in_continuous_session
from app.services import swing_alerts, swing_cards, watchlist
from app.services.swing_metrics import candle_recovery, ema_series, rsi_series, volume_compare
from app.strategy import lots as lots_domain

router = APIRouter(prefix="/api/swing", tags=["swing"])


def _data_dir(request: Request) -> Path:
    return request.app.state.repo.store.data_dir


class LevelModel(BaseModel):
    price: float | None = None
    low: float | None = None
    high: float | None = None
    note: str = ""


class WatchPlanModel(BaseModel):
    entry_condition: str = ""
    entry_low: float | None = None
    entry_high: float | None = None
    defense: float | None = None
    amount: float | None = None


class CardModel(BaseModel):
    symbol: str
    group: str = "观察"
    stage: str = "启动前横盘"
    levels: dict[str, LevelModel | None] = Field(default_factory=dict)
    structure_status: str = "正常守住"
    close_below_days: int = 0
    memo: str = ""
    watch_plan: WatchPlanModel = Field(default_factory=WatchPlanModel)


class CapitalModel(BaseModel):
    total_capital: float | None = None


class ExitModel(BaseModel):
    symbol: str
    closed_at: str = ""
    pnl_amount: float = 0
    pnl_pct: float | None = None
    reason: str = ""
    note: str = ""


def _quote_map(request: Request) -> dict[str, dict]:
    repo = request.app.state.repo
    quotes: dict[str, dict] = {}
    try:
        df, _ = repo.get_enriched_latest(refresh=False)
        if df is not None and not df.is_empty():
            for row in df.select([c for c in ("symbol", "close", "high", "low", "volume", "open") if c in df.columns]).to_dicts():
                quotes[row["symbol"]] = row
    except Exception:  # noqa: BLE001 -- 行情缓存缺失时仍返回卡片本身
        pass
    qs = getattr(request.app.state, "quote_service", None)
    if qs is not None:
        try:
            live, _ = qs.get_enriched_today()
            if live is not None and not live.is_empty():
                for row in live.select([c for c in ("symbol", "close", "high", "low", "volume", "open") if c in live.columns]).to_dicts():
                    quotes[row["symbol"]] = {**quotes.get(row["symbol"], {}), **row}
        except Exception:  # noqa: BLE001
            pass
    return quotes


def _daily_bars(request: Request, symbol: str, days: int = 30) -> list[dict]:
    repo = request.app.state.repo
    end = cn_today()
    start = end - timedelta(days=days * 2)
    try:
        asset = repo.resolve_asset_type(symbol)
        df = repo.get_daily_asset(asset, symbol, start, end)
    except Exception:  # noqa: BLE001
        return []
    if df is None or df.is_empty():
        return []
    return df.sort("date").to_dicts()[-days:]


def _lots_by_symbol(data_dir: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for lot in lots_domain.load_all(data_dir):
        symbol = lot.get("symbol")
        if not symbol:
            continue
        prev = out.get(symbol)
        if prev is None:
            out[symbol] = {
                "qty": float(lot.get("qty") or 0),
                "cost_price": float(lot.get("cost_price") or 0),
            }
        else:
            qty = prev["qty"] + float(lot.get("qty") or 0)
            cost = prev["cost_price"]
            add_qty = float(lot.get("qty") or 0)
            add_cost = float(lot.get("cost_price") or 0)
            if qty > 0:
                cost = (prev["cost_price"] * prev["qty"] + add_cost * add_qty) / qty
            out[symbol] = {"qty": qty, "cost_price": cost}
    return out


def _snapshot_card(request: Request, card: dict, quotes: dict, lots: dict, capital) -> dict:
    symbol = card["symbol"]
    quote = quotes.get(symbol) or {}
    price = quote.get("close")
    bars = _daily_bars(request, symbol)
    session_open = in_continuous_session()
    vol = volume_compare(
        bars,
        session_open=session_open,
        current_volume=quote.get("volume"),
    )
    recovery = candle_recovery(bars, sideways=card.get("stage") == "启动前横盘")
    closes = [float(b["close"]) for b in bars if b.get("close") is not None]
    rsi = rsi_series(closes, 20)
    ema = ema_series(closes, 13)
    lot = lots.get(symbol)
    pnl = None
    if lot and lot.get("cost_price") and price:
        cost = lot["cost_price"]
        pnl = {
            "cost_price": cost,
            "qty": lot.get("qty"),
            "unrealized_pct": (float(price) - cost) / cost * 100,
            "unrealized_amount": (float(price) - cost) * float(lot.get("qty") or 0),
        }
    payload = {
        **card,
        "quote": {
            "price": price,
            "high": quote.get("high"),
            "low": quote.get("low"),
            "change_pct": quote.get("change_pct"),
            "volume": quote.get("volume"),
        },
        "distances": swing_cards.attach_distances(card, float(price) if price is not None else None),
        "volume": vol,
        "recovery": recovery,
        "aux": {
            "rsi20": rsi[-1] if rsi else None,
            "expma13": ema[-1] if ema else None,
            "note": "仅作旁证",
        },
        "cost": pnl,  # 只读展示，不参与结构判定
    }
    if card.get("group") == "持仓" and pnl and pnl.get("unrealized_pct") is not None:
        from app.services.holding_overheat import evaluate_holding_overheat
        overheat = evaluate_holding_overheat(
            unrealized_pct=float(pnl["unrealized_pct"]),
            bars=bars,
        )
        payload["overheat"] = overheat
    if card.get("group") == "观察":
        payload["watch_risk"] = swing_cards.attach_watch_risk(card, capital)
        plan = card.get("watch_plan") or {}
        lo, hi, last = plan.get("entry_low"), plan.get("entry_high"), price
        in_zone = False
        if last is not None and (lo is not None or hi is not None):
            a = lo if lo is not None else hi
            b = hi if hi is not None else lo
            if a > b:
                a, b = b, a
            in_zone = a <= float(last) <= b
        payload["in_entry_zone"] = in_zone
    return payload


@router.get("/cards")
def list_cards(request: Request):
    data_dir = _data_dir(request)
    quotes = _quote_map(request)
    try:
        lots = _lots_by_symbol(data_dir)
        bars_by_symbol = {
            symbol: _daily_bars(request, symbol)
            for symbol, card in swing_cards.load_store(data_dir).get("cards", {}).items()
            if card.get("group") == "持仓"
        }
        swing_alerts.evaluate_store(data_dir, quotes, lots=lots, bars_by_symbol=bars_by_symbol)
    except Exception as exc:  # noqa: BLE001 -- 评估失败不影响卡片读取
        import logging
        logging.getLogger(__name__).warning("波段卡列表评估失败: %s", exc)
    store = swing_cards.load_store(data_dir)
    lots = _lots_by_symbol(data_dir)
    cards = [
        _snapshot_card(request, card, quotes, lots, store.get("total_capital"))
        for card in store["cards"].values()
    ]
    holdings = [c for c in cards if c.get("group") == "持仓"]
    watches = [c for c in cards if c.get("group") == "观察"]
    return {
        "total_capital": store.get("total_capital"),
        "holdings": holdings,
        "watchlist": watches,
        "cards": cards,
        "bleed": swing_cards.bleed_summary(store.get("exits") or []),
        "realtime_order": swing_cards.ordered_realtime_symbols(
            data_dir,
            [r["symbol"] for r in watchlist.list_symbols()],
        ),
    }


@router.get("/cards/{symbol}")
def get_card(symbol: str, request: Request):
    data_dir = _data_dir(request)
    store = swing_cards.load_store(data_dir)
    card = store["cards"].get(symbol.strip().upper())
    if not card:
        raise HTTPException(404, "尚未建立波段关键位卡")
    quotes = _quote_map(request)
    lots = _lots_by_symbol(data_dir)
    return _snapshot_card(request, card, quotes, lots, store.get("total_capital"))


@router.put("/cards/{symbol}")
def save_card(symbol: str, body: CardModel, request: Request):
    payload = body.model_dump()
    payload["symbol"] = symbol
    payload["levels"] = payload.get("levels") or {}
    try:
        card = swing_cards.upsert_card(_data_dir(request), payload)
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "card": card}


@router.delete("/cards/{symbol}")
def remove_card(symbol: str, request: Request):
    return {"ok": swing_cards.delete_card(_data_dir(request), symbol)}


@router.put("/capital")
def save_capital(body: CapitalModel, request: Request):
    store = swing_cards.set_total_capital(_data_dir(request), body.total_capital)
    return {"ok": True, "total_capital": store.get("total_capital")}


@router.post("/cards/{symbol}/confirm-breakdown")
def confirm_breakdown(symbol: str, request: Request):
    data_dir = _data_dir(request)
    store = swing_cards.load_store(data_dir)
    card = store["cards"].get(symbol.strip().upper())
    if not card:
        raise HTTPException(404, "尚未建立波段关键位卡")
    updated, event = swing_alerts.confirm_breakdown(card)
    swing_cards.upsert_card(data_dir, updated)
    return {"ok": True, "card": updated, "alert": event}


@router.post("/cards/{symbol}/continue-watch")
def continue_watch(symbol: str, request: Request):
    data_dir = _data_dir(request)
    store = swing_cards.load_store(data_dir)
    card = store["cards"].get(symbol.strip().upper())
    if not card:
        raise HTTPException(404, "尚未建立波段关键位卡")
    # 继续观察：保持「收盘跌破待观察」，不自动确认失守
    return {"ok": True, "card": card}


@router.post("/cards/{symbol}/restore-holding")
def restore_holding(symbol: str, request: Request):
    data_dir = _data_dir(request)
    store = swing_cards.load_store(data_dir)
    card = store["cards"].get(symbol.strip().upper())
    if not card:
        raise HTTPException(404, "尚未建立波段关键位卡")
    updated = swing_alerts.restore_holding(card)
    swing_cards.upsert_card(data_dir, updated)
    return {"ok": True, "card": updated}


@router.post("/exits")
def add_exit(body: ExitModel, request: Request):
    try:
        item = swing_cards.append_exit(_data_dir(request), body.model_dump())
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    store = swing_cards.load_store(_data_dir(request))
    return {"ok": True, "exit": item, "bleed": swing_cards.bleed_summary(store.get("exits") or [])}


@router.get("/review-context")
def review_context(request: Request):
    from app.services.swing_review import SWING_REVIEW_PROMPT, build_swing_review_context

    data_dir = _data_dir(request)
    return {
        "prompt": SWING_REVIEW_PROMPT,
        "context": build_swing_review_context(request.app.state.repo, data_dir),
    }
