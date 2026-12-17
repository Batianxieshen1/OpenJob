import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { CheckCircle2, ClipboardList } from 'lucide-react'
import { EmptyState } from '@/components/ui/EmptyState'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { useToast } from '@/components/ui/ToastProvider'
import { extractApiError } from '@/lib/api'
import { PriorityJobRow } from '@/components/jobs/JobCards'
import type { Job } from '@/hooks/useDashboard'

interface PriorityItemsCardProps {
  needsResume: Job[]
  sendErrors: Job[]
  topPending: Job[]
  onNotice: (message: string) => void
  onRefresh: () => void
}

type PriorityRow = {
  key: string
  job: Job
  badge: string
  label: string
  onClick: () => void
}

/** 优先事项列表：HR 要简历 > 发送失败 > 最高分待确认，每行只有一个主操作 */
export function PriorityItemsCard({ needsResume, sendErrors, topPending, onNotice, onRefresh }: PriorityItemsCardProps) {
  const navigate = useNavigate()
  const { toast } = useToast()
  const [busyJobId, setBusyJobId] = useState<string | null>(null)
  const [retryTarget, setRetryTarget] = useState<Job | null>(null)

  const confirmRetrySend = async () => {
    if (!retryTarget || busyJobId) return
    const job = retryTarget
    setRetryTarget(null)
    setBusyJobId(job.id)
    try {
      const res = await fetch('/api/workbench/deliver', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ job_ids: [job.id], direct_send: true }),
      })
      const data = await res.json().catch(() => null)
      if (!res.ok) {
        throw new Error(extractApiError(data, '发送失败'))
      }
      const msg = `已重新发起「${job.company}｜${job.title}」的发送。`
      onNotice(msg)
      toast({ title: '已重新加入发送队列', description: `${job.company}｜${job.title}`, tone: 'success' })
      onRefresh()
    } catch (err) {
      const msg = err instanceof Error ? err.message : '发送失败'
      onNotice(msg)
      toast({ title: '重试发送失败', description: msg, tone: 'error' })
    } finally {
      setBusyJobId(null)
    }
  }

  const rows: PriorityRow[] = []

  for (const job of needsResume.slice(0, 2)) {
    rows.push({
      key: `resume-${job.id}`,
      job,
      badge: 'HR 要简历',
      label: '下载简历',
      onClick: () => window.open(`/api/jobs/${encodeURIComponent(job.id)}/resume/download`, '_blank', 'noopener,noreferrer'),
    })
  }
  for (const job of sendErrors.slice(0, 2)) {
    rows.push({
      key: `retry-${job.id}`,
      job,
      badge: '发送失败',
      label: '重试发送',
      onClick: () => {
        if (busyJobId) return
        setRetryTarget(job)
      },
    })
  }
  for (const job of [...topPending].sort((a, b) => (b.score || 0) - (a.score || 0)).slice(0, 3)) {
    rows.push({
      key: `confirm-${job.id}`,
      job,
      badge: `${job.score || '-'} 分`,
      label: '去确认',
      onClick: () => navigate('/confirm'),
    })
  }

  return (
    <section className="rounded-module border border-card-border bg-card p-5 shadow-card">
      <div className="mb-3 flex items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <ClipboardList className="h-4 w-4 text-primary" />
          <h3 className="text-[15px] font-semibold">今天最值得处理的</h3>
        </div>
        <button
          type="button"
          onClick={() => navigate('/confirm')}
          className="text-xs font-semibold text-muted transition-soft hover:text-primary"
        >
          全部事项 →
        </button>
      </div>

      {rows.length ? (
        <div className="stagger space-y-2">
          {rows.map(row => (
            <PriorityJobRow
              key={row.key}
              job={row.job}
              badge={row.badge}
              action={{ label: busyJobId === row.job.id ? '发送中…' : row.label, onClick: row.onClick }}
            />
          ))}
        </div>
      ) : (
        <EmptyState
          size="sm"
          icon={CheckCircle2}
          title="今天没有需要处理的事项"
          description="可以运行一次采集，为明天储备新岗位。"
        />
      )}

      <ConfirmDialog
        open={retryTarget !== null}
        onClose={() => setRetryTarget(null)}
        onConfirm={() => void confirmRetrySend()}
        title="确认重新发送招呼语？"
        description={retryTarget ? `将重新发送「${retryTarget.company}｜${retryTarget.title}」的招呼语，真实发送给 HR 后不可撤回。` : ''}
        confirmLabel="确认重发"
        variant="danger"
      />
    </section>
  )
}
