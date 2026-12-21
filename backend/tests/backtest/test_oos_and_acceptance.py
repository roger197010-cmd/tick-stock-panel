"""留考卷切分与策略及格线。"""
from __future__ import annotations

from datetime import date, timedelta

from app.backtest.acceptance import evaluate_acceptance
from app.backtest.oos_split import build_oos_report, resolve_oos_split
from app.backtest.strategy import (
    StrategyBacktestConfig,
    StrategyBacktestResult,
    _attach_reliability,
)


def _days(start: date, n: int) -> list[date]:
    return [start + timedelta(days=i) for i in range(n)]


def test_auto_three_month_split_keeps_exam_after_train():
    start = date(2025, 12, 18)
    end = date(2026, 12, 18)
    trading = _days(start, 366)
    info = resolve_oos_split(start, end, "auto_3m", None, trading)
    assert info["enabled"] is True
    split = date.fromisoformat(info["split_date"])
    assert split >= date(2026, 9, 18)
    assert date.fromisoformat(info["train_end"]) < split
    assert info["exam_end"] == "2026-12-18"


def test_short_range_cannot_hold_out_exam():
    info = resolve_oos_split(date(2026, 11, 1), date(2026, 12, 1), "auto_3m", None, None)
    assert info["enabled"] is False


def test_oos_metrics_do_not_mix_train_trades_into_exam():
    start = date(2026, 1, 1)
    end = date(2026, 6, 30)
    curve = []
    value = 1.0
    for i, day in enumerate(_days(start, 181)):
        value *= 1.001 if i < 90 else 0.999
        curve.append({"date": str(day), "value": value})
    trades = [
        {"symbol": "000001.SZ", "entry_date": "2026-02-01", "exit_date": "2026-02-10", "pnl_pct": 0.05},
        {"symbol": "000002.SZ", "entry_date": "2026-05-01", "exit_date": "2026-05-08", "pnl_pct": -0.03},
    ]
    report, labeled = build_oos_report(
        start=start,
        end=end,
        mode="custom",
        custom_split=date(2026, 4, 1),
        equity_curve=curve,
        trades=trades,
        full_stats={"total_return": value - 1, "max_drawdown": -0.1, "n_trades": 2, "profit_factor": 1.5},
    )
    assert report["enabled"] is True
    assert report["train"]["n_trades"] == 1
    assert report["exam"]["n_trades"] == 1
    periods = {t["entry_date"]: t["sample_period"] for t in labeled}
    assert periods["2026-02-01"] == "train"
    assert periods["2026-05-01"] == "exam"
    # 考卷期净值从切分处重新起步，不把训练期涨幅算进考卷收益
    assert report["exam"]["total_return"] < 0


def test_acceptance_fails_low_trade_count_and_passes_defaults():
    curve = [{"date": f"2026-01-{i:02d}", "value": 1 + i * 0.01} for i in range(1, 29)]
    fail = evaluate_acceptance(
        full_stats={"total_return": 0.12, "max_drawdown": -0.08, "profit_factor": 1.6, "n_trades": 3},
        oos_report={"enabled": False},
        trades=[{"symbol": "000001.SZ", "entry_date": "2026-01-05", "exit_date": "2026-01-08", "pnl_pct": 0.04}] * 3,
        equity_curve=curve,
    )
    assert fail["passed"] is False
    assert fail["verdict"] == "未通过（建议淘汰）"
    trade_item = next(item for item in fail["full"]["items"] if item["key"] == "n_trades")
    assert trade_item["passed"] is False

    trades = [
        {"symbol": "000001.SZ", "entry_date": f"2026-01-{(i % 27) + 1:02d}", "exit_date": "2026-01-28",
         "pnl_pct": 0.03 if i % 2 == 0 else -0.015}
        for i in range(16)
    ]
    ok = evaluate_acceptance(
        full_stats={"total_return": 0.12, "max_drawdown": -0.08, "profit_factor": 1.6, "n_trades": 16},
        oos_report={"enabled": False},
        trades=trades,
        equity_curve=curve,
    )
    assert ok["passed"] is True
    assert ok["verdict"] == "通过验收"


def test_acceptance_uses_exam_period_when_oos_enabled():
    curve = []
    value = 1.0
    start = date(2026, 1, 1)
    for i, day in enumerate(_days(start, 180)):
        value *= 1.002 if i < 90 else 0.997
        curve.append({"date": str(day), "value": round(value, 6)})
    trades = (
        [{"symbol": "000001.SZ", "entry_date": "2026-02-01", "exit_date": "2026-02-05", "pnl_pct": 0.04}] * 16
        + [{"symbol": "000002.SZ", "entry_date": "2026-05-01", "exit_date": "2026-05-05", "pnl_pct": -0.04}] * 16
    )
    oos, labeled = build_oos_report(
        start=start,
        end=date(2026, 6, 29),
        mode="custom",
        custom_split=date(2026, 4, 1),
        equity_curve=curve,
        trades=trades,
        full_stats={"total_return": 0.05, "max_drawdown": -0.1, "profit_factor": 1.4, "n_trades": 32},
    )
    verdict = evaluate_acceptance(
        full_stats={"total_return": 0.05, "max_drawdown": -0.1, "profit_factor": 1.4, "n_trades": 32},
        oos_report=oos,
        trades=labeled,
        equity_curve=curve,
    )
    assert verdict["verdict_source"] == "exam"
    assert verdict["passed"] is False


def test_attach_reliability_keeps_legacy_result_fields(tmp_path):
    cfg = StrategyBacktestConfig(
        strategy_id="demo",
        symbols=["000001.SZ"],
        start=date(2026, 1, 1),
        end=date(2026, 6, 30),
        oos_mode="custom",
        oos_split_date=date(2026, 4, 1),
    )
    curve = [{"date": str(date(2026, 1, 1) + timedelta(days=i)), "value": 1 + i * 0.001} for i in range(181)]
    result = StrategyBacktestResult(
        run_id="abc",
        config={"strategy_id": "demo"},
        stats={"total_return": 0.18, "max_drawdown": -0.05, "profit_factor": 1.8, "n_trades": 16},
        equity_curve=curve,
        trades=[{"symbol": "000001.SZ", "entry_date": "2026-02-01", "exit_date": "2026-02-03", "pnl_pct": 0.02}] * 16,
    )
    _attach_reliability(result, cfg, tmp_path)
    assert result.oos is not None
    assert result.acceptance is not None
    assert result.stats["total_return"] == 0.18
    assert result.run_id == "abc"
