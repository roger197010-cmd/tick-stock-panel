import type { WatchlistEntry } from '@/lib/api'

/** 与后端 watchlist 分组名上限保持一致 */
export const WATCHLIST_GROUP_NAME_MAX = 24

export function uniqueSymbols(symbols: Array<string | null | undefined>): string[] {
  const seen = new Set<string>()
  const out: string[] = []
  for (const raw of symbols) {
    const symbol = String(raw ?? '').trim()
    if (!symbol || seen.has(symbol)) continue
    seen.add(symbol)
    out.push(symbol)
  }
  return out
}

export function clipWatchlistGroupName(name: string): string {
  return name.trim().slice(0, WATCHLIST_GROUP_NAME_MAX)
}

/** 默认分组名优先用板块名；重名时改用「日期-板块名」，并截断到后端上限。 */
export function defaultSectorGroupName(
  sectorName: string,
  date?: string | null,
  existingNames: string[] = [],
): string {
  const taken = new Set(existingNames.map(name => name.trim().toLowerCase()).filter(Boolean))
  const base = clipWatchlistGroupName(sectorName) || '板块'
  if (!taken.has(base.toLowerCase())) return base
  const dated = clipWatchlistGroupName(date ? `${date}-${sectorName}` : sectorName) || base
  return dated
}

export function countGroupImport(
  symbols: string[],
  entries: WatchlistEntry[],
  groupId: string,
): { imported: number; already: number; total: number } {
  const unique = uniqueSymbols(symbols)
  const inGroup = new Set(
    entries
      .filter(entry => entry.group_ids?.includes(groupId))
      .map(entry => entry.symbol),
  )
  const already = unique.filter(symbol => inGroup.has(symbol)).length
  return { imported: unique.length - already, already, total: unique.length }
}

export function formatGroupImportMessage(
  groupName: string,
  imported: number,
  already: number,
): string {
  if (imported === 0 && already > 0) {
    return `这 ${already} 只成分股已在「${groupName}」中`
  }
  if (already > 0) {
    return `已导入 ${imported} 只到「${groupName}」，${already} 只已在该分组中`
  }
  return `已导入 ${imported} 只到「${groupName}」`
}
