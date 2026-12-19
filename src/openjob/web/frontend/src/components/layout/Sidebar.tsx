import { NavLink, useLocation } from 'react-router-dom'
import { BrandMark } from '@/components/brand/Brand'
import { BarChart3, BriefcaseBusiness, ClipboardCheck, FileText, Inbox, LayoutDashboard, Radar, Settings } from 'lucide-react'
import { useEffect, useState } from 'react'

const navItems = [
  { to: '/', icon: LayoutDashboard, label: '工作台', shortLabel: '工作台' },
  { to: '/jobs', icon: BriefcaseBusiness, label: '岗位池', shortLabel: '岗位池' },
  { to: '/confirm', icon: ClipboardCheck, label: '投递确认', shortLabel: '确认' },
  { to: '/resume', icon: FileText, label: '简历工作台', shortLabel: '简历' },
  { to: '/stats', icon: BarChart3, label: '市场分析', shortLabel: '市场' },
  { to: '/monitor', icon: Radar, label: '监测执行', shortLabel: '监测' },
  { to: '/inbox', icon: Inbox, label: '回复工作台', shortLabel: '回复' },
  { to: '/config', icon: Settings, label: '配置', shortLabel: '配置' },
]


interface SidebarProps {
  pendingReplies?: number
}

export function Sidebar({ pendingReplies: pendingRepliesProp }: SidebarProps) {
  const [monitorCount, setMonitorCount] = useState(pendingRepliesProp ?? 0)
  const [inboxCount, setInboxCount] = useState(0)
  const location = useLocation()
  const activeKey = location.pathname

  useEffect(() => {
    if (pendingRepliesProp !== undefined) {
      setMonitorCount(pendingRepliesProp)
      return
    }

    let alive = true
    const fetchPendingReplies = async () => {
      try {
        const [repliesRes, inboxRes] = await Promise.all([
          fetch('/api/history/unresolved-replies/count', { cache: 'no-store' }),
          fetch('/api/inbox', { cache: 'no-store' }),
        ])
        if (!alive) return
        if (repliesRes.ok) {
          const repliesData = await repliesRes.json().catch(() => ({}))
          if (alive) setMonitorCount(Number(repliesData?.count) || 0)
        }
        if (inboxRes.ok) {
          const inboxData = await inboxRes.json().catch(() => ({}))
          if (alive) setInboxCount(Number(inboxData?.data?.pending_count) || 0)
        }
      } catch {
        /* 保持上次状态，避免瞬断闪烁 */
      }
    }

    void fetchPendingReplies()
    const interval = window.setInterval(fetchPendingReplies, 30000)
    return () => {
      alive = false
      window.clearInterval(interval)
    }
  }, [pendingRepliesProp])

  return (
    <aside className="hidden h-full min-h-0 w-[84px] shrink-0 flex-col items-center border-r border-card-border bg-shell py-3.5 lg:flex">
      {/* Logo */}
      <NavLink
        to="/"
        aria-label="OpenJob 工作台"
        className="mb-2 flex h-10 w-10 shrink-0 items-center justify-center transition-soft hover:scale-105"
      >
        <BrandMark size={30} />
      </NavLink>

      {/* 图标 + 短标签导航：消除纯图标盲猜成本，一眼看懂全站 8 个页面 */}
      <nav aria-label="侧栏导航" className="flex min-h-0 flex-1 flex-col items-center justify-center gap-1">
        {navItems.map(item => {
          const badgeCount = item.to === '/monitor' ? monitorCount : item.to === '/inbox' ? inboxCount : 0
          const badgeText = badgeCount > 99 ? '99+' : String(badgeCount)
          return (
            <NavLink
              key={item.to}
              to={item.to}
              aria-label={badgeCount > 0 ? `${item.label}（${badgeCount} 项待处理）` : item.label}
              className={({ isActive }) =>
                `group relative flex w-[64px] flex-col items-center justify-center gap-0.5 rounded-2xl py-1.5 transition-soft ${
                  isActive
                    ? 'bg-primary text-white shadow-pop'
                    : 'text-muted hover:bg-surface-hover hover:text-foreground'
                }`
              }
            >
              <item.icon key={item.to === activeKey ? activeKey : 'idle'} className="nav-icon h-[17px] w-[17px]" strokeWidth={1.8} aria-hidden="true" />
              <span className="text-[10px] font-medium leading-tight tracking-tight">{item.shortLabel}</span>
              {/* Tooltip：悬停与键盘聚焦展示完整页面名称与待办数 */}
              <span
                role="tooltip"
                className="pointer-events-none absolute left-full z-50 ml-2.5 whitespace-nowrap rounded-control bg-ink px-2.5 py-1.5 text-xs text-shell opacity-0 shadow-pop transition-soft -translate-x-1 group-hover:translate-x-0 group-hover:opacity-100 group-focus-visible:translate-x-0 group-focus-visible:opacity-100"
              >
                {badgeCount > 0 ? `${item.label} · ${badgeCount}` : item.label}
              </span>
              {badgeCount > 0 && (
                <span
                  aria-hidden="true"
                  className="absolute right-2 top-1 flex h-4 min-w-[16px] items-center justify-center rounded-full bg-danger px-1 text-[9px] font-bold leading-none text-white ring-2 ring-shell tabular-nums"
                >
                  {badgeText}
                </span>
              )}
            </NavLink>
          )
        })}
      </nav>

      {/* 底部版本标识：矮窗口下隐藏，避免把配置图标挤出可视区 */}
      <div className="mt-2 hidden shrink-0 text-[10px] font-semibold text-muted-3 [@media(min-height:680px)]:block" title="OpenJob v1.3.1">
        v1.3.1
      </div>
    </aside>
  )
}
