"""粗周期分钟库：独立落盘、1 分钟重采样补齐、与 1 分钟事实层隔离。"""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

import polars as pl

from app.services.coarse_minute import (
    build_period_sessions_frame,
    coarse_dir,
    read_coarse_range,
    resample_minute_frame,
)
from app.services.kline_sync import _write_minute_partition


def _bar(symbol: str, stamp: datetime, close: float, volume: float = 100.0) -> dict:
    return {
        "symbol": symbol,
        "datetime": stamp,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "volume": volume,
        "amount": close * volume * 100,
    }


def test_resample_one_minute_to_five_uses_session_bucket_end():
    rows = [
        _bar("600519.SH", datetime(2026, 12, 21, 9, 31), 10.0, 10),
        _bar("600519.SH", datetime(2026, 12, 21, 9, 32), 10.2, 20),
        _bar("600519.SH", datetime(2026, 12, 21, 9, 35), 10.1, 30),
        _bar("600519.SH", datetime(2026, 12, 21, 9, 36), 10.4, 40),
    ]
    frame = resample_minute_frame(pl.DataFrame(rows), 5)
    assert frame["datetime"].to_list() == [
        datetime(2026, 12, 21, 9, 35),
        datetime(2026, 12, 21, 9, 40),
    ]
    first = frame.to_dicts()[0]
    assert first["open"] == 10.0
    assert first["high"] == 10.2
    assert first["close"] == 10.1
    assert first["volume"] == 60


def test_coarse_store_roundtrip_does_not_touch_one_minute_dir(tmp_path):
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path), _write_lock=_NullLock())
    folder = coarse_dir(tmp_path, "stock", 5)
    frame = pl.DataFrame([
        _bar("600519.SH", datetime(2025, 1, 2, 9, 35), 1512.0, 4361.0),
        _bar("002456.SZ", datetime(2025, 1, 2, 9, 35), 11.8, 82069.0),
    ])
    _write_minute_partition(frame, folder)
    assert not (tmp_path / "kline_minute").exists()
    loaded = read_coarse_range(repo, "600519.SH", date(2025, 1, 2), date(2025, 1, 2), 5)
    assert loaded.height == 1
    assert loaded["close"][0] == 1512.0
    other = read_coarse_range(repo, "002456.SZ", date(2025, 1, 2), date(2025, 1, 2), 5)
    assert other.height == 1


def test_period_sessions_prefer_coarse_and_fill_missing_day_from_one_minute(tmp_path):
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path), _write_lock=_NullLock())
    coarse = pl.DataFrame([
        _bar("600519.SH", datetime(2025, 1, 2, 9, 35), 1512.0),
        _bar("600519.SH", datetime(2025, 1, 2, 9, 40), 1510.0),
    ])
    _write_minute_partition(coarse, coarse_dir(tmp_path, "stock", 5))
    one_minute = pl.DataFrame([
        _bar("600519.SH", datetime(2026, 12, 22, 9, 31), 1520.0),
        _bar("600519.SH", datetime(2026, 12, 22, 9, 35), 1521.0),
    ])
    merged = build_period_sessions_frame(
        repo, "600519.SH", date(2025, 1, 2), date(2026, 12, 22), 5, "stock", one_minute,
    )
    stamps = merged["datetime"].to_list()
    assert datetime(2025, 1, 2, 9, 35) in stamps
    assert datetime(2026, 12, 22, 9, 35) in stamps
    today = merged.filter(pl.col("datetime") == datetime(2026, 12, 22, 9, 35)).to_dicts()[0]
    assert today["close"] == 1521.0


class _NullLock:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False
