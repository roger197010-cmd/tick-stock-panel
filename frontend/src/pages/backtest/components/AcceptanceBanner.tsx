import { fmtPct } from '@/lib/format'
import type { BacktestAcceptance, BacktestAcceptanceItem, BacktestOosReport } from '@/lib/api'

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded border border-border/60 bg-base/40 px-2 py-1.5">
      <div className="text-[10px] text-muted">{label}</div>
      <div className="text-xs font-medium text-foreground">{value}</div>
    </div>
  )
}

function pct(value: unknown) {
  return value == null || Number.isNaN(Number(value)) ? '—' : fmtPct(Number(value))
}

function ItemRow({ item }: { item: BacktestAcceptanceItem }) {
  const tone = item.insufficient ? 'text-amber-300' : item.passed ? 'text-emerald-300' : 'text-danger'
  const status = item.status ?? (item.insufficient ? '证据不足' : item.passed ? '通过' : '未通过')
  return (
    <li className="flex items-start gap-1.5 text-[11px] leading-4">
      <span className={tone}>{status}</span>
      <span className="text-foreground">{item.label}</span>
      <span className="text-muted">· {item.detail}</span>
    </li>
  )
}

export function AcceptanceBanner({
  acceptance,
  oos,
}: {
  acceptance?: BacktestAcceptance | null
  oos?: BacktestOosReport | null
}) {
  if (!acceptance && !oos) return null
  const passed = acceptance?.passed
  const insufficient = acceptance?.verdict?.includes('证据不足')
  return (
    <div className="space-y-2.5">
      {acceptance && (
        <section
          aria-label="策略及格线"
          className={`rounded-card border p-3.5 ${
            passed
              ? 'border-emerald-500/30 bg-emerald-500/10'
              : insufficient
                ? 'border-amber-400/30 bg-amber-400/10'
                : 'border-danger/30 bg-danger/10'
          }`}
        >
          <div className={`text-sm font-semibold ${passed ? 'text-emerald-300' : insufficient ? 'text-amber-200' : 'text-danger'}`}>
            {acceptance.verdict}
          </div>
          <p className="mt-1 text-[11px] leading-4 text-secondary">
            按「{acceptance.verdict_source_label}」判定。{acceptance.summary}
          </p>
          {acceptance.train && (
            <div className="mt-2">
              <div className="text-[10px] font-medium text-secondary">训练期</div>
              <ul className="mt-1 space-y-1">
                {acceptance.train.items.map(item => <ItemRow key={`train-${item.key}`} item={item} />)}
              </ul>
            </div>
          )}
          <ul className="mt-2 space-y-1">
            {(acceptance.exam ?? acceptance.full).items.map(item => (
              <ItemRow key={item.key} item={item} />
            ))}
          </ul>
        </section>
      )}
      {oos?.enabled && (
        <section aria-label="留考卷对照" className="rounded-card border border-border bg-surface p-3.5">
          <div className="text-xs font-semibold text-foreground">留考卷对照</div>
          <p className="mt-1 text-[11px] leading-4 text-secondary">
            {oos.reason} 训练期 {oos.train_start} ~ {oos.train_end}
            {oos.gap_start && oos.gap_end ? `，空档 ${oos.gap_start} ~ ${oos.gap_end}（${oos.gap_trading_days ?? 25} 个交易日）` : ''}
            ，考卷期 {oos.exam_start} ~ {oos.exam_end}。
          </p>
          <p className="mt-1 text-[11px] leading-4 text-amber-200">
            如果已经看过全年结果，这段考卷不能再当成没见过的新考卷。
          </p>
          <div className="mt-2 grid grid-cols-3 gap-2">
            <div className="space-y-1.5">
              <div className="text-[10px] font-medium text-secondary">整段</div>
              <Metric label="净收益" value={pct(oos.full?.total_return)} />
              <Metric label="最大回撤" value={pct(oos.full?.max_drawdown)} />
              <Metric label="交易数" value={oos.full?.n_trades != null ? String(oos.full.n_trades) : '—'} />
            </div>
            <div className="space-y-1.5">
              <div className="text-[10px] font-medium text-secondary">训练期（调规则用）</div>
              <Metric label="净收益" value={pct(oos.train?.total_return)} />
              <Metric label="最大回撤" value={pct(oos.train?.max_drawdown)} />
              <Metric label="交易数" value={oos.train?.n_trades != null ? String(oos.train.n_trades) : '—'} />
            </div>
            <div className="space-y-1.5">
              <div className="text-[10px] font-medium text-secondary">考卷期（锁死验收）</div>
              <Metric label="净收益" value={pct(oos.exam?.total_return)} />
              <Metric label="最大回撤" value={pct(oos.exam?.max_drawdown)} />
              <Metric label="交易数" value={oos.exam?.n_trades != null ? String(oos.exam.n_trades) : '—'} />
            </div>
          </div>
        </section>
      )}
    </div>
  )
}
