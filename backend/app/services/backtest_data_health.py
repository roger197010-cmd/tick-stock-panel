"""回测前数据体检。

检查选定区间和股票池里：历史除权是否齐全、有没有未复权造成的假暴跌、
交易日是否缺失、行情是否空值、市场涨跌家数是否空白，以及一字板过多导致难以成交。
只读本地 data/，不改用户文件。
"""
from __future__ import annotations

from datetime import date
from itertools import pairwise
from pathlib import Path
from typing import Any

import polars as pl

from app.parquet import parquet_glob
from app.services.adj_factor_coverage import inspect_adj_factor_coverage
from app.services.regime_builder import load_regime_history

SAMPLE_LIMIT = 8
CLIFF_BUFFER = 0.015  # 比涨跌停再宽一点，避免把正常跌停当成假暴跌
COVERAGE_DROP_RATIO = 0.55
ONE_WORD_WARN_RATIO = 0.08


def _daily_table(asset_type: str) -> str:
    return "kline_etf_daily" if asset_type == "etf" else "kline_daily"


def _factor_table(asset_type: str) -> str:
    return "adj_factor_etf" if asset_type == "etf" else "adj_factor"


def _parse_symbols(symbols: list[str] | None) -> list[str] | None:
    if not symbols:
        return None
    cleaned = [s.strip() for s in symbols if s and s.strip()]
    return cleaned or None


def _scan_raw_daily(
    data_dir: Path,
    start: date,
    end: date,
    symbols: list[str] | None,
    asset_type: str,
) -> pl.DataFrame:
    root = data_dir / _daily_table(asset_type)
    if not root.exists():
        return pl.DataFrame()
    glob = parquet_glob(root)
    try:
        lf = pl.scan_parquet(glob)
        schema = lf.collect_schema()
    except Exception:  # noqa: BLE001
        return pl.DataFrame()
    cols = [c for c in ("symbol", "date", "open", "high", "low", "close", "volume", "amount") if c in schema]
    if "symbol" not in cols or "date" not in cols or "close" not in cols:
        return pl.DataFrame()
    lf = lf.select(cols).with_columns(pl.col("date").cast(pl.Date, strict=False))
    lf = lf.filter((pl.col("date") >= start) & (pl.col("date") <= end))
    if symbols:
        lf = lf.filter(pl.col("symbol").is_in(symbols))
    try:
        return lf.collect()
    except Exception:  # noqa: BLE001
        return pl.DataFrame()


def _load_factors(data_dir: Path, asset_type: str, symbols: list[str] | None) -> pl.DataFrame:
    path = data_dir / _factor_table(asset_type) / "all.parquet"
    if not path.exists():
        return pl.DataFrame()
    try:
        df = pl.read_parquet(path, glob=False)
    except Exception:  # noqa: BLE001
        return pl.DataFrame()
    if df.is_empty() or "symbol" not in df.columns:
        return pl.DataFrame()
    df = df.with_columns(pl.col("trade_date").cast(pl.Date, strict=False))
    if symbols:
        df = df.filter(pl.col("symbol").is_in(symbols))
    return df


def _limit_pct_expr() -> pl.Expr:
    return (
        pl.when(pl.col("symbol").str.ends_with(".BJ")).then(0.30)
        .when(
            pl.col("symbol").str.starts_with("300")
            | pl.col("symbol").str.starts_with("301")
            | pl.col("symbol").str.starts_with("302")
            | pl.col("symbol").str.starts_with("688")
            | pl.col("symbol").str.starts_with("689")
        ).then(0.20)
        .otherwise(0.10)
    )


def detect_unadjusted_cliffs(daily: pl.DataFrame, factors: pl.DataFrame) -> list[dict[str, Any]]:
    """单日跌幅超过涨跌停带宽，且当天没有除权因子变化 → 疑似未复权除权。"""
    if daily.is_empty() or "close" not in daily.columns:
        return []
    ordered = daily.sort(["symbol", "date"]).with_columns(
        pl.col("close").shift(1).over("symbol").alias("prev_close"),
        pl.col("date").shift(1).over("symbol").alias("prev_date"),
    )
    cliffs = ordered.filter(
        pl.col("prev_close").is_not_null()
        & (pl.col("prev_close") > 0)
        & pl.col("close").is_not_null()
    ).with_columns(
        ((pl.col("close") / pl.col("prev_close")) - 1.0).alias("ret"),
        _limit_pct_expr().alias("limit_pct"),
    ).filter(
        pl.col("ret") < -(pl.col("limit_pct") + CLIFF_BUFFER)
    )
    if cliffs.is_empty():
        return []

    factor_keys: set[tuple[str, date]] = set()
    if not factors.is_empty() and {"symbol", "trade_date"}.issubset(factors.columns):
        for row in factors.select(["symbol", "trade_date"]).iter_rows():
            if row[0] is None or row[1] is None:
                continue
            factor_keys.add((str(row[0]), row[1] if isinstance(row[1], date) else date.fromisoformat(str(row[1])[:10])))

    findings = []
    for row in cliffs.iter_rows(named=True):
        key = (str(row["symbol"]), row["date"])
        if key in factor_keys:
            continue
        findings.append({
            "symbol": str(row["symbol"]),
            "date": str(row["date"])[:10],
            "prev_close": round(float(row["prev_close"]), 4),
            "close": round(float(row["close"]), 4),
            "drop_pct": round(float(row["ret"]), 4),
            "limit_pct": float(row["limit_pct"]),
        })
    findings.sort(key=lambda item: item["drop_pct"])
    return findings


def _bad_bars(daily: pl.DataFrame) -> list[dict[str, Any]]:
    if daily.is_empty():
        return []
    checks = []
    for col in ("open", "high", "low", "close"):
        if col in daily.columns:
            checks.append(pl.col(col).is_null() | pl.col(col).is_nan() | (pl.col(col) <= 0))
    if "volume" in daily.columns:
        checks.append(pl.col("volume").is_null() | pl.col("volume").is_nan() | (pl.col("volume") < 0))
    if not checks:
        return [], 0
    mask = checks[0]
    for extra in checks[1:]:
        mask = mask | extra
    bad = daily.filter(mask)
    samples = []
    for row in bad.head(SAMPLE_LIMIT).iter_rows(named=True):
        samples.append({
            "symbol": str(row.get("symbol")),
            "date": str(row.get("date"))[:10],
        })
    return samples, int(bad.height)


def _one_word_ratio(daily: pl.DataFrame) -> tuple[float, int]:
    needed = {"open", "high", "low", "close"}
    if daily.is_empty() or not needed.issubset(daily.columns):
        return 0.0, 0
    one_word = daily.filter(
        (pl.col("high") - pl.col("low")).abs() < 1e-8
    )
    total = daily.height
    return (one_word.height / total) if total else 0.0, int(one_word.height)


def _finding(
    key: str,
    level: str,
    title: str,
    detail: str,
    samples: list[Any] | None = None,
) -> dict[str, Any]:
    return {
        "key": key,
        "level": level,
        "title": title,
        "detail": detail,
        "samples": samples or [],
    }


def audit_backtest_data(
    data_dir: Path,
    *,
    start: date,
    end: date,
    symbols: list[str] | None = None,
    asset_type: str = "stock",
    earliest_daily: date | None = None,
) -> dict[str, Any]:
    symbols = _parse_symbols(symbols)
    findings: list[dict[str, Any]] = []
    all_cliffs: list[dict[str, Any]] = []
    daily = _scan_raw_daily(data_dir, start, end, symbols, asset_type)
    factors = _load_factors(data_dir, asset_type, symbols)
    coverage = inspect_adj_factor_coverage(
        data_dir,
        earliest_daily or (daily["date"].min() if not daily.is_empty() else None),
        asset_type=asset_type,
    )

    if daily.is_empty():
        findings.append(_finding(
            "no_daily",
            "red",
            "这段时间没有日K",
            "本地找不到所选区间的日K，请先在数据页同步行情。",
        ))
    else:
        trade_dates = sorted(daily["date"].unique().to_list())
        # 缺失交易日：相邻有数据日期间隔过大（排除周末和长假的宽松阈值）
        missing_days = []
        for prev, cur in pairwise(trade_dates):
            gap = (cur - prev).days
            if gap >= 5:
                # 长假通常不超过 10 天；超过则更像缺数。5-10 天给提醒。
                missing_days.append({"from": str(prev), "to": str(cur), "gap_days": gap})
        hard_missing = [g for g in missing_days if g["gap_days"] >= 11]
        soft_missing = [g for g in missing_days if 5 <= g["gap_days"] < 11]
        if hard_missing:
            findings.append(_finding(
                "missing_days",
                "red",
                "中间缺了交易日",
                f"有 {len(hard_missing)} 段日期间隔超过 10 天，行情可能没同步完整。",
                hard_missing[:SAMPLE_LIMIT],
            ))
        elif soft_missing:
            findings.append(_finding(
                "missing_days",
                "amber",
                "日期有较长空档",
                "相邻交易日间隔偏长，可能是长假，也可能漏了数据，建议核对。",
                soft_missing[:SAMPLE_LIMIT],
            ))

        counts = daily.group_by("date").agg(pl.col("symbol").n_unique().alias("n")).sort("date")
        if counts.height >= 5:
            median_n = float(counts["n"].median() or 0)
            if median_n > 0:
                weak = counts.filter(pl.col("n") < median_n * COVERAGE_DROP_RATIO)
                if not weak.is_empty():
                    samples = [
                        {"date": str(r["date"])[:10], "symbols": int(r["n"]), "typical": int(median_n)}
                        for r in weak.head(SAMPLE_LIMIT).iter_rows(named=True)
                    ]
                    findings.append(_finding(
                        "coverage_drop",
                        "amber",
                        "有几天股票数量明显变少",
                        "这些天的股票覆盖远低于平常，回测结果可能偏差。",
                        samples,
                    ))

        bad_samples, bad_n = _bad_bars(daily)
        if bad_n:
            findings.append(_finding(
                "bad_bars",
                "red" if bad_n >= 20 else "amber",
                "有异常的空价格或零成交",
                f"发现 {bad_n} 根开高低收为空、为 0 或成交量为负的K线。",
                bad_samples,
            ))

        cliffs = detect_unadjusted_cliffs(daily, factors)
        if cliffs:
            findings.append(_finding(
                "unadjusted_cliff",
                "red",
                "发现疑似没复权的突然大跌",
                "有股票单日跌幅超过涨跌停范围，当天又没有除权记录。这很像送转股没复权，会把回测做成假亏损。",
                cliffs[:SAMPLE_LIMIT],
            ))
            all_cliffs = cliffs

        ratio, one_word_n = _one_word_ratio(daily)
        if ratio >= ONE_WORD_WARN_RATIO:
            findings.append(_finding(
                "one_word_limit",
                "amber",
                "一字板比较多，可能买不进或卖不出",
                f"约 {ratio * 100:.1f}% 的K线全天几乎只有一个价格（{one_word_n} 根）。回测会按涨跌停规则放弃部分成交。",
            ))

    if coverage.incomplete or coverage.rows == 0:
        findings.append(_finding(
            "adj_coverage",
            "red",
            "历史除权因子不完整",
            coverage.reason or "本地除权因子太少，历史分红送转可能没有复权。请先补齐历史除权，再重新计算指标。",
            [{
                "rows": coverage.rows,
                "min_date": str(coverage.min_date) if coverage.min_date else None,
                "max_date": str(coverage.max_date) if coverage.max_date else None,
                "unique_dates": coverage.unique_dates,
            }],
        ))
    elif factors.is_empty() and symbols:
        findings.append(_finding(
            "adj_symbols",
            "amber",
            "所选股票没有除权记录",
            "这些股票在本地除权表里没有事件。如果它们其实分过红或送过股，回测价格会失真。",
        ))

    if asset_type == "stock":
        regime = load_regime_history(data_dir)
        daily_dates = set()
        if not daily.is_empty():
            daily_dates = {d if isinstance(d, date) else date.fromisoformat(str(d)[:10]) for d in daily["date"].unique().to_list()}
        if regime.is_empty():
            findings.append(_finding(
                "regime_missing",
                "amber",
                "还没有市场环境历史",
                "市场涨跌家数还没算过。若策略用了市场环境过滤，请先补算。",
            ))
        else:
            rdf = regime.with_columns(pl.col("date").cast(pl.Date, strict=False)).filter(
                (pl.col("date") >= start) & (pl.col("date") <= end)
            )
            if daily_dates:
                have = set(rdf["date"].to_list()) if not rdf.is_empty() else set()
                missing = sorted(daily_dates - have)
                if missing:
                    findings.append(_finding(
                        "regime_gap",
                        "amber",
                        "市场环境缺了几天",
                        f"有 {len(missing)} 个交易日没有市场环境记录。",
                        [str(d) for d in missing[:SAMPLE_LIMIT]],
                    ))
            if not rdf.is_empty() and {"up_count", "down_count"}.issubset(rdf.columns):
                empty_breadth = rdf.filter(
                    (pl.col("up_count").fill_null(0) == 0)
                    & (pl.col("down_count").fill_null(0) == 0)
                )
                if not empty_breadth.is_empty():
                    findings.append(_finding(
                        "regime_empty_breadth",
                        "red",
                        "有几天涨跌家数是空白",
                        "这些天上涨家数和下跌家数都是 0，市场环境不可信。",
                        [str(d)[:10] for d in empty_breadth["date"].head(SAMPLE_LIMIT).to_list()],
                    ))

    levels = {f["level"] for f in findings}
    if "red" in levels:
        status = "red"
        status_label = "数据异常需先处理"
    elif "amber" in levels:
        status = "amber"
        status_label = "有提醒"
    else:
        status = "green"
        status_label = "正常"
        findings.append(_finding(
            "ok",
            "green",
            "未发现明显数据问题",
            "所选区间的日K、除权覆盖和市场环境可以用于回测。看完净值、回撤和成交后再决定是否采用。",
        ))

    cliff_keys = [(s["symbol"], s["date"]) for s in all_cliffs]

    return {
        "status": status,
        "status_label": status_label,
        "start": str(start),
        "end": str(end),
        "asset_type": asset_type,
        "symbol_count": len(symbols) if symbols else None,
        "findings": findings,
        "adj_coverage": {
            "rows": coverage.rows,
            "min_date": str(coverage.min_date) if coverage.min_date else None,
            "max_date": str(coverage.max_date) if coverage.max_date else None,
            "unique_dates": coverage.unique_dates,
            "incomplete": coverage.incomplete,
            "reason": coverage.reason,
        },
        "can_backfill_adj": True,
        "cliff_keys": cliff_keys,
    }


def cliff_key_set(report: dict[str, Any]) -> set[tuple[str, str]]:
    keys: set[tuple[str, str]] = set()
    for pair in report.get("cliff_keys") or []:
        if isinstance(pair, (list, tuple)) and len(pair) >= 2:
            keys.add((str(pair[0]), str(pair[1])[:10]))
    if keys:
        return keys
    for item in report.get("findings") or []:
        if item.get("key") != "unadjusted_cliff":
            continue
        for sample in item.get("samples") or []:
            symbol = sample.get("symbol")
            day = sample.get("date")
            if symbol and day:
                keys.add((str(symbol), str(day)[:10]))
    return keys
