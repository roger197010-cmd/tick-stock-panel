import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { QK } from '@/lib/queryKeys'

export function G1MacroGateBanner({ asOf }: { asOf?: string }) {
  const query = useQuery({
    queryKey: QK.g1Gate(asOf ?? ''),
    queryFn: () => api.regimeG1(asOf),
    staleTime: 60_000,
  })
  const gate = query.data
  if (!gate) return null
  const closed = gate.available && !gate.allow_new_entries
  return (
    <div
      role="status"
      className={`rounded-md border px-2.5 py-1.5 text-xs ${
        closed
          ? 'border-warning/40 bg-warning/10 text-warning'
          : 'border-border bg-surface text-secondary'
      }`}
    >
      <div className="font-medium text-foreground">{gate.label}</div>
      <div className="mt-0.5 text-[11px] text-muted">{gate.main_board_scope}</div>
    </div>
  )
}
