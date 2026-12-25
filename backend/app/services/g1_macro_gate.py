"""G1 macro trend master gate: T-1 SSE Composite vs MA60, zero lookahead."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

SSE_SYMBOL = "000001.SH"
MA_WINDOW = 60
LABEL_BELOW = "大盘在 60 日线下：空仓不开新仓"
LABEL_ABOVE = "大盘在 60 日线上：允许按信号开仓"
LABEL_UNAVAILABLE = "G1 数据不足：未启用宏观闸门"
MAIN_BOARD_SCOPE = "主板 60/00；创业板/科创板默认不纳入日线自动选股"


def _as_date(value: object) -> date | None:
    if isinstance(value, date):
        return value
    if value is None:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def closes_from_frame(df: pl.DataFrame | None) -> dict[date, float]:
    if df is None or df.is_empty() or "date" not in df.columns or "close" not in df.columns:
        return {}
    out: dict[date, float] = {}
    for row in df.select(["date", "close"]).iter_rows(named=True):
        d = _as_date(row["date"])
        close = row["close"]
        if d is None or close is None:
            continue
        try:
            out[d] = float(close)
        except (TypeError, ValueError):
            continue
    return out


def load_sse_closes(repo=None, data_dir: Path | None = None, *, end: date | None = None) -> dict[date, float]:
    start = date(1990, 12, 19)
    stop = end or date.today()
    if repo is not None:
        try:
            df = repo.get_index_daily(SSE_SYMBOL, start, stop, columns=["date", "close"])
            closes = closes_from_frame(df)
            if closes:
                return closes
        except Exception:  # noqa: BLE001
            pass
    root = Path(data_dir) if data_dir is not None else None
    if root is None:
        return {}
    frames: list[pl.DataFrame] = []
    for dirname in ("kline_index_daily", "kline_index_enriched"):
        folder = root / dirname
        if not folder.exists():
            continue
        try:
            lf = pl.scan_parquet(str(folder / "**" / "*.parquet"))
            names = lf.collect_schema().names()
            cols = [c for c in ("symbol", "date", "close") if c in names]
            if "date" not in cols or "close" not in cols:
                continue
            df = lf.select(cols).collect()
            if "symbol" in df.columns:
                df = df.filter(pl.col("symbol") == SSE_SYMBOL)
            frames.append(df)
        except Exception:  # noqa: BLE001
            continue
    if not frames:
        return {}
    return closes_from_frame(pl.concat(frames, how="diagonal_relaxed"))


def evaluate_g1(closes: dict[date, float], as_of: date) -> dict[str, Any]:
    """Evaluate the gate for trading day `as_of` using only T-1 and earlier closes."""
    prior_dates = sorted(d for d in closes if d < as_of)
    payload: dict[str, Any] = {
        "as_of": as_of.isoformat(),
        "symbol": SSE_SYMBOL,
        "available": False,
        "allow_new_entries": True,
        "new_slots": None,
        "label": LABEL_UNAVAILABLE,
        "t_minus_1": None,
        "t_minus_1_close": None,
        "ma60": None,
        "main_board_scope": MAIN_BOARD_SCOPE,
    }
    if len(prior_dates) < MA_WINDOW:
        return payload
    window = prior_dates[-MA_WINDOW:]
    t1 = window[-1]
    ma60 = sum(closes[d] for d in window) / MA_WINDOW
    close = closes[t1]
    allow = close > ma60
    payload.update({
        "available": True,
        "allow_new_entries": allow,
        "new_slots": None if allow else 0,
        "label": LABEL_ABOVE if allow else LABEL_BELOW,
        "t_minus_1": t1.isoformat(),
        "t_minus_1_close": close,
        "ma60": ma60,
    })
    return payload


def g1_status(as_of: date, *, repo=None, data_dir: Path | None = None, closes: dict[date, float] | None = None) -> dict[str, Any]:
    series = closes if closes is not None else load_sse_closes(repo, data_dir, end=as_of)
    return evaluate_g1(series, as_of)


def g1_entry_mask(
    timestamp_labels: Sequence[str],
    closes: dict[date, float],
) -> np.ndarray:
    """True = new entries allowed on that session. Missing history stays open."""
    mask = np.ones(len(timestamp_labels), dtype=bool)
    if not closes:
        return mask
    for i, label in enumerate(timestamp_labels):
        as_of = _as_date(label)
        if as_of is None:
            continue
        status = evaluate_g1(closes, as_of)
        if status["available"] and not status["allow_new_entries"]:
            mask[i] = False
    return mask


def is_main_board_symbol(symbol: str) -> bool:
    code = str(symbol).split(".")[0]
    return code.startswith("60") or code.startswith("00")
