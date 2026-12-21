import { AlertTriangle, CheckCircle2, Loader2, ShieldAlert } from 'lucide-react'
import type { BacktestDataHealth } from '@/lib/api'

const STATUS_STYLE = {
  green: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
  amber: 'border-amber-400/30 bg-amber-400/10 text-amber-200',
  red: 'border-danger/30 bg-danger/10 text-danger',
} as const

function sampleText(sample: unknown): string {
  if (sample == null) return ''
  if (typeof sample === 'string' || typeof sample === 'number') return String(sample)
  if (typeof sample === 'object') {
    const row = sample as Record<string, unknown>
    const bits = [
      row.symbol,
      row.date,
      row.from && row.to ? `${row.from} → ${row.to}` : null,
      row.drop_pct != null ? `跌 ${(Number(row.drop_pct) * 100).toFixed(1)}%` : null,
      row.min_date ? `最早 ${row.min_date}` : null,
      row.rows != null ? `${row.rows} 条` : null,
    ].filter(Boolean)
    return bits.join(' · ')
  }
  return ''
}

export function DataHealthCard({
  health,
  loading,
  error,
  onRefresh,
  onBackfill,
  backfillPending,
}: {
  health: BacktestDataHealth | undefined
  loading: boolean
  error: string | null
  onRefresh: () => void
  onBackfill: () => void
  backfillPending: boolean
}) {
  const status = health?.status ?? 'amber'
  const Icon = status === 'green' ? CheckCircle2 : status === 'red' ? ShieldAlert : AlertTriangle
  return (
    <section aria-label="数据体检" className="rounded-btn border border-border bg-surface p-2.5">
      <div className="flex items-center justify-between gap-2">
        <div className="text-xs font-medium text-foreground">数据体检</div>
        <button
          type="button"
          onClick={onRefresh}
          className="text-[10px] text-accent hover:underline"
        >
          重新检查
        </button>
      </div>
      {loading && !health ? (
        <p className="mt-2 flex items-center gap-1.5 text-[11px] text-secondary">
          <Loader2 className="h-3 w-3 animate-spin" />
          正在检查这段时间的行情和除权…
        </p>
      ) : error ? (
        <p className="mt-2 text-[11px] text-danger">{error}</p>
      ) : health ? (
        <div className="mt-2 space-y-2">
          <div className={`flex items-start gap-1.5 rounded-btn border px-2 py-1.5 text-[11px] leading-4 ${STATUS_STYLE[health.status]}`}>
            <Icon className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <div>
              <div className="font-medium">{health.status_label}</div>
              <div className="text-[10px] opacity-90">
                {health.status === 'green'
                  ? '可以开始回测。'
                  : health.status === 'amber'
                    ? '能回测，但请先看下面的提醒。'
                    : '请先处理数据问题，再相信回测数字。'}
              </div>
            </div>
          </div>
          <ul className="space-y-1.5">
            {health.findings.filter(item => item.key !== 'ok').map(item => (
              <li key={item.key} className="rounded border border-border/60 bg-base/40 px-2 py-1.5">
                <div className="text-[11px] font-medium text-foreground">{item.title}</div>
                <div className="mt-0.5 text-[10px] leading-4 text-secondary">{item.detail}</div>
                {item.samples?.length > 0 && (
                  <div className="mt-1 text-[10px] text-muted">
                    例如：{item.samples.slice(0, 4).map(sampleText).filter(Boolean).join('；')}
                  </div>
                )}
              </li>
            ))}
          </ul>
          {(health.status === 'red' || health.adj_coverage?.incomplete) && (
            <button
              type="button"
              onClick={onBackfill}
              disabled={backfillPending}
              className="w-full rounded-btn border border-accent/40 bg-accent/10 px-2 py-1.5 text-[11px] font-medium text-accent hover:bg-accent/20 disabled:opacity-50"
            >
              {backfillPending ? '正在启动补齐…' : '补齐历史除权因子'}
            </button>
          )}
        </div>
      ) : (
        <p className="mt-2 text-[11px] text-muted">选好日期后会自动检查。</p>
      )}
    </section>
  )
}
