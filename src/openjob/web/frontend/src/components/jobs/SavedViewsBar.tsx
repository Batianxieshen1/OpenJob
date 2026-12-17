import { useState } from 'react'
import { Bookmark, BookmarkPlus, X } from 'lucide-react'
import { cn } from '@/lib/utils'
import { hasActiveJobFilters, type JobFilters } from '@/lib/jobFilters'
import {
  PRESET_JOB_VIEWS,
  filtersEqual,
  loadCustomJobViews,
  persistCustomJobViews,
  upsertCustomJobView,
  type SavedJobView,
} from '@/lib/savedViews'

interface SavedViewsBarProps {
  filters: JobFilters
  onApply: (next: JobFilters) => void
  onSaved?: (name: string) => void
}

/** 岗位池快捷视角栏：内置高频场景一键直达 + 保存当前组合为本地自定义视图 */
export function SavedViewsBar({ filters, onApply, onSaved }: SavedViewsBarProps) {
  const [customViews, setCustomViews] = useState<SavedJobView[]>(() => loadCustomJobViews())
  const [creating, setCreating] = useState(false)
  const [draftName, setDraftName] = useState('')

  const allViews = [...PRESET_JOB_VIEWS, ...customViews]
  const activeView = allViews.find(view => filtersEqual(filters, view.filters))
  const canSaveCurrent = hasActiveJobFilters(filters) && !activeView?.builtin

  const handleSave = () => {
    const clean = draftName.trim()
    if (!clean) return
    const next = upsertCustomJobView(customViews, clean, filters)
    setCustomViews(next)
    persistCustomJobViews(next)
    setDraftName('')
    setCreating(false)
    onSaved?.(clean)
  }

  const handleDelete = (id: string) => {
    const next = customViews.filter(v => v.id !== id)
    setCustomViews(next)
    persistCustomJobViews(next)
  }

  return (
    <div className="mb-3 flex flex-wrap items-center gap-1.5" role="region" aria-label="快捷筛选视角">
      <span className="mr-0.5 inline-flex items-center gap-1 text-[11px] font-medium text-muted-3">
        <Bookmark className="h-3 w-3" aria-hidden />
        视角
      </span>
      {allViews.map(view => {
        const active = activeView?.id === view.id
        return (
          <div
            key={view.id}
            className={cn(
              'inline-flex items-center rounded-full border text-xs transition-soft',
              active
                ? 'border-ink bg-ink text-shell shadow-sm'
                : 'border-card-border bg-surface-hover/80 text-muted hover:border-primary/40 hover:text-foreground',
            )}
          >
            <button
              type="button"
              onClick={() => onApply({ ...view.filters })}
              className={cn(
                'px-3 py-1 font-medium',
                !view.builtin && 'pr-1.5',
              )}
            >
              {view.name}
            </button>
            {!view.builtin && (
              <button
                type="button"
                onClick={() => handleDelete(view.id)}
                aria-label={`删除自定义视角：${view.name}`}
                title="删除该自定义视角"
                className={cn(
                  'mr-1.5 flex h-4 w-4 items-center justify-center rounded-full transition-soft',
                  active ? 'hover:bg-shell/20' : 'hover:bg-danger/15 hover:text-danger',
                )}
              >
                <X className="h-2.5 w-2.5" />
              </button>
            )}
          </div>
        )
      })}

      {creating ? (
        <div className="inline-flex items-center gap-1 rounded-full border border-primary/40 bg-card px-2 py-0.5">
          <input
            type="text"
            value={draftName}
            onChange={e => setDraftName(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter') handleSave()
              if (e.key === 'Escape') { setCreating(false); setDraftName('') }
            }}
            placeholder="视角名称，如：杭州AI高分"
            aria-label="输入自定义视角名称"
            maxLength={24}
            autoFocus
            className="h-6 w-36 bg-transparent px-1 text-xs text-foreground placeholder:text-muted-3 focus:outline-none"
          />
          <button
            type="button"
            disabled={!draftName.trim()}
            onClick={handleSave}
            className="rounded-full bg-primary px-2 py-0.5 text-[11px] font-semibold text-white disabled:opacity-40"
          >
            保存
          </button>
          <button
            type="button"
            onClick={() => { setCreating(false); setDraftName('') }}
            className="rounded-full px-1.5 py-0.5 text-[11px] text-muted hover:text-foreground"
          >
            取消
          </button>
        </div>
      ) : canSaveCurrent ? (
        <button
          type="button"
          onClick={() => setCreating(true)}
          className="inline-flex items-center gap-1 rounded-full border border-dashed border-primary/45 bg-accent-soft/50 px-2.5 py-1 text-xs font-medium text-primary transition-soft hover:bg-accent-soft"
        >
          <BookmarkPlus className="h-3.5 w-3.5" />
          保存当前视图
        </button>
      ) : null}
    </div>
  )
}
