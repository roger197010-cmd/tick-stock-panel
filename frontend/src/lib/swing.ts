export interface SwingLevel {
  price?: number | null
  low?: number | null
  high?: number | null
  note?: string
}

export interface SwingWatchPlan {
  entry_condition?: string
  entry_low?: number | null
  entry_high?: number | null
  defense?: number | null
  amount?: number | null
}

export interface SwingCard {
  overheat?: { triggered: boolean; auto_exit: boolean; message: string | null }
  symbol: string
  group: '持仓' | '观察'
  stage: '启动前横盘' | '刚拉起' | '回撤消化' | '再次上攻'
  levels: Record<string, SwingLevel | null>
  structure_status: string
  close_below_days: number
  memo: string
  watch_plan: SwingWatchPlan
  quote?: { price?: number | null; high?: number | null; low?: number | null; change_pct?: number | null; volume?: number | null }
  distances?: {
    to_support?: { pct: number; diff: number; text: string } | null
    to_resistance?: { pct: number; diff: number; text: string } | null
    to_prev_high?: { pct: number; diff: number; text: string } | null
    support_price?: number | null
    near_resistance?: number | null
    prev_high?: number | null
  }
  volume?: { text?: string | null; state?: string | null }
  recovery?: { label?: string | null; note?: string | null; objective_only?: boolean }
  aux?: { rsi20?: number | null; expma13?: number | null; note?: string }
  cost?: { cost_price: number; qty?: number; unrealized_pct: number; unrealized_amount: number } | null
  watch_risk?: {
    risk_amount?: number | null
    risk_pct_of_capital?: number | null
    reward_risk?: number | null
    computable?: boolean
    reason?: string | null
  }
  in_entry_zone?: boolean
}

export interface SwingCardsPayload {
  total_capital: number | null
  holdings: SwingCard[]
  watchlist: SwingCard[]
  cards: SwingCard[]
  bleed: {
    recent_count: number
    stop_out_count: number
    cumulative_small_loss: number
    items: Array<{ symbol: string; closed_at: string; pnl_amount: number; reason?: string; note?: string }>
  }
  realtime_order: string[]
}

export const SWING_STAGES = ['启动前横盘', '刚拉起', '回撤消化', '再次上攻'] as const
export const SWING_GROUPS = ['持仓', '观察'] as const

export function levelValue(level?: SwingLevel | null): number | null {
  if (!level) return null
  if (level.low != null) return level.low
  if (level.price != null) return level.price
  if (level.high != null) return level.high
  return null
}

export function swingPriceLines(card?: SwingCard | null) {
  if (!card) return []
  const lines: { value: number; label: string; color: string }[] = []
  const push = (level: SwingLevel | null | undefined, label: string, color: string) => {
    const value = levelValue(level)
    if (value != null) lines.push({ value, label, color })
    if (level?.high != null && level.low != null && level.high !== level.low) {
      lines.push({ value: level.high, label: `${label}上沿`, color })
    }
  }
  push(card.levels?.support, '防守线', '#f59e0b')
  push(card.levels?.strengthen, '转强位', '#38bdf8')
  push(card.levels?.resistance, '压力/前高', '#f43f5e')
  push(card.levels?.trail_defense, '移动防守', '#a78bfa')
  push(card.levels?.swing_low, '这段低点', '#94a3b8')
  return lines
}
