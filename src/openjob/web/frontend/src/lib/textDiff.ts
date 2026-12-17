export interface DiffSegment {
  type: 'equal' | 'add' | 'del'
  text: string
}

export interface LengthBudget {
  beforeLen: number
  afterLen: number
  delta: number
  percent: number
  tone: 'safe' | 'caution' | 'overflow'
  label: string
}

/** 将中文按单字、连续英文/数字/符号按词切分，避免 Diff 把英文词或数字（如 SQL、840+）拆碎 */
export function tokenizeForDiff(text: string): string[] {
  if (!text) return []
  return text.match(/[A-Za-z0-9_./+-]+|\s+|./gu) || []
}

function mergeSegments(segments: DiffSegment[]): DiffSegment[] {
  const merged: DiffSegment[] = []
  for (const seg of segments) {
    if (!seg.text) continue
    const last = merged[merged.length - 1]
    if (last && last.type === seg.type) {
      last.text += seg.text
    } else {
      merged.push({ ...seg })
    }
  }
  return merged
}

/** 轻量级 LCS 字符/词级 Diff：零依赖，适合简历改写块的高亮对比 */
export function computeTextDiff(before: string, after: string): DiffSegment[] {
  if (before === after) {
    return before ? [{ type: 'equal', text: before }] : []
  }
  if (!before) return [{ type: 'add', text: after }]
  if (!after) return [{ type: 'del', text: before }]

  const a = tokenizeForDiff(before)
  const b = tokenizeForDiff(after)

  // 防御极端超长文本造成 O(n*m) 内存膨胀
  if (a.length * b.length > 220_000) {
    return [
      { type: 'del', text: before },
      { type: 'add', text: after },
    ]
  }

  // 先剥离公共前后缀，大幅减少 DP 规模
  let prefix = 0
  while (prefix < a.length && prefix < b.length && a[prefix] === b[prefix]) {
    prefix += 1
  }
  let suffix = 0
  while (
    suffix < a.length - prefix
    && suffix < b.length - prefix
    && a[a.length - 1 - suffix] === b[b.length - 1 - suffix]
  ) {
    suffix += 1
  }

  const midA = a.slice(prefix, a.length - suffix)
  const midB = b.slice(prefix, b.length - suffix)
  const m = midA.length
  const n = midB.length

  const dp: Int32Array[] = Array.from({ length: m + 1 }, () => new Int32Array(n + 1))
  for (let i = m - 1; i >= 0; i -= 1) {
    const row = dp[i]
    const nextRow = dp[i + 1]
    for (let j = n - 1; j >= 0; j -= 1) {
      row[j] = midA[i] === midB[j] ? nextRow[j + 1] + 1 : Math.max(nextRow[j], row[j + 1])
    }
  }

  const out: DiffSegment[] = []
  if (prefix > 0) {
    out.push({ type: 'equal', text: a.slice(0, prefix).join('') })
  }

  let i = 0
  let j = 0
  while (i < m && j < n) {
    if (midA[i] === midB[j]) {
      out.push({ type: 'equal', text: midA[i] })
      i += 1
      j += 1
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      out.push({ type: 'del', text: midA[i] })
      i += 1
    } else {
      out.push({ type: 'add', text: midB[j] })
      j += 1
    }
  }
  while (i < m) {
    out.push({ type: 'del', text: midA[i] })
    i += 1
  }
  while (j < n) {
    out.push({ type: 'add', text: midB[j] })
    j += 1
  }

  if (suffix > 0) {
    out.push({ type: 'equal', text: a.slice(a.length - suffix).join('') })
  }

  return mergeSegments(out)
}

/** 一页式简历字数预算评估：帮助用户一眼识别可能撑爆单页版式的改写块 */
export function computeLengthBudget(before: string, after: string): LengthBudget {
  const beforeLen = before.replace(/\s+/g, '').length
  const afterLen = after.replace(/\s+/g, '').length
  const delta = afterLen - beforeLen
  const percent = beforeLen > 0 ? Math.round((delta / beforeLen) * 100) : (afterLen > 0 ? 100 : 0)

  if (delta > 15 && percent > 35) {
    return {
      beforeLen,
      afterLen,
      delta,
      percent,
      tone: 'overflow',
      label: `字数 +${delta}（+${percent}%），留意一页排版`,
    }
  }
  if (delta > 6 && percent > 15) {
    return {
      beforeLen,
      afterLen,
      delta,
      percent,
      tone: 'caution',
      label: `字数 +${delta}（+${percent}%）`,
    }
  }
  return {
    beforeLen,
    afterLen,
    delta,
    percent,
    tone: 'safe',
    label: delta === 0 ? '字数持平' : delta > 0 ? `字数 +${delta}` : `精简 ${Math.abs(delta)} 字`,
  }
}
