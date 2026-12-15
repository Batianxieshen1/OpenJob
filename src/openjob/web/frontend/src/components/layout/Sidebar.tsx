import { NavLink, useLocation } from 'react-router-dom'
import { BrandMark } from '@/components/brand/Brand'
import { BarChart3, BriefcaseBusiness, ClipboardCheck, FileText, Inbox, LayoutDashboard, Radar, Settings } from 'lucide-react'
import { useEffect, useState } from 'react'

const navItems = [
  { to: '/', icon: LayoutDashboard, label: '工作台' },
  { to: '/jobs', icon: BriefcaseBusiness, label: '岗位池' },
  { to: '/confirm', icon: ClipboardCheck, label: '投递确认' },
  { to: '/resume', icon: FileText, label: '简历工作台' },
  { to: '/stats', icon: BarChart3, label: '市场分析' },
  { to: '/monitor', icon: Radar, label: '监测执行' },
  { to: '/inbox', icon: Inbox, label: '回复工作台' },
  { to: '/config', icon: Settings, label: '配置' },
]


interface SidebarProps {
  pendingReplies?: number
}

export function Sidebar({ pendingReplies: pendingRepliesProp }: SidebarProps) {
  const [pendingReplies, setPendingReplies] = useState(pendingRepliesProp ?? 0)
  const location = useLocation()
  const activeKey = location.pathname

  useEffect(() => {
    if (pendingRepliesProp !== undefined) {
      setPendingReplies(pendingRepliesProp)
      return
    }

    const fetchPendingReplies = async () => {
      try {
        const [repliesRes, inboxRes] = await Promise.all([
          fetch('/api/history/unresolved-replies/count'),
          fetch('/api/inbox'),
        ])
        const repliesData = await repliesRes.json().catch(() => ({}))
        const inboxData = await inboxRes.json().catch(() => ({}))
        setPendingReplies(
          (Number(repliesData.count) || 0) + (Number(inboxData?.data?.pending_count) || 0),
        )
      } catch {
        setPendingReplies(0)
      }
    }

    fetchPendingReplies()
    const interval = setInterval(fetchPendingReplies, 30000)
    return () => clearInterval(interval)
  }, [pendingRepliesProp])

  return (
    <aside className="hidden h-full min-h-0 w-[76px] shrink-0 flex-col items-center border-r border-card-border bg-shell py-4 lg:flex">
      {/* Logo */}
      <NavLink
        to="/"
        aria-label="OpenJob 工作台"
        className="mb-3 flex h-10 w-10 items-center justify-center transition-soft hover:scale-105"
      >
        <BrandMark size={30} />
      </NavLink>

      {/* 图标导航 */}
      <nav className="flex min-h-0 flex-1 flex-col items-center justify-center gap-1">
        {navItems.map(item => (
          <NavLink
            key={item.to}
            to={item.to}
            className={({ isActive }) =>
              `group relative flex h-10 w-10 items-center justify-center rounded-2xl transition-soft ${
                isActive
                  ? 'bg-primary text-white shadow-pop'
                  : 'text-muted hover:bg-surface-hover hover:text-foreground'
              }`
            }
          >
            <item.icon key={item.to === activeKey ? activeKey : 'idle'} className="nav-icon h-[18px] w-[18px]" strokeWidth={1.8} />
            {/* Tooltip */}
            <span
              role="tooltip"
              className="pointer-events-none absolute left-full z-50 ml-2.5 whitespace-nowrap rounded-control bg-ink px-2.5 py-1.5 text-xs text-shell opacity-0 shadow-pop transition-soft group-hover:translate-x-0 group-hover:opacity-100 -translate-x-1"
            >
              {item.label}
            </span>
            {(item.to === '/monitor' || item.to === '/inbox') && pendingReplies > 0 && (
              <span
                className="absolute right-2 top-2 h-2 w-2 rounded-full bg-danger ring-2 ring-shell"
                aria-label="有待处理事项"
              />
            )}
          </NavLink>
        ))}
      </nav>

      {/* 底部版本标识：矮窗口下隐藏，避免把配置图标挤出可视区 */}
      <div className="mt-2 hidden text-[10px] font-semibold text-muted-3 [@media(min-height:640px)]:block" title="OpenJob v1.0">
        v1.0
      </div>
    </aside>
  )
}
