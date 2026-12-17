import { useCallback, useEffect, useState } from 'react'
import { Check, Copy, FileDown, RefreshCw, CalendarRange, TrendingUp, TrendingDown, Minus } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { useToast } from '@/components/ui/ToastProvider'
import { extractApiError } from '@/lib/api'

interface WeekMetrics {
  collected: number
  passed: number
  sent: number
  replied: number
  errors: number
}

interface WeeklyReportPayload {
  report: {
    generated_at: string
    week_label: string
    stats: {
      report_start: string
      report_end: string
      this_week: WeekMetrics
      last_week: WeekMetrics
    }
    backlog: {
      ready: number
      approved: number
      approved_overdue_7d: number
      stale: number
      pending_replies: number
    }
    top_companies: Array<{ company: string; job_count: number; best_score: number | null }>
  }
  markdown: string
  target_dir: string
}

function DeltaTag({ current, previous }: { current: number; previous: number }) {
  const diff = current - previous
  if (diff > 0) {
    return (
      <span className="inline-flex items-center gap-0.5 text-[11px] font-semibold text-success tabular-nums">
        <TrendingUp className="h-3 w-3" />+{diff}
      </span>
    )
  }
  if (diff < 0) {
    return (
      <span className="inline-flex items-center gap-0.5 text-[11px] font-semibold text-warning tabular-nums">
        <TrendingDown className="h-3 w-3" />{diff}
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-0.5 text-[11px] text-muted-3">
      <Minus className="h-3 w-3" />持平
    </span>
  )
}

export function WeeklyReportPanel() {
  const { toast } = useToast()
  const [data, setData] = useState<WeeklyReportPayload | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)
  const [confirmWriteOpen, setConfirmWriteOpen] = useState(false)
  const [writing, setWriting] = useState(false)
  const [savedPath, setSavedPath] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const res = await fetch('/api/weekly-report/preview', { cache: 'no-store' })
      const payload = await res.json().catch(() => null)
      if (!res.ok || payload?.success === false || !payload?.data) {
        throw new Error(extractApiError(payload, '周报预览加载失败'))
      }
      setData(payload.data as WeeklyReportPayload)
    } catch (err) {
      setError(err instanceof Error ? err.message : '周报预览加载失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const copyMarkdown = async () => {
    if (!data?.markdown) return
    try {
      await navigator.clipboard.writeText(data.markdown)
      setCopied(true)
      toast({ title: '已复制周报 Markdown', tone: 'success' })
      window.setTimeout(() => setCopied(false), 1800)
    } catch {
      toast({ title: '复制失败', description: '请手动从下方预览区全选复制', tone: 'error' })
    }
  }

  const writeReport = async () => {
    if (writing) return
    setWriting(true)
    try {
      const res = await fetch('/api/weekly-report/write', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ confirm: true }),
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok || payload?.success === false) {
        throw new Error(extractApiError(payload, '写入周报失败'))
      }
      const path = String(payload?.data?.path || '')
      setSavedPath(path)
      setConfirmWriteOpen(false)
      toast({ title: '周报已写入本地归档', description: path || data?.target_dir, tone: 'success' })
    } catch (err) {
      toast({ title: '写入周报失败', description: err instanceof Error ? err.message : '请稍后重试', tone: 'error' })
    } finally {
      setWriting(false)
    }
  }

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
          {[0, 1, 2, 3].map(i => <div key={i} className="skeleton h-24 w-full" />)}
        </div>
        <div className="skeleton h-64 w-full" />
      </div>
    )
  }

  if (error || !data) {
    return (
      <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-danger/40 bg-danger/5 px-4 py-3 text-sm text-danger">
        <span>{error || '无法加载求职周报'}</span>
        <Button size="sm" variant="secondary" onClick={() => void load()}>重试</Button>
      </div>
    )
  }

  const { report, markdown, target_dir: targetDir } = data
  const thisWeek = report.stats.this_week
  const lastWeek = report.stats.last_week
  const replyRate = thisWeek.sent > 0 ? `${Math.round((thisWeek.replied / thisWeek.sent) * 100)}%` : '—'

  const metricCards = [
    { label: '新增采集岗位', current: thisWeek.collected, previous: lastWeek.collected, hint: `前一周 ${lastWeek.collected}` },
    { label: '过线确认', current: thisWeek.passed, previous: lastWeek.passed, hint: `前一周 ${lastWeek.passed}` },
    { label: '发送招呼语', current: thisWeek.sent, previous: lastWeek.sent, hint: `前一周 ${lastWeek.sent}` },
    { label: 'HR 回复', current: thisWeek.replied, previous: lastWeek.replied, hint: `回复率 ${replyRate}` },
  ]

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-card-border bg-card px-4 py-3 shadow-card">
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
          <CalendarRange className="h-4 w-4 text-primary" />
          <span className="font-semibold text-foreground">统计周期：{report.week_label}</span>
          <span className="text-muted-3">· 全部来自本地数据库，预览阶段零写入</span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="ghost" size="sm" onClick={() => void load()}>
            <RefreshCw className="mr-1 h-3.5 w-3.5" />刷新
          </Button>
          <Button variant="secondary" size="sm" onClick={() => void copyMarkdown()}>
            {copied ? <Check className="mr-1 h-3.5 w-3.5 text-success" /> : <Copy className="mr-1 h-3.5 w-3.5" />}
            {copied ? '已复制' : '复制 Markdown'}
          </Button>
          <Button size="sm" onClick={() => setConfirmWriteOpen(true)}>
            <FileDown className="mr-1 h-3.5 w-3.5" />写入本地归档
          </Button>
        </div>
      </div>

      {savedPath && (
        <div className="rounded-card border border-success/30 bg-success/10 px-4 py-2.5 text-xs text-success">
          已成功归档至：<span className="font-mono font-semibold">{savedPath}</span>
        </div>
      )}

      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        {metricCards.map(card => (
          <div key={card.label} className="rounded-card border border-card-border bg-card p-4 shadow-card">
            <div className="text-[11px] text-muted">{card.label}</div>
            <div className="mt-1.5 flex items-baseline gap-2">
              <span className="text-2xl font-semibold text-foreground tabular-nums">{card.current}</span>
              <DeltaTag current={card.current} previous={card.previous} />
            </div>
            <div className="mt-1 text-[11px] text-muted-3">{card.hint}</div>
          </div>
        ))}
      </div>

      <div className="grid gap-4 xl:grid-cols-12">
        <section className="rounded-module border border-card-border bg-card p-5 shadow-card xl:col-span-4">
          <h3 className="text-[15px] font-semibold">队列健康与重点公司</h3>
          <dl className="mt-3 grid grid-cols-2 gap-2.5 text-xs">
            <div className="rounded-xl border border-card-border bg-surface-hover/60 p-3">
              <dt className="text-muted">待确认岗位</dt>
              <dd className="mt-1 text-lg font-semibold text-foreground tabular-nums">{report.backlog.ready}</dd>
            </div>
            <div className="rounded-xl border border-card-border bg-surface-hover/60 p-3">
              <dt className="text-muted">已确认待发送</dt>
              <dd className="mt-1 text-lg font-semibold text-foreground tabular-nums">
                {report.backlog.approved}
                {report.backlog.approved_overdue_7d > 0 && (
                  <span className="ml-1 text-[11px] font-medium text-warning">超7天 {report.backlog.approved_overdue_7d}</span>
                )}
              </dd>
            </div>
            <div className="rounded-xl border border-card-border bg-surface-hover/60 p-3">
              <dt className="text-muted">回复待处理</dt>
              <dd className="mt-1 text-lg font-semibold text-foreground tabular-nums">{report.backlog.pending_replies}</dd>
            </div>
            <div className="rounded-xl border border-card-border bg-surface-hover/60 p-3">
              <dt className="text-muted">本周异常数</dt>
              <dd className="mt-1 text-lg font-semibold text-foreground tabular-nums">{thisWeek.errors}</dd>
            </div>
          </dl>

          {report.top_companies.length > 0 && (
            <div className="mt-4 border-t border-card-border pt-3.5">
              <div className="mb-2 text-xs font-semibold text-muted">本周采集最多公司</div>
              <ul className="space-y-1.5 text-xs">
                {report.top_companies.map(item => (
                  <li key={item.company} className="flex items-center justify-between gap-2">
                    <span className="truncate text-foreground">{item.company}</span>
                    <span className="shrink-0 text-muted tabular-nums">
                      {item.job_count} 岗{item.best_score !== null ? ` · 最高 ${item.best_score} 分` : ''}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>

        <section className="rounded-module border border-card-border bg-card p-5 shadow-card xl:col-span-8">
          <div className="mb-3 flex items-baseline justify-between gap-2">
            <h3 className="text-[15px] font-semibold">Markdown 周报预览</h3>
            <span className="truncate text-[11px] text-muted-3">归档目录：{targetDir}</span>
          </div>
          <pre className="max-h-[420px] overflow-auto whitespace-pre-wrap rounded-2xl border border-card-border bg-surface-hover/60 p-4 font-mono text-xs leading-6 text-foreground">
            {markdown}
          </pre>
        </section>
      </div>

      <ConfirmDialog
        open={confirmWriteOpen}
        onClose={() => { if (!writing) setConfirmWriteOpen(false) }}
        onConfirm={() => void writeReport()}
        title="将本周求职周报写入本地？"
        description={`将把上述 Markdown 周报保存至「${targetDir}」（可在配置中指向 Obsidian 笔记库）。不会发送任何外部消息。`}
        confirmLabel="确认写入"
        busy={writing}
      />
    </div>
  )
}
