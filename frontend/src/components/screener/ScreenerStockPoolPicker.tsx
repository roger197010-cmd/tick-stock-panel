import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ListPlus, Search, X } from 'lucide-react'
import { WatchlistGroupMenu } from '@/components/WatchlistAddMenu'
import { toast } from '@/components/Toast'
import { api } from '@/lib/api'
import { QK } from '@/lib/queryKeys'

export function ScreenerStockPoolPicker({
  symbols,
  onChange,
  assetType = 'stock',
}: {
  symbols: string[]
  onChange: (symbols: string[]) => void
  assetType?: 'stock' | 'etf'
}) {
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const searchAssetTypes = assetType === 'etf' ? 'stock,etf' : 'stock'
  const search = useQuery({
    queryKey: QK.instrumentSearch(query, searchAssetTypes),
    queryFn: () => api.instrumentSearch(query, 20, searchAssetTypes),
    enabled: query.trim().length > 0,
    staleTime: 30_000,
  })
  const watchlist = useQuery({
    queryKey: QK.watchlist,
    queryFn: api.watchlistList,
    staleTime: 30_000,
  })
  const watchlistEntries = watchlist.data?.symbols ?? []
  const watchlistCounts = useMemo(() => {
    const counts: Record<string, number> = { ungrouped: 0 }
    for (const entry of watchlistEntries) {
      const gids = entry.group_ids ?? []
      if (gids.length === 0) counts.ungrouped += 1
      else for (const gid of gids) counts[gid] = (counts[gid] ?? 0) + 1
    }
    return counts
  }, [watchlistEntries])

  useEffect(() => {
    const onClick = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', onClick)
    return () => document.removeEventListener('mousedown', onClick)
  }, [])

  const setSymbols = (next: string[]) => onChange(Array.from(new Set(next)))
  const importFromWatchlist = (groupId: string | null) => {
    const entries = groupId === 'all'
      ? watchlistEntries
      : groupId == null
        ? watchlistEntries.filter(entry => !(entry.group_ids?.length))
        : watchlistEntries.filter(entry => !!entry.group_ids?.includes(groupId))
    if (entries.length === 0) {
      toast('该分组暂无股票，无法作为股票池', 'error')
      return
    }
    setSymbols(entries.map(entry => entry.symbol))
  }

  return (
    <div className="flex min-w-0 flex-wrap items-center gap-1.5" ref={ref}>
      <span className="text-[11px] text-muted">股票池</span>
      <div className="relative">
        <Search className="pointer-events-none absolute left-2 top-1/2 h-3 w-3 -translate-y-1/2 text-muted" />
        <input
          type="text"
          value={query}
          onChange={event => { setQuery(event.target.value); setOpen(true) }}
          onFocus={() => { if (query.trim()) setOpen(true) }}
          placeholder="搜索股票加入股票池"
          aria-label="搜索股票加入股票池"
          className="h-7 w-40 rounded-input border border-border bg-surface py-1 pl-7 pr-2 text-[11px] focus:border-accent focus:outline-none"
        />
        {open && (search.data?.results.length ?? 0) > 0 && (
          <div className="absolute left-0 top-full z-50 mt-1 max-h-56 w-64 overflow-y-auto rounded-card border border-border bg-base shadow-xl">
            {search.data!.results.map(item => {
              const added = symbols.includes(item.symbol)
              return (
                <button
                  key={item.symbol}
                  type="button"
                  disabled={added}
                  onClick={() => {
                    setSymbols([...symbols, item.symbol])
                    setQuery('')
                    setOpen(false)
                  }}
                  className={`flex w-full items-center gap-2 px-3 py-2 text-left text-xs ${added ? 'cursor-default text-muted' : 'text-foreground hover:bg-elevated'}`}
                >
                  <span className="w-[78px] shrink-0 font-mono">{item.symbol}</span>
                  <span className="min-w-0 flex-1 truncate text-secondary">{item.name}</span>
                </button>
              )
            })}
          </div>
        )}
      </div>
      <span className={`whitespace-nowrap text-[11px] font-medium ${symbols.length === 0 ? 'text-amber-400' : 'text-accent'}`}>
        {symbols.length === 0 ? '全市场' : `共 ${symbols.length} 只`}
      </span>
      <WatchlistGroupMenu
        onSelect={importFromWatchlist}
        disabled={watchlist.isLoading || watchlistEntries.length === 0}
        includeAll
        counts={watchlistCounts}
        total={watchlistEntries.length}
        disableEmpty
        menuLabel="导入自选分组"
        align="right"
        triggerClassName="inline-flex h-7 items-center gap-1 whitespace-nowrap rounded-input border border-border bg-surface px-2 text-[11px] text-secondary transition-colors hover:border-accent/50 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
        title="选择自选分组作为股票池"
        ariaLabel="从自选分组导入股票池"
      >
        <ListPlus className="h-3 w-3" />
        {watchlist.isLoading ? '加载…' : watchlistEntries.length === 0 ? '自选空' : '导入自选'}
      </WatchlistGroupMenu>
      <button
        type="button"
        onClick={() => setSymbols([])}
        disabled={symbols.length === 0}
        className="inline-flex h-7 items-center gap-1 whitespace-nowrap rounded-input border border-border bg-surface px-2 text-[11px] text-secondary transition-colors hover:border-danger/50 hover:text-danger disabled:cursor-not-allowed disabled:opacity-50"
        title="恢复全市场"
      >
        <X className="h-3 w-3" />
        全市场
      </button>
    </div>
  )
}
