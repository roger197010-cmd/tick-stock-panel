import { useState } from 'react'
import { Modal } from '@/components/Modal'
import { api } from '@/lib/api'
import { SWING_GROUPS, SWING_STAGES, type SwingCard, type SwingLevel } from '@/lib/swing'

const LEVELS: { key: string; label: string }[] = [
  { key: 'swing_low', label: '这段低点（波段起点）' },
  { key: 'support', label: '核心支撑 / 突破位（防守线）' },
  { key: 'strengthen', label: '短期转强位' },
  { key: 'resistance', label: '上方压力 / 前高（附近压力不是波段终点）' },
  { key: 'trail_defense', label: '盈利保护 / 移动防守位（可选）' },
]

function LevelFields({ label, value, onChange }: { label: string; value: SwingLevel; onChange: (v: SwingLevel) => void }) {
  return (
    <div className="rounded-lg border border-border/60 p-2 space-y-1">
      <div className="text-[11px] text-secondary">{label}</div>
      <div className="grid grid-cols-3 gap-1">
        <input className="h-7 rounded border border-border bg-base px-1.5 text-xs" placeholder="单价" value={value.price ?? ''} onChange={e => onChange({ ...value, price: e.target.value === '' ? null : Number(e.target.value) })} />
        <input className="h-7 rounded border border-border bg-base px-1.5 text-xs" placeholder="区间低" value={value.low ?? ''} onChange={e => onChange({ ...value, low: e.target.value === '' ? null : Number(e.target.value) })} />
        <input className="h-7 rounded border border-border bg-base px-1.5 text-xs" placeholder="区间高" value={value.high ?? ''} onChange={e => onChange({ ...value, high: e.target.value === '' ? null : Number(e.target.value) })} />
      </div>
      <input className="h-7 w-full rounded border border-border bg-base px-1.5 text-xs" placeholder="一句依据" value={value.note ?? ''} onChange={e => onChange({ ...value, note: e.target.value })} />
    </div>
  )
}

export function SwingCardEditor({ symbol, initial, onClose, onSaved }: {
  symbol: string
  initial?: SwingCard | null
  onClose: () => void
  onSaved: () => void
}) {
  const [group, setGroup] = useState<SwingCard['group']>(initial?.group ?? '观察')
  const [stage, setStage] = useState<SwingCard['stage']>(initial?.stage ?? '启动前横盘')
  const [memo, setMemo] = useState(initial?.memo ?? '')
  const [levels, setLevels] = useState<Record<string, SwingLevel>>(() => {
    const out: Record<string, SwingLevel> = {}
    for (const item of LEVELS) out[item.key] = initial?.levels?.[item.key] ?? {}
    return out
  })
  const [plan, setPlan] = useState(initial?.watch_plan ?? {})
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  const save = async () => {
    setSaving(true)
    setError('')
    try {
      await api.swingCardSave(symbol, {
        symbol,
        group,
        stage,
        memo,
        levels,
        watch_plan: plan,
        structure_status: initial?.structure_status ?? '正常守住',
        close_below_days: initial?.close_below_days ?? 0,
      })
      onSaved()
      onClose()
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存失败')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal onClose={onClose} ariaLabel={`波段关键位卡 ${symbol}`} panelClassName="w-[92vw] max-w-xl bg-surface border border-border rounded-card shadow-xl p-4">
      <div className="mb-2 text-sm font-medium">波段关键位卡 · {symbol}</div>
      <div className="max-h-[70vh] space-y-3 overflow-y-auto p-1 text-xs">
        <div className="flex gap-2">
          {SWING_GROUPS.map(g => (
            <button key={g} type="button" onClick={() => setGroup(g)} className={`rounded px-2 py-1 ${group === g ? 'bg-accent/15 text-accent' : 'bg-elevated text-secondary'}`}>{g}</button>
          ))}
        </div>
        <div className="flex flex-wrap gap-1">
          {SWING_STAGES.map(s => (
            <button key={s} type="button" onClick={() => setStage(s)} className={`rounded px-2 py-1 ${stage === s ? 'bg-accent/15 text-accent' : 'bg-elevated text-secondary'}`}>{s}</button>
          ))}
        </div>
        {LEVELS.map(item => (
          <LevelFields key={item.key} label={item.label} value={levels[item.key]} onChange={v => setLevels(s => ({ ...s, [item.key]: v }))} />
        ))}
        {group === '观察' && (
          <div className="space-y-1 rounded-lg border border-border/60 p-2">
            <div className="text-secondary">观察池计划（不含成本/止损）</div>
            <input className="h-7 w-full rounded border border-border bg-base px-1.5" placeholder="想等的买点条件" value={plan.entry_condition ?? ''} onChange={e => setPlan(p => ({ ...p, entry_condition: e.target.value }))} />
            <div className="grid grid-cols-2 gap-1">
              <input className="h-7 rounded border border-border bg-base px-1.5" placeholder="计划买点低" value={plan.entry_low ?? ''} onChange={e => setPlan(p => ({ ...p, entry_low: e.target.value === '' ? null : Number(e.target.value) }))} />
              <input className="h-7 rounded border border-border bg-base px-1.5" placeholder="计划买点高" value={plan.entry_high ?? ''} onChange={e => setPlan(p => ({ ...p, entry_high: e.target.value === '' ? null : Number(e.target.value) }))} />
              <input className="h-7 rounded border border-border bg-base px-1.5" placeholder="防守底" value={plan.defense ?? ''} onChange={e => setPlan(p => ({ ...p, defense: e.target.value === '' ? null : Number(e.target.value) }))} />
              <input className="h-7 rounded border border-border bg-base px-1.5" placeholder="计划金额" value={plan.amount ?? ''} onChange={e => setPlan(p => ({ ...p, amount: e.target.value === '' ? null : Number(e.target.value) }))} />
            </div>
          </div>
        )}
        <input className="h-7 w-full rounded border border-border bg-base px-1.5" placeholder="一句当下备忘" value={memo} onChange={e => setMemo(e.target.value)} />
        {error && <div className="text-danger">{error}</div>}
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onClose} className="rounded border border-border px-3 py-1">取消</button>
          <button type="button" disabled={saving} onClick={save} className="rounded bg-accent px-3 py-1 text-white">{saving ? '保存中…' : '保存'}</button>
        </div>
      </div>
    </Modal>
  )
}
