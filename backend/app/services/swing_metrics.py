"""短线波段纯计算：关键位距离、量价、K 线收回、仓位风险。

全部为无 I/O 纯函数，便于单测覆盖十字星过滤、三 K 回退、盘中量能占比等边界。
价格口径与日 K / 实时快照一致（前复权或实时最新价，调用方保证同源）。
"""
from __future__ import annotations

from typing import Any

# 量能相对前 5 日均量
SHRINK_RATIO = 0.7
EXPAND_RATIO = 1.3
DOUBLE_RATIO = 2.0

# 小实体 / 十字星：实体相对昨收 < 1%，或实体 < 0.2 * 振幅
DOJI_BODY_VS_PREV = 0.01
DOJI_BODY_VS_RANGE = 0.2


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    return number


def level_bounds(level: dict | None) -> tuple[float | None, float | None]:
    """关键位 → (下沿, 上沿)。单值时上下沿相同。"""
    if not isinstance(level, dict):
        return None, None
    price = _finite(level.get("price"))
    low = _finite(level.get("low"))
    high = _finite(level.get("high"))
    if low is not None and high is not None:
        if low > high:
            low, high = high, low
        return low, high
    if price is not None:
        return price, price
    if low is not None:
        return low, low
    if high is not None:
        return high, high
    return None, None


def defense_price(level: dict | None) -> float | None:
    """防守线取区间下沿（更保守）。"""
    low, _high = level_bounds(level)
    return low


def near_resistance_price(level: dict | None) -> float | None:
    """近压取区间下沿（先碰到的压力）。"""
    low, _high = level_bounds(level)
    return low


def prev_high_price(level: dict | None) -> float | None:
    """前高取区间上沿。"""
    _low, high = level_bounds(level)
    return high


def format_distance(label: str, price: float | None, level: float | None) -> str | None:
    """距支撑 -2.3% (-0.13) 这种主百分比、括号价差格式。"""
    if price is None or level is None or level == 0:
        return None
    diff = price - level
    pct = diff / level * 100
    sign_pct = f"{pct:+.1f}%"
    sign_diff = f"{diff:+.2f}"
    return f"{label} {sign_pct} ({sign_diff})"


def distance_pair(price: float | None, support: float | None, resistance: float | None) -> dict:
    """同时给出下行距支撑与上行空间，便于对照风险收益。"""
    down = None
    up = None
    if price is not None and support is not None and support != 0:
        down = {
            "pct": (price - support) / support * 100,
            "diff": price - support,
            "text": format_distance("距支撑", price, support),
        }
    if price is not None and resistance is not None and resistance != 0:
        up = {
            "pct": (resistance - price) / price * 100 if price else None,
            "diff": resistance - price,
            "text": format_distance("距近压", price, resistance),
        }
    return {"to_support": down, "to_resistance": up}


def is_small_body(open_: float, close: float, high: float, low: float, prev_close: float | None) -> bool:
    body = abs(close - open_)
    span = max(high - low, 0.0)
    if prev_close and prev_close > 0 and body / prev_close < DOJI_BODY_VS_PREV:
        return True
    return span > 0 and body < DOJI_BODY_VS_RANGE * span


def recovery_label(ratio: float) -> str:
    if ratio < 0.5:
        return "停顿"
    if ratio < 1.0:
        return "提醒"
    return "几乎全被拿回"


def candle_recovery(bars: list[dict], *, sideways: bool = False) -> dict:
    """用前一根有效实体衡量随后收盘收回幅度。

    bars: 按日期升序的日 K，至少含 open/high/low/close。
    sideways=True（启动前横盘）时只给客观数据，不做方向结论。
    """
    empty = {
        "available": False,
        "label": None,
        "ratio": None,
        "note": "日K不足，无法计算收回",
        "used_fallback": False,
        "skipped_doji": False,
        "objective_only": sideways,
    }
    if len(bars) < 2:
        return empty

    def _bar(row: dict) -> tuple[float, float, float, float] | None:
        open_, high, low, close = (
            _finite(row.get("open")),
            _finite(row.get("high")),
            _finite(row.get("low")),
            _finite(row.get("close")),
        )
        if None in (open_, high, low, close):
            return None
        return open_, high, low, close  # type: ignore[return-value]

    last = _bar(bars[-1])
    prev = _bar(bars[-2])
    if last is None or prev is None:
        return empty

    prev_close_for_doji = _finite(bars[-3].get("close")) if len(bars) >= 3 else prev[3]
    used_fallback = False
    skipped_doji = False
    ruler_open, ruler_close = prev[0], prev[3]
    compare_close = last[3]

    if is_small_body(prev[0], prev[3], prev[1], prev[2], prev_close_for_doji):
        skipped_doji = True
        # 三 K 回退：中间是十字星时，用第 3 根收盘对照第 1 根有效实体
        if len(bars) >= 3:
            first = _bar(bars[-3])
            first_prev_close = _finite(bars[-4].get("close")) if len(bars) >= 4 else (first[3] if first else None)
            if first and not is_small_body(first[0], first[3], first[1], first[2], first_prev_close):
                ruler_open, ruler_close = first[0], first[3]
                used_fallback = True
            else:
                return {
                    **empty,
                    "available": True,
                    "label": None if sideways else "前 K 为小实体/十字星，无明显推进可收回",
                    "note": "前 K 为小实体/十字星，无明显推进可收回",
                    "skipped_doji": True,
                }
        else:
            return {
                **empty,
                "available": True,
                "label": None if sideways else "前 K 为小实体/十字星，无明显推进可收回",
                "note": "前 K 为小实体/十字星，无明显推进可收回",
                "skipped_doji": True,
            }

    body = abs(ruler_close - ruler_open)
    if body <= 0:
        return {
            **empty,
            "available": True,
            "note": "前 K 为小实体/十字星，无明显推进可收回",
            "skipped_doji": True,
        }

    # 收回：相对前实体方向，随后收盘吃回了多少
    if ruler_close >= ruler_open:
        recovered = ruler_close - compare_close
    else:
        recovered = compare_close - ruler_close
    ratio = recovered / body
    label = recovery_label(ratio)
    note = f"收回比例 {ratio * 100:.0f}%"
    if used_fallback:
        note += "（中间为小实体，改对照再前一根实体）"
    if sideways:
        return {
            "available": True,
            "label": None,
            "ratio": ratio,
            "note": note + "；启动前横盘，只列数据",
            "used_fallback": used_fallback,
            "skipped_doji": skipped_doji,
            "objective_only": True,
        }
    return {
        "available": True,
        "label": label,
        "ratio": ratio,
        "note": note,
        "used_fallback": used_fallback,
        "skipped_doji": skipped_doji,
        "objective_only": False,
    }


def _volume_state(ratio: float | None) -> str | None:
    if ratio is None:
        return None
    if ratio > DOUBLE_RATIO:
        return "倍量"
    if ratio > EXPAND_RATIO:
        return "放量"
    if ratio < SHRINK_RATIO:
        return "缩量"
    return "平量"


def consecutive_volume_days(bars: list[dict]) -> dict:
    """从最近一根已完成日 K 往前数连续缩量/放量天数（相对各自前 5 日均量）。"""
    if len(bars) < 6:
        return {"kind": None, "days": 0, "text": None}
    kind = None
    days = 0
    for i in range(len(bars) - 1, 4, -1):
        vol = _finite(bars[i].get("volume"))
        window = [_finite(bars[j].get("volume")) for j in range(i - 5, i)]
        if vol is None or any(v is None for v in window):
            break
        avg = sum(window) / 5  # type: ignore[arg-type]
        if avg <= 0:
            break
        ratio = vol / avg
        this = "shrink" if ratio < SHRINK_RATIO else "expand" if ratio > EXPAND_RATIO else None
        if this is None:
            break
        if kind is None:
            kind = this
        if this != kind:
            break
        days += 1
    if not kind or days <= 0:
        return {"kind": None, "days": 0, "text": None}
    text = f"连续{'缩量' if kind == 'shrink' else '放量'}第 {days} 日"
    return {"kind": kind, "days": days, "text": text}


def volume_compare(
    bars: list[dict],
    *,
    session_open: bool,
    current_volume: float | None = None,
) -> dict:
    """量能对照。盘中未收盘时不拿半天量去除以全日 5 日均量。"""
    result: dict[str, Any] = {
        "mode": "intraday_vs_yesterday" if session_open else "vs_5d",
        "ratio_5d": None,
        "state": None,
        "intraday_of_yesterday_pct": None,
        "consecutive": consecutive_volume_days(bars[:-1] if session_open and bars else bars),
        "text": None,
    }
    if session_open:
        yesterday = _finite(bars[-2].get("volume")) if len(bars) >= 2 else None
        today_vol = current_volume if current_volume is not None else (
            _finite(bars[-1].get("volume")) if bars else None
        )
        if yesterday and yesterday > 0 and today_vol is not None:
            pct = today_vol / yesterday * 100
            result["intraday_of_yesterday_pct"] = pct
            result["text"] = f"当前已成交占昨日全天 {pct:.0f}%"
        else:
            result["text"] = "盘中量能对照暂缺昨日成交"
        consec = result["consecutive"]
        if consec.get("text"):
            result["text"] = f"{result['text']} · {consec['text']}"
        return result

    if len(bars) < 6:
        result["text"] = "日K不足 6 根，无法对照 5 日均量"
        return result
    today = _finite(bars[-1].get("volume"))
    window = [_finite(bars[j].get("volume")) for j in range(len(bars) - 6, len(bars) - 1)]
    if today is None or any(v is None for v in window):
        result["text"] = "成交量缺失"
        return result
    avg = sum(window) / 5  # type: ignore[arg-type]
    if avg <= 0:
        result["text"] = "5 日均量无效"
        return result
    ratio = today / avg
    state = _volume_state(ratio)
    result["ratio_5d"] = ratio
    result["state"] = state
    parts = [f"相对5日均量 {ratio:.2f}x"]
    if state:
        parts.append(state)
    consec = consecutive_volume_days(bars)
    result["consecutive"] = consec
    if consec.get("text"):
        parts.append(consec["text"])
    # 客观量价搭配：缩量消化 / 放量承接，仅描述，不给买卖指令
    close = _finite(bars[-1].get("close"))
    prev_close = _finite(bars[-2].get("close"))
    if state == "缩量":
        parts.append("缩量消化")
    elif state in {"放量", "倍量"} and close is not None and prev_close is not None and close >= prev_close:
        parts.append("放量承接")
    result["text"] = " · ".join(parts)
    return result


def planned_risk(
    *,
    entry_low: float | None,
    entry_high: float | None,
    defense: float | None,
    amount: float | None,
    total_capital: float | None,
    target: float | None,
) -> dict:
    """观察池：单笔最大本金风险与盈亏比。未填齐时明确不可计算。"""
    entry = None
    if entry_low is not None and entry_high is not None:
        entry = (entry_low + entry_high) / 2
    elif entry_low is not None:
        entry = entry_low
    elif entry_high is not None:
        entry = entry_high
    out = {
        "entry_ref": entry,
        "risk_amount": None,
        "risk_pct_of_capital": None,
        "reward_risk": None,
        "computable": False,
        "reason": None,
    }
    if entry is None or defense is None or amount is None or amount <= 0:
        out["reason"] = "计划买点、防守底或计划金额不足"
        return out
    if entry <= defense:
        out["reason"] = "计划买点需高于防守底"
        return out
    risk_per_share_pct = (entry - defense) / entry
    risk_amount = amount * risk_per_share_pct
    out["risk_amount"] = risk_amount
    if total_capital and total_capital > 0:
        out["risk_pct_of_capital"] = risk_amount / total_capital * 100
    if target is not None and target > entry:
        out["reward_risk"] = (target - entry) / (entry - defense)
    out["computable"] = True
    return out


def ema_series(closes: list[float], period: int) -> list[float | None]:
    if period <= 0 or not closes:
        return []
    alpha = 2 / (period + 1)
    out: list[float | None] = []
    ema: float | None = None
    for close in closes:
        ema = close if ema is None else alpha * close + (1 - alpha) * ema
        out.append(ema)
    return out


def rsi_series(closes: list[float], period: int = 20) -> list[float | None]:
    out: list[float | None] = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        delta = closes[i] - closes[i - 1]
        if delta >= 0:
            gains += delta
        else:
            losses -= delta
    avg_gain = gains / period
    avg_loss = losses / period
    out[period] = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    for i in range(period + 1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gain = max(delta, 0.0)
        loss = max(-delta, 0.0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        out[i] = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    return out
