"""波段两档提醒：盘中只陈述事实，收盘才改结构状态。

绝不按固定天数自动判定有效失守；绝不输出止损/卖出指令。
盘中判定只用现价 + 当日最高/最低，不依赖分钟 K。
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from pathlib import Path

from app.market_time import cn_now
from app.services.swing_cards import load_store, save_store
from app.services.swing_metrics import (
    defense_price,
    level_bounds,
    near_resistance_price,
    prev_high_price,
)

logger = logging.getLogger(__name__)

_LOCK = threading.RLock()
# (symbol, event_key, trade_date) → last fire monotonic；同一交易日同类盘中事件只报一次
_FIRED: dict[tuple[str, str, str], float] = {}


def _today() -> str:
    return cn_now().date().isoformat()


def _session_closed(now: datetime | None = None) -> bool:
    now = now or cn_now()
    t = now.time()
    # 15:00 及以后视为收盘档；周末也走收盘口径（用最近日 K）
    if now.weekday() >= 5:
        return True
    return t.hour > 15 or (t.hour == 15 and t.minute >= 0)


def _px(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:
        return None
    return number


def _support_of(card: dict) -> float | None:
    levels = card.get("levels") or {}
    return defense_price(levels.get("trail_defense")) or defense_price(levels.get("support"))


def _touch(low: float | None, high: float | None, level_low: float | None, level_high: float | None) -> bool:
    if None in (low, high, level_low, level_high):
        return False
    return low <= level_high and high >= level_low


def evaluate_intraday(card: dict, quote: dict) -> list[dict]:
    """盘中档：触及/刺破/收回/碰到转强或压力。只陈述事实。"""
    if card.get("group") != "持仓":
        return _watch_zone_notice(card, quote)
    support = _support_of(card)
    last = _px(quote.get("close") if quote.get("close") is not None else quote.get("last_price"))
    low = _px(quote.get("low"))
    high = _px(quote.get("high"))
    events = []
    symbol = card["symbol"]
    if support is not None and low is not None and last is not None:
        if low < support:
            if last >= support:
                events.append(_event(
                    symbol, "pierce_recover",
                    f"盘中最低 {low:.2f} 刺破支撑 {support:.2f}，现价已回到线上，收盘未定",
                    "info",
                ))
            else:
                events.append(_event(
                    symbol, "pierce",
                    f"盘中最低 {low:.2f} 刺破支撑 {support:.2f}，现价 {last:.2f}，收盘未定",
                    "warn",
                ))
        elif low <= support:
            events.append(_event(
                symbol, "touch_support",
                f"盘中最低 {low:.2f} 触及支撑 {support:.2f}，收盘未定",
                "info",
            ))
    levels = card.get("levels") or {}
    strengthen = level_bounds(levels.get("strengthen"))
    if high is not None and _touch(low, high, strengthen[0], strengthen[1]):
        events.append(_event(
            symbol, "touch_strengthen",
            f"盘中触及短期转强位 {strengthen[0]:.2f}" + (f"–{strengthen[1]:.2f}" if strengthen[1] != strengthen[0] else ""),
            "info",
        ))
    near = near_resistance_price(levels.get("resistance"))
    prev_high = prev_high_price(levels.get("resistance"))
    if high is not None and near is not None and high >= near:
        events.append(_event(
            symbol, "touch_resistance",
            f"盘中触及上方压力 {near:.2f}（附近压力不是波段终点）",
            "info",
        ))
    elif high is not None and prev_high is not None and high >= prev_high:
        events.append(_event(
            symbol, "touch_prev_high",
            f"盘中触及前高 {prev_high:.2f}（附近压力不是波段终点）",
            "info",
        ))
    return events


def _watch_zone_notice(card: dict, quote: dict) -> list[dict]:
    plan = card.get("watch_plan") or {}
    last = _px(quote.get("close") if quote.get("close") is not None else quote.get("last_price"))
    low = plan.get("entry_low")
    high = plan.get("entry_high")
    if last is None:
        return []
    lo = _px(low)
    hi = _px(high)
    if lo is None and hi is None:
        return []
    if lo is None:
        lo = hi
    if hi is None:
        hi = lo
    if lo > hi:
        lo, hi = hi, lo
    if lo <= last <= hi:
        return [_event(
            card["symbol"], "watch_zone",
            f"进入观察买点区 {lo:.2f}–{hi:.2f}，现价 {last:.2f}。按计划区间执行，不追涨。",
            "info",
        )]
    return []


def apply_close(card: dict, close: float, *, pierced_intraday: bool = False) -> tuple[dict, dict | None]:
    """收盘档状态机。不按天数自动确认失守。"""
    support = _support_of(card)
    updated = dict(card)
    if support is None:
        return updated, None
    status = card.get("structure_status") or "正常守住"
    days = int(card.get("close_below_days") or 0)
    symbol = card["symbol"]

    if status == "已确认有效失守":
        # 已由用户确认，收盘只维持状态，不再自动改回
        return updated, None

    if close >= support:
        recovered = status == "收盘跌破待观察" or days > 0
        updated["structure_status"] = "正常守住"
        updated["close_below_days"] = 0
        if recovered:
            return updated, _event(
                symbol, "close_recovered",
                f"收盘已收回支撑上方（收盘 {close:.2f} ≥ 支撑 {support:.2f}）。可点「恢复正常守住」确认。",
                "info",
                extra={"action": "restore_holding"},
            )
        if pierced_intraday:
            return updated, _event(
                symbol, "close_hold_after_pierce",
                f"盘中刺破已收回，按噪音看。收盘 {close:.2f} 仍在支撑 {support:.2f} 上方。",
                "info",
            )
        return updated, None

    # 收盘跌破
    days = days + 1 if status == "收盘跌破待观察" else 1
    updated["structure_status"] = "收盘跌破待观察"
    updated["close_below_days"] = days
    if days <= 1:
        msg = f"收盘跌破，待观察能否收回（收盘 {close:.2f} < 支撑 {support:.2f}）"
    else:
        msg = f"已连续第 {days} 日收在支撑下方，仍未收回，请确认是否判为有效失守"
    return updated, _event(
        symbol, "close_below",
        msg,
        "warn",
        extra={"action": "confirm_or_watch", "close_below_days": days},
    )


def confirm_breakdown(card: dict) -> tuple[dict, dict]:
    updated = dict(card)
    updated["structure_status"] = "已确认有效失守"
    event = _event(
        card["symbol"], "confirmed_breakdown",
        "本金风控警示：支撑已确认有效失守。请优先保住本金、控制回撤。系统不会自动下单。",
        "critical",
        extra={"action": "capital_warning"},
    )
    return updated, event


def restore_holding(card: dict) -> dict:
    updated = dict(card)
    updated["structure_status"] = "正常守住"
    updated["close_below_days"] = 0
    return updated


def mark_intraday_pierce(card: dict) -> dict:
    if card.get("structure_status") in {"收盘跌破待观察", "已确认有效失守"}:
        return card
    updated = dict(card)
    updated["structure_status"] = "盘中触及或刺破"
    return updated


def _event(symbol: str, kind: str, message: str, severity: str, extra: dict | None = None) -> dict:
    payload = {
        "ts": int(time.time() * 1000),
        "rule_id": f"swing_{symbol}_{kind}",
        "rule_name": "波段关键位",
        "source": "swing",
        "type": "swing",
        "symbol": symbol,
        "message": message,
        "severity": severity,
        "swing_kind": kind,
    }
    if extra:
        payload.update(extra)
    return payload


def _dedupe(event: dict) -> bool:
    key = (event["symbol"], event.get("swing_kind") or "", _today())
    now = time.monotonic()
    last = _FIRED.get(key)
    if last is not None and now - last < 6 * 3600:
        return False
    _FIRED[key] = now
    return True


def evaluate_store(
    data_dir: Path,
    quotes: dict[str, dict],
    *,
    closed: bool | None = None,
    lots: dict[str, dict] | None = None,
    bars_by_symbol: dict[str, list[dict]] | None = None,
) -> list[dict]:
    """对全部持仓/观察卡评估并写回结构状态。quotes: symbol → {close,high,low,volume}。"""
    closed = _session_closed() if closed is None else closed
    alerts: list[dict] = []
    with _LOCK:
        store = load_store(data_dir)
        changed = False
        for symbol, card in list(store["cards"].items()):
            quote = quotes.get(symbol) or {}
            last = _px(quote.get("close") if quote.get("close") is not None else quote.get("last_price"))
            low = _px(quote.get("low"))
            support = _support_of(card)
            pierced = bool(support is not None and low is not None and low < support)
            if card.get("group") == "持仓":
                overheat = _holding_overheat_event(symbol, last, lots, bars_by_symbol, quote)
                if overheat and _dedupe(overheat):
                    alerts.append(overheat)
            if not closed:
                if pierced and card.get("group") == "持仓":
                    new_card = mark_intraday_pierce(card)
                    if new_card is not card:
                        store["cards"][symbol] = new_card
                        card = new_card
                        changed = True
                for event in evaluate_intraday(card, quote):
                    if _dedupe(event):
                        alerts.append(event)
                continue
            if card.get("group") != "持仓" or last is None:
                continue
            new_card, event = apply_close(card, last, pierced_intraday=pierced)
            if new_card != card:
                store["cards"][symbol] = new_card
                changed = True
            if event and _dedupe(event):
                alerts.append(event)
        if changed:
            save_store(data_dir, store)
    return alerts


def _holding_overheat_event(symbol, last, lots, bars_by_symbol, quote) -> dict | None:
    from app.services.holding_overheat import evaluate_holding_overheat

    lot = (lots or {}).get(symbol) or {}
    cost = _px(lot.get("cost_price"))
    if cost is None or cost <= 0 or last is None:
        return None
    unrealized = (last - cost) / cost * 100.0
    bars = list((bars_by_symbol or {}).get(symbol) or [])
    if not bars:
        bars = [quote]
    verdict = evaluate_holding_overheat(unrealized_pct=unrealized, bars=bars)
    if not verdict["triggered"]:
        return None
    return _event(symbol, "overheat", verdict["message"], "warn", extra={"auto_exit": False})
