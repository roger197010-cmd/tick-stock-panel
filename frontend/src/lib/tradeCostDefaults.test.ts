import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

describe('unified 5bp stamp tax defaults', () => {
  it('strategy backtest UI defaults to 0.5 permille', () => {
    const text = readFileSync(resolve(__dirname, '../pages/backtest/StrategyBacktest.tsx'), 'utf8')
    expect(text).toContain("saved?.stampTax ?? '0.5'")
    expect(text).not.toContain("saved?.stampTax ?? '1'")
  })

  it('paper account UI defaults to 0.5 permille', () => {
    const text = readFileSync(resolve(__dirname, '../custom/paper/Page.tsx'), 'utf8')
    expect(text).toContain("stampQian: src.stampQian ?? '0.5'")
  })
})
