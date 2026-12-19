import { useLayoutEffect, useRef } from 'react'
import { NavLink, useLocation } from 'react-router-dom'
import { Moon, Sun, HelpCircle, Search } from 'lucide-react'
import { useEffect, useState } from 'react'
import { cn } from '@/lib/utils'

// 胶囊导航：五个日常高频主流程页面（其余分析/监测/配置页从左侧带标签栏进入）
const pillItems = [
  { to: '/', label: '工作台' },
  { to: '/jobs', label: '岗位池' },
  { to: '/confirm', label: '投递确认' },
  { to: '/inbox', label: '回复' },
  { to: '/resume', label: '简历' },
]

// 不在胶囊组里的页面在标题位显示页面名
const pageTitles: Record<string, string> = {
  '/stats': '市场分析',
  '/monitor': '监测执行',
  '/config': '配置',
}

type Theme = 'light' | 'dark'

const DEFAULT_SEND_WINDOWS = ['09:00-16:00']

function parseMinutes(hhmm: string): number | null {
  const parts = hhmm.trim().split(':')
  if (parts.length !== 2) return null
  const h = Number(parts[0])
  const m = Number(parts[1])
  if (!Number.isInteger(h) || !Number.isInteger(m) || h < 0 || h > 23 || m < 0 || m > 59) return null
  return h * 60 + m
}

function withinSendWindows(now: Date, windows: string[]): boolean {
  if (!windows.length) return true
  const cur = now.getHours() * 60 + now.getMinutes()
  for (const raw of windows) {
    const [startStr, endStr] = String(raw || '').split('-')
    if (!startStr || !endStr) continue
    const start = parseMinutes(startStr)
    const end = parseMinutes(endStr)
    if (start !== null && end !== null && cur >= start && cur < end) return true
  }
  return false
}

function resolveInitialTheme(): Theme {
  // 支持 ?theme=light|dark 链接参数（测试与分享用），其次本地偏好，最后跟随系统
  const fromQuery = new URLSearchParams(window.location.search).get('theme')
  if (fromQuery === 'light' || fromQuery === 'dark') return fromQuery
  const stored = localStorage.getItem('openjob-theme')
  if (stored === 'light' || stored === 'dark') return stored
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

function applyTheme(theme: Theme) {
  const root = document.documentElement
  root.classList.add('theme-anim')
  root.classList.toggle('dark', theme === 'dark')
  root.classList.toggle('light', theme === 'light')
  // 浏览器沉浸顶栏/状态栏跟随主题（与 index.html 防闪脚本同一映射）
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', theme === 'dark' ? '#1C0F0D' : '#FBF8F1')
  window.setTimeout(() => root.classList.remove('theme-anim'), 250)
}

function formatClock(now: Date): string {
  const hh = String(now.getHours()).padStart(2, '0')
  const mm = String(now.getMinutes()).padStart(2, '0')
  const ss = String(now.getSeconds()).padStart(2, '0')
  return `${hh}:${mm}:${ss}`
}

export function Header() {

  const location = useLocation()
  const inPills = pillItems.some(item => item.to === location.pathname)
  const fallbackTitle = pageTitles[location.pathname]
  const [theme, setTheme] = useState<Theme>(resolveInitialTheme)
  const [now, setNow] = useState(() => new Date())
  const [serviceOnline, setServiceOnline] = useState<boolean>(true)
  const [demoMode, setDemoMode] = useState<boolean>(false)
  const [sendWindows, setSendWindows] = useState<string[]>(DEFAULT_SEND_WINDOWS)
  const [confirmCount, setConfirmCount] = useState<number>(0)
  const [inboxCount, setInboxCount] = useState<number>(0)

  const activeNavRef = useRef<HTMLAnchorElement>(null)
  const sliderRef = useRef<HTMLSpanElement>(null)
  const [sliderX, setSliderX] = useState(0)
  const [sliderW, setSliderW] = useState(0)

  // 水银磁吸滑块：测量激活项位置，底衬平滑吸附过去（含角标宽度变化同步重测）
  useLayoutEffect(() => {
    const el = activeNavRef.current
    const nav = el?.parentElement
    if (!el || !nav) { setSliderW(0); return }
    const measure = () => {
      setSliderX(el.offsetLeft)
      setSliderW(el.offsetWidth)
    }
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(nav)
    return () => ro.disconnect()
  }, [location.pathname, confirmCount, inboxCount])


  useEffect(() => {
    applyTheme(theme)
    localStorage.setItem('openjob-theme', theme)
  }, [theme])

  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000)
    return () => window.clearInterval(timer)
  }, [])

  // 真实检测本地服务健康与配置中的发送时间窗
  useEffect(() => {
    let alive = true
    const checkHealth = async () => {
      try {
        const res = await fetch('/api/health', { cache: 'no-store' })
        if (!alive) return
        setServiceOnline(res.ok)
        if (res.ok) {
          const data = await res.json().catch(() => null)
          if (alive) setDemoMode(Boolean(data?.demo_mode))
        }
      } catch {
        if (alive) setServiceOnline(false)
      }
    }
    const loadWindows = async () => {
      try {
        const res = await fetch('/api/config', { cache: 'no-store' })
        if (!res.ok) return
        const cfg = await res.json()
        const raw = cfg?.throttle?.send_windows
        if (alive && Array.isArray(raw)) {
          setSendWindows(raw.map((s: unknown) => String(s || '').trim()).filter(Boolean))
        }
      } catch {
        /* 保持默认窗口 */
      }
    }
    const loadNavBadges = async () => {
      try {
        const [wbRes, inboxRes] = await Promise.all([
          fetch('/api/workbench', { cache: 'no-store' }),
          fetch('/api/inbox', { cache: 'no-store' }),
        ])
        if (!alive) return
        if (wbRes.ok) {
          const wb = await wbRes.json().catch(() => null)
          if (alive && Array.isArray(wb?.pending_confirmation)) {
            setConfirmCount(wb.pending_confirmation.length)
          }
        }
        if (inboxRes.ok) {
          const inboxData = await inboxRes.json().catch(() => null)
          if (alive) setInboxCount(Number(inboxData?.data?.pending_count) || 0)
        }
      } catch {
        /* 保持上次角标状态 */
      }
    }
    void checkHealth()
    void loadWindows()
    void loadNavBadges()
    const healthTimer = window.setInterval(() => {
      void checkHealth()
      void loadNavBadges()
    }, 30000)
    window.addEventListener('openjob-config-saved', loadWindows)
    return () => {
      alive = false
      window.clearInterval(healthTimer)
      window.removeEventListener('openjob-config-saved', loadWindows)
    }
  }, [location.pathname])

  const toggleTheme = () => setTheme(prev => (prev === 'dark' ? 'light' : 'dark'))

  useEffect(() => {
    const onExternalToggle = () => setTheme(prev => (prev === 'dark' ? 'light' : 'dark'))
    window.addEventListener('openjob-toggle-theme', onExternalToggle)
    return () => window.removeEventListener('openjob-toggle-theme', onExternalToggle)
  }, [])
  const inWindow = withinSendWindows(now, sendWindows)
  const windowLabel = sendWindows.length ? sendWindows.join(' / ') : '全天不限'

  return (
    <header className="flex h-[72px] shrink-0 items-center justify-between gap-4 border-b border-card-border px-5 md:px-7 xl:px-9">
      <div className="flex min-w-0 items-center gap-3">
        {inPills ? (
          <>
          {/* 小屏：显示当前页名（底部导航承担切换）；lg+：胶囊导航 */}
          <h1 className="truncate text-lg font-semibold tracking-tight text-foreground lg:hidden">
            {pillItems.find(item => item.to === location.pathname)?.label || 'OpenJob'}
          </h1>
          <nav
            aria-label="主导航"
            className="relative hidden -mx-1 items-center gap-1.5 rounded-full border border-card-border bg-card p-1 lg:flex"
          >
            <span
              aria-hidden
              ref={sliderRef}
              className="pointer-events-none absolute left-0 top-1 bottom-1 rounded-full bg-ink shadow-pop transition-[transform,width] duration-150"
              style={{ transitionTimingFunction: 'var(--ease-out-soft)', width: sliderW || undefined, transform: `translateX(${sliderX}px)`, opacity: sliderW ? 1 : 0 }}
            />
            {pillItems.map(item => {
              const badge = item.to === '/confirm' ? confirmCount : item.to === '/inbox' ? inboxCount : 0
              const badgeText = badge > 99 ? '99+' : String(badge)
              return (
                <NavLink
                  key={item.to}
                  to={item.to}
                  ref={item.to === location.pathname ? activeNavRef : undefined}
                  className={({ isActive }) =>
                    cn(
                      'relative z-[1] inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-3.5 py-1.5 text-[13px] font-semibold transition-soft',
                      isActive
                        ? 'text-shell'
                        : 'text-muted hover:-translate-y-px hover:text-foreground'
                    )
                  }
                >
                  {({ isActive }) => (
                    <>
                      <span>{item.label}</span>
                      {badge > 0 && (
                        <span
                          className={cn(
                            'inline-flex h-4 min-w-[16px] items-center justify-center rounded-full px-1 text-[10px] font-bold leading-none tabular-nums',
                            isActive
                              ? 'bg-primary text-white'
                              : 'bg-primary/15 text-primary'
                          )}
                        >
                          {badgeText}
                        </span>
                      )}
                    </>
                  )}
                </NavLink>
              )
            })}
          </nav>
          </>
        ) : fallbackTitle ? (
          <div className="flex min-w-0 items-center gap-1.5 text-sm text-muted" aria-current="page">
            <span className="shrink-0">OpenJob</span>
            <span className="text-muted-3">/</span>
            <span className="truncate font-semibold text-foreground">{fallbackTitle}</span>
          </div>
        ) : (
          <h1 className="truncate text-lg font-semibold tracking-tight text-foreground">OpenJob</h1>
        )}
      </div>

      <div className="flex shrink-0 items-center gap-2.5 text-xs text-muted">
        <button
          type="button"
          onClick={() => window.dispatchEvent(new Event('openjob-open-command-palette'))}
          aria-label="打开快捷指令面板"
          title="快捷指令与搜索（Ctrl+K）"
          className="inline-flex h-9 items-center gap-2 rounded-full border border-card-border bg-card px-3 text-xs text-muted transition-soft hover:-translate-y-px hover:border-primary/40 hover:text-foreground active:scale-95"
        >
          <Search className="h-3.5 w-3.5 text-primary" />
          <span className="hidden xl:inline">搜索或跳转…</span>
          <kbd className="hidden rounded border border-card-border bg-surface-hover px-1.5 py-0.5 font-mono text-[10px] text-muted-3 md:inline-block">
            Ctrl K
          </kbd>
        </button>
        {demoMode && (
          <span
            className="inline-flex h-6 items-center gap-1.5 rounded-full border border-primary/35 bg-accent-soft px-2.5 text-[11px] font-semibold text-primary"
            title="离线演示模式：使用内置脱敏数据，不触碰真实配置与数据库，已拦截对外发送与浏览器操作"
          >
            <span className="h-1.5 w-1.5 rounded-full bg-primary" />
            演示模式
          </span>
        )}
        <div
          className="hidden h-4 items-center gap-1.5 md:flex"
          title={serviceOnline ? '本地服务运行正常' : '本地服务连接异常，请确认 openjob web 正在运行'}
        >
          <span className={cn('inline-block h-1.5 w-1.5 shrink-0 rounded-full', serviceOnline ? 'breathe bg-success' : 'bg-danger')} />
          <span className={cn('leading-none', !serviceOnline && 'text-danger')}>
            {serviceOnline ? '本地服务' : '服务断开'}
          </span>
        </div>
        <span
          className="hidden h-4 items-center gap-1.5 font-mono tabular-nums text-foreground sm:flex"
          title={(inWindow ? `发送窗口内（${windowLabel}）` : `发送窗口外（${windowLabel}）`) + ' · 本地时区 ' + (Intl.DateTimeFormat().resolvedOptions().timeZone || 'local')}
        >
          <span className={cn('inline-block h-1.5 w-1.5 shrink-0 rounded-full', inWindow ? 'bg-success' : 'bg-muted-3')} />
          <span className="leading-none">{formatClock(now)}</span>
        </span>
        <button
          type="button"
          onClick={() => window.dispatchEvent(new Event('openjob-open-onboarding'))}
          aria-label="打开设置向导"
          title="设置向导"
          className="flex h-9 w-9 items-center justify-center rounded-full border border-card-border bg-card text-muted transition-soft hover:-translate-y-px hover:text-foreground active:scale-95"
        >
          <HelpCircle className="h-4 w-4" />
        </button>
        <button
          type="button"
          onClick={toggleTheme}
          aria-label={theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'}
          title={theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'}
          className="flex h-9 w-9 items-center justify-center rounded-full border border-card-border bg-card text-muted transition-soft hover:-translate-y-px hover:text-foreground active:scale-95"
        >
          {theme === 'dark' ? <Sun className="header-theme-icon h-4 w-4" /> : <Moon className="header-theme-icon h-4 w-4" />}
        </button>
      </div>
    </header>
  )
}
