import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { QK } from '@/lib/queryKeys'

export function BleedReview() {
  const qc = useQueryClient()
  const query = useQuery({ queryKey: QK.swingCards, queryFn: api.swingCards })
  const bleed = query.data?.bleed
  const [symbol, setSymbol] = useState('')
  const [pnl, setPnl] = useState('')
  const [reason, setReason] = useState('')
  const add = useMutation({
    mutationFn: () => api.swingAddExit({
      symbol,
      pnl_amount: Number(pnl),
      reason,
      closed_at: new Date().toISOString().slice(0, 10),
    }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: QK.swingCards })
      setSymbol('')
      setPnl('')
      setReason('')
    },
  })
  return (
    <div className="rounded-xl border border-border bg-surface/40 p-3 text-xs">
      <div className="font-medium text-foreground">小亏累积回顾</div>
      <div className="mt-1 text-secondary">
        近 {bleed?.recent_count ?? 0} 笔记录中，亏损 {bleed?.stop_out_count ?? 0} 笔，累计金额 {(bleed?.cumulative_small_loss ?? 0).toFixed(2)}。
        用来发现过紧防守或仓促入场是否在侵蚀本金。
      </div>
      <div className="mt-2 flex flex-wrap gap-1">
        <input className="h-7 rounded border border-border bg-base px-1.5" placeholder="代码" value={symbol} onChange={e => setSymbol(e.target.value)} />
        <input className="h-7 w-24 rounded border border-border bg-base px-1.5" placeholder="盈亏金额" value={pnl} onChange={e => setPnl(e.target.value)} />
        <input className="h-7 rounded border border-border bg-base px-1.5" placeholder="原因（可选）" value={reason} onChange={e => setReason(e.target.value)} />
        <button type="button" className="rounded bg-accent px-2 text-white" disabled={!symbol || !pnl} onClick={() => add.mutate()}>记一笔</button>
      </div>
    </div>
  )
}
