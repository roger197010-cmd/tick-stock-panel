"""策略及格线（硬淘汰标准）。

默认对齐 A 股短线波段验收 SOP：扣费后仍要赚钱、回撤可控、盈亏比够、
分月不能只靠一个月、样本不能太少。开启留考卷时，训练期和考卷期都要赚钱，
总判定以考卷期为主，同时列出整段结果供对照。
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

DEFAULT_MAX_DRAWDOWN = 0.20
DEFAULT_MIN_PROFIT_FACTOR = 1.5
DEFAULT_MIN_TRADES_FULL = 15
DEFAULT_MIN_TRADES_EXAM = 30
DEFAULT_MIN_NOT_LOSING_MONTH_RATIO = 0.60
STOP_BUFFER = 0.03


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
        months.append({"month": key, "return": round(ret, 4), "not_losing": ret >= -1e-12})
    not_losing_n = sum(1 for m in months if m["not_losing"])
    ratio = (not_losing_n / len(months)) if months else 0.0
    without_best = None
    best_month = None
    if len(months) >= 2:
        best = max(months, key=lambda m: m["return"])
        best_month = best["month"]
        compounded = 1.0
        for month in months:
            if month["month"] == best_month:
                continue
            compounded *= 1.0 + float(month["return"])
        without_best = round(compounded - 1.0, 4)
    return {
        "months": months,
        "n_months": len(months),
        "not_losing_month_ratio": round(ratio, 4),
        "profit_month_ratio": round(ratio, 4),
        "best_month": best_month,
        "return_without_best_month": without_best,
    }


def _item(
    key: str,
    label: str,
    passed: bool,
    detail: str,
    *,
    warning: bool = False,
    insufficient: bool = False,
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "passed": False if insufficient else passed,
        "warning": warning and passed and not insufficient,
        "insufficient": insufficient,
        "status": "证据不足" if insufficient else ("通过" if passed else "未通过"),
        "detail": detail,
    }


def _period_trades(trades: list[dict], start: date | None, end: date | None) -> list[dict]:
    if not start and not end:
        return list(trades)
    out = []
    for trade in trades:
        entry = _as_date(trade.get("entry_date"))
        if entry is None:
            continue
        if start and entry < start:
            continue
        if end and entry > end:
            continue
        out.append(trade)
    return out


def recompute_ex_rights_pnl(
    trade: dict,
    factors: list[dict] | None,
) -> dict[str, Any]:
    """若持有期内有除权因子，按因子把账面盈亏折成更接近真实的数字。"""
    raw = float(trade.get("pnl_pct") or 0.0)
    symbol = str(trade.get("symbol") or "")
    entry = str(trade.get("entry_date") or "")[:10]
    exit_ = str(trade.get("exit_date") or "")[:10]
    applied = 1.0
    events = []
    for row in factors or []:
        if str(row.get("symbol") or "") != symbol:
            continue
        day = str(row.get("trade_date") or "")[:10]
        if not day or day <= entry or day > exit_:
            continue
        factor = float(row.get("ex_factor") or 0.0)
        if factor <= 0:
            continue
        applied *= factor
        events.append({"date": day, "ex_factor": factor})
    adjusted = (1.0 + raw) * applied - 1.0 if events else raw
    return {
        "raw_pnl_pct": round(raw, 4),
        "adjusted_pnl_pct": round(adjusted, 4),
        "recomputed": bool(events),
        "events": events,
    }


def find_worst_losses(
    trades: list[dict],
    stop_loss_pct: float | None,
    factors: list[dict] | None = None,
    cliff_keys: set[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    cliff_keys = cliff_keys or set()
    rows = []
    unresolved = []
    limit = None if stop_loss_pct is None else -(abs(stop_loss_pct) + STOP_BUFFER)
    worst = None
    for trade in trades:
        raw = float(trade.get("pnl_pct") or 0.0)
        if raw >= 0:
            continue
        adj = recompute_ex_rights_pnl(trade, factors)
        symbol = str(trade.get("symbol") or "")
        entry = str(trade.get("entry_date") or "")[:10]
        exit_ = str(trade.get("exit_date") or "")[:10]
        cliff = any(sym == symbol and entry <= day <= exit_ for sym, day in cliff_keys)
        judged = adj["adjusted_pnl_pct"] if adj["recomputed"] else raw
        row = {
            "symbol": symbol,
            "name": trade.get("name"),
            "entry_date": entry,
            "exit_date": exit_,
            "raw_pnl_pct": adj["raw_pnl_pct"],
            "adjusted_pnl_pct": adj["adjusted_pnl_pct"],
            "recomputed": adj["recomputed"],
            "suspected_unadjusted": cliff and not adj["recomputed"],
            "judged_pnl_pct": round(judged, 4),
            "sample_period": trade.get("sample_period"),
        }
        if cliff and not adj["recomputed"]:
            unresolved.append(row)
        if worst is None or judged < worst["judged_pnl_pct"]:
            worst = row
        if limit is not None and judged < limit - 1e-12:
            rows.append(row)
    return {
        "limit": limit,
        "breaches": rows,
        "unresolved": unresolved,
        "worst": worst,
    }


def evaluate_period(
    stats: dict[str, Any],
    trades: list[dict],
    equity_curve: list[dict],
    *,
    max_drawdown: float,
    min_profit_factor: float,
    min_trades: int,
    min_trades_note: str,
    stop_loss_pct: float | None,
    factors: list[dict] | None = None,
    cliff_keys: set[tuple[str, str]] | None = None,
    start: date | None = None,
    end: date | None = None,
    doubled_cost_return: float | None = None,
    doubled_cost_available: bool = False,
    strategy_return: float | None = None,
    unfiltered_return: float | None = None,
    unfiltered_available: bool = False,
    csi300_return: float | None = None,
    csi300_available: bool = False,
) -> dict[str, Any]:
    total_return = stats.get("total_return")
    drawdown = stats.get("max_drawdown")
    profit_factor = stats.get("profit_factor")
    n_trades = stats.get("n_trades")
    period_trades = _period_trades(trades, start, end)
    if n_trades is None:
        n_trades = len(period_trades)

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
        f"最大回撤 {dd_val * 100:.1f}%" if dd_val is not None else "缺少回撤数据",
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
        f"完成 {int(n_trades or 0)} 笔。{min_trades_note}",
    ))

    monthly = monthly_stability(equity_curve, start, end)
    if monthly["n_months"] < 2:
        items.append(_item(
            "monthly_stability",
            "至少 60% 的月份不亏，且去掉最好一个月后仍赚钱",
            False,
            "月份样本不足，不能算通过",
            insufficient=True,
        ))
    else:
        ratio_ok = monthly["not_losing_month_ratio"] >= DEFAULT_MIN_NOT_LOSING_MONTH_RATIO
        without_best = monthly["return_without_best_month"]
        without_ok = without_best is not None and without_best > 0
        month_ok = ratio_ok and without_ok
        items.append(_item(
            "monthly_stability",
            "至少 60% 的月份不亏，且去掉最好一个月后仍赚钱",
            month_ok,
            (
                f"不亏月份占比 {monthly['not_losing_month_ratio'] * 100:.0f}%，"
                f"去掉最好月份 {monthly['best_month']} 后收益 "
                f"{(without_best or 0) * 100:.1f}%"
            ),
        ))

    loss_info = find_worst_losses(period_trades, stop_loss_pct, factors, cliff_keys)
    if stop_loss_pct is None:
        items.append(_item(
            "worst_loss",
            "单笔最大实亏不超过止损再多 3 个百分点",
            False,
            "这次回测没有策略止损，不能按 8% 之类的默认值硬判",
            insufficient=True,
        ))
    elif loss_info["unresolved"]:
        sample = loss_info["unresolved"][0]
        items.append(_item(
            "worst_loss",
            "单笔最大实亏不超过止损再多 3 个百分点",
            False,
            (
                f"{sample['symbol']} 账面 {sample['raw_pnl_pct'] * 100:.1f}%，"
                "疑似未复权除权且无法折算，证据不足"
            ),
            insufficient=True,
        ))
    else:
        breaches = loss_info["breaches"]
        worst = loss_info["worst"]
        limit = abs(stop_loss_pct) + STOP_BUFFER
        if worst is None:
            detail = "没有亏损单"
            ok = True
        else:
            detail = (
                f"最差一笔 {worst['symbol']} 账面 {worst['raw_pnl_pct'] * 100:.1f}%"
                + (
                    f"，按除权折算 {worst['adjusted_pnl_pct'] * 100:.1f}%"
                    if worst["recomputed"] else ""
                )
                + f"；及格线为亏不超过 {limit * 100:.0f}%"
            )
            ok = not breaches
        items.append(_item(
            "worst_loss",
            f"单笔最大实亏不超过止损再多 3 个百分点（当前 {-limit * 100:.0f}%）",
            ok,
            detail,
        ))

    if not doubled_cost_available or doubled_cost_return is None:
        items.append(_item(
            "cost_sensitivity",
            "成本加倍后仍赚钱",
            False,
            "没能完成成本加倍重跑，证据不足",
            insufficient=True,
        ))
    else:
        cost_ok = float(doubled_cost_return) > 0
        items.append(_item(
            "cost_sensitivity",
            "成本加倍后仍赚钱",
            cost_ok,
            f"成本加倍后净收益 {float(doubled_cost_return) * 100:.1f}%",
        ))

    judged_return = strategy_return if strategy_return is not None else total_return
    if not csi300_available or csi300_return is None:
        items.append(_item(
            "benchmark_csi300",
            "好于同期沪深300",
            False,
            "本地没有沪深300同期行情，证据不足",
            insufficient=True,
        ))
    elif judged_return is None:
        items.append(_item(
            "benchmark_csi300",
            "好于同期沪深300",
            False,
            "缺少策略收益，证据不足",
            insufficient=True,
        ))
    else:
        beat = float(judged_return) > float(csi300_return)
        items.append(_item(
            "benchmark_csi300",
            "好于同期沪深300",
            beat,
            f"策略 {float(judged_return) * 100:.1f}%，沪深300 {float(csi300_return) * 100:.1f}%",
        ))

    if not unfiltered_available or unfiltered_return is None:
        items.append(_item(
            "benchmark_unfiltered",
            "好于同期不过滤的原方案",
            False,
            "当前没有可对比的不过滤原方案，或重跑失败，证据不足",
            insufficient=True,
        ))
    elif judged_return is None:
        items.append(_item(
            "benchmark_unfiltered",
            "好于同期不过滤的原方案",
            False,
            "缺少策略收益，证据不足",
            insufficient=True,
        ))
    else:
        beat = float(judged_return) > float(unfiltered_return)
        items.append(_item(
            "benchmark_unfiltered",
            "好于同期不过滤的原方案",
            beat,
            f"当前方案 {float(judged_return) * 100:.1f}%，不过滤原方案 {float(unfiltered_return) * 100:.1f}%",
        ))

    hard_failed = [item for item in items if not item["passed"] and not item["insufficient"]]
    insufficient = [item for item in items if item["insufficient"]]
    return {
        "passed": not hard_failed and not insufficient,
        "hard_failed": bool(hard_failed),
        "insufficient": bool(insufficient),
        "items": items,
        "monthly": monthly,
        "worst_losses": (loss_info["breaches"] or ([loss_info["worst"]] if loss_info["worst"] else []))[:20],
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
    min_trades: int | None = None,
    stop_loss_pct: float | None = None,
    factors: list[dict] | None = None,
    cliff_keys: set[tuple[str, str]] | None = None,
    doubled_cost_return: float | None = None,
    doubled_cost_available: bool = False,
    unfiltered_return: float | None = None,
    unfiltered_available: bool = False,
    csi300_return: float | None = None,
    csi300_available: bool = False,
    train_doubled_cost_return: float | None = None,
    exam_doubled_cost_return: float | None = None,
    train_unfiltered_return: float | None = None,
    exam_unfiltered_return: float | None = None,
    train_csi300_return: float | None = None,
    exam_csi300_return: float | None = None,
) -> dict[str, Any]:
    oos_on = bool(oos_report and oos_report.get("enabled") and oos_report.get("exam"))
    full_start = _as_date((oos_report or {}).get("train_start")) or _as_date(full_stats.get("start"))
    full_end = _as_date((oos_report or {}).get("exam_end")) or _as_date(full_stats.get("end"))
    full_min_trades = DEFAULT_MIN_TRADES_FULL if min_trades is None else int(min_trades)
    full_eval = evaluate_period(
        full_stats, trades, equity_curve,
        max_drawdown=max_drawdown,
        min_profit_factor=min_profit_factor,
        min_trades=full_min_trades,
        min_trades_note="未留考卷时最少 15 笔。",
        stop_loss_pct=stop_loss_pct,
        factors=factors,
        cliff_keys=cliff_keys,
        start=full_start,
        end=full_end,
        doubled_cost_return=doubled_cost_return,
        doubled_cost_available=doubled_cost_available,
        strategy_return=full_stats.get("total_return"),
        unfiltered_return=unfiltered_return,
        unfiltered_available=unfiltered_available,
        csi300_return=csi300_return,
        csi300_available=csi300_available,
    )
    train_eval = None
    exam_eval = None
    verdict_source = "full"
    if oos_on:
        exam_min = DEFAULT_MIN_TRADES_EXAM if min_trades is None else max(int(min_trades), DEFAULT_MIN_TRADES_EXAM)
        train_eval = evaluate_period(
            oos_report["train"], trades, equity_curve,
            max_drawdown=max_drawdown,
            min_profit_factor=min_profit_factor,
            min_trades=full_min_trades,
            min_trades_note="训练期至少 15 笔，用来确认规则不是只在考卷上碰巧好看。",
            stop_loss_pct=stop_loss_pct,
            factors=factors,
            cliff_keys=cliff_keys,
            start=_as_date(oos_report.get("train_start")),
            end=_as_date(oos_report.get("train_end")),
            doubled_cost_return=train_doubled_cost_return,
            doubled_cost_available=doubled_cost_available and train_doubled_cost_return is not None,
            strategy_return=(oos_report.get("train") or {}).get("total_return"),
            unfiltered_return=train_unfiltered_return,
            unfiltered_available=unfiltered_available and train_unfiltered_return is not None,
            csi300_return=train_csi300_return,
            csi300_available=csi300_available and train_csi300_return is not None,
        )
        exam_eval = evaluate_period(
            oos_report["exam"], trades, equity_curve,
            max_drawdown=max_drawdown,
            min_profit_factor=min_profit_factor,
            min_trades=exam_min,
            min_trades_note="留考卷时，考卷期至少 30 笔。",
            stop_loss_pct=stop_loss_pct,
            factors=factors,
            cliff_keys=cliff_keys,
            start=_as_date(oos_report.get("exam_start")),
            end=_as_date(oos_report.get("exam_end")),
            doubled_cost_return=exam_doubled_cost_return,
            doubled_cost_available=doubled_cost_available and exam_doubled_cost_return is not None,
            strategy_return=(oos_report.get("exam") or {}).get("total_return"),
            unfiltered_return=exam_unfiltered_return,
            unfiltered_available=unfiltered_available and exam_unfiltered_return is not None,
            csi300_return=exam_csi300_return,
            csi300_available=csi300_available and exam_csi300_return is not None,
        )
        verdict_source = "exam"

    train_profit_ok = True
    exam_profit_ok = True
    if oos_on:
        train_profit_ok = float((oos_report.get("train") or {}).get("total_return") or 0) > 0
        exam_profit_ok = float((oos_report.get("exam") or {}).get("total_return") or 0) > 0

    primary = exam_eval or full_eval
    insufficient = bool(primary.get("insufficient") or (train_eval or {}).get("insufficient"))
    hard_failed = bool(
        primary.get("hard_failed")
        or (train_eval or {}).get("hard_failed")
        or (oos_on and (not train_profit_ok or not exam_profit_ok))
    )
    passed = (not hard_failed) and (not insufficient) and bool(primary.get("passed"))
    if oos_on:
        passed = passed and bool(train_eval and train_eval.get("passed")) and train_profit_ok and exam_profit_ok

    if passed:
        verdict = "通过验收"
    elif insufficient and not hard_failed:
        verdict = "证据不足，不能算通过"
    else:
        verdict = "未通过（建议淘汰）"

    return {
        "passed": passed,
        "verdict": verdict,
        "verdict_source": verdict_source,
        "verdict_source_label": "考卷期（样本外）" if verdict_source == "exam" else "整段回测",
        "thresholds": {
            "max_drawdown": abs(max_drawdown),
            "min_profit_factor": min_profit_factor,
            "min_trades": DEFAULT_MIN_TRADES_EXAM if oos_on else full_min_trades,
            "min_trades_full": full_min_trades,
            "min_trades_exam": DEFAULT_MIN_TRADES_EXAM,
            "stop_loss_pct": None if stop_loss_pct is None else abs(stop_loss_pct),
            "stop_buffer": STOP_BUFFER,
            "min_not_losing_month_ratio": DEFAULT_MIN_NOT_LOSING_MONTH_RATIO,
        },
        "full": full_eval,
        "train": train_eval,
        "exam": exam_eval,
        "both_periods_profitable": (train_profit_ok and exam_profit_ok) if oos_on else None,
        "summary": (
            "训练期和考卷期都达到及格线。若已经看过全年结果，这段考卷不能再当成没见过的新考卷。"
            if passed and verdict_source == "exam"
            else "整段回测达到及格线。未留考卷时最少看 15 笔交易。"
            if passed
            else "有的对照数据不够，不能算通过，也不要据此加仓。"
            if insufficient and not hard_failed
            else "未达到事先定好的及格线，建议先淘汰或回头检查数据和规则，不要据此加仓。"
        ),
    }
