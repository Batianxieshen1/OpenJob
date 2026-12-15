import type { ComponentType, ReactNode } from 'react'
import type { LucideProps } from 'lucide-react'

interface EmptyStateProps {
  icon: ComponentType<LucideProps>
  title: string
  description?: string
  steps?: string[]
  action?: ReactNode
  /** sm = 卡片/分区内的紧凑态；md = 页面级（默认） */
  size?: 'sm' | 'md'
}

/** 统一空状态：图形符号 + 状态 + 下一步 + 主操作 */
export function EmptyState({ icon: Icon, title, description, steps, action, size = 'md' }: EmptyStateProps) {
  const compact = size === 'sm'
  return (
    <div
      className={`flex flex-col items-center justify-center border border-dashed border-card-border bg-surface-hover text-center ${
        compact ? 'rounded-card px-4 py-6' : 'rounded-module px-6 py-12'
      }`}
    >
      <div className={`flex items-center justify-center rounded-2xl bg-accent-soft ${compact ? 'h-10 w-10' : 'h-14 w-14'}`}>
        <Icon className={`text-primary ${compact ? 'h-5 w-5' : 'h-7 w-7'}`} strokeWidth={1.6} />
      </div>
      <h3 className={`font-semibold text-foreground ${compact ? 'mt-3 text-[13px]' : 'mt-4 text-[15px]'}`}>{title}</h3>
      {description && (
        <p className={`max-w-sm leading-6 text-muted ${compact ? 'mt-1 text-xs' : 'mt-1 text-[13px]'}`}>{description}</p>
      )}
      {steps && steps.length > 0 && (
        <ol className={`flex flex-wrap items-center justify-center gap-1.5 text-[11px] text-muted ${compact ? 'mt-3' : 'mt-4'}`}>
          {steps.map((step, i) => (
            <li key={step} className="flex items-center gap-1.5">
              {/* 窄屏换行时行首不能留一个孤零零的箭头，所以箭头只在 sm 以上显示 */}
              {i > 0 && <span className="hidden text-muted-3 sm:inline">→</span>}
              <span className="rounded-full bg-card px-2.5 py-1">{step}</span>
            </li>
          ))}
        </ol>
      )}
      {action && <div className={compact ? 'mt-3' : 'mt-5'}>{action}</div>}
    </div>
  )
}
