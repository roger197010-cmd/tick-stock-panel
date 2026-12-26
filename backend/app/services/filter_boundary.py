"""Label historical vs snapshot ST / market-cap filter boundaries."""
from __future__ import annotations

from typing import Any

import polars as pl

SNAPSHOT_ST_NOTE = "ST 过滤按当前名称，不是历史戴帽记录。"
HISTORICAL_CAP_NOTE = "市值过滤按公告日不晚于当日的历史股本。"
SNAPSHOT_CAP_NOTE = "市值过滤按当前维表股本，不是历史股本。"


def share_history_available(shares: pl.DataFrame | None) -> bool:
    return shares is not None and not shares.is_empty() and "float_shares" in shares.columns


def boundary_notes(*, historical_shares: pl.DataFrame | None, historical_st: bool = False) -> dict[str, Any]:
    cap_note = HISTORICAL_CAP_NOTE if share_history_available(historical_shares) else SNAPSHOT_CAP_NOTE
    st_note = "ST 过滤按当日名称。" if historical_st else SNAPSHOT_ST_NOTE
    return {
        "historical_st": historical_st,
        "historical_market_cap": share_history_available(historical_shares),
        "st_note": st_note,
        "market_cap_note": cap_note,
        "label": f"{st_note} {cap_note}",
    }
