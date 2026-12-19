export type StageStatus = 'done' | 'current' | 'idle'

export interface PipelineStage {
  label: string
  value: number
  hint?: string
  status: StageStatus
}

export interface PipelineProgressModel {
  stages: PipelineStage[]
  overall: number
  lineWidthPercent: number
  isFlowing: boolean
  backlogNotice: string | null
}

/**
 * 纯函数计算「今日求职流程」各阶段状态与完成度：
 *  - 采集 / 初筛 / AI 评分 / 今日投递 均严格以今日漏斗计数为准，绝不因历史积压跳过未完成步骤；
 *  - 待确认展示当前队列总数（含历史积压），仅在今日已产生评分或投递且队列已清空时标记完成。
 */
export function computePipelineProgress(
  funnelToday: Record<string, number | undefined>,
  pendingCount: number,
): PipelineProgressModel {
  const collected = Math.max(0, Number(funnelToday['采集总数']) || 0)
  const filtered = Math.max(0, Number(funnelToday['初筛通过']) || 0)
  const scored = Math.max(0, Number(funnelToday['AI评分']) || 0)
  const sent = Math.max(0, Number(funnelToday['发送']) || 0)
  const pending = Math.max(0, Number(pendingCount) || 0)

  const todayActive = collected + filtered + scored + sent > 0
  const doneFlags = [
    collected > 0,
    filtered > 0,
    scored > 0,
    (scored > 0 || sent > 0) && pending === 0,
    sent > 0,
  ]

  let currentIndex = -1
  if (todayActive) {
    if (collected === 0 && filtered === 0 && scored === 0 && sent > 0) {
      // 今日仅处理了历史确认队列，尚未跑今日采集：若仍有积压则聚焦待确认，绝不把 0 采集标成完成
      currentIndex = pending > 0 ? 3 : -1
    } else {
      currentIndex = doneFlags.findIndex(done => !done)
    }
  }

  const rawStages: Array<{ label: string; value: number; hint?: string }> = [
    { label: '采集', value: collected },
    { label: '初筛', value: filtered },
    { label: 'AI 评分', value: scored },
    { label: '待确认', value: pending, hint: '含历史积压' },
    { label: '今日投递', value: sent },
  ]

  const stages: PipelineStage[] = rawStages.map((stage, index) => ({
    ...stage,
    status: doneFlags[index] ? 'done' : index === currentIndex ? 'current' : 'idle',
  }))

  const doneCount = doneFlags.filter(Boolean).length
  const overall = todayActive ? Math.min(100, Math.round((doneCount / stages.length) * 100)) : 0

  // 连接线按「从起点连续完成到的最远进度」绘制，避免中间未完成却把整条线拉满
  let leadingDone = 0
  while (leadingDone < doneFlags.length && doneFlags[leadingDone]) leadingDone += 1
  const lineWidthPercent = !todayActive
    ? 0
    : leadingDone === stages.length
      ? 100
      : leadingDone === 0
        ? 0
        : Math.min(100, Math.round(((leadingDone - 0.5) / (stages.length - 1)) * 100))

  const isFlowing = todayActive && currentIndex >= 0 && leadingDone > 0 && leadingDone < stages.length

  let backlogNotice: string | null = null
  if (!todayActive && pending > 0) {
    backlogNotice = `今日尚无新进展；确认队列还有 ${pending} 个历史岗位待处理`
  } else if (todayActive && scored === 0 && pending > 0) {
    backlogNotice = `确认队列还有 ${pending} 个历史岗位待处理（不计入今日 AI 评分进度）`
  }

  return {
    stages,
    overall,
    lineWidthPercent,
    isFlowing,
    backlogNotice,
  }
}
