"""A-share transaction cost defaults shared by API, backtest, paper, and UI contracts.

Current sell-side stamp tax is 5bp (0.0005). Commission and slippage stay at the
existing strategy-backtest defaults so UI and API round-trip the same numbers.
"""
from __future__ import annotations

DEFAULT_COMMISSION_PCT = 0.0002
DEFAULT_STAMP_TAX_PCT = 0.0005
DEFAULT_SLIPPAGE_BPS = 5.0

# Paper accounts historically used 万2.5 commission; stamp tax now matches 5bp.
PAPER_DEFAULT_COMMISSION_PCT = 0.00025
PAPER_DEFAULT_STAMP_TAX_PCT = 0.0005
PAPER_DEFAULT_SLIPPAGE_BPS = 5.0


def round_trip_cost_pct(
    commission_pct: float = DEFAULT_COMMISSION_PCT,
    stamp_tax_pct: float = DEFAULT_STAMP_TAX_PCT,
    slippage_bps: float = DEFAULT_SLIPPAGE_BPS,
) -> float:
    """Buy+sell commission and slippage, plus sell-side stamp tax."""
    slip = float(slippage_bps) / 10_000.0
    return 2.0 * float(commission_pct) + float(stamp_tax_pct) + 2.0 * slip


def resolve_stamp_tax_pct(value: float | None) -> float:
    return DEFAULT_STAMP_TAX_PCT if value is None else float(value)


def resolve_commission_pct(value: float | None, *, fees_pct: float | None = None) -> float:
    if value is not None:
        return float(value)
    if fees_pct is not None:
        return float(fees_pct)
    return DEFAULT_COMMISSION_PCT
