import { useFlip } from "@/hooks/useFlip"
import { AnimatedNumber } from "@/components/ui/AnimatedNumber"
import { useEffect, useMemo, useRef, useState } from 'react'
import { ChevronDown, Columns2, Eye, Filter, Inbox, Keyboard, LayoutGrid, Search, Send, XCircle } from 'lucide-react'
import { useDashboard, type Job } from '@/hooks/useDashboard'
import { useDebouncedValue, EMPTY_JOB_FILTERS, hasActiveJobFilters, hasInvalidSalaryRange, filterJobs, type JobFilters } from '@/lib/jobFilters'
import { Button } from '@/components/ui/button'
import { Modal } from '@/components/ui/Modal'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { useToast } from '@/components/ui/ToastProvider'
import { extractApiError } from '@/lib/api'
import { JobFilterBar } from '@/components/jobs/JobFilterBar'
import { JobActionCard, JobDetailModal, waitingDays } from '@/components/jobs/JobCards'
import { JobPreviewPane } from '@/components/jobs/JobPreviewPane'
import { Notice } from "@/components/ui/Notice"
import { EmptyState } from '@/components/ui/EmptyState'
import { LoadingState } from '@/components/ui/Loading'
import { cn } from '@/lib/utils'

const PAGE_SIZE = 16

type QuickFilter = 'all' | 'high_match' | 'active_today'

const QUICK_FILTERS: Array<{ key: QuickFilter; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'high_match', label: '高匹配 ≥80' },
  { key: 'active_today', label: '今日活跃' },
]

function isActiveToday(job: Job) {
  return Boolean(job.hr_active && (job.hr_active.includes('分钟') || job.hr_active.includes('在线') || job.hr_active.includes('今日')))
}

/** B9 六要素批量确认对话框：发送数/平台分布/事实校验/需检查/额度 + 不可撤回警示 */
function BatchConfirmDialog({
  open, jobs, quotaRemaining, submitting, generateOnly, bossDefault, onConfirm, onClose,
}: {
  open: boolean
  jobs: Job[]
  quotaRemaining: number
  submitting: boolean
  generateOnly?: boolean
  bossDefault?: boolean
  onConfirm: () => void
  onClose: () => void
}) {
  const platformCounts = useMemo(() => {
    const counts: Record<string, number> = {}
    for (const job of jobs) {
      const platform = job.source_platform || 'boss'
      counts[platform] = (counts[platform] || 0) + 1
    }
    return counts
  }, [jobs])
  const platformLabel: Record<string, string> = { boss: 'BOSS直聘', zhilian: '智联招聘', '51job': '前程无忧' }
  const verified = jobs.filter(job => (job.greeting || '').trim() && job.greeting_fact_status === 'verified').length
  const noGreeting = jobs.filter(job => !(job.greeting || '').trim()).length
  const needCheck = jobs.filter(job => (job.greeting || '').trim() && job.greeting_fact_status !== 'verified').length
  const total = jobs.length

  const heading = bossDefault ? '用 Boss 默认招呼语直接发送' : generateOnly ? '批量生成招呼语' : '批量确认发送'

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={heading}
      ariaLabel="批量确认"
      closeOnBackdrop={!submitting}
      closeOnEscape={!submitting}
      maxWidthClass="max-w-lg"
      footer={
        <>
          <Button variant="secondary" size="sm" disabled={submitting} onClick={onClose}>再看看</Button>
          {bossDefault ? (
            <Button variant="destructive" size="sm" data-deliver-btn disabled={submitting || total === 0} onClick={onConfirm}>
              {submitting ? '提交中…' : `确认直接发送 ${total} 条`}
            </Button>
          ) : generateOnly ? (
            <Button
              size="sm"
              data-deliver-btn
              disabled={submitting || total === 0}
              onClick={onConfirm}
              className="transition-transform duration-200 ease-[cubic-bezier(.34,1.56,.64,1)] active:scale-[.94] active:rotate-[-1.5deg]"
            >
              {submitting ? '提交中…' : `确认生成 ${total} 条招呼语`}
            </Button>
          ) : (
            <Button variant="destructive" size="sm" data-deliver-btn disabled={submitting || total === 0} onClick={onConfirm}>
              {submitting ? '提交中…' : `确认发送 ${total} 条招呼语`}
            </Button>
          )}
        </>
      }
    >
      {bossDefault ? (
        <>
          <ul className="space-y-2 text-sm">
            <li>本次将为 <span className="font-semibold text-primary tabular-nums">{total}</span> 个岗位直接发送——<span className="font-semibold">不生成任何定制文案</span></li>
            <li>发送内容：你在 <span className="font-semibold">Boss 直聘账号里设置的默认招呼语</span>（OpenJob 只负责点发送，不读取、不修改这条文案）</li>
            <li>安全纪律不变：时间窗 / 每日额度 / 发送间隔 / 页面额度照常生效</li>
            <li>今日剩余发送额度：<span className="tabular-nums">{quotaRemaining}</span> 条{total > quotaRemaining && <span className="ml-1 text-warning">（超出部分明日时间窗自动续发）</span>}</li>
          </ul>
          <p className="mt-4 rounded-xl border border-primary/30 bg-accent-soft px-3 py-2 text-xs text-primary">
            提示：Boss 默认招呼语对首次沟通的岗位有效；若某岗位输入框没有预填文案（多半已沟通过），该条会标记失败并保留，可改用定制招呼语。
          </p>
        </>
      ) : generateOnly ? (
        <>
          <ul className="space-y-2 text-sm">
            <li>本次将为 <span className="font-semibold text-primary tabular-nums">{total}</span> 个岗位生成招呼语（<span className="font-semibold">只生成，不发送</span>）</li>
            <li>平台分布：{Object.entries(platformCounts).map(([p, n]) => `${platformLabel[p] || p} ${n}`).join('，') || '-'}</li>
            <li>生成后全部停在「待发送招呼语」等你逐条审阅，你确认后才会进入发送队列</li>
            <li>已过事实校验：<span className="font-semibold text-success tabular-nums">{verified}</span> 条；无招呼语将现场生成：<span className="tabular-nums">{noGreeting}</span> 条；需人工检查：<span className={cn('tabular-nums', needCheck > 0 && 'font-semibold text-warning')}>{needCheck}</span> 条</li>
            <li>今日剩余发送额度：<span className="tabular-nums">{quotaRemaining}</span> 条（发送阶段另受时间窗与每日上限约束）</li>
          </ul>
          <p className="mt-4 rounded-xl border border-primary/30 bg-accent-soft px-3 py-2 text-xs text-primary">
            两段式流程：本步只生成不发送 → 到「待发送招呼语」逐条审阅 → 满意后点「一键投递（不重新生成）」进入发送队列。
          </p>
        </>
      ) : (
        <>
          <ul className="space-y-2 text-sm">
            <li>本次将发送 <span className="font-semibold text-primary tabular-nums">{total}</span> 条已审阅的招呼语</li>
            <li>平台分布：{Object.entries(platformCounts).map(([p, n]) => `${platformLabel[p] || p} ${n}`).join('，') || '-'}</li>
            <li>已过事实校验：<span className="font-semibold text-success tabular-nums">{verified}</span> 条</li>
            <li>今日剩余发送额度：<span className="tabular-nums">{quotaRemaining}</span> 条{total > quotaRemaining && <span className="ml-1 text-warning">（超出部分明日时间窗自动续发）</span>}</li>
          </ul>
          <p className="mt-4 rounded-xl border border-warning/30 bg-warning/10 px-3 py-2 text-xs text-warning">
            发送后不可自动撤回：招呼语会按安全队列（时间窗/间隔/每日上限）逐条发出，请确认所选岗位均为你真实想投的。
          </p>
        </>
      )}
    </Modal>
  )
}

/** 拍板钤印：朱砂"准"印落定（reduced-motion 用户跳过） */
function spawnDeliverSeal(x: number, y: number) {
  if (typeof window === 'undefined') return
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
  const seal = document.createElement('span')
  seal.className = 'deliver-seal'
  seal.textContent = '准'
  seal.style.left = x + 'px'
  seal.style.top = y + 'px'
  document.body.appendChild(seal)
  window.setTimeout(() => seal.remove(), 1000)
}

function spawnDeliverBurst(x: number, y: number) {
  if (typeof window === 'undefined') return
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
  for (let i = 0; i < 16; i++) {
    setTimeout(() => {
      const d = document.createElement('span')
      d.className = 'wb-ink-dot'
      const ang = Math.random() * Math.PI * 2
      const dist = 42 + Math.random() * 92
      d.style.setProperty('--s', (3 + Math.random() * 5).toFixed(1) + 'px')
      d.style.setProperty('--dx', (Math.cos(ang) * dist).toFixed(1) + 'px')
      d.style.setProperty('--dy', (Math.sin(ang) * dist * 0.85).toFixed(1) + 'px')
      d.style.left = x + 'px'
      d.style.top = y + 'px'
      document.body.appendChild(d)
      setTimeout(() => d.remove(), 950)
    }, i * 7)
  }
  for (let i = 0; i < 2; i++) {
    setTimeout(() => {
      const ring = document.createElement('span')
      ring.className = 'wb-ink-ring'
      ring.style.left = x + 'px'
      ring.style.top = y + 'px'
      ring.style.animationDelay = i * 0.13 + 's'
      document.body.appendChild(ring)
      setTimeout(() => ring.remove(), 1200)
    }, i * 130)
  }
}

export default function ConfirmQueuePage() {
  const { workbench, loading, refresh } = useDashboard('workbench')
  const { toast } = useToast()
  const [selected, setSelected] = useState<string[]>([])
  const [filters, setFilters] = useState<JobFilters>({ ...EMPTY_JOB_FILTERS })
  const [notice, setNotice] = useState('')
  const [selectedJob, setSelectedJob] = useState<Job | null>(null)
  const [quickFilter, setQuickFilter] = useState<QuickFilter>('all')
  const [page, setPage] = useState(0)
  const [focusedIndex, setFocusedIndex] = useState(0)
  const [viewMode, setViewMode] = useState<'split' | 'grid'>(() => {
    try {
      return localStorage.getItem('openjob-confirm-view') === 'grid' ? 'grid' : 'split'
    } catch {
      return 'split'
    }
  })
  const [batchTarget, setBatchTarget] = useState<{ ids: string[]; directSend: boolean; bossDefault?: boolean } | null>(null)
  const [batchSubmitting, setBatchSubmitting] = useState(false)

  const [tab, setTab] = useState<'confirm' | 'ready_to_send'>('confirm')
  const [sendSelected, setSendSelected] = useState<string[]>([])
  const [sendQuery, setSendQuery] = useState('')
  const [sendPage, setSendPage] = useState(0)
  const SEND_PAGE_SIZE = 15
  const [editingGreeting, setEditingGreeting] = useState<{ jobId: string; text: string } | null>(null)
  const [editSaving, setEditSaving] = useState(false)

  // 非阻塞确认弹窗（替代双层 window.confirm）
  const [rejectModal, setRejectModal] = useState<{ ids: string[]; companies: string[]; blockCompanies: boolean } | null>(null)
  const [staleExitTarget, setStaleExitTarget] = useState<string[] | null>(null)
  const [modalBusy, setModalBusy] = useState(false)

  const debouncedQuery = useDebouncedValue(filters.query, 250)
  const moreOpsRef = useRef<HTMLDivElement>(null)

  const readyToSendJobs = workbench.pending_greetings || []
  const filteredReadyToSend = useMemo(() => {
    const kw = sendQuery.trim().toLowerCase()
    if (!kw) return readyToSendJobs
    return readyToSendJobs.filter(job =>
      [job.company, job.title, job.greeting, job.city].some(v => (v || '').toLowerCase().includes(kw))
    )
  }, [readyToSendJobs, sendQuery])

  const pendingJobs = workbench.pending_confirmation || []
  const jobs = useMemo(
    () => pendingJobs.filter(job => !workbench.send_errors?.some(err => err.id === job.id)),
    [pendingJobs, workbench.send_errors],
  )
  const effectiveFilters = useMemo<JobFilters>(() => ({ ...filters, query: debouncedQuery }), [filters, debouncedQuery])
  const filtered = useMemo(() => filterJobs(jobs, effectiveFilters), [jobs, effectiveFilters])
  const quickFiltered = useMemo(() => {
    if (quickFilter === 'high_match') return filtered.filter(job => (job.score || 0) >= 80)
    if (quickFilter === 'active_today') return filtered.filter(isActiveToday)
    return filtered
  }, [filtered, quickFilter])
  // 高分优先展示：评分降序，方便先处理最值得投的
  const sorted = useMemo(
    () => [...quickFiltered].sort((a, b) => (b.score || 0) - (a.score || 0)),
    [quickFiltered],
  )
  const totalPages = Math.max(1, Math.ceil(sorted.length / PAGE_SIZE))
  const safePage = Math.min(page, totalPages - 1)
  const pageJobs = useMemo(() => sorted.slice(safePage * PAGE_SIZE, (safePage + 1) * PAGE_SIZE), [sorted, safePage])
  const [moreOpsOpen, setMoreOpsOpen] = useState(false)
  const flipRef = useFlip([pageJobs.map(job => job.id).join(','), selected.join(',')])
  // 严格限定在当前可见筛选（含 quickFilter）内，绝不静默提交隐藏岗位
  const actionable = useMemo(() => selected.filter(id => quickFiltered.some(job => job.id === id)), [selected, quickFiltered])

  const sendTotalPages = Math.max(1, Math.ceil(filteredReadyToSend.length / SEND_PAGE_SIZE))
  const safeSendPage = Math.min(sendPage, sendTotalPages - 1)
  const visibleReadyToSend = useMemo(
    () => filteredReadyToSend.slice(safeSendPage * SEND_PAGE_SIZE, (safeSendPage + 1) * SEND_PAGE_SIZE),
    [filteredReadyToSend, safeSendPage],
  )
  const actionableSendSelected = useMemo(
    () => sendSelected.filter(id => filteredReadyToSend.some(job => job.id === id)),
    [sendSelected, filteredReadyToSend],
  )

  useEffect(() => {
    setSelected(prev => prev.filter(id => jobs.some(job => job.id === id)))
  }, [jobs])

  useEffect(() => {
    setSendSelected(prev => prev.filter(id => readyToSendJobs.some(job => job.id === id)))
  }, [readyToSendJobs])

  useEffect(() => {
    setPage(0)
    setFocusedIndex(0)
  }, [quickFilter, filters])

  useEffect(() => {
    setFocusedIndex(prev => {
      if (!pageJobs.length) return -1
      if (prev < 0) return 0
      return Math.min(prev, pageJobs.length - 1)
    })
  }, [pageJobs.length])

  const changeViewMode = (mode: 'split' | 'grid') => {
    setViewMode(mode)
    try {
      localStorage.setItem('openjob-confirm-view', mode)
    } catch {
      // ignore storage failure
    }
  }

  useEffect(() => {
    setSendPage(0)
  }, [sendQuery])

  useEffect(() => {
    if (!moreOpsOpen) return
    const onDown = (event: MouseEvent) => {
      if (moreOpsRef.current && !moreOpsRef.current.contains(event.target as Node)) setMoreOpsOpen(false)
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMoreOpsOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [moreOpsOpen])

  const openRejectModal = (ids: string[]) => {
    if (!ids.length) return
    const sourcePool = tab === 'ready_to_send' ? readyToSendJobs : jobs
    const companies = [...new Set(sourcePool.filter(job => ids.includes(job.id)).map(job => job.company).filter(Boolean))]
    setRejectModal({ ids, companies, blockCompanies: false })
  }

  // 键盘效率快捷键（仅「待确认生成」页签，且未打开任何弹窗/输入框）
  useEffect(() => {
    if (tab !== 'confirm' || !pageJobs.length) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return
      if (selectedJob || batchTarget || rejectModal || staleExitTarget) return
      if (document.querySelector('dialog[open]')) return
      const target = event.target as HTMLElement | null
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable)) return

      const key = event.key.toLowerCase()
      if (key === 'j' || event.key === 'ArrowDown') {
        event.preventDefault()
        setFocusedIndex(prev => Math.min(pageJobs.length - 1, prev + 1))
      } else if (key === 'k' || event.key === 'ArrowUp') {
        event.preventDefault()
        setFocusedIndex(prev => (prev <= 0 ? 0 : prev - 1))
      } else if (event.key === ' ' && focusedIndex >= 0 && focusedIndex < pageJobs.length) {
        event.preventDefault()
        const job = pageJobs[focusedIndex]
        setSelected(prev => (prev.includes(job.id) ? prev.filter(id => id !== job.id) : [...prev, job.id]))
      } else if (key === 'enter' && focusedIndex >= 0 && focusedIndex < pageJobs.length) {
        event.preventDefault()
        setSelectedJob(pageJobs[focusedIndex])
      } else if (key === 'a' && actionable.length > 0) {
        event.preventDefault()
        setBatchTarget({ ids: actionable, directSend: false, bossDefault: false })
      } else if (key === 'r' && focusedIndex >= 0 && focusedIndex < pageJobs.length) {
        event.preventDefault()
        openRejectModal([pageJobs[focusedIndex].id])
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [tab, pageJobs, focusedIndex, selectedJob, batchTarget, rejectModal, staleExitTarget, actionable])

  const confirmDeliver = (ids: string[], directSend = false, bossDefault = false) => {
    if (!ids.length) return
    setBatchTarget({ ids, directSend, bossDefault })
  }

  const runBatchDeliver = async () => {
    const ids = batchTarget?.ids || []
    const directSend = batchTarget?.directSend || false
    const bossDefault = batchTarget?.bossDefault || false
    if (!ids.length || batchSubmitting) return
    setBatchSubmitting(true)
    const btnEl = document.querySelector('[data-deliver-btn]') as HTMLElement | null
    const btnBox = btnEl ? btnEl.getBoundingClientRect() : null
    try {
      const payload = bossDefault
        ? { job_ids: ids, boss_default: true }
        : directSend
          ? { job_ids: ids, direct_send: true }
          : { job_ids: ids, generate_only: true }
      const res = await fetch('/api/workbench/deliver', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })
      const data = await res.json().catch(() => null)
      if (!res.ok) {
        throw new Error(extractApiError(data, '投递失败'))
      }
      setSelected(prev => prev.filter(id => !ids.includes(id)))
      setSendSelected(prev => prev.filter(id => !ids.includes(id)))
      await refresh()
      const msg = bossDefault
        ? `已把 ${ids.length} 个岗位加入发送队列（直接确认 Boss 默认招呼语；时间窗/额度/间隔纪律不变）。`
        : directSend
          ? `已把 ${ids.length} 个岗位加入发送队列（招呼语不重新生成，按安全队列直接发送）。`
          : `已生成 ${ids.length} 个岗位的招呼语，全部停在「待发送招呼语」等你审阅（本步未发送）。`
      setNotice(msg)
      toast({ title: directSend || bossDefault ? `已加入发送队列（${ids.length} 条）` : `已提交生成 ${ids.length} 条招呼语`, tone: 'success' })
      if (btnBox) {
        spawnDeliverBurst(btnBox.left + btnBox.width / 2, btnBox.top + btnBox.height / 2)
        spawnDeliverSeal(btnBox.left + btnBox.width / 2, btnBox.top + btnBox.height / 2)
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : '投递失败'
      setNotice(msg)
      toast({ title: '提交失败', description: msg, tone: 'error' })
    } finally {
      setBatchSubmitting(false)
      setBatchTarget(null)
    }
  }

  const requestStaleExit = () => {
    const overdueIds = quickFiltered.filter(job => actionable.includes(job.id) && waitingDays(job) > 7).map(job => job.id)
    if (!overdueIds.length) {
      const msg = '已选岗位中没有等待超过 7 天的岗位。'
      setNotice(msg)
      toast({ title: msg, tone: 'info' })
      return
    }
    setStaleExitTarget(overdueIds)
  }

  const confirmStaleExit = async () => {
    if (!staleExitTarget?.length || modalBusy) return
    setModalBusy(true)
    try {
      const res = await fetch('/api/jobs/stale-exit', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ job_ids: staleExitTarget }),
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok) throw new Error(extractApiError(payload, '过期退出失败'))
      setSelected(prev => prev.filter(id => !staleExitTarget.includes(id)))
      setStaleExitTarget(null)
      await refresh()
      const skipped = Array.isArray(payload?.data?.skipped) ? payload.data.skipped.length : 0
      const msg = `已过期退出 ${payload?.data?.stale_count ?? staleExitTarget.length} 个岗位${skipped ? `，${skipped} 个因状态不允许被跳过` : ''}。`
      setNotice(msg)
      toast({ title: msg, tone: 'success' })
    } catch (err) {
      const msg = err instanceof Error ? err.message : '过期退出失败'
      setNotice(msg)
      toast({ title: '过期退出失败', description: msg, tone: 'error' })
    } finally {
      setModalBusy(false)
    }
  }

  const confirmReject = async () => {
    if (!rejectModal || modalBusy) return
    const { ids, companies, blockCompanies } = rejectModal
    const blockedList = blockCompanies ? companies : []
    setModalBusy(true)
    try {
      const res = await fetch('/api/workbench/reject', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ job_ids: ids, block_companies: blockedList }),
      })
      const data = await res.json().catch(() => null)
      if (!res.ok) {
        throw new Error(extractApiError(data, '放弃失败'))
      }
      setSelected(prev => prev.filter(id => !ids.includes(id)))
      setSendSelected(prev => prev.filter(id => !ids.includes(id)))
      setRejectModal(null)
      await refresh()
      const msg = blockedList.length ? `已放弃 ${ids.length} 个岗位，${blockedList.length} 家公司已加入黑名单。` : `已放弃 ${ids.length} 个岗位。`
      setNotice(msg)
      toast({ title: msg, tone: 'info' })
    } catch (err) {
      const msg = err instanceof Error ? err.message : '放弃失败'
      setNotice(msg)
      toast({ title: '放弃失败', description: msg, tone: 'error' })
    } finally {
      setModalBusy(false)
    }
  }

  const saveGreetingEdit = async () => {
    if (!editingGreeting || editSaving) return
    const text = editingGreeting.text.trim()
    if (!text) {
      setNotice('招呼语不能为空。')
      return
    }
    setEditSaving(true)
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(editingGreeting.jobId)}/greeting`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ greeting: text }),
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok) {
        const issues = payload?.error?.details?.issues as string[] | undefined
        throw new Error(issues?.length ? `${extractApiError(payload, '保存失败')}：${issues[0]}` : extractApiError(payload, '保存失败'))
      }
      setEditingGreeting(null)
      await refresh()
      const msg = '招呼语已保存并通过事实校验。'
      setNotice(msg)
      toast({ title: msg, tone: 'success' })
    } catch (err) {
      const msg = err instanceof Error ? err.message : '保存失败'
      setNotice(msg)
      toast({ title: '保存失败', description: msg, tone: 'error' })
    } finally {
      setEditSaving(false)
    }
  }

  const allPageSelected = pageJobs.length > 0 && pageJobs.every(job => selected.includes(job.id))
  const togglePageSelection = () => {
    const pageIds = new Set(pageJobs.map(job => job.id))
    setSelected(prev => allPageSelected
      ? prev.filter(id => !pageIds.has(id))
      : [...new Set([...prev, ...pageIds])])
  }

  const batchJobs = useMemo(() => {
    if (!batchTarget) return []
    const pool = batchTarget.directSend ? readyToSendJobs : jobs
    return pool.filter(job => batchTarget.ids.includes(job.id))
  }, [batchTarget, readyToSendJobs, jobs])

  if (loading) {
    return <LoadingState />
  }

  return (
    <div className="mx-auto max-w-[1440px] space-y-4">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="t-h1 hidden lg:block">投递确认</h1>
          <p className="mt-1 text-[13px] text-muted">
            这里是投递前的人工闸门：AI 只建议，你拍板。勾选岗位 → 一键投递 → 招呼语生成后按安全队列发送。
          </p>
        </div>
        <div className="flex items-center gap-1 rounded-full border border-card-border bg-card p-1" role="tablist" aria-label="确认队列分组">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'confirm'}
            onClick={() => setTab('confirm')}
            className={cn(
              'rounded-full px-3 py-1.5 text-xs font-semibold transition-soft',
              tab === 'confirm' ? 'bg-ink text-shell' : 'text-muted hover:text-foreground'
            )}
          >
            待确认生成（<AnimatedNumber value={jobs.length} />）
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'ready_to_send'}
            onClick={() => setTab('ready_to_send')}
            className={cn(
              'rounded-full px-3 py-1.5 text-xs font-semibold transition-soft',
              tab === 'ready_to_send' ? 'bg-ink text-shell' : 'text-muted hover:text-foreground'
            )}
          >
            待发送招呼语（<AnimatedNumber value={readyToSendJobs.length} />）
          </button>
        </div>
      </header>

      {notice && <Notice text={notice} onDismiss={() => setNotice('')} />}

      {workbench.today_day_off && (
        <div className="rise-in rounded-card border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-warning">
          今日为防检测随机休息日：发送已冻结，岗位全部保留在「待发送招呼语」（每天按配置概率随机抽取，模拟真人节奏）；明日 09:00 后自动恢复发送。
        </div>
      )}

      {tab === 'ready_to_send' ? (
        <section key="ready" className="rise-in rounded-module border border-card-border bg-card p-5">
          <div className="sticky-shadow-on-scroll sticky top-0 z-20 -mx-5 mb-3 rounded-t-module border-b border-card-border bg-shell/95 px-5 py-3 backdrop-blur">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-3">
                <span className="text-xs text-muted">
                  招呼语已生成并通过事实校验 <span className="font-semibold text-foreground tabular-nums">{filteredReadyToSend.length}</span> 个
                  {actionableSendSelected.length > 0 && <span className="ml-1 text-primary">· 已选 {actionableSendSelected.length}</span>}
                </span>
                {readyToSendJobs.length > 3 && (
                  <label className="relative block">
                    <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-muted" />
                    <input
                      value={sendQuery}
                      onChange={e => setSendQuery(e.target.value)}
                      placeholder="筛选公司、职位或招呼语…"
                      aria-label="筛选待发送岗位"
                      className="h-7 w-48 rounded-full border border-card-border bg-card pl-8 pr-3 text-xs outline-none focus:border-primary"
                    />
                  </label>
                )}
              </div>
              <div className="flex flex-wrap gap-2">
                <Button variant="secondary" size="sm" disabled={!filteredReadyToSend.length} onClick={() => setSendSelected(filteredReadyToSend.map(job => job.id))}>全选</Button>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={!filteredReadyToSend.length || !(workbench.send_quota?.remaining ?? 0)}
                  onClick={() => setSendSelected(filteredReadyToSend.slice(0, workbench.send_quota?.remaining ?? 0).map(job => job.id))}
                >
                  只选额度内（{Math.min(filteredReadyToSend.length, workbench.send_quota?.remaining ?? 0)}）
                </Button>
                <Button variant="secondary" size="sm" disabled={!actionableSendSelected.length} onClick={() => setSendSelected([])}>清空选择</Button>
                <Button size="sm" disabled={!actionableSendSelected.length} onClick={() => confirmDeliver(actionableSendSelected, true)} className="font-semibold transition-transform duration-200 ease-[cubic-bezier(.34,1.56,.64,1)] active:scale-[.94] active:rotate-[-1.5deg]">一键投递已选 {actionableSendSelected.length}（不重新生成）</Button>
              </div>
            </div>
          </div>
          {filteredReadyToSend.length === 0 ? (
            <EmptyState
              size="sm"
              icon={Send}
              title={readyToSendJobs.length ? '没有匹配的待发送岗位' : '暂无待发送岗位'}
              description={readyToSendJobs.length ? '试试清空搜索关键词。' : '在「待确认生成」里确认的岗位，生成招呼语后会出现在这里。'}
              action={readyToSendJobs.length ? <Button variant="secondary" size="sm" onClick={() => setSendQuery('')}>清空搜索</Button> : undefined}
            />
          ) : (
            <>
            <ul className="stagger space-y-3">
              {visibleReadyToSend.map(job => (
                <li key={job.id} className={cn(
                  'rounded-card border p-4 transition-soft',
                  sendSelected.includes(job.id) ? 'border-primary bg-accent-soft/40' : 'border-card-border bg-surface-hover'
                )}>
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <input
                          type="checkbox"
                          checked={sendSelected.includes(job.id)}
                          onChange={() => setSendSelected(prev => (prev.includes(job.id) ? prev.filter(id => id !== job.id) : [...prev, job.id]))}
                          aria-label={`选择岗位：${job.company} ${job.title}`}
                          className="h-4 w-4 accent-primary"
                        />
                        <span className="font-semibold text-foreground">{job.company}｜{job.title}</span>
                        <span className="text-xs text-muted tabular-nums">{job.score} 分</span>
                        {waitingDays(job) >= 2 && (
                          <span className={cn('text-xs', waitingDays(job) > 7 ? 'font-semibold text-warning' : 'text-muted')}>
                            已等待 {waitingDays(job)} 天
                          </span>
                        )}
                      </div>
                      <p className="mt-2 whitespace-pre-wrap text-sm leading-6 text-foreground">{job.greeting}</p>
                    </div>
                    <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                      <Button variant="secondary" size="sm" onClick={() => setSelectedJob(job)}>
                        <Eye className="mr-1.5 h-3.5 w-3.5" />详情
                      </Button>
                      <Button variant="secondary" size="sm" onClick={() => setEditingGreeting({ jobId: job.id, text: job.greeting || '' })}>
                        编辑招呼语
                      </Button>
                      <Button variant="ghost" size="icon" onClick={() => openRejectModal([job.id])} aria-label="放弃该岗位" title="放弃该岗位" className="text-muted hover:text-danger">
                        <XCircle className="h-4 w-4" />
                      </Button>
                    </div>
                  </div>
                  {editingGreeting?.jobId === job.id && (
                    <div className="mt-3 rounded-xl border border-card-border bg-card p-3">
                      <textarea
                        value={editingGreeting.text}
                        onChange={event => setEditingGreeting({ jobId: job.id, text: event.target.value })}
                        rows={4}
                        className="w-full rounded-lg border border-card-border bg-card px-3 py-2 text-sm leading-6 outline-none focus:border-primary"
                        aria-label={`编辑招呼语：${job.company}`}
                      />
                      <div className="mt-2 flex items-center justify-end gap-2">
                        <Button variant="secondary" size="sm" disabled={editSaving} onClick={() => setEditingGreeting(null)}>取消</Button>
                        <Button size="sm" disabled={editSaving} onClick={() => void saveGreetingEdit()}>
                          {editSaving ? '校验中…' : '保存（重新过事实校验）'}
                        </Button>
                      </div>
                    </div>
                  )}
                </li>
              ))}
            </ul>
            {sendTotalPages > 1 && (
              <div className="mt-4 flex items-center justify-center gap-2 text-xs text-muted">
                <Button variant="secondary" size="sm" disabled={safeSendPage === 0} onClick={() => setSendPage(Math.max(0, safeSendPage - 1))}>上一页</Button>
                <span className="tabular-nums">第 {safeSendPage + 1} / {sendTotalPages} 页 · 共 {filteredReadyToSend.length} 条</span>
                <Button variant="secondary" size="sm" disabled={safeSendPage >= sendTotalPages - 1} onClick={() => setSendPage(Math.min(sendTotalPages - 1, safeSendPage + 1))}>下一页</Button>
              </div>
            )}
            </>
          )}
        </section>
      ) : (
      <>
      {/* 批量操作栏：吸顶，滚动时始终可操作 */}
      <div className="sticky-shadow-on-scroll sticky top-0 z-30 rounded-card border border-card-border bg-shell/95 px-4 py-3 shadow-card backdrop-blur">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-muted">
              待确认 <span className="font-semibold text-foreground tabular-nums">{sorted.length}</span> 个
              {actionable.length > 0 && <span className="ml-1 text-primary">· 已选 {actionable.length}</span>}
            </span>
            <div className="flex items-center gap-1 rounded-full border border-card-border bg-card p-1">
              {QUICK_FILTERS.map(item => (
                <button
                  key={item.key}
                  type="button"
                  onClick={() => setQuickFilter(item.key)}
                  className={cn(
                    'rounded-full px-3 py-1 text-xs font-semibold transition-soft',
                    quickFilter === item.key ? 'bg-ink text-shell' : 'text-muted hover:text-foreground'
                  )}
                >
                  {item.label}
                </button>
              ))}
            </div>
            {workbench.send_errors && workbench.send_errors.length > 0 && (
              <span className="hidden text-xs text-warning md:inline">另有 {workbench.send_errors.length} 个发送失败岗位在岗位池待处理</span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="secondary" size="sm" disabled={!pageJobs.length} onClick={togglePageSelection}>
              {allPageSelected ? '取消本页' : '全选本页'}
            </Button>
            {sorted.length > pageJobs.length && (
              <Button variant="secondary" size="sm" className="hidden sm:inline-flex" onClick={() => setSelected(sorted.map(job => job.id))}>
                全选筛选（{sorted.length}）
              </Button>
            )}
            <Button variant="secondary" size="sm" disabled={!selected.length} onClick={() => setSelected([])}>清空</Button>
            <div ref={moreOpsRef} className="relative">
              <button
                type="button"
                aria-expanded={moreOpsOpen}
                onClick={() => setMoreOpsOpen(prev => !prev)}
                className="inline-flex h-8 items-center gap-1 rounded-control px-3 text-xs font-medium text-muted transition-soft hover:text-foreground"
              >
                更多操作
                <ChevronDown className={`h-3.5 w-3.5 transition-transform duration-150 ${moreOpsOpen ? 'rotate-180' : ''}`} aria-hidden />
              </button>
              {moreOpsOpen && (
                <div className="pop-in pop-origin-top absolute left-0 top-9 z-30 min-w-[190px] rounded-card border border-card-border bg-card p-1.5 shadow-pop">
                  <button
                    type="button"
                    onClick={() => { setMoreOpsOpen(false); requestStaleExit() }}
                    className="flex w-full items-center rounded-xl px-2.5 py-1.5 text-left text-xs text-warning transition-soft hover:bg-warning/10"
                  >
                    超 7 天过期退出
                  </button>
                  <button
                    type="button"
                    disabled={!actionable.length}
                    onClick={() => { setMoreOpsOpen(false); openRejectModal(actionable) }}
                    className="flex w-full items-center rounded-xl px-2.5 py-1.5 text-left text-xs text-danger transition-soft hover:bg-danger/10 disabled:opacity-40"
                  >
                    放弃已选 {actionable.length}
                  </button>
                </div>
              )}
            </div>
            <Button size="sm" className="w-full font-semibold transition-transform duration-200 ease-[cubic-bezier(.34,1.56,.64,1)] active:scale-[.94] active:rotate-[-1.5deg] sm:ml-auto sm:w-auto" disabled={!actionable.length} onClick={() => confirmDeliver(actionable)}>一键投递已选 {actionable.length}</Button>
            <Button size="sm" variant="secondary" className="hidden sm:inline-flex" disabled={!actionable.length} onClick={() => confirmDeliver(actionable, false, true)}>用Boss默认招呼语直接发送 {actionable.length}</Button>
          </div>
        </div>
      </div>

      <section className="rounded-module border border-card-border bg-card p-5">
        <JobFilterBar
          filters={filters}
          onChange={setFilters}
          onReset={() => setFilters({ ...EMPTY_JOB_FILTERS })}
          invalidSalary={hasInvalidSalaryRange(filters)}
        />
        {pageJobs.length > 0 && (
          <div className="mb-3 hidden items-center justify-between gap-2 text-[11px] text-muted-3 lg:flex">
            <div className="flex items-center gap-2">
              <Keyboard className="h-3.5 w-3.5" aria-hidden />
              <span>快捷分拣：<kbd className="rounded border border-card-border bg-surface-hover px-1 py-0.5 font-mono text-[10px]">J</kbd>/<kbd className="rounded border border-card-border bg-surface-hover px-1 py-0.5 font-mono text-[10px]">K</kbd> 切换 · <kbd className="rounded border border-card-border bg-surface-hover px-1 py-0.5 font-mono text-[10px]">Space</kbd> 勾选 · <kbd className="rounded border border-card-border bg-surface-hover px-1 py-0.5 font-mono text-[10px]">Enter</kbd> 弹窗 · <kbd className="rounded border border-card-border bg-surface-hover px-1 py-0.5 font-mono text-[10px]">A</kbd> 批量生成 · <kbd className="rounded border border-card-border bg-surface-hover px-1 py-0.5 font-mono text-[10px]">R</kbd> 放弃当前</span>
            </div>
            <div className="hidden items-center gap-0.5 rounded-full border border-card-border bg-surface-hover p-0.5 xl:inline-flex" role="group" aria-label="视图切换">
              <button
                type="button"
                onClick={() => changeViewMode('split')}
                className={cn(
                  'inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-medium transition-soft',
                  viewMode === 'split' ? 'bg-card text-foreground shadow-sm' : 'text-muted hover:text-foreground',
                )}
              >
                <Columns2 className="h-3 w-3" />
                双栏分拣
              </button>
              <button
                type="button"
                onClick={() => changeViewMode('grid')}
                className={cn(
                  'inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-medium transition-soft',
                  viewMode === 'grid' ? 'bg-card text-foreground shadow-sm' : 'text-muted hover:text-foreground',
                )}
              >
                <LayoutGrid className="h-3 w-3" />
                卡片网格
              </button>
            </div>
          </div>
        )}
        {pageJobs.length ? (
          <>
            <div className={cn(viewMode === 'split' && 'xl:grid xl:grid-cols-[minmax(0,440px)_minmax(0,1fr)] xl:items-start xl:gap-5')}>
              <div
                ref={flipRef}
                className={cn(
                  'stagger grid grid-cols-1 gap-3',
                  viewMode === 'split' ? 'lg:grid-cols-2 xl:grid-cols-1' : 'lg:grid-cols-2',
                )}
              >
                {pageJobs.map((job, idx) => (
                  <JobActionCard
                    flipId={job.id}
                    key={job.id}
                    job={job}
                    selected={selected.includes(job.id)}
                    focused={focusedIndex === idx}
                    onFocus={() => setFocusedIndex(idx)}
                    onToggle={() => {
                      setFocusedIndex(idx)
                      setSelected(prev => (prev.includes(job.id) ? prev.filter(id => id !== job.id) : [...prev, job.id]))
                    }}
                    onDetail={() => { setFocusedIndex(idx); setSelectedJob(job) }}
                    onReject={() => openRejectModal([job.id])}
                  />
                ))}
              </div>
              {viewMode === 'split' && (() => {
                const activeJob = pageJobs[Math.max(0, Math.min(focusedIndex, pageJobs.length - 1))] || null
                return (
                  <JobPreviewPane
                    job={activeJob}
                    selected={Boolean(activeJob && selected.includes(activeJob.id))}
                    onToggleSelect={() => {
                      if (!activeJob) return
                      setSelected(prev => (prev.includes(activeJob.id) ? prev.filter(id => id !== activeJob.id) : [...prev, activeJob.id]))
                    }}
                    onDeliverSingle={() => {
                      if (!activeJob) return
                      confirmDeliver([activeJob.id])
                    }}
                    onOpenFullModal={() => {
                      if (!activeJob) return
                      setSelectedJob(activeJob)
                    }}
                    onReject={() => {
                      if (!activeJob) return
                      openRejectModal([activeJob.id])
                    }}
                  />
                )
              })()}
            </div>
            {totalPages > 1 && (
              <div className="mt-4 flex items-center justify-center gap-2 text-xs text-muted">
                <Button variant="secondary" size="sm" disabled={safePage === 0} onClick={() => setPage(safePage - 1)}>上一页</Button>
                <span className="tabular-nums">第 {safePage + 1} / {totalPages} 页 · 共 {sorted.length} 个</span>
                <Button variant="secondary" size="sm" disabled={safePage >= totalPages - 1} onClick={() => setPage(safePage + 1)}>下一页</Button>
              </div>
            )}
          </>
        ) : jobs.length ? (
          <EmptyState
            size="sm"
            icon={Filter}
            title="没有符合当前条件的岗位"
            action={
              <Button variant="secondary" size="sm" onClick={() => { setFilters({ ...EMPTY_JOB_FILTERS }); setQuickFilter('all') }}>重置筛选</Button>
            }
          />
        ) : hasActiveJobFilters(filters) ? (
          <EmptyState
            size="sm"
            icon={Filter}
            title="没有符合筛选条件的岗位"
            action={
              <Button variant="secondary" size="sm" onClick={() => { setFilters({ ...EMPTY_JOB_FILTERS }); setQuickFilter('all') }}>重置筛选</Button>
            }
          />
        ) : (
          <EmptyState
            size="sm"
            icon={Inbox}
            title="暂无待确认岗位"
            description="新一轮采集评分完成后，过线岗位会出现在这里等你拍板。"
          />
        )}
      </section>
      </>
      )}

      {selectedJob && <JobDetailModal job={selectedJob} onClose={() => setSelectedJob(null)} onMutated={() => void refresh()} />}

      <BatchConfirmDialog
        open={Boolean(batchTarget && batchTarget.ids.length > 0)}
        jobs={batchJobs}
        quotaRemaining={workbench.send_quota?.remaining ?? 0}
        submitting={batchSubmitting}
        generateOnly={Boolean(batchTarget && !batchTarget.directSend && !batchTarget.bossDefault)}
        bossDefault={batchTarget?.bossDefault}
        onConfirm={() => void runBatchDeliver()}
        onClose={() => { if (!batchSubmitting) setBatchTarget(null) }}
      />

      <ConfirmDialog
        open={staleExitTarget !== null}
        onClose={() => { if (!modalBusy) setStaleExitTarget(null) }}
        onConfirm={() => void confirmStaleExit()}
        title={`超 7 天过期退出（${staleExitTarget?.length ?? 0} 个）？`}
        description="将把手选的超 7 天岗位移出确认队列（状态变为「超期退出」），后续仍可随时在岗位池重新激活。"
        confirmLabel="确认退出"
        busy={modalBusy}
      />

      <Modal
        open={rejectModal !== null}
        onClose={() => { if (!modalBusy) setRejectModal(null) }}
        title={`放弃这 ${rejectModal?.ids.length ?? 0} 个岗位？`}
        closeOnBackdrop={!modalBusy}
        closeOnEscape={!modalBusy}
        maxWidthClass="max-w-md"
        footer={
          <>
            <Button variant="secondary" size="sm" disabled={modalBusy} onClick={() => setRejectModal(null)}>取消</Button>
            <Button variant="destructive" size="sm" disabled={modalBusy} onClick={() => void confirmReject()}>
              {modalBusy ? '处理中…' : '确认放弃'}
            </Button>
          </>
        }
      >
        {rejectModal && (
          <div className="space-y-3 text-sm text-muted">
            <p>放弃后岗位状态将变为「已放弃」，不会发送任何消息。</p>
            {rejectModal.companies.length > 0 && (
              <label className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-card-border bg-surface-hover p-3 text-xs text-foreground">
                <input
                  type="checkbox"
                  checked={rejectModal.blockCompanies}
                  onChange={e => setRejectModal(prev => (prev ? { ...prev, blockCompanies: e.target.checked } : null))}
                  className="mt-0.5 h-4 w-4 accent-primary"
                />
                <span>
                  同时将{' '}
                  <strong className="font-semibold">
                    {rejectModal.companies.length <= 3
                      ? rejectModal.companies.join('、')
                      : `${rejectModal.companies.slice(0, 3).join('、')} 等 ${rejectModal.companies.length} 家公司`}
                  </strong>{' '}
                  加入公司黑名单（此后新采集岗位会被自动预筛过滤）
                </span>
              </label>
            )}
          </div>
        )}
      </Modal>
    </div>
  )
}
