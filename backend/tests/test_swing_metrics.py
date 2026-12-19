"""波段量价 / 收回 / 距离 / 风险纯函数。"""
from app.services.swing_metrics import (
    candle_recovery,
    format_distance,
    planned_risk,
    volume_compare,
)


def _bar(open_, high, low, close, volume, date="2026-01-01"):
    return {"date": date, "open": open_, "high": high, "low": low, "close": close, "volume": volume}


def test_format_distance_pct_and_diff():
    assert format_distance("距支撑", 5.46, 5.59) == "距支撑 -2.3% (-0.13)"
    assert format_distance("距近压", 5.70, 5.42) == "距近压 +5.2% (+0.28)"


def test_volume_intraday_uses_yesterday_not_5d_avg():
    bars = [_bar(10, 10, 10, 10, 1000, f"d{i}") for i in range(6)]
    bars[-1] = _bar(10, 10.2, 9.9, 10.1, 400, "today")
    bars[-2] = _bar(10, 10, 10, 10, 800, "yday")
    out = volume_compare(bars, session_open=True, current_volume=400)
    assert out["mode"] == "intraday_vs_yesterday"
    assert out["intraday_of_yesterday_pct"] == 50
    assert "占昨日全天 50%" in out["text"]
    assert out["ratio_5d"] is None


def test_volume_close_vs_5d_and_consecutive_shrink():
    bars = [_bar(10, 10, 10, 10, 1000, f"d{i}") for i in range(10)]
    # 前段维持 1000，最后一日缩到 500 → 相对 5 日均量缩量
    bars[-1] = _bar(10, 10, 10, 10, 500, "d9")
    out = volume_compare(bars, session_open=False)
    assert out["ratio_5d"] is not None
    assert out["state"] == "缩量"
    assert out["consecutive"]["kind"] == "shrink"
    assert out["consecutive"]["days"] >= 1
    assert "缩量消化" in out["text"]


def test_doji_skips_recovery():
    bars = [
        _bar(10, 10.5, 9.8, 10.4, 1000, "d1"),
        _bar(10.40, 10.45, 10.35, 10.41, 800, "d2"),  # 小实体
        _bar(10.41, 10.5, 10.3, 10.35, 800, "d3"),
    ]
    # 前一根相对再前收盘实体很小
    out = candle_recovery(bars, sideways=False)
    assert out["skipped_doji"] is True
    assert "小实体" in (out["note"] or "")


def test_three_candle_fallback_when_middle_is_doji():
    bars = [
        _bar(10.0, 11.0, 9.9, 10.8, 1000, "d1"),  # 有效阳线实体 0.8
        _bar(10.80, 10.85, 10.75, 10.81, 700, "d2"),  # 十字星
        _bar(10.81, 10.9, 10.2, 10.3, 900, "d3"),  # 收回
    ]
    out = candle_recovery(bars, sideways=False)
    assert out["used_fallback"] is True
    assert out["available"] is True
    assert out["ratio"] is not None


def test_sideways_stage_has_no_directional_verdict():
    bars = [
        _bar(10.0, 10.2, 9.9, 10.1, 1000, "d1"),
        _bar(10.1, 10.8, 10.0, 10.7, 1200, "d2"),
        _bar(10.7, 10.8, 10.3, 10.4, 900, "d3"),
    ]
    out = candle_recovery(bars, sideways=True)
    assert out["objective_only"] is True
    assert out["label"] is None


def test_recovery_labels():
    # 前阳实体 1.0，次日收回 0.4 → 停顿
    bars = [
        _bar(10.0, 10.1, 9.9, 10.0, 1000, "d0"),
        _bar(10.0, 11.1, 10.0, 11.0, 1000, "d1"),
        _bar(11.0, 11.0, 10.5, 10.6, 900, "d2"),
    ]
    out = candle_recovery(bars)
    assert out["label"] == "停顿"
    bars[-1] = _bar(11.0, 11.0, 10.2, 10.4, 900, "d2")  # 收回 0.6 → 提醒
    assert candle_recovery(bars)["label"] == "提醒"
    bars[-1] = _bar(11.0, 11.0, 9.9, 10.0, 900, "d2")  # 全收回
    assert candle_recovery(bars)["label"] == "几乎全被拿回"


def test_planned_risk_amount_and_rr():
    out = planned_risk(
        entry_low=10.0,
        entry_high=10.2,
        defense=9.6,
        amount=10000,
        total_capital=100000,
        target=11.0,
    )
    assert out["computable"] is True
    assert out["risk_amount"] > 0
    assert out["risk_pct_of_capital"] > 0
    assert out["reward_risk"] > 1
