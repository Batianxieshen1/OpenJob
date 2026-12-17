import { SealStamp } from "@/components/ui/SealStamp"
import { AnimatedNumber } from "@/components/ui/AnimatedNumber"
import { Notice } from "@/components/ui/Notice"
import { Modal } from "@/components/ui/Modal"
import { ConfirmDialog } from "@/components/ui/ConfirmDialog"
import { useToast } from "@/components/ui/ToastProvider"
import { extractApiError } from "@/lib/api"
import { useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useDashboard, type Job } from '@/hooks/useDashboard'
import { useJobSearch, type JobSortKey, type JobSortOrder } from '@/hooks/useJobSearch'
import { Button } from '@/components/ui/button'
import { JobsTable } from '@/components/dashboard/JobsTable'
import { RecycleBinPanel } from '@/components/dashboard/RecycleBinPanel'
import { ScoreJobsDialog } from '@/components/dashboard/ScoreJobsDialog'
import { JobFilterBar } from '@/components/jobs/JobFilterBar'
import { SavedViewsBar } from '@/components/jobs/SavedViewsBar'
import { JobDetailModal } from '@/components/jobs/JobCards'
import { hasInvalidSalaryRange, EMPTY_JOB_FILTERS, type JobFilters } from '@/lib/jobFilters'
import { AlertTriangle, ChevronDown, Send, Trash2 } from 'lucide-react'

function ExportMenu({
  onExport,
  hasSelection,
  hasFiltered,
}: {
  onExport: (format: 'xlsx' | 'csv', scope: 'all' | 'filtered' | 'selected') => void
  hasSelection: boolean
  hasFiltered: boolean
}) {
  const [format, setFormat] = useState<'xlsx' | 'csv'>('xlsx')
  const [open, setOpen] = useState(false)
  const wrapRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const onDown = (event: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) setOpen(false)
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [open])
  const items: Array<{ scope: 'all' | 'filtered' | 'selected'; label: string; disabled: boolean }> = [
    { scope: 'filtered', label: '导出筛选结果', disabled: !hasFiltered },
    { scope: 'selected', label: '导出所选岗位', disabled: !hasSelection },
    { scope: 'all', label: '导出全部岗位', disabled: false },
  ]
  return (
    <div ref={wrapRef} className="relative">
      {/* 与同组的「一键 AI 评分 / 评分选项」保持同一权重：这一组都是低频工具，不该有一个带描边显得更像主操作 */}
      <Button variant="ghost" size="sm" aria-expanded={open} onClick={() => setOpen(prev => !prev)}>
        导出（{format.toUpperCase()}）
        <ChevronDown className={`ml-1 h-3.5 w-3.5 transition-transform duration-150 ${open ? 'rotate-180' : ''}`} aria-hidden />
      </Button>
      {open && (
        <div className="pop-in pop-origin-top absolute right-0 top-9 z-30 w-56 rounded-card border border-card-border bg-card p-2 shadow-pop">
          <div className="mb-1.5 flex items-center gap-1.5 px-1.5">
            <span className="text-[11px] font-semibold text-muted">格式</span>
            <div className="ml-auto flex rounded-lg border border-card-border p-0.5">
              {(['xlsx', 'csv'] as const).map(fmt => (
                <button
                  key={fmt}
                  type="button"
                  onClick={() => setFormat(fmt)}
                  className={`rounded-md px-2.5 py-0.5 text-[11px] font-semibold transition-soft ${
                    format === fmt ? 'bg-primary/15 text-primary' : 'text-muted hover:text-foreground'
                  }`}
                >
                  {fmt.toUpperCase()}
                </button>
              ))}
            </div>
          </div>
          {items.map(item => (
            <button
              key={item.scope}
              type="button"
              disabled={item.disabled}
              onClick={() => { onExport(format, item.scope); setOpen(false) }}
              className="flex w-full items-center justify-between rounded-xl px-2.5 py-1.5 text-left text-xs text-foreground transition-soft hover:bg-accent-soft/60 disabled:opacity-40"
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

interface PendingConfirmState {
  title: string
  description: string
  confirmLabel: string
  variant?: 'default' | 'danger'
  action: () => Promise<void>
}

export default function JobsPoolPage() {
  const pageSize = 15
  const [searchParams] = useSearchParams()
  const { toast } = useToast()
  const initialStatus = searchParams.get('status') || ''
  const [page, setPage] = useState(0)
  const [filters, setFilters] = useState<JobFilters>(() => ({
    ...EMPTY_JOB_FILTERS,
    status: initialStatus,
  }))
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [batchApproving, setBatchApproving] = useState(false)
  const [actionBusy, setActionBusy] = useState(false)
  const [showSeal, setShowSeal] = useState(false)
  const [sealSize, setSealSize] = useState(72)
  const [confirmState, setConfirmState] = useState<PendingConfirmState | null>(null)
  const [approvePreview, setApprovePreview] = useState<{
    filteredCount: number
    skippedCount: number
    scoreBuckets: Array<{ label: string; count: number }>
    ids: string[]
  } | null>(null)
  const [detailJob, setDetailJob] = useState<Job | null>(null)
  const [notice, setNotice] = useState('')
  const [showRecycleBin, setShowRecycleBin] = useState(false)
  const [showScoreDialog, setShowScoreDialog] = useState(false)
  const [quickScoring, setQuickScoring] = useState(false)
  const [sortBy, setSortBy] = useState<JobSortKey>('created_at')
  const [sortOrder, setSortOrder] = useState<JobSortOrder>('desc')
  const [recycleJobs, setRecycleJobs] = useState<Job[]>([])
  const [recycleSelectedIds, setRecycleSelectedIds] = useState<string[]>([])
  const [recycleLoading, setRecycleLoading] = useState(false)
  const [permanentDeleteIds, setPermanentDeleteIds] = useState<string[]>([])
  const [permanentDeleteAcknowledged, setPermanentDeleteAcknowledged] = useState(false)
  const { items, total, filteredTotal, loading, error, refresh: refreshJobs } = useJobSearch(filters, page, pageSize, sortBy, sortOrder)
  const { workbench: deliveryWorkbench } = useDashboard('workbench')
  const deliveryTask = deliveryWorkbench.task?.mode === 'deliver'
    ? deliveryWorkbench.task
    : deliveryWorkbench.last_task?.mode === 'deliver' ? deliveryWorkbench.last_task : null

  useEffect(() => {
    const paramStatus = searchParams.get('status')
    if (paramStatus) {
      setFilters(prev => (prev.status === paramStatus ? prev : { ...prev, status: paramStatus }))
    }
  }, [searchParams])

  useEffect(() => {
    setPage(0)
  }, [filters.query, filters.minScore, filters.salaryMin, filters.salaryMax, filters.status, filters.createdWithin, filters.sourcePlatform, filters.sourceChannel, filters.education, filters.recruitmentType])

  // 当总条数缩减时自动收拢页码，避免停在空页
  useEffect(() => {
    const maxPage = Math.max(0, Math.ceil(total / pageSize) - 1)
    if (page > maxPage) setPage(maxPage)
  }, [total, pageSize, page])

  const toggleSelected = (jobId: string) => {
    setSelectedIds(previous => previous.includes(jobId) ? previous.filter(id => id !== jobId) : [...previous, jobId])
  }

  const allPageSelected = items.length > 0 && items.every(job => selectedIds.includes(job.id))
  const toggleCurrentPage = () => {
    const pageIds = new Set(items.map(job => job.id))
    setSelectedIds(previous => allPageSelected
      ? previous.filter(id => !pageIds.has(id))
      : [...new Set([...previous, ...pageIds])])
  }

  const changeSort = (nextSortBy: JobSortKey) => {
    setPage(0)
    if (nextSortBy === sortBy) {
      setSortOrder(previous => previous === 'asc' ? 'desc' : 'asc')
      return
    }
    setSortBy(nextSortBy)
    setSortOrder(nextSortBy === 'score' || nextSortBy === 'created_at' ? 'desc' : 'asc')
  }

  const loadRecycleBin = async () => {
    setRecycleLoading(true)
    try {
      const collected: Job[] = []
      let offset = 0
      const limit = 200
      while (true) {
        const res = await fetch(`/api/jobs?deleted=only&limit=${limit}&offset=${offset}`, { cache: 'no-store' })
        if (!res.ok) throw new Error(`回收站接口返回 ${res.status}`)
        const pageItems = await res.json()
        if (!Array.isArray(pageItems)) throw new Error('回收站响应格式无效')
        collected.push(...pageItems)
        const totalCount = Number(res.headers.get('X-Total-Count'))
        if (!pageItems.length || pageItems.length < limit || (Number.isFinite(totalCount) && collected.length >= totalCount)) break
        offset += pageItems.length
      }
      const unique = new Map(collected.map(job => [String(job.id), job]))
      setRecycleJobs([...unique.values()])
      setRecycleSelectedIds(previous => previous.filter(id => unique.has(id)))
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : '读取回收站失败')
    } finally {
      setRecycleLoading(false)
    }
  }

  useEffect(() => {
    void loadRecycleBin()
  }, [])

  const postJobAction = async (path: string, payload: Record<string, unknown>) => {
    const res = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
    const data = await res.json().catch(() => null)
    if (!res.ok) {
      const blocked = Array.isArray(data?.blocked)
        ? data.blocked.map((item: { job_id?: string; reasons?: string[] }) => `${item.job_id || '岗位'}：${(item.reasons || []).join('、')}`).join('；')
        : ''
      throw new Error([extractApiError(data, '岗位操作失败'), blocked].filter(Boolean).join('；'))
    }
    return data
  }

  const runConfirmedAction = async () => {
    if (!confirmState || actionBusy) return
    const action = confirmState.action
    setActionBusy(true)
    try {
      await action()
      setConfirmState(null)
    } finally {
      setActionBusy(false)
    }
  }

  const softDelete = (jobIds: string[]) => {
    if (!jobIds.length) return
    setConfirmState({
      title: `移入回收站（${jobIds.length} 条）`,
      description: `确认将这 ${jobIds.length} 个岗位移入回收站吗？岗位与历史记录会保留，不会永久删除。`,
      confirmLabel: '移入回收站',
      variant: 'danger',
      action: async () => {
        try {
          const result = await postJobAction('/api/jobs/soft-delete', { job_ids: jobIds, confirmed: true })
          setSelectedIds(previous => previous.filter(id => !jobIds.includes(id)))
          refreshJobs()
          await loadRecycleBin()
          const msg = `已移入回收站 ${result.affected_count || 0} 条岗位。`
          setNotice(msg)
          toast({ title: msg, tone: 'info' })
        } catch (cause) {
          const msg = cause instanceof Error ? cause.message : '移入回收站失败'
          setNotice(msg)
          toast({ title: '移入回收站失败', description: msg, tone: 'error' })
        }
      },
    })
  }

  const approveJob = (job: Job) => {
    setConfirmState({
      title: '人工放行到确认队列？',
      description: `确定将「${job.company}｜${job.title}」放行到确认队列吗？AI 评分为 ${job.score ?? 0} 分（低于阈值），放行代表你的人工判断。`,
      confirmLabel: '确认放行',
      action: async () => {
        try {
          const res = await fetch(`/api/jobs/${encodeURIComponent(job.id)}/approve`, { method: 'POST' })
          const data = await res.json().catch(() => null)
          if (!res.ok) throw new Error(extractApiError(data, '放行失败'))
          refreshJobs()
          const msg = `已放行 ${job.company}｜${job.title}，去「投递确认」页即可投递。`
          setNotice(msg)
          toast({ title: '已放行到确认队列', description: `${job.company}｜${job.title}`, tone: 'success' })
        } catch (err) {
          const msg = err instanceof Error ? err.message : '放行失败'
          setNotice(msg)
          toast({ title: '放行失败', description: msg, tone: 'error' })
        }
      },
    })
  }

  const markManuallySent = (job: Job) => {
    if (job.source_platform !== 'zhilian' && job.source_platform !== '51job') return
    const platformLabel = job.source_platform === 'zhilian' ? '智联招聘' : '前程无忧'
    setConfirmState({
      title: `标记「${platformLabel}」岗位为已发送？`,
      description: `请确认你已经在${platformLabel}完成了这个岗位的投递。此操作只更新 OpenJob 本地台账，不会向平台发送任何内容。`,
      confirmLabel: '确认已发送',
      action: async () => {
        try {
          const result = await postJobAction('/api/jobs/manual-sent', {
            job_ids: [job.id],
            confirmed: true,
          })
          refreshJobs()
          const msg = result.affected_count
            ? `已将 ${platformLabel} 岗位标记为“已发送”。`
            : `该岗位此前已经标记为“已发送”。`
          setNotice(msg)
          toast({ title: msg, tone: 'success' })
        } catch (cause) {
          const msg = cause instanceof Error ? cause.message : '标记已发送失败'
          setNotice(msg)
          toast({ title: '标记失败', description: msg, tone: 'error' })
        }
      },
    })
  }

  const deliverSelectedJobs = () => {
    if (!selectedIds.length) return
    const ids = [...selectedIds]
    const count = ids.length
    setConfirmState({
      title: `投递已选择的 ${count} 个岗位？`,
      description: `仅 BOSS 岗位可进入发送队列，且仍严格遵守发送时间窗口、每日额度与间隔控制。`,
      confirmLabel: `确认投递 ${count} 条`,
      action: async () => {
        try {
          const result = await postJobAction('/api/workbench/deliver', { job_ids: ids })
          setSelectedIds([])
          refreshJobs()
          const msg = result.already_queued_count === count
            ? `所选 ${count} 个岗位已在当前发送队列中。`
            : result.queued_count
              ? `已将 ${result.queued_count} 个岗位追加到当前发送队列。`
              : `已确认投递 ${count} 个岗位，后端会按安全队列推进。`
          setNotice(msg)
          toast({ title: msg, tone: 'success' })
        } catch (cause) {
          const msg = cause instanceof Error ? cause.message : '一键投递失败'
          setNotice(msg)
          toast({ title: '一键投递失败', description: msg, tone: 'error' })
        }
      },
    })
  }

  const bulkApproveSelected = () => {
    if (!selectedIds.length) return
    const ids = [...selectedIds]
    const count = ids.length
    setConfirmState({
      title: `批量放行已选的 ${count} 个岗位？`,
      description: '只对「已过滤」状态的岗位生效——你的判断会覆盖 AI 评分；其他状态的岗位会被自动跳过并提示原因。',
      confirmLabel: '确认批量放行',
      action: async () => {
        try {
          const envelope = await postJobAction('/api/jobs/bulk-approve', { job_ids: ids })
          const result = envelope?.data ?? envelope
          setSelectedIds([])
          setSealSize(72)
          setShowSeal(true)
          refreshJobs()
          const skippedCount = Array.isArray(result?.skipped) ? result.skipped.length : 0
          const msg = `已放行 ${result?.approved_count ?? 0} 个岗位到确认队列${skippedCount ? `，跳过 ${skippedCount} 个（仅"已过滤"状态可放行）` : ''}。`
          setNotice(msg)
          toast({ title: msg, tone: 'success' })
        } catch (cause) {
          const msg = cause instanceof Error ? cause.message : '批量放行失败'
          setNotice(msg)
          toast({ title: '批量放行失败', description: msg, tone: 'error' })
        }
      },
    })
  }

  // 全量筛选结果中处于「已过滤」状态的岗位数（后端返回真实总数，回退本页数）
  const filteredInResult = useMemo(
    () => (filteredTotal !== null ? filteredTotal : items.filter(job => job.status === 'filtered').length),
    [filteredTotal, items],
  )

  const buildFilterParams = () => {
    const params = new URLSearchParams()
    if (filters.query.trim()) params.set('q', filters.query.trim())
    if (filters.minScore) params.set('min_score', filters.minScore)
    if (filters.salaryMin) params.set('salary_min', filters.salaryMin)
    if (filters.salaryMax) params.set('salary_max', filters.salaryMax)
    if (filters.status) params.set('status', filters.status)
    if (filters.createdWithin) params.set('created_within', filters.createdWithin)
    if (filters.sourcePlatform) params.set('source_platform', filters.sourcePlatform)
    if (filters.sourceChannel) params.set('source_channel', filters.sourceChannel)
    if (filters.education) params.set('education', filters.education)
    if (filters.recruitmentType) params.set('recruitment_type', filters.recruitmentType)
    params.set('sort_by', sortBy)
    params.set('sort_order', sortOrder)
    return params
  }

  // 后端 /api/jobs/search 单页上限 100，分页循环取全量（安全上限 2000 条）
  const fetchFilteredJobs = async (): Promise<Array<{ id: string; status: string; score: number }>> => {
    const all: Array<{ id: string; status: string; score: number }> = []
    const batchSize = 100
    for (let offset = 0; offset < 2000; offset += batchSize) {
      const params = buildFilterParams()
      params.set('limit', String(batchSize))
      params.set('offset', String(offset))
      const res = await fetch(`/api/jobs/search?${params.toString()}`, { cache: 'no-store' })
      if (!res.ok) throw new Error('获取筛选结果失败')
      const data = await res.json()
      const pageItems = (data.items || []) as Array<{ id: string; status: string; score: number }>
      all.push(...pageItems)
      if (pageItems.length < batchSize) break
    }
    return all
  }

  const selectAllFiltered = async () => {
    try {
      const allItems = await fetchFilteredJobs()
      const ids = allItems.map(job => job.id)
      setSelectedIds(ids)
      const msg = `已全选筛选结果 ${ids.length} 个岗位。`
      setNotice(msg)
      toast({ title: msg, tone: 'info' })
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : '全选失败')
    }
  }

  const openApprovePreview = async () => {
    try {
      const allItems = await fetchFilteredJobs()
      const filteredJobs = allItems.filter(job => job.status === 'filtered')
      const scoreBuckets = [
        { label: '30 分以下', count: filteredJobs.filter(j => (j.score || 0) < 30).length },
        { label: '30-45 分', count: filteredJobs.filter(j => (j.score || 0) >= 30 && (j.score || 0) < 46).length },
        { label: '46 分以上', count: filteredJobs.filter(j => (j.score || 0) >= 46).length },
      ].filter(bucket => bucket.count > 0)
      setApprovePreview({
        filteredCount: filteredJobs.length,
        skippedCount: allItems.length - filteredJobs.length,
        scoreBuckets,
        ids: filteredJobs.map(job => job.id),
      })
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : '获取预览失败')
    }
  }

  const confirmApprovePreview = async () => {
    if (!approvePreview || batchApproving) return
    setBatchApproving(true)
    try {
      const envelope = await postJobAction('/api/jobs/bulk-approve', { job_ids: approvePreview.ids })
      const result = envelope?.data ?? envelope
      setSelectedIds([])
      setApprovePreview(null)
      setSealSize(72)
      setShowSeal(true)
      refreshJobs()
      const skippedCount = Array.isArray(result?.skipped) ? result.skipped.length : 0
      const msg = `已放行 ${result?.approved_count ?? 0} 个岗位到确认队列${skippedCount ? `，跳过 ${skippedCount} 个` : ''}。`
      setNotice(msg)
      toast({ title: msg, tone: 'success' })
    } catch (cause) {
      const msg = cause instanceof Error ? cause.message : '放行失败'
      setNotice(msg)
      toast({ title: '放行失败', description: msg, tone: 'error' })
    } finally {
      setBatchApproving(false)
    }
  }

  const restoreJobs = (jobIds: string[]) => {
    if (!jobIds.length) return
    setConfirmState({
      title: `恢复 ${jobIds.length} 个岗位？`,
      description: '恢复后保留原有状态、评分和历史，不会自动触发 AI 评分或投递。',
      confirmLabel: '确认恢复',
      action: async () => {
        try {
          const result = await postJobAction('/api/jobs/restore', { job_ids: jobIds, confirmed: true })
          setRecycleSelectedIds(previous => previous.filter(id => !jobIds.includes(id)))
          refreshJobs()
          await loadRecycleBin()
          const msg = `已恢复 ${result.affected_count || 0} 条岗位。`
          setNotice(msg)
          toast({ title: msg, tone: 'success' })
        } catch (cause) {
          const msg = cause instanceof Error ? cause.message : '恢复失败'
          setNotice(msg)
          toast({ title: '恢复失败', description: msg, tone: 'error' })
        }
      },
    })
  }

  const requestPermanentDelete = (jobIds: string[]) => {
    if (!jobIds.length) return
    setPermanentDeleteIds(jobIds)
    setPermanentDeleteAcknowledged(false)
  }

  const confirmPermanentDelete = async () => {
    if (!permanentDeleteIds.length || !permanentDeleteAcknowledged || actionBusy) return
    setActionBusy(true)
    try {
      const result = await postJobAction('/api/jobs/permanent-delete', {
        job_ids: permanentDeleteIds,
        confirmed: true,
        confirmation: 'PERMANENT_DELETE',
      })
      setRecycleSelectedIds(previous => previous.filter(id => !permanentDeleteIds.includes(id)))
      setPermanentDeleteIds([])
      setPermanentDeleteAcknowledged(false)
      await loadRecycleBin()
      const msg = `已永久删除 ${result.affected_count || 0} 条岗位。`
      setNotice(msg)
      toast({ title: msg, tone: 'info' })
    } catch (cause) {
      const msg = cause instanceof Error ? cause.message : '永久删除失败'
      setNotice(msg)
      toast({ title: '永久删除失败', description: msg, tone: 'error' })
    } finally {
      setActionBusy(false)
    }
  }

  const exportJobs = async (format: 'xlsx' | 'csv', scope: 'all' | 'filtered' | 'selected') => {
    try {
      const res = await fetch('/api/jobs/export', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          format,
          scope,
          job_ids: scope === 'selected' ? selectedIds : [],
          filters: scope === 'filtered' ? {
            q: filters.query.trim(),
            min_score: filters.minScore,
            salary_min: filters.salaryMin,
            salary_max: filters.salaryMax,
            status: filters.status,
            created_within: filters.createdWithin,
            source_platform: filters.sourcePlatform,
            source_channel: filters.sourceChannel,
            education: filters.education,
            recruitment_type: filters.recruitmentType,
          } : {},
        }),
      })
      if (!res.ok) {
        const data = await res.json().catch(() => null)
        throw new Error(extractApiError(data, '导出失败'))
      }
      const blob = await res.blob()
      const disposition = res.headers.get('Content-Disposition') || ''
      const filename = disposition.match(/filename="?([^";]+)"?/i)?.[1] || `openjob-jobs.${format}`
      const url = window.URL.createObjectURL(blob)
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = filename
      anchor.click()
      window.setTimeout(() => window.URL.revokeObjectURL(url), 1000)
      const exportedCount = Number(res.headers.get('X-Exported-Count'))
      const msg = `已导出 ${Number.isFinite(exportedCount) ? exportedCount : 0} 条岗位。`
      setNotice(msg)
      toast({ title: msg, tone: 'success' })
    } catch (cause) {
      const msg = cause instanceof Error ? cause.message : '导出失败'
      setNotice(msg)
      toast({ title: '导出失败', description: msg, tone: 'error' })
    }
  }

  const startScoring = async (options: {
    scope: 'pending' | 'failed' | 'selected' | 'all_scored'
    limit: number | null
    job_ids: string[]
    force_rescore: boolean
  }) => {
    const res = await fetch('/api/scoring/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ options }),
    })
    const data = await res.json().catch(() => null)
    if (!res.ok) {
      const checks = Array.isArray(data?.messages) ? data.messages.join('；') : ''
      throw new Error([extractApiError(data, '启动评分失败'), checks].filter(Boolean).join('：'))
    }
    const msg = `独立评分已启动，共 ${data?.run?.remaining_job_ids?.length || 0} 个岗位。`
    setNotice(msg)
    toast({ title: msg, tone: 'success' })
  }

  const startQuickScoring = () => {
    setConfirmState({
      title: '启动一键 AI 评分？',
      description: '将对岗位池中所有未评分或评分失败的岗位启动 AI 评分，可能产生模型 API 费用。',
      confirmLabel: '开始评分',
      action: async () => {
        setQuickScoring(true)
        try {
          await startScoring({ scope: 'pending', limit: null, job_ids: [], force_rescore: false })
        } catch (cause) {
          const msg = cause instanceof Error ? cause.message : '启动 AI 评分失败'
          setNotice(msg)
          toast({ title: '启动 AI 评分失败', description: msg, tone: 'error' })
        } finally {
          setQuickScoring(false)
        }
      },
    })
  }

  const sharedOverlays = (
    <>
      {showSeal && <SealStamp size={sealSize} onDone={() => setShowSeal(false)} />}
      <ConfirmDialog
        open={confirmState !== null}
        onClose={() => { if (!actionBusy) setConfirmState(null) }}
        onConfirm={() => void runConfirmedAction()}
        title={confirmState?.title || ''}
        description={confirmState?.description || ''}
        confirmLabel={confirmState?.confirmLabel || '确认'}
        variant={confirmState?.variant}
        busy={actionBusy}
      />
      <Modal
        open={approvePreview !== null}
        onClose={() => { if (!batchApproving) setApprovePreview(null) }}
        title="批量放行筛选结果"
        ariaLabel="放行筛选结果确认"
        closeOnBackdrop={!batchApproving}
        closeOnEscape={!batchApproving}
        maxWidthClass="max-w-lg"
        footer={
          approvePreview ? (
            <>
              <Button variant="secondary" size="sm" disabled={batchApproving} onClick={() => setApprovePreview(null)}>再看看</Button>
              <Button size="sm" disabled={batchApproving || approvePreview.filteredCount === 0} onClick={() => void confirmApprovePreview()}>
                {batchApproving ? '放行中…' : `确认放行 ${approvePreview.filteredCount} 个岗位`}
              </Button>
            </>
          ) : undefined
        }
      >
        {approvePreview && (
          <>
            <ul className="space-y-2 text-sm">
              <li>筛选结果共 <span className="font-semibold tabular-nums">{approvePreview.filteredCount + approvePreview.skippedCount}</span> 个岗位</li>
              <li>其中「已过滤」待放行：<span className="font-semibold text-primary tabular-nums">{approvePreview.filteredCount}</span> 个（你的判断覆盖 AI 评分）</li>
              <li>将被跳过（非已过滤状态）：<span className="tabular-nums">{approvePreview.skippedCount}</span> 个</li>
            </ul>
            {approvePreview.scoreBuckets.length > 0 && (
              <div className="mt-4 rounded-2xl border border-card-border bg-surface-hover p-3">
                <div className="text-xs font-bold text-muted">放行岗位评分分布</div>
                <div className="mt-2 flex flex-wrap gap-2 text-xs">
                  {approvePreview.scoreBuckets.map(bucket => (
                    <span key={bucket.label} className="rounded-full border border-card-border bg-card px-2.5 py-1">
                      {bucket.label}：<span className="font-semibold tabular-nums">{bucket.count}</span> 个
                    </span>
                  ))}
                </div>
                <p className="mt-2 text-xs leading-5 text-muted">低分岗位放行后仍走正常流程：生成招呼语 → 你确认 → 才发送。</p>
              </div>
            )}
          </>
        )}
      </Modal>
      <Modal
        open={permanentDeleteIds.length > 0}
        onClose={() => { if (!actionBusy) setPermanentDeleteIds([]) }}
        ariaLabel="确认永久删除"
        closeOnBackdrop={!actionBusy}
        closeOnEscape={!actionBusy}
        maxWidthClass="max-w-lg"
        className="border-danger/30"
        showCloseButton={false}
        footer={
          <>
            <Button variant="secondary" size="sm" disabled={actionBusy} onClick={() => setPermanentDeleteIds([])}>取消</Button>
            <Button variant="destructive" size="sm" disabled={!permanentDeleteAcknowledged || actionBusy} onClick={() => void confirmPermanentDelete()}>
              {actionBusy ? '删除中…' : '永久删除'}
            </Button>
          </>
        }
      >
        <div className="flex items-start gap-3">
          <AlertTriangle className="mt-0.5 h-6 w-6 shrink-0 text-danger" />
          <div>
            <h3 className="t-h2">确认永久删除</h3>
            <p className="mt-2 text-sm leading-6 text-muted">
              将永久删除 {permanentDeleteIds.length} 条岗位及其历史，无法恢复。存在发送或回复证据的岗位会被后端拒绝删除。
            </p>
          </div>
        </div>
        <label className="mt-5 flex cursor-pointer items-start gap-3 rounded-2xl border border-danger/20 bg-danger/10 p-3 text-sm font-bold">
          <input
            type="checkbox"
            checked={permanentDeleteAcknowledged}
            onChange={event => setPermanentDeleteAcknowledged(event.target.checked)}
            className="mt-0.5 h-4 w-4 accent-danger"
          />
          <span>我确认永久删除，并了解此操作无法撤销。</span>
        </label>
      </Modal>
    </>
  )

  if (showRecycleBin) {
    return (
      <div className="mx-auto max-w-[1440px] space-y-3">
        <div className="flex items-center justify-between">
          <Button variant="ghost" size="sm" onClick={() => setShowRecycleBin(false)}>返回岗位池</Button>
          <Button variant="secondary" size="sm" onClick={() => void loadRecycleBin()} disabled={recycleLoading}>刷新回收站</Button>
        </div>
        {notice && <Notice text={notice} onDismiss={() => setNotice('')} className="rounded-xl" />}
        <RecycleBinPanel
          jobs={recycleJobs}
          selectedIds={recycleSelectedIds}
          loading={recycleLoading}
          onToggleSelected={id => setRecycleSelectedIds(previous => previous.includes(id) ? previous.filter(item => item !== id) : [...previous, id])}
          onSelectAll={setRecycleSelectedIds}
          onRestore={ids => restoreJobs(ids)}
          onPermanentDelete={requestPermanentDelete}
        />
        {sharedOverlays}
      </div>
    )
  }

  return (
    <div className="mx-auto max-w-[1440px] rounded-overlay border border-card-border bg-card p-4 sm:p-5">
      {/* 页头：左侧标题 + 右侧统一收纳低频全局工具，避免表格上方再多占一整行 */}
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-baseline gap-2.5">
          <h1 className="t-h1 hidden lg:block">岗位池</h1>
          <span key={total} className="tick-pop text-xs text-muted">
            共 <AnimatedNumber value={total} className="font-semibold text-foreground tabular-nums" /> 条
            {filteredInResult > 0 && (
              <> · 已过滤 <AnimatedNumber value={filteredInResult} className="font-semibold text-foreground tabular-nums" /> 条</>
            )}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Button variant="ghost" size="sm" className="hidden h-8 sm:inline-flex" onClick={startQuickScoring} disabled={quickScoring || !total}>
            {quickScoring ? '评分中…' : '一键 AI 评分'}
          </Button>
          <Button variant="ghost" size="sm" className="hidden h-8 sm:inline-flex" onClick={() => setShowScoreDialog(true)}>评分选项</Button>
          <div className="hidden sm:block"><ExportMenu onExport={exportJobs} hasSelection={selectedIds.length > 0} hasFiltered={total > 0} /></div>
          <Button variant="secondary" size="sm" className="h-8" onClick={() => { setShowRecycleBin(true); void loadRecycleBin() }}>
            <Trash2 className="mr-1 h-3.5 w-3.5" />回收站 ({recycleJobs.length})
          </Button>
          <details className="relative sm:hidden">
            <summary className="flex h-8 cursor-pointer list-none items-center rounded-control border border-card-border bg-card px-3 text-xs font-medium text-foreground">
              更多
            </summary>
            <div className="pop-in absolute right-0 top-9 z-30 w-52 rounded-card border border-card-border bg-card p-1.5 shadow-pop">
              {[
                {
                  label: quickScoring ? '评分中…' : '一键 AI 评分',
                  disabled: quickScoring || !total,
                  run: () => startQuickScoring(),
                },
                { label: '评分选项', disabled: false, run: () => setShowScoreDialog(true) },
                { label: `全选筛选结果（${total}）`, disabled: !total, run: () => void selectAllFiltered() },
                { label: '导出筛选结果（XLSX）', disabled: !total, run: () => void exportJobs('xlsx', 'filtered') },
              ].map(item => (
                <button
                  key={item.label}
                  type="button"
                  disabled={item.disabled}
                  onClick={(event) => {
                    item.run()
                    const details = event.currentTarget.closest('details')
                    if (details) details.open = false
                  }}
                  className="block w-full rounded-xl px-3 py-2 text-left text-xs font-medium text-foreground transition-colors hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {item.label}
                </button>
              ))}
            </div>
          </details>
        </div>
      </div>

      {/* 第 1 层：快捷视角 + 自定义保存视图 */}
      <SavedViewsBar
        filters={filters}
        onApply={next => {
          setFilters(next)
          setSelectedIds([])
        }}
        onSaved={name => toast({ title: `已保存筛选视角「${name}」`, tone: 'success' })}
      />

      {/* 第 2 层：单行紧凑搜索与核心筛选（低频项按需展开） */}
      <JobFilterBar
        filters={filters}
        onChange={setFilters}
        onReset={() => setFilters({ ...EMPTY_JOB_FILTERS })}
        invalidSalary={hasInvalidSalaryRange(filters)}
        showStatus
        showSource
        showSourceChannel
      />

      {/* 渐进式批量操作条：勾选岗位后高亮展开；平时仅在需要时提供极轻的快捷勾选与放行入口 */}
      {selectedIds.length > 0 ? (
        <div className="rise-in mb-3 flex flex-wrap items-center gap-2 rounded-xl border border-primary/30 bg-accent-soft/50 px-3 py-2 text-xs">
          <span className="font-bold text-primary">已选 {selectedIds.length} 条</span>
          <Button size="sm" className="h-7" onClick={bulkApproveSelected}>放行到确认队列</Button>
          <Button size="sm" variant="secondary" className="h-7" disabled={!selectedIds.length} onClick={deliverSelectedJobs}>
            <Send className="mr-1 h-3.5 w-3.5" />BOSS 一键投递已选
          </Button>
          <Button variant="destructive" size="sm" className="h-7" onClick={() => softDelete(selectedIds)}>移入回收站</Button>
          <div className="ml-auto flex items-center gap-2">
            <button type="button" onClick={toggleCurrentPage} className="text-muted transition-soft hover:text-foreground">
              {allPageSelected ? '取消本页' : '选满本页'}
            </button>
            <button type="button" onClick={() => void selectAllFiltered()} className="hidden text-muted transition-soft hover:text-foreground sm:inline">
              全选筛选 ({total})
            </button>
            <button type="button" onClick={() => setSelectedIds([])} className="font-semibold text-foreground transition-soft hover:text-primary">
              清空选择
            </button>
          </div>
        </div>
      ) : (items.length > 0 || filteredInResult > 0) && (
        <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              disabled={!items.length}
              onClick={toggleCurrentPage}
              className="transition-soft hover:text-foreground disabled:opacity-40"
            >
              选择本页
            </button>
            <button
              type="button"
              disabled={!total}
              onClick={() => void selectAllFiltered()}
              className="hidden transition-soft hover:text-foreground disabled:opacity-40 sm:inline"
            >
              全选筛选结果 ({total})
            </button>
          </div>
          {filteredInResult > 0 && (
            <button
              type="button"
              disabled={!total}
              onClick={() => void openApprovePreview()}
              className="inline-flex items-center gap-1 rounded-full border border-primary/30 bg-accent-soft/45 px-2.5 py-1 text-[11px] font-semibold text-primary transition-soft hover:bg-accent-soft/80 disabled:opacity-40"
            >
              放行已过滤岗位 ({filteredInResult}) · 含评分预览
            </button>
          )}
        </div>
      )}
      {notice && <Notice text={notice} onDismiss={() => setNotice('')} className="mb-4 rounded-xl" />}
      {deliveryTask && (
        <div className="mb-4 rounded-2xl border border-card-border bg-surface-hover p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-sm font-semibold">投递队列</div>
              <p className="mt-1 text-xs text-muted">只展示已人工确认的 BOSS 发送任务；智联和 51job 不会进入此队列。</p>
            </div>
            <span key={deliveryTask.status} className="tick-pop rounded-full bg-accent-soft px-3 py-1 text-xs font-semibold text-primary">
              {deliveryTask.status === 'running' ? '处理中' : deliveryTask.status === 'completed' ? '已完成' : deliveryTask.status === 'failed' ? '失败' : deliveryTask.status}
            </span>
          </div>
          <div className="mt-3 rounded-xl border border-card-border bg-card px-3 py-2 text-sm">
            <div className="font-bold">{deliveryTask.logs?.[deliveryTask.logs.length - 1] || '队列已创建，等待执行'}</div>
            <div className="mt-1 text-xs text-muted">任务 ID：{deliveryTask.id}</div>
          </div>
        </div>
      )}
      {error && <div role="alert" className="mb-4 rounded-xl border border-danger/20 bg-danger/10 px-4 py-3 text-sm text-danger">{error}</div>}
      <JobsTable
        refreshKey={JSON.stringify(filters)}
        jobs={items}
        page={page}
        pageSize={pageSize}
        total={total}
        onPageChange={setPage}
        selectedIds={selectedIds}
        onToggleSelected={toggleSelected}
        onSoftDelete={job => softDelete([job.id])}
        onMarkManuallySent={job => markManuallySent(job)}
        onApprove={job => approveJob(job)}
        onDetail={job => setDetailJob(job)}
        loading={loading}
        sortBy={sortBy}
        sortOrder={sortOrder}
        onSortChange={changeSort}
      />
      {detailJob && <JobDetailModal job={detailJob} onClose={() => setDetailJob(null)} onMutated={refreshJobs} />}
      {sharedOverlays}
      <ScoreJobsDialog
        open={showScoreDialog}
        selectedJobIds={selectedIds}
        onClose={() => setShowScoreDialog(false)}
        onStart={startScoring}
      />
    </div>
  )
}


