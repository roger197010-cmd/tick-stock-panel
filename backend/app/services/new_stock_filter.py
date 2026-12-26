"""Exclude newly listed stocks by trading-day age.

`exclude_new_days` counts actual trading days from listing_date through as_of,
inclusive of the listing day when it is a trading day.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime
from types import MappingProxyType

import numpy as np
import polars as pl

from app.price_limits import parse_listing_date

DEFAULT_EXCLUDE_NEW_DAYS = 60


def _as_date(value: object) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return parse_listing_date(value)


def listed_trading_days(
    listing: date | None,
    as_of: date,
    trading_dates: Sequence[date],
) -> int | None:
    """Return listed trading-day count, or None when listing_date is unknown."""
    if listing is None:
        return None
    if listing > as_of:
        return 0
    dates = [d for d in trading_dates if listing <= d <= as_of]
    if dates:
        if trading_dates and min(trading_dates) > listing and len(dates) < DEFAULT_EXCLUDE_NEW_DAYS:
            span = (as_of - listing).days
            if span >= DEFAULT_EXCLUDE_NEW_DAYS * 1.6:
                return DEFAULT_EXCLUDE_NEW_DAYS
        return len(dates)
    # Calendar missing the listing window: if listing is far enough before the
    # first known session, treat as seasoned; otherwise count available sessions.
    if trading_dates and min(trading_dates) > listing:
        span = (as_of - listing).days
        if span >= DEFAULT_EXCLUDE_NEW_DAYS * 1.6:
            return DEFAULT_EXCLUDE_NEW_DAYS
    return 0


def attach_listing_dates(df: pl.DataFrame, instruments: pl.DataFrame | None) -> pl.DataFrame:
    if df.is_empty() or instruments is None or instruments.is_empty():
        return df
    if "symbol" not in df.columns:
        return df
    if "listing_date" in df.columns:
        return df
    if "listing_date" not in instruments.columns or "symbol" not in instruments.columns:
        return df
    listing = instruments.select(
        pl.col("symbol"),
        pl.col("listing_date").cast(pl.Date, strict=False).alias("listing_date"),
    ).unique(subset=["symbol"], keep="last")
    return df.join(listing, on="symbol", how="left")


def new_stock_keep_expr(
    df: pl.DataFrame,
    exclude_new_days: int,
    *,
    trading_dates: Sequence[date] | None = None,
    as_of: date | None = None,
) -> pl.Expr | None:
    """Keep rows whose listing age is at least `exclude_new_days` trading days."""
    if exclude_new_days <= 0 or "listing_date" not in df.columns:
        return None
    dates = list(trading_dates or [])
    if not dates and "date" in df.columns:
        dates = [_as_date(v) for v in df["date"].unique().to_list()]
        dates = [d for d in dates if d is not None]
    listing_col = pl.col("listing_date").cast(pl.Date, strict=False)
    if "date" in df.columns:
        as_of_col = pl.col("date").cast(pl.Date, strict=False)
    elif as_of is not None:
        as_of_col = pl.lit(as_of)
    else:
        return listing_col.is_null()

    # Unknown listing dates stay eligible; proven seasoning uses trading days.
    if dates:
        date_list = sorted({d for d in dates if d is not None})
        # Map each as_of to the count of sessions in [listing, as_of].
        # Implemented as a join-free expression via calendar ordinals of known sessions.
        session_index = {d: i for i, d in enumerate(date_list)}

        def _count(listing_value, as_of_value) -> bool:
            listing_d = _as_date(listing_value)
            as_of_d = _as_date(as_of_value) or as_of
            if listing_d is None or as_of_d is None:
                return True
            n = listed_trading_days(listing_d, as_of_d, date_list)
            if n is None:
                return True
            # If the loaded calendar starts after listing, listed_trading_days may
            # under-count. Fall back to session index span when as_of is in calendar.
            if n < exclude_new_days and date_list and listing_d < date_list[0]:
                idx = session_index.get(as_of_d)
                if idx is not None and idx + 1 >= exclude_new_days:
                    return True
            return n >= exclude_new_days

        return pl.struct([
            pl.col("listing_date"),
            as_of_col.alias("_as_of"),
        ]).map_elements(
            lambda row: _count(row["listing_date"], row["_as_of"]),
            return_dtype=pl.Boolean,
        )
    return listing_col.is_null() | (
        (as_of_col - listing_col).dt.total_days() >= int(exclude_new_days * 1.6)
    )


def apply_exclude_new_days(
    df: pl.DataFrame,
    exclude_new_days: int | None,
    *,
    instruments: pl.DataFrame | None = None,
    trading_dates: Sequence[date] | None = None,
    as_of: date | None = None,
) -> pl.DataFrame:
    if df.is_empty() or not exclude_new_days:
        return df
    work = attach_listing_dates(df, instruments)
    expr = new_stock_keep_expr(
        work, int(exclude_new_days), trading_dates=trading_dates, as_of=as_of,
    )
    if expr is None:
        return work
    return work.filter(expr)


def attach_listing_ordinal_to_matrix(market, panel=None, instruments=None):
    """Ensure matrix.fields contains listing_ordinal so exclude_new_days can run."""
    if market is None:
        return market
    fields = dict(getattr(market, "fields", {}) or {})
    if "listing_ordinal" in fields:
        return market
    source = instruments
    if (source is None or getattr(source, "is_empty", lambda: True)()) and panel is not None:
        columns = getattr(panel, "columns", [])
        if "symbol" in columns and "listing_date" in columns:
            source = panel.select(["symbol", "listing_date"]).unique(subset=["symbol"], keep="last")
    ordinals = listing_ordinals(list(market.symbols), source)
    rows = len(market.timestamp_labels)
    cols = len(market.symbols)
    array = np.broadcast_to(
        np.asarray(ordinals, dtype=np.float32).reshape(1, -1),
        (rows, cols),
    ).copy()
    array.flags.writeable = False
    fields["listing_ordinal"] = array
    return replace(market, fields=MappingProxyType(fields))


def listing_ordinals(symbols: Sequence[str], instruments: pl.DataFrame | None) -> list[int]:
    out = [0] * len(symbols)
    if instruments is None or instruments.is_empty() or "listing_date" not in instruments.columns:
        return out
    by_symbol = {
        str(row["symbol"]): parse_listing_date(row.get("listing_date"))
        for row in instruments.unique(subset=["symbol"]).iter_rows(named=True)
    }
    for i, symbol in enumerate(symbols):
        listing = by_symbol.get(str(symbol))
        out[i] = listing.toordinal() if listing is not None else 0
    return out


def new_stock_matrix_mask(
    timestamp_labels: Sequence[str],
    listing_ordinal: Sequence[int],
    exclude_new_days: int,
) -> list[list[bool]]:
    dates = [date.fromisoformat(str(label)[:10]) for label in timestamp_labels]
    mask: list[list[bool]] = []
    for t, as_of in enumerate(dates):
        row: list[bool] = []
        sessions = dates[: t + 1]
        for ordinal in listing_ordinal:
            if not ordinal:
                row.append(True)
                continue
            listing = date.fromordinal(int(ordinal))
            n = listed_trading_days(listing, as_of, sessions)
            row.append(True if n is None else n >= exclude_new_days)
        mask.append(row)
    return mask
