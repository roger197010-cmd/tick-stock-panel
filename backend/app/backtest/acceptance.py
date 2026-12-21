"""策略及格线（硬淘汰标准）。

默认按 A 股短线波段：扣费后仍要赚钱、回撤可控、盈亏比够、样本不能太少。
开启留考卷时，总判定以考卷期为准，同时列出整段结果供对照。
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

DEFAULT_MAX_DRAWDOWN = 0.20
DEFAULT_MIN_PROFIT_FACTOR = 1.3
DEFAULT_MIN_TRADES = 15
DEFAULT_STOP_LOSS = 0.08
DEFAULT_MIN_PROFIT_MONTH_RATIO = 0.45
DEFAULT_MAX_LOSING_MONTHS = 3


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def monthly_stability(equity_curve: list[dict], start: date | None = None, end: date | None = None) -> dict[str, Any]:
    buckets: dict[str, list[float]] = defaultdict(list)
    for point in equity_curve:
        day = _as_date(point.get("date"))
        if day is None:
            continue
        if start and day < start:
            continue
        if end and day > end:
            continue
        buckets[f"{day.year:04d}-{day.month:02d}"].append(float(point.get("value") or 0.0))
    months = []
    for key in sorted(buckets):
        values = buckets[key]
        ret = 0.0 if len(values) < 2 or values[0] <= 0 else values[-1] / values[0] - 1.0
        months.append({"month": key, "return": round(ret, 4), "profit": ret > 0})
    profit_n = sum(1 for m in months if m["profit"])
    longest_lose = 0
    current = 0
    for month in months:
        if month["profit"]:
            current = 0
        else:
            current += 1
            longest_lose = max(longest_lose, current)
    ratio = (profit_n / len(months)) if months else 0.0
    return {
        "months": months,
        "n_months": len(months),
        "profit_month_ratio": round(ratio, 4),
        "longest_losing_months": longest_lose,
    }


def find_abnormal_losses(
    trades: list[dict],
    stop_loss_pct: float,
    cliff_keys: set[tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    flagged = []
    cliff_keys = cliff_keys or set()
    for trade in trades:
        pnl = float(trade.get("pnl_pct") or 0.0)
        if pnl >= -abs(stop_loss_pct):
            continue
        symbol = str(trade.get("symbol") or "")
        entry = str(trade.get("entry_date") or "")[:10]
        exit_ = str(trade.get("exit_date") or "")[:10]
        suspected = False
        if cliff_keys and symbol and entry and exit_:
            suspected = any(
                sym == symbol and entry <= day <= exit_
                for sym, day in cliff_keys
            )
        flagged.append({
            "symbol": symbol,
            "name": trade.get("name"),
            "entry_date": entry,
            "exit_date": exit_,
            "pnl_pct": round(pnl, 4),
            "sample_period": trade.get("sample_period"),
            "suspected_unadjusted": suspected,
        })
    return flagged


def _item(key: str, label: str, passed: bool, detail: str, *, warning: bool = False) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "passed": passed,
        "warning": warning and passed,
        "detail": detail,
    }


def evaluate_period(
    stats: dict[str, Any],
    trades: list[dict],
    equity_curve: list[dict],
    *,
    max_drawdown: float,
    min_profit_factor: float,
    min_trades: int,
    stop_loss_pct: float,
    cliff_keys: set[tuple[str, str]] | None = None,
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    total_return = stats.get("total_return")
    drawdown = stats.get("max_drawdown")
    profit_factor = stats.get("profit_factor")
    n_trades = stats.get("n_trades")
    if n_trades is None:
        n_trades = len(trades)

    items = []
    ret_ok = total_return is not None and float(total_return) > 0
    items.append(_item(
        "net_profit",
        "扣掉手续费和滑点后仍赚钱",
        ret_ok,
        "这段时间净收益大于 0" if ret_ok else "这段时间扣费后没有赚钱",
    ))

    dd_val = abs(float(drawdown)) if drawdown is not None else None
    dd_ok = dd_val is not None and dd_val <= abs(max_drawdown) + 1e-12
    items.append(_item(
        "max_drawdown",
        f"最大回撤不超过 {abs(max_drawdown) * 100:.0f}%",
        dd_ok,
        (
            f"最大回撤 {dd_val * 100:.1f}%"
            if dd_val is not None else "缺少回撤数据"
        ),
    ))

    pf_ok = profit_factor is not None and float(profit_factor) >= min_profit_factor
    items.append(_item(
        "profit_factor",
        f"盈亏比不低于 {min_profit_factor:g}",
        pf_ok,
        (
            f"盈亏比 {float(profit_factor):.2f}"
            if profit_factor is not None else "亏损单不足，暂时算不出盈亏比"
        ),
    ))

    n_ok = int(n_trades or 0) >= int(min_trades)
    items.append(_item(
        "n_trades",
        f"至少完成 {int(min_trades)} 笔交易",
        n_ok,
        f"完成 {int(n_trades or 0)} 笔",
    ))

    monthly = monthly_stability(equity_curve, start, end)
    month_ok = True
    month_warning = False
    if monthly["n_months"] >= 3:
        month_ok = monthly["profit_month_ratio"] >= DEFAULT_MIN_PROFIT_MONTH_RATIO
        month_warning = monthly["longest_losing_months"] >= DEFAULT_MAX_LOSING_MONTHS
        if month_warning:
            month_ok = False
    month_detail = (
        f"盈利月份占比 {monthly['profit_month_ratio'] * 100:.0f}%，"
        f"最长连续亏损 {monthly['longest_losing_months']} 个月"
        if monthly["n_months"] else "月份样本不足，暂不作为硬淘汰"
    )
    items.append(_item(
        "monthly_stability",
        "分月表现比较稳定",
        month_ok,
        month_detail,
        warning=month_warning,
    ))

    period_trades = trades
    if start or end:
        period_trades = []
        for trade in trades:
            entry = _as_date(trade.get("entry_date"))
            if entry is None:
                continue
            if start and entry < start:
                continue
            if end and entry > end:
                continue
            period_trades.append(trade)
    abnormal = find_abnormal_losses(period_trades, stop_loss_pct, cliff_keys)
    adj_related = [row for row in abnormal if row["suspected_unadjusted"]]
    if abnormal and not adj_related:
        loss_detail = f"有 {len(abnormal)} 笔亏损超过止损线 {abs(stop_loss_pct) * 100:.0f}%，请核对是否按规则止损"
        items.append(_item("abnormal_loss", "单笔大亏检查", True, loss_detail, warning=True))
    elif adj_related:
        items.append(_item(
            "abnormal_loss",
            "单笔大亏检查",
            False,
            f"有 {len(adj_related)} 笔大亏疑似未复权除权造成，请先补齐历史除权因子",
        ))
    else:
        items.append(_item("abnormal_loss", "单笔大亏检查", True, "没有发现异常大亏"))

    hard_failed = [item for item in items if not item["passed"]]
    return {
        "passed": not hard_failed,
        "items": items,
        "monthly": monthly,
        "abnormal_losses": abnormal[:20],
        "n_trades": int(n_trades or 0),
    }


def evaluate_acceptance(
    *,
    full_stats: dict[str, Any],
    oos_report: dict[str, Any] | None,
    trades: list[dict],
    equity_curve: list[dict],
    max_drawdown: float = DEFAULT_MAX_DRAWDOWN,
    min_profit_factor: float = DEFAULT_MIN_PROFIT_FACTOR,
    min_trades: int = DEFAULT_MIN_TRADES,
    stop_loss_pct: float = DEFAULT_STOP_LOSS,
    cliff_keys: set[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    full_start = _as_date((oos_report or {}).get("train_start")) or _as_date(full_stats.get("start"))
    full_end = _as_date((oos_report or {}).get("exam_end")) or _as_date(full_stats.get("end"))
    full_eval = evaluate_period(
        full_stats, trades, equity_curve,
        max_drawdown=max_drawdown,
        min_profit_factor=min_profit_factor,
        min_trades=min_trades,
        stop_loss_pct=stop_loss_pct,
        cliff_keys=cliff_keys,
        start=full_start,
        end=full_end,
    )
    exam_eval = None
    verdict_source = "full"
    if oos_report and oos_report.get("enabled") and oos_report.get("exam"):
        exam_stats = oos_report["exam"]
        exam_eval = evaluate_period(
            exam_stats, trades, equity_curve,
            max_drawdown=max_drawdown,
            min_profit_factor=min_profit_factor,
            min_trades=min_trades,
            stop_loss_pct=stop_loss_pct,
            cliff_keys=cliff_keys,
            start=_as_date(oos_report.get("exam_start")),
            end=_as_date(oos_report.get("exam_end")),
        )
        verdict_source = "exam"

    primary = exam_eval or full_eval
    passed = bool(primary["passed"])
    return {
        "passed": passed,
        "verdict": "通过验收" if passed else "未通过（建议淘汰）",
        "verdict_source": verdict_source,
        "verdict_source_label": "考卷期（样本外）" if verdict_source == "exam" else "整段回测",
        "thresholds": {
            "max_drawdown": abs(max_drawdown),
            "min_profit_factor": min_profit_factor,
            "min_trades": int(min_trades),
            "stop_loss_pct": abs(stop_loss_pct),
        },
        "full": full_eval,
        "exam": exam_eval,
        "summary": (
            "考卷期达到及格线，可以继续观察，但仍不要直接上实盘。"
            if passed and verdict_source == "exam"
            else "整段回测达到及格线，建议再留一段考卷复核。"
            if passed
            else "未达到事先定好的及格线，建议先淘汰或回头检查数据和规则，不要据此加仓。"
        ),
    }
