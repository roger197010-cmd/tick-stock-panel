"""波段卡存储、持仓优先排序、距离装配。"""
from pathlib import Path

from app.services import swing_cards


def test_store_roundtrip_and_missing_file(tmp_path: Path):
    empty = swing_cards.load_store(tmp_path)
    assert empty["cards"] == {}
    card = swing_cards.upsert_card(tmp_path, {
        "symbol": "600000.SH",
        "group": "持仓",
        "stage": "回撤消化",
        "levels": {
            "support": {"price": 5.59, "note": "突破位"},
            "resistance": {"low": 5.80, "high": 6.10, "note": "前高附近"},
        },
        "memo": "先看回撤是否缩量",
    })
    assert card["symbol"] == "600000.SH"
    loaded = swing_cards.load_store(tmp_path)
    assert "600000.SH" in loaded["cards"]
    assert (tmp_path / "user_data" / "swing_cards.json").exists()


def test_holdings_pin_ahead_of_watchlist(tmp_path: Path):
    swing_cards.upsert_card(tmp_path, {"symbol": "000001.SZ", "group": "观察"})
    swing_cards.upsert_card(tmp_path, {"symbol": "600519.SH", "group": "持仓"})
    order = swing_cards.ordered_realtime_symbols(
        tmp_path, ["000001.SZ", "000002.SZ", "600519.SH"]
    )
    assert order[0] == "600519.SH"
    assert order[1:] == ["000001.SZ", "000002.SZ"]


def test_distance_text_uses_support_and_resistance(tmp_path: Path):
    card = swing_cards.normalize_card({
        "symbol": "600000.SH",
        "group": "持仓",
        "levels": {
            "support": {"price": 5.59},
            "resistance": {"low": 5.70, "high": 6.52},
        },
    })
    dist = swing_cards.attach_distances(card, 5.46)
    assert dist["to_support"]["text"].startswith("距支撑")
    assert dist["to_resistance"]["text"].startswith("距近压")
    assert dist["to_prev_high"]["text"].startswith("距前高")


def test_corrupt_file_does_not_crash(tmp_path: Path):
    path = tmp_path / "user_data"
    path.mkdir()
    (path / "swing_cards.json").write_text("{not-json", encoding="utf-8")
    store = swing_cards.load_store(tmp_path)
    assert store["cards"] == {}
