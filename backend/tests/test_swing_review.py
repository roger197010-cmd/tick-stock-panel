"""短线波段复盘上下文与提示词硬规则。"""
from pathlib import Path
from types import SimpleNamespace

from app.services.swing_cards import upsert_card
from app.services.swing_review import SWING_REVIEW_PROMPT, build_swing_review_context


def test_prompt_contains_capital_and_forbidden_rules():
    text = SWING_REVIEW_PROMPT
    assert "本金安全检查" in text
    assert "盘中刺破" in text
    assert "不得仅凭 RSI" in text
    assert "不得编造胜率" in text
    assert "主力洗盘" in text


def test_context_includes_holding_card_and_bleed(tmp_path: Path):
    upsert_card(tmp_path, {
        "symbol": "600000.SH",
        "group": "持仓",
        "stage": "回撤消化",
        "levels": {"support": {"price": 5.59}},
        "memo": "回撤看支撑",
    })

    class Repo:
        store = SimpleNamespace(data_dir=tmp_path)

        def resolve_asset_type(self, symbol):
            return "stock"

        def get_daily_asset(self, asset, symbol, start, end):
            import polars as pl
            return pl.DataFrame({
                "date": ["2026-01-01", "2026-01-02"],
                "open": [5.5, 5.6],
                "high": [5.7, 5.8],
                "low": [5.4, 5.5],
                "close": [5.6, 5.7],
                "volume": [1000, 800],
            })

    text = build_swing_review_context(Repo(), tmp_path)
    assert "600000.SH" in text
    assert "回撤看支撑" in text
    assert "亏损笔数" in text
