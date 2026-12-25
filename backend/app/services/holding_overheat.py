"""Holding overheat alert. Alert only — never force an exit."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

OVERHEAT_PROFIT_PCT = 8.0
MA20_DEVIATION = 0.08
CONSECUTIVE_BULL_BARS = 2
TURNOVER_SPIKE = 2.5
LONG_UPPER_SHADOW = 0.5
STALL_BODY_PCT = 0.01
OVERHEAT_MESSAGE = "进入过热加速段：分批止盈或将移动止损回撤收紧至 3%"


def _f(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:
        return None
    return number


def _bullish(bar: dict) -> bool:
    open_ = _f(bar.get("open"))
    close = _f(bar.get("close"))
    if open_ is None or close is None or open_ <= 0:
        return False
    return close > open_ and (close - open_) / open_ >= 0.02


def _ma20(bars: Sequence[dict]) -> float | None:
    closes = [_f(b.get("close")) for b in bars]
    closes = [c for c in closes if c is not None]
    if len(closes) < 20:
        last = bars[-1] if bars else {}
        return _f(last.get("ma20"))
    window = closes[-20:]
    return sum(window) / 20.0


def _avg_turnover_excluding_today(bars: Sequence[dict]) -> float | None:
    values = [_f(b.get("turnover_rate")) for b in bars[:-1]]
    values = [v for v in values if v is not None]
    if len(values) < 5:
        return None
    window = values[-20:]
    return sum(window) / len(window)


def consecutive_bull_high_deviation(bars: Sequence[dict]) -> bool:
    if len(bars) < CONSECUTIVE_BULL_BARS:
        return False
    recent = list(bars)[-CONSECUTIVE_BULL_BARS:]
    if not all(_bullish(bar) for bar in recent):
        return False
    ma20 = _ma20(bars)
    close = _f(bars[-1].get("close"))
    if ma20 is None or close is None or ma20 <= 0:
        return False
    return (close / ma20 - 1.0) >= MA20_DEVIATION


def turnover_stall_or_upper_shadow(bars: Sequence[dict]) -> bool:
    if not bars:
        return False
    today = bars[-1]
    avg = _avg_turnover_excluding_today(bars)
    turnover = _f(today.get("turnover_rate"))
    if avg is None or turnover is None or avg <= 0:
        return False
    if turnover < TURNOVER_SPIKE * avg:
        return False
    open_ = _f(today.get("open"))
    high = _f(today.get("high"))
    low = _f(today.get("low"))
    close = _f(today.get("close"))
    if None in (open_, high, low, close) or high <= low:
        return False
    body = abs(close - open_) / open_ if open_ else 0.0
    stall = body <= STALL_BODY_PCT or close <= open_
    upper = (high - max(open_, close)) / (high - low)
    long_upper = upper >= LONG_UPPER_SHADOW
    return stall or long_upper


def evaluate_holding_overheat(
    *,
    unrealized_pct: float | None,
    bars: Sequence[dict],
) -> dict[str, Any]:
    result = {
        "triggered": False,
        "auto_exit": False,
        "reason": None,
        "message": None,
    }
    if unrealized_pct is None or unrealized_pct < OVERHEAT_PROFIT_PCT:
        return result
    reason = None
    if consecutive_bull_high_deviation(bars):
        reason = "consecutive_bull_deviation"
    elif turnover_stall_or_upper_shadow(bars):
        reason = "turnover_stall_or_shadow"
    if reason is None:
        return result
    result.update({
        "triggered": True,
        "auto_exit": False,
        "reason": reason,
        "message": OVERHEAT_MESSAGE,
    })
    return result
