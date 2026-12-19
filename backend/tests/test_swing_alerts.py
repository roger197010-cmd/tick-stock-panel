"""两档提醒状态机：盘中不判失守，收盘跌破只进入待观察。"""
from app.services.swing_alerts import (
    apply_close,
    confirm_breakdown,
    evaluate_intraday,
    restore_holding,
)


def _card(**kwargs):
    base = {
        "symbol": "600000.SH",
        "group": "持仓",
        "stage": "回撤消化",
        "levels": {"support": {"price": 5.59}},
        "structure_status": "正常守住",
        "close_below_days": 0,
        "watch_plan": {},
    }
    base.update(kwargs)
    return base


def test_intraday_pierce_recover_wording():
    events = evaluate_intraday(_card(), {"close": 5.62, "low": 5.57, "high": 5.70})
    texts = " ".join(e["message"] for e in events)
    assert "刺破支撑" in texts
    assert "收盘未定" in texts
    assert "止损" not in texts
    assert "卖出" not in texts


def test_close_below_starts_watch_not_confirm():
    card, event = apply_close(_card(), 5.50)
    assert card["structure_status"] == "收盘跌破待观察"
    assert card["close_below_days"] == 1
    assert "待观察" in event["message"]
    assert event["extra"]["action"] == "confirm_or_watch" if "extra" in event else event.get("action") == "confirm_or_watch"


def test_second_close_below_asks_user_never_auto_confirms():
    card, _ = apply_close(_card(), 5.50)
    card, event = apply_close(card, 5.48)
    assert card["structure_status"] == "收盘跌破待观察"
    assert card["close_below_days"] == 2
    assert "第 2 日" in event["message"]
    assert "确认是否判为有效失守" in event["message"]


def test_close_recover_offers_restore():
    card, _ = apply_close(_card(), 5.50)
    card, event = apply_close(card, 5.70)
    assert card["structure_status"] == "正常守住"
    assert "收回支撑上方" in event["message"]
    restored = restore_holding(card)
    assert restored["close_below_days"] == 0


def test_intraday_pierce_then_close_hold_is_noise():
    card, event = apply_close(_card(), 5.62, pierced_intraday=True)
    assert card["structure_status"] == "正常守住"
    assert "按噪音看" in event["message"]


def test_confirm_breakdown_is_manual_capital_warning():
    card, event = confirm_breakdown(_card())
    assert card["structure_status"] == "已确认有效失守"
    assert "本金风控警示" in event["message"]
    assert "卖出" not in event["message"]


def test_watch_zone_is_informational_not_chase():
    events = evaluate_intraday(
        _card(group="观察", watch_plan={"entry_low": 5.4, "entry_high": 5.6}),
        {"close": 5.5, "low": 5.45, "high": 5.55},
    )
    assert events
    assert "进入观察买点区" in events[0]["message"]
    assert "追" not in events[0]["message"] or "不构成追涨" in events[0]["message"]
