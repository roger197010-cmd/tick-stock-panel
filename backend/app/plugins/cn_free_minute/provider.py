"""免费分钟 K Provider：1 分钟走新浪/腾讯；5/15/30/60 历史走 BaoStock。

工作台同步入口固定请求 freq=1m，因此落盘窗口由新浪 1 分钟深度决定。
BaoStock 无 1 分钟、且不含当天，只在调用方请求 5/15/30/60 时使用。
成交量契约为手：新浪与 BaoStock 返回股，插件内 /100；腾讯分钟量实测已是手。
价格为不复权原始价。datetime 为北京墙钟 naive。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

import polars as pl

from app.data_providers.base import ProviderRequestError
from app.data_providers.minute_normalizer import CANONICAL_MINUTE_COLS
from app.data_providers.minute_stream import RequestPacer
from app.market_time import cn_now, cn_today
from app.plugins.cn_free_minute.client import (
    FreeMinuteClient,
    MinuteSourceError,
    canonical_symbol,
    parse_baostock_time,
    parse_freq,
)

logger = logging.getLogger(__name__)

_DATASETS = ("minute", "full_minute")
_HTTP_RPM = 80
_EMPTY = pl.DataFrame(schema={
    "symbol": pl.Utf8,
    "datetime": pl.Datetime("us"),
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "close": pl.Float64,
    "volume": pl.Float64,
    "amount": pl.Float64,
})


def availability() -> tuple[bool, str]:
    try:
        import baostock  # noqa: F401
    except ImportError:
        return False, "缺少 baostock 依赖"
    return True, "ok"


@dataclass
class _Config:
    name: str = "cn_free_minute"
    display_name: str = "免费分钟K"
    datasets: dict = field(default_factory=lambda: dict.fromkeys(_DATASETS))
    path: None = None
    builtin: bool = True


class CnFreeMinuteProvider:
    name = "cn_free_minute"
    builtin = True
    minute_history_days = 5
    minute_freqs = ("1m", "5m", "15m", "30m", "60m")

    def __init__(self, client: FreeMinuteClient | None = None) -> None:
        self.config = _Config()
        self._client = client
        self._owns_client = client is None
        self._pacer = RequestPacer()

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()
        self._client = None

    def _get_client(self) -> FreeMinuteClient:
        if self._client is None:
            self._client = FreeMinuteClient()
        return self._client

    def get_minute(
        self,
        symbols: list[str],
        start_time: datetime | None,
        end_time: datetime | None,
        asset_type: str = "stock",
        on_chunk_done: Callable[[int, int], None] | None = None,
        freq: str = "1m",
    ) -> pl.DataFrame:
        frames = [
            frame for frame in self.iter_minute(
                symbols, start_time, end_time,
                asset_type=asset_type, freq=freq, on_chunk_done=on_chunk_done,
            )
            if not frame.is_empty()
        ]
        if not frames:
            return _EMPTY.clone()
        return pl.concat(frames, how="diagonal_relaxed")

    def iter_minute(
        self,
        symbols: list[str],
        start_time: datetime | None,
        end_time: datetime | None,
        asset_type: str = "stock",
        freq: str = "1m",
        on_chunk_done: Callable[[int, int], None] | None = None,
    ) -> Iterator[pl.DataFrame]:
        del asset_type  # 数据集级能力；股票/ETF/指数都按同一分钟契约返回
        try:
            minutes = parse_freq(freq)
        except MinuteSourceError as exc:
            raise ProviderRequestError(str(exc)) from exc
        cleaned = [_safe_symbol(s) for s in symbols]
        total = max(len(cleaned), 1)
        if not cleaned:
            if on_chunk_done:
                on_chunk_done(1, 1)
            return
        start = _as_naive(start_time)
        end = _as_naive(end_time)
        for index, symbol in enumerate(cleaned, start=1):
            if symbol is None:
                if on_chunk_done:
                    on_chunk_done(index, total)
                continue
            try:
                frame = self._minute_one(symbol, minutes, start, end)
            except MinuteSourceError as exc:
                raise ProviderRequestError(str(exc)) from exc
            if on_chunk_done:
                on_chunk_done(index, total)
            if not frame.is_empty():
                yield frame

    def get_intraday_batch(
        self, symbols: list[str], count: int = 300, asset_type: str = "stock",
    ) -> pl.DataFrame:
        today = cn_today()
        start = datetime.combine(today, time(9, 25))
        end = datetime.combine(today, time(15, 5))
        frame = self.get_minute(
            symbols, start, end, asset_type=asset_type, freq="1m",
        )
        if frame.is_empty() or count <= 0:
            return frame
        return (
            frame.sort(["symbol", "datetime"])
            .group_by("symbol", maintain_order=True)
            .tail(count)
        )

    def test_dataset(self, dataset: str, symbols: list[str] | None = None) -> dict:
        if dataset not in _DATASETS:
            return {
                "provider": self.name,
                "dataset": dataset,
                "rows": 0,
                "error": f"免费分钟K插件未接入 {dataset} 数据集",
            }
        sample = [_safe_symbol(s) for s in (symbols or ["600519.SH"])]
        sample = [s for s in sample if s][:2] or ["600519.SH"]
        try:
            frame = self.get_minute(sample, None, None, freq="1m")
        except (MinuteSourceError, ProviderRequestError) as exc:
            return {"provider": self.name, "dataset": dataset, "rows": 0, "error": str(exc)}
        preview = frame.tail(5).to_dicts()
        for row in preview:
            value = row.get("datetime")
            if isinstance(value, datetime):
                row["datetime"] = value.isoformat(sep=" ")
        return {
            "provider": self.name,
            "dataset": dataset,
            "rows": frame.height,
            "columns": list(frame.columns),
            "preview": preview,
        }

    def _minute_one(
        self,
        symbol: str,
        minutes: int,
        start: datetime | None,
        end: datetime | None,
    ) -> pl.DataFrame:
        if minutes == 1:
            rows = self._fetch_recent(symbol, 1)
        else:
            rows = self._fetch_coarse(symbol, minutes, start, end)
        frame = _rows_to_frame(rows)
        return _filter_window(frame, start, end)

    def _fetch_recent(self, symbol: str, minutes: int) -> list[dict]:
        errors: list[str] = []
        try:
            self._pace()
            sina_rows = self._get_client().fetch_sina(symbol, minutes)
            mapped = [_map_sina_row(symbol, row) for row in sina_rows]
            mapped = [row for row in mapped if row is not None]
            if mapped:
                return mapped
        except MinuteSourceError as exc:
            errors.append(str(exc))
            logger.warning("sina minute failed for %s: %s", symbol, exc)
        try:
            self._pace()
            tencent_rows = self._get_client().fetch_tencent(symbol, minutes)
            mapped = [_map_tencent_row(symbol, row) for row in tencent_rows]
            mapped = [row for row in mapped if row is not None]
            if mapped:
                return mapped
        except MinuteSourceError as exc:
            errors.append(str(exc))
            logger.warning("tencent minute failed for %s: %s", symbol, exc)
        if errors:
            raise MinuteSourceError("; ".join(errors))
        return []

    def _fetch_coarse(
        self,
        symbol: str,
        minutes: int,
        start: datetime | None,
        end: datetime | None,
    ) -> list[dict]:
        today = cn_today()
        start_day = (start.date() if start else today - timedelta(days=400))
        end_day = (end.date() if end else today)
        history_end = min(end_day, today - timedelta(days=1))
        merged: dict[datetime, dict] = {}
        errors: list[str] = []
        if start_day <= history_end:
            try:
                self._pace()
                raw = self._get_client().fetch_baostock(
                    symbol, minutes, start_day, history_end,
                )
                for item in raw:
                    row = _map_baostock_row(symbol, item)
                    if row is not None:
                        merged[row["datetime"]] = row
            except MinuteSourceError as exc:
                errors.append(str(exc))
                logger.warning("baostock minute failed for %s: %s", symbol, exc)
        try:
            recent = self._fetch_recent(symbol, minutes)
            for row in recent:
                merged[row["datetime"]] = row
        except MinuteSourceError as exc:
            errors.append(str(exc))
            if not merged:
                raise MinuteSourceError("; ".join(errors)) from exc
            logger.warning("recent coarse minute failed for %s: %s", symbol, exc)
        if not merged and errors:
            raise MinuteSourceError("; ".join(errors))
        return [merged[key] for key in sorted(merged)]

    def _pace(self) -> None:
        self._pacer.wait(self.name, _HTTP_RPM)


def _safe_symbol(symbol: str) -> str | None:
    try:
        return canonical_symbol(symbol)
    except MinuteSourceError:
        logger.warning("skip unsupported minute symbol %s", symbol)
        return None


def _as_naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(cn_now().tzinfo).replace(tzinfo=None)
    return value


def _to_float(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    return number


def _shares_to_lots(volume: float | None) -> float | None:
    if volume is None:
        return None
    return volume / 100.0


def _map_sina_row(symbol: str, row: dict) -> dict | None:
    stamp = _parse_datetime(row.get("day"))
    open_, high, low, close = (_to_float(row.get(k)) for k in ("open", "high", "low", "close"))
    if stamp is None or None in {open_, high, low, close}:
        return None
    volume = _shares_to_lots(_to_float(row.get("volume")))
    amount = _to_float(row.get("amount"))
    return {
        "symbol": symbol,
        "datetime": stamp,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "amount": amount,
    }


def _map_tencent_row(symbol: str, row: list) -> dict | None:
    # 实测: [YYYYMMDDHHMM, open, close, high, low, volume(手), {}, 换手相关]
    if len(row) < 6:
        return None
    stamp = _parse_tencent_time(row[0])
    open_, close, high, low = (_to_float(row[i]) for i in range(1, 5))
    if stamp is None or None in {open_, high, low, close}:
        return None
    return {
        "symbol": symbol,
        "datetime": stamp,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": _to_float(row[5]),
        "amount": None,
    }


def _map_baostock_row(symbol: str, row: list[str]) -> dict | None:
    if len(row) < 9:
        return None
    stamp = parse_baostock_time(row[1])
    open_, high, low, close = (_to_float(row[i]) for i in range(3, 7))
    if stamp is None or None in {open_, high, low, close}:
        return None
    return {
        "symbol": symbol,
        "datetime": stamp,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": _shares_to_lots(_to_float(row[7])),
        "amount": _to_float(row[8]),
    }


def _parse_datetime(value) -> datetime | None:
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _parse_tencent_time(value) -> datetime | None:
    text = str(value or "").strip()
    if len(text) < 12 or not text[:12].isdigit():
        return None
    try:
        return datetime.strptime(text[:12], "%Y%m%d%H%M")
    except ValueError:
        return None


def _rows_to_frame(rows: list[dict]) -> pl.DataFrame:
    if not rows:
        return _EMPTY.clone()
    frame = pl.DataFrame(rows)
    return frame.select(
        pl.col("symbol").cast(pl.Utf8),
        pl.col("datetime").cast(pl.Datetime("us")),
        pl.col("open").cast(pl.Float64),
        pl.col("high").cast(pl.Float64),
        pl.col("low").cast(pl.Float64),
        pl.col("close").cast(pl.Float64),
        pl.col("volume").cast(pl.Float64),
        pl.col("amount").cast(pl.Float64),
    ).select(CANONICAL_MINUTE_COLS)


def _filter_window(
    frame: pl.DataFrame, start: datetime | None, end: datetime | None,
) -> pl.DataFrame:
    if frame.is_empty():
        return frame
    if start is not None:
        frame = frame.filter(pl.col("datetime") >= start)
    if end is not None:
        frame = frame.filter(pl.col("datetime") <= end)
    return frame
