/** 加载态组件：页面级转圈 + 面板/卡片骨架屏（形状对齐最终布局，避免加载时出现一整块空白） */

/** 页面级加载态：统一转圈 + 文案（原来 5 处各写各的，h-full / h-40、文案标点都不一样） */
export function LoadingState({ label = '加载中…' }: { label?: string }) {
  return (
    <div className="flex h-full min-h-[200px] items-center justify-center gap-2.5 text-sm text-muted" role="status">
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-primary border-t-transparent" />
      {label}
    </div>
  )
}

/** 卡片骨架屏：标题行 + 内容区，用于懒加载图表等卡片 */
export function CardSkeleton({ className }: { className?: string }) {
  return (
    <div className={`flex min-h-[196px] flex-col rounded-module border border-card-border bg-card p-5 shadow-card ${className ?? ''}`}>
      <div className="flex items-center justify-between">
        <span className="skeleton h-4 w-24" />
        <span className="skeleton h-3 w-16" />
      </div>
      <span className="skeleton mt-4 flex-1" />
    </div>
  )
}

/** 面板骨架屏：grid = 标题 + 三列子卡（运行记录）；list = 标题 + 若干行（投递记录） */
export function PanelSkeleton({ variant = 'grid', rows = 3 }: { variant?: 'grid' | 'list'; rows?: number }) {
  return (
    <section className="rounded-module border border-card-border bg-card p-5">
      <div className="flex items-center gap-2">
        <span className="skeleton h-4 w-4" />
        <span className="skeleton h-4 w-32" />
      </div>
      {variant === 'grid' ? (
        <div className="mt-4 grid gap-3 lg:grid-cols-3">
          {[0, 1, 2].map(i => (
            <div key={i} className="rounded-2xl border border-card-border bg-surface-hover p-4">
              <span className="skeleton block h-3.5 w-20" />
              <div className="mt-3 space-y-2">
                <span className="skeleton block h-3 w-full" />
                <span className="skeleton block h-3 w-4/5" />
                <span className="skeleton block h-3 w-2/3" />
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="mt-4 space-y-2">
          {Array.from({ length: rows }).map((_, i) => (
            <div key={i} className="flex items-center justify-between gap-3 rounded-2xl border border-card-border bg-surface-hover p-3">
              <span className="skeleton h-3.5 w-1/2" />
              <span className="skeleton h-3 w-16" />
            </div>
          ))}
        </div>
      )}
    </section>
  )
}
