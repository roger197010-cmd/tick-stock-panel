"""Sector/industry concentration warning. Alert only; no neutralization."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

DEFAULT_THRESHOLD = 0.40
MIN_NAMES = 3
WARNING_PREFIX = "行业集中度偏高"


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
