import { Link } from 'react-router-dom'
import { Building2, Check, ExternalLink, Eye, FileText, Send, Sparkles, XCircle } from 'lucide-react'
import type { Job } from '@/hooks/useDashboard'
import { Button } from '@/components/ui/button'
import { CompanyAvatar } from '@/components/jobs/CompanyAvatar'
import { HrAvatar } from '@/components/jobs/HrAvatar'
import { waitingDays } from '@/components/jobs/JobCards'
import { humanizeScoreReason } from '@/lib/format'
import { cn } from '@/lib/utils'

interface JobPreviewPaneProps {
  job: Job | null
  selected: boolean
  onToggleSelect: () => void
  onDeliverSingle: () => void
  onOpenFullModal: () => void
  onReject: () => void
}

function safeExternalUrl(url?: string | null): string | null {
  if (!url) return null
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? parsed.toString() : null
  } catch {
    return null
  }
}

const CHANNEL_LABELS: Record<string, string> = {
  search: '搜索流',
  recommendation: '推荐页',
}

/** 确认队列宽屏双栏右侧吸顶详情面板：配合 J/K/Space/R 零弹窗高速分拣 */
export function JobPreviewPane({
  job,
  selected,
  onToggleSelect,
  onDeliverSingle,
  onOpenFullModal,
  onReject,
}: JobPreviewPaneProps) {
  if (!job) {
    return (
      <aside className="hidden rounded-card border border-dashed border-card-border bg-surface-hover/60 p-8 text-center text-xs text-muted xl:flex xl:flex-col xl:items-center xl:justify-center">
        点击左侧任意岗位卡片，或按 J / K 键切换，即可在此即时阅读完整 JD 与 AI 评分依据。
      </aside>
    )
  }

  const score = Number(job.score || 0)
  const days = waitingDays(job)
  const href = safeExternalUrl(job.url)
  const channels = (job.source_channels?.length ? job.source_channels : [job.source_channel || 'search']).filter(Boolean)

  return (
    <aside
      aria-label="当前岗位实时预览"
      className="hidden self-start rounded-card border border-card-border bg-surface-hover/55 p-5 xl:sticky xl:top-20 xl:block xl:max-h-[calc(100vh-148px)] xl:overflow-y-auto"
    >
      {/* 头部摘要 */}
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          <CompanyAvatar company={job.company} logoPath={job.company_logo_path} size={42} />
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-xs font-semibold text-primary">{job.company}</span>
              {channels.map(ch => (
                <span
                  key={ch}
                  className="rounded-full border border-card-border bg-card px-2 py-0.5 text-[10px] font-medium text-muted"
                >
                  {CHANNEL_LABELS[ch] || ch}
                </span>
              ))}
              {days >= 2 && (
                <span className={cn('text-[11px]', days > 7 ? 'font-semibold text-warning' : 'text-muted-3')}>
                  · 已等 {days} 天
                </span>
              )}
            </div>
            <h3 className="mt-0.5 text-lg font-bold leading-snug text-foreground">{job.title}</h3>
            <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted">
              <span className="font-semibold text-foreground">{job.salary || '薪资面议'}</span>
              {job.city && <span>· {job.city}</span>}
              {job.education && <span>· {job.education}</span>}
              {job.experience && <span>· {job.experience}</span>}
            </div>
          </div>
        </div>
        {score > 0 && (
          <div
            className={cn(
              'flex h-12 w-12 shrink-0 flex-col items-center justify-center rounded-full border-2 font-bold tabular-nums',
              score >= 85
                ? 'border-success/50 bg-success/10 text-success'
                : score >= 75
                  ? 'border-primary/50 bg-accent-soft text-primary'
                  : 'border-card-border bg-card text-foreground',
            )}
            title={`AI 匹配评分 ${score} 分`}
          >
            <span className="text-base leading-none">{score}</span>
            <span className="mt-0.5 text-[9px] font-medium opacity-80">匹配分</span>
          </div>
        )}
      </div>

      {/* 快捷拍板操作条 */}
      <div className="mt-4 flex flex-wrap items-center gap-2 border-y border-card-border py-3">
        <Button
          size="sm"
          variant={selected ? 'default' : 'secondary'}
          onClick={onToggleSelect}
        >
          <Check className="mr-1.5 h-3.5 w-3.5" />
          {selected ? '已勾选待投递' : '勾选此岗（Space）'}
        </Button>
        <Button size="sm" variant="secondary" onClick={onDeliverSingle}>
          <Send className="mr-1.5 h-3.5 w-3.5" />
          单独投递
        </Button>
        <Link
          to={`/resume?job=${encodeURIComponent(job.id)}`}
          className="inline-flex h-8 items-center gap-1.5 rounded-control border border-card-border bg-card px-3 text-xs font-semibold text-foreground transition-soft hover:border-primary/40 hover:bg-accent-soft hover:text-primary"
        >
          <FileText className="h-3.5 w-3.5" />
          定制简历
        </Link>
        <div className="ml-auto flex items-center gap-1">
          <Button
            variant="ghost"
            size="icon"
            onClick={onOpenFullModal}
            aria-label="打开完整弹窗与福利核验"
            title="完整弹窗与福利核验（Enter）"
          >
            <Eye className="h-4 w-4" />
          </Button>
          {href && (
            <Button
              variant="ghost"
              size="icon"
              onClick={() => window.open(href, '_blank', 'noopener,noreferrer')}
              aria-label="打开岗位原网页"
              title="打开岗位原网页"
            >
              <ExternalLink className="h-4 w-4" />
            </Button>
          )}
          <Button
            variant="ghost"
            size="icon"
            onClick={onReject}
            aria-label="放弃此岗位"
            title="放弃此岗位（R）"
            className="text-muted hover:text-danger"
          >
            <XCircle className="h-4 w-4" />
          </Button>
        </div>
      </div>

      {/* AI 评分依据 */}
      {job.score_reason && (
        <div className="mt-4 rounded-2xl border border-primary/25 bg-card p-3.5">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-primary">
            <Sparkles className="h-3.5 w-3.5" />
            AI 评分依据
          </div>
          <p className="mt-1.5 text-[13px] leading-6 text-foreground">
            {humanizeScoreReason(job.score_reason)}
          </p>
        </div>
      )}

      {/* 招聘者与公司信息 */}
      {(job.hr_name || job.hr_active || job.company_intro) && (
        <div className="mt-3 grid gap-2.5">
          {(job.hr_name || job.hr_active) && (
            <div className="flex items-center gap-2.5 rounded-2xl border border-card-border bg-card px-3.5 py-2.5 text-xs">
              <HrAvatar company={job.company} hrName={job.hr_name} avatarPath={job.hr_avatar_path} size={28} />
              <div className="min-w-0">
                <div className="font-semibold text-foreground">
                  {job.hr_name || '招聘者'}
                  {job.hr_title ? <span className="font-normal text-muted"> · {job.hr_title}</span> : null}
                </div>
                {job.hr_active && <div className="text-[11px] text-success">{job.hr_active}</div>}
              </div>
            </div>
          )}
          {job.company_intro && (
            <div className="rounded-2xl border border-card-border bg-card px-3.5 py-2.5 text-xs leading-5 text-muted">
              <div className="mb-1 flex items-center gap-1.5 font-semibold text-foreground">
                <Building2 className="h-3.5 w-3.5 text-muted" />
                公司简介
              </div>
              {job.company_intro}
            </div>
          )}
        </div>
      )}

      {/* 完整岗位 JD */}
      <div className="mt-4 rounded-2xl border border-card-border bg-card p-4">
        <div className="text-xs font-semibold text-foreground">岗位职责与任职要求（JD 原文）</div>
        <div className="mt-2 whitespace-pre-wrap text-[13px] leading-6 text-muted">
          {(job.jd || '').trim() || '暂无岗位 JD 原文。'}
        </div>
      </div>
    </aside>
  )
}
