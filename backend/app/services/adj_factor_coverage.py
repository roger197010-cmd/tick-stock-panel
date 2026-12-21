"""除权因子历史覆盖判定与盘后同步窗口。

盘后管道在「只刷新今天日K」时会把 daily_range_start 设为当天。若除权同步
跟着这个起点走，免费档每次只会写入当天的除权事件，历史送转/分红全部缺失，
回测里就会出现假暴跌。本模块判断本地因子是否覆盖日K历史，并给出安全窗口。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import polars as pl

# 全市场几乎每周都有除权。因子最早事件若比日K起点晚超过该天数，视为历史未回填。
INCOMPLETE_GAP_DAYS = 60
# 日K只补最近几天时，除权仍用该兜底窗口，覆盖长假和漏同步。
INCREMENTAL_LOOKBACK_DAYS = 15
# 日K范围起点距今不超过该天数，视为「刷新近端」而非历史补缺口。
NEAR_TERM_REFRESH_DAYS = 3


@dataclass(frozen=True)
class AdjFactorCoverage:
    rows: int
    min_date: date | None
    max_date: date | None
    unique_dates: int
    incomplete: bool
    reason: str


def adj_factor_path(data_dir: Path, asset_type: str = "stock") -> Path:
    folder = "adj_factor_etf" if asset_type == "etf" else "adj_factor"
    return data_dir / folder / "all.parquet"


def inspect_adj_factor_coverage(
    data_dir: Path,
    earliest_daily: date | None,
    *,
    asset_type: str = "stock",
) -> AdjFactorCoverage:
    """读取本地除权因子表，判断是否覆盖日K历史区间。"""
    path = adj_factor_path(data_dir, asset_type)
    if not path.exists():
        incomplete = earliest_daily is not None
        return AdjFactorCoverage(
            rows=0,
            min_date=None,
            max_date=None,
            unique_dates=0,
            incomplete=incomplete,
            reason="本地还没有除权因子" if incomplete else "尚无日K，暂不判断除权覆盖",
        )
    try:
        frame = pl.scan_parquet(path, glob=False).select(
            pl.col("trade_date").cast(pl.Date, strict=False)
        ).collect()
    except Exception:  # noqa: BLE001
        return AdjFactorCoverage(
            rows=0, min_date=None, max_date=None, unique_dates=0,
            incomplete=earliest_daily is not None,
            reason="除权因子文件无法读取",
        )
    if frame.is_empty():
        return AdjFactorCoverage(
            rows=0, min_date=None, max_date=None, unique_dates=0,
            incomplete=earliest_daily is not None,
            reason="除权因子表是空的",
        )
    dates = frame["trade_date"].drop_nulls()
    min_date = dates.min()
    max_date = dates.max()
    unique_dates = int(dates.n_unique())
    rows = int(frame.height)
    if earliest_daily is None:
        return AdjFactorCoverage(
            rows=rows, min_date=min_date, max_date=max_date,
            unique_dates=unique_dates, incomplete=False, reason="",
        )
    if min_date is None:
        return AdjFactorCoverage(
            rows=rows, min_date=None, max_date=max_date,
            unique_dates=unique_dates, incomplete=True,
            reason="除权因子缺少有效日期",
        )
    gap = (min_date - earliest_daily).days
    # 全部事件挤在很少几个交易日，且最早事件远离日K起点 → 典型的「只同步了最近一天」
    clustered_recent = unique_dates <= 3 and gap > INCREMENTAL_LOOKBACK_DAYS
    incomplete = gap > INCOMPLETE_GAP_DAYS or clustered_recent
    reason = ""
    if incomplete:
        reason = (
            f"除权因子最早只到 {min_date.isoformat()}，日K从 {earliest_daily.isoformat()} 开始，"
            "历史送转分红很可能没有复权"
        )
    return AdjFactorCoverage(
        rows=rows,
        min_date=min_date,
        max_date=max_date,
        unique_dates=unique_dates,
        incomplete=incomplete,
        reason=reason,
    )


def resolve_pipeline_adj_start(
    *,
    daily_range_start: date | None,
    today: date,
    earliest_daily: date | None,
    coverage: AdjFactorCoverage,
) -> tuple[datetime, str]:
    """盘后管道除权同步起点。

    - 历史覆盖不足 → 从本地日K起点整段回填
    - 日K确实在补历史缺口 → 与日K窗口对齐
    - 只刷新今天/近几天 → 仍拉最近 15 天，避免只写入当天事件
    """
    if coverage.incomplete and earliest_daily is not None:
        start = datetime.combine(earliest_daily, datetime.min.time())
        return start, "backfill"
    if (
        daily_range_start is not None
        and daily_range_start <= today - timedelta(days=NEAR_TERM_REFRESH_DAYS)
    ):
        start = datetime.combine(daily_range_start, datetime.min.time())
        return start, "daily_range"
    start = datetime.combine(today - timedelta(days=INCREMENTAL_LOOKBACK_DAYS), datetime.min.time())
    return start, "incremental"
