import { cn } from '@/lib/utils'
import { cva, type VariantProps } from 'class-variance-authority'
import { ButtonHTMLAttributes, forwardRef } from 'react'

const buttonVariants = cva(
  // 禁用态：浅色用「灰度 + 半透明」压暗即可；绛夜下灰度会把朱砂变成一块比卡片还亮的灰砖，
  // 反而成了页面上最抢眼的东西，所以深色单独换成「沉底」样式（表面色 + 次级字），让禁用控件退到背景里。
  'inline-flex items-center justify-center whitespace-nowrap rounded-control text-sm font-medium transition-all duration-150 active:scale-[0.97] active:shadow-[inset_0_1px_3px_rgba(0,0,0,0.35)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:pointer-events-none disabled:opacity-50 disabled:grayscale dark:disabled:grayscale-0 dark:disabled:bg-surface-hover dark:disabled:text-muted dark:disabled:opacity-100',
  {
    variants: {
      variant: {
        default: 'btn-sheen bg-primary text-white hover:bg-primary/90',
        secondary: 'border border-card-border bg-card text-foreground hover:bg-accent-soft',
        destructive: 'bg-danger text-white hover:bg-danger/90',
        ghost: 'text-muted hover:text-primary hover:bg-accent-soft',
      },
      size: {
        default: 'h-9 px-4 py-2',
        sm: 'h-8 px-3 text-xs',
        lg: 'h-10 px-6',
        icon: 'h-9 w-9',
      },
    },
    defaultVariants: {
      variant: 'default',
      size: 'default',
    },
  }
)

export interface ButtonProps
  extends ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, ...props }, ref) => (
    <button
      className={cn(buttonVariants({ variant, size, className }))}
      ref={ref}
      {...props}
    />
  )
)
Button.displayName = 'Button'
