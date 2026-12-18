import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowRight, Briefcase, Compass, Search, Sparkles, X } from 'lucide-react'
import { Modal } from '@/components/ui/Modal'
import { cn } from '@/lib/utils'
import { STATIC_COMMANDS, filterCommands, type CommandGroup, type CommandItem } from '@/lib/commandPalette'

interface QuickJobResult {
  id: string
  title: string
  company: string
  salary?: string
  city?: string
  score?: number
}

const GROUP_LABELS: Record<CommandGroup, string> = {
  navigation: '快速跳转',
  action: '快捷操作',
  job: '匹配的岗位',
}

/** 全局 Ctrl+K / Cmd+K 快捷指令面板：任意页面一键跳转、执行动作或直达搜索岗位 */
export function CommandPalette() {
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const [jobHits, setJobHits] = useState<QuickJobResult[]>([])
  const [searchingJobs, setSearchingJobs] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setOpen(prev => !prev)
      }
    }
    const onCustomOpen = () => setOpen(true)
    window.addEventListener('keydown', onKeyDown)
    window.addEventListener('openjob-open-command-palette', onCustomOpen)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('openjob-open-command-palette', onCustomOpen)
    }
  }, [])

  useEffect(() => {
    if (!open) {
      setQuery('')
      setJobHits([])
      setActiveIndex(0)
      return
    }
    const id = window.setTimeout(() => inputRef.current?.focus(), 20)
    return () => window.clearTimeout(id)
  }, [open])

  // 输入关键词后轻量防抖搜索本地岗位池
  useEffect(() => {
    const trimmed = query.trim()
    if (!open || !trimmed) {
      setJobHits([])
      setSearchingJobs(false)
      return
    }
    const controller = new AbortController()
    setSearchingJobs(true)
    const timer = window.setTimeout(async () => {
      try {
        const res = await fetch(
          `/api/jobs/search?q=${encodeURIComponent(trimmed)}&limit=5&page=1`,
          { cache: 'no-store', signal: controller.signal },
        )
        if (!res.ok) {
          setJobHits([])
          return
        }
        const payload = await res.json().catch(() => null)
        const items = Array.isArray(payload?.items) ? (payload.items as QuickJobResult[]) : []
        setJobHits(items.slice(0, 5))
      } catch {
        if (!controller.signal.aborted) setJobHits([])
      } finally {
        if (!controller.signal.aborted) setSearchingJobs(false)
      }
    }, 180)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [open, query])

  const allItems = useMemo<CommandItem[]>(() => {
    const matchedStatic = filterCommands(STATIC_COMMANDS, query)
    const jobCommands: CommandItem[] = jobHits.map(job => ({
      id: `job-${job.id}`,
      group: 'job',
      title: `${job.company} · ${job.title}`,
      subtitle: `${job.salary || '薪资未填'} · ${job.city || '城市未填'}（回车直达定制简历）`,
      badge: typeof job.score === 'number' && job.score > 0 ? `${job.score} 分` : undefined,
      route: `/resume?job=${encodeURIComponent(job.id)}`,
      jobId: job.id,
    }))
    return [...matchedStatic, ...jobCommands]
  }, [query, jobHits])

  useEffect(() => {
    setActiveIndex(0)
  }, [query, jobHits.length])

  useEffect(() => {
    const el = itemRefs.current[activeIndex]
    if (el) el.scrollIntoView({ block: 'nearest' })
  }, [activeIndex])

  const executeItem = useCallback((item: CommandItem) => {
    setOpen(false)
    if (item.route) {
      navigate(item.route)
      return
    }
    if (item.actionId === 'toggle-theme') {
      window.dispatchEvent(new Event('openjob-toggle-theme'))
    } else if (item.actionId === 'open-onboarding') {
      window.dispatchEvent(new Event('openjob-open-onboarding'))
    } else if (item.actionId === 'replay-splash') {
      window.dispatchEvent(new Event('openjob-replay-splash'))
    }
  }, [navigate])

  const handleInputKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (!allItems.length) return
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActiveIndex(prev => (prev + 1) % allItems.length)
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActiveIndex(prev => (prev - 1 + allItems.length) % allItems.length)
    } else if (event.key === 'Enter') {
      event.preventDefault()
      const current = allItems[activeIndex]
      if (current) executeItem(current)
    }
  }

  // 按分组归类同时保留扁平索引
  const grouped = useMemo(() => {
    const map: Array<{ group: CommandGroup; entries: Array<{ item: CommandItem; flatIndex: number }> }> = []
    const order: CommandGroup[] = ['navigation', 'action', 'job']
    let flatIndex = 0
    for (const group of order) {
      const entries: Array<{ item: CommandItem; flatIndex: number }> = []
      for (const item of allItems) {
        if (item.group === group) {
          entries.push({ item, flatIndex })
          flatIndex += 1
        }
      }
      if (entries.length) map.push({ group, entries })
    }
    return map
  }, [allItems])

  const activeItemId = allItems[activeIndex] ? `cmd-opt-${allItems[activeIndex].id}` : undefined

  return (
    <Modal
      open={open}
      onClose={() => setOpen(false)}
      ariaLabel="快捷指令面板"
      showCloseButton={false}
      maxWidthClass="max-w-xl"
      bare
      className="overflow-hidden rounded-module border border-card-border bg-card shadow-pop"
    >
      <div className="flex items-center gap-2.5 border-b border-card-border px-4 py-3">
        <Search className="h-4 w-4 shrink-0 text-primary" aria-hidden />
        <input
          ref={inputRef}
          type="text"
          role="combobox"
          aria-expanded={open}
          aria-controls="openjob-command-listbox"
          aria-activedescendant={activeItemId}
          aria-label="输入页面名称、动作或岗位关键词"
          value={query}
          onChange={e => setQuery(e.target.value)}
          onKeyDown={handleInputKeyDown}
          placeholder="输入页面名、快捷操作，或搜索公司/岗位…"
          className="min-w-0 flex-1 bg-transparent text-sm text-foreground placeholder:text-muted-3 focus:outline-none"
        />
        {query && (
          <button
            type="button"
            onClick={() => setQuery('')}
            aria-label="清空输入"
            className="flex h-6 w-6 items-center justify-center rounded-full text-muted-3 hover:bg-surface-hover hover:text-foreground"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
        <kbd className="hidden rounded-md border border-card-border bg-surface-hover px-1.5 py-0.5 font-mono text-[10px] text-muted sm:inline-block">
          Esc
        </kbd>
      </div>

      <div
        id="openjob-command-listbox"
        role="listbox"
        className="max-h-[54vh] overflow-y-auto px-2 py-2"
      >
        {grouped.length === 0 ? (
          <div className="px-4 py-10 text-center text-xs text-muted">
            {searchingJobs ? '正在搜索岗位池…' : '没有找到匹配的指令或岗位，换个关键词试试。'}
          </div>
        ) : (
          grouped.map(({ group, entries }) => (
            <div key={group} className="mb-2 last:mb-0">
              <div className="flex items-center justify-between px-2.5 py-1 text-[11px] font-semibold tracking-wider text-muted-3">
                <span>{GROUP_LABELS[group]}</span>
                {group === 'job' && searchingJobs && <span className="font-normal">搜索中…</span>}
              </div>
              <div className="space-y-0.5">
                {entries.map(({ item, flatIndex }) => {
                  const selected = flatIndex === activeIndex
                  const Icon = item.group === 'job' ? Briefcase : item.group === 'action' ? Sparkles : Compass
                  return (
                    <button
                      key={item.id}
                      id={`cmd-opt-${item.id}`}
                      ref={el => { itemRefs.current[flatIndex] = el }}
                      type="button"
                      role="option"
                      aria-selected={selected}
                      onMouseEnter={() => setActiveIndex(flatIndex)}
                      onClick={() => executeItem(item)}
                      className={cn(
                        'flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2 text-left transition-soft',
                        selected ? 'bg-accent-soft text-foreground' : 'text-foreground hover:bg-surface-hover',
                      )}
                    >
                      <div className="flex min-w-0 items-center gap-2.5">
                        <span className={cn(
                          'flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border text-xs',
                          selected ? 'border-primary/35 bg-card text-primary' : 'border-card-border bg-surface-hover text-muted',
                        )}>
                          <Icon className="h-3.5 w-3.5" />
                        </span>
                        <div className="min-w-0">
                          <div className="truncate text-[13px] font-medium">{item.title}</div>
                          {item.subtitle && (
                            <div className="truncate text-[11px] text-muted">{item.subtitle}</div>
                          )}
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        {item.badge && (
                          <span className="rounded-full bg-primary/15 px-2 py-0.5 text-[11px] font-semibold tabular-nums text-primary">
                            {item.badge}
                          </span>
                        )}
                        <ArrowRight className={cn('h-3.5 w-3.5 transition-transform', selected ? 'translate-x-0.5 text-primary' : 'text-muted-3 opacity-50')} />
                      </div>
                    </button>
                  )
                })}
              </div>
            </div>
          ))
        )}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-card-border bg-surface-hover/70 px-4 py-2 text-[11px] text-muted">
        <div className="flex items-center gap-3">
          <span><kbd className="rounded border border-card-border bg-card px-1 py-0.5 font-mono text-[10px]">↑↓</kbd> 选择</span>
          <span><kbd className="rounded border border-card-border bg-card px-1 py-0.5 font-mono text-[10px]">Enter</kbd> 执行</span>
          <span><kbd className="rounded border border-card-border bg-card px-1 py-0.5 font-mono text-[10px]">Esc</kbd> 关闭</span>
        </div>
        <span className="text-muted-3">任意页面按 Ctrl+K 呼出</span>
      </div>
    </Modal>
  )
}
