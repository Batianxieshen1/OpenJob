import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Modal } from '@/components/ui/Modal'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { extractApiError } from '@/lib/api'

type ScoreScope = 'pending' | 'failed' | 'selected' | 'all_scored'

interface ScorePreview {
  eligible_jobs: number
  skipped_jobs: number
  first_attempt_requests: number
  max_attempts_per_job: number
  max_possible_requests: number
  note: string
}

interface ScoreJobsDialogProps {
  open: boolean
  selectedJobIds: string[]
  onClose: () => void
  onStart: (options: { scope: ScoreScope; limit: number | null; job_ids: string[]; force_rescore: boolean }) => Promise<void>
}

interface ScoringRun {
  id: string
  status: string
  remaining_job_ids: string[]
  progress?: Record<string, number>
  pause_reason?: string
  recoverable?: boolean
}

const scopeLabels: Record<ScoreScope, string> = {
  pending: '未评分 / 失败',
  failed: '只重试失败',
  selected: '岗位池已选',
  all_scored: '重新评分全部有效评分岗位',
}

export function ScoreJobsDialog({ open, selectedJobIds, onClose, onStart }: ScoreJobsDialogProps) {
  const [scope, setScope] = useState<ScoreScope>('pending')
  const [limitText, setLimitText] = useState('全部')
  const [preview, setPreview] = useState<ScorePreview | null>(null)
  const [runs, setRuns] = useState<ScoringRun[]>([])
  const [loading, setLoading] = useState(false)
  const [previewLoading, setPreviewLoading] = useState(false)
  const [message, setMessage] = useState('')
  const [confirmOpen, setConfirmOpen] = useState(false)
  const previewAbortRef = useRef<AbortController | null>(null)

  const normalizedLimit = limitText.trim()
  const limitValid = normalizedLimit === ''
    || normalizedLimit === '全部'
    || normalizedLimit.toLowerCase() === 'all'
    || (/^\d+$/.test(normalizedLimit) && Number(normalizedLimit) >= 1 && Number(normalizedLimit) <= 10000)
  const limit = useMemo(() => {
    if (normalizedLimit === '' || normalizedLimit === '全部' || normalizedLimit.toLowerCase() === 'all') return null
    return Number(normalizedLimit)
  }, [normalizedLimit])

  const selectedKey = selectedJobIds.join(',')

  const loadPreview = useCallback(async () => {
    previewAbortRef.current?.abort()
    if (!limitValid) {
      setPreview(null)
      setMessage('评分数量请输入 1 到 10000 的整数，或输入“全部”。')
      return
    }
    const controller = new AbortController()
    previewAbortRef.current = controller
    setPreviewLoading(true)
    setMessage('')
    try {
      const forceRescore = scope === 'all_scored'
      const jobIds = scope === 'selected' ? selectedJobIds : []
      const res = await fetch('/api/scoring/preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ options: { scope, limit, job_ids: jobIds, force_rescore: forceRescore } }),
        signal: controller.signal,
      })
      const data = await res.json().catch(() => null)
      if (controller.signal.aborted) return
      if (!res.ok) throw new Error(extractApiError(data, '无法生成评分预览'))
      setPreview(data)
    } catch (err) {
      if (controller.signal.aborted) return
      setPreview(null)
      setMessage(err instanceof Error ? err.message : '无法生成评分预览')
    } finally {
      if (!controller.signal.aborted) setPreviewLoading(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope, limit, limitValid, selectedKey])

  const loadRuns = useCallback(async () => {
    try {
      const res = await fetch('/api/scoring/runs', { cache: 'no-store' })
      if (res.ok) {
        const data = await res.json().catch(() => [])
        if (Array.isArray(data)) setRuns(data)
      }
    } catch {
      // 忽略静默轮询异常
    }
  }, [])

  // 防抖加载预览，避免每次输入数字触发请求风暴
  useEffect(() => {
    if (!open) return
    const timer = window.setTimeout(() => { void loadPreview() }, 220)
    return () => {
      window.clearTimeout(timer)
      previewAbortRef.current?.abort()
    }
  }, [open, loadPreview])

  // 打开时拉取运行列表，有 running 任务时每 3 秒自动刷新进度
  const hasRunning = runs.some(run => run.status === 'running')
  useEffect(() => {
    if (!open) return
    void loadRuns()
    if (!hasRunning) return
    const timer = window.setInterval(() => { void loadRuns() }, 3000)
    return () => window.clearInterval(timer)
  }, [open, hasRunning, loadRuns])

  const executeStart = async () => {
    if (!preview?.eligible_jobs || loading) return
    setConfirmOpen(false)
    setLoading(true)
    try {
      await onStart({ scope, limit, job_ids: scope === 'selected' ? selectedJobIds : [], force_rescore: scope === 'all_scored' })
      setMessage('评分任务已启动；可以关闭窗口，后台会继续执行。')
      await loadRuns()
    } catch (err) {
      setMessage(err instanceof Error ? err.message : '启动评分失败')
    } finally {
      setLoading(false)
    }
  }

  const runAction = async (run: ScoringRun, action: 'pause' | 'resume' | 'end') => {
    setLoading(true)
    setMessage('')
    try {
      const res = await fetch(`/api/scoring/runs/${encodeURIComponent(run.id)}/${action}`, { method: 'POST' })
      const data = await res.json().catch(() => null)
      if (!res.ok) throw new Error(extractApiError(data, '评分任务操作失败'))
      await loadRuns()
      await loadPreview()
      setMessage(action === 'resume' ? '已从剩余岗位继续评分。' : action === 'pause' ? '已请求暂停，当前完成结果会保留。' : '已结束评分任务。')
    } catch (err) {
      setMessage(err instanceof Error ? err.message : '评分任务操作失败')
    } finally {
      setLoading(false)
    }
  }

  const activeRun = runs.find(run => run.status === 'running' || run.status === 'paused')

  return (
    <>
      <Modal
        open={open}
        onClose={() => { if (!loading) onClose() }}
        ariaLabel="单独 AI 评分"
        maxWidthClass="max-w-xl"
        showCloseButton={false}
      >
        <div className="flex items-start justify-between gap-4">
          <div>
            <div className="text-xs font-semibold tracking-[0.18em] text-primary">AI SCORING</div>
            <h3 className="mt-1 text-2xl font-semibold">单独 AI 评分</h3>
            <p className="mt-1 text-sm leading-6 text-muted">复用当前岗位池，不重新采集岗位；进入投递链路的岗位不会重评。</p>
          </div>
          <Button variant="secondary" size="sm" onClick={onClose}>关闭</Button>
        </div>
        <div className="mt-5 space-y-4">
          <label className="block text-xs font-bold text-muted">
            评分范围
            <select value={scope} onChange={event => setScope(event.target.value as ScoreScope)} className="mt-1 w-full rounded-xl border border-card-border bg-surface-hover px-3 py-2 text-sm text-foreground outline-none focus:border-primary">
              {Object.entries(scopeLabels).map(([value, label]) => <option value={value} key={value}>{label}</option>)}
            </select>
          </label>
          <label className="block text-xs font-bold text-muted">
            数量（输入正整数，或输入“全部”）
            <input value={limitText} onChange={event => setLimitText(event.target.value)} className="mt-1 w-full rounded-xl border border-card-border bg-surface-hover px-3 py-2 text-sm text-foreground outline-none focus:border-primary" />
          </label>
          {scope === 'selected' && <div className="rounded-xl bg-accent-soft px-3 py-2 text-sm text-primary">岗位池已选择 {selectedJobIds.length} 条</div>}
          {preview && (
            <div className="grid grid-cols-2 gap-2 text-sm">
              <Metric label="符合条件" value={preview.eligible_jobs} />
              <Metric label="将跳过" value={preview.skipped_jobs} />
              <Metric label="首轮最多请求" value={preview.first_attempt_requests} />
              <Metric label="考虑重试最大请求" value={preview.max_possible_requests} />
            </div>
          )}
          <div className="rounded-2xl border border-warning/30 bg-warning/10 p-3 text-xs leading-5 text-warning">
            基础预览不会调用 AI。正式评分会产生模型请求；单岗位格式错误会记录并继续，鉴权、额度、模型或连续网络错误会安全暂停。
          </div>
          {runs.filter(run => ['running', 'paused'].includes(run.status)).slice(0, 3).map(run => (
            <div key={run.id} className="rounded-2xl border border-card-border bg-surface-hover p-3 text-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold">{run.status === 'running' ? '评分中' : '已暂停'} · 剩余 {run.remaining_job_ids.length} 个岗位</span>
                <div className="flex gap-2">
                  {run.status === 'running' && <Button variant="secondary" size="sm" disabled={loading} onClick={() => void runAction(run, 'pause')}>暂停</Button>}
                  {run.recoverable && <Button size="sm" disabled={loading} onClick={() => void runAction(run, 'resume')}>继续</Button>}
                  <Button variant="ghost" size="sm" disabled={loading} onClick={() => void runAction(run, 'end')}>结束</Button>
                </div>
              </div>
              {run.pause_reason && <p className="mt-1 text-xs text-muted">{run.pause_reason}</p>}
            </div>
          ))}
          {message && <div className="rounded-xl bg-accent-soft px-3 py-2 text-sm text-primary">{message}</div>}
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={onClose}>取消</Button>
            <Button onClick={() => setConfirmOpen(true)} disabled={loading || previewLoading || !limitValid || !preview?.eligible_jobs || Boolean(activeRun)}>
              {loading ? '处理中…' : previewLoading ? '计算中…' : '确认开始评分'}
            </Button>
          </div>
        </div>
      </Modal>
      <ConfirmDialog
        open={confirmOpen}
        onClose={() => setConfirmOpen(false)}
        onConfirm={() => void executeStart()}
        title="确认开始 AI 评分？"
        description={
          scope === 'all_scored'
            ? `将重新评分 ${preview?.eligible_jobs ?? 0} 个有效评分岗位（已进入投递链路的岗位不会触碰），本轮最多发出 ${preview?.max_possible_requests ?? 0} 次 AI 请求。`
            : `将为 ${preview?.eligible_jobs ?? 0} 个岗位启动 AI 评分，考虑重试本轮最多发出 ${preview?.max_possible_requests ?? 0} 次 AI 请求。`
        }
        confirmLabel="开始评分"
      />
    </>
  )
}

function Metric({ label, value }: { label: string; value: number }) {
  return <div className="rounded-xl border border-card-border bg-surface-hover p-3"><div className="text-xs text-muted">{label}</div><div className="mt-1 text-xl font-semibold text-primary tabular-nums">{value}</div></div>
}
