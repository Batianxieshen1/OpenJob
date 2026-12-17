import { useEffect, useId, useRef, type ReactNode } from 'react'
import { X } from 'lucide-react'
import { cn } from '@/lib/utils'

export interface ModalProps {
  open: boolean
  onClose: () => void
  title?: string
  description?: string
  /** 当不展示可见标题时，提供无障碍名称 */
  ariaLabel?: string
  /** 是否允许点击遮罩与按 Esc 关闭；提交中或表单未保存时设为 false */
  dismissible?: boolean
  /** 细粒度控制是否允许点击外部遮罩关闭（默认跟随 dismissible） */
  closeOnBackdrop?: boolean
  /** 细粒度控制是否允许按 Esc 关闭（默认跟随 dismissible） */
  closeOnEscape?: boolean
  /** 是否显示右上角关闭按钮 */
  showCloseButton?: boolean
  /** 面板最大宽度类名（默认 max-w-2xl） */
  maxWidthClass?: string
  /** 面板容器自定义样式 */
  className?: string
  /** 底部操作栏（固定在内容区下方） */
  footer?: ReactNode
  /** 是否由调用方完全自管内部头部/圆角布局 */
  bare?: boolean
  children: ReactNode
}

/** 原生 <dialog> 模态弹窗封装：
 *  - 使用 showModal() 进入浏览器 Top Layer，免疫父级 filter/transform/overflow 裁剪
 *  - 原生提供背景 inert、焦点围栏、Esc 关闭与焦点自动归还
 *  - 使用 closedby="any"|"closerequest"|"none" 并在不支持浏览器中通过 pointerdown+pointerup 坐标判定实现安全轻点关闭
 */
export function Modal({
  open,
  onClose,
  title,
  description,
  ariaLabel,
  dismissible = true,
  closeOnBackdrop,
  closeOnEscape,
  showCloseButton = true,
  maxWidthClass,
  className,
  footer,
  bare = false,
  children,
}: ModalProps) {
  const allowBackdrop = closeOnBackdrop ?? dismissible
  const allowEscape = closeOnEscape ?? dismissible
  const dialogRef = useRef<HTMLDialogElement>(null)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose
  const allowBackdropRef = useRef(allowBackdrop)
  allowBackdropRef.current = allowBackdrop
  const allowEscapeRef = useRef(allowEscape)
  allowEscapeRef.current = allowEscape
  const titleId = useId()

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    if (open) {
      if (!dialog.open) {
        try {
          dialog.showModal()
        } catch {
          // 防御：极端并发重入时忽略 InvalidStateError
        }
      }
    } else if (dialog.open) {
      dialog.close()
    }
  }, [open])

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return

    const handleClose = () => {
      dialog.returnValue = ''
      onCloseRef.current()
    }

    const handleCancel = (event: Event) => {
      if (!allowEscapeRef.current) {
        event.preventDefault()
      }
    }

    dialog.addEventListener('close', handleClose)
    dialog.addEventListener('cancel', handleCancel)

    // 不支持 closedby 属性的浏览器：用 pointerdown + pointerup 均落在弹窗盒外实现轻点关闭，
    // 防止在弹窗内拖拽选中文本松手在遮罩上时误关闭。
    const supportsClosedBy = typeof HTMLDialogElement !== 'undefined' && 'closedBy' in HTMLDialogElement.prototype
    let pressedOutside = false
    const isOutside = (e: PointerEvent) => {
      const rect = dialog.getBoundingClientRect()
      return e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom
    }
    const handlePointerDown = (e: PointerEvent) => {
      pressedOutside = allowBackdropRef.current && isOutside(e)
    }
    const handlePointerUp = (e: PointerEvent) => {
      if (pressedOutside && allowBackdropRef.current && isOutside(e) && dialog.open) {
        dialog.close()
      }
      pressedOutside = false
    }

    if (!supportsClosedBy) {
      dialog.addEventListener('pointerdown', handlePointerDown)
      dialog.addEventListener('pointerup', handlePointerUp)
    }

    return () => {
      dialog.removeEventListener('close', handleClose)
      dialog.removeEventListener('cancel', handleCancel)
      if (!supportsClosedBy) {
        dialog.removeEventListener('pointerdown', handlePointerDown)
        dialog.removeEventListener('pointerup', handlePointerUp)
      }
    }
  }, [])

  if (!open) return null

  const closedByValue = allowBackdrop && allowEscape ? 'any' : allowEscape ? 'closerequest' : 'none'
  const closedByProps = { closedby: closedByValue } as Record<string, string>

  return (
    <dialog
      ref={dialogRef}
      {...closedByProps}
      aria-labelledby={title && !bare ? titleId : undefined}
      aria-label={!title || bare ? (ariaLabel || title || '对话框') : undefined}
      className={cn(
        'oj-dialog w-[calc(100vw-2rem)] rounded-overlay border border-card-border bg-card text-foreground shadow-pop pop-in',
        maxWidthClass || 'max-w-2xl',
        className,
      )}
    >
      {bare ? (
        children
      ) : (
        <div className="flex max-h-[calc(100dvh-2.5rem)] flex-col overflow-hidden">
          {title && (
            <div className="flex items-start justify-between gap-3 border-b border-card-border px-5 py-4">
              <div className="min-w-0">
                <h1 id={titleId} className="text-base font-semibold text-foreground">
                  {title}
                </h1>
                {description && (
                  <p className="mt-1 text-xs leading-5 text-muted">{description}</p>
                )}
              </div>
              {showCloseButton && (
                <button
                  type="button"
                  onClick={() => allowEscape && onClose()}
                  disabled={!allowEscape}
                  aria-label="关闭窗口"
                  className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-muted transition-colors hover:bg-surface-hover hover:text-foreground disabled:opacity-40"
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </button>
              )}
            </div>
          )}
          <div className="overflow-y-auto px-5 py-4">{children}</div>
          {footer && (
            <div className="flex flex-wrap items-center justify-end gap-2 border-t border-card-border px-5 py-3">
              {footer}
            </div>
          )}
        </div>
      )}
    </dialog>
  )
}
