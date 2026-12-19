import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { EmptyState } from '@/components/ui/EmptyState'
import { LoadingState } from '@/components/ui/Loading'
import { useToast } from '@/components/ui/ToastProvider'
import { extractApiError } from '@/lib/api'
import { getStatusLabel } from '@/lib/status'
import { Award, Ban, BookOpen, CalendarCheck, Check, CheckCheck, ClipboardCopy, FileText, Inbox, Link2, RotateCcw, Sparkles, XCircle } from 'lucide-react'
import { InterviewPrepModal } from '@/components/jobs/InterviewPrepModal'
import { parseUtc } from "@/lib/datetime"
import { cn } from '@/lib/utils'

interface Conversation {
  id: number
  platform: string
  hr_name: string
  company: string
  last_message_snippet: string
  job_id: string | null
  match_status: 'matched' | 'ambiguous' | 'unmatched' | string
  handle_status: string
  updated_at: string
  job_title?: string | null
  job_status?: string | null
}

interface DraftState {
  draft: string | null
  editedDraft: string
  fact_status: string
  issues: string[]
  injection_risks: string[]
}

type InboxFilter = 'all' | 'interview' | 'unlinked' | 'linked'

function matchBadge(status: string) {
  if (status === 'matched') return { label: '已关联', variant: 'success' as const }
  if (status === 'ambiguous') return { label: '歧义（多个候选岗位）', variant: 'warning' as const }
  return { label: '未匹配，需人工关联', variant: 'warning' as const }
}

function formatTime(value: string) {
  const time = parseUtc(value)
  if (!time) return value
  return time.toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false })
}

/** A3 回复工作台：聚合待处理会话，草稿只复制到剪贴板，绝不自动发送 */

/** 疑似面试邀约判定：正文命中关键词即加权置顶（纯关键词零误伤成本，宁滥勿漏） */
const INTERVIEW_RE = /面试|约面|线下见|方便视频|到店详聊|方便到访/
function isInterviewish(conv: Conversation): boolean {
  return INTERVIEW_RE.test(conv.last_message_snippet || '')
}

export default function InboxPage() {
  const { toast } = useToast()
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [unresolvedReplies, setUnresolvedReplies] = useState(0)
  const [loading, setLoading] = useState(true)
  const [notice, setNotice] = useState('')
  const [busyId, setBusyId] = useState<number | null>(null)
  const [inboxFilter, setInboxFilter] = useState<InboxFilter>('all')
  const [drafts, setDrafts] = useState<Record<number, DraftState>>({})
  const [copiedId, setCopiedId] = useState<number | null>(null)
  const [transitionBusyId, setTransitionBusyId] = useState<number | null>(null)
  const [linkTarget, setLinkTarget] = useState<Conversation | null>(null)
  const [linkJobId, setLinkJobId] = useState('')
  const [linkResults, setLinkResults] = useState<Array<{ id: string; company: string; title: string; score: number }>>([])
  const [linkSearching, setLinkSearching] = useState(false)
  const [prepTarget, setPrepTarget] = useState<{ jobId: string; company: string; title: string } | null>(null)
  const copyTimerRef = useRef<number | null>(null)
  const searchAbortRef = useRef<AbortController | null>(null)
  const searchTimerRef = useRef<number | null>(null)
  const lastSearchedKeyRef = useRef('')

  useEffect(() => () => {
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current)
    if (searchTimerRef.current !== null) window.clearTimeout(searchTimerRef.current)
    searchAbortRef.current?.abort()
  }, [])

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const res = await fetch('/api/inbox', { cache: 'no-store' })
      const payload = await res.json().catch(() => null)
      if (!res.ok || !payload?.success) {
        throw new Error(extractApiError(payload, `无法读取收件箱（HTTP ${res.status}）`))
      }
      setConversations(payload.data?.conversations || [])
      setUnresolvedReplies(Number(payload.data?.unresolved_replies) || 0)
      setNotice('')
    } catch (err) {
      setNotice(err instanceof Error ? err.message : '无法读取收件箱，请稍后重试。')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const generateDraft = async (conv: Conversation) => {
    setBusyId(conv.id)
    setNotice('')
    try {
      const res = await fetch(`/api/conversations/${conv.id}/draft`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok) throw new Error(extractApiError(payload, '草稿生成失败'))
      const raw = payload.data as Omit<DraftState, 'editedDraft'>
      const data: DraftState = { ...raw, editedDraft: raw.draft || '' }
      setDrafts(prev => ({ ...prev, [conv.id]: data }))
      if (data.issues?.length) {
        const msg = `草稿已生成但未通过事实校验：${data.issues[0]}（请把这些经历补进素材库）`
        setNotice(msg)
        toast({ title: '草稿未通过事实校验', description: data.issues[0], tone: 'warning' })
      } else {
        toast({ title: '回复草稿已生成', description: '可复制后到招聘平台手动发送', tone: 'success' })
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : '草稿生成失败'
      setNotice(msg)
      toast({ title: '草稿生成失败', description: msg, tone: 'error' })
    } finally {
      setBusyId(null)
    }
  }

  const copyDraft = async (conv: Conversation) => {
    const entry = drafts[conv.id]
    const text = (entry?.editedDraft ?? entry?.draft ?? '').trim()
    if (!text) return
    try {
      await navigator.clipboard.writeText(text)
      setCopiedId(conv.id)
      toast({ title: '已复制到剪贴板', description: '请切到招聘平台手动发送', tone: 'success' })
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current)
      copyTimerRef.current = window.setTimeout(() => setCopiedId(null), 2000)
    } catch {
      setNotice('复制失败：请手动选中文本复制。')
    }
  }

  const transitionLinkedJob = async (conv: Conversation, targetStatus: 'interview' | 'offer' | 'hr_rejected', label: string) => {
    if (!conv.job_id || transitionBusyId === conv.id) return
    setTransitionBusyId(conv.id)
    setNotice('')
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(conv.job_id)}/transition`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status: targetStatus, reason: '回复工作台一键推进' }),
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok) throw new Error(extractApiError(payload, '状态推进失败'))
      toast({
        title: `已更新为「${label}」`,
        description:
          targetStatus === 'interview'
            ? `${conv.company || '该岗位'} 已标记约面，可立即点击「面试准备卡」生成备考提纲`
            : `${conv.company || '该岗位'} 状态已同步`,
        tone: 'success',
      })
      await load()
    } catch (err) {
      const msg = err instanceof Error ? err.message : '状态推进失败'
      setNotice(msg)
      toast({ title: '状态推进失败', description: msg, tone: 'error' })
    } finally {
      setTransitionBusyId(null)
    }
  }

  const resolve = async (conv: Conversation) => {
    setBusyId(conv.id)
    try {
      const res = await fetch(`/api/conversations/${conv.id}/resolve`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
      const payload = await res.json().catch(() => null)
      if (!res.ok) throw new Error(extractApiError(payload, '处理失败'))
      toast({ title: '已标记为已处理', tone: 'success' })
      await load()
    } catch (err) {
      const msg = err instanceof Error ? err.message : '处理失败'
      setNotice(msg)
      toast({ title: '标记失败', description: msg, tone: 'error' })
    } finally {
      setBusyId(null)
    }
  }

  const dismiss = async (conv: Conversation) => {
    setBusyId(conv.id)
    try {
      const res = await fetch(`/api/conversations/${conv.id}/dismiss`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
      const payload = await res.json().catch(() => null)
      if (!res.ok) throw new Error(extractApiError(payload, '已忽略标记失败'))
      toast({ title: '已忽略该会话', tone: 'info' })
      await load()
    } catch (err) {
      const msg = err instanceof Error ? err.message : '操作失败'
      setNotice(msg)
      toast({ title: '操作失败', description: msg, tone: 'error' })
    } finally {
      setBusyId(null)
    }
  }

  const searchJobsForLink = useCallback(async (keyword: string, searchKey?: string) => {
    const kw = keyword.trim()
    if (searchTimerRef.current !== null) {
      window.clearTimeout(searchTimerRef.current)
      searchTimerRef.current = null
    }
    searchAbortRef.current?.abort()
    if (!kw) {
      lastSearchedKeyRef.current = ''
      setLinkResults([])
      setLinkSearching(false)
      return
    }
    if (searchKey) lastSearchedKeyRef.current = searchKey
    const controller = new AbortController()
    searchAbortRef.current = controller
    setLinkSearching(true)
    try {
      const res = await fetch(`/api/jobs/search?q=${encodeURIComponent(kw)}&limit=8`, {
        cache: 'no-store',
        signal: controller.signal,
      })
      const payload = await res.json().catch(() => null)
      if (controller.signal.aborted) return
      if (!res.ok) {
        setLinkResults([])
        return
      }
      setLinkResults((payload?.items || []).map((item: { id: string; company: string; title: string; score: number }) => ({
        id: item.id, company: item.company, title: item.title, score: item.score,
      })))
    } catch {
      if (!controller.signal.aborted) setLinkResults([])
    } finally {
      if (!controller.signal.aborted) setLinkSearching(false)
    }
  }, [])

  const closeLinkPanel = useCallback(() => {
    if (searchTimerRef.current !== null) {
      window.clearTimeout(searchTimerRef.current)
      searchTimerRef.current = null
    }
    searchAbortRef.current?.abort()
    lastSearchedKeyRef.current = ''
    setLinkTarget(null)
    setLinkJobId('')
    setLinkResults([])
    setLinkSearching(false)
  }, [])

  // 防抖：停止输入 300ms 后再搜索；已由打开预填/回车/按钮立即触发过同一关键字时跳过，避免重复请求
  useEffect(() => {
    if (!linkTarget) return
    const kw = linkJobId.trim()
    if (!kw) {
      if (searchTimerRef.current !== null) {
        window.clearTimeout(searchTimerRef.current)
        searchTimerRef.current = null
      }
      searchAbortRef.current?.abort()
      lastSearchedKeyRef.current = ''
      setLinkResults([])
      setLinkSearching(false)
      return
    }
    const key = `${linkTarget.id}:${kw}`
    if (lastSearchedKeyRef.current === key) return
    searchTimerRef.current = window.setTimeout(() => {
      searchTimerRef.current = null
      void searchJobsForLink(kw, key)
    }, 300)
    return () => {
      if (searchTimerRef.current !== null) {
        window.clearTimeout(searchTimerRef.current)
        searchTimerRef.current = null
      }
    }
  }, [linkTarget, linkJobId, searchJobsForLink])

  const link = async (jobId?: string) => {
    const target = (jobId || linkJobId).trim()
    if (!linkTarget || !target) return
    if (searchTimerRef.current !== null) {
      window.clearTimeout(searchTimerRef.current)
      searchTimerRef.current = null
    }
    searchAbortRef.current?.abort()
    setBusyId(linkTarget.id)
    try {
      const res = await fetch(`/api/conversations/${linkTarget.id}/link`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ job_id: target }),
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok) throw new Error(extractApiError(payload, '关联失败'))
      closeLinkPanel()
      toast({ title: '岗位关联成功', tone: 'success' })
      await load()
    } catch (err) {
      const msg = err instanceof Error ? err.message : '关联失败'
      setNotice(msg)
      toast({ title: '关联失败', description: msg, tone: 'error' })
    } finally {
      setBusyId(null)
    }
  }

  const filterCounts = useMemo(() => {
    let interview = 0
    let unlinked = 0
    let linked = 0
    for (const c of conversations) {
      if (isInterviewish(c)) interview += 1
      if (c.job_id) linked += 1
      else unlinked += 1
    }
    return { all: conversations.length, interview, unlinked, linked }
  }, [conversations])

  const visibleConversations = useMemo(() => {
    const filtered = conversations.filter(c => {
      if (inboxFilter === 'interview') return isInterviewish(c)
      if (inboxFilter === 'unlinked') return !c.job_id
      if (inboxFilter === 'linked') return Boolean(c.job_id)
      return true
    })
    return [...filtered].sort((a, b) => Number(isInterviewish(b)) - Number(isInterviewish(a)))
  }, [conversations, inboxFilter])

  return (
    <div className="mx-auto max-w-[1440px] space-y-4">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="t-h1 hidden lg:block">回复工作台</h1>
          <p className="mt-1 text-[13px] text-muted">
            HR 回复聚合在这里：监测自动回流、微调草稿复制发送，以及一键推进约面试 / Offer 终态。
            另有{' '}
            <Link to="/monitor" className="font-semibold text-primary tabular-nums underline-offset-2 hover:underline">
              {unresolvedReplies} 条历史待确认回复
            </Link>
            {' '}在「监测执行」页。
          </p>
        </div>
        {conversations.length > 0 && (
          <div className="flex flex-wrap items-center gap-1 rounded-full border border-card-border bg-card p-1 text-xs">
            {([
              { key: 'all', label: `全部 ${filterCounts.all}` },
              { key: 'interview', label: `疑似面试 ${filterCounts.interview}` },
              { key: 'unlinked', label: `待关联 ${filterCounts.unlinked}` },
              { key: 'linked', label: `已关联 ${filterCounts.linked}` },
            ] as const).map(item => (
              <button
                key={item.key}
                type="button"
                onClick={() => setInboxFilter(item.key)}
                className={cn(
                  'rounded-full px-3 py-1 font-medium tabular-nums transition-soft',
                  inboxFilter === item.key ? 'bg-ink text-shell' : 'text-muted hover:text-foreground',
                )}
              >
                {item.label}
              </button>
            ))}
          </div>
        )}
      </header>

      {notice && <div className="rise-in rounded-card border border-card-border bg-card px-4 py-3 text-sm text-foreground">{notice}</div>}

      {loading ? (
        <LoadingState />
      ) : conversations.length === 0 ? (
        <EmptyState
          icon={Inbox}
          title="暂无待处理会话"
          description="HR 回复后，监测会在下一个周期把它带到这里。"
          action={<Button variant="secondary" size="sm" onClick={load}>刷新</Button>}
        />
      ) : visibleConversations.length === 0 ? (
        <EmptyState
          size="sm"
          icon={Inbox}
          title="当前筛选下没有会话"
          action={<Button variant="secondary" size="sm" onClick={() => setInboxFilter('all')}>查看全部</Button>}
        />
      ) : (
        <section className="space-y-3">
          {/* 疑似面试邀约置顶（U-2），其余保持原序 */}
          {visibleConversations.map(conv => {
            const badge = matchBadge(conv.match_status)
            const draft = drafts[conv.id]
            const jobStatus = conv.job_status || ''
            return (
              <article key={conv.id} className="rounded-card border border-card-border bg-card p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold text-foreground">{conv.company || '未知公司'}</span>
                      {conv.hr_name && <span className="text-sm text-muted">{conv.hr_name}</span>}
                      {isInterviewish(conv) && (
                        <span className="rounded-full border border-warning/40 bg-warning/10 px-2 py-0.5 text-xs font-semibold text-warning">
                          疑似面试邀约
                        </span>
                      )}
                      <Badge variant={badge.variant}>{badge.label}</Badge>
                      {conv.job_id && (
                        <span className="text-xs text-muted">
                          岗位：{conv.job_title || conv.job_id}
                          {jobStatus ? ` · ${getStatusLabel(jobStatus)}` : ''}
                        </span>
                      )}
                    </div>
                    <p className="mt-2 line-clamp-2 text-sm leading-6 text-muted">“{conv.last_message_snippet || '（无消息摘要）'}”</p>
                    <p className="mt-1 text-xs text-muted tabular-nums">{formatTime(conv.updated_at)} · {conv.platform === 'boss' ? 'BOSS直聘' : conv.platform}</p>
                  </div>
                  <div className="flex shrink-0 flex-wrap gap-2">
                    {conv.job_id ? (
                      <>
                        <Button variant="secondary" size="sm" disabled={busyId === conv.id} onClick={() => generateDraft(conv)}>
                          <Sparkles className="mr-2 h-4 w-4" />{busyId === conv.id ? '生成中…' : '生成回复草稿'}
                        </Button>
                        <Button variant="secondary" size="sm" disabled={busyId === conv.id} onClick={() => resolve(conv)}>
                          <CheckCheck className="mr-2 h-4 w-4" />标记已处理
                        </Button>
                      </>
                    ) : (
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={busyId === conv.id}
                        onClick={() => {
                          const prefill = (conv.company || '').trim()
                          setLinkTarget(conv)
                          setLinkJobId(prefill)
                          setNotice('')
                          if (prefill) void searchJobsForLink(prefill, `${conv.id}:${prefill}`)
                          else {
                            lastSearchedKeyRef.current = ''
                            setLinkResults([])
                          }
                        }}
                      >
                        <Link2 className="mr-2 h-4 w-4" />关联岗位
                      </Button>
                    )}
                    <Button variant="secondary" size="sm" disabled={busyId === conv.id} onClick={() => dismiss(conv)}>
                      <XCircle className="mr-2 h-4 w-4" />忽略
                    </Button>
                  </div>
                </div>

                {/* 已关联岗位的一站式投后快捷流转条 */}
                {conv.job_id && (
                  <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-card-border/70 pt-3 text-xs">
                    <span className="text-muted">投后推进：</span>
                    <button
                      type="button"
                      disabled={transitionBusyId === conv.id || jobStatus === 'interview'}
                      onClick={() => void transitionLinkedJob(conv, 'interview', '约面试')}
                      className={cn(
                        'inline-flex h-7 items-center gap-1 rounded-full border px-2.5 font-medium transition-soft disabled:opacity-45',
                        jobStatus === 'interview'
                          ? 'border-primary/40 bg-accent-soft text-primary'
                          : 'border-card-border bg-surface-hover text-foreground hover:border-primary/40 hover:text-primary',
                      )}
                    >
                      <CalendarCheck className="h-3.5 w-3.5" />
                      {jobStatus === 'interview' ? '已约面试' : '标记约面试'}
                    </button>
                    <button
                      type="button"
                      disabled={transitionBusyId === conv.id || jobStatus === 'offer'}
                      onClick={() => void transitionLinkedJob(conv, 'offer', '收到 Offer')}
                      className={cn(
                        'inline-flex h-7 items-center gap-1 rounded-full border px-2.5 font-medium transition-soft disabled:opacity-45',
                        jobStatus === 'offer'
                          ? 'border-success/40 bg-success/10 text-success'
                          : 'border-card-border bg-surface-hover text-foreground hover:border-success/40 hover:text-success',
                      )}
                    >
                      <Award className="h-3.5 w-3.5" />
                      {jobStatus === 'offer' ? '已获 Offer' : '收到 Offer'}
                    </button>
                    <button
                      type="button"
                      disabled={transitionBusyId === conv.id || jobStatus === 'hr_rejected'}
                      onClick={() => void transitionLinkedJob(conv, 'hr_rejected', 'HR 不合适')}
                      className="inline-flex h-7 items-center gap-1 rounded-full border border-card-border bg-surface-hover px-2.5 font-medium text-muted transition-soft hover:border-danger/40 hover:text-danger disabled:opacity-45"
                    >
                      <Ban className="h-3.5 w-3.5" />
                      HR 不合适
                    </button>
                    <div className="ml-auto flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() =>
                          setPrepTarget({
                            jobId: conv.job_id!,
                            company: conv.company || '',
                            title: conv.job_title || '',
                          })
                        }
                        className={cn(
                          'inline-flex h-7 items-center gap-1 rounded-full border px-2.5 font-medium transition-soft',
                          jobStatus === 'interview' || isInterviewish(conv)
                            ? 'border-primary/40 bg-accent-soft text-primary hover:bg-primary hover:text-white'
                            : 'border-card-border bg-card text-foreground hover:border-primary/40 hover:text-primary',
                        )}
                      >
                        <BookOpen className="h-3.5 w-3.5" />
                        面试准备卡
                      </button>
                      <Link
                        to={`/resume?job=${encodeURIComponent(conv.job_id)}`}
                        className="inline-flex h-7 items-center gap-1 rounded-full border border-card-border bg-card px-2.5 font-medium text-muted transition-soft hover:border-primary/40 hover:text-primary"
                      >
                        <FileText className="h-3.5 w-3.5" />
                        去定制简历
                      </Link>
                    </div>
                  </div>
                )}

                {linkTarget?.id === conv.id && (
                  <div className="mt-3 rounded-xl border border-card-border bg-surface-hover p-3">
                    <label className="text-xs font-semibold text-foreground" htmlFor={`link-job-${conv.id}`}>搜索要关联的岗位（已按公司名自动预填，可修改关键字）</label>
                    <div className="mt-2 flex gap-2">
                      <input
                        id={`link-job-${conv.id}`}
                        value={linkJobId}
                        onChange={event => setLinkJobId(event.target.value)}
                        onKeyDown={event => {
                          if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
                            event.preventDefault()
                            const kw = linkJobId.trim()
                            if (kw) void searchJobsForLink(kw, `${conv.id}:${kw}`)
                          } else if (event.key === 'Escape') {
                            event.preventDefault()
                            closeLinkPanel()
                          }
                        }}
                        placeholder="例如：星河智算 / 产品经理（回车立即搜索）"
                        className="flex-1 rounded-lg border border-card-border bg-card px-3 py-1.5 text-sm outline-none focus:border-primary"
                      />
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={linkSearching}
                        onClick={() => {
                          const kw = linkJobId.trim()
                          void searchJobsForLink(kw, kw ? `${conv.id}:${kw}` : '')
                        }}
                      >
                        {linkSearching ? '搜索中…' : '搜索'}
                      </Button>
                      <Button variant="secondary" size="sm" onClick={closeLinkPanel}>取消</Button>
                    </div>
                    {linkResults.length > 0 && (
                      <ul className="mt-2 space-y-1">
                        {linkResults.map(job => (
                          <li key={job.id}>
                            <button
                              type="button"
                              disabled={busyId === conv.id}
                              className="w-full rounded-lg border border-card-border bg-card px-3 py-2 text-left text-sm transition-soft hover:border-primary/50 disabled:opacity-50"
                              onClick={() => void link(job.id)}
                            >
                              <span className="font-medium text-foreground">{job.company}｜{job.title}</span>
                              <span className="ml-2 text-xs text-muted tabular-nums">{job.score || 0} 分</span>
                            </button>
                          </li>
                        ))}
                      </ul>
                    )}
                    {linkJobId.trim() && !linkResults.length && !linkSearching && (
                      <p className="mt-2 text-xs text-muted">没有匹配的岗位：如果该岗位还没入库，可以先在岗位池手动添加或从 BOSS 链接采集。</p>
                    )}
                  </div>
                )}

                {draft && (
                  <div className={cn(
                    'mt-3 rounded-xl border p-3',
                    draft.fact_status === 'verified' ? 'border-success/30 bg-success/5' : 'border-warning/30 bg-warning/5'
                  )}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className={cn('text-xs font-semibold', draft.fact_status === 'verified' ? 'text-success' : 'text-warning')}>
                          {draft.fact_status === 'verified' ? '草稿已过事实校验 · 可直接微调后复制' : '草稿未过事实校验（请核对后谨慎使用）'}
                        </span>
                        <span className="text-[11px] tabular-nums text-muted">
                          {draft.editedDraft.length} 字
                        </span>
                      </div>
                      <div className="flex items-center gap-1.5">
                        {draft.draft && draft.editedDraft !== draft.draft && (
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => setDrafts(prev => ({
                              ...prev,
                              [conv.id]: { ...prev[conv.id], editedDraft: prev[conv.id].draft || '' },
                            }))}
                          >
                            <RotateCcw className="mr-1 h-3.5 w-3.5" />恢复原稿
                          </Button>
                        )}
                        <Button variant="secondary" size="sm" onClick={() => copyDraft(conv)}>
                          {copiedId === conv.id ? <Check className="check-spring mr-2 h-4 w-4" /> : <ClipboardCopy className="mr-2 h-4 w-4" />}{copiedId === conv.id ? '已复制' : '复制到剪贴板'}
                        </Button>
                      </div>
                    </div>
                    <textarea
                      value={draft.editedDraft}
                      onChange={event => {
                        const value = event.target.value
                        setDrafts(prev => ({
                          ...prev,
                          [conv.id]: { ...prev[conv.id], editedDraft: value },
                        }))
                      }}
                      rows={3}
                      aria-label={`编辑给 ${conv.company || 'HR'} 的回复草稿`}
                      className="mt-2 w-full rounded-lg border border-card-border bg-card px-3 py-2 text-sm leading-6 text-foreground outline-none focus:border-primary"
                    />
                    {draft.issues?.length > 0 && (
                      <ul className="mt-2 space-y-1 text-xs text-warning">
                        {draft.issues.map((issue, index) => <li key={index}>· {issue}</li>)}
                      </ul>
                    )}
                    {draft.injection_risks?.length > 0 && (
                      <p className="mt-1 text-xs text-warning">HR 消息含可疑指令内容：{draft.injection_risks.join('；')}</p>
                    )}
                  </div>
                )}
              </article>
            )
          })}
        </section>
      )}

      <InterviewPrepModal
        open={prepTarget !== null}
        jobId={prepTarget?.jobId ?? null}
        company={prepTarget?.company}
        jobTitle={prepTarget?.title}
        onClose={() => setPrepTarget(null)}
      />
    </div>
  )
}
