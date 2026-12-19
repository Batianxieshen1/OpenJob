import { Check } from 'lucide-react'
import { computePipelineProgress } from '@/lib/pipeline'
import { cn } from '@/lib/utils'

interface PipelineProgressProps {
  funnelToday: Record<string, number | undefined>
  pendingCount: number
}

/** 求职流程进度条：采集 → 初筛 → AI 评分 → 待确认 → 今日投递。
 *  前三个阶段与投递严格取“今日”漏斗；待确认显示当前积压（含历史），
 *  绝不因历史积压跳过未完成的今日步骤或虚报完成度。 */
export function PipelineProgress({ funnelToday, pendingCount }: PipelineProgressProps) {
  const { stages, overall, lineWidthPercent, isFlowing, backlogNotice } = computePipelineProgress(
    funnelToday,
    pendingCount,
  )

  return (
    <section className="flex min-h-[108px] flex-col justify-center rounded-module border border-card-border bg-card px-6 py-5 shadow-card">
      <div className="flex items-center justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-[15px] font-semibold">今日求职流程</h3>
          {backlogNotice && (
            <p className="mt-0.5 text-[11px] text-warning">
              {backlogNotice}
            </p>
          )}
        </div>
        <span className="shrink-0 text-xs font-semibold text-primary tabular-nums">{overall}%</span>
      </div>

      <div className="relative mt-4">
        {/* 连接线 */}
        <div className="absolute left-0 right-0 top-[13px] h-0.5 rounded-full bg-card-border" />
        <div
          className={`absolute left-0 top-[13px] h-0.5 rounded-full transition-all duration-700 ${
            isFlowing ? 'flow-line' : 'bg-primary'
          }`}
          style={{ width: lineWidthPercent <= 0 ? 0 : `${lineWidthPercent}%` }}
        />
        <ol className="relative flex justify-between">
          {stages.map((stage, i) => {
            const done = stage.status === 'done'
            const current = stage.status === 'current'
            return (
              <li key={stage.label} className="group flex flex-col items-center gap-1.5">
                <span
                  className={cn(
                    'flex h-[26px] w-[26px] items-center justify-center rounded-full border-2 text-[10px] font-semibold transition-soft',
                    done && 'border-primary bg-primary text-white',
                    current && 'border-primary bg-shell text-primary breathe',
                    !done && !current && 'border-card-border bg-shell text-muted-3',
                  )}
                >
                  {done ? <Check className="stamp-pop h-3 w-3" /> : i + 1}
                </span>
                <span className={cn('text-[11px] leading-none', done || current ? 'font-semibold text-foreground' : 'text-muted-3')}>
                  {stage.label}
                </span>
                <span
                  className="text-[10px] leading-none text-muted-3 tabular-nums"
                  title={`${stage.label}${stage.hint ? `（${stage.hint}）` : ''}：${stage.value}`}
                >
                  {stage.value}
                </span>
              </li>
            )
          })}
        </ol>
      </div>
    </section>
  )
}
