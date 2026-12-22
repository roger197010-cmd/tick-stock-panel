"""免费分钟 K 插件契约测试。不依赖真实网络：注入假客户端，核对字段、单位、周期路由与失败路径。"""

from __future__ import annotations

from datetime import date, datetime

import polars as pl
import pytest

from app.data_providers.base import ProviderRequestError
from app.plugins.cn_free_minute.client import (
    baostock_symbol,
    parse_baostock_time,
    parse_freq,
    sina_symbol,
)
from app.plugins.cn_free_minute.provider import CnFreeMinuteProvider, availability


class _FakeClient:
    def __init__(self) -> None:
        self.sina: dict[tuple[str, int], list[dict] | Exception] = {}
        self.tencent: dict[tuple[str, int], list[list] | Exception] = {}
        self.baostock: dict[tuple[str, int], list[list[str]] | Exception] = {}
        self.calls: list[tuple] = []

    def close(self) -> None:
        self.calls.append(("close",))

    def fetch_sina(self, symbol: str, scale: int, datalen: int = 1023) -> list[dict]:
        self.calls.append(("sina", symbol, scale, datalen))
        payload = self.sina.get((symbol, scale), [])
        if isinstance(payload, Exception):
            raise payload
        return list(payload)

    def fetch_tencent(self, symbol: str, scale: int, count: int = 800) -> list[list]:
        self.calls.append(("tencent", symbol, scale, count))
        payload = self.tencent.get((symbol, scale), [])
        if isinstance(payload, Exception):
            raise payload
        return list(payload)

    def fetch_baostock(
        self, symbol: str, scale: int, start: date, end: date,
    ) -> list[list[str]]:
        self.calls.append(("baostock", symbol, scale, start, end))
        payload = self.baostock.get((symbol, scale), [])
        if isinstance(payload, Exception):
            raise payload
        return list(payload)


def _sina_row(**over) -> dict:
    row = {
        "day": "2026-12-22 09:31:00",
        "open": "1516.100",
        "high": "1516.270",
        "low": "1515.080",
        "close": "1515.080",
        "volume": "13000",
        "amount": "19706389.0000",
    }
    row.update(over)
    return row


def _provider(client: _FakeClient | None = None) -> tuple[CnFreeMinuteProvider, _FakeClient]:
    fake = client or _FakeClient()
    return CnFreeMinuteProvider(client=fake), fake


def test_symbol_and_freq_mapping():
    assert sina_symbol("600519.SH") == "sh600519"
    assert sina_symbol("002456.SZ") == "sz002456"
    assert baostock_symbol("600519.SH") == "sh.600519"
    assert parse_freq("1m") == 1
    assert parse_freq("15") == 15
    assert parse_baostock_time("20250102093500000") == datetime(2025, 1, 2, 9, 35)


def test_sina_one_minute_maps_shares_to_lots_and_beijing_wallclock():
    provider, fake = _provider()
    fake.sina[("600519.SH", 1)] = [_sina_row()]
    frame = provider.get_minute(["600519.SH"], None, None, freq="1m")
    assert frame.height == 1
    row = frame.to_dicts()[0]
    assert row["symbol"] == "600519.SH"
    assert row["datetime"] == datetime(2026, 12, 22, 9, 31)
    assert row["close"] == pytest.approx(1515.080)
    # 新浪 volume 为股，契约为手
    assert row["volume"] == pytest.approx(130.0)
    assert row["amount"] == pytest.approx(19706389.0)
    # 自验: amount / volume(手) / 100 ≈ 成交价
    assert row["amount"] / row["volume"] / 100 == pytest.approx(1515.876, rel=1e-3)
    assert fake.calls[0][0] == "sina"
    assert all(call[0] != "baostock" for call in fake.calls)


def test_tencent_fallback_keeps_lots_and_null_amount():
    from app.plugins.cn_free_minute.client import MinuteSourceError

    provider, fake = _provider()
    fake.sina[("002456.SZ", 1)] = MinuteSourceError("sina down")
    fake.tencent[("002456.SZ", 1)] = [[
        "202612220931", "5.91", "5.92", "5.92", "5.91", "1587.00", {}, "0.40",
    ]]
    frame = provider.get_minute(["002456.SZ"], None, None, freq="1m")
    row = frame.to_dicts()[0]
    assert row["symbol"] == "002456.SZ"
    assert row["datetime"] == datetime(2026, 12, 22, 9, 31)
    assert row["close"] == pytest.approx(5.92)
    assert row["high"] == pytest.approx(5.92)
    assert row["low"] == pytest.approx(5.91)
    # 腾讯分钟量实测已是手，不再 /100
    assert row["volume"] == pytest.approx(1587.0)
    assert row["amount"] is None


def test_five_minute_prefers_baostock_history_and_sina_today(monkeypatch):
    provider, fake = _provider()
    monkeypatch.setattr(
        "app.plugins.cn_free_minute.provider.cn_today", lambda: date(2026, 12, 22),
    )
    fake.baostock[("600519.SH", 5)] = [[
        "2026-12-21", "20261221150000000", "sh.600519",
        "1504.4500", "1504.8300", "1500.9300", "1500.9300",
        "65747", "98792183.0000", "3",
    ]]
    fake.sina[("600519.SH", 5)] = [_sina_row(
        day="2026-12-22 09:35:00", volume="44160", amount="63581290.1328",
        open="1438.190", high="1441.950", low="1437.590", close="1439.880",
    )]
    frame = provider.get_minute(
        ["600519.SH"],
        datetime(2026, 12, 21, 9, 30),
        datetime(2026, 12, 22, 15, 0),
        freq="5m",
    )
    assert frame.height == 2
    first, second = frame.sort("datetime").to_dicts()
    assert first["datetime"] == datetime(2026, 12, 21, 15, 0)
    assert first["volume"] == pytest.approx(657.47)
    assert second["datetime"] == datetime(2026, 12, 22, 9, 35)
    assert second["volume"] == pytest.approx(441.60)
    sources = [call[0] for call in fake.calls]
    assert "baostock" in sources and "sina" in sources


def test_one_minute_does_not_call_baostock():
    provider, fake = _provider()
    fake.sina[("600519.SH", 1)] = [_sina_row()]
    provider.get_minute(["600519.SH"], None, None, freq="1m")
    assert all(call[0] != "baostock" for call in fake.calls)


def test_empty_sina_and_tencent_returns_empty_frame():
    provider, _fake = _provider()
    frame = provider.get_minute(["600519.SH"], None, None, freq="1m")
    assert frame.is_empty()
    assert list(frame.columns) == [
        "symbol", "datetime", "open", "high", "low", "close", "volume", "amount",
    ]


def test_both_recent_sources_fail_raise_provider_error():
    from app.plugins.cn_free_minute.client import MinuteSourceError

    provider, fake = _provider()
    fake.sina[("600519.SH", 1)] = MinuteSourceError("sina down")
    fake.tencent[("600519.SH", 1)] = MinuteSourceError("tencent down")
    with pytest.raises(ProviderRequestError, match="sina down"):
        provider.get_minute(["600519.SH"], None, None, freq="1m")


def test_window_filter_and_unsupported_symbol_skipped():
    provider, fake = _provider()
    fake.sina[("600519.SH", 1)] = [
        _sina_row(day="2026-12-22 09:31:00"),
        _sina_row(day="2026-12-22 09:32:00", close="1516.000"),
    ]
    frame = provider.get_minute(
        ["600519", "600519.SH"],
        datetime(2026, 12, 22, 9, 32),
        datetime(2026, 12, 22, 9, 32),
        freq="1m",
    )
    assert frame.height == 1
    assert frame["datetime"][0] == datetime(2026, 12, 22, 9, 32)


def test_intraday_batch_keeps_today_tail(monkeypatch):
    provider, fake = _provider()
    monkeypatch.setattr(
        "app.plugins.cn_free_minute.provider.cn_today", lambda: date(2026, 12, 22),
    )
    fake.sina[("600519.SH", 1)] = [
        _sina_row(day="2026-12-21 15:00:00"),
        _sina_row(day="2026-12-22 09:31:00"),
        _sina_row(day="2026-12-22 09:32:00"),
        _sina_row(day="2026-12-22 09:33:00"),
    ]
    frame = provider.get_intraday_batch(["600519.SH"], count=2)
    assert frame.height == 2
    assert frame["datetime"].to_list() == [
        datetime(2026, 12, 22, 9, 32),
        datetime(2026, 12, 22, 9, 33),
    ]


def test_dataset_declaration_and_history_days():
    provider, _ = _provider()
    assert set(provider.config.datasets) == {"minute", "full_minute"}
    assert provider.minute_history_days == 5
    assert provider.minute_freqs == ("1m", "5m", "15m", "30m", "60m")
    assert "daily" not in provider.config.datasets


def test_unsupported_dataset_and_freq():
    provider, _ = _provider()
    out = provider.test_dataset("daily")
    assert "error" in out
    with pytest.raises(ProviderRequestError, match="不支持的分钟周期"):
        provider.get_minute(["600519.SH"], None, None, freq="2m")


def test_availability_requires_baostock(monkeypatch):
    monkeypatch.setattr(
        "app.plugins.cn_free_minute.provider.availability",
        availability,
    )
    ok, reason = availability()
    assert ok is True
    assert reason == "ok"


def test_iter_minute_reports_progress_and_bounds_frames():
    provider, fake = _provider()
    fake.sina[("600519.SH", 1)] = [_sina_row()]
    fake.sina[("002456.SZ", 1)] = [_sina_row(day="2026-12-22 09:31:00", close="5.92")]
    progress: list[tuple[int, int]] = []
    frames = list(provider.iter_minute(
        ["600519.SH", "002456.SZ"], None, None, freq="1m",
        on_chunk_done=lambda cur, total: progress.append((cur, total)),
    ))
    assert progress == [(1, 2), (2, 2)]
    assert len(frames) == 2
    assert all(isinstance(frame, pl.DataFrame) and frame.height == 1 for frame in frames)
