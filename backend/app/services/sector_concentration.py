"""Sector/industry concentration warning. Alert only; no neutralization."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import polars as pl

DEFAULT_THRESHOLD = 0.40
MIN_NAMES = 3
WARNING_PREFIX = "行业集中度偏高"
INDUSTRY_EXT_COLUMN = "ext_hy_ths.所属同花顺行业"


def _industry_of(row: Mapping[str, Any] | str) -> str | None:
    if isinstance(row, str):
        text = row.strip()
        return text or None
    for key in (
        "industry",
        "所属同花顺行业",
        "ext_hy_ths.所属同花顺行业",
        "sector",
        "industry_name",
    ):
        value = row.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text.split("-")[0].strip() or text
    ext = row.get("ext")
    if isinstance(ext, dict):
        return _industry_of(ext)
    return None


def evaluate_concentration(
    rows: Iterable[Mapping[str, Any] | str],
    *,
    threshold: float = DEFAULT_THRESHOLD,
    min_names: int = MIN_NAMES,
) -> dict[str, Any]:
    industries = [name for name in (_industry_of(row) for row in rows) if name]
    total = len(industries)
    result: dict[str, Any] = {
        "triggered": False,
        "threshold": threshold,
        "total": total,
        "top_industry": None,
        "top_count": 0,
        "top_share": 0.0,
        "message": None,
    }
    if total < min_names:
        return result
    counts = Counter(industries)
    top_industry, top_count = counts.most_common(1)[0]
    share = top_count / total
    result.update({
        "top_industry": top_industry,
        "top_count": top_count,
        "top_share": share,
    })
    if share >= threshold:
        pct = round(share * 100)
        result["triggered"] = True
        result["message"] = (
            f"{WARNING_PREFIX}：{top_industry} 占 {top_count}/{total}（{pct}%），"
            f"超过 {int(threshold * 100)}%。先减这一行业的仓位，不要再加同一行业。"
        )
    return result


def load_industry_map(data_dir) -> dict[str, str]:
    """Load Tonghuashun industry snapshot keyed by symbol. Missing data returns {}."""
    if data_dir is None:
        return {}
    try:
        from app.services.ext_data import ExtConfigStore

        root = Path(data_dir)
        cfg = next((item for item in ExtConfigStore(root).load_all() if item.id == "ext_hy_ths"), None)
        if cfg is None:
            return {}
        path = root / "ext_data" / "ext_hy_ths" / "part.parquet"
        if not path.exists():
            return {}
        frame = pl.read_parquet(path, glob=False)
        symbol_col = "symbol" if "symbol" in frame.columns else ("股票代码" if "股票代码" in frame.columns else None)
        if frame.is_empty() or symbol_col is None:
            return {}
        field = "所属同花顺行业" if "所属同花顺行业" in frame.columns else None
        if field is None:
            return {}
        out: dict[str, str] = {}
        for row in frame.select([symbol_col, field]).unique(subset=[symbol_col], keep="last").iter_rows(named=True):
            row = {"symbol": row.get(symbol_col), "所属同花顺行业": row.get(field)}
            symbol = str(row.get("symbol") or "").strip()
            value = row.get(field)
            if not symbol or value is None:
                continue
            text = str(value).strip()
            if text:
                out[symbol] = text.split("-")[0].strip() or text
        return out
    except Exception:  # noqa: BLE001
        return {}


def attach_industry(rows: Iterable[Mapping[str, Any]], industry_map: Mapping[str, str]) -> list[dict[str, Any]]:
    attached: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if _industry_of(item) is None:
            industry = industry_map.get(str(item.get("symbol") or ""))
            if industry:
                item["industry"] = industry
        attached.append(item)
    return attached
