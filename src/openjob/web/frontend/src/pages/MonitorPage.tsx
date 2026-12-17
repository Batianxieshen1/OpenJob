import { formatUtcTime } from "@/lib/datetime"
import { useEffect, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useDashboard, type HistoryItem } from '@/hooks/useDashboard'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/EmptyState'
import { LoadingState } from '@/components/ui/Loading'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { useToast } from '@/components/ui/ToastProvider'
import { extractApiError } from '@/lib/api'
import { FileText, MessageCircle, Radar, ShieldCheck } from 'lucide-react'
import { RunsPanel } from '@/components/monitor/RunsPanel'
import { DeliveryLogPanel } from '@/components/monitor/DeliveryLogPanel'
import { DoctorPanel } from '@/components/monitor/DoctorPanel'
import { parseHistoryDetail } from '@/lib/historyDetail'
import { getActionLabel } from '@/lib/status'

type MonitorFilter = 'pending' | 'resume' | 'follow_up' | 'replied'
const VALID_FILTERS = new Set<MonitorFilter>(['pending', 'resume', 'follow_up', 'replied'])
const REPLY_RESOLUTION_ACTIONS = ['reply_dismissed', 'replied', 'auto_replied']

function uniqueLatestByJob(items: HistoryItem[]) {
  const seen = new Set<string>()
  return items.filter(item => {
    const key = item.job_id || `${item.company}-${item.title}-${item.action}`
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

function sameHistoryJob(left: HistoryItem, right: HistoryItem) {
  if (left.job_id && right.job_id) return left.job_id === right.job_id
  return left.company === right.company && left.title === right.title
}

function isReplyPendingResolved(item: HistoryItem, history: HistoryItem[]) {
  return history.some(candidate =>
    candidate.id !== item.id
    && sameHistoryJob(item, candidate)
    && REPLY_RESOLUTION_ACTIONS.includes(candidate.action)
    && candidate.created_at >= item.created_at
  )
}

function isResumeFailureResolved(item: HistoryItem, history: HistoryItem[]) {
  return Boolean(item.resolved || item.resume_path) || history.some(candidate =>
    candidate.id > item.id
    && sameHistoryJob(item, candidate)
    && (candidate.action === 'needs_resume' || candidate.action === 'resume_sent')
  )
}

function latestHrText(item: HistoryItem) {
  const parsed = parseHistoryDetail(item)
  const latestHr = [...parsed.conversationTail].reverse().find(message => message.sender === 'hr' && message.text.trim())
  return parsed.hrQuestion || latestHr?.text || ''
}

export default function MonitorPage() {
  const { history, loading, refresh } = useDashboard('monitor')
  if (loading) {
    return <LoadingState />
  }
  return <MonitorExecutionView history={history} refresh={refresh} />
}

function MonitorExecutionView({ history, refresh }: { history: HistoryItem[]; refresh: () => Promise<void> }) {
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const { toast } = useToast()
  const pendingReplies = uniqueLatestByJob(history.filter(item =>
    item.action === 'reply_pending' && !isReplyPendingResolved(item, history)
  ))
  const resumeFailures = uniqueLatestByJob(history.filter(item =>
    item.action === 'resume_failed' && !isResumeFailureResolved(item, history)
  ))
  const pendingItems = uniqueLatestByJob(
    [...pendingReplies, ...resumeFailures].sort((left, right) => right.id - left.id)
  )
  const resumeRequests = uniqueLatestByJob(history.filter(item =>
    item.action === 'needs_resume' || item.action === 'resume_sent' || item.action === 'resume_failed'
  ))
  const resumeRequestJobIds = new Set(resumeRequests.map(item => item.job_id).filter(Boolean))
  const followUpRecords = uniqueLatestByJob(history.filter(item => item.action === 'follow_up_sent'))
  const repliedRecords = uniqueLatestByJob(history.filter(item =>
    (item.action === 'replied' || item.action === 'auto_replied')
      && !resumeRequestJobIds.has(item.job_id)
  ))
  const tabParam = searchParams.get('tab') as MonitorFilter | null
  const [activeMonitorFilter, setActiveMonitorFilter] = useState<MonitorFilter>(
    tabParam && VALID_FILTERS.has(tabParam) ? tabParam : 'pending'
  )

  useEffect(() => {
    if (tabParam && VALID_FILTERS.has(tabParam)) {
      setActiveMonitorFilter(tabParam)
    }
  }, [tabParam])

  const selectFilter = (key: MonitorFilter) => {
    setActiveMonitorFilter(key)
    const next = new URLSearchParams(searchParams)
    if (key === 'pending') next.delete('tab')
    else next.set('tab', key)
    setSearchParams(next, { replace: true })
  }

  const visibleHistory = activeMonitorFilter === 'resume'
    ? resumeRequests
    : activeMonitorFilter === 'follow_up'
      ? followUpRecords
      : activeMonitorFilter === 'replied'
        ? repliedRecords
        : pendingItems
  const displayedHistory = activeMonitorFilter === 'pending' || activeMonitorFilter === 'resume'
    ? visibleHistory
    : visibleHistory.slice(0, 8)
  const [replyDrafts, setReplyDrafts] = useState<Record<number, string>>({})
  const [notice, setNotice] = useState('')
  const [busyId, setBusyId] = useState<number | null>(null)
  const [startingMonitor, setStartingMonitor] = useState(false)
  const [dismissTarget, setDismissTarget] = useState<HistoryItem | null>(null)
  const textareaRefs = useRef<Record<number, HTMLTextAreaElement | null>>({})

  const draftFor = (item: HistoryItem) => {
    const parsed = parseHistoryDetail(item)
    return replyDrafts[item.id] ?? parsed.aiReply ?? item.detail ?? ''
  }

  const sendManualReply = async (item: HistoryItem) => {
    if (busyId === item.id) return
    setBusyId(item.id)
    try {
      const res = await fetch(`/api/history/${item.id}/reply`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: draftFor(item) }),
      })
      const data = await res.json().catch(() => null)
      if (!res.ok) {
        throw new Error(extractApiError(data, '回复失败'))
      }
      await refresh()
      const msg = '回复已记录，请在招聘平台手动发送。'
      setNotice(msg)
      toast({ title: msg, tone: 'success' })
    } catch (err) {
      const msg = err instanceof Error ? err.message : '回复失败'
      setNotice(msg)
      toast({ title: '回复记录失败', description: msg, tone: 'error' })
    } finally {
      setBusyId(null)
    }
  }

  const confirmDismissReply = async () => {
    if (!dismissTarget) return
    const item = dismissTarget
    setDismissTarget(null)
    setBusyId(item.id)
    try {
      const res = await fetch(`/api/history/${item.id}/dismiss`, { method: 'POST' })
      const data = await res.json().catch(() => null)
      if (!res.ok) {
        throw new Error(extractApiError(data, '放弃失败'))
      }
      await refresh()
      const msg = '已放弃这条待回复建议。'
      setNotice(msg)
      toast({ title: msg, tone: 'info' })
    } catch (err) {
      const msg = err instanceof Error ? err.message : '放弃失败'
      setNotice(msg)
      toast({ title: '放弃失败', description: msg, tone: 'error' })
    } finally {
      setBusyId(null)
    }
  }

  const startMonitorRound = async () => {
    if (startingMonitor) return
    setStartingMonitor(true)
    try {
      const res = await fetch('/api/workbench/task', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: 'monitor' }),
      })
      const data = await res.json().catch(() => null)
      if (!res.ok && res.status !== 409) {
        throw new Error(extractApiError(data, '启动失败'))
      }
      if (res.status === 409) {
        toast({ title: '已有任务正在运行中', description: extractApiError(data, ''), tone: 'warning' })
      } else {
        toast({ title: '已启动一轮监测', tone: 'success' })
      }
      await refresh()
    } catch (err) {
      const msg = err instanceof Error ? err.message : '启动监测失败'
      setNotice(msg)
      toast({ title: '启动监测失败', description: msg, tone: 'error' })
    } finally {
      setStartingMonitor(false)
    }
  }

  return (
    <div className="mx-auto flex max-w-[1440px] flex-col gap-4">
      <div className="rounded-overlay border border-card-border bg-card p-5">
        <div className="mb-4 flex items-start justify-between gap-4">
          <div>
            <h1 className="t-h1 hidden lg:block">监测执行</h1>
            <p className="mt-1 text-[13px] text-muted">处理监测发现的 HR 问题、回复建议和结果；需要时也可以手动跑一轮监测。</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="ghost"
              size="sm"
              onClick={() => document.getElementById('monitor-doctor-panel')?.scrollIntoView({ behavior: 'smooth', block: 'start' })}
            >
              <ShieldCheck className="mr-1 h-4 w-4 text-primary" />系统体检
            </Button>
            <Button variant="secondary" size="sm" disabled={startingMonitor} onClick={() => void startMonitorRound()}>
              {startingMonitor ? '启动中…' : '手动跑一轮监测'}
            </Button>
          </div>
        </div>
        <div className="mb-4 flex flex-wrap gap-2" role="tablist" aria-label="监测记录分类">
          {[
            { key: 'pending' as const, label: '待处理', count: pendingItems.length },
            { key: 'resume' as const, label: '简历请求', count: resumeRequests.length },
            { key: 'follow_up' as const, label: '自动跟进', count: followUpRecords.length },
            { key: 'replied' as const, label: '已回复', count: repliedRecords.length },
          ].map(item => {
            const active = activeMonitorFilter === item.key
            return (
              <button
                key={item.key}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => selectFilter(item.key)}
                className={`rounded-full px-3 py-1 text-xs font-bold transition ${active ? 'bg-primary text-white' : 'border border-card-border text-muted hover:border-primary/60 hover:text-primary'}`}
              >
                {item.label} {item.count}
              </button>
            )
          })}
        </div>
        {notice && <div className="mb-3 rounded-2xl bg-accent-soft px-4 py-3 text-sm text-primary">{notice}</div>}
        <div className="space-y-3">
          {displayedHistory.map(item => {
            const canReply = item.action === 'reply_pending'
            const isFollowUp = item.action === 'follow_up_sent'
            const isResumeFailure = item.action === 'resume_failed'
            const isResumeRequest = item.action === 'needs_resume' || item.action === 'resume_sent' || isResumeFailure
            const isReplied = item.action === 'replied' || item.action === 'auto_replied'
            const parsed = parseHistoryDetail(item)
            const hrText = latestHrText(item)
            const isLegacyReplied = item.action === 'replied' && parsed.schema === 'legacy_text'
            const hasGeneratedReply = Boolean(parsed.aiReply) && !isLegacyReplied
            const showReplyContent = canReply || Boolean(parsed.hrQuestion) || hasGeneratedReply || isResumeRequest || isReplied
            const aiReplyText = parsed.aiReply || item.detail || getActionLabel(item.action)
            const systemFailureReason = parsed.systemReason || (isResumeFailure ? '未获得更具体的错误信息，请查看下方运行日志。' : '')
            const itemBusy = busyId === item.id
            const showActionsCol = canReply || (isResumeRequest && Boolean(item.job_id))
            return (
              <div
                key={item.id}
                className={`grid gap-3 rounded-2xl border border-card-border bg-surface-hover p-4 ${showActionsCol ? 'lg:grid-cols-[130px_1fr_160px]' : 'lg:grid-cols-[130px_1fr]'}`}
              >
                <div className="text-xs text-muted">
                  <div>{formatUtcTime(item.created_at)}</div>
                  <div className="mt-2 rounded-full bg-card px-2 py-1 text-center font-bold text-primary">{getActionLabel(item.action)}</div>
                </div>
                <div>
                  <div className="font-semibold">{item.company || '岗位'}｜{item.title || '监测记录'}</div>
                  {showReplyContent ? (
                    <div className="mt-3 space-y-3">
                      {(isFollowUp || hrText) && (
                        <div>
                          <div className="text-xs font-semibold text-primary">{isFollowUp ? '自动跟进说明' : '对方问题 / HR'}</div>
                          <p className="mt-1 whitespace-pre-wrap text-sm leading-6 text-muted">
                            {isFollowUp ? 'HR 超过设定时间未回复，系统已自动执行一次跟进。' : hrText}
                          </p>
                        </div>
                      )}
                      {isResumeFailure && (
                        <div className="rounded-2xl border border-danger/30 bg-danger/10 p-3">
                          <div className="text-xs font-semibold text-danger">系统失败原因</div>
                          <p className="mt-1 whitespace-pre-wrap text-sm leading-6 text-danger">{systemFailureReason}</p>
                        </div>
                      )}
                      {canReply ? (
                        <div>
                          <label htmlFor={`monitor-reply-${item.id}`} className="mb-1 block text-xs font-semibold text-primary">AI 建议回复</label>
                          <textarea
                            id={`monitor-reply-${item.id}`}
                            ref={el => { textareaRefs.current[item.id] = el }}
                            value={draftFor(item)}
                            onChange={event => setReplyDrafts(prev => ({ ...prev, [item.id]: event.target.value }))}
                            className="min-h-[92px] w-full rounded-2xl border border-card-border bg-card p-3 text-sm leading-6 text-foreground outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                          />
                        </div>
                      ) : isResumeRequest || !hasGeneratedReply ? null : (
                        <div className="rounded-2xl border border-card-border bg-card p-3">
                          <div className="text-xs font-semibold text-primary">AI 回复</div>
                          <p className="mt-1 whitespace-pre-wrap text-sm leading-6 text-muted">{aiReplyText}</p>
                        </div>
                      )}
                    </div>
                  ) : (
                    <p className="mt-2 text-sm leading-6 text-muted">{item.detail || getActionLabel(item.action)}</p>
                  )}
                  {canReply ? (
                    <p className="mt-2 text-xs text-primary">AI 建议：需要人工确认后再回复。</p>
                  ) : item.action === 'needs_resume' ? (
                    <p className="mt-2 text-xs text-primary">简历请求：监测发现 HR 要简历，已生成定制简历，等待手动发送。</p>
                  ) : item.action === 'resume_sent' ? (
                    <p className="mt-2 text-xs text-primary">简历生成：定制简历已生成，并已标记发送。</p>
                  ) : isResumeFailure ? (
                    <p className="mt-2 text-xs text-danger">待处理：定制简历生成失败，尚无可下载文件，请前往简历工作台重试。</p>
                  ) : isReplied ? (
                    <p className="mt-2 text-xs text-primary">已回复：HR 已有反馈或系统已完成回复处理。</p>
                  ) : null}
                </div>
                {showActionsCol && (
                  <div className="grid content-start gap-2">
                    {canReply && (
                      <>
                        <Button size="sm" disabled={itemBusy} onClick={() => void sendManualReply(item)}>
                          <MessageCircle className="mr-2 h-4 w-4" />{itemBusy ? '提交中…' : '确认回复'}
                        </Button>
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={itemBusy}
                          onClick={() => {
                            const el = textareaRefs.current[item.id]
                            if (el) {
                              el.focus()
                              el.setSelectionRange(el.value.length, el.value.length)
                            }
                          }}
                        >
                          编辑回复
                        </Button>
                        <Button variant="secondary" size="sm" disabled={itemBusy} onClick={() => setDismissTarget(item)}>放弃</Button>
                      </>
                    )}
                    {isResumeRequest && item.job_id && (
                      <Button variant="secondary" size="sm" onClick={() => navigate(`/resume?job=${encodeURIComponent(item.job_id)}`)}>
                        <FileText className="mr-2 h-4 w-4" />去简历工作台
                      </Button>
                    )}
                  </div>
                )}
              </div>
            )
          })}
          {!visibleHistory.length && (
            <EmptyState
              icon={Radar}
              title="暂无待处理的 HR 消息"
              description="监测运行时会自动检查新回复；发现 HR 要简历或提问时，会出现在这里等你处理。"
              steps={['确认投递后开启监测', 'HR 回复自动入库', '在这里逐条处理']}
              action={
                <div className="flex flex-wrap items-center justify-center gap-2">
                  <Button variant="secondary" size="sm" onClick={() => navigate('/config')}>
                    配置监测规则
                  </Button>
                  <Button size="sm" disabled={startingMonitor} onClick={() => void startMonitorRound()}>
                    {startingMonitor ? '启动中…' : '启动一轮监测'}
                  </Button>
                </div>
              }
            />
          )}
        </div>
      </div>
      <DoctorPanel />
      <RunsPanel />
      <DeliveryLogPanel />

      <ConfirmDialog
        open={dismissTarget !== null}
        onClose={() => setDismissTarget(null)}
        onConfirm={() => void confirmDismissReply()}
        title="放弃这条待回复建议？"
        description="放弃后不会发送消息，也不会把岗位标记为拒绝。"
        confirmLabel="确定放弃"
        variant="danger"
      />
    </div>
  )
}
