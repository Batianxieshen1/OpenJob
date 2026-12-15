import { useFlip } from "@/hooks/useFlip"
import { AnimatedNumber } from "@/components/ui/AnimatedNumber"
import { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { ChevronDown, Filter, Inbox, Send } from 'lucide-react'
import { useDashboard, type Job } from '@/hooks/useDashboard'
import { useDebouncedValue, EMPTY_JOB_FILTERS, hasActiveJobFilters, hasInvalidSalaryRange, filterJobs, type JobFilters } from '@/lib/jobFilters'
import { Button } from '@/components/ui/button'
import { JobFilterBar } from '@/components/jobs/JobFilterBar'
import { JobActionCard, JobDetailModal, waitingDays } from '@/components/jobs/JobCards'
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
  jobs, quotaRemaining, submitting, generateOnly, bossDefault, onConfirm, onClose,
}: {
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

  return createPortal(
    <div className="overlay-in veil fixed inset-0 z-[90] flex items-center justify-center p-4 backdrop-blur-sm" onMouseDown={e => { if (e.target === e.currentTarget && !submitting) onClose() }}>
      <div role="dialog" aria-modal="true" aria-label="批量确认" className="pop-in w-full max-w-lg rounded-overlay border border-card-border bg-card p-6 shadow-pop">
        <h3 className="t-h2">{bossDefault ? '用 Boss 默认招呼语直接发送' : generateOnly ? '批量生成招呼语' : '批量确认发送'}</h3>
        {bossDefault ? (
          <>
            <ul className="mt-4 space-y-2 text-sm">
              <li>本次将为 <span className="font-semibold text-primary tabular-nums">{total}</span> 个岗位直接发送——<span className="font-semibold">不生成任何定制文案</span></li>
              <li>发送内容：你在 <span className="font-semibold">Boss 直聘账号里设置的默认招呼语</span>（OpenJob 只负责点发送，不读取、不修改这条文案）</li>
              <li>安全纪律不变：时间窗 / 每日额度 / 发送间隔 / 页面额度照常生效</li>
              <li>今日剩余发送额度：<span className="tabular-nums">{quotaRemaining}</span> 条{total > quotaRemaining && <span className="ml-1 text-warning">（超出部分明日时间窗自动续发）</span>}</li>
            </ul>
            <p className="mt-4 rounded-xl border border-primary/30 bg-accent-soft px-3 py-2 text-xs text-primary">
              提示：Boss 默认招呼语对首次沟通的岗位有效；若某岗位输入框没有预填文案（多半已沟通过），该条会标记失败并保留，可改用定制招呼语。
            </p>
            <div className="mt-5 flex justify-end gap-2">
              <Button variant="secondary" size="sm" disabled={submitting} onClick={onClose}>再看看</Button>
              <Button variant="destructive" size="sm" data-deliver-btn disabled={submitting} onClick={onConfirm}>
                {submitting ? '提交中…' : `确认直接发送 ${total} 条`}
              </Button>
            </div>
          </>
        ) : generateOnly ? (
          <>
            <ul className="mt-4 space-y-2 text-sm">
              <li>本次将为 <span className="font-semibold text-primary tabular-nums">{total}</span> 个岗位生成招呼语（<span className="font-semibold">只生成，不发送</span>）</li>
              <li>平台分布：{Object.entries(platformCounts).map(([p, n]) => `${platformLabel[p] || p} ${n}`).join('，') || '-'}</li>
              <li>生成后全部停在「待发送招呼语」等你逐条审阅，你确认后才会进入发送队列</li>
              <li>已过事实校验：<span className="font-semibold text-success tabular-nums">{verified}</span> 条；无招呼语将现场生成：<span className="tabular-nums">{noGreeting}</span> 条；需人工检查：<span className={cn('tabular-nums', needCheck > 0 && 'font-semibold text-warning')}>{needCheck}</span> 条</li>
              <li>今日剩余发送额度：<span className="tabular-nums">{quotaRemaining}</span> 条（发送阶段另受时间窗与每日上限约束）</li>
            </ul>
            <p className="mt-4 rounded-xl border border-primary/30 bg-accent-soft px-3 py-2 text-xs text-primary">
              两段式流程：本步只生成不发送 → 到「待发送招呼语」逐条审阅 → 满意后点「一键投递（不重新生成）」进入发送队列。
            </p>
            <div className="mt-5 flex justify-end gap-2">
              <Button variant="secondary" size="sm" disabled={submitting} onClick={onClose}>再看看</Button>
              <Button
                size="sm"
                data-deliver-btn
                disabled={submitting}
                onClick={onConfirm}
                className="transition-transform duration-200 ease-[cubic-bezier(.34,1.56,.64,1)] active:scale-[.94] active:rotate-[-1.5deg]"
              >
                {submitting ? '提交中…' : `确认生成 ${total} 条招呼语`}
              </Button>
            </div>
          </>
        ) : (
          <>
            <ul className="mt-4 space-y-2 text-sm">
              <li>本次将发送 <span className="font-semibold text-primary tabular-nums">{total}</span> 条已审阅的招呼语</li>
              <li>平台分布：{Object.entries(platformCounts).map(([p, n]) => `${platformLabel[p] || p} ${n}`).join('，') || '-'}</li>
              <li>已过事实校验：<span className="font-semibold text-success tabular-nums">{verified}</span> 条</li>
              <li>今日剩余发送额度：<span className="tabular-nums">{quotaRemaining}</span> 条{total > quotaRemaining && <span className="ml-1 text-warning">（超出部分明日时间窗自动续发）</span>}</li>
            </ul>
            <p className="mt-4 rounded-xl border border-warning/30 bg-warning/10 px-3 py-2 text-xs text-warning">
              ⚠ 发送后不可自动撤回：招呼语会按安全队列（时间窗/间隔/每日上限）逐条发出，请确认所选岗位均为你真实想投的。
            </p>
            <div className="mt-5 flex justify-end gap-2">
              <Button variant="secondary" size="sm" disabled={submitting} onClick={onClose}>再看看</Button>
              <Button variant="destructive" size="sm" data-deliver-btn disabled={submitting} onClick={onConfirm}>
                {submitting ? '提交中…' : `确认发送 ${total} 条招呼语`}
              </Button>
            </div>
          </>
        )}
      </div>
    </div>,
    document.body,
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
  const [selected, setSelected] = useState<string[]>([])
  const [filters, setFilters] = useState<JobFilters>({ ...EMPTY_JOB_FILTERS })
  const [notice, setNotice] = useState('')
  const [selectedJob, setSelectedJob] = useState<Job | null>(null)
  const [quickFilter, setQuickFilter] = useState<QuickFilter>('all')
  const [page, setPage] = useState(0)
  const [batchTarget, setBatchTarget] = useState<{ ids: string[]; directSend: boolean; bossDefault?: boolean } | null>(null)
  const [batchSubmitting, setBatchSubmitting] = useState(false)

  const [tab, setTab] = useState<'confirm' | 'ready_to_send'>('confirm')
  const [sendSelected, setSendSelected] = useState<string[]>([])
  const [sendPage, setSendPage] = useState(0)
  const SEND_PAGE_SIZE = 15
  const [editingGreeting, setEditingGreeting] = useState<{ jobId: string; text: string } | null>(null)
  const [editSaving, setEditSaving] = useState(false)
  const debouncedQuery = useDebouncedValue(filters.query, 250)

  const readyToSendJobs = workbench.pending_greetings || []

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
  const actionable = useMemo(() => selected.filter(id => filtered.some(job => job.id === id)), [selected, filtered])

  useEffect(() => {
    setSelected(prev => prev.filter(id => jobs.some(job => job.id === id)))
  }, [jobs])

  useEffect(() => {
    setPage(0)
  }, [quickFilter, filters])

  const confirmDeliver = async (ids: string[], directSend = false, bossDefault = false) => {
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
      if (!res.ok) {
        const data = await res.json().catch(() => ({}))
        throw new Error(data.error || '投递失败')
      }
      setSelected(prev => prev.filter(id => !ids.includes(id)))
      setSendSelected([])
      await refresh()
      setNotice(
        bossDefault
          ? `已把 ${ids.length} 个岗位加入发送队列（不生成任何定制文案，发送时直接确认你在 Boss 账号里设置的默认招呼语；时间窗/额度/间隔纪律不变）。`
          : directSend
          ? `已把 ${ids.length} 个岗位加入发送队列（招呼语不重新生成，按安全队列直接发送）。`
          : `已生成 ${ids.length} 个岗位的招呼语，全部停在「待发送招呼语」等你审阅；确认后才会发送（本步未发送任何内容）。`
      )
      if (btnBox) {
        spawnDeliverBurst(btnBox.left + btnBox.width / 2, btnBox.top + btnBox.height / 2)
        spawnDeliverSeal(btnBox.left + btnBox.width / 2, btnBox.top + btnBox.height / 2)
      }
    } catch (err) {
      setNotice(err instanceof Error ? err.message : '投递失败')
    } finally {
      setBatchSubmitting(false)
      setBatchTarget(null)
    }
  }

  const staleExitOverdue = async () => {
    const overdueIds = jobs.filter(job => selected.includes(job.id) && waitingDays(job) > 7)
    if (!overdueIds.length) {
      setNotice('已选岗位中没有等待超过 7 天的岗位。')
      return
    }
    if (!window.confirm(`过期退出会把手选的 ${overdueIds.length} 个超 7 天岗位移出确认队列（状态变为「超期退出」，可随时重新激活）。继续吗？`)) return
    try {
      const res = await fetch('/api/jobs/stale-exit', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ job_ids: overdueIds.map(job => job.id) }),
      })
      const payload = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(payload.error || '过期退出失败')
      setSelected([])
      await refresh()
      const skipped = Array.isArray(payload?.data?.skipped) ? payload.data.skipped.length : 0
      setNotice(`已过期退出 ${payload?.data?.stale_count ?? overdueIds.length} 个岗位${skipped ? `，${skipped} 个因状态不允许被跳过` : ''}。`)
    } catch (err) {
      setNotice(err instanceof Error ? err.message : '过期退出失败')
    }
  }

  const rejectSelected = async (ids: string[]) => {
    if (!ids.length) return
    if (!window.confirm(`确定放弃这 ${ids.length} 个岗位吗？`)) return
    const companies = [...new Set(jobs.filter(job => ids.includes(job.id)).map(job => job.company).filter(Boolean))]
    let blockCompanies: string[] = []
    if (companies.length) {
      const label = companies.length <= 3 ? companies.join('、') : `${companies.slice(0, 3).join('、')} 等 ${companies.length} 家`
      if (window.confirm(`是否将 ${label} 加入公司黑名单？此后新岗位会被自动预筛过滤。`)) {
        blockCompanies = companies
      }
    }
    try {
      const res = await fetch('/api/workbench/reject', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ job_ids: ids, block_companies: blockCompanies }),
      })
      if (!res.ok) {
        const data = await res.json().catch(() => ({}))
        throw new Error(data.error || '放弃失败')
      }
      setSelected(prev => prev.filter(id => !ids.includes(id)))
      await refresh()
      setNotice(blockCompanies.length ? `已放弃 ${ids.length} 个岗位，${blockCompanies.length} 家公司已加入黑名单。` : `已放弃 ${ids.length} 个岗位。`)
    } catch (err) {
      setNotice(err instanceof Error ? err.message : '放弃失败')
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
      const res = await fetch(`/api/jobs/${editingGreeting.jobId}/greeting`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ greeting: text }),
      })
      const payload = await res.json()
      if (!res.ok) {
        const issues = payload?.error?.details?.issues as string[] | undefined
        throw new Error(issues?.length ? `${payload.error.message}：${issues[0]}` : payload?.error?.message || '保存失败')
      }
      setEditingGreeting(null)
      await refresh()
      setNotice('招呼语已保存并通过事实校验。')
    } catch (err) {
      setNotice(err instanceof Error ? err.message : '保存失败')
    } finally {
      setEditSaving(false)
    }
  }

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
        <div className="flex items-center gap-1 rounded-full border border-card-border bg-card p-1">
          <button
            type="button"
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

      {notice && <Notice text={notice} />}

      {workbench.today_day_off && (
        <div className="rise-in rounded-card border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-warning">
          🎲 今日为防检测随机休息日：发送已冻结，岗位全部保留在「待发送招呼语」（每天 5% 概率随机抽取，模拟真人节奏）；明日 09:00 后自动恢复发送。
        </div>
      )}

      {tab === 'ready_to_send' ? (
        <section key="ready" className="rise-in rounded-module border border-card-border bg-card p-5">
          <div className="sticky-shadow-on-scroll sticky top-0 z-20 -mx-5 mb-3 rounded-t-module border-b border-card-border bg-shell/95 px-5 py-3 backdrop-blur">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <span className="text-xs text-muted">
                招呼语已生成并通过事实校验的岗位 <span className="font-semibold text-foreground tabular-nums">{readyToSendJobs.length}</span> 个，等待进入发送队列
                {sendSelected.length > 0 && <span className="ml-1 text-primary">· 已选 {sendSelected.length}</span>}
              </span>
              <div className="flex gap-2">
                <Button variant="secondary" size="sm" disabled={!readyToSendJobs.length} onClick={() => setSendSelected(readyToSendJobs.map(job => job.id))}>全选</Button>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={!readyToSendJobs.length || !(workbench.send_quota?.remaining ?? 0)}
                  onClick={() => setSendSelected(readyToSendJobs.slice(0, workbench.send_quota?.remaining ?? 0).map(job => job.id))}
                >
                  只选额度内（{Math.min(readyToSendJobs.length, workbench.send_quota?.remaining ?? 0)}）
                </Button>
                <Button variant="secondary" size="sm" disabled={!sendSelected.length} onClick={() => setSendSelected([])}>清空选择</Button>
                <Button size="sm" disabled={!sendSelected.length} onClick={() => confirmDeliver(sendSelected, true)} className="font-semibold transition-transform duration-200 ease-[cubic-bezier(.34,1.56,.64,1)] active:scale-[.94] active:rotate-[-1.5deg]">一键投递已选 {sendSelected.length}（不重新生成）</Button>
              </div>
            </div>
          </div>
          {readyToSendJobs.length === 0 ? (
            <EmptyState
              size="sm"
              icon={Send}
              title="暂无待发送岗位"
              description="在「待确认生成」里确认的岗位，生成招呼语后会出现在这里。"
            />
          ) : (
            <>
            <ul className="stagger space-y-3">
              {readyToSendJobs.slice(sendPage * SEND_PAGE_SIZE, (sendPage + 1) * SEND_PAGE_SIZE).map(job => (
                <li key={job.id} className={cn(
                  'rounded-card border p-4 transition-soft',
                  sendSelected.includes(job.id) ? 'border-primary bg-accent-soft/40' : 'border-card-border bg-surface-hover'
                )}>
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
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
                    <Button variant="secondary" size="sm" onClick={() => setEditingGreeting({ jobId: job.id, text: job.greeting || '' })}>
                      编辑招呼语
                    </Button>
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
            {readyToSendJobs.length > SEND_PAGE_SIZE && (
              <div className="mt-4 flex items-center justify-center gap-2 text-xs text-muted">
                <Button variant="secondary" size="sm" disabled={sendPage === 0} onClick={() => setSendPage(p => Math.max(0, p - 1))}>上一页</Button>
                <span className="tabular-nums">第 {sendPage + 1} / {Math.ceil(readyToSendJobs.length / SEND_PAGE_SIZE)} 页 · 共 {readyToSendJobs.length} 条</span>
                <Button variant="secondary" size="sm" disabled={sendPage >= Math.ceil(readyToSendJobs.length / SEND_PAGE_SIZE) - 1} onClick={() => setSendPage(p => p + 1)}>下一页</Button>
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
              待确认 <span className="font-semibold text-foreground tabular-nums">{jobs.length}</span> 个
              {selected.length > 0 && <span className="ml-1 text-primary">· 已选 {selected.length}</span>}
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
            <Button variant="secondary" size="sm" onClick={() => setSelected(filtered.map(job => job.id))}>全选本页结果</Button>
            <Button variant="secondary" size="sm" disabled={!selected.length} onClick={() => setSelected([])}>清空</Button>
            <div className="relative">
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
                    onClick={() => { setMoreOpsOpen(false); staleExitOverdue() }}
                    className="flex w-full items-center rounded-xl px-2.5 py-1.5 text-left text-xs text-warning transition-soft hover:bg-warning/10"
                  >
                    超 7 天过期退出
                  </button>
                  <button
                    type="button"
                    onClick={() => { setMoreOpsOpen(false); rejectSelected(actionable) }}
                    className="flex w-full items-center rounded-xl px-2.5 py-1.5 text-left text-xs text-danger transition-soft hover:bg-danger/10"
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
        {pageJobs.length ? (
          <>
            <div ref={flipRef} className="stagger grid grid-cols-1 gap-3 lg:grid-cols-2">
              {pageJobs.map(job => (
                <JobActionCard
                  flipId={job.id}
                  key={job.id}
                  job={job}
                  selected={selected.includes(job.id)}
                  onToggle={() => setSelected(prev => (prev.includes(job.id) ? prev.filter(id => id !== job.id) : [...prev, job.id]))}
                  onDetail={() => setSelectedJob(job)}
                  onReject={() => rejectSelected([job.id])}
                />
              ))}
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

      {selectedJob && <JobDetailModal job={selectedJob} onClose={() => setSelectedJob(null)} />}
      {batchTarget && batchTarget.ids.length > 0 && (
        <BatchConfirmDialog
          jobs={jobs.filter(job => batchTarget.ids.includes(job.id))}
          quotaRemaining={workbench.send_quota?.remaining ?? 0}
          submitting={batchSubmitting}
          generateOnly={!batchTarget.directSend && !batchTarget.bossDefault}
          bossDefault={batchTarget.bossDefault}
          onConfirm={runBatchDeliver}
          onClose={() => { if (!batchSubmitting) setBatchTarget(null) }}
        />
      )}
    </div>
  )
}
