/** 统一前端 API 请求与错误解包层：
 *  - 兼容旧扁平错误 `{ error: string }` 与 WP-S0 标准封套 `{ success: false, error: { code, message } }`
 *  - 永不把对象强转成 "[object Object]"
 *  - 自动检查 res.ok，避免 500 JSON 污染业务状态
 */

export class ApiError extends Error {
  readonly status: number
  readonly code?: string
  readonly payload?: unknown

  constructor(message: string, status: number, payload?: unknown, code?: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.payload = payload
  }
}

export function extractApiError(payload: unknown, fallback = '操作失败'): string {
  if (!payload || typeof payload !== 'object') {
    return typeof payload === 'string' && payload.trim() ? payload.trim() : fallback
  }
  const obj = payload as Record<string, unknown>
  const err = obj.error
  if (typeof err === 'string' && err.trim()) return err.trim()
  if (err && typeof err === 'object') {
    const errObj = err as Record<string, unknown>
    if (typeof errObj.message === 'string' && errObj.message.trim()) return errObj.message.trim()
    if (typeof errObj.code === 'string' && errObj.code.trim()) return errObj.code.trim()
  }
  if (Array.isArray(obj.messages) && obj.messages.length > 0) {
    const joined = obj.messages.map(m => String(m ?? '').trim()).filter(Boolean).join('；')
    if (joined) return joined
  }
  if (typeof obj.message === 'string' && obj.message.trim()) return obj.message.trim()
  return fallback
}

function extractApiCode(payload: unknown): string | undefined {
  if (!payload || typeof payload !== 'object') return undefined
  const err = (payload as Record<string, unknown>).error
  if (err && typeof err === 'object' && typeof (err as Record<string, unknown>).code === 'string') {
    return (err as Record<string, unknown>).code as string
  }
  return undefined
}

export async function safeParseJson(res: Response): Promise<unknown> {
  const text = await res.text()
  if (!text) return null
  try {
    return JSON.parse(text)
  } catch {
    return { error: text.slice(0, 240) }
  }
}

export async function apiJson<T = unknown>(
  input: RequestInfo | URL,
  init?: RequestInit,
  fallbackError = '请求失败，请稍后重试',
): Promise<T> {
  const res = await fetch(input, init)
  const payload = await safeParseJson(res)
  if (!res.ok) {
    throw new ApiError(
      extractApiError(payload, `${fallbackError}（HTTP ${res.status}）`),
      res.status,
      payload,
      extractApiCode(payload),
    )
  }
  return payload as T
}

export async function apiEnvelope<T = unknown>(
  input: RequestInfo | URL,
  init?: RequestInit,
  fallbackError = '请求失败，请稍后重试',
): Promise<T> {
  const payload = await apiJson<Record<string, unknown>>(input, init, fallbackError)
  if (payload && typeof payload === 'object' && payload.success === false) {
    throw new ApiError(
      extractApiError(payload, fallbackError),
      400,
      payload,
      extractApiCode(payload),
    )
  }
  if (payload && typeof payload === 'object' && 'data' in payload) {
    return payload.data as T
  }
  return payload as T
}
