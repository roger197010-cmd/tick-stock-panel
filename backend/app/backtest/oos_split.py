"""样本外验证（留考卷）切分与分期指标。

整段回测只跑一次，再按切分日把净值曲线和成交拆成训练期 / 考卷期。
信号与成交仍只使用当时已有数据；分期只改变验收口径，不把未来行情送回训练期。
"""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any, Literal

OosMode = Literal["off", "auto_3m", "custom"]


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
) -> dict[str, Any]:
    """返回切分说明。split_date 是考卷期第一天（含）。"""
    mode = mode or "off"
    if mode not in {"off", "auto_3m", "custom"}:
        mode = "off"
    if mode == "off" or start >= end:
        return {
            "enabled": False,
            "mode": "off",
            "split_date": None,
            "train_start": str(start),
            "train_end": str(end),
            "exam_start": None,
            "exam_end": None,
            "reason": "未留考卷，整段一起验收",
        }

    if mode == "custom":
        raw_split = custom_split
        if raw_split is None:
            return {
                "enabled": False,
                "mode": "custom",
                "split_date": None,
                "reason": "自定义切分需要填写考卷开始日期",
            }
    else:
        raw_split = add_months(end, -3)

    if raw_split <= start or raw_split > end:
        return {
            "enabled": False,
            "mode": mode,
            "split_date": None,
            "reason": "回测区间太短，留不出独立的考卷期，请拉长区间或关闭留考卷",
        }

    split = raw_split
    if trading_days:
        later = [d for d in trading_days if d >= raw_split and start < d <= end]
        earlier = [d for d in trading_days if start <= d < raw_split]
        if not later or not earlier:
            return {
                "enabled": False,
                "mode": mode,
                "split_date": None,
                "reason": "切分日附近没有足够的交易日，请调整日期",
            }
        split = later[0]
        train_end = earlier[-1]
    else:
        train_end = split - timedelta(days=1)
        if train_end < start:
            return {
                "enabled": False,
                "mode": mode,
                "split_date": None,
                "reason": "切分日后没有训练期",
            }

    return {
        "enabled": True,
        "mode": mode,
        "split_date": str(split),
        "train_start": str(start),
        "train_end": str(train_end),
        "exam_start": str(split),
        "exam_end": str(end),
        "reason": "前面用来调规则，最后一段锁死当考卷，不再回头改参数",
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
    elif len(curve) == 1:
        total_return = 0.0
    stats = _trade_stats(period_trades)
    stats.update({
        "total_return": round(total_return, 4),
        "max_drawdown": round(_max_drawdown(curve), 4),
        "n_days": len(curve),
        "start": str(start),
        "end": str(end),
    })
    return stats


def label_trades(trades: list[dict], split: date | None) -> list[dict]:
    labeled = []
    for trade in trades:
        item = dict(trade)
        entry = _as_date(trade.get("entry_date"))
        if split is None or entry is None:
            item["sample_period"] = "full"
            item["sample_period_label"] = "整段"
        elif entry < split:
            item["sample_period"] = "train"
            item["sample_period_label"] = "训练期"
        else:
            item["sample_period"] = "exam"
            item["sample_period_label"] = "考卷期"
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
) -> tuple[dict[str, Any], list[dict]]:
    trading_days = []
    for point in equity_curve:
        day = _as_date(point.get("date"))
        if day is not None:
            trading_days.append(day)
    split_info = resolve_oos_split(start, end, mode, custom_split, trading_days or None)
    split = _as_date(split_info.get("split_date")) if split_info.get("enabled") else None
    # 未开启留考卷时不改成交记录，旧结果对比和已保存字段保持原样。
    labeled = label_trades(trades, split) if split is not None else [dict(trade) for trade in trades]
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
    }
    if split_info.get("enabled") and split is not None:
        train_start = _as_date(split_info["train_start"]) or start
        train_end = _as_date(split_info["train_end"]) or (split - timedelta(days=1))
        exam_start = split
        exam_end = end
        report["train"] = period_metrics(equity_curve, labeled, train_start, train_end)
        report["exam"] = period_metrics(equity_curve, labeled, exam_start, exam_end)
        report["full"] = period_metrics(equity_curve, labeled, start, end, rebase=False)
        # 整段收益沿用原回测统计，避免和页面主数字不一致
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
