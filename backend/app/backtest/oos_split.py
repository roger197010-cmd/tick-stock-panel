"""样本外验证（留考卷）切分与分期指标。

整段回测只跑一次，再按切分日把净值曲线和成交拆成训练期 / 空档 / 考卷期。
训练期末尾开的仓可能拿到最长持有天数，所以两段之间空出至少那么多个交易日。
信号与成交仍只使用当时已有数据；分期只改变验收口径。
"""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any, Literal

OosMode = Literal["off", "auto_3m", "auto_30pct", "custom"]
DEFAULT_GAP_TRADING_DAYS = 25


def add_months(day: date, months: int) -> date:
    month_index = day.month - 1 + months
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def resolve_oos_split(
    start: date,
    end: date,
    mode: str | None,
    custom_split: date | None,
    trading_days: list[date] | None = None,
    gap_trading_days: int = DEFAULT_GAP_TRADING_DAYS,
) -> dict[str, Any]:
    """返回切分说明。exam_start 是考卷期第一天（含），train_end 在空档之前。"""
    mode = mode or "off"
    if mode not in {"off", "auto_3m", "auto_30pct", "custom"}:
        mode = "off"
    gap_trading_days = max(0, int(gap_trading_days or 0))
    empty = {
        "enabled": False,
        "mode": mode if mode != "off" else "off",
        "split_date": None,
        "train_start": str(start),
        "train_end": str(end),
        "exam_start": None,
        "exam_end": None,
        "gap_start": None,
        "gap_end": None,
        "gap_trading_days": gap_trading_days,
        "unseen_exam": False,
        "reason": "未留考卷，整段一起验收",
    }
    if mode == "off" or start >= end:
        empty["mode"] = "off"
        return empty

    days = sorted({d for d in (trading_days or []) if start <= d <= end})
    if mode == "custom":
        raw_split = custom_split
        if raw_split is None:
            empty["reason"] = "自定义切分需要填写考卷开始日期"
            return empty
    elif mode == "auto_30pct":
        if len(days) >= 10:
            raw_split = days[max(1, round(len(days) * 0.70))]
        else:
            span = (end - start).days
            raw_split = start + timedelta(days=max(1, round(span * 0.70)))
    else:
        raw_split = add_months(end, -3)

    if raw_split <= start or raw_split > end:
        empty["reason"] = "回测区间太短，留不出独立的考卷期，请拉长区间或关闭留考卷"
        return empty

    if days:
        later = [d for d in days if d >= raw_split]
        if not later:
            empty["reason"] = "切分日附近没有足够的交易日，请调整日期"
            return empty
        exam_start = later[0]
        before_exam = [d for d in days if d < exam_start]
        if len(before_exam) <= gap_trading_days:
            empty["reason"] = (
                f"训练期不够长，留不出 {gap_trading_days} 个交易日的空档，请拉长区间或关闭留考卷"
            )
            return empty
        train_days = before_exam[:-gap_trading_days] if gap_trading_days else before_exam
        gap_days = before_exam[-gap_trading_days:] if gap_trading_days else []
        if not train_days:
            empty["reason"] = "切分日后没有训练期"
            return empty
        train_end = train_days[-1]
        gap_start = gap_days[0] if gap_days else None
        gap_end = gap_days[-1] if gap_days else None
    else:
        exam_start = raw_split
        train_end = exam_start - timedelta(days=gap_trading_days + 1)
        if train_end < start:
            empty["reason"] = "切分日后没有训练期"
            return empty
        gap_start = train_end + timedelta(days=1) if gap_trading_days else None
        gap_end = exam_start - timedelta(days=1) if gap_trading_days else None

    return {
        "enabled": True,
        "mode": mode,
        "split_date": str(exam_start),
        "train_start": str(start),
        "train_end": str(train_end),
        "exam_start": str(exam_start),
        "exam_end": str(end),
        "gap_start": str(gap_start) if gap_start else None,
        "gap_end": str(gap_end) if gap_end else None,
        "gap_trading_days": gap_trading_days,
        "unseen_exam": False,
        "reason": (
            "前面用来调规则，中间空出最长持有天数，最后一段锁死当考卷。"
            "如果已经看过全年结果，这段考卷不能再当成没见过的新考卷。"
        ),
    }


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    text = str(value)[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _curve_slice(curve: list[dict], start: date, end: date) -> list[dict]:
    rows = []
    for point in curve:
        day = _as_date(point.get("date"))
        if day is None or day < start or day > end:
            continue
        rows.append(point)
    return rows


def _rebase_curve(curve: list[dict]) -> list[dict]:
    if not curve:
        return []
    base = float(curve[0].get("value") or 0.0)
    if base <= 0:
        return [dict(point) for point in curve]
    out = []
    for point in curve:
        item = dict(point)
        item["value"] = round(float(point.get("value") or 0.0) / base, 6)
        out.append(item)
    return out


def _max_drawdown(curve: list[dict]) -> float:
    peak = 0.0
    max_dd = 0.0
    for point in curve:
        value = float(point.get("value") or 0.0)
        peak = max(peak, value)
        if peak > 0:
            max_dd = min(max_dd, (value - peak) / peak)
    return max_dd


def _trade_stats(trades: list[dict]) -> dict[str, Any]:
    pnls = [float(t.get("pnl_pct") or 0.0) for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = abs(sum(losses) / len(losses)) if losses else 0.0
    profit_factor = round(avg_win / avg_loss, 2) if avg_loss > 0 else None
    return {
        "n_trades": len(trades),
        "win_rate": round(len(wins) / len(pnls), 4) if pnls else 0.0,
        "profit_factor": profit_factor,
        "avg_pnl": round(sum(pnls) / len(pnls), 4) if pnls else 0.0,
    }


def period_metrics(
    equity_curve: list[dict],
    trades: list[dict],
    start: date,
    end: date,
    *,
    rebase: bool = True,
) -> dict[str, Any]:
    sliced = _curve_slice(equity_curve, start, end)
    curve = _rebase_curve(sliced) if rebase else sliced
    period_trades = []
    for trade in trades:
        entry = _as_date(trade.get("entry_date"))
        if entry is None or entry < start or entry > end:
            continue
        period_trades.append(trade)
    total_return = 0.0
    if len(curve) >= 2:
        first = float(curve[0].get("value") or 0.0)
        last = float(curve[-1].get("value") or 0.0)
        if first > 0:
            total_return = last / first - 1.0
    stats = _trade_stats(period_trades)
    stats.update({
        "total_return": round(total_return, 4),
        "max_drawdown": round(_max_drawdown(curve), 4),
        "n_days": len(curve),
        "start": str(start),
        "end": str(end),
    })
    return stats


def label_trades(
    trades: list[dict],
    split: date | None,
    train_end: date | None = None,
) -> list[dict]:
    labeled = []
    for trade in trades:
        item = dict(trade)
        entry = _as_date(trade.get("entry_date"))
        if split is None or entry is None:
            item["sample_period"] = "full"
            item["sample_period_label"] = "整段"
        elif train_end is not None and entry <= train_end:
            item["sample_period"] = "train"
            item["sample_period_label"] = "训练期"
        elif entry >= split:
            item["sample_period"] = "exam"
            item["sample_period_label"] = "考卷期"
        else:
            item["sample_period"] = "gap"
            item["sample_period_label"] = "空档期"
        labeled.append(item)
    return labeled


def build_oos_report(
    *,
    start: date,
    end: date,
    mode: str | None,
    custom_split: date | None,
    equity_curve: list[dict],
    trades: list[dict],
    full_stats: dict[str, Any],
    gap_trading_days: int = DEFAULT_GAP_TRADING_DAYS,
) -> tuple[dict[str, Any], list[dict]]:
    trading_days = []
    for point in equity_curve:
        day = _as_date(point.get("date"))
        if day is not None:
            trading_days.append(day)
    split_info = resolve_oos_split(
        start, end, mode, custom_split, trading_days or None, gap_trading_days,
    )
    split = _as_date(split_info.get("split_date")) if split_info.get("enabled") else None
    train_end = _as_date(split_info.get("train_end")) if split_info.get("enabled") else None
    labeled = (
        label_trades(trades, split, train_end)
        if split is not None
        else [dict(trade) for trade in trades]
    )
    report: dict[str, Any] = {
        **split_info,
        "full": {
            "total_return": full_stats.get("total_return"),
            "max_drawdown": full_stats.get("max_drawdown"),
            "profit_factor": full_stats.get("profit_factor"),
            "n_trades": full_stats.get("n_trades"),
            "win_rate": full_stats.get("win_rate"),
            "start": str(start),
            "end": str(end),
        },
        "train": None,
        "exam": None,
        "gap": None,
    }
    if split_info.get("enabled") and split is not None and train_end is not None:
        train_start = _as_date(split_info["train_start"]) or start
        report["train"] = period_metrics(equity_curve, labeled, train_start, train_end)
        report["exam"] = period_metrics(equity_curve, labeled, split, end)
        gap_start = _as_date(split_info.get("gap_start"))
        gap_end = _as_date(split_info.get("gap_end"))
        if gap_start and gap_end:
            report["gap"] = {
                "start": str(gap_start),
                "end": str(gap_end),
                "trading_days": split_info.get("gap_trading_days"),
            }
        report["full"] = period_metrics(equity_curve, labeled, start, end, rebase=False)
        if full_stats.get("total_return") is not None:
            report["full"]["total_return"] = full_stats.get("total_return")
        if full_stats.get("max_drawdown") is not None:
            report["full"]["max_drawdown"] = full_stats.get("max_drawdown")
        if full_stats.get("profit_factor") is not None:
            report["full"]["profit_factor"] = full_stats.get("profit_factor")
        if full_stats.get("n_trades") is not None:
            report["full"]["n_trades"] = full_stats.get("n_trades")
        if full_stats.get("win_rate") is not None:
            report["full"]["win_rate"] = full_stats.get("win_rate")
    return report, labeled
