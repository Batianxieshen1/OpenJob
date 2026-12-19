import { useCallback, useEffect, useRef, useState } from 'react'
import {
  BookOpen,
  Check,
  ClipboardCopy,
  HelpCircle,
  MessageSquareQuote,
  RefreshCw,
  Save,
  ShieldAlert,
  Sparkles,
} from 'lucide-react'
import { Modal } from '@/components/ui/Modal'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { useToast } from '@/components/ui/ToastProvider'
import { extractApiError } from '@/lib/api'

interface CoreQuestion {
  question: string
  focus?: string
  angle?: string
}

interface GapDefense {
  gap?: string
  strategy?: string
}

export interface InterviewPrepData {
  job_id: string
  source: 'ai' | 'rule' | 'demo' | string
  opening_pitch: string
  core_questions: CoreQuestion[]
  gap_defenses: GapDefense[]
  reverse_questions: string[]
  notes: string
  markdown: string
  updated_at?: string
}

export interface InterviewPrepModalProps {
  open: boolean
  jobId: string | null
  company?: string | null
  jobTitle?: string | null
  onClose: () => void
}

function sourceLabel(source: string): { text: string; variant: 'success' | 'default' | 'warning' } {
  if (source === 'ai') return { text: 'AI 结合简历深度定制', variant: 'success' }
  if (source === 'demo') return { text: '演示模式范本', variant: 'default' }
  return { text: '离线结构化规则生成', variant: 'warning' }
}

/** 约面准备卡弹窗（基于原生 <dialog> Modal）：把投后闭环延伸至面试前 1 小时 */
export function InterviewPrepModal({ open, jobId, company, jobTitle, onClose }: InterviewPrepModalProps) {
  const { toast } = useToast()
  const [loading, setLoading] = useState(false)
  const [generating, setGenerating] = useState(false)
  const [savingNotes, setSavingNotes] = useState(false)
  const [prep, setPrep] = useState<InterviewPrepData | null>(null)
  const [notes, setNotes] = useState('')
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)
  const copyTimerRef = useRef<number | null>(null)

  useEffect(() => () => {
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current)
  }, [])

  const generatePrep = useCallback(async (targetId: string, regenerate: boolean) => {
    setGenerating(true)
    setError('')
    setNotice('')
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(targetId)}/interview-prep`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ regenerate }),
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok || !payload?.success) {
        throw new Error(extractApiError(payload, '生成面试准备卡失败'))
      }
      const data = payload.data?.prep as InterviewPrepData | null
      setPrep(data)
      setNotes(data?.notes || '')
      if (payload.data?.notice) setNotice(String(payload.data.notice))
      toast({
        title: regenerate ? '已重新生成约面准备卡' : '约面准备卡已就绪',
        description: '可一键复制 Markdown 归档至 Obsidian 或备忘录',
        tone: 'success',
      })
    } catch (err) {
      const msg = err instanceof Error ? err.message : '生成面试准备卡失败'
      setError(msg)
      toast({ title: '生成失败', description: msg, tone: 'error' })
    } finally {
      setGenerating(false)
    }
  }, [toast])

  useEffect(() => {
    if (!open || !jobId) return
    let alive = true
    setLoading(true)
    setError('')
    setNotice('')
    setCopied(false)

    fetch(`/api/jobs/${encodeURIComponent(jobId)}/interview-prep`, { cache: 'no-store' })
      .then(async res => {
        const payload = await res.json().catch(() => null)
        if (!res.ok || !payload?.success) {
          throw new Error(extractApiError(payload, '读取面试准备卡失败'))
        }
        return payload.data
      })
      .then(data => {
        if (!alive) return
        if (data?.exists && data?.prep) {
          setPrep(data.prep)
          setNotes(data.prep.notes || '')
        } else {
          setPrep(null)
          setNotes('')
          // 首次打开自动生成一份，省去多点一次的摩擦
          void generatePrep(jobId, false)
        }
      })
      .catch(err => {
        if (!alive) return
        setError(err instanceof Error ? err.message : '读取面试准备卡失败')
      })
      .finally(() => {
        if (alive) setLoading(false)
      })

    return () => {
      alive = false
    }
  }, [open, jobId, generatePrep])

  const handleCopyMarkdown = async () => {
    const md = (prep?.markdown || '').trim()
    if (!md) return
    try {
      await navigator.clipboard.writeText(md)
      setCopied(true)
      toast({ title: '已复制 Markdown 备考单', description: '可直接粘贴至 Obsidian、Notion 或备忘录', tone: 'success' })
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current)
      copyTimerRef.current = window.setTimeout(() => setCopied(false), 2000)
    } catch {
      toast({ title: '复制失败', description: '请手动选中内容复制', tone: 'warning' })
    }
  }

  const handleSaveNotes = async () => {
    if (!jobId || !prep || savingNotes) return
    setSavingNotes(true)
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/interview-prep/notes`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ notes }),
      })
      const payload = await res.json().catch(() => null)
      if (!res.ok || !payload?.success) {
        throw new Error(extractApiError(payload, '保存面试笔记失败'))
      }
      if (payload.data?.prep) {
        setPrep(payload.data.prep)
        setNotes(payload.data.prep.notes || '')
      }
      toast({ title: '面试笔记已保存', description: '已同步写入可复制 Markdown', tone: 'success' })
    } catch (err) {
      toast({
        title: '保存失败',
        description: err instanceof Error ? err.message : '保存面试笔记失败',
        tone: 'error',
      })
    } finally {
      setSavingNotes(false)
    }
  }

  const badge = prep ? sourceLabel(prep.source) : null
  const heading = company && jobTitle ? `约面准备卡 · ${company} - ${jobTitle}` : '约面准备卡'

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={heading}
      maxWidthClass="max-w-3xl"
      className="max-h-[86vh] overflow-y-auto"
    >
      <div className="space-y-4">
        {/* 顶部工具栏 */}
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-control border border-card-border bg-surface-hover/70 px-3.5 py-2.5">
          <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
            <BookOpen className="h-4 w-4 text-primary" />
            <span>基于该岗位 JD、评分缺口与你的最新简历生成，供面试前 1 小时快速复盘</span>
            {badge && <Badge variant={badge.variant}>{badge.text}</Badge>}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <Button
              type="button"
              size="sm"
              variant="secondary"
              disabled={!jobId || generating}
              onClick={() => jobId && void generatePrep(jobId, true)}
            >
              <RefreshCw className={`h-3.5 w-3.5 ${generating ? 'animate-spin' : ''}`} />
              {generating ? '生成中…' : '重新生成'}
            </Button>
            <Button
              type="button"
              size="sm"
              disabled={!prep?.markdown}
              onClick={() => void handleCopyMarkdown()}
            >
              {copied ? <Check className="h-3.5 w-3.5" /> : <ClipboardCopy className="h-3.5 w-3.5" />}
              {copied ? '已复制 Markdown' : '复制 Markdown'}
            </Button>
          </div>
        </div>

        {notice && (
          <div className="rounded-control border border-primary/25 bg-accent-soft/60 px-3.5 py-2 text-xs text-foreground">
            {notice}
          </div>
        )}

        {error && (
          <div className="rounded-control border border-danger/35 bg-danger/10 px-3.5 py-2.5 text-xs text-danger">
            {error}
          </div>
        )}

        {loading || (generating && !prep) ? (
          <div className="flex flex-col items-center justify-center gap-2.5 py-14 text-sm text-muted">
            <span className="h-5 w-5 animate-spin rounded-full border-2 border-primary border-t-transparent" />
            <span>正在为你梳理岗位 JD、核心追问与防守话术…</span>
          </div>
        ) : prep ? (
          <div className="space-y-4">
            {/* 1. 60 秒开场提纲 */}
            <section className="rounded-card border border-card-border bg-card p-4">
              <div className="flex items-center gap-2 text-xs font-semibold text-primary">
                <Sparkles className="h-3.5 w-3.5" />
                <span>60 秒针对性开场自我介绍</span>
              </div>
              <p className="mt-2 whitespace-pre-wrap text-sm leading-7 text-foreground">
                {prep.opening_pitch}
              </p>
            </section>

            {/* 2. 高频核心追问 */}
            <section className="rounded-card border border-card-border bg-card p-4">
              <div className="flex items-center gap-2 text-xs font-semibold text-foreground">
                <MessageSquareQuote className="h-3.5 w-3.5 text-primary" />
                <span>高频必问与项目深挖（{prep.core_questions.length} 题）</span>
              </div>
              <div className="mt-3 space-y-3">
                {prep.core_questions.map((item, idx) => (
                  <div key={idx} className="rounded-control border border-card-border/80 bg-surface-hover/50 p-3">
                    <p className="text-sm font-semibold text-foreground">
                      <span className="mr-1.5 font-mono text-xs text-primary">Q{idx + 1}.</span>
                      {item.question}
                    </p>
                    {item.focus && (
                      <p className="mt-1.5 text-xs text-muted">
                        <strong className="text-foreground">考察点：</strong>
                        {item.focus}
                      </p>
                    )}
                    {item.angle && (
                      <p className="mt-1 text-xs leading-relaxed text-muted">
                        <strong className="text-foreground">建议切入：</strong>
                        {item.angle}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            </section>

            {/* 3. 薄弱项防守 + 4. 高质量反问（双列排布） */}
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <section className="rounded-card border border-card-border bg-card p-4">
                <div className="flex items-center gap-2 text-xs font-semibold text-warning">
                  <ShieldAlert className="h-3.5 w-3.5" />
                  <span>薄弱项 / 缺口防守策略</span>
                </div>
                <ul className="mt-2.5 space-y-2.5 text-xs leading-relaxed">
                  {prep.gap_defenses.map((item, idx) => (
                    <li key={idx} className="rounded-control border border-card-border/70 bg-surface-hover/40 p-2.5">
                      <p className="font-semibold text-foreground">{item.gap || '潜在追问'}</p>
                      <p className="mt-1 text-muted">{item.strategy}</p>
                    </li>
                  ))}
                </ul>
              </section>

              <section className="rounded-card border border-card-border bg-card p-4">
                <div className="flex items-center gap-2 text-xs font-semibold text-foreground">
                  <HelpCircle className="h-3.5 w-3.5 text-primary" />
                  <span>高质量反问面试官</span>
                </div>
                <ul className="mt-2.5 space-y-2 text-xs leading-relaxed text-foreground">
                  {prep.reverse_questions.map((q, idx) => (
                    <li key={idx} className="flex items-start gap-2 rounded-control border border-card-border/70 bg-surface-hover/40 p-2.5">
                      <span className="mt-0.5 font-mono text-[11px] font-bold text-primary">0{idx + 1}</span>
                      <span>{q}</span>
                    </li>
                  ))}
                </ul>
              </section>
            </div>

            {/* 5. 面试复盘笔记 */}
            <section className="rounded-card border border-card-border bg-card p-4">
              <div className="flex items-center justify-between gap-2">
                <label htmlFor="interview-prep-notes" className="text-xs font-semibold text-foreground">
                  我的面试笔记 / 复盘备忘（保存后自动合并进 Markdown）
                </label>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  disabled={savingNotes || notes === (prep.notes || '')}
                  onClick={() => void handleSaveNotes()}
                >
                  <Save className="h-3.5 w-3.5" />
                  {savingNotes ? '保存中…' : '保存笔记'}
                </Button>
              </div>
              <textarea
                id="interview-prep-notes"
                rows={3}
                value={notes}
                onChange={e => setNotes(e.target.value)}
                placeholder="例如：周四 15:00 一面腾讯会议号、重点追问的业务指标、面后复盘要点…"
                className="mt-2 w-full rounded-control border border-card-border bg-surface-hover/40 px-3 py-2 text-xs leading-relaxed text-foreground placeholder:text-muted-3 focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/25"
              />
            </section>
          </div>
        ) : null}
      </div>
    </Modal>
  )
}
