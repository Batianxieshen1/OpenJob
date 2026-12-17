export type LogLevel = 'error' | 'warning' | 'success' | 'info'

export type LogLevelFilter = 'all' | 'error' | 'warning'

export interface ClassifiedLogLine {
  /** 1-based line number in the displayed window */
  lineNumber: number
  text: string
  level: LogLevel
}

export function classifyLogLine(line: string): LogLevel {
  const text = line || ''
  if (/(?:错误|ERROR|Traceback|异常|被拦截|失败（|评分失败|发送失败|采集失败)/i.test(text) && !/重试成功/.test(text)) {
    return 'error'
  }
  if (/(?:警告|WARN|限流|暂停|冷却|超时)/i.test(text) && !/完成/.test(text)) {
    return 'warning'
  }
  if (/(?:重试成功|本轮.*完成|已完成|已进入确认队列)/.test(text)) {
    return 'success'
  }
  return 'info'
}

export function filterLogLines(
  lines: string[],
  query: string,
  levelFilter: LogLevelFilter,
): ClassifiedLogLine[] {
  const needle = query.trim().toLowerCase()
  const out: ClassifiedLogLine[] = []
  for (let i = 0; i < lines.length; i += 1) {
    const text = lines[i]
    const level = classifyLogLine(text)
    if (levelFilter === 'error' && level !== 'error') continue
    if (levelFilter === 'warning' && level !== 'warning' && level !== 'error') continue
    if (needle && !text.toLowerCase().includes(needle)) continue
    out.push({ lineNumber: i + 1, text, level })
  }
  return out
}
