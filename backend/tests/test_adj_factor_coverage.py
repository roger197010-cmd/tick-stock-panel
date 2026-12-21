"""除权因子历史覆盖判定与盘后同步窗口。"""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import polars as pl

from app.indicators.pipeline import _apply_adj_factor
from app.services.adj_factor_coverage import (
    inspect_adj_factor_coverage,
    resolve_pipeline_adj_start,
)
from app.services.kline_sync import _merge_adj_factor_store


def _write_factors(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(rows).write_parquet(path)


def test_latest_day_only_factors_are_incomplete(tmp_path):
    """复现: 本地只有 2026-12-18 当天 12 条因子，日K却从一年前开始。"""
    rows = [
        {"symbol": f"{i:06d}.SZ", "trade_date": date(2026, 12, 18), "ex_factor": 1.4}
        for i in range(1, 13)
    ]
    _write_factors(tmp_path / "adj_factor" / "all.parquet", rows)
    coverage = inspect_adj_factor_coverage(tmp_path, date(2025, 12, 18))
    assert coverage.rows == 12
    assert coverage.min_date == date(2026, 12, 18)
    assert coverage.unique_dates == 1
    assert coverage.incomplete is True


def test_spread_history_is_complete(tmp_path):
    rows = [
        {"symbol": "000034.SZ", "trade_date": date(2026, 5, 19), "ex_factor": 1.4},
        {"symbol": "603281.SH", "trade_date": date(2026, 7, 3), "ex_factor": 1.4},
        {"symbol": "600519.SH", "trade_date": date(2026, 6, 26), "ex_factor": 1.02},
        {"symbol": "000001.SZ", "trade_date": date(2025, 12, 22), "ex_factor": 1.01},
    ]
    _write_factors(tmp_path / "adj_factor" / "all.parquet", rows)
    coverage = inspect_adj_factor_coverage(tmp_path, date(2025, 12, 18))
    assert coverage.incomplete is False


def test_refresh_today_does_not_collapse_adj_window_to_today(tmp_path):
    """免费档只刷新当天日K时，除权仍应回看 15 天，而不是只拉今天。"""
    rows = [
        {"symbol": "000001.SZ", "trade_date": date(2025, 12, 22), "ex_factor": 1.01},
        {"symbol": "000034.SZ", "trade_date": date(2026, 5, 19), "ex_factor": 1.4},
        {"symbol": "603281.SH", "trade_date": date(2026, 7, 3), "ex_factor": 1.4},
        {"symbol": "600000.SH", "trade_date": date(2026, 11, 2), "ex_factor": 1.03},
    ]
    _write_factors(tmp_path / "adj_factor" / "all.parquet", rows)
    coverage = inspect_adj_factor_coverage(tmp_path, date(2025, 12, 18))
    start, reason = resolve_pipeline_adj_start(
        daily_range_start=date(2026, 12, 18),
        today=date(2026, 12, 18),
        earliest_daily=date(2025, 12, 18),
        coverage=coverage,
    )
    assert reason == "incremental"
    assert start == datetime(2026, 12, 3)


def test_incomplete_coverage_triggers_full_backfill(tmp_path):
    rows = [
        {"symbol": f"{i:06d}.SZ", "trade_date": date(2026, 12, 18), "ex_factor": 1.4}
        for i in range(1, 13)
    ]
    _write_factors(tmp_path / "adj_factor" / "all.parquet", rows)
    coverage = inspect_adj_factor_coverage(tmp_path, date(2025, 12, 18))
    start, reason = resolve_pipeline_adj_start(
        daily_range_start=date(2026, 12, 18),
        today=date(2026, 12, 18),
        earliest_daily=date(2025, 12, 18),
        coverage=coverage,
    )
    assert reason == "backfill"
    assert start == datetime(2025, 12, 18)


def test_merge_keeps_existing_history_when_backfilling(tmp_path):
    path = tmp_path / "adj_factor" / "all.parquet"
    _write_factors(path, [
        {"symbol": "000034.SZ", "trade_date": date(2026, 12, 18), "ex_factor": 1.01},
    ])
    added, affected = _merge_adj_factor_store(
        path,
        pl.DataFrame({
            "symbol": ["000034.SZ", "603281.SH"],
            "trade_date": [date(2026, 5, 19), date(2026, 7, 3)],
            "ex_factor": [1.4, 1.4],
        }),
    )
    stored = pl.read_parquet(path)
    assert stored.height == 3
    assert added == 2
    assert "000034.SZ" in affected
    assert path.exists()


def test_apply_adj_factor_removes_bonus_cliff():
    """神州数码 10 送 4：未复权会看到约 -28% 缺口，补上因子后缺口消失。"""
    raw = pl.DataFrame({
        "symbol": ["000034.SZ", "000034.SZ", "000034.SZ"],
        "date": [date(2026, 5, 18), date(2026, 5, 19), date(2026, 5, 20)],
        "open": [20.0, 14.28, 14.30],
        "high": [20.2, 14.40, 14.50],
        "low": [19.8, 14.10, 14.20],
        "close": [20.0, 14.28, 14.40],
    })
    unadjusted = _apply_adj_factor(raw, pl.DataFrame())
    drop = unadjusted["close"][1] / unadjusted["close"][0] - 1
    assert drop < -0.25

    factors = pl.DataFrame({
        "symbol": ["000034.SZ"],
        "trade_date": [date(2026, 5, 19)],
        "ex_factor": [20.0 / 14.28],
    })
    adjusted = _apply_adj_factor(raw, factors).sort("date")
    # 前复权保持最新价，除权日前价格被向下调整，相邻日收益应回到正常波动范围
    adj_drop = adjusted["close"][1] / adjusted["close"][0] - 1
    assert abs(adj_drop) < 0.05
    assert abs(adjusted["close"][2] - 14.40) < 1e-9
