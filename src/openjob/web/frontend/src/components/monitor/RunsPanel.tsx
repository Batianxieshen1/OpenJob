import { useCallback, useEffect, useState } from 'react'
import { Activity, AlertTriangle, FileText, ListChecks, RefreshCw } from 'lucide-react'
import { cn } from '@/lib/utils'
import { PanelSkeleton } from '@/components/ui/Loading'
import { Modal } from '@/components/ui/Modal'
import { Button } from '@/components/ui/button'
import { formatUtcTime, parseUtc } from '@/lib/datetime'
import { extractApiError } from '@/lib/api'

interface RunRow {
  id: string
  task_id?: string | null
  status: string
  created_at: string
  finished_at?: string | null
  error?: string | null
  stop_reason?: string | null
  progress?: Record<string, unknown>
  options?: Record<string, unknown>
}

interface ErrorSummary {
  days: number
  total: number
  unclassified: number
  categories: Array<{ category: string; count: number; samples: Array<{ action: string; label: string }> }>
}

interface LogTailState {
  taskId: string
  title: string
  loading: boolean
  lines: string[]
  totalLines: number
  error: string
}

const RUN_STATUS_TONE: Record<string, string> = {
  completed: 'text-success border-success/30 bg-success/10',
  completed_with_errors: 'text-warning border-warning/30 bg-warning/10',
  failed: 'text-danger border-danger/30 bg-danger/10',
  stopped: 'text-muted border-card-border bg-card',
  interrupted: 'text-warning border-warning/30 bg-warning/10',
  paused: 'text-warning border-warning/30 bg-warning/10',
  running: 'text-primary border-primary/30 bg-accent-soft',
}

const SHORT_STATUS: Record<string, string> = {
  completed: '已完成',
  completed_with_shortage: '部分完成',
  completed_with_errors: '有错误',
  failed: '失败',
  stopped: '已停止',
  interrupted: '已中断',
  paused: '已暂停',
  running: '运行中',
}

function formatDuration(start?: string | null, end?: string | null) {
  if (!start || !end) return '—'
  const startDate = parseUtc(start)
  const endDate = parseUtc(end)
  if (!startDate || !endDate) return '—'
  const ms = endDate.getTime() - startDate.getTime()
  if (!Number.isFinite(ms) || ms < 0) return '—'
  if (ms < 60_000) return `${Math.round(ms / 1000)} 秒`
  return `${Math.round(ms / 60_000)} 分钟`
}

function RunTable({
  title,
  rows,
  onOpenLog,
}: {
  title: string
  rows: RunRow[]
  onOpenLog: (taskId: string, label: string) => void
}) {
  return (
    <div className="rounded-2xl border border-card-border bg-surface-hover p-4">
      <div className="text-sm font-semibold">{title}</div>
      {rows.length === 0 ? (
        <p className="mt-2 text-xs text-muted">暂无记录</p>
      ) : (
        <ul className="mt-2 space-y-2">
          {rows.slice(0, 8).map(row => {
            const logId = (row.task_id || '').trim()
            return (
              <li key={row.id} className="flex items-center justify-between gap-2 text-xs">
                <div className="min-w-0">
                  <div className="font-semibold tabular-nums text-foreground">{formatUtcTime(row.created_at) || '—'}</div>
                  <div className="text-[11px] text-muted tabular-nums">耗时 {formatDuration(row.created_at, row.finished_at)}</div>
                </div>
                <div className="flex shrink-0 items-center gap-1.5">
                  <span className={cn('rounded-full border px-2 py-0.5 text-[11px] font-semibold', RUN_STATUS_TONE[row.status] || 'text-muted border-card-border')}>
                    {SHORT_STATUS[row.status] || row.status}
                  </span>
                  {logId && (
                    <button
                      type="button"
                      onClick={() => onOpenLog(logId, `${title} · ${formatUtcTime(row.created_at)}`)}
                      className="inline-flex items-center gap-1 rounded-full border border-card-border bg-card px-2 py-0.5 text-[11px] text-muted transition-soft hover:border-primary/50 hover:text-primary"
                      title={`查看任务 ${logId} 日志`}
                    >
                      <FileText className="h-3 w-3" />日志
                    </button>
                  )}
                </div>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}

/** C2 可观测性：运行历史（采集/评分/计划）+ 错误归因聚合，任何失败三次点击内可定位 */
export function RunsPanel() {
  const [scoringRuns, setScoringRuns] = useState<RunRow[]>([])
  const [collectionRuns, setCollectionRuns] = useState<RunRow[]>([])
  const [errors, setErrors] = useState<ErrorSummary | null>(null)
  const [errorMsg, setErrorMsg] = useState('')
  const [loaded, setLoaded] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [logModal, setLogModal] = useState<LogTailState | null>(null)

  const load = useCallback(async (signal?: AbortSignal) => {
    setRefreshing(true)
    try {
      const [scoringRes, collectionRes, errorRes] = await Promise.all([
        fetch('/api/scoring/runs', { cache: 'no-store', signal }),
        fetch('/api/collection/runs?limit=8', { cache: 'no-store', signal }),
        fetch('/api/errors/summary?days=30', { cache: 'no-store', signal }),
      ])
      if (signal?.aborted) return
      const [scoring, collection, errorSummary] = await Promise.all([
        scoringRes.ok ? scoringRes.json().catch(() => []) : [],
        collectionRes.ok ? collectionRes.json().catch(() => []) : [],
        errorRes.ok ? errorRes.json().catch(() => null) : null,
      ])
      if (signal?.aborted) return
      setScoringRuns(Array.isArray(scoring) ? scoring : [])
      setCollectionRuns(Array.isArray(collection) ? collection : [])
      setErrors(errorSummary?.success ? (errorSummary.data as ErrorSummary) : null)
      if (!scoringRes.ok || !collectionRes.ok || !errorRes.ok) {
        setErrorMsg('部分运行记录加载失败，点击刷新重试。')
      } else {
        setErrorMsg('')
      }
    } catch {
      if (!signal?.aborted) setErrorMsg('无法加载运行记录，请稍后重试。')
    } finally {
      if (!signal?.aborted) {
        setLoaded(true)
        setRefreshing(false)
      }
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load])

  const openLogModal = useCallback(async (taskId: string, title: string) => {
    setLogModal({ taskId, title, loading: true, lines: [], totalLines: 0, error: '' })
    try {
      const res = await fetch(`/api/logs/${encodeURIComponent(taskId)}/tail?lines=200`, { cache: 'no-store' })
      const payload = await res.json().catch(() => null)
      if (!res.ok || !payload?.success) {
        throw new Error(extractApiError(payload, `日志加载失败（HTTP ${res.status}）`))
      }
      setLogModal({
        taskId,
        title,
        loading: false,
        lines: Array.isArray(payload.data?.lines) ? payload.data.lines : [],
        totalLines: Number(payload.data?.total_lines) || 0,
        error: '',
      })
    } catch (err) {
      setLogModal({
        taskId,
        title,
        loading: false,
        lines: [],
        totalLines: 0,
        error: err instanceof Error ? err.message : '日志加载失败',
      })
    }
  }, [])

  if (!loaded) return <PanelSkeleton variant="grid" />

  return (
    <section className="rounded-module border border-card-border bg-card p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ListChecks className="h-4 w-4 text-primary" />
          <h2 className="text-sm font-semibold">运行记录（最近 30 天）</h2>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          disabled={refreshing}
          className="inline-flex items-center gap-1 rounded-control px-2.5 py-1 text-xs text-muted transition-soft hover:bg-surface-hover hover:text-foreground disabled:opacity-50"
        >
          <RefreshCw className={cn('h-3.5 w-3.5', refreshing && 'animate-spin')} />
          刷新
        </button>
      </div>
      {errorMsg && (
        <div role="alert" className="mt-3 rounded-xl border border-warning/30 bg-warning/10 px-3 py-2 text-xs text-warning">
          {errorMsg}
        </div>
      )}
      <div className="mt-3 grid gap-3 lg:grid-cols-3">
        <RunTable title="AI 评分运行" rows={scoringRuns} onOpenLog={(id, label) => void openLogModal(id, label)} />
        <RunTable title="采集运行" rows={collectionRuns} onOpenLog={(id, label) => void openLogModal(id, label)} />
        <div className="rounded-2xl border border-card-border bg-surface-hover p-4">
          <div className="flex items-center gap-1.5 text-sm font-semibold">
            <AlertTriangle className={cn('h-4 w-4', errors && errors.total > 0 ? 'text-warning' : 'text-success')} />
            错误归因
          </div>
          {!errors ? (
            <p className="mt-2 text-xs text-muted">暂未获取到错误统计。</p>
          ) : errors.total === 0 ? (
            <p className="mt-2 text-xs text-success">近 30 天无失败记录。</p>
          ) : (
            <ul className="mt-2 space-y-1.5">
              {errors.categories.slice(0, 5).map(item => (
                <li key={item.category} className="text-xs">
                  <span className="font-semibold text-foreground tabular-nums">{item.count}</span>
                  <span className="ml-1.5 text-muted">{item.category.split(':')[1] || item.category}</span>
                  {item.samples[0] && (
                    <span className="ml-1 text-muted-3" title={item.samples[0].label}>（如：{item.samples[0].label.slice(0, 18)}）</span>
                  )}
                </li>
              ))}
              {errors.unclassified > 0 && (
                <li className="text-xs text-muted-3">另有 {errors.unclassified} 条未归类</li>
              )}
            </ul>
          )}
        </div>
      </div>
      <p className="mt-3 flex items-center gap-1.5 text-xs text-muted">
        <Activity className="h-3.5 w-3.5" />
        点击任意运行记录右侧的「日志」可直接查看最近 200 行任务日志（持久化在 data/logs/）。
      </p>

      <Modal
        open={logModal !== null}
        onClose={() => setLogModal(null)}
        title={logModal?.title || '任务日志'}
        description={logModal ? `任务 ID：${logModal.taskId} · 共 ${logModal.totalLines} 行（展示尾部最多 200 行）` : undefined}
        maxWidthClass="max-w-3xl"
        footer={
          logModal ? (
            <>
              <Button variant="secondary" size="sm" onClick={() => void openLogModal(logModal.taskId, logModal.title)}>刷新日志</Button>
              <Button size="sm" onClick={() => setLogModal(null)}>关闭</Button>
            </>
          ) : undefined
        }
      >
        {logModal?.loading ? (
          <div className="skeleton h-48 w-full" />
        ) : logModal?.error ? (
          <div role="alert" className="rounded-xl border border-danger/30 bg-danger/5 px-3 py-2 text-xs text-danger">
            {logModal.error}
          </div>
        ) : logModal && logModal.lines.length === 0 ? (
          <p className="text-xs text-muted">该任务暂无日志输出。</p>
        ) : (
          <pre className="max-h-[55vh] overflow-auto rounded-xl border border-card-border bg-surface-hover p-3 font-mono text-[11px] leading-5 text-foreground">
            {logModal?.lines.join('\n')}
          </pre>
        )}
      </Modal>
    </section>
  )
}
