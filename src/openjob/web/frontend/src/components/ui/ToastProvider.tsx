import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { AlertTriangle, CheckCircle2, Info, X, XCircle } from 'lucide-react'
import { cn } from '@/lib/utils'

export type ToastTone = 'info' | 'success' | 'warning' | 'error'

export interface ToastInput {
  title: string
  description?: string
  tone?: ToastTone
  durationMs?: number
}

export interface ToastItem {
  id: number
  text: string
  description?: string
  tone: ToastTone
  durationMs: number
}

interface ToastContextValue {
  toast: (input: ToastInput | string) => void
  showToast: (text: string, tone?: ToastTone, durationMs?: number) => void
  dismissToast: (id: number) => void
}

const ToastContext = createContext<ToastContextValue>({
  toast: () => {},
  showToast: () => {},
  dismissToast: () => {},
})

export function useToast() {
  return useContext(ToastContext)
}

function inferToastTone(text: string): ToastTone {
  if (/失败|错误|无法|请先|不能|拒绝|异常/.test(text)) return 'error'
  if (/^已|^成功|完成|已放行|已生成|已发送|已删除|已恢复|已导出|已保存|已复制|已标记|已关联/.test(text)) {
    return 'success'
  }
  return 'info'
}

function announceForScreenReader(
  text: string,
  tone: ToastTone,
  setPolite: (msg: string) => void,
  setAssertive: (msg: string) => void,
) {
  const doc = document as Document & { ariaNotify?: (message: string, options?: { priority?: string }) => void }
  if (typeof doc.ariaNotify === 'function') {
    try {
      doc.ariaNotify(text, { priority: tone === 'error' ? 'high' : 'normal' })
      return
    } catch {
      // 降级到预置 aria-live 容器
    }
  }
  if (tone === 'error') {
    setAssertive('')
    window.setTimeout(() => setAssertive(text), 20)
  } else {
    setPolite('')
    window.setTimeout(() => setPolite(text), 20)
  }
}

function isModalDialogOpen(): boolean {
  try {
    return Boolean(document.querySelector('dialog:modal'))
  } catch {
    return Boolean(document.querySelector('dialog[open]'))
  }
}

function ToastCard({
  item,
  onDismiss,
  onMountRef,
}: {
  item: ToastItem
  onDismiss: (id: number, focusWasInside: boolean) => void
  onMountRef: (id: number, el: HTMLDivElement | null) => void
}) {
  const cardRef = useRef<HTMLDivElement>(null)
  const pausedRef = useRef(false)

  useEffect(() => {
    onMountRef(item.id, cardRef.current)
    return () => onMountRef(item.id, null)
  }, [item.id, onMountRef])

  useEffect(() => {
    if (item.durationMs <= 0) return
    let remaining = item.durationMs
    let lastTick = Date.now()
    const timer = window.setInterval(() => {
      const now = Date.now()
      if (!pausedRef.current) {
        remaining -= now - lastTick
      }
      lastTick = now
      if (remaining <= 0) {
        window.clearInterval(timer)
        onDismiss(item.id, false)
      }
    }, 200)
    return () => window.clearInterval(timer)
  }, [item.id, item.durationMs, onDismiss])

  const Icon = item.tone === 'success'
    ? CheckCircle2
    : item.tone === 'error'
      ? XCircle
      : item.tone === 'warning'
        ? AlertTriangle
        : Info
  const toneClass =
    item.tone === 'success'
      ? 'border-success/35 bg-card text-foreground'
      : item.tone === 'error'
        ? 'border-danger/40 bg-card text-foreground'
        : item.tone === 'warning'
          ? 'border-warning/40 bg-card text-foreground'
          : 'border-card-border bg-card text-foreground'
  const iconClass =
    item.tone === 'success'
      ? 'text-success'
      : item.tone === 'error'
        ? 'text-danger'
        : item.tone === 'warning'
          ? 'text-warning'
          : 'text-primary'

  return (
    <div
      ref={cardRef}
      onMouseEnter={() => { pausedRef.current = true }}
      onMouseLeave={() => { pausedRef.current = false }}
      onFocus={() => { pausedRef.current = true }}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
          pausedRef.current = false
        }
      }}
      className={cn(
        'oj-toast-card pointer-events-auto flex w-[min(calc(100vw-2rem),24rem)] items-start gap-2.5 rounded-card border px-3.5 py-3 text-sm shadow-pop pop-in',
        toneClass,
      )}
    >
      <Icon className={cn('mt-0.5 h-4 w-4 shrink-0', iconClass)} aria-hidden="true" />
      <div className="min-w-0 flex-1 break-words leading-snug">
        <p className="font-medium text-foreground">{item.text}</p>
        {item.description && (
          <p className="mt-0.5 text-xs leading-5 text-muted">{item.description}</p>
        )}
      </div>
      <button
        type="button"
        onClick={() => onDismiss(item.id, Boolean(cardRef.current?.contains(document.activeElement)))}
        aria-label="关闭通知"
        className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-muted transition-colors hover:bg-surface-hover hover:text-foreground"
      >
        <X className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
    </div>
  )
}

/** 全局通知层（单一 Top-Layer popover="manual" 堆叠容器 + ariaNotify / aria-live 兜底）：
 *  - 当模态 <dialog> 打开时暂缓展示后台通知，待弹窗关闭后再呈现
 *  - 焦点或鼠标悬停在通知上时暂停自动消失
 *  - 键盘关闭聚焦通知后自动将焦点移至下一条通知或原触发控件
 */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([])
  const [politeAnnouncement, setPoliteAnnouncement] = useState('')
  const [assertiveAnnouncement, setAssertiveAnnouncement] = useState('')
  const regionRef = useRef<HTMLDivElement>(null)
  const nextIdRef = useRef(1)
  const deferredRef = useRef<ToastItem[]>([])
  const priorFocusRef = useRef<HTMLElement | null>(null)
  const itemRefs = useRef<Map<number, HTMLDivElement>>(new Map())

  const registerRef = useCallback((id: number, el: HTMLDivElement | null) => {
    if (el) itemRefs.current.set(id, el)
    else itemRefs.current.delete(id)
  }, [])

  // 用原生 popover="manual" 保持堆叠容器进入 Top Layer，空栈时收起
  useEffect(() => {
    const el = regionRef.current
    if (!el || typeof HTMLElement === 'undefined' || !Object.prototype.hasOwnProperty.call(HTMLElement.prototype, 'popover')) {
      return
    }
    try {
      if (toasts.length > 0 && !el.matches(':popover-open')) {
        el.showPopover()
      } else if (toasts.length === 0 && el.matches(':popover-open')) {
        el.hidePopover()
      }
    } catch {
      // 兜底由 CSS fixed 定位承载
    }
  }, [toasts.length])

  const flushDeferred = useCallback(() => {
    if (deferredRef.current.length === 0 || isModalDialogOpen()) return
    const queued = deferredRef.current.splice(0, deferredRef.current.length)
    setToasts(prev => [...prev, ...queued].slice(-4))
    const last = queued[queued.length - 1]
    if (last) {
      announceForScreenReader(last.text, last.tone, setPoliteAnnouncement, setAssertiveAnnouncement)
    }
  }, [])

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (deferredRef.current.length > 0 && !isModalDialogOpen()) {
        flushDeferred()
      }
    }, 350)
    return () => window.clearInterval(timer)
  }, [flushDeferred])

  const pushToast = useCallback((text: string, tone?: ToastTone, durationMs?: number, description?: string) => {
    const clean = String(text || '').trim()
    if (!clean) return
    const cleanDesc = description ? String(description).trim() : undefined
    const resolvedTone = tone ?? inferToastTone(clean)
    const resolvedDuration = durationMs ?? (resolvedTone === 'error' ? 6500 : resolvedTone === 'warning' ? 5200 : 4200)
    const item: ToastItem = {
      id: nextIdRef.current++,
      text: clean,
      description: cleanDesc,
      tone: resolvedTone,
      durationMs: resolvedDuration,
    }
    if (document.activeElement instanceof HTMLElement) {
      priorFocusRef.current = document.activeElement
    }
    if (isModalDialogOpen()) {
      deferredRef.current.push(item)
      return
    }
    const srText = cleanDesc ? `${clean}：${cleanDesc}` : clean
    setToasts(prev => [...prev.filter(t => t.text !== clean), item].slice(-4))
    announceForScreenReader(srText, resolvedTone, setPoliteAnnouncement, setAssertiveAnnouncement)
  }, [])

  const showToast = useCallback((text: string, tone?: ToastTone, durationMs?: number) => {
    pushToast(text, tone, durationMs)
  }, [pushToast])

  const toast = useCallback((input: ToastInput | string) => {
    if (typeof input === 'string') {
      pushToast(input)
    } else {
      pushToast(input.title, input.tone, input.durationMs, input.description)
    }
  }, [pushToast])

  const dismissToast = useCallback((id: number, focusWasInside = false) => {
    setToasts(prev => {
      const idx = prev.findIndex(item => item.id === id)
      const next = prev.filter(item => item.id !== id)
      if (focusWasInside) {
        window.requestAnimationFrame(() => {
          const fallbackTarget = next[idx] ?? next[idx - 1]
          const nextEl = fallbackTarget ? itemRefs.current.get(fallbackTarget.id) : null
          const nextBtn = nextEl?.querySelector('button')
          if (nextBtn instanceof HTMLElement) {
            nextBtn.focus()
          } else if (priorFocusRef.current && document.contains(priorFocusRef.current)) {
            priorFocusRef.current.focus()
          }
        })
      }
      return next
    })
  }, [])

  const popoverProps = { popover: 'manual' } as Record<string, string>

  return (
    <ToastContext.Provider value={{ toast, showToast, dismissToast }}>
      {children}
      <div className="sr-only" aria-live="polite" aria-atomic="true">
        {politeAnnouncement}
      </div>
      <div className="sr-only" aria-live="assertive" aria-atomic="true">
        {assertiveAnnouncement}
      </div>
      <div
        ref={regionRef}
        {...popoverProps}
        role="region"
        aria-label="系统通知"
        className={cn(
          'oj-toast-region pointer-events-none flex flex-col gap-2.5',
          toasts.length === 0 && 'hidden',
        )}
      >
        {toasts.map(item => (
          <ToastCard
            key={item.id}
            item={item}
            onDismiss={dismissToast}
            onMountRef={registerRef}
          />
        ))}
      </div>
    </ToastContext.Provider>
  )
}
