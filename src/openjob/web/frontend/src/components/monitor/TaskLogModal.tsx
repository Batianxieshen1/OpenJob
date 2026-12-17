import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowDownToLine, Check, Copy, Radio, RefreshCw, Search, X } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Modal } from '@/components/ui/Modal'
import { Button } from '@/components/ui/button'
import { extractApiError } from '@/lib/api'
import { classifyLogLine, filterLogLines, type LogLevelFilter } from '@/lib/logStream'

type StreamState = 'connecting' | 'live' | 'done' | 'fallback'

interface TaskLogModalProps {
  taskId: string | null
  title?: string
  onClose: () => void
}

const MAX_DISPLAY_LINES = 1000

/** 可复用 SSE 实时任务日志弹窗：供运行记录与全局任务胶囊共享 */
export function TaskLogModal({ taskId, title, onClose }: TaskLogModalProps) {
  const [loading, setLoading] = useState(false)
  const [lines, setLines] = useState<string[]>([])
  const [totalLines, setTotalLines] = useState(0)
  const [error, setError] = useState('')
  const [streamState, setStreamState] = useState<StreamState>('connecting')
  const [logQuery, setLogQuery] = useState('')
  const [logLevelFilter, setLogLevelFilter] = useState<LogLevelFilter>('all')
  const [followTail, setFollowTail] = useState(true)
  const [copiedLog, setCopiedLog] = useState(false)
  const [streamNonce, setStreamNonce] = useState(0)
  const logScrollRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!taskId) return
    setLogQuery('')
    setLogLevelFilter('all')
    setFollowTail(true)
    setCopiedLog(false)
    setLoading(true)
    setLines([])
    setTotalLines(0)
    setError('')
    setStreamState('connecting')
  }, [taskId])

  useEffect(() => {
    if (!taskId) return
    let closed = false
    let source: EventSource | null = null
    const abortCtrl = new AbortController()

    const loadFallbackTail = async () => {
      try {
        const res = await fetch(
          `/api/logs/${encodeURIComponent(taskId)}/tail?lines=200`,
          { cache: 'no-store', signal: abortCtrl.signal },
        )
        const payload = await res.json().catch(() => null)
        if (closed) return
        if (!res.ok || !payload?.success) {
          throw new Error(extractApiError(payload, `日志加载失败（HTTP ${res.status}）`))
        }
        setLoading(false)
        setLines(Array.isArray(payload.data?.lines) ? payload.data.lines : [])
        setTotalLines(Number(payload.data?.total_lines) || 0)
        setError('')
        setStreamState('fallback')
      } catch (err) {
        if (closed || abortCtrl.signal.aborted) return
        setLoading(false)
        setError(err instanceof Error ? err.message : '日志加载失败')
        setStreamState('fallback')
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
    source = new EventSource(`/api/logs/${encodeURIComponent(taskId)}/stream?lines=200`)

    source.addEventListener('init', event => {
      if (closed) return
      gotInit = true
      try {
        const data = JSON.parse((event as MessageEvent).data)
        const incoming = Array.isArray(data?.lines) ? data.lines : []
        const total = Number(data?.total_lines) || incoming.length
        const running = Boolean(data?.running)
        setLoading(false)
        setLines(incoming)
        setTotalLines(total)
        setError('')
        setStreamState(running ? 'live' : 'done')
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
        setLoading(false)
        setLines(prev => {
          const merged = [...prev, ...delta]
          return merged.length > MAX_DISPLAY_LINES ? merged.slice(-MAX_DISPLAY_LINES) : merged
        })
        if (total) setTotalLines(total)
        setStreamState('live')
      } catch {
        // Ignore malformed incremental frame
      }
    })

    const finishStream = () => {
      if (closed) return
      source?.close()
      setLoading(false)
      setStreamState('done')
    }

    source.addEventListener('done', finishStream)
    source.addEventListener('timeout', finishStream)

    source.onerror = () => {
      if (closed) return
      source?.close()
      if (!gotInit) {
        void loadFallbackTail()
      } else {
        setLoading(false)
        setStreamState(prev => (prev === 'done' ? 'done' : 'fallback'))
      }
    }

    return () => {
      closed = true
      abortCtrl.abort()
      source?.close()
    }
  }, [taskId, streamNonce])

  const logCounts = useMemo(() => {
    let errorCount = 0
    let warningCount = 0
    for (const line of lines) {
      const level = classifyLogLine(line)
      if (level === 'error') errorCount += 1
      else if (level === 'warning') warningCount += 1
    }
    return { errorCount, warningCount }
  }, [lines])

  const visibleLogLines = useMemo(
    () => filterLogLines(lines, logQuery, logLevelFilter),
    [lines, logQuery, logLevelFilter],
  )

  useEffect(() => {
    if (!followTail || !taskId || loading) return
    const el = logScrollRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [followTail, taskId, lines.length, loading])

  const handleLogScroll = () => {
    const el = logScrollRef.current
    if (!el) return
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 28
    if (!nearBottom && followTail) setFollowTail(false)
  }

  const copyLogs = async () => {
    if (!visibleLogLines.length) return
    try {
      await navigator.clipboard.writeText(visibleLogLines.map(item => item.text).join('\n'))
      setCopiedLog(true)
      window.setTimeout(() => setCopiedLog(false), 2000)
    } catch {
      // Clipboard unavailable
    }
  }

  const streamBadge = {
    connecting: { label: '连接实时流…', tone: 'border-card-border bg-surface-hover text-muted', pulse: true },
    live: { label: 'SSE 实时推送中', tone: 'border-primary/35 bg-accent-soft text-primary', pulse: true },
    done: { label: 'SSE · 已完成', tone: 'border-success/35 bg-success/10 text-success', pulse: false },
    fallback: { label: '快照模式', tone: 'border-card-border bg-surface-hover text-muted', pulse: false },
  }[streamState]

  return (
    <Modal
      open={taskId !== null}
      onClose={onClose}
      title={title || '任务日志'}
      description={taskId ? `任务 ID：${taskId} · 共 ${totalLines} 行（当前匹配 ${visibleLogLines.length} 行）` : undefined}
      maxWidthClass="max-w-3xl"
      footer={
        taskId ? (
          <div className="flex w-full flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className={cn('inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium', streamBadge.tone)}>
                <Radio className={cn('h-3 w-3', streamBadge.pulse && 'animate-pulse')} />
                {streamBadge.label}
              </span>
            </div>
            <div className="flex items-center gap-2">
              <Button variant="secondary" size="sm" onClick={() => setStreamNonce(n => n + 1)}>
                <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
                重新连接
              </Button>
              <Button size="sm" onClick={onClose}>关闭</Button>
            </div>
          </div>
        ) : undefined
      }
    >
      {taskId && !loading && !error && lines.length > 0 && (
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
              全部 {lines.length}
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

      {loading ? (
        <div className="skeleton h-48 w-full" />
      ) : error ? (
        <div role="alert" className="rounded-xl border border-danger/30 bg-danger/5 px-3 py-2 text-xs text-danger">
          {error}
        </div>
      ) : lines.length === 0 ? (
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
  )
}
