"""5/15/30/60 分钟 K 的独立落盘与读取。

工作台事实层 `kline_minute` 仍只存 1 分钟，供分时、缺口体检和分钟策略使用。
免费源没有长历史 1 分钟时，粗周期写入独立目录，图表按周期读取，避免把
5 分钟棒误当成 1 分钟。
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from pathlib import Path

import polars as pl

from app.data_providers.minute_normalizer import CANONICAL_MINUTE_COLS
from app.market_time import CN_TZ, cn_now, cn_today
from app.services.minute_adjust import apply_minute_adjustment, minute_basis_is_raw

logger = logging.getLogger(__name__)

COARSE_PERIODS = (5, 15, 30, 60)
COARSE_FREQS = tuple(f"{period}m" for period in COARSE_PERIODS)
# BaoStock 实测可回溯到 2025 年初；按自然日留足窗口，由源返回实际交易日。
COARSE_HISTORY_CALENDAR_DAYS = 800
_MORNING_START = 9 * 60 + 30
_AFTERNOON_START = 13 * 60


def coarse_dir(data_dir: Path, asset_type: str, period: int) -> Path:
    prefix = "kline_etf_minute" if asset_type == "etf" else "kline_minute"
    return data_dir / f"{prefix}_{period}"


def provider_coarse_freqs(provider: object) -> tuple[str, ...]:
    freqs = getattr(provider, "minute_freqs", ())
    return tuple(freq for freq in freqs if freq in COARSE_FREQS)


def sync_coarse_minute(
    symbols: list[str],
    repo,
    *,
    asset_type: str = "stock",
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    on_chunk_done=None,
) -> int:
    """若当前分钟源声明了粗周期，则拉取并写入独立分区。返回写入行数。"""
    if not symbols or asset_type not in {"stock", "etf"}:
        return 0
    from app.services import kline_sync

    provider_name = kline_sync._selected_minute_provider_name()
    provider, fallback, err = kline_sync._resolve_minute_provider(provider_name)
    if fallback or err or provider is None:
        return 0
    freqs = provider_coarse_freqs(provider)
    if not freqs:
        return 0

    now = cn_now()
    end = end_time or now
    start = start_time or datetime.combine(
        cn_today() - timedelta(days=COARSE_HISTORY_CALENDAR_DAYS), time(9, 25), CN_TZ,
    )
    written = 0
    for freq in freqs:
        period = int(freq.rstrip("m"))
        frames: list[pl.DataFrame] = []

        def _collect(frame: pl.DataFrame, *, bucket=frames) -> None:
            if not frame.is_empty():
                bucket.append(frame)

        try:
            kline_sync.sync_minute_batch(
                symbols,
                start_time=start,
                end_time=end,
                on_chunk_done=on_chunk_done,
                on_segment=_collect,
                asset_type=asset_type,
                freq=freq,
            )
        except Exception as exc:  # noqa: BLE001 — 粗周期失败不回滚已写入的 1 分钟
            logger.warning("coarse minute sync %s failed: %s", freq, exc)
            continue
        if not frames:
            continue
        incoming = pl.concat(frames, how="diagonal_relaxed")
        incoming = _normalize_coarse_frame(incoming)
        if incoming.is_empty():
            continue
        folder = coarse_dir(repo.store.data_dir, asset_type, period)
        folder.mkdir(parents=True, exist_ok=True)
        with repo._write_lock:
            written += kline_sync._write_minute_partition(incoming, folder)
    return written


def read_coarse_range(
    repo,
    symbol: str,
    start: date,
    end: date,
    period: int,
    asset_type: str = "stock",
) -> pl.DataFrame:
    if period not in COARSE_PERIODS:
        return pl.DataFrame()
    folder = coarse_dir(repo.store.data_dir, asset_type, period)
    files = sorted(folder.glob("date=*/part.parquet")) if folder.exists() else []
    files = [
        path for path in files
        if start.isoformat() <= path.parent.name.removeprefix("date=") <= end.isoformat()
    ]
    if not files:
        return pl.DataFrame()
    try:
        frame = (
            pl.scan_parquet(files, glob=False)
            .filter(
                (pl.col("symbol") == symbol)
                & (pl.col("datetime").dt.date() >= start)
                & (pl.col("datetime").dt.date() <= end)
            )
            .sort("datetime")
            .collect()
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("coarse minute read failed (%sm): %s", period, exc)
        return pl.DataFrame()
    if frame.is_empty() or not minute_basis_is_raw(repo.store.data_dir):
        return frame
    try:
        return apply_minute_adjustment(frame, repo.store.data_dir, asset_type)
    except Exception as exc:  # noqa: BLE001
        logger.warning("coarse minute adjust failed (%sm): %s", period, exc)
        return frame


def resample_minute_frame(frame: pl.DataFrame, period: int) -> pl.DataFrame:
    """把 1 分钟帧聚合成指定分钟周期，桶终点与前端分时重采样一致。"""
    if frame.is_empty() or period <= 1:
        return frame
    rows = []
    for row in frame.sort("datetime").iter_rows(named=True):
        stamp = row.get("datetime")
        if not isinstance(stamp, datetime):
            continue
        slot = _bucket_end(stamp, period)
        if slot is None:
            continue
        rows.append({**row, "_bucket": slot})
    if not rows:
        return pl.DataFrame()
    grouped: dict[datetime, list[dict]] = {}
    for row in rows:
        grouped.setdefault(row["_bucket"], []).append(row)
    out = []
    symbol = rows[0]["symbol"]
    for bucket in sorted(grouped):
        bars = grouped[bucket]
        amount_vals = [bar.get("amount") for bar in bars]
        has_amount = all(isinstance(v, (int, float)) and v == v for v in amount_vals)
        out.append({
            "symbol": symbol,
            "datetime": bucket,
            "open": bars[0]["open"],
            "high": max(bar["high"] for bar in bars),
            "low": min(bar["low"] for bar in bars),
            "close": bars[-1]["close"],
            "volume": sum(float(bar.get("volume") or 0) for bar in bars),
            "amount": sum(float(v) for v in amount_vals) if has_amount else None,
        })
    return pl.DataFrame(out).select(CANONICAL_MINUTE_COLS)


def build_period_sessions_frame(
    repo,
    symbol: str,
    start: date,
    end: date,
    period: int,
    asset_type: str,
    one_minute: pl.DataFrame,
) -> pl.DataFrame:
    """粗周期优先读独立库；缺日用当日 1 分钟重采样补齐。"""
    coarse = read_coarse_range(repo, symbol, start, end, period, asset_type)
    parts: list[pl.DataFrame] = []
    coarse_dates = set()
    if not coarse.is_empty() and "datetime" in coarse.columns:
        coarse_dates = set(coarse["datetime"].dt.date().unique().to_list())
        parts.append(coarse)
    if not one_minute.is_empty() and "datetime" in one_minute.columns:
        missing = one_minute.filter(~pl.col("datetime").dt.date().is_in(list(coarse_dates)))
        if not missing.is_empty():
            filled = []
            missing = missing.with_columns(pl.col("datetime").dt.date().alias("_trade_date"))
            for day_df in missing.partition_by("_trade_date"):
                filled.append(resample_minute_frame(day_df.drop("_trade_date"), period))
            filled = [item for item in filled if not item.is_empty()]
            if filled:
                parts.append(pl.concat(filled, how="diagonal_relaxed"))
    if not parts:
        return pl.DataFrame()
    return pl.concat(parts, how="diagonal_relaxed").sort("datetime")


def _normalize_coarse_frame(frame: pl.DataFrame) -> pl.DataFrame:
    keep = [col for col in CANONICAL_MINUTE_COLS if col in frame.columns]
    if set(CANONICAL_MINUTE_COLS) - {"amount"} - set(keep):
        return pl.DataFrame()
    out = frame.select(keep)
    if "amount" not in out.columns:
        out = out.with_columns(pl.lit(None, dtype=pl.Float64).alias("amount"))
    return out.select(CANONICAL_MINUTE_COLS).drop_nulls(["symbol", "datetime"])


def _bucket_end(stamp: datetime, period: int) -> datetime | None:
    minutes = stamp.hour * 60 + stamp.minute
    if _MORNING_START <= minutes <= 11 * 60 + 30:
        base = _MORNING_START
        offset = minutes - base
    elif _AFTERNOON_START <= minutes <= 15 * 60:
        base = _AFTERNOON_START
        offset = minutes - base
    else:
        return None
    bucket_offset = 1 if offset == 0 else offset
    bucket_idx = (bucket_offset - 1) // period
    end_offset = min(120, (bucket_idx + 1) * period)
    end_total = base + end_offset
    return stamp.replace(hour=end_total // 60, minute=end_total % 60, second=0, microsecond=0)
