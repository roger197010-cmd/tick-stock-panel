"""正式回测后的对照重跑：成本加倍、不过滤原方案、本地沪深300。

只读本地数据。缺数据时返回不可用，不编造基准。
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import polars as pl

from app.backtest.oos_split import period_metrics
from app.parquet import parquet_glob

CSI300_SYMBOL = "000300.SH"


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def load_adj_factor_rows(data_dir: Path, asset_type: str = "stock") -> list[dict]:
    folder = "adj_factor_etf" if asset_type == "etf" else "adj_factor"
    path = data_dir / folder / "all.parquet"
    if not path.exists():
        return []
    try:
        df = pl.read_parquet(path, glob=False)
    except Exception:  # noqa: BLE001
        return []
    if df.is_empty():
        return []
    rows = []
    for row in df.iter_rows(named=True):
        rows.append({
            "symbol": row.get("symbol"),
            "trade_date": str(row.get("trade_date"))[:10],
            "ex_factor": row.get("ex_factor"),
        })
    return rows


def local_index_return(data_dir: Path, symbol: str, start: date, end: date) -> float | None:
    root = data_dir / "kline_index_daily"
    if not root.exists():
        return None
    try:
        df = (
            pl.scan_parquet(parquet_glob(root))
            .select(["symbol", "date", "close"])
            .with_columns(pl.col("date").cast(pl.Date, strict=False))
            .filter(
                (pl.col("symbol") == symbol)
                & (pl.col("date") >= start)
                & (pl.col("date") <= end)
                & pl.col("close").is_not_null()
                & (pl.col("close") > 0)
            )
            .sort("date")
            .collect()
        )
    except Exception:  # noqa: BLE001
        return None
    if df.height < 2:
        return None
    first = float(df["close"][0])
    last = float(df["close"][-1])
    if first <= 0:
        return None
    return last / first - 1.0


def _period_return(result, start: date | None, end: date | None) -> float | None:
    if result is None or getattr(result, "error", None):
        return None
    if start and end and result.equity_curve:
        stats = period_metrics(result.equity_curve, result.trades or [], start, end)
        return stats.get("total_return")
    stats = getattr(result, "stats", None) or {}
    value = stats.get("total_return")
    return None if value is None else float(value)


def doubled_cost_config(config):
    commission = config.commission_pct
    stamp = config.stamp_tax_pct
    return replace(
        config,
        fees_pct=float(config.fees_pct or 0.0) * 2.0,
        commission_pct=None if commission is None else float(commission) * 2.0,
        stamp_tax_pct=None if stamp is None else float(stamp) * 2.0,
        slippage_bps=float(config.slippage_bps or 0.0) * 2.0,
        audit_future_leak=False,
        oos_mode="off",
    )


def unfiltered_config(config):
    filters = config.entry_filters
    enabled = bool(filters and getattr(filters, "enabled", False))
    if not config.regime_filter and not enabled:
        return None
    return replace(
        config,
        regime_filter=None,
        entry_filters=None,
        audit_future_leak=False,
        oos_mode="off",
    )


def run_reference_backtest(service, config):
    try:
        return service.run(config)
    except Exception:  # noqa: BLE001
        return None


def collect_reference_metrics(
    *,
    service,
    config,
    data_dir: Path,
    oos_report: dict[str, Any] | None,
) -> dict[str, Any]:
    train_start = _as_date((oos_report or {}).get("train_start"))
    train_end = _as_date((oos_report or {}).get("train_end"))
    exam_start = _as_date((oos_report or {}).get("exam_start"))
    exam_end = _as_date((oos_report or {}).get("exam_end"))
    full_start = config.start
    full_end = config.end

    doubled = run_reference_backtest(service, doubled_cost_config(config))
    doubled_ok = doubled is not None and not getattr(doubled, "error", None)
    unfiltered_cfg = unfiltered_config(config)
    unfiltered = run_reference_backtest(service, unfiltered_cfg) if unfiltered_cfg is not None else None
    unfiltered_ok = unfiltered is not None and not getattr(unfiltered, "error", None)

    def idx(start, end):
        if start is None or end is None:
            return None
        return local_index_return(data_dir, CSI300_SYMBOL, start, end)

    full_csi = idx(full_start, full_end)
    train_csi = idx(train_start, train_end)
    exam_csi = idx(exam_start, exam_end)
    return {
        "doubled_cost_available": doubled_ok,
        "doubled_cost_return": _period_return(doubled, full_start, full_end) if doubled_ok else None,
        "train_doubled_cost_return": _period_return(doubled, train_start, train_end) if doubled_ok else None,
        "exam_doubled_cost_return": _period_return(doubled, exam_start, exam_end) if doubled_ok else None,
        "unfiltered_available": unfiltered_ok,
        "unfiltered_return": _period_return(unfiltered, full_start, full_end) if unfiltered_ok else None,
        "train_unfiltered_return": _period_return(unfiltered, train_start, train_end) if unfiltered_ok else None,
        "exam_unfiltered_return": _period_return(unfiltered, exam_start, exam_end) if unfiltered_ok else None,
        "csi300_available": full_csi is not None,
        "csi300_return": full_csi,
        "train_csi300_return": train_csi,
        "exam_csi300_return": exam_csi,
        "unfiltered_skipped_reason": (
            None if unfiltered_cfg is not None
            else "当前回测已经是不过滤方案，没有另一套原方案可对比"
        ),
    }
