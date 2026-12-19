// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { swingPriceLines, type SwingCard } from './swing'

describe('swingPriceLines', () => {
  it('draws support and resistance bands without sell labels', () => {
    const card = {
      symbol: '600000.SH',
      group: '持仓',
      stage: '回撤消化',
      levels: {
        support: { price: 5.59 },
        resistance: { low: 5.8, high: 6.1 },
      },
      structure_status: '正常守住',
      close_below_days: 0,
      memo: '',
      watch_plan: {},
    } as SwingCard
    const lines = swingPriceLines(card)
    expect(lines.map(l => l.label)).toEqual(expect.arrayContaining(['防守线', '压力/前高', '压力/前高上沿']))
    expect(lines.some(l => /卖出|减仓|离场/.test(l.label))).toBe(false)
  })
})
