export const SECTOR_CONCENTRATION_THRESHOLD = 0.4

export function sectorConcentrationWarning(
  rows: Array<Record<string, unknown>>,
  threshold = SECTOR_CONCENTRATION_THRESHOLD,
): string | null {
  const industries = rows
    .map(row => {
      const raw = row.industry
        ?? row['所属同花顺行业']
        ?? row['ext_hy_ths.所属同花顺行业']
        ?? row.sector
      return typeof raw === 'string' ? raw.split('-')[0].trim() : ''
    })
    .filter(Boolean)
  if (industries.length < 3) return null
  const counts = new Map<string, number>()
  for (const name of industries) counts.set(name, (counts.get(name) ?? 0) + 1)
  let top = ''
  let topCount = 0
  for (const [name, count] of counts) {
    if (count > topCount) {
      top = name
      topCount = count
    }
  }
  const share = topCount / industries.length
  if (share < threshold) return null
  return `行业集中度偏高：${top} 占 ${topCount}/${industries.length}（${Math.round(share * 100)}%），超过 ${Math.round(threshold * 100)}%。先减这一行业的仓位，不要再加同一行业。`
}
