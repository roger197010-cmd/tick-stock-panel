"""留考卷切分与策略及格线。"""
from __future__ import annotations

from datetime import date, timedelta

from app.backtest.acceptance import evaluate_acceptance, recompute_ex_rights_pnl
from app.backtest.oos_split import build_oos_report, resolve_oos_split
from app.backtest.reliability_runs import local_index_return
from app.backtest.strategy import (
    StrategyBacktestConfig,
    StrategyBacktestResult,
    _attach_reliability,
)


def _days(start: date, n: int) -> list[date]:
    return [start + timedelta(days=i) for i in range(n)]


def _pass_kwargs(**extra):
    base = {
        "stop_loss_pct": 0.07,
        "doubled_cost_return": 0.04,
        "doubled_cost_available": True,
        "unfiltered_return": 0.01,
        "unfiltered_available": True,
        "csi300_return": 0.02,
        "csi300_available": True,
        "train_doubled_cost_return": 0.03,
        "exam_doubled_cost_return": 0.03,
        "train_unfiltered_return": 0.01,
        "exam_unfiltered_return": 0.01,
        "train_csi300_return": 0.01,
        "exam_csi300_return": 0.01,
    }
    base.update(extra)
    return base


def test_auto_three_month_split_leaves_holding_gap():
    start = date(2025, 12, 18)
    end = date(2026, 12, 18)
    trading = _days(start, 366)
    info = resolve_oos_split(start, end, "auto_3m", None, trading, gap_trading_days=25)
    assert info["enabled"] is True
    split = date.fromisoformat(info["split_date"])
    train_end = date.fromisoformat(info["train_end"])
    gap_start = date.fromisoformat(info["gap_start"])
    assert split >= date(2026, 9, 18)
    assert train_end < gap_start < split
    assert info["gap_trading_days"] == 25
    gap_days = [d for d in trading if gap_start <= d <= date.fromisoformat(info["gap_end"])]
    assert len(gap_days) == 25
    assert info["exam_end"] == "2026-12-18"


def test_auto_30pct_split_uses_last_thirty_percent():
    start = date(2026, 1, 1)
    end = date(2026, 12, 31)
    trading = _days(start, 365)
    info = resolve_oos_split(start, end, "auto_30pct", None, trading, gap_trading_days=25)
    assert info["enabled"] is True
    exam_start = date.fromisoformat(info["exam_start"])
    assert exam_start >= date(2026, 9, 1)
    assert date.fromisoformat(info["train_end"]) < exam_start


def test_short_range_cannot_hold_out_exam():
    info = resolve_oos_split(date(2026, 11, 1), date(2026, 12, 1), "auto_3m", None, None)
    assert info["enabled"] is False


def test_oos_metrics_do_not_mix_train_or_gap_trades_into_exam():
    start = date(2026, 1, 1)
    end = date(2026, 6, 30)
    curve = []
    value = 1.0
    for i, day in enumerate(_days(start, 181)):
        value *= 1.001 if i < 90 else 0.999
        curve.append({"date": str(day), "value": value})
    trades = [
        {"symbol": "000001.SZ", "entry_date": "2026-02-01", "exit_date": "2026-02-10", "pnl_pct": 0.05},
        {"symbol": "000003.SZ", "entry_date": "2026-03-20", "exit_date": "2026-04-10", "pnl_pct": 0.01},
        {"symbol": "000002.SZ", "entry_date": "2026-05-01", "exit_date": "2026-05-08", "pnl_pct": -0.03},
    ]
    report, labeled = build_oos_report(
        start=start,
        end=end,
        mode="custom",
        custom_split=date(2026, 4, 1),
        equity_curve=curve,
        trades=trades,
        full_stats={"total_return": value - 1, "max_drawdown": -0.1, "n_trades": 3, "profit_factor": 1.5},
        gap_trading_days=25,
    )
    assert report["enabled"] is True
    periods = {t["entry_date"]: t["sample_period"] for t in labeled}
    assert periods["2026-02-01"] == "train"
    assert periods["2026-03-20"] == "gap"
    assert periods["2026-05-01"] == "exam"
    assert report["train"]["n_trades"] == 1
    assert report["exam"]["n_trades"] == 1
    assert report["exam"]["total_return"] < 0
    assert report["gap"]["trading_days"] == 25


def test_acceptance_fails_low_trade_count_and_passes_defaults():
    curve = []
    value = 1.0
    start = date(2026, 1, 1)
    for day in _days(start, 120):
        value *= 1.002
        curve.append({"date": str(day), "value": round(value, 6)})
    fail = evaluate_acceptance(
        full_stats={"total_return": 0.12, "max_drawdown": -0.08, "profit_factor": 1.6, "n_trades": 3},
        oos_report={"enabled": False},
        trades=[{"symbol": "000001.SZ", "entry_date": "2026-01-05", "exit_date": "2026-01-08", "pnl_pct": 0.04}] * 3,
        equity_curve=curve,
        **_pass_kwargs(),
    )
    assert fail["passed"] is False
    trade_item = next(item for item in fail["full"]["items"] if item["key"] == "n_trades")
    assert trade_item["passed"] is False
    assert "15" in trade_item["detail"]

    trades = [
        {
            "symbol": "000001.SZ",
            "entry_date": str(start + timedelta(days=i * 3)),
            "exit_date": str(start + timedelta(days=i * 3 + 2)),
            "pnl_pct": 0.03 if i % 2 == 0 else -0.015,
        }
        for i in range(16)
    ]
    ok = evaluate_acceptance(
        full_stats={"total_return": 0.12, "max_drawdown": -0.08, "profit_factor": 1.6, "n_trades": 16},
        oos_report={"enabled": False},
        trades=trades,
        equity_curve=curve,
        **_pass_kwargs(),
    )
    assert ok["passed"] is True
    assert ok["verdict"] == "通过验收"


def test_profit_factor_gate_is_1_5():
    curve = [{"date": str(date(2026, 1, 1) + timedelta(days=i)), "value": 1 + i * 0.01} for i in range(90)]
    trades = [
        {"symbol": "000001.SZ", "entry_date": "2026-01-05", "exit_date": "2026-01-08", "pnl_pct": 0.03}
    ] * 16
    verdict = evaluate_acceptance(
        full_stats={"total_return": 0.12, "max_drawdown": -0.08, "profit_factor": 1.4, "n_trades": 16},
        oos_report={"enabled": False},
        trades=trades,
        equity_curve=curve,
        **_pass_kwargs(),
    )
    item = next(row for row in verdict["full"]["items"] if row["key"] == "profit_factor")
    assert item["passed"] is False


def test_monthly_gate_requires_sixty_percent_and_without_best_month():
    curve = []
    value = 1.0
    start = date(2026, 1, 1)
    for day in _days(start, 150):
        # 只有 1 月大涨，其余月份小亏：不亏月份不足 60%，去掉最好月后也转负
        value *= 1.02 if day.month == 1 else 0.997
        curve.append({"date": str(day), "value": round(value, 6)})
    trades = [
        {"symbol": "000001.SZ", "entry_date": "2026-01-05", "exit_date": "2026-01-08", "pnl_pct": 0.03}
    ] * 16
    verdict = evaluate_acceptance(
        full_stats={"total_return": 0.05, "max_drawdown": -0.08, "profit_factor": 1.6, "n_trades": 16},
        oos_report={"enabled": False},
        trades=trades,
        equity_curve=curve,
        **_pass_kwargs(),
    )
    item = next(row for row in verdict["full"]["items"] if row["key"] == "monthly_stability")
    assert item["passed"] is False


def test_worst_loss_fails_beyond_stop_plus_three_points():
    curve = [{"date": str(date(2026, 1, 1) + timedelta(days=i)), "value": 1 + i * 0.01} for i in range(90)]
    trades = [
        {"symbol": "000001.SZ", "entry_date": "2026-01-05", "exit_date": "2026-01-08", "pnl_pct": 0.03}
    ] * 15 + [
        {"symbol": "000002.SZ", "entry_date": "2026-02-05", "exit_date": "2026-02-08", "pnl_pct": -0.11}
    ]
    verdict = evaluate_acceptance(
        full_stats={"total_return": 0.12, "max_drawdown": -0.08, "profit_factor": 1.6, "n_trades": 16},
        oos_report={"enabled": False},
        trades=trades,
        equity_curve=curve,
        **_pass_kwargs(stop_loss_pct=0.07),
    )
    item = next(row for row in verdict["full"]["items"] if row["key"] == "worst_loss")
    assert item["passed"] is False
    assert verdict["passed"] is False


def test_ex_rights_recompute_shows_raw_and_adjusted():
    trade = {
        "symbol": "000034.SZ",
        "entry_date": "2026-05-18",
        "exit_date": "2026-05-20",
        "pnl_pct": -0.286,
    }
    out = recompute_ex_rights_pnl(trade, [{
        "symbol": "000034.SZ", "trade_date": "2026-05-19", "ex_factor": 1.4,
    }])
    assert out["raw_pnl_pct"] == -0.286
    assert out["recomputed"] is True
    assert out["adjusted_pnl_pct"] > -0.05


def test_missing_csi300_is_insufficient_not_pass():
    curve = [{"date": str(date(2026, 1, 1) + timedelta(days=i)), "value": 1 + i * 0.01} for i in range(90)]
    trades = [
        {"symbol": "000001.SZ", "entry_date": "2026-01-05", "exit_date": "2026-01-08", "pnl_pct": 0.03}
    ] * 16
    verdict = evaluate_acceptance(
        full_stats={"total_return": 0.12, "max_drawdown": -0.08, "profit_factor": 1.6, "n_trades": 16},
        oos_report={"enabled": False},
        trades=trades,
        equity_curve=curve,
        **_pass_kwargs(csi300_available=False, csi300_return=None),
    )
    item = next(row for row in verdict["full"]["items"] if row["key"] == "benchmark_csi300")
    assert item["insufficient"] is True
    assert item["passed"] is False
    assert verdict["verdict"] == "证据不足，不能算通过"


def test_exam_requires_thirty_trades_and_both_periods_profitable():
    curve = []
    value = 1.0
    start = date(2026, 1, 1)
    for i, day in enumerate(_days(start, 180)):
        value *= 1.002 if i < 90 else 1.001
        curve.append({"date": str(day), "value": round(value, 6)})
    trades = (
        [{"symbol": "000001.SZ", "entry_date": "2026-02-01", "exit_date": "2026-02-05", "pnl_pct": 0.04}] * 16
        + [{"symbol": "000002.SZ", "entry_date": "2026-05-20", "exit_date": "2026-05-25", "pnl_pct": 0.02}] * 16
    )
    oos, labeled = build_oos_report(
        start=start,
        end=date(2026, 6, 29),
        mode="custom",
        custom_split=date(2026, 4, 1),
        equity_curve=curve,
        trades=trades,
        full_stats={"total_return": 0.20, "max_drawdown": -0.05, "profit_factor": 1.8, "n_trades": 32},
        gap_trading_days=25,
    )
    verdict = evaluate_acceptance(
        full_stats={"total_return": 0.20, "max_drawdown": -0.05, "profit_factor": 1.8, "n_trades": 32},
        oos_report=oos,
        trades=labeled,
        equity_curve=curve,
        **_pass_kwargs(),
    )
    item = next(row for row in verdict["exam"]["items"] if row["key"] == "n_trades")
    assert item["passed"] is False
    assert "30" in item["detail"]
    assert verdict["passed"] is False


def test_local_csi300_missing_returns_none(tmp_path):
    assert local_index_return(tmp_path, "000300.SH", date(2026, 1, 1), date(2026, 2, 1)) is None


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
        strategy_info={"stop_loss": 0.07, "max_hold_days": 25},
    )
    _attach_reliability(result, cfg, tmp_path)
    assert result.oos is not None
    assert result.acceptance is not None
    assert result.stats["total_return"] == 0.18
    assert result.run_id == "abc"
    assert result.oos.get("gap_trading_days") == 25
