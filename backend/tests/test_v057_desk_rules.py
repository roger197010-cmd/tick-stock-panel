"""v0.5.7 desk rules: new-stock filter, costs, G1, concentration, overheat, copy."""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import polars as pl

from app.services.filter_boundary import SNAPSHOT_CAP_NOTE, SNAPSHOT_ST_NOTE, boundary_notes
from app.services.g1_macro_gate import (
    LABEL_ABOVE,
    LABEL_BELOW,
    evaluate_g1,
    g1_entry_mask,
    is_main_board_symbol,
)
from app.services.holding_overheat import OVERHEAT_MESSAGE, evaluate_holding_overheat
from app.services.new_stock_filter import apply_exclude_new_days, listed_trading_days
from app.services.sector_concentration import evaluate_concentration
from app.services.trade_costs import (
    DEFAULT_COMMISSION_PCT,
    DEFAULT_SLIPPAGE_BPS,
    DEFAULT_STAMP_TAX_PCT,
    resolve_stamp_tax_pct,
    round_trip_cost_pct,
)
from app.strategy.engine import DEFAULT_BASIC_FILTER, StrategyEngine
from app.strategy.paper import DEFAULT_STAMP_TAX_PCT as PAPER_STAMP


def _sessions(start: date, n: int) -> list[date]:
    days = []
    cursor = start
    while len(days) < n:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor += timedelta(days=1)
    return days


def test_exclude_new_days_filters_under_60_trading_days():
    sessions = _sessions(date(2024, 1, 2), 80)
    as_of = sessions[-1]
    seasoned = sessions[0]
    newbie = sessions[-20]
    df = pl.DataFrame({
        "symbol": ["600000.SH", "600001.SH"],
        "date": [as_of, as_of],
        "listing_date": [seasoned, newbie],
        "close": [10.0, 10.0],
    })
    kept = apply_exclude_new_days(df, 60, trading_dates=sessions, as_of=as_of)
    assert kept["symbol"].to_list() == ["600000.SH"]
    assert listed_trading_days(newbie, as_of, sessions) < 60
    assert DEFAULT_BASIC_FILTER["exclude_new_days"] == 60

    filtered = StrategyEngine._apply_basic_filter(
        df, {"enabled": True, "exclude_new_days": 60}, trading_dates=sessions, as_of=as_of,
    )
    assert filtered["symbol"].to_list() == ["600000.SH"]


def test_unified_stamp_tax_defaults_are_5bp():
    assert DEFAULT_STAMP_TAX_PCT == 0.0005
    assert PAPER_STAMP == 0.0005
    assert resolve_stamp_tax_pct(None) == 0.0005
    trip = round_trip_cost_pct(DEFAULT_COMMISSION_PCT, DEFAULT_STAMP_TAX_PCT, DEFAULT_SLIPPAGE_BPS)
    assert 0.0018 <= trip <= 0.0030
    ui_stamp = 0.5 / 1000
    api_stamp = 0.0005
    assert ui_stamp == api_stamp == DEFAULT_STAMP_TAX_PCT


def test_sector_concentration_warning_threshold():
    rows = [{"industry": "银行"}] * 3 + [{"industry": "医药"}]
    hit = evaluate_concentration(rows, threshold=0.40)
    assert hit["triggered"] is True
    assert "行业集中度偏高" in hit["message"]
    miss = evaluate_concentration(
        [{"industry": "银行"}, {"industry": "医药"}, {"industry": "电子"}, {"industry": "汽车"}],
        threshold=0.40,
    )
    assert miss["triggered"] is False


def test_g1_uses_t_minus_1_and_blocks_below_ma60():
    sessions = _sessions(date(2024, 1, 2), 70)
    closes = {d: 3000.0 for d in sessions}
    # T-1 close below MA60
    closes[sessions[-2]] = 2800.0
    as_of = sessions[-1]
    status = evaluate_g1(closes, as_of)
    assert status["available"] is True
    assert status["t_minus_1"] == sessions[-2].isoformat()
    assert status["allow_new_entries"] is False
    assert status["new_slots"] == 0
    assert status["label"] == LABEL_BELOW
    # Same-day close must not leak into the gate
    closes[as_of] = 4000.0
    leaked = evaluate_g1(closes, as_of)
    assert leaked["t_minus_1_close"] == 2800.0
    mask = g1_entry_mask([d.isoformat() for d in sessions[-3:]], closes)
    assert bool(mask[-1]) is False

    above = {d: 3000.0 + i for i, d in enumerate(sessions)}
    ok = evaluate_g1(above, as_of)
    assert ok["allow_new_entries"] is True
    assert ok["label"] == LABEL_ABOVE
    assert is_main_board_symbol("600000.SH")
    assert is_main_board_symbol("000001.SZ")
    assert not is_main_board_symbol("300001.SZ")
    assert not is_main_board_symbol("688001.SH")


def _bars_bull_deviation() -> list[dict]:
    bars = []
    price = 10.0
    start = date(2024, 1, 2)
    for i in range(22):
        day = start + timedelta(days=i)
        bars.append({
            "date": day,
            "open": price,
            "high": price + 0.1,
            "low": price - 0.1,
            "close": price + 0.05,
            "turnover_rate": 2.0,
        })
        price += 0.05
    # two strong bull bars with high MA20 deviation
    for _ in range(2):
        open_ = price
        close = price * 1.04
        bars.append({
            "open": open_,
            "high": close + 0.05,
            "low": open_ - 0.02,
            "close": close,
            "turnover_rate": 2.0,
        })
        price = close
    return bars


def test_holding_overheat_alert_only():
    bars = _bars_bull_deviation()
    cold = evaluate_holding_overheat(unrealized_pct=5.0, bars=bars)
    assert cold["triggered"] is False
    hot = evaluate_holding_overheat(unrealized_pct=8.0, bars=bars)
    assert hot["triggered"] is True
    assert hot["auto_exit"] is False
    assert hot["message"] == OVERHEAT_MESSAGE

    stall = []
    for _i in range(21):
        stall.append({
            "open": 10.0, "high": 10.2, "low": 9.9, "close": 10.1, "turnover_rate": 2.0,
        })
    stall.append({
        "open": 10.1, "high": 10.8, "low": 10.0, "close": 10.12, "turnover_rate": 6.0,
    })
    spike = evaluate_holding_overheat(unrealized_pct=9.0, bars=stall)
    assert spike["triggered"] is True
    assert spike["auto_exit"] is False


def test_filter_boundary_labels_snapshot_when_no_history():
    notes = boundary_notes(historical_shares=pl.DataFrame())
    assert SNAPSHOT_ST_NOTE in notes["label"]
    assert SNAPSHOT_CAP_NOTE in notes["label"]


def test_matrix_exclude_new_days_mask_filters_under_60_sessions():
    from app.services.new_stock_filter import new_stock_matrix_mask

    sessions = _sessions(date(2024, 1, 2), 80)
    labels = [d.isoformat() for d in sessions]
    seasoned = sessions[0].toordinal()
    newbie = sessions[-20].toordinal()
    mask = new_stock_matrix_mask(labels, [seasoned, newbie], 60)
    assert mask[-1] == [True, False]


def test_attach_industry_fills_missing_industry_for_concentration():
    from app.services.sector_concentration import attach_industry, evaluate_concentration

    rows = attach_industry(
        [{"symbol": "600000.SH"}, {"symbol": "600001.SH"}, {"symbol": "600002.SH"}],
        {"600000.SH": "银行", "600001.SH": "银行", "600002.SH": "银行"},
    )
    hit = evaluate_concentration(rows)
    assert hit["triggered"] is True
    assert "不要再加同一行业" in hit["message"]


def test_updated_prompts_drop_disclaimer_boilerplate():
    root = Path(__file__).resolve().parents[1]
    files = [
        root / "app/services/swing_review.py",
        root / "app/services/swing_alerts.py",
        root / "app/services/financial_analyzer.py",
        root / "app/services/stock_analyzer.py",
        root / "app/services/market_recap.py",
        root / "app/services/concept_rotation_analyzer.py",
        root / "app/services/holding_overheat.py",
        root / "app/services/sector_concentration.py",
        root / "app/services/g1_macro_gate.py",
    ]
    banned = (
        "仅供参考",
        "不构成投资建议",
        "不构成任何投资建议",
        "可酌情考虑",
        "请结合自身风险承受能力",
        "风险自担",
        "交易有风险",
        "入市需谨慎",
    )
    for path in files:
        text = path.read_text(encoding="utf-8")
        for phrase in banned:
            assert phrase not in text, f"{path.name} still contains {phrase}"
