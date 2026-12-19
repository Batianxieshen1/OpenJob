import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { BrowserRouter, Routes, Route, Navigate, useLocation } from 'react-router-dom'
import { Sidebar } from './components/layout/Sidebar'
import { Header } from './components/layout/Header'
import { BottomNav } from './components/layout/BottomNav'
import { CommandPalette } from './components/layout/CommandPalette'
import { GlobalTaskDock } from './components/layout/GlobalTaskDock'
import { SplashScreen } from './components/SplashScreen'
import { OnboardingWizard } from './components/onboarding/OnboardingWizard'
import { ToastProvider } from './components/ui/ToastProvider'
import { loadSplashPrefs } from './lib/dailyGreetings'

const ROUTE_TITLES: Record<string, string> = {
  '/': '工作台 | OpenJob',
  '/jobs': '岗位池 | OpenJob',
  '/resume': '定制简历 | OpenJob',
  '/stats': '市场分析 | OpenJob',
  '/confirm': '确认投递 | OpenJob',
  '/monitor': '监测执行 | OpenJob',
  '/inbox': '回复工作台 | OpenJob',
  '/config': '系统配置 | OpenJob',
}

// 路由级代码分割：首屏只加载工作台，其余页面按需拉取
const DashboardPage = lazy(() => import('./pages/DashboardPage'))
const JobsPoolPage = lazy(() => import('./pages/JobsPoolPage'))
const MonitorPage = lazy(() => import('./pages/MonitorPage'))
const ConfigPage = lazy(() => import('./pages/ConfigPage'))
const ResumePage = lazy(() => import('./pages/ResumePage'))
const StatsPage = lazy(() => import('./pages/StatsPage'))
const ConfirmQueuePage = lazy(() => import('./pages/ConfirmQueuePage'))
const InboxPage = lazy(() => import('./pages/InboxPage'))

function PageFallback() {
  return (
    <div className="flex h-full items-center justify-center gap-3 text-sm text-muted" role="status">
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-primary border-t-transparent" />
      页面加载中…
    </div>
  )
}

/** 路由 key 变化 → 新页面以 rise-in「长出来」，而不是瞬间替换
 *  （onetake 边界携带原则；prefers-reduced-motion 由 .rise-in 内处理）。 */
function AnimatedRoutes() {
  const location = useLocation()
  useEffect(() => {
    document.title = ROUTE_TITLES[location.pathname] || 'OpenJob 工作台'
  }, [location.pathname])
  return (
    <div key={location.pathname} className="rise-in">
      <Suspense fallback={<PageFallback />}>
        <Routes>
          <Route path="/" element={<DashboardPage />} />
          <Route path="/jobs" element={<JobsPoolPage />} />
          <Route path="/resume" element={<ResumePage />} />
          <Route path="/stats" element={<StatsPage />} />
          <Route path="/confirm" element={<ConfirmQueuePage />} />
          <Route path="/monitor" element={<MonitorPage />} />
          <Route path="/inbox" element={<InboxPage />} />
          <Route path="/config" element={<ConfigPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Suspense>
    </div>
  )
}

export default function App() {
  // 每日一次的开机画面（当天第二次起、刷新、reduced-motion 均不播）；
  // URL 带 ?splash=1 时无视当日记录强制播放（演示/验收用）；也可通过 Ctrl+K 指令面板随时重播
  const [splash, setSplash] = useState(() => {
    try {
      if (new URLSearchParams(window.location.search).get('splash') === '1') {
        return !window.matchMedia('(prefers-reduced-motion: reduce)').matches
      }
      if (loadSplashPrefs().mode === 'off') return false
      // 本地日（非 UTC）：UTC 日期会让凌晨 0-8 点被算作"昨天"而跳过进入页
      const today = new Date().toLocaleDateString('sv-SE')
      if (localStorage.getItem('openjob-splash-seen') === today) return false
      localStorage.setItem('openjob-splash-seen', today)
      return !window.matchMedia('(prefers-reduced-motion: reduce)').matches
    } catch {
      return false
    }
  })
  const [splashRevealing, setSplashRevealing] = useState(false)
  const [splashReplay, setSplashReplay] = useState(false)
  const [splashKey, setSplashKey] = useState(0)

  // 首次使用向导：未完成过且本地没有标记时自动打开；Header 的帮助按钮可随时重开
  const [onboardingOpen, setOnboardingOpen] = useState(false)
  useEffect(() => {
    let alive = true
    fetch('/api/config', { cache: 'no-store' })
      .then((res) => res.json())
      .then((config) => {
        if (!alive) return
        let localDone = false
        let dismissed = false
        try {
          localDone = localStorage.getItem('openjob-onboarding-completed') === '1'
          dismissed = localStorage.getItem('openjob-onboarding-dismissed') === '1'
        } catch {
          /* localStorage 不可用时忽略 */
        }
        if (config?.ui?.onboarding_completed !== true && !localDone && !dismissed) {
          setOnboardingOpen(true)
        }
      })
      .catch(() => {
        /* 配置接口失败时不打扰用户，保持工作台可用 */
      })
    return () => {
      alive = false
    }
  }, [])

  useEffect(() => {
    const openWizard = () => setOnboardingOpen(true)
    const replaySplash = () => {
      if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
      setSplashRevealing(false)
      setSplashReplay(true)
      setSplashKey((k) => k + 1)
      setSplash(true)
    }
    window.addEventListener('openjob-open-onboarding', openWizard)
    window.addEventListener('openjob-replay-splash', replaySplash)
    return () => {
      window.removeEventListener('openjob-open-onboarding', openWizard)
      window.removeEventListener('openjob-replay-splash', replaySplash)
    }
  }, [])

  // 左侧栏/顶栏不是滚动容器；滚轮落在这些区域时，把滚动转发给主内容区。
  // 弹窗、向导和真正可滚动的子元素保持原生行为，避免“滚错地方”。
  const mainRef = useRef<HTMLElement>(null)
  useEffect(() => {
    const onWheel = (event: WheelEvent) => {
      if (event.defaultPrevented || event.ctrlKey) return
      const main = mainRef.current
      if (!main) return
      const target = event.target as HTMLElement | null
      if (!target) return
      if (target.closest('dialog, [role="dialog"]')) return
      if (main.contains(target)) return

      // 鼠标停在一个确实能滚动的元素上：交给它自己处理
      let node: HTMLElement | null = target
      while (node && node !== document.body) {
        const style = window.getComputedStyle(node)
        if ((style.overflowY === 'auto' || style.overflowY === 'scroll') && node.scrollHeight > node.clientHeight + 1) {
          const canScrollDown = node.scrollTop + node.clientHeight < node.scrollHeight - 1
          const canScrollUp = node.scrollTop > 0
          if ((event.deltaY > 0 && canScrollDown) || (event.deltaY < 0 && canScrollUp)) return
        }
        node = node.parentElement
      }

      if (main.scrollHeight <= main.clientHeight + 1) return
      const delta = event.deltaMode === 1 ? event.deltaY * 16 : event.deltaY
      if (!delta) return
      main.scrollBy({ top: delta, behavior: 'auto' })
      event.preventDefault()
    }
    window.addEventListener('wheel', onWheel, { passive: false })
    return () => window.removeEventListener('wheel', onWheel)
  }, [])

  const closeOnboarding = (completed: boolean) => {
    setOnboardingOpen(false)
    try {
      if (completed) {
        localStorage.setItem('openjob-onboarding-completed', '1')
        localStorage.removeItem('openjob-onboarding-dismissed')
      } else {
        localStorage.setItem('openjob-onboarding-dismissed', '1')
      }
    } catch {
      /* localStorage 不可用时忽略 */
    }
  }

  const handleSplashRevealStart = useCallback(() => setSplashRevealing(true), [])
  const handleSplashDone = useCallback(() => {
    setSplash(false)
    setSplashRevealing(false)
    setSplashReplay(false)
  }, [])

  const shellSplashClass = splash ? (splashRevealing ? 'app-shell-emerge' : 'app-shell-standby') : ''

  return (
    <ToastProvider>
      <BrowserRouter>
        <a href="#main-content" className="skip-link">
          跳过导航，前往主内容
        </a>
        {splash && (
          <SplashScreen
            key={splashKey}
            replaying={splashReplay}
            quoteOffset={splashKey}
            onRevealStart={handleSplashRevealStart}
            onDone={handleSplashDone}
          />
        )}
        {!splash && (
          <OnboardingWizard open={onboardingOpen} onClose={closeOnboarding} />
        )}
        {/* 浅灰画布上的悬浮 App Shell：大圆角 + 柔和投影（桌面）；移动端贴边全幅 */}
        <div
          aria-hidden={splash && !splashRevealing ? true : undefined}
          className="h-dvh bg-canvas p-0 text-foreground sm:p-4 lg:p-6"
        >
          <div
            className={`app-shell mx-auto flex h-full max-w-[1560px] overflow-hidden rounded-none bg-shell shadow-shell sm:rounded-shell ${shellSplashClass}`}
          >
            <Sidebar />
            <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
              <Header />
              <main
                id="main-content"
                ref={mainRef}
                tabIndex={-1}
                className="min-w-0 flex-1 overflow-x-hidden overflow-y-auto px-4 pb-24 pt-5 outline-none md:px-7 lg:pb-6 xl:px-9"
              >
                <AnimatedRoutes />
              </main>
            </div>
          </div>
        </div>
        <BottomNav />
        <CommandPalette />
        <GlobalTaskDock />
      </BrowserRouter>
    </ToastProvider>
  )
}
