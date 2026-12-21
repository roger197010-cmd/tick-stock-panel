"""回测前数据体检：未复权除权悬崖、空白涨跌家数、坏K线。"""
from __future__ import annotations

from datetime import date, timedelta

import polars as pl

from app.services.backtest_data_health import audit_backtest_data, detect_unadjusted_cliffs
from app.services.regime_builder import upsert_regime_history


def _write_daily(root, day: date, rows: list[dict]) -> None:
    part = root / "kline_daily" / f"date={day.isoformat()}"
    part.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(rows).write_parquet(part / "part.parquet")


def _bar(symbol: str, day: date, close: float, prev: float | None = None) -> dict:
    open_ = prev if prev is not None else close
    return {
        "symbol": symbol,
        "date": day,
        "open": open_,
        "high": max(open_, close) * 1.01,
        "low": min(open_, close) * 0.99,
        "close": close,
        "volume": 1_000_000.0,
        "amount": 1_000_000.0 * close,
    }


def test_detects_unadjusted_bonus_cliff_without_factor():
    daily = pl.DataFrame([
        _bar("000034.SZ", date(2026, 5, 18), 20.0),
        _bar("000034.SZ", date(2026, 5, 19), 14.28, prev=20.0),
        _bar("603281.SH", date(2026, 7, 2), 30.0),
        _bar("603281.SH", date(2026, 7, 3), 18.5, prev=30.0),
    ])
    cliffs = detect_unadjusted_cliffs(daily, pl.DataFrame())
    symbols = {item["symbol"] for item in cliffs}
    assert "000034.SZ" in symbols
    assert "603281.SH" in symbols
    assert cliffs[0]["drop_pct"] < -0.25


def test_cliff_ignored_when_factor_exists_on_ex_date():
    daily = pl.DataFrame([
        _bar("000034.SZ", date(2026, 5, 18), 20.0),
        _bar("000034.SZ", date(2026, 5, 19), 14.28, prev=20.0),
    ])
    factors = pl.DataFrame({
        "symbol": ["000034.SZ"],
        "trade_date": [date(2026, 5, 19)],
        "ex_factor": [1.4],
    })
    assert detect_unadjusted_cliffs(daily, factors) == []


def test_audit_flags_incomplete_adj_and_empty_regime(tmp_path):
    start = date(2026, 5, 18)
    days = [start + timedelta(days=i) for i in range(6)]
    for i, day in enumerate(days):
        close = 20.0 if i == 0 else (14.28 if i == 1 else 14.3)
        _write_daily(tmp_path, day, [_bar("000034.SZ", day, close, prev=20.0 if i else None)])

    factor_dir = tmp_path / "adj_factor"
    factor_dir.mkdir()
    pl.DataFrame({
        "symbol": [f"{i:06d}.SZ" for i in range(1, 13)],
        "trade_date": [date(2026, 12, 18)] * 12,
        "ex_factor": [1.4] * 12,
    }).write_parquet(factor_dir / "all.parquet")

    upsert_regime_history(tmp_path, pl.DataFrame({
        "date": days,
        "up_count": [0, 10, 10, 10, 10, 10],
        "down_count": [0, 8, 8, 8, 8, 8],
        "total_count": [0, 18, 18, 18, 18, 18],
    }))

    report = audit_backtest_data(
        tmp_path,
        start=days[0],
        end=days[-1],
        symbols=["000034.SZ"],
        earliest_daily=date(2025, 12, 18),
    )
    keys = {item["key"] for item in report["findings"]}
    assert report["status"] == "red"
    assert report["status_label"] == "数据异常需先处理"
    assert "unadjusted_cliff" in keys
    assert "adj_coverage" in keys
    assert "regime_empty_breadth" in keys
    empty = next(item for item in report["findings"] if item["key"] == "regime_empty_breadth")
    assert "2026-05-18" in empty["samples"]


def test_audit_green_when_prices_and_regime_are_clean(tmp_path):
    start = date(2026, 5, 18)
    days = [start + timedelta(days=i) for i in range(6)]
    for day in days:
        _write_daily(tmp_path, day, [
            _bar("000001.SZ", day, 10.0),
            _bar("600000.SH", day, 8.0),
        ])
    factor_dir = tmp_path / "adj_factor"
    factor_dir.mkdir()
    pl.DataFrame({
        "symbol": ["000001.SZ", "600000.SH", "000001.SZ"],
        "trade_date": [date(2025, 12, 22), date(2026, 4, 1), date(2026, 5, 6)],
        "ex_factor": [1.01, 1.02, 1.01],
    }).write_parquet(factor_dir / "all.parquet")
    upsert_regime_history(tmp_path, pl.DataFrame({
        "date": days,
        "up_count": [12, 11, 13, 10, 9, 14],
        "down_count": [8, 9, 7, 10, 11, 6],
        "total_count": [20, 20, 20, 20, 20, 20],
    }))
    report = audit_backtest_data(
        tmp_path,
        start=days[0],
        end=days[-1],
        earliest_daily=date(2025, 12, 18),
    )
    assert report["status"] == "green"
    assert report["status_label"] == "正常"
