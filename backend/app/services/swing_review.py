"""短线波段复盘：上下文装配 + 内置提示词。"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from app.market_time import cn_today
from app.services.swing_cards import bleed_summary, load_store
from app.services.swing_metrics import candle_recovery, ema_series, rsi_series, volume_compare

SWING_REVIEW_PROMPT = """你是一位协助复盘 A 股短线波段（持股数日到数周）的记录员。用户把保住本金放在第一位，但不要用过敏止损去切割正常波动。

## 必须遵守的规则
1. 开篇先做**本金安全检查**：各持仓距防守线距离、是否已确认有效失守、浮盈单是否需要上移移动防守、近期小亏是否在累积侵蚀本金。
2. 然后评估波段结构与关键位、量价与 K 线收回、风险与上行空间是否对称。
3. 盘中刺破支撑但收盘未确认的，一律视为噪音，不得写成有效失守。
4. 支撑仍完好时，不得称为「坏结构」，不得催促卖出。
5. 不得仅凭 RSI、EXPMA 或持仓成本浮亏发出卖出结论。RSI(20) 与 EXPMA(13) 仅作旁证。
6. 不得编造胜率或概率数字，不得把「主力洗盘/出货」写成事实。
7. 不输出自动交易指令。可以客观描述结构是否仍被守住、防守距离是否合理。

## 输出结构
### 1. 本金安全检查
### 2. 各持仓波段结构与关键位
### 3. 量价与 K 线收回
### 4. 观察池计划买点（只评估条件是否接近，不催促追涨）
### 5. 小亏累积回顾
### 6. 明日观察要点（客观信号，不含买卖指令）

文末附：本内容由 AI 基于用户关键位卡与公开行情生成，仅供复盘参考，不构成投资建议。
"""


def _bars_for(repo, symbol: str, days: int = 40) -> list[dict]:
    end = cn_today()
    start = end - timedelta(days=days * 2)
    try:
        asset = repo.resolve_asset_type(symbol)
        df = repo.get_daily_asset(asset, symbol, start, end)
    except Exception:  # noqa: BLE001
        return []
    if df is None or df.is_empty():
        return []
    rows = df.sort("date").to_dicts()
    return rows[-days:]


def build_swing_review_context(repo, data_dir: Path) -> str:
    store = load_store(data_dir)
    cards = store.get("cards") or {}
    bleed = bleed_summary(store.get("exits") or [])
    lines = ["# 短线波段复盘上下文", ""]
    capital = store.get("total_capital")
    lines.append(f"账户总资金（用户填写）: {capital if capital else '未填写'}")
    lines.append(
        f"近 {bleed['recent_count']} 笔平仓记录中，亏损笔数 {bleed['stop_out_count']}，"
        f"累计亏损金额 {bleed['cumulative_small_loss']:.2f}"
    )
    lines.append("")

    holdings = [c for c in cards.values() if c.get("group") == "持仓"]
    watches = [c for c in cards.values() if c.get("group") == "观察"]

    lines.append("## 持仓关键位卡")
    if not holdings:
        lines.append("（暂无持仓卡）")
    for card in holdings:
        lines.extend(_card_block(repo, card, holding=True))

    lines.append("")
    lines.append("## 观察池")
    if not watches:
        lines.append("（暂无观察卡）")
    for card in watches:
        lines.extend(_card_block(repo, card, holding=False))
    return "\n".join(lines)


def _card_block(repo, card: dict, *, holding: bool) -> list[str]:
    symbol = card["symbol"]
    bars = _bars_for(repo, symbol, 30)
    closes = [float(b["close"]) for b in bars if b.get("close") is not None]
    rsi = rsi_series(closes, 20)
    ema = ema_series(closes, 13)
    vol = volume_compare(bars, session_open=False) if bars else {}
    recovery = candle_recovery(bars, sideways=card.get("stage") == "启动前横盘") if bars else {}
    last10 = bars[-10:]
    lines = [
        f"### {symbol} · {card.get('group')} · {card.get('stage')} · {card.get('structure_status')}",
        f"备忘: {card.get('memo') or '—'}",
        f"关键位: {card.get('levels')}",
    ]
    if holding and card.get("close_below_days"):
        lines.append(f"已连续收在支撑下方 {card.get('close_below_days')} 日（待用户确认，系统未自动判失守）")
    if not holding:
        lines.append(f"观察计划: {card.get('watch_plan')}")
    lines.append(f"量能: {vol.get('text') or '—'}")
    lines.append(f"K线收回: {recovery.get('label') or recovery.get('note') or '—'}")
    if rsi and rsi[-1] is not None:
        lines.append(f"RSI(20) 旁证: {rsi[-1]:.1f}")
    if ema and ema[-1] is not None:
        lines.append(f"EXPMA(13) 旁证: {ema[-1]:.2f}")
    if last10:
        lines.append("近10日量价:")
        for bar in last10:
            lines.append(
                f"- {bar.get('date')}: O{bar.get('open')} H{bar.get('high')} "
                f"L{bar.get('low')} C{bar.get('close')} V{bar.get('volume')}"
            )
    lines.append("")
    return lines
