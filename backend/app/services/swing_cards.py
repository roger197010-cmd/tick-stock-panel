"""波段关键位卡持久化。

存储: data/user_data/swing_cards.json
升级只增文件、不改 watchlist / lots / secrets。读取时容忍缺字段。
"""
from __future__ import annotations

import json
import logging
import threading
from copy import deepcopy
from pathlib import Path

from app.services.fs_utils import atomic_write_text
from app.services.swing_metrics import (
    defense_price,
    distance_pair,
    format_distance,
    level_bounds,
    near_resistance_price,
    planned_risk,
    prev_high_price,
)

logger = logging.getLogger(__name__)

_LOCK = threading.RLock()
_FILENAME = "swing_cards.json"

GROUPS = ("持仓", "观察")
STAGES = ("启动前横盘", "刚拉起", "回撤消化", "再次上攻")
STATUSES = ("正常守住", "盘中触及或刺破", "收盘跌破待观察", "已确认有效失守")
LEVEL_KEYS = ("swing_low", "support", "strengthen", "resistance", "trail_defense")

EMPTY_STORE = {
    "version": 1,
    "total_capital": None,
    "cards": {},
    "exits": [],
}


def _path(data_dir: Path) -> Path:
    p = data_dir / "user_data" / _FILENAME
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _normalize_level(raw) -> dict | None:
    if raw in (None, "", {}):
        return None
    if isinstance(raw, (int, float)):
        return {"price": float(raw), "low": None, "high": None, "note": ""}
    if not isinstance(raw, dict):
        raise ValueError("关键位格式无效")
    price = raw.get("price")
    low = raw.get("low")
    high = raw.get("high")
    note = str(raw.get("note") or "")[:80]
    out = {
        "price": float(price) if price not in (None, "") else None,
        "low": float(low) if low not in (None, "") else None,
        "high": float(high) if high not in (None, "") else None,
        "note": note,
    }
    lo, hi = level_bounds(out)
    if lo is None and hi is None:
        return None
    if out["low"] is not None and out["high"] is not None and out["low"] > out["high"]:
        raise ValueError("关键位区间下限不能高于上限")
    return out


def normalize_card(card: dict) -> dict:
    symbol = str(card.get("symbol") or "").strip().upper()
    if not symbol:
        raise ValueError("symbol 不能为空")
    group = card.get("group") or "观察"
    if group not in GROUPS:
        raise ValueError("分组只能是 持仓 或 观察")
    stage = card.get("stage") or "启动前横盘"
    if stage not in STAGES:
        raise ValueError("波段位置无效")
    status = card.get("structure_status") or "正常守住"
    if status not in STATUSES:
        raise ValueError("结构状态无效")
    levels = {}
    raw_levels = card.get("levels") or {}
    for key in LEVEL_KEYS:
        levels[key] = _normalize_level(raw_levels.get(key) if isinstance(raw_levels, dict) else None)
    days = card.get("close_below_days") or 0
    try:
        days = max(0, int(days))
    except (TypeError, ValueError):
        days = 0
    watch = card.get("watch_plan") if isinstance(card.get("watch_plan"), dict) else {}
    return {
        "symbol": symbol,
        "group": group,
        "stage": stage,
        "levels": levels,
        "structure_status": status,
        "close_below_days": days,
        "memo": str(card.get("memo") or "")[:120],
        "watch_plan": {
            "entry_condition": str(watch.get("entry_condition") or "")[:120],
            "entry_low": _maybe_float(watch.get("entry_low")),
            "entry_high": _maybe_float(watch.get("entry_high")),
            "defense": _maybe_float(watch.get("defense")),
            "amount": _maybe_float(watch.get("amount")),
        },
        "updated_at": card.get("updated_at"),
    }


def _maybe_float(value):
    if value in (None, ""):
        return None
    return float(value)


def load_store(data_dir: Path) -> dict:
    path = _path(data_dir)
    if not path.exists():
        return deepcopy(EMPTY_STORE)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("swing_cards.json 损坏，按空存储处理")
        return deepcopy(EMPTY_STORE)
    if not isinstance(raw, dict):
        return deepcopy(EMPTY_STORE)
    cards = {}
    for symbol, card in (raw.get("cards") or {}).items():
        try:
            cards[str(symbol).upper()] = normalize_card({**card, "symbol": symbol})
        except (TypeError, ValueError):
            logger.warning("跳过无效波段卡 %s", symbol)
    exits = raw.get("exits") if isinstance(raw.get("exits"), list) else []
    capital = raw.get("total_capital")
    try:
        capital = float(capital) if capital not in (None, "") else None
    except (TypeError, ValueError):
        capital = None
    return {"version": 1, "total_capital": capital, "cards": cards, "exits": exits}


def save_store(data_dir: Path, store: dict) -> None:
    payload = {
        "version": 1,
        "total_capital": store.get("total_capital"),
        "cards": store.get("cards") or {},
        "exits": store.get("exits") or [],
    }
    atomic_write_text(_path(data_dir), json.dumps(payload, ensure_ascii=False, indent=2))


def upsert_card(data_dir: Path, card: dict) -> dict:
    normalized = normalize_card(card)
    with _LOCK:
        store = load_store(data_dir)
        store["cards"][normalized["symbol"]] = normalized
        save_store(data_dir, store)
        return normalized


def delete_card(data_dir: Path, symbol: str) -> bool:
    symbol = symbol.strip().upper()
    with _LOCK:
        store = load_store(data_dir)
        existed = store["cards"].pop(symbol, None) is not None
        if existed:
            save_store(data_dir, store)
        return existed


def set_total_capital(data_dir: Path, total_capital: float | None) -> dict:
    with _LOCK:
        store = load_store(data_dir)
        store["total_capital"] = float(total_capital) if total_capital not in (None, "") else None
        save_store(data_dir, store)
        return store


def holding_symbols(data_dir: Path) -> list[str]:
    store = load_store(data_dir)
    return [s for s, c in store["cards"].items() if c.get("group") == "持仓"]


def watch_symbols(data_dir: Path) -> list[str]:
    store = load_store(data_dir)
    return [s for s, c in store["cards"].items() if c.get("group") == "观察"]


def ordered_realtime_symbols(data_dir: Path, watchlist_symbols: list[str]) -> list[str]:
    """持仓置顶，其余按自选原顺序，供 Free 档 5 标的配额。"""
    holdings = []
    seen = set()
    cards = load_store(data_dir)["cards"]
    for symbol in watchlist_symbols:
        card = cards.get(symbol)
        if card and card.get("group") == "持仓" and symbol not in seen:
            holdings.append(symbol)
            seen.add(symbol)
    # 持仓卡可能尚未加入自选，仍优先占用实时配额
    for symbol, card in cards.items():
        if card.get("group") == "持仓" and symbol not in seen:
            holdings.append(symbol)
            seen.add(symbol)
    rest = [s for s in watchlist_symbols if s not in seen]
    return holdings + rest


def attach_distances(card: dict, price: float | None) -> dict:
    levels = card.get("levels") or {}
    support = defense_price(levels.get("trail_defense")) or defense_price(levels.get("support"))
    near = near_resistance_price(levels.get("resistance"))
    prev_high = prev_high_price(levels.get("resistance"))
    pair = distance_pair(price, support, near)
    prev = None
    if price is not None and prev_high is not None:
        prev = {
            "pct": (prev_high - price) / price * 100 if price else None,
            "diff": prev_high - price,
            "text": format_distance("距前高", price, prev_high),
        }
    return {
        **pair,
        "to_prev_high": prev,
        "support_price": support,
        "near_resistance": near,
        "prev_high": prev_high,
    }


def attach_watch_risk(card: dict, total_capital: float | None) -> dict:
    plan = card.get("watch_plan") or {}
    levels = card.get("levels") or {}
    defense = plan.get("defense")
    if defense is None:
        defense = defense_price(levels.get("support"))
    target = near_resistance_price(levels.get("resistance"))
    return planned_risk(
        entry_low=plan.get("entry_low"),
        entry_high=plan.get("entry_high"),
        defense=defense,
        amount=plan.get("amount"),
        total_capital=total_capital,
        target=target,
    )


def append_exit(data_dir: Path, record: dict) -> dict:
    item = {
        "symbol": str(record.get("symbol") or "").strip().upper(),
        "closed_at": str(record.get("closed_at") or ""),
        "pnl_amount": float(record.get("pnl_amount") or 0),
        "pnl_pct": float(record["pnl_pct"]) if record.get("pnl_pct") not in (None, "") else None,
        "reason": str(record.get("reason") or "")[:80],
        "note": str(record.get("note") or "")[:120],
    }
    if not item["symbol"]:
        raise ValueError("symbol 不能为空")
    with _LOCK:
        store = load_store(data_dir)
        store["exits"] = [item, *(store.get("exits") or [])][:200]
        save_store(data_dir, store)
        return item


def bleed_summary(exits: list[dict], *, lookback: int = 20) -> dict:
    recent = list(exits or [])[:lookback]
    losses = [e for e in recent if float(e.get("pnl_amount") or 0) < 0]
    small = [e for e in losses if abs(float(e.get("pnl_amount") or 0)) > 0]
    cumulative = sum(float(e.get("pnl_amount") or 0) for e in small)
    return {
        "recent_count": len(recent),
        "stop_out_count": len(small),
        "cumulative_small_loss": cumulative,
        "items": recent,
    }
