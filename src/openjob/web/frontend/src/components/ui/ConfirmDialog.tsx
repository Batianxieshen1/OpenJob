import { useId, type ReactNode } from 'react'
import { AlertTriangle, HelpCircle } from 'lucide-react'
import { Button } from './button'
import { Modal } from './Modal'

export interface ConfirmDialogProps {
  open: boolean
  title: string
  description?: ReactNode
  confirmLabel?: string
  cancelLabel?: string
  variant?: 'default' | 'danger'
  loading?: boolean
  busy?: boolean
  onConfirm: () => void
  onCancel?: () => void
  onClose?: () => void
}

/** 非阻塞二次确认弹窗：替代原生 window.confirm。
 *  危险操作默认将焦点落在「取消」安全按钮上，防止连按回车误删。
 */
export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = '确认',
  cancelLabel = '取消',
  variant = 'default',
  loading = false,
  busy = false,
  onConfirm,
  onCancel,
  onClose,
}: ConfirmDialogProps) {
  const descId = useId()
  const isDanger = variant === 'danger'
  const isBusy = loading || busy
  const handleDismiss = onCancel ?? onClose ?? (() => {})

  return (
    <Modal
      open={open}
      onClose={handleDismiss}
      title={title}
      dismissible={!isBusy}
      maxWidthClass="max-w-md"
    >
      <div className="space-y-4">
        {description && (
          <div id={descId} className="flex items-start gap-3 text-sm leading-relaxed text-muted">
            {isDanger ? (
              <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-danger" aria-hidden="true" />
            ) : (
              <HelpCircle className="mt-0.5 h-5 w-5 shrink-0 text-primary" aria-hidden="true" />
            )}
            <div className="min-w-0 flex-1 space-y-1.5 text-foreground/90">{description}</div>
          </div>
        )}
        <div className="flex flex-wrap justify-end gap-2 pt-2">
          <Button
            type="button"
            variant="secondary"
            onClick={handleDismiss}
            disabled={isBusy}
            autoFocus={isDanger}
          >
            {cancelLabel}
          </Button>
          <Button
            type="button"
            variant={isDanger ? 'destructive' : 'default'}
            onClick={onConfirm}
            disabled={isBusy}
            autoFocus={!isDanger}
            aria-describedby={description ? descId : undefined}
          >
            {isBusy ? '处理中…' : confirmLabel}
          </Button>
        </div>
      </div>
    </Modal>
  )
}
