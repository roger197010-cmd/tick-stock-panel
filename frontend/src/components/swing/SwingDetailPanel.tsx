import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { cn } from '@/lib/cn'
import { SwingCardEditor } from './SwingCardEditor'

export function SwingDetailPanel({ symbol }: { symbol: string }) {
  const qc = useQueryClient()
  const [editing, setEditing] = useState(false)
  const [showExpma, setShowExpma] = useState(false)
  const [showRsi, setShowRsi] = useState(false)
  const query = useQuery({
    queryKey: QK.swingCard(symbol),
    queryFn: () => api.swingCard(symbol),
    retry: false,
  })
  const card = query.data
  const invalidate = () => {
    qc.invalidateQueries({ queryKey: QK.swingCards })
    qc.invalidateQueries({ queryKey: QK.swingCard(symbol) })
  }
  const confirm = useMutation({ mutationFn: () => api.swingConfirmBreakdown(symbol), onSuccess: invalidate })
  const watch = useMutation({ mutationFn: () => api.swingContinueWatch(symbol), onSuccess: invalidate })
  const restore = useMutation({ mutationFn: () => api.swingRestoreHolding(symbol), onSuccess: invalidate })

  if (query.isError || !card) {
    return (
      <div className="border-t border-border/60 px-3 py-2 text-xs text-secondary">
        尚未建立波段关键位卡。
        <button type="button" className="ml-2 text-accent" onClick={() => setEditing(true)}>立即填写</button>
        {editing && <SwingCardEditor symbol={symbol} onClose={() => setEditing(false)} onSaved={invalidate} />}
      </div>
    )
  }

  const confirmed = card.structure_status === '已确认有效失守'
  const pending = card.structure_status === '收盘跌破待观察'

  return (
    <div className={cn('border-t px-3 py-2 text-xs', confirmed ? 'border-danger/40 bg-danger/5' : 'border-border/60')}>
      <div className="mb-1 flex flex-wrap items-center gap-2">
        <span className="font-medium text-foreground">波段关键位</span>
        <span className="rounded bg-elevated px-1.5 py-0.5">{card.group}</span>
        <span className="rounded bg-elevated px-1.5 py-0.5">{card.stage}</span>
        <span className={cn('rounded px-1.5 py-0.5', confirmed ? 'bg-danger/15 text-danger' : pending ? 'bg-warning/15 text-warning' : 'bg-elevated')}>
          {card.structure_status}{card.close_below_days ? ` · 已连续收在支撑下方第 ${card.close_below_days} 日` : ''}
        </span>
        <button type="button" className="ml-auto text-accent" onClick={() => setEditing(true)}>编辑</button>
      </div>
      {confirmed && (
        <div className="mb-2 rounded border border-danger/40 bg-danger/10 px-2 py-1.5 text-danger">
          本金风控警示：支撑已确认有效失守。先减仓或离场，把回撤停住。系统不会自动下单。
        </div>
      )}
      <div className="grid gap-2 md:grid-cols-2">
        <div className="space-y-0.5 text-secondary">
          <div>{card.distances?.to_support?.text ?? '距支撑 —'}</div>
          <div>{card.distances?.to_resistance?.text ?? '距近压 —'}　{card.distances?.to_prev_high?.text ?? ''}</div>
          <div>量能：{card.volume?.text ?? '—'}</div>
          <div>K线收回：{card.recovery?.label ?? card.recovery?.note ?? '—'}</div>
          {card.memo && <div>备忘：{card.memo}</div>}
        </div>
        <div className="space-y-0.5 text-secondary">
          {card.group === '持仓' && card.cost && (
            <div className="rounded border border-border/50 px-2 py-1">
              成本 {card.cost.cost_price.toFixed(2)} · 浮盈亏 {card.cost.unrealized_pct.toFixed(2)}%
              <div className="text-[10px] text-muted">成本与浮盈亏单独列出，不参与结构判定。</div>
              {card.overheat?.triggered && (
                <div className="mt-1 text-warning">{card.overheat.message}</div>
              )}
            </div>
          )}
          {card.group === '观察' && (
            <div>
              <div>计划：{card.watch_plan?.entry_condition || '—'}</div>
              {card.watch_risk?.computable ? (
                <div>单笔最大本金风险 {card.watch_risk.risk_amount?.toFixed(0)} 元
                  {card.watch_risk.risk_pct_of_capital != null ? `（${card.watch_risk.risk_pct_of_capital.toFixed(2)}%）` : ''}
                  {card.watch_risk.reward_risk != null ? ` · 盈亏比 ${card.watch_risk.reward_risk.toFixed(2)}` : ''}
                </div>
              ) : <div>{card.watch_risk?.reason ?? '风险收益待补全计划'}</div>}
              {card.in_entry_zone && <div className="text-accent">进入观察买点区</div>}
            </div>
          )}
        </div>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <button type="button" onClick={() => setShowExpma(v => !v)} className={cn('rounded border px-2 py-0.5', showExpma ? 'border-accent text-accent' : 'border-border text-secondary')}>EXPMA 13 · 仅作旁证</button>
        <button type="button" onClick={() => setShowRsi(v => !v)} className={cn('rounded border px-2 py-0.5', showRsi ? 'border-accent text-accent' : 'border-border text-secondary')}>RSI 20 · 仅作旁证</button>
        {showExpma && <span>EXPMA(13) {card.aux?.expma13 != null ? card.aux.expma13.toFixed(2) : '—'}</span>}
        {showRsi && <span>RSI(20) {card.aux?.rsi20 != null ? card.aux.rsi20.toFixed(1) : '—'}</span>}
      </div>
      {pending && (
        <div className="mt-2 flex flex-wrap gap-2">
          <button type="button" className="rounded border border-danger/40 px-2 py-1 text-danger" onClick={() => confirm.mutate()}>确认有效失守</button>
          <button type="button" className="rounded border border-border px-2 py-1" onClick={() => watch.mutate()}>继续观察</button>
        </div>
      )}
      {card.structure_status === '正常守住' && (
        <button type="button" className="mt-2 rounded border border-border px-2 py-1" onClick={() => restore.mutate()}>恢复正常守住</button>
      )}
      {editing && <SwingCardEditor symbol={symbol} initial={card} onClose={() => setEditing(false)} onSaved={invalidate} />}
    </div>
  )
}
