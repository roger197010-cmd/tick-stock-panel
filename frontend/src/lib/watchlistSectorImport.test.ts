import { describe, expect, it } from 'vitest'
import {
  countGroupImport,
  defaultSectorGroupName,
  formatGroupImportMessage,
  uniqueSymbols,
} from './watchlistSectorImport'

describe('watchlistSectorImport', () => {
  it('deduplicates constituent symbols and ignores blanks', () => {
    expect(uniqueSymbols(['000001.SZ', ' 000001.SZ ', '', '300001.SZ', null])).toEqual([
      '000001.SZ',
      '300001.SZ',
    ])
  })

  it('defaults to the sector name and falls back to date-sector when duplicated', () => {
    expect(defaultSectorGroupName('人工智能')).toBe('人工智能')
    expect(defaultSectorGroupName('人工智能', '2026-12-19', ['人工智能'])).toBe('2026-12-19-人工智能')
    expect(defaultSectorGroupName('这是一个非常非常非常非常非常非常长的板块名称用来测试截断', '2026-12-19')).toHaveLength(24)
  })

  it('counts stocks already in the target group separately from newly imported ones', () => {
    const stats = countGroupImport(
      ['000001.SZ', '300001.SZ', '688001.SH', '000001.SZ'],
      [
        { symbol: '000001.SZ', added_at: '', group_ids: ['g1'] },
        { symbol: '300001.SZ', added_at: '', group_ids: ['g2'] },
      ],
      'g1',
    )
    expect(stats).toEqual({ imported: 2, already: 1, total: 3 })
  })

  it('writes a Chinese confirmation covering imported and already-present counts', () => {
    expect(formatGroupImportMessage('人工智能', 12, 3)).toBe('已导入 12 只到「人工智能」，3 只已在该分组中')
    expect(formatGroupImportMessage('人工智能', 0, 8)).toBe('这 8 只成分股已在「人工智能」中')
    expect(formatGroupImportMessage('人工智能', 5, 0)).toBe('已导入 5 只到「人工智能」')
  })
})
