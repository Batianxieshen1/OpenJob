import { useCallback, useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { ArrowUpRight, ChevronDown, ChevronUp, FileText, Radio, Square } from 'lucide-react'
import { cn } from '@/lib/utils'
import { TaskLogModal } from '@/components/monitor/TaskLogModal'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { useToast } from '@/components/ui/ToastProvider'
import { extractApiError } from '@/lib/api'
import type { WorkbenchTask } from '@/hooks/useDashboard'

function summarizeTaskMetrics(task: WorkbenchTask): string {
  const p = (task.progress || {}) as Record<string, unknown>
  const parts: string[] = []
  if (typeof p.seen === 'number') parts.push(`扫描 ${p.seen}`)
  if (typeof p.new === 'number') parts.push(`新增 ${p.new}`)
  if (typeof p.duplicate === 'number' && p.duplicate > 0) parts.push(`重复 ${p.duplicate}`)
  if (typeof p.scored === 'number') parts.push(`已评分 ${p.scored}`)
  if (typeof p.passed === 'number') parts.push(`通过 ${p.passed}`)
  if (typeof p.sent === 'number') parts.push(`已发送 ${p.sent}`)
  if (typeof p.total === 'number' && typeof p.processed === 'number') {
    parts.push(`${p.processed}/${p.total}`)
  }
  return parts.join(' · ')
}

/** 全局运行中任务迷你进度胶囊：离开工作台首页切到其他页时自动浮现，随时掌握后台任务进度与 SSE 日志 */
export function GlobalTaskDock() {
  const location = useLocation()
  const navigate = useNavigate()
  const { toast } = useToast()
  const [task, setTask] = useState<WorkbenchTask | null>(null)
  const [collapsed, setCollapsed] = useState(false)
  const [logOpen, setLogOpen] = useState(false)
  const [stopConfirmOpen, setStopConfirmOpen] = useState(false)
  const [stopping, setStopping] = useState(false)
  const activeRef = useRef(false)

  const fetchActiveTask = useCallback(async () => {
    if (document.visibilityState === 'hidden') return
    try {
      const res = await fetch('/api/workbench', { cache: 'no-store' })
      if (!res.ok) return
      const data = await res.json().catch(() => null)
      const active = (data?.task ?? null) as WorkbenchTask | null
      const isLive = Boolean(active && (active.status === 'running' || active.status === 'stopping'))
      activeRef.current = isLive
      setTask(isLive ? active : null)
    } catch {
      // 网络波动时静默保持上次状态
    }
  }, [])

  useEffect(() => {
    let timer = 0
    let disposed = false

    const schedule = () => {
      if (disposed) return
      const delay = activeRef.current ? 3000 : 12000
      timer = window.setTimeout(async () => {
        await fetchActiveTask()
        schedule()
      }, delay)
    }

    void fetchActiveTask().then(schedule)
    const onVisible = () => {
      if (document.visibilityState === 'visible') void fetchActiveTask()
    }
    const onTaskSignal = () => void fetchActiveTask()
    document.addEventListener('visibilitychange', onVisible)
    window.addEventListener('openjob-task-updated', onTaskSignal)
    return () => {
      disposed = true
      window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', onVisible)
      window.removeEventListener('openjob-task-updated', onTaskSignal)
    }
  }, [fetchActiveTask])

  // 切换路由且离开工作台时确保拉取一次最新状态
  useEffect(() => {
    if (location.pathname !== '/') {
      void fetchActiveTask()
    }
  }, [location.pathname, fetchActiveTask])

  const requestStop = async () => {
    if (!task || stopping) return
    setStopping(true)
    try {
      const res = await fetch(`/api/workbench/task/${encodeURIComponent(task.id)}/stop`, { method: 'POST' })
      const data = await res.json().catch(() => null)
      if (!res.ok) throw new Error(extractApiError(data, '停止请求失败'))
      toast({ title: '已发送安全停止信号', description: '任务将在当前步骤收尾后退出。', tone: 'info' })
      setStopConfirmOpen(false)
      void fetchActiveTask()
    } catch (err) {
      toast({ title: '停止失败', description: err instanceof Error ? err.message : '请稍后重试', tone: 'error' })
    } finally {
      setStopping(false)
    }
  }

  // 在工作台首页（/）已有完整任务面板，仅在其他页面浮现迷你进度胶囊
  if (!task || location.pathname === '/') {
    return (
      <TaskLogModal
        taskId={logOpen && task ? task.id : null}
        title={task ? `${task.label || '后台任务'} · 实时日志` : undefined}
        onClose={() => setLogOpen(false)}
      />
    )
  }

  const metrics = summarizeTaskMetrics(task)
  const latestLog = Array.isArray(task.logs) && task.logs.length > 0 ? task.logs[task.logs.length - 1] : ''
  const isStopping = task.status === 'stopping'

  return (
    <>
      <aside
        aria-label="后台运行任务进度"
        className={cn(
          'pop-in fixed right-4 z-40 rounded-card border border-primary/30 bg-card/95 shadow-pop backdrop-blur-md transition-all',
          'bottom-20 md:right-7 lg:bottom-5',
          collapsed ? 'w-auto px-3.5 py-2' : 'w-[min(92vw,400px)] p-3.5',
        )}
      >
        <div className="flex items-center justify-between gap-2.5">
          <div className="flex min-w-0 items-center gap-2">
            <span className="relative flex h-2.5 w-2.5 shrink-0">
              <span className={cn('absolute inline-flex h-full w-full rounded-full opacity-70', isStopping ? 'bg-warning' : 'animate-ping bg-primary')} />
              <span className={cn('relative inline-flex h-2.5 w-2.5 rounded-full', isStopping ? 'bg-warning' : 'bg-primary')} />
            </span>
            <span className="truncate text-xs font-semibold text-foreground">
              {task.label || '后台任务'}
            </span>
            <span className={cn(
              'shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold',
              isStopping ? 'bg-warning/15 text-warning' : 'bg-accent-soft text-primary',
            )}>
              {isStopping ? '停止中' : '运行中'}
            </span>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            {collapsed && (
              <button
                type="button"
                onClick={() => setLogOpen(true)}
                className="rounded-control px-2 py-1 text-[11px] font-medium text-primary transition-soft hover:bg-accent-soft"
              >
                日志
              </button>
            )}
            <button
              type="button"
              onClick={() => setCollapsed(prev => !prev)}
              aria-label={collapsed ? '展开任务进度' : '折叠任务进度'}
              className="flex h-6 w-6 items-center justify-center rounded-full text-muted transition-soft hover:bg-surface-hover hover:text-foreground"
            >
              {collapsed ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
            </button>
          </div>
        </div>

        {!collapsed && (
          <div className="mt-2 space-y-2">
            {metrics && (
              <div className="flex items-center gap-1.5 text-[11px] font-medium tabular-nums text-foreground">
                <Radio className="h-3 w-3 shrink-0 text-primary" />
                <span className="truncate">{metrics}</span>
              </div>
            )}
            {latestLog && (
              <p
                className="truncate rounded-lg border border-card-border bg-surface-hover px-2.5 py-1.5 font-mono text-[11px] text-muted"
                title={latestLog}
              >
                {latestLog}
              </p>
            )}
            <div className="flex flex-wrap items-center justify-between gap-1.5 pt-0.5">
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => setLogOpen(true)}
                  className="inline-flex h-7 items-center gap-1 rounded-control border border-primary/35 bg-accent-soft px-2.5 text-[11px] font-semibold text-primary transition-soft hover:bg-primary hover:text-white"
                >
                  <FileText className="h-3 w-3" />
                  SSE 实时日志
                </button>
                <button
                  type="button"
                  onClick={() => navigate('/')}
                  className="inline-flex h-7 items-center gap-1 rounded-control border border-card-border bg-card px-2.5 text-[11px] font-medium text-muted transition-soft hover:text-foreground"
                >
                  工作台
                  <ArrowUpRight className="h-3 w-3" />
                </button>
              </div>
              <button
                type="button"
                disabled={isStopping || stopping}
                onClick={() => setStopConfirmOpen(true)}
                className="inline-flex h-7 items-center gap-1 rounded-control border border-danger/30 bg-danger/5 px-2.5 text-[11px] font-medium text-danger transition-soft hover:bg-danger/15 disabled:opacity-40"
              >
                <Square className="h-2.5 w-2.5 fill-current" />
                {isStopping ? '停止中' : '安全停止'}
              </button>
            </div>
          </div>
        )}
      </aside>

      <TaskLogModal
        taskId={logOpen ? task.id : null}
        title={`${task.label || '后台任务'} · 实时日志`}
        onClose={() => setLogOpen(false)}
      />

      <ConfirmDialog
        open={stopConfirmOpen}
        onClose={() => setStopConfirmOpen(false)}
        onConfirm={() => void requestStop()}
        loading={stopping}
        title={`停止「${task.label || '当前后台任务'}」？`}
        description="系统会发送安全停止信号，等待当前页面步骤收尾后退出，已入库的数据不会丢失。"
        confirmLabel="确认停止"
        variant="danger"
      />
    </>
  )
}
