import { humanizeScoreReason } from "@/lib/format"
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Eye, ExternalLink, XCircle, CheckCircle2, History, MessageCircle, Building2, FileText, ChevronDown, BookOpen } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Modal } from '@/components/ui/Modal'
import { InterviewPrepModal } from '@/components/jobs/InterviewPrepModal'
import { useToast } from '@/components/ui/ToastProvider'
import { extractApiError } from '@/lib/api'
import { CompanyAvatar } from '@/components/jobs/CompanyAvatar'
import { HrAvatar } from '@/components/jobs/HrAvatar'
import { parseUtc, formatUtcTime } from "@/lib/datetime"
import { getActionLabel, getStatusLabel } from '@/lib/status'
import type { Job } from '@/hooks/useDashboard'

export function jobSubtitle(job: Job) {
  const parts = [
    job.city || '城市未知',
    job.salary || '薪资面议',
    job.education || '学历未识别',
    job.recruitment_type === 'campus' ? '校招' : job.recruitment_type === 'experienced' ? '社招' : '',
  ]
  return parts.filter(Boolean).join(' · ')
}

function InfoBlock({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-2xl border border-card-border bg-surface-hover p-4">
      <div className="text-xs text-muted">{label}</div>
      <div className="mt-1 font-semibold text-foreground">{value}</div>
    </div>
  )
}

/** HR 画像块：头像+姓名/职位/活跃 + 本地沟通台账（conversations 聚合，零采集） */
function HrInfoBlock({ job }: { job: Job }) {
  const [stats, setStats] = useState<{ messages: number; last_at: string | null } | null>(null)
  useEffect(() => {
    if (!job.hr_name || !job.company) return
    let cancelled = false
    fetch(`/api/hr-stats?company=${encodeURIComponent(job.company)}&hr_name=${encodeURIComponent(job.hr_name)}`, { cache: 'no-store' })
      .then(res => (res.ok ? res.json() : null))
      .then(data => { if (!cancelled && data && typeof data.messages === 'number') setStats(data) })
      .catch(() => {})
    return () => { cancelled = true }
  }, [job.company, job.hr_name])

  return (
    <div className="rounded-2xl border border-card-border bg-surface-hover p-4">
      <div className="flex items-center gap-3">
        <HrAvatar company={job.company} hrName={job.hr_name} avatarPath={job.hr_avatar_path} size={36} />
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-semibold text-foreground">
            {job.hr_name || '招聘者未识别'}
            {job.hr_title && <span className="ml-1.5 text-xs font-normal text-muted">{job.hr_title}</span>}
          </div>
          <div className="mt-0.5 text-xs text-muted">
            {job.hr_active ? `采集时状态：${job.hr_active}` : '活跃度未知'}
            {stats && stats.messages > 0 && (
              <span className="ml-2 font-semibold text-success">
                已沟通 {stats.messages} 条 · 最近 {stats.last_at ? stats.last_at.slice(5, 10).replace('-', '/') : ''}
              </span>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

interface TimelineItem {
  id: number
  action: string
  detail: string
  created_at: string
}

/** A1 回流摘要块：回复次数 + 最新摘要 + 手动兜底标记 */
function ReplySummaryBlock({ job }: { job: Job }) {
  const count = Number(job.reply_count || 0)
  return (
    <div className="mt-4 rounded-2xl border border-card-border bg-surface-hover p-4">
      <div className="flex items-center justify-between gap-3">
        <div className="text-sm font-semibold">
          <MessageCircle className="mr-1.5 inline h-4 w-4 text-success" />
          HR 回复{count > 0 ? <span className="ml-1 text-success tabular-nums">×{count}</span> : <span className="ml-2 text-xs font-normal text-muted">暂无回复记录</span>}
        </div>
        {job.replied_at && <span className="text-xs text-muted">首响 {formatUtcTime(job.replied_at)}</span>}
      </div>
      {job.last_reply_snippet && (
        <p className="mt-2 line-clamp-2 text-sm leading-6 text-muted">“{job.last_reply_snippet}”</p>
      )}
    </div>
  )
}

/** A2 事件时间线：岗位从采集到终态的全部动作，每步带时间戳与操作者 */
function HistoryTimeline({ jobId }: { jobId: string }) {
  const [items, setItems] = useState<TimelineItem[] | null>(null)
  useEffect(() => {
    let cancelled = false
    fetch(`/api/jobs/${jobId}`, { cache: 'no-store' })
      .then(res => (res.ok ? res.json() : Promise.reject(new Error('加载失败'))))
      .then((data: { history?: TimelineItem[] }) => { if (!cancelled) setItems(data.history || []) })
      .catch(() => { if (!cancelled) setItems([]) })
    return () => { cancelled = true }
  }, [jobId])
  if (!items) return <p className="mt-2 text-xs text-muted">时间线加载中…</p>
  if (!items.length) return <p className="mt-2 text-xs text-muted">暂无事件记录。</p>
  return (
    <ol className="mt-3 space-y-2.5">
      {items.map(item => (
        <li key={item.id} className="flex gap-3">
          <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-primary/70" aria-hidden />
          <div className="min-w-0">
            <div className="text-sm font-medium text-foreground">
              {getActionLabel(item.action)}
              <span className="ml-2 text-xs font-normal text-muted tabular-nums">
                {formatUtcTime(item.created_at)}
              </span>
            </div>
            {item.detail && <p className="mt-0.5 line-clamp-2 text-xs leading-5 text-muted">{item.detail}</p>}
          </div>
        </li>
      ))}
    </ol>
  )
}

/** A2 手动流转：按当前状态给出合法的下一步按钮，非法迁移由后端 409 拒绝 */
const TRANSITION_OPTIONS: Record<string, Array<{ status: string; label: string; reason?: boolean }>> = {
  replied: [
    { status: 'interview', label: '约面试' },
    { status: 'hr_rejected', label: 'HR 拒绝' },
    { status: 'closed', label: '关闭', reason: true },
  ],
  interview: [
    { status: 'offer', label: '拿 Offer' },
    { status: 'hr_rejected', label: 'HR 拒绝' },
    { status: 'closed', label: '关闭', reason: true },
  ],
  offer: [{ status: 'closed', label: '关闭', reason: true }],
  hr_rejected: [{ status: 'closed', label: '关闭', reason: true }],
  stale: [{ status: 'ready', label: '重新激活' }],
  error: [
    { status: 'approved', label: '移回待发送' },
    { status: 'closed', label: '关闭', reason: true },
  ],
}

function TransitionButtons({ job, onDone }: { job: Job; onDone: () => void }) {
  const { toast } = useToast()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [pendingReasonTarget, setPendingReasonTarget] = useState<{ status: string; label: string } | null>(null)
  const [reasonText, setReasonText] = useState('')
  const options = TRANSITION_OPTIONS[job.status] || []
  if (!options.length) return null

  const submitTransition = async (target: { status: string; label: string }, reason = '') => {
    setBusy(true)
    setError('')
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(job.id)}/transition`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status: target.status, reason }),
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok) throw new Error(extractApiError(payload, '流转失败'))
      setPendingReasonTarget(null)
      setReasonText('')
      toast({ title: `已更新状态：${target.label}`, tone: 'success' })
      onDone()
    } catch (err) {
      const msg = err instanceof Error ? err.message : '流转失败'
      setError(msg)
      toast({ title: '状态更新失败', description: msg, tone: 'error' })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mt-3">
      <div className="flex flex-wrap gap-2">
        {options.map(option => (
          <Button
            key={option.status}
            variant="secondary"
            size="sm"
            disabled={busy}
            onClick={() => {
              if (option.reason) {
                setPendingReasonTarget(option)
                setReasonText('')
                setError('')
              } else {
                void submitTransition(option)
              }
            }}
          >
            {option.label}
          </Button>
        ))}
      </div>
      {pendingReasonTarget && (
        <div className="mt-2.5 rounded-2xl border border-card-border bg-surface-hover p-3">
          <label htmlFor={`close-reason-${job.id}`} className="block text-xs font-semibold text-foreground">
            {pendingReasonTarget.label}原因（可选，方便日后复盘）
          </label>
          <div className="mt-2 flex flex-wrap gap-2">
            <input
              id={`close-reason-${job.id}`}
              value={reasonText}
              onChange={e => setReasonText(e.target.value)}
              onKeyDown={e => { if (e.key === 'Enter' && !busy) void submitTransition(pendingReasonTarget, reasonText.trim()) }}
              placeholder="例如：岗位已招满 / 薪资不匹配"
              className="h-8 min-w-0 flex-1 rounded-control border border-card-border bg-card px-2.5 text-xs text-foreground outline-none focus:border-primary"
            />
            <Button size="sm" disabled={busy} onClick={() => void submitTransition(pendingReasonTarget, reasonText.trim())}>
              {busy ? '提交中…' : `确认${pendingReasonTarget.label}`}
            </Button>
            <Button variant="secondary" size="sm" disabled={busy} onClick={() => setPendingReasonTarget(null)}>取消</Button>
          </div>
        </div>
      )}
      {error && <p className="mt-2 text-xs text-danger">{error}</p>}
    </div>
  )
}

/** 福利核验：输入福利关键词，逐个到 JD 原文里找证据 */
function WelfareVerifyBlock({ jobId, jd }: { jobId: string; jd: string }) {
  const [welfare, setWelfare] = useState('')
  const [results, setResults] = useState<{ keyword: string; found: boolean; evidence: string }[] | null>(null)
  const [checking, setChecking] = useState(false)

  const verify = async () => {
    if (!welfare.trim()) return
    setChecking(true)
    try {
      const res = await fetch(`/api/jobs/${jobId}/verify-welfare?welfare=${encodeURIComponent(welfare.trim())}`)
      const data = await res.json()
      setResults(res.ok ? data.results : null)
    } catch {
      setResults(null)
    } finally {
      setChecking(false)
    }
  }

  if (!jd.trim()) return null
  return (
    <div className="mt-4 rounded-2xl border border-card-border bg-surface-hover p-4">
      <div className="text-sm font-semibold">福利核验</div>
      <p className="mt-1 text-xs text-muted">标签可能不真实。输入福利关键词（逗号分隔），逐个到 JD 原文里找证据。</p>
      <div className="mt-2 flex gap-2">
        <input
          value={welfare}
          onChange={event => setWelfare(event.target.value)}
          onKeyDown={event => { if (event.key === 'Enter') void verify() }}
          placeholder="如：五险一金,双休,转正"
          aria-label="福利关键词"
          className="h-9 min-w-0 flex-1 rounded-control border border-card-border bg-card px-3 text-sm text-foreground outline-none placeholder:text-muted focus:border-primary"
        />
        <Button variant="secondary" size="sm" onClick={() => void verify()} disabled={checking}>
          {checking ? '核验中…' : '核验'}
        </Button>
      </div>
      {results && (
        <ul className="mt-3 space-y-1.5 text-xs">
          {results.map(r => (
            <li key={r.keyword} className="leading-5">
              <span className={r.found ? 'font-semibold text-success' : 'font-semibold text-danger'}>
                {r.found ? '✓ 有据' : '✗ 无原文'}
              </span>
              <span className="text-foreground"> {r.keyword}</span>
              {r.found && <span className="text-muted">｜…{r.evidence}…</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

interface JobDetailModalProps {
  job: Job
  onClose: () => void
  onMutated?: () => void
}

function safeJobExternalHref(url?: string | null): string | null {
  if (!url) return null
  try {
    const parsed = new URL(url)
    if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return null
    return parsed.toString()
  } catch {
    return null
  }
}

/** 岗位详情弹窗：基于原生 Top Layer <dialog>，支持 Esc/遮罩关闭且不因轮询抢焦点 */
export function JobDetailModal({ job, onClose, onMutated }: JobDetailModalProps) {
  const [jdExpanded, setJdExpanded] = useState(false)
  const [prepOpen, setPrepOpen] = useState(false)
  const externalHref = safeJobExternalHref(job.url)

  return (
    <Modal
      open
      onClose={onClose}
      ariaLabel={`岗位详情：${job.company} ${job.title}`}
      maxWidthClass="max-w-3xl"
      showCloseButton={false}
    >
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="text-xs font-semibold tracking-[0.18em] text-primary">岗位详情</div>
          <h3 className="mt-1 flex items-center gap-2.5 text-xl font-semibold md:text-2xl">
            <CompanyAvatar company={job.company} logoPath={job.company_logo_path} size={34} />
            <span className="truncate">{job.company}｜{job.title}</span>
          </h3>
          <p className="mt-1 text-sm text-muted">{job.salary || '薪资未填'} · {job.city || '城市未填'} · {getStatusLabel(job.status)}</p>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setPrepOpen(true)}
            className="inline-flex h-8 items-center gap-1.5 rounded-control border border-card-border bg-card px-3 text-xs font-semibold text-foreground transition-soft hover:border-primary/40 hover:bg-accent-soft hover:text-primary"
          >
            <BookOpen className="h-3.5 w-3.5" />面试准备卡
          </button>
          <Link
            to={`/resume?job=${encodeURIComponent(job.id)}`}
            onClick={onClose}
            className="inline-flex h-8 items-center gap-1.5 rounded-control border border-card-border bg-card px-3 text-xs font-semibold text-foreground transition-soft hover:border-primary/40 hover:bg-accent-soft hover:text-primary"
          >
            <FileText className="h-3.5 w-3.5" />定制简历
          </Link>
          {externalHref && (
            <a
              href={externalHref}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex h-8 items-center gap-1.5 rounded-control border border-card-border bg-card px-3 text-xs font-semibold text-primary transition-soft hover:bg-accent-soft"
            >
              <ExternalLink className="h-3.5 w-3.5" />原岗位
            </a>
          )}
          <Button variant="secondary" size="sm" onClick={onClose}>关闭</Button>
        </div>
      </div>
      <HrInfoBlock job={job} />
      <div className="mt-3 grid gap-3 text-sm lg:grid-cols-2">
        <InfoBlock label="公司" value={[job.company_size, job.company_industry].filter(Boolean).join(' · ') || '-'} />
        <InfoBlock label="来源平台" value={[job.source_platform === 'zhilian' ? '智联招聘｜当前只开放采集' : job.source_platform === '51job' ? '前程无忧｜当前只开放采集' : 'BOSS 直聘', ...(Array.isArray(job.source_labels) && job.source_labels.length ? [`来源：${job.source_labels.join(' + ')}`] : job.source_channel === 'recommendation' ? ['来源：推荐页'] : [])].filter(Boolean).join(' · ')} />
        <InfoBlock label="匹配分" value={String(job.score || '-')} />
        <InfoBlock label="定制简历" value={job.resume_path || '未生成'} />
      </div>
      {(job.company_intro?.trim() || job.company_intro_url) && (
        <div className="mt-4 rounded-2xl border border-card-border bg-surface-hover p-4">
          <div className="flex items-center justify-between gap-3">
            <div className="flex items-center text-sm font-semibold">
              <Building2 className="mr-1.5 h-4 w-4 text-primary" />
              公司简介
            </div>
            {job.company_intro_url && (
              <a href={job.company_intro_url} target="_blank" rel="noopener noreferrer" className="flex shrink-0 items-center text-xs text-primary hover:underline">
                在 BOSS 查看公司主页 <ExternalLink className="ml-1 h-3 w-3" />
              </a>
            )}
          </div>
          <p className="mt-2 whitespace-pre-wrap text-sm leading-6 text-muted">{job.company_intro?.trim() || '暂无简介'}</p>
        </div>
      )}
      <div className="mt-4 rounded-2xl border border-card-border bg-surface-hover p-4">
        <div className="text-sm font-semibold">评分理由</div>
        <p className="mt-2 whitespace-pre-wrap text-sm leading-6 text-muted">{job.score_reason || '-'}</p>
      </div>
      <div className="mt-4 rounded-2xl border border-card-border bg-surface-hover p-4">
        <div className="text-sm font-semibold">招呼语</div>
        <p className="mt-2 whitespace-pre-wrap text-sm leading-6 text-muted">{job.greeting || '未生成'}</p>
      </div>
      {job.jd?.trim() && (
        <div className="mt-4 rounded-2xl border border-card-border bg-surface-hover p-4">
          <button
            type="button"
            aria-expanded={jdExpanded}
            onClick={() => setJdExpanded(prev => !prev)}
            className="flex w-full items-center justify-between text-left text-sm font-semibold text-foreground"
          >
            <span>岗位 JD 原文</span>
            <span className="inline-flex items-center gap-1 text-xs font-normal text-primary">
              {jdExpanded ? '收起' : '展开全文'}
              <ChevronDown className={`h-3.5 w-3.5 transition-transform ${jdExpanded ? 'rotate-180' : ''}`} />
            </span>
          </button>
          <p className={`mt-2 whitespace-pre-wrap text-xs leading-6 text-muted ${jdExpanded ? '' : 'line-clamp-4'}`}>
            {job.jd}
          </p>
        </div>
      )}
      <ReplySummaryBlock job={job} />
      <TransitionButtons job={job} onDone={() => { onMutated?.(); onClose() }} />
      <div className="mt-4 rounded-2xl border border-card-border bg-surface-hover p-4">
        <div className="flex items-center text-sm font-semibold">
          <History className="mr-1.5 h-4 w-4 text-primary" />
          事件时间线
        </div>
        <HistoryTimeline jobId={job.id} />
      </div>
      <WelfareVerifyBlock jobId={job.id} jd={job.jd || ''} />
      <InterviewPrepModal
        open={prepOpen}
        jobId={job.id}
        company={job.company}
        jobTitle={job.title}
        onClose={() => setPrepOpen(false)}
      />
    </Modal>
  )
}

interface JobActionCardProps {
  job: Job
  selected: boolean
  onToggle: () => void
  onDetail: () => void
  onReject: () => void
}

/** B9 队列时效：审批后在确认队列等待的天数 */
export function waitingDays(job: Job): number {
  const base = job.updated_at || job.created_at
  if (!base) return 0
  const parsed = parseUtc(base)
  if (!parsed) return 0
  const ms = Date.now() - parsed.getTime()
  if (!Number.isFinite(ms) || ms <= 0) return 0
  return Math.floor(ms / 86_400_000)
}

/** 待确认岗位卡：选中态用描边+浅蓝勾角标表达，不做整卡高饱和；超 7 天灰显建议重检 */
export function JobActionCard({
  job,
  selected,
  focused = false,
  onToggle,
  onFocus,
  onDetail,
  onReject,
  flipId,
}: JobActionCardProps & { flipId?: string; focused?: boolean; onFocus?: () => void }) {
  const days = waitingDays(job)
  const overdue = days > 7
  return (
    <div
      data-flip-id={flipId}
      data-focused={focused || undefined}
      onClick={e => {
        if (!onFocus) return
        const target = e.target as HTMLElement
        if (target.closest('button, input, a, label')) return
        onFocus()
      }}
      onPointerMove={event => {
        const rect = event.currentTarget.getBoundingClientRect()
        event.currentTarget.style.setProperty('--mx', `${((event.clientX - rect.left) / rect.width) * 100}%`)
        event.currentTarget.style.setProperty('--my', `${((event.clientY - rect.top) / rect.height) * 100}%`)
      }}
      className={`card-lift pointer-glow relative rounded-card border p-4 transition-soft ${
        overdue && !selected
          ? 'border-card-border bg-surface-hover opacity-75'
          : selected
            ? 'glow-selected border-primary bg-accent-soft/40'
            : 'border-card-border bg-card hover:border-primary/30'
      } ${focused ? 'ring-2 ring-primary/50 ring-offset-2 ring-offset-shell' : ''}`}
    >
      {selected && (
        <span aria-hidden className="check-spring absolute -right-1.5 -top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-primary text-white shadow-pop">
          <CheckCircle2 className="h-3.5 w-3.5" />
        </span>
      )}
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <CompanyAvatar company={job.company} logoPath={job.company_logo_path} size={38} />
          <div className="min-w-0">
            {/* 卡片在 lg 就变双列（每张约 430px），公司+岗位挤在一行会把公司名截成 3 个字，
                所以堆叠的断点放到 xl；xl 以上单行仍放得下 */}
            <div className="flex flex-col gap-0.5 xl:flex-row xl:items-baseline xl:gap-1.5">
              <span className="truncate font-semibold text-foreground">{job.company}</span>
              <span className="hidden shrink-0 text-muted-3 xl:inline">｜</span>
              <span className="line-clamp-2 font-semibold text-foreground xl:truncate">{job.title}</span>
            </div>
            <div className="mt-1 text-xs text-muted">{jobSubtitle(job)}</div>
            {(job.hr_name || job.hr_active) && (
              <div className="mt-1 flex items-center gap-1.5 text-[11px] text-muted">
                <HrAvatar company={job.company} hrName={job.hr_name} avatarPath={job.hr_avatar_path} size={16} />
                <span className="truncate">
                  {job.hr_name || '招聘者'}
                  {job.hr_title ? ` · ${job.hr_title}` : ''}
                  {job.hr_active ? ` · ${job.hr_active}` : ''}
                  {!!job.hr_messages && job.hr_messages > 0 && (
                    <span className="ml-1 font-semibold text-success">· 已沟通{job.hr_messages}条</span>
                  )}
                </span>
              </div>
            )}
          </div>
        </div>
        <input
          type="checkbox"
          checked={selected}
          onChange={onToggle}
          aria-label={`选择岗位：${job.company} ${job.title}`}
          className="mt-2 h-4 w-4 shrink-0 accent-primary"
        />
      </div>
      {days >= 2 && (
        <p className={`mt-2 text-xs ${overdue ? 'font-semibold text-warning' : 'text-muted'}`}>
          已等待 {days} 天{overdue ? '，超过 7 天：投递价值可能下降，建议重检评分或过期退出' : ''}
        </p>
      )}
      <p className="mt-3 line-clamp-2 min-h-6 text-[13px] leading-6 text-muted">{humanizeScoreReason(job.score_reason) || job.greeting || '等待继续推进。'}</p>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button variant="secondary" size="sm" onClick={onDetail}><Eye className="mr-2 h-4 w-4" />查看详情</Button>
        <Button
          variant="ghost"
          size="icon"
          disabled={!job.url}
          onClick={() => window.open(job.url, '_blank', 'noopener,noreferrer')}
          aria-label="打开岗位链接"
          title="打开岗位链接"
        >
          <ExternalLink className="h-4 w-4" />
        </Button>
        <Button
          variant="ghost"
          size="icon"
          onClick={onReject}
          aria-label="放弃岗位"
          title="放弃岗位"
          className="text-muted hover:text-danger"
        >
          <XCircle className="h-4 w-4" />
        </Button>
      </div>
    </div>
  )
}

/** 紧凑优先事项行：公司/职位 + 分数/薪资/活跃 + 单一主操作 */
export function PriorityJobRow({
  job,
  badge,
  action,
}: {
  job: Job
  badge: string
  action: { label: string; onClick: () => void }
}) {
  return (
    <div className="flex items-center justify-between gap-3 rounded-2xl border border-card-border bg-card px-4 py-3 transition-soft hover:border-primary/30">
      <div className="min-w-0">
        <div className="truncate text-sm font-semibold text-foreground">{job.company}｜{job.title}</div>
        <div className="mt-0.5 truncate text-xs text-muted">
          {job.score ? (
            <span
              className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-bold tabular-nums ${
                job.score >= 80
                  ? 'bg-primary text-shell'
                  : job.score >= 60
                    ? 'text-primary ring-1 ring-inset ring-primary/40'
                    : 'text-muted-3'
              }`}
            >
              {job.score} 分
            </span>
          ) : null}
          {job.salary ? ` · ${job.salary}` : ''}
          {job.hr_active ? ` · ${job.hr_active}` : ''}
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-2">
        <span className="hidden rounded-full bg-accent-soft px-2 py-1 text-[11px] font-semibold text-primary sm:inline">{badge}</span>
        <Button size="sm" onClick={action.onClick}>{action.label}</Button>
      </div>
    </div>
  )
}
