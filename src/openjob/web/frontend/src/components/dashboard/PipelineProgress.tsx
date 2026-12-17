import { Check } from 'lucide-react'
import { cn } from '@/lib/utils'

interface PipelineProgressProps {
  funnelToday: Record<string, number | undefined>
  pendingCount: number
}

interface Stage {
  label: string
  value: number
  hint?: string
}

/** 求职流程进度条：采集 → 初筛 → AI 评分 → 待确认 → 今日投递。
 *  前三个阶段与投递都取“今日”漏斗；待确认显示当前积压（含历史），
 *  避免把历史积压算成今日 60% 完成度。 */
export function PipelineProgress({ funnelToday, pendingCount }: PipelineProgressProps) {
  const collected = funnelToday['采集总数'] || 0
  const filtered = funnelToday['初筛通过'] || 0
  const scored = funnelToday['AI评分'] || 0
  const sent = funnelToday['发送'] || 0
  const todayActive = collected + filtered + scored + sent > 0

  const stages: Stage[] = [
    { label: '采集', value: collected },
    { label: '初筛', value: filtered },
    { label: 'AI 评分', value: scored },
    { label: '待确认', value: pendingCount, hint: '含历史积压' },
    { label: '今日投递', value: sent },
  ]

  let currentIndex = 0
  if (!todayActive) {
    currentIndex = 0
  } else if (sent > 0) {
    currentIndex = stages.length
  } else if (pendingCount > 0) {
    currentIndex = 3
  } else {
    const firstZero = stages.findIndex((stage, index) => index < 3 && stage.value === 0)
    currentIndex = firstZero === -1 ? 3 : firstZero
  }

  // 今日没有任何采集/评分/投递时，进度就是 0%；积压单独提示，不混算
  const overall = todayActive
    ? Math.min(100, Math.round((currentIndex / stages.length) * 100))
    : 0

  return (
    <section className="flex min-h-[108px] flex-col justify-center rounded-module border border-card-border bg-card px-6 py-5 shadow-card">
      <div className="flex items-center justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-[15px] font-semibold">今日求职流程</h3>
          {!todayActive && pendingCount > 0 && (
            <p className="mt-0.5 text-[11px] text-warning">
              今日尚无新进展；确认队列还有 {pendingCount} 个历史岗位待处理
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
            currentIndex > 0 && currentIndex < stages.length ? 'flow-line' : 'bg-primary'
          }`}
          style={{ width: currentIndex <= 0 ? 0 : `${Math.min(100, ((currentIndex - 0.5) / (stages.length - 1)) * 100)}%` }}
        />
        <ol className="relative flex justify-between">
          {stages.map((stage, i) => {
            const done = i < currentIndex
            const current = i === currentIndex && currentIndex < stages.length
            return (
              <li key={stage.label} className="group flex flex-col items-center gap-1.5">
                <span
                  className={cn(
                    'flex h-[26px] w-[26px] items-center justify-center rounded-full border-2 text-[10px] font-semibold transition-soft',
                    done && 'border-primary bg-primary text-white',
                    current && 'border-primary bg-shell text-primary breathe',
                    !done && !current && 'border-card-border bg-shell text-muted-3'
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
