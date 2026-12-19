import { useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { FolderPlus } from 'lucide-react'
import { Modal } from '@/components/Modal'
import { toast } from '@/components/Toast'
import { api } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { DEFAULT_WATCHLIST_GROUP_COLOR } from '@/lib/watchlist-group-colors'
import {
  clipWatchlistGroupName,
  countGroupImport,
  defaultSectorGroupName,
  formatGroupImportMessage,
  uniqueSymbols,
  WATCHLIST_GROUP_NAME_MAX,
} from '@/lib/watchlistSectorImport'

export function ImportSectorWatchlistButton({
  sectorName,
  symbols,
  date,
  disabled = false,
  className = '',
}: {
  sectorName: string
  symbols: string[]
  date?: string | null
  disabled?: boolean
  className?: string
}) {
  const [open, setOpen] = useState(false)
  const unique = useMemo(() => uniqueSymbols(symbols), [symbols])
  const unavailable = disabled || unique.length === 0

  return (
    <>
      <button
        type="button"
        disabled={unavailable}
        onClick={() => setOpen(true)}
        title={unique.length ? `将 ${unique.length} 只成分股导入自选分组` : '暂无成分股可导入'}
        className={`inline-flex h-7 items-center gap-1 rounded-btn border border-border bg-surface px-2 text-[11px] font-medium text-secondary transition-colors hover:border-accent/50 hover:text-accent disabled:cursor-not-allowed disabled:opacity-50 ${className}`}
      >
        <FolderPlus className="h-3.5 w-3.5" />
        导入自选
      </button>
      {open && (
        <ImportSectorWatchlistDialog
          sectorName={sectorName}
          symbols={unique}
          date={date}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  )
}

function ImportSectorWatchlistDialog({
  sectorName,
  symbols,
  date,
  onClose,
}: {
  sectorName: string
  symbols: string[]
  date?: string | null
  onClose: () => void
}) {
  const qc = useQueryClient()
  const groupsQuery = useQuery({ queryKey: QK.watchlistGroups, queryFn: api.watchlistGroups, staleTime: 30_000 })
  const groups = groupsQuery.data?.groups ?? []
  const [mode, setMode] = useState<'existing' | 'new'>('existing')
  const [groupId, setGroupId] = useState('')
  const [name, setName] = useState(() => defaultSectorGroupName(sectorName, date))
  const [submitting, setSubmitting] = useState(false)
  const titleId = 'import-sector-watchlist-title'

  useEffect(() => {
    if (groupsQuery.isLoading) return
    if (!groups.length) {
      setMode('new')
      return
    }
    setGroupId(current => current || groups[0].id)
  }, [groups, groupsQuery.isLoading])

  useEffect(() => {
    setName(defaultSectorGroupName(sectorName, date, groups.map(group => group.name)))
  }, [sectorName, date, groups])

  const submit = async () => {
    if (submitting) return
    setSubmitting(true)
    try {
      let targetId = groupId
      let targetName = groups.find(group => group.id === groupId)?.name ?? ''
      if (mode === 'new') {
        const created = await api.watchlistGroupCreate(clipWatchlistGroupName(name), DEFAULT_WATCHLIST_GROUP_COLOR)
        targetId = created.group.id
        targetName = created.group.name
        qc.setQueryData(QK.watchlistGroups, { groups: created.groups })
      }
      if (!targetId) throw new Error('请选择一个自选分组')
      const current = await api.watchlistList()
      const stats = countGroupImport(symbols, current.symbols, targetId)
      await api.watchlistBatchAdd(symbols, '', targetId)
      await Promise.all([
        qc.invalidateQueries({ queryKey: QK.watchlist }),
        qc.invalidateQueries({ queryKey: QK.watchlistGroups }),
        qc.invalidateQueries({ queryKey: ['watchlist-enriched'] }),
      ])
      toast(formatGroupImportMessage(targetName, stats.imported, stats.already), 'success')
      onClose()
    } catch (error) {
      toast(error instanceof Error ? error.message : '导入自选失败', 'error')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Modal
      onClose={onClose}
      labelledBy={titleId}
      panelClassName="w-[92vw] max-w-md rounded-card border border-border bg-base p-4 shadow-2xl"
    >
      <h2 id={titleId} className="text-sm font-semibold text-foreground">导入成分股到自选分组</h2>
      <p className="mt-1 text-xs text-muted">
        {sectorName} · 共 {symbols.length} 只成分股，已在目标分组中的股票会自动跳过。
      </p>

      <div className="mt-3 flex gap-2">
        <button
          type="button"
          onClick={() => setMode('existing')}
          disabled={!groups.length}
          className={`h-7 rounded-btn border px-2.5 text-xs ${mode === 'existing' ? 'border-accent/50 bg-accent/10 text-accent' : 'border-border text-secondary'} disabled:opacity-40`}
        >
          已有分组
        </button>
        <button
          type="button"
          onClick={() => setMode('new')}
          className={`h-7 rounded-btn border px-2.5 text-xs ${mode === 'new' ? 'border-accent/50 bg-accent/10 text-accent' : 'border-border text-secondary'}`}
        >
          新建分组
        </button>
      </div>

      {mode === 'existing' ? (
        <label className="mt-3 block text-xs text-secondary">
          选择分组
          <select
            value={groupId}
            onChange={event => setGroupId(event.target.value)}
            className="mt-1 h-8 w-full rounded-input border border-border bg-surface px-2 text-xs text-foreground focus:border-accent/60 focus:outline-none"
          >
            {groups.map(group => (
              <option key={group.id} value={group.id}>{group.name}</option>
            ))}
          </select>
        </label>
      ) : (
        <label className="mt-3 block text-xs text-secondary">
          分组名称
          <input
            value={name}
            maxLength={WATCHLIST_GROUP_NAME_MAX}
            onChange={event => setName(event.target.value)}
            className="mt-1 h-8 w-full rounded-input border border-border bg-surface px-2 text-xs text-foreground focus:border-accent/60 focus:outline-none"
          />
          <span className="mt-1 block text-[10px] text-muted">最多 {WATCHLIST_GROUP_NAME_MAX} 个字符，可直接修改默认名称。</span>
        </label>
      )}

      {groupsQuery.isError && (
        <p className="mt-2 text-xs text-danger">自选分组读取失败，请稍后重试。</p>
      )}

      <div className="mt-4 flex justify-end gap-2">
        <button
          type="button"
          onClick={onClose}
          className="h-8 rounded-btn border border-border px-3 text-xs text-secondary hover:bg-elevated"
        >
          取消
        </button>
        <button
          type="button"
          onClick={() => void submit()}
          disabled={submitting || (mode === 'existing' ? !groupId : !name.trim()) || groupsQuery.isLoading}
          className="h-8 rounded-btn bg-accent px-3 text-xs font-medium text-white hover:bg-accent/90 disabled:opacity-50"
        >
          {submitting ? '导入中…' : '确认导入'}
        </button>
      </div>
    </Modal>
  )
}
