import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Activity, AlertTriangle, ArrowDownToLine, Check, Copy, FileText, ListChecks, Radio, RefreshCw, Search, X } from 'lucide-react'
import { cn } from '@/lib/utils'
import { PanelSkeleton } from '@/components/ui/Loading'
import { Modal } from '@/components/ui/Modal'
import { Button } from '@/components/ui/button'
import { formatUtcTime, parseUtc } from '@/lib/datetime'
import { extractApiError } from '@/lib/api'
import { classifyLogLine, filterLogLines, type LogLevelFilter } from '@/lib/logStream'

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

type StreamState = 'connecting' | 'live' | 'done' | 'fallback'

interface LogTailState {
  taskId: string
  title: string
  loading: boolean
  lines: string[]
  totalLines: number
  error: string
  streamState: StreamState
}

const MAX_DISPLAY_LINES = 1000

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

/** C2 可观测性：运行历史（采集/评分/计划）+ 错误归因聚合 + SSE 实时任务日志流 */
export function RunsPanel() {
  const [scoringRuns, setScoringRuns] = useState<RunRow[]>([])
  const [collectionRuns, setCollectionRuns] = useState<RunRow[]>([])
  const [errors, setErrors] = useState<ErrorSummary | null>(null)
  const [errorMsg, setErrorMsg] = useState('')
  const [loaded, setLoaded] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [logModal, setLogModal] = useState<LogTailState | null>(null)
  const [logQuery, setLogQuery] = useState('')
  const [logLevelFilter, setLogLevelFilter] = useState<LogLevelFilter>('all')
  const [followTail, setFollowTail] = useState(true)
  const [copiedLog, setCopiedLog] = useState(false)
  const [streamNonce, setStreamNonce] = useState(0)
  const logScrollRef = useRef<HTMLDivElement>(null)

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

  const openLogModal = useCallback((taskId: string, title: string) => {
    setLogQuery('')
    setLogLevelFilter('all')
    setFollowTail(true)
    setCopiedLog(false)
    setLogModal({
      taskId,
      title,
      loading: true,
      lines: [],
      totalLines: 0,
      error: '',
      streamState: 'connecting',
    })
    setStreamNonce(n => n + 1)
  }, [])

  const activeLogTaskId = logModal?.taskId || null

  // 优先走 SSE 实时日志流，不可用或建连失败时无感降级到 /tail 快照
  useEffect(() => {
    if (!activeLogTaskId) return
    let closed = false
    let source: EventSource | null = null
    const abortCtrl = new AbortController()

    const loadFallbackTail = async () => {
      try {
        const res = await fetch(
          `/api/logs/${encodeURIComponent(activeLogTaskId)}/tail?lines=200`,
          { cache: 'no-store', signal: abortCtrl.signal },
        )
        const payload = await res.json().catch(() => null)
        if (closed) return
        if (!res.ok || !payload?.success) {
          throw new Error(extractApiError(payload, `日志加载失败（HTTP ${res.status}）`))
        }
        setLogModal(prev => prev && prev.taskId === activeLogTaskId ? {
          ...prev,
          loading: false,
          lines: Array.isArray(payload.data?.lines) ? payload.data.lines : [],
          totalLines: Number(payload.data?.total_lines) || 0,
          error: '',
          streamState: 'fallback',
        } : prev)
      } catch (err) {
        if (closed || abortCtrl.signal.aborted) return
        setLogModal(prev => prev && prev.taskId === activeLogTaskId ? {
          ...prev,
          loading: false,
          error: err instanceof Error ? err.message : '日志加载失败',
          streamState: 'fallback',
        } : prev)
      }
    }

    if (typeof EventSource === 'undefined') {
      void loadFallbackTail()
      return () => {
        closed = true
        abortCtrl.abort()
      }
    }

    let gotInit = false
    source = new EventSource(`/api/logs/${encodeURIComponent(activeLogTaskId)}/stream?lines=200`)

    source.addEventListener('init', event => {
      if (closed) return
      gotInit = true
      try {
        const data = JSON.parse((event as MessageEvent).data)
        const lines = Array.isArray(data?.lines) ? data.lines : []
        const total = Number(data?.total_lines) || lines.length
        const running = Boolean(data?.running)
        setLogModal(prev => prev && prev.taskId === activeLogTaskId ? {
          ...prev,
          loading: false,
          lines,
          totalLines: total,
          error: '',
          streamState: running ? 'live' : 'done',
        } : prev)
      } catch {
        source?.close()
        void loadFallbackTail()
      }
    })

    source.addEventListener('append', event => {
      if (closed) return
      try {
        const data = JSON.parse((event as MessageEvent).data)
        const delta: string[] = Array.isArray(data?.lines) ? data.lines : []
        const total = Number(data?.total_lines) || 0
        if (!delta.length) return
        setLogModal(prev => {
          if (!prev || prev.taskId !== activeLogTaskId) return prev
          const merged = [...prev.lines, ...delta]
          const trimmed = merged.length > MAX_DISPLAY_LINES ? merged.slice(-MAX_DISPLAY_LINES) : merged
          return {
            ...prev,
            loading: false,
            lines: trimmed,
            totalLines: total || trimmed.length,
            streamState: 'live',
          }
        })
      } catch {
        // Ignore malformed incremental frame
      }
    })

    const finishStream = () => {
      if (closed) return
      source?.close()
      setLogModal(prev => prev && prev.taskId === activeLogTaskId ? {
        ...prev,
        loading: false,
        streamState: 'done',
      } : prev)
    }

    source.addEventListener('done', finishStream)
    source.addEventListener('timeout', finishStream)

    source.onerror = () => {
      if (closed) return
      source?.close()
      if (!gotInit) {
        void loadFallbackTail()
      } else {
        setLogModal(prev => prev && prev.taskId === activeLogTaskId ? {
          ...prev,
          loading: false,
          streamState: prev.streamState === 'done' ? 'done' : 'fallback',
        } : prev)
      }
    }

    return () => {
      closed = true
      abortCtrl.abort()
      source?.close()
    }
  }, [activeLogTaskId, streamNonce])

  const logCounts = useMemo(() => {
    const lines = logModal?.lines || []
    let errorCount = 0
    let warningCount = 0
    for (const line of lines) {
      const level = classifyLogLine(line)
      if (level === 'error') errorCount += 1
      else if (level === 'warning') warningCount += 1
    }
    return { errorCount, warningCount }
  }, [logModal?.lines])

  const visibleLogLines = useMemo(
    () => filterLogLines(logModal?.lines || [], logQuery, logLevelFilter),
    [logModal?.lines, logQuery, logLevelFilter],
  )

  useEffect(() => {
    if (!followTail || !logModal || logModal.loading) return
    const el = logScrollRef.current
    if (el) {
      el.scrollTop = el.scrollHeight
    }
  }, [followTail, logModal?.lines.length, logModal?.loading])

  const handleLogScroll = () => {
    const el = logScrollRef.current
    if (!el) return
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 28
    if (!nearBottom && followTail) {
      setFollowTail(false)
    }
  }

  const copyLogs = async () => {
    if (!visibleLogLines.length) return
    try {
      await navigator.clipboard.writeText(visibleLogLines.map(item => item.text).join('\n'))
      setCopiedLog(true)
      window.setTimeout(() => setCopiedLog(false), 2000)
    } catch {
      // Clipboard unavailable in insecure contexts
    }
  }

  if (!loaded) return <PanelSkeleton variant="grid" />

  const streamBadge = logModal ? {
    connecting: { label: '连接实时流…', tone: 'border-card-border bg-surface-hover text-muted', pulse: true },
    live: { label: 'SSE 实时推送中', tone: 'border-primary/35 bg-accent-soft text-primary', pulse: true },
    done: { label: 'SSE · 已完成', tone: 'border-success/35 bg-success/10 text-success', pulse: false },
    fallback: { label: '快照模式', tone: 'border-card-border bg-surface-hover text-muted', pulse: false },
  }[logModal.streamState] : null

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
        <RunTable title="AI 评分运行" rows={scoringRuns} onOpenLog={(id, label) => openLogModal(id, label)} />
        <RunTable title="采集运行" rows={collectionRuns} onOpenLog={(id, label) => openLogModal(id, label)} />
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
        点击任意运行记录右侧的「日志」可实时追踪或回看任务日志（SSE 流式推送，持久化在 data/logs/）。
      </p>

      <Modal
        open={logModal !== null}
        onClose={() => setLogModal(null)}
        title={logModal?.title || '任务日志'}
        description={logModal ? `任务 ID：${logModal.taskId} · 共 ${logModal.totalLines} 行（当前匹配 ${visibleLogLines.length} 行）` : undefined}
        maxWidthClass="max-w-3xl"
        footer={
          logModal ? (
            <div className="flex w-full flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                {streamBadge && (
                  <span className={cn('inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium', streamBadge.tone)}>
                    <Radio className={cn('h-3 w-3', streamBadge.pulse && 'animate-pulse')} />
                    {streamBadge.label}
                  </span>
                )}
              </div>
              <div className="flex items-center gap-2">
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => setStreamNonce(n => n + 1)}
                >
                  <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
                  重新连接
                </Button>
                <Button size="sm" onClick={() => setLogModal(null)}>关闭</Button>
              </div>
            </div>
          ) : undefined
        }
      >
        {logModal && !logModal.loading && !logModal.error && logModal.lines.length > 0 && (
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <div className="relative min-w-[180px] flex-1">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-3" />
              <input
                type="text"
                value={logQuery}
                onChange={e => setLogQuery(e.target.value)}
                placeholder="筛选日志关键词…"
                aria-label="筛选日志关键词"
                className="h-8 w-full rounded-control border border-card-border bg-card pl-8 pr-7 text-xs text-foreground placeholder:text-muted-3 focus:border-primary focus:outline-none"
              />
              {logQuery && (
                <button
                  type="button"
                  onClick={() => setLogQuery('')}
                  aria-label="清空日志关键词"
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-3 hover:text-foreground"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
            <div className="flex items-center gap-1 rounded-control border border-card-border bg-surface-hover p-0.5 text-[11px]">
              <button
                type="button"
                onClick={() => setLogLevelFilter('all')}
                className={cn(
                  'rounded-md px-2 py-1 font-medium transition-soft',
                  logLevelFilter === 'all' ? 'bg-card text-foreground shadow-sm' : 'text-muted hover:text-foreground',
                )}
              >
                全部 {logModal.lines.length}
              </button>
              <button
                type="button"
                onClick={() => setLogLevelFilter('warning')}
                className={cn(
                  'rounded-md px-2 py-1 font-medium transition-soft tabular-nums',
                  logLevelFilter === 'warning' ? 'bg-warning/15 text-warning' : 'text-muted hover:text-foreground',
                )}
              >
                警告+错误 {logCounts.warningCount + logCounts.errorCount}
              </button>
              <button
                type="button"
                onClick={() => setLogLevelFilter('error')}
                className={cn(
                  'rounded-md px-2 py-1 font-medium transition-soft tabular-nums',
                  logLevelFilter === 'error' ? 'bg-danger/15 text-danger' : 'text-muted hover:text-foreground',
                )}
              >
                错误 {logCounts.errorCount}
              </button>
            </div>
            <button
              type="button"
              onClick={() => {
                setFollowTail(true)
                const el = logScrollRef.current
                if (el) el.scrollTop = el.scrollHeight
              }}
              className={cn(
                'inline-flex h-8 items-center gap-1 rounded-control border px-2.5 text-[11px] font-medium transition-soft',
                followTail
                  ? 'border-primary/40 bg-accent-soft text-primary'
                  : 'border-card-border bg-card text-muted hover:text-foreground',
              )}
              title="自动跟随最新日志"
            >
              <ArrowDownToLine className="h-3.5 w-3.5" />
              {followTail ? '自动跟随' : '跳到底部'}
            </button>
            <button
              type="button"
              onClick={() => void copyLogs()}
              disabled={!visibleLogLines.length}
              className="inline-flex h-8 items-center gap-1 rounded-control border border-card-border bg-card px-2.5 text-[11px] font-medium text-muted transition-soft hover:text-foreground disabled:opacity-40"
              title="复制当前展示的日志"
            >
              {copiedLog ? <Check className="h-3.5 w-3.5 text-success" /> : <Copy className="h-3.5 w-3.5" />}
              {copiedLog ? '已复制' : '复制'}
            </button>
          </div>
        )}

        {logModal?.loading ? (
          <div className="skeleton h-48 w-full" />
        ) : logModal?.error ? (
          <div role="alert" className="rounded-xl border border-danger/30 bg-danger/5 px-3 py-2 text-xs text-danger">
            {logModal.error}
          </div>
        ) : logModal && logModal.lines.length === 0 ? (
          <p className="text-xs text-muted">该任务暂无日志输出。</p>
        ) : visibleLogLines.length === 0 ? (
          <div className="rounded-xl border border-card-border bg-surface-hover px-4 py-8 text-center text-xs text-muted">
            没有匹配当前筛选条件的日志行。
          </div>
        ) : (
          <div
            ref={logScrollRef}
            onScroll={handleLogScroll}
            className="max-h-[52vh] overflow-auto rounded-xl border border-card-border bg-surface-hover p-2 font-mono text-[11px] leading-5 text-foreground"
          >
            {visibleLogLines.map(item => (
              <div
                key={item.lineNumber}
                className={cn(
                  'flex gap-3 rounded-md px-2 py-0.5',
                  item.level === 'error' && 'border-l-2 border-danger bg-danger/10 text-danger',
                  item.level === 'warning' && 'border-l-2 border-warning bg-warning/10 text-warning',
                  item.level === 'success' && 'border-l-2 border-success/70 bg-success/5',
                )}
              >
                <span className="w-7 shrink-0 select-none text-right tabular-nums text-muted-3">
                  {item.lineNumber}
                </span>
                <span className="min-w-0 flex-1 whitespace-pre-wrap break-all">{item.text}</span>
              </div>
            ))}
          </div>
        )}
      </Modal>
    </section>
  )
}
