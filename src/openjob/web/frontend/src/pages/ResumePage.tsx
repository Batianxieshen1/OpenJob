import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { EmptyState } from '@/components/ui/EmptyState'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { useToast } from '@/components/ui/ToastProvider'
import { extractApiError } from '@/lib/api'
import { Check, CheckCircle2, CheckCheck, Copy, FileText, History, Pencil, RotateCcw } from 'lucide-react'
import { computeLengthBudget, computeTextDiff } from '@/lib/textDiff'
import { reassembleResume } from '@/lib/resumeReassemble'
import { cn } from '@/lib/utils'

interface JobLite {
  id: string
  title: string
  company: string
  resume_status?: string | null
}

const MATERIAL_TYPE_LABELS: Record<string, string> = {
  experience: '经历',
  project: '项目',
  award: '奖项',
  student_work: '学生工作',
  campus_activity: '校园活动',
  skill_evidence: '技能佐证',
  certification: '证书',
  other: '其他',
}
const TYPE_LABEL = (t: string) => MATERIAL_TYPE_LABELS[t] || t

interface DiffBlock {
  section: string
  before: string
  after: string
  reason: string
  risk: string
  adopted: boolean
  material_ids?: string[]
}

interface ResumeVersion {
  id: string
  version: number
  status: string
  pdf_path: string | null
  docx_path?: string | null
  risk_flags_json: string | null
  error: string | null
}

const RESUME_STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  review: '审阅态',
  exported: '已导出',
  sent: '已发送',
  failed: '生成失败',
}

function resumeStatusLabel(status?: string | null) {
  return (status && RESUME_STATUS_LABELS[status]) || status || '审阅态'
}

interface MaterialSnapshot {
  id: string
  type: string
  title: string
  organization?: string
  role?: string
  target_directions?: string[]
}

interface VersionDetail extends ResumeVersion {
  material_library_sha256?: string | null
  material_selection_json?: string | null
  material_candidates_json?: string | null
  base_resume_id?: string | null
  jd_analysis_json: string | null
  match_report_json: string | null
  diff_json: string | null
  content_md: string | null
  base_md: string | null
}

type Phase = 'idle' | 'generating' | 'ready' | 'failed'

async function postJson(url: string, body?: unknown) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(extractApiError(data, `请求失败（${res.status}）`))
  return data
}

export default function ResumePage() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const { toast } = useToast()
  const [jobs, setJobs] = useState<JobLite[]>([])
  const [jobsLoading, setJobsLoading] = useState(true)
  const [selectedJobId, setSelectedJobId] = useState('')
  const [phase, setPhase] = useState<Phase>('idle')
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [versions, setVersions] = useState<ResumeVersion[]>([])
  const [detail, setDetail] = useState<VersionDetail | null>(null)
  const [diff, setDiff] = useState<DiffBlock[]>([])
  const [initialDiff, setInitialDiff] = useState<DiffBlock[]>([])
  const [editingIndex, setEditingIndex] = useState<number | null>(null)
  const [copiedPreview, setCopiedPreview] = useState(false)
  const [saving, setSaving] = useState(false)
  const [exporting, setExporting] = useState<'docx' | 'pdf' | null>(null)
  const [markingSent, setMarkingSent] = useState(false)
  const [confirmRegenOpen, setConfirmRegenOpen] = useState(false)
  const [baseName, setBaseName] = useState('')
  const [diffViewMode, setDiffViewMode] = useState<'inline' | 'stacked'>('inline')

  const requestedJob = searchParams.get('job')

  const loadJobs = useCallback(async (directJobId?: string | null) => {
    setJobsLoading(true)
    try {
      const res = await fetch('/api/jobs?limit=100', { cache: 'no-store' })
      const data = await res.json().catch(() => null)
      if (!res.ok) throw new Error(extractApiError(data, `加载岗位列表失败（HTTP ${res.status}）`))
      let list: JobLite[] = Array.isArray(data) ? data : (Array.isArray(data?.items) ? data.items : [])
      // 有简历版本的岗位永远置顶（不受前 100 限制）
      try {
        const versionsRes = await fetch('/api/resume/jobs-with-versions', { cache: 'no-store' })
        if (versionsRes.ok) {
          const versionsData = await versionsRes.json().catch(() => null)
          const withVersions: JobLite[] = (versionsData?.jobs || []).map((j: { id: string; title: string; company: string }) => ({
            id: j.id,
            title: j.title,
            company: j.company,
          }))
          list = [...withVersions, ...list.filter(j => !withVersions.some(w => w.id === j.id))]
        }
      } catch {
        // 置顶列表非关键，失败时仍展示主列表
      }
      // 直达岗位不在列表时，单独拉取并置顶显示
      if (directJobId && !list.some(j => j.id === directJobId)) {
        const detailRes = await fetch(`/api/jobs/${encodeURIComponent(directJobId)}`, { cache: 'no-store' })
        if (detailRes.ok) {
          const detailJob = await detailRes.json().catch(() => null)
          if (detailJob?.id) list = [detailJob, ...list]
        }
      }
      setJobs(list)
    } catch (e) {
      setJobs([])
      setError(e instanceof Error ? e.message : '加载岗位列表失败')
    } finally {
      setJobsLoading(false)
    }
  }, [])

  const versionsSeqRef = useRef(0)
  const detailSeqRef = useRef(0)

  const loadVersions = useCallback(async (jobId: string) => {
    if (!jobId) return undefined
    const seq = ++versionsSeqRef.current
    try {
      const res = await fetch(`/api/resume/${encodeURIComponent(jobId)}/versions`, { cache: 'no-store' })
      const data = await res.json().catch(() => null)
      if (seq !== versionsSeqRef.current) return undefined
      if (!res.ok) {
        setError(extractApiError(data, `加载简历版本失败（HTTP ${res.status}）`))
        setVersions([])
        setDetail(null)
        setDiff([])
        setBaseName('')
        return undefined
      }
      const list = Array.isArray(data?.versions) ? (data.versions as ResumeVersion[]) : []
      setVersions(list)
      if (list.length > 0) {
        return list[0].id
      }
      setDetail(null)
      setDiff([])
      setBaseName('')
      return undefined
    } catch (e) {
      if (seq !== versionsSeqRef.current) return undefined
      setError(e instanceof Error ? e.message : '加载简历版本失败')
      return undefined
    }
  }, [])

  const loadDetail = useCallback(async (resumeId: string) => {
    const seq = ++detailSeqRef.current
    const res = await fetch(`/api/resume/version/${encodeURIComponent(resumeId)}`, { cache: 'no-store' })
    if (!res.ok) {
      if (seq === detailSeqRef.current) {
        const errPayload = await res.json().catch(() => null)
        setError(extractApiError(errPayload, `加载简历详情失败（HTTP ${res.status}）`))
        setDetail(null)
        setDiff([])
        setBaseName('')
      }
      return
    }
    const data: VersionDetail = await res.json()
    if (seq !== detailSeqRef.current) return
    setDetail(data)
    try {
      const parsed = data.diff_json ? (JSON.parse(data.diff_json) as DiffBlock[]) : []
      setDiff(parsed)
      setInitialDiff(parsed)
      setEditingIndex(null)
    } catch {
      setDiff([])
      setInitialDiff([])
      setEditingIndex(null)
    }
    if (data.base_resume_id) {
      try {
        const basesRes = await fetch('/api/resume/bases', { cache: 'no-store' })
        const basesData = basesRes.ok ? await basesRes.json().catch(() => null) : null
        if (seq !== detailSeqRef.current) return
        const match = (basesData?.bases || []).find((b: { id: string }) => b.id === data.base_resume_id)
        setBaseName(match?.name || '')
      } catch {
        if (seq === detailSeqRef.current) setBaseName('')
      }
    } else {
      setBaseName('')
    }
  }, [])

  useEffect(() => {
    if (requestedJob) setSelectedJobId(requestedJob)
    void loadJobs(requestedJob)
  }, [requestedJob, loadJobs])

  const refreshCurrent = useCallback(
    async (jobId: string) => {
      const latestId = await loadVersions(jobId)
      if (latestId) await loadDetail(latestId)
    },
    [loadVersions, loadDetail],
  )

  useEffect(() => {
    setError('')
    setNotice('')
    if (selectedJobId) {
      void refreshCurrent(selectedJobId)
    } else {
      versionsSeqRef.current += 1
      detailSeqRef.current += 1
      setVersions([])
      setDetail(null)
      setDiff([])
      setBaseName('')
    }
  }, [selectedJobId, refreshCurrent])

  const generate = async (confirmRegenerate: boolean) => {
    if (!selectedJobId) return
    setPhase('generating')
    setError('')
    setNotice('')
    try {
      const data = await postJson('/api/resume/generate', {
        job_id: selectedJobId,
        confirm_regenerate: confirmRegenerate,
      })
      const msg = data.reused ? '已有定制简历，直接复用。' : '定制简历已生成，请逐块审阅。'
      setNotice(msg)
      toast({ title: msg, tone: 'success' })
      await refreshCurrent(selectedJobId)
      setPhase('ready')
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e)
      setError(msg)
      toast({ title: '生成失败', description: msg, tone: 'error' })
      setPhase('failed')
      await loadVersions(selectedJobId)
    }
  }

  const currentVersionStatus = useMemo(
    () => versions.find(v => v.id === detail?.id)?.status || detail?.status || 'review',
    [versions, detail],
  )
  const isSentVersion = currentVersionStatus === 'sent'
  const isExportedOrSent = currentVersionStatus === 'exported' || currentVersionStatus === 'sent'

  const toggleBlock = (index: number) => {
    if (isSentVersion) return
    setDiff(prev => prev.map((b, i) => (i === index ? { ...b, adopted: !b.adopted } : b)))
  }

  const updateBlockAfter = (index: number, nextAfter: string) => {
    if (isSentVersion) return
    setDiff(prev => prev.map((b, i) => (i === index ? { ...b, after: nextAfter, adopted: true } : b)))
  }

  const resetBlockToAi = (index: number) => {
    if (isSentVersion) return
    const original = initialDiff[index]
    if (!original) return
    setDiff(prev => prev.map((b, i) => (i === index ? { ...b, after: original.after } : b)))
  }

  const setAllAdopted = (adopted: boolean) => {
    if (isSentVersion || !diff.length) return
    setDiff(prev => prev.map(b => ({ ...b, adopted })))
  }

  const saveDiff = async () => {
    if (!detail || isSentVersion) return
    setSaving(true)
    setError('')
    try {
      const res = await fetch(`/api/resume/version/${encodeURIComponent(detail.id)}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ diff }),
      })
      const data = await res.json().catch(() => null)
      if (!res.ok) throw new Error(extractApiError(data, '保存失败'))
      const msg = '审阅结果已保存，简历已重新合成。'
      setNotice(msg)
      toast({ title: msg, tone: 'success' })
      await loadDetail(detail.id)
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e)
      setError(msg)
      toast({ title: '保存失败', description: msg, tone: 'error' })
    } finally {
      setSaving(false)
    }
  }

  const exportFile = async (format: 'docx' | 'pdf') => {
    if (!detail) return
    setExporting(format)
    setError('')
    try {
      const data = await postJson(`/api/resume/version/${encodeURIComponent(detail.id)}/export`, { format })
      const label = format === 'pdf' ? 'PDF' : 'Word'
      const msg = `${label} 简历已导出${data.path ? `：${data.path}` : ''}`
      setNotice(msg)
      toast({ title: `${label} 简历已导出`, tone: 'success' })
      await loadDetail(detail.id)
      await loadVersions(selectedJobId)
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e)
      setError(msg)
      toast({ title: '导出失败', description: msg, tone: 'error' })
    } finally {
      setExporting(null)
    }
  }

  const markSent = async () => {
    if (!detail || markingSent) return
    setMarkingSent(true)
    setError('')
    try {
      await postJson(`/api/resume/version/${encodeURIComponent(detail.id)}/mark-sent`, {
        job_id: selectedJobId,
      })
      const msg = '已标记为人工发送，投递台账已记录。'
      setNotice(msg)
      toast({ title: msg, tone: 'success' })
      await loadVersions(selectedJobId)
      await loadDetail(detail.id)
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e)
      setError(msg)
      toast({ title: '标记失败', description: msg, tone: 'error' })
    } finally {
      setMarkingSent(false)
    }
  }

  const jdSummary = useMemo(() => {
    if (!detail?.jd_analysis_json) return null
    try {
      const jd = JSON.parse(detail.jd_analysis_json)
      return {
        title: jd.title as string,
        hard: (jd.hard_requirements || []) as { skill: string; weight: number; required: boolean }[],
        keywords: (jd.keywords || []) as string[],
      }
    } catch {
      return null
    }
  }, [detail])

  const hasDirtyDiff = detail?.diff_json ? JSON.stringify(diff) !== detail.diff_json : false
  const livePreviewMd = useMemo(
    () => (detail ? reassembleResume(detail.base_md, diff, detail.content_md) : ''),
    [detail, diff],
  )
  const copyLivePreview = async () => {
    if (!livePreviewMd) return
    try {
      await navigator.clipboard.writeText(livePreviewMd)
      setCopiedPreview(true)
      window.setTimeout(() => setCopiedPreview(false), 1800)
    } catch {
      // Clipboard unavailable
    }
  }
  const diffStats = useMemo(() => {
    const adoptedCount = diff.filter(b => b.adopted).length
    let netDelta = 0
    for (const b of diff) {
      if (!b.adopted) continue
      netDelta += computeLengthBudget(b.before, b.after).delta
    }
    return { adoptedCount, total: diff.length, netDelta }
  }, [diff])

  return (
    <div className="rise-in mx-auto max-w-[1440px] space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="t-h1 hidden lg:block">简历工作台</h1>
          <p className="mt-1 text-[13px] text-muted">
            按 JD 定制简历：逐块审阅修改，确认后导出 Word / PDF；发送永远由你手动完成。
            {baseName && <span className="ml-2 rounded bg-accent-soft px-1.5 py-0.5 text-primary">底稿：{baseName}</span>}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="选择目标岗位"
            value={selectedJobId}
            onChange={e => setSelectedJobId(e.target.value)}
            className="h-9 min-w-0 flex-1 rounded-control border border-card-border bg-card px-3 text-sm sm:min-w-64 sm:flex-none"
          >
            <option value="">{jobsLoading ? '加载岗位…' : '选择岗位'}</option>
            {jobs.map(j => (
              <option key={j.id} value={j.id}>
                {j.company} · {j.title}
                {j.resume_status ? `（${j.resume_status}）` : ''}
              </option>
            ))}
          </select>
          <Button
            onClick={() => generate(false)}
            disabled={!selectedJobId || phase === 'generating'}
            className="w-full sm:w-auto"
          >
            {phase === 'generating' ? '生成中…' : '按此 JD 优化'}
          </Button>
        </div>
      </header>

      {!selectedJobId && (
        <section className="rise-in rounded-module border border-card-border bg-card p-6 shadow-card">
          <ol className="grid gap-3 sm:grid-cols-3">
            {[
              { step: '1', title: '上传简历底稿', desc: '配置页上传一页式 Word 底稿，支持多方向。' },
              { step: '2', title: '选择目标岗位', desc: '在上方下拉中挑选已评分的岗位。' },
              { step: '3', title: '生成并导出', desc: 'AI 按 JD 定向改写，确认后导出 docx。' },
            ].map(item => (
              <li key={item.step} className="rounded-2xl border border-card-border bg-surface-hover p-4">
                <span className="flex h-7 w-7 items-center justify-center rounded-full bg-ink text-xs font-semibold text-shell">{item.step}</span>
                <div className="mt-2 text-sm font-semibold text-foreground">{item.title}</div>
                <p className="mt-1 text-xs leading-5 text-muted">{item.desc}</p>
              </li>
            ))}
          </ol>
          <div className="mt-4 flex flex-wrap items-center justify-end gap-2">
            <Button variant="secondary" size="sm" onClick={() => navigate('/config')}>上传简历底稿</Button>
            <Button variant="secondary" size="sm" onClick={() => navigate('/jobs')}>去岗位池挑选岗位</Button>
          </div>
        </section>
      )}

      {error && (
        <div className="rounded-card border border-danger/40 bg-danger/5 px-4 py-3 text-sm text-danger">{error}</div>
      )}
      {notice && (
        <div className="rounded-card border border-card-border bg-card px-4 py-3 text-sm text-foreground">{notice}</div>
      )}

      {selectedJobId && phase === 'generating' && (
        <div className="grid gap-4 lg:grid-cols-2">
          <div className="space-y-3">
            <div className="skeleton h-8 w-1/3" />
            <div className="skeleton h-24 w-full" />
            <div className="skeleton h-24 w-full" />
          </div>
          <div className="skeleton h-96 w-full" />
        </div>
      )}

      {selectedJobId && phase !== 'generating' && detail && (
        <div className="grid gap-4 lg:grid-cols-[280px_minmax(0,1fr)_minmax(0,1fr)]">
          {/* 左：JD 要点 + 版本 */}
          <div className="space-y-4">
            <Card>
              <CardHeader>
                <CardTitle className="text-sm">JD 要点</CardTitle>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                {jdSummary ? (
                  <>
                    <div className="font-medium">{jdSummary.title}</div>
                    <ul className="space-y-1 text-muted">
                      {jdSummary.hard.map(h => (
                        <li key={h.skill}>
                          [{h.required ? '硬性' : '加分'}] {h.skill}
                        </li>
                      ))}
                    </ul>
                    <div className="flex flex-wrap gap-1 pt-1">
                      {jdSummary.keywords.map(k => (
                        <span key={k} className="rounded-control bg-accent-soft px-1.5 py-0.5 text-primary">
                          {k}
                        </span>
                      ))}
                    </div>
                  </>
                ) : (
                  <p className="text-muted">暂无 JD 解析结果。</p>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="text-sm">版本</CardTitle>
              </CardHeader>
              <CardContent className="space-y-1 text-xs">
                {versions.length === 0 && (
                  <EmptyState
                    size="sm"
                    icon={History}
                    title="还没有简历版本"
                    description="选择岗位后在右侧点「生成定制简历」，第一个版本会出现在这里。"
                  />
                )}
                {versions.map(v => (
                  <button
                    key={v.id}
                    onClick={() => loadDetail(v.id)}
                    className={`flex w-full items-center justify-between rounded-control px-2 py-1.5 transition-soft hover:bg-surface-hover ${
                      v.id === detail.id ? 'bg-accent-soft text-primary' : ''
                    }`}
                  >
                    <span>v{v.version}</span>
                    <span className="text-muted">{resumeStatusLabel(v.status)}</span>
                  </button>
                ))}
              </CardContent>
            </Card>
          </div>

          {/* 中：diff 逐块审阅 */}
          <div className="space-y-3">
            {(() => {
              try {
                const selection = detail?.material_selection_json ? (JSON.parse(detail.material_selection_json) as MaterialSnapshot[]) : []
                if (!selection.length) return null
                return (
                  <section className="rounded-card border border-card-border bg-card p-4">
                    <h3 className="text-xs font-bold text-muted">本版本素材（可追溯，AI 只引用以下真实素材）</h3>
                    <ul className="mt-2 space-y-1">
                      {selection.map(m => {
                        const usedCount = diff.filter(b => (b.material_ids || []).includes(m.id)).length
                        return (
                          <li key={m.id} className="flex flex-wrap items-center gap-2 text-xs">
                            <span className="rounded-full bg-accent-soft px-2 py-0.5 font-semibold text-primary">{m.id}</span>
                            <span className="text-foreground">{m.title}</span>
                            <span className="text-muted-3">{TYPE_LABEL(m.type)}</span>
                            {usedCount > 0 && <span className="text-success">已引用 {usedCount} 处</span>}
                          </li>
                        )
                      })}
                    </ul>
                  </section>
                )
              } catch {
                return null
              }
            })()}
            <div className="space-y-2 rounded-card border border-card-border bg-card p-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-sm font-bold">修改对照（{diff.length} 处）</h2>
                  {diff.length > 0 && (
                    <>
                      <span className="rounded-full bg-accent-soft px-2 py-0.5 text-[11px] font-semibold tabular-nums text-primary">
                        已采纳 {diffStats.adoptedCount}/{diffStats.total}
                      </span>
                      <span
                        className={cn(
                          'rounded-full border px-2 py-0.5 text-[11px] font-medium tabular-nums',
                          diffStats.netDelta > 45
                            ? 'border-warning/40 bg-warning/10 text-warning'
                            : 'border-card-border bg-surface-hover text-muted',
                        )}
                        title="所有已采纳修改块的净字数变化，用于控制一页式简历版式"
                      >
                        净字数 {diffStats.netDelta > 0 ? `+${diffStats.netDelta}` : diffStats.netDelta}
                      </span>
                    </>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {!isSentVersion && (
                    <Button size="sm" variant="secondary" onClick={saveDiff} disabled={!hasDirtyDiff || saving}>
                      {saving ? '保存中…' : hasDirtyDiff ? '保存审阅' : '已保存'}
                    </Button>
                  )}
                  {currentVersionStatus === 'review' && (
                    <>
                      <Button size="sm" onClick={() => exportFile('docx')} disabled={exporting !== null}>
                        {exporting === 'docx' ? '导出中…' : '导出 Word'}
                      </Button>
                      <Button size="sm" variant="secondary" onClick={() => exportFile('pdf')} disabled={exporting !== null}>
                        {exporting === 'pdf' ? '导出中…' : '导出 PDF'}
                      </Button>
                    </>
                  )}
                  {currentVersionStatus === 'exported' && (
                    <>
                      {!detail.pdf_path && (
                        <Button size="sm" variant="secondary" onClick={() => exportFile('pdf')} disabled={exporting !== null}>
                          {exporting === 'pdf' ? '导出中…' : '补导 PDF'}
                        </Button>
                      )}
                      <Button size="sm" onClick={markSent} disabled={markingSent}>
                        {markingSent ? '标记中…' : '标记已发送'}
                      </Button>
                    </>
                  )}
                  {isSentVersion && (
                    <span className="rounded-full bg-success/10 px-2.5 py-1 text-xs font-semibold text-success">已发送</span>
                  )}
                </div>
              </div>
              {diff.length > 0 && (
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-card-border pt-2 text-[11px]">
                  <div className="inline-flex items-center gap-0.5 rounded-full border border-card-border bg-surface-hover p-0.5">
                    <button
                      type="button"
                      onClick={() => setDiffViewMode('inline')}
                      className={cn(
                        'rounded-full px-2.5 py-0.5 font-medium transition-soft',
                        diffViewMode === 'inline' ? 'bg-card text-foreground shadow-sm' : 'text-muted hover:text-foreground',
                      )}
                    >
                      行内增删高亮
                    </button>
                    <button
                      type="button"
                      onClick={() => setDiffViewMode('stacked')}
                      className={cn(
                        'rounded-full px-2.5 py-0.5 font-medium transition-soft',
                        diffViewMode === 'stacked' ? 'bg-card text-foreground shadow-sm' : 'text-muted hover:text-foreground',
                      )}
                    >
                      上下对照
                    </button>
                  </div>
                  {!isSentVersion && (
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        disabled={diffStats.adoptedCount === diffStats.total}
                        onClick={() => setAllAdopted(true)}
                        className="inline-flex items-center gap-1 rounded-control border border-card-border bg-surface-hover px-2 py-1 font-medium text-muted transition-soft hover:border-primary/40 hover:text-primary disabled:opacity-40"
                      >
                        <CheckCheck className="h-3 w-3" />
                        全部采纳
                      </button>
                      <button
                        type="button"
                        disabled={diffStats.adoptedCount === 0}
                        onClick={() => setAllAdopted(false)}
                        className="inline-flex items-center gap-1 rounded-control border border-card-border bg-surface-hover px-2 py-1 font-medium text-muted transition-soft hover:text-foreground disabled:opacity-40"
                      >
                        <RotateCcw className="h-3 w-3" />
                        全部撤销
                      </button>
                    </div>
                  )}
                </div>
              )}
            </div>
            {diff.length === 0 && (
              <EmptyState size="sm" icon={CheckCircle2} title="没有待审阅的修改块" />
            )}
            {diff.map((block, index) => {
              const budget = computeLengthBudget(block.before, block.after)
              const segments = diffViewMode === 'inline' ? computeTextDiff(block.before, block.after) : []
              const budgetRatio = budget.beforeLen > 0
                ? Math.min(100, Math.round((budget.afterLen / Math.max(budget.beforeLen, 1)) * 65))
                : 65
              return (
                <div
                  key={`${block.section}-${index}`}
                  className={cn(
                    'rounded-card border p-3.5 text-xs transition-soft',
                    block.adopted ? 'border-primary/30 bg-card shadow-sm' : 'border-card-border bg-surface-hover/65 opacity-85',
                  )}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex min-w-0 flex-wrap items-center gap-2">
                      <span className="font-semibold text-foreground">{block.section}</span>
                      <span
                        className={cn(
                          'rounded-full px-2 py-0.5 text-[10px] font-medium tabular-nums',
                          budget.tone === 'overflow'
                            ? 'bg-danger/10 text-danger'
                            : budget.tone === 'caution'
                              ? 'bg-warning/15 text-warning'
                              : 'bg-success/10 text-success',
                        )}
                      >
                        {budget.beforeLen}→{budget.afterLen} 字 · {budget.label}
                      </span>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      {!isSentVersion && (
                        <button
                          type="button"
                          onClick={() => setEditingIndex(prev => (prev === index ? null : index))}
                          className={cn(
                            'inline-flex items-center gap-1 rounded-control border px-2 py-0.5 text-[11px] font-medium transition-soft',
                            editingIndex === index
                              ? 'border-primary/40 bg-accent-soft text-primary'
                              : 'border-card-border bg-surface-hover text-muted hover:border-primary/40 hover:text-primary',
                          )}
                        >
                          <Pencil className="h-3 w-3" />
                          {editingIndex === index ? '完成微调' : '微调'}
                        </button>
                      )}
                      <label className={`flex shrink-0 items-center gap-1.5 text-muted ${isSentVersion ? 'cursor-not-allowed opacity-70' : 'cursor-pointer'}`}>
                        <input
                          type="checkbox"
                          checked={block.adopted}
                          disabled={isSentVersion}
                          onChange={() => toggleBlock(index)}
                          aria-label={`采纳或撤销修改块：${block.section}`}
                          className="accent-primary"
                        />
                        <span className={block.adopted ? 'font-semibold text-primary' : 'text-muted'}>
                          {block.adopted ? '已采纳' : '已撤销（保留原稿）'}
                        </span>
                      </label>
                    </div>
                  </div>

                  {/* 字数预算微条 */}
                  <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-surface-hover" aria-hidden>
                    <div
                      className={cn(
                        'h-full rounded-full transition-all',
                        budget.tone === 'overflow'
                          ? 'bg-danger'
                          : budget.tone === 'caution'
                            ? 'bg-warning'
                            : 'bg-success/80',
                      )}
                      style={{ width: `${budgetRatio}%` }}
                    />
                  </div>

                  {editingIndex === index && !isSentVersion ? (
                    <div className="mt-2.5 space-y-2 rounded-xl border border-primary/35 bg-surface-hover/80 p-2.5">
                      <div className="flex items-center justify-between gap-2 text-[11px]">
                        <span className="font-medium text-primary">行内微调（右侧预览即时联动，保存后过服务端事实校验）</span>
                        {initialDiff[index] && initialDiff[index].after !== block.after && (
                          <button
                            type="button"
                            onClick={() => resetBlockToAi(index)}
                            className="inline-flex items-center gap-1 text-muted hover:text-foreground"
                          >
                            <RotateCcw className="h-3 w-3" />
                            还原 AI 改写
                          </button>
                        )}
                      </div>
                      <textarea
                        value={block.after}
                        onChange={e => updateBlockAfter(index, e.target.value)}
                        rows={3}
                        aria-label={`微调修改块：${block.section}`}
                        className="w-full rounded-control border border-card-border bg-card p-2 text-xs leading-5 text-foreground outline-none focus:border-primary"
                      />
                      <p className="text-[11px] text-muted">
                        原文对照：<span className="line-through decoration-danger/50">{block.before}</span>
                      </p>
                    </div>
                  ) : diffViewMode === 'inline' ? (
                    <div className="mt-2.5 rounded-xl border border-card-border bg-surface-hover/70 p-2.5 text-[12px] leading-6 whitespace-pre-wrap">
                      {!block.adopted ? (
                        <span className="text-muted">{block.before}</span>
                      ) : (
                        segments.map((seg, segIdx) => {
                          if (seg.type === 'del') {
                            return (
                              <del
                                key={segIdx}
                                className="mx-0.5 rounded bg-danger/12 px-1 py-0.5 text-danger/90 line-through decoration-danger/70"
                              >
                                {seg.text}
                              </del>
                            )
                          }
                          if (seg.type === 'add') {
                            return (
                              <ins
                                key={segIdx}
                                className="mx-0.5 rounded bg-success/15 px-1 py-0.5 font-medium text-foreground no-underline ring-1 ring-inset ring-success/30"
                              >
                                {seg.text}
                              </ins>
                            )
                          }
                          return <span key={segIdx} className="text-foreground/90">{seg.text}</span>
                        })
                      )}
                    </div>
                  ) : (
                    <>
                      <p className="mt-2.5 rounded-control border border-danger/20 bg-danger/5 p-2 leading-5 text-muted line-through decoration-danger/60">
                        {block.before}
                      </p>
                      <p className="mt-1.5 rounded-control border border-success/25 bg-success/5 p-2 whitespace-pre-wrap leading-5 text-foreground">
                        {block.after}
                      </p>
                    </>
                  )}

                  <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px]">
                    <span className="font-medium text-primary">来源素材：{block.material_ids?.join('、') || '无'}</span>
                    <span className="text-muted">理由：{block.reason}</span>
                  </div>
                  {block.risk && (
                    <p className="mt-1.5 rounded-control bg-warning/10 px-2.5 py-1 text-warning">待核实：{block.risk}</p>
                  )}
                </div>
              )
            })}
          </div>

          {/* 右：实时预览 */}
          <Card className="self-start">
            <CardHeader className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <CardTitle className="text-sm">实时预览</CardTitle>
                {hasDirtyDiff && (
                  <span className="rounded-full bg-warning/15 px-2 py-0.5 text-[10px] font-semibold text-warning">
                    实时合成 · 未保存
                  </span>
                )}
              </div>
              <span className="flex flex-wrap items-center gap-2 text-xs">
                <button
                  type="button"
                  onClick={() => void copyLivePreview()}
                  className="inline-flex items-center gap-1 rounded-control border border-card-border bg-card px-2 py-0.5 text-[11px] text-muted transition-soft hover:text-foreground"
                >
                  {copiedPreview ? <Check className="h-3 w-3 text-success" /> : <Copy className="h-3 w-3" />}
                  {copiedPreview ? '已复制' : '复制全文'}
                </button>
                {isExportedOrSent && (
                  <>
                    {(detail.docx_path || !detail.pdf_path) && (
                      <a href={`/api/resume/version/${encodeURIComponent(detail.id)}/download?format=docx`} className="text-primary hover:underline">下载 Word</a>
                    )}
                    {detail.pdf_path && (
                      <a href={`/api/resume/version/${encodeURIComponent(detail.id)}/download?format=pdf`} className="text-primary hover:underline">下载 PDF</a>
                    )}
                  </>
                )}
                <span className="text-muted">{resumeStatusLabel(currentVersionStatus)}</span>
              </span>
            </CardHeader>
            <CardContent>
              {hasDirtyDiff && (
                <div className="mb-2.5 flex items-center justify-between gap-2 rounded-control border border-warning/35 bg-warning/10 px-2.5 py-1.5 text-[11px] text-warning">
                  <span>右侧已即时合成你的最新勾选/微调，点「保存审阅」落库并通过事实校验。</span>
                </div>
              )}
              <pre className="max-h-[70vh] overflow-y-auto whitespace-pre-wrap rounded-control bg-surface-hover p-3 text-xs leading-5">
                {livePreviewMd || '（无内容）'}
              </pre>
            </CardContent>
          </Card>
        </div>
      )}

      {selectedJobId && phase !== 'generating' && !detail && (
        <EmptyState
          icon={FileText}
          title="该岗位还没有定制简历"
          description="AI 会按这个岗位的 JD 定向改写简历底稿，确认后导出 docx。"
          action={<Button onClick={() => generate(false)}>生成第一版</Button>}
        />
      )}

      {/* 幂等复用后允许显式重新生成 */}
      {selectedJobId && detail && (
        <div className="text-center">
          <button
            type="button"
            onClick={() => setConfirmRegenOpen(true)}
            disabled={phase === 'generating'}
            className="text-xs text-muted underline-offset-2 transition-soft hover:text-foreground hover:underline"
          >
            重新生成新版本
          </button>
        </div>
      )}

      <ConfirmDialog
        open={confirmRegenOpen}
        onClose={() => setConfirmRegenOpen(false)}
        onConfirm={() => {
          setConfirmRegenOpen(false)
          void generate(true)
        }}
        title="重新生成新版本？"
        description="重新生成将调用 AI 产生一份新的定制简历版本，历史版本仍会保留。"
        confirmLabel="继续生成"
      />
    </div>
  )
}
