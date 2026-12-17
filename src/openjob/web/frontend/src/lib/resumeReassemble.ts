export interface ReassembleDiffItem {
  before: string
  after: string
  adopted: boolean
}

/** 前端镜像后端 apply_changes：按当前采纳与行内微调状态即时合成预览，做到所见即所得 */
export function reassembleResume(
  baseMd: string | null | undefined,
  diff: ReassembleDiffItem[],
  fallbackContentMd?: string | null,
): string {
  const base = baseMd || ''
  if (!base) return fallbackContentMd || ''
  let text = base
  for (const item of diff) {
    if (!item.adopted) continue
    const candidate = (item.before || '').trim()
    if (!candidate) continue
    const idx = text.indexOf(candidate)
    if (idx === -1) continue
    const replacement = (item.after || '').trim()
    text = text.slice(0, idx) + replacement + text.slice(idx + candidate.length)
  }
  return text
}
