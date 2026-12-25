import { describe, expect, it } from 'vitest'
import { sectorConcentrationWarning } from './sectorConcentration'

describe('sectorConcentrationWarning', () => {
  it('triggers at 40% and stays quiet below the threshold', () => {
    const hot = [
      { industry: '银行' },
      { industry: '银行' },
      { industry: '银行' },
      { industry: '医药' },
    ]
    expect(sectorConcentrationWarning(hot)).toContain('行业集中度偏高')
    const cool = [
      { industry: '银行' },
      { industry: '医药' },
      { industry: '电子' },
      { industry: '汽车' },
    ]
    expect(sectorConcentrationWarning(cool)).toBeNull()
  })
})
