import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { PieChart, Pie, Cell, ResponsiveContainer, Tooltip } from 'recharts'
import { Building2, GraduationCap, MapPin, Wallet, BarChart3 } from 'lucide-react'
import { EmptyState } from '@/components/ui/EmptyState'
import { cn } from '@/lib/utils'
import { CompanyAvatar } from '@/components/jobs/CompanyAvatar'
import { useIsDarkTheme } from '@/components/brand/Brand'
import { WeeklyReportPanel } from '@/components/stats/WeeklyReportPanel'
import { GreetingEffectivenessPanel } from '@/components/stats/GreetingEffectivenessPanel'

interface NameCount {
  name: string
  count: number
  logo_path?: string
}

interface MarketStats {
  total: number
  platform?: NameCount[]
  city?: NameCount[]
  salary?: NameCount[]
  education?: NameCount[]
  experience?: NameCount[]
  recruitment?: NameCount[]
  top_companies?: NameCount[]
  skill_freq?: NameCount[]
  welfare_freq?: NameCount[]
}

const RECRUITMENT_LABELS: Record<string, string> = {
  campus: '实习/校招',
  experienced: '正式/社招',
  unknown: '未识别',
}

const PLATFORM_LABELS: Record<string, string> = {
  boss: 'BOSS 直聘',
  zhilian: '智联招聘',
  '51job': '前程无忧',
}

// 朱砂色阶：昼=晨刊朱砂 #C23A28，夜=绛夜提亮一档 #E04A32；同色透明度阶梯保证分类间可辨、与纸面/绛底均可区分
// 夜里的阶梯不能照搬昼的：暗底上 0.09~0.17 的透明度几乎与卡片同色（实测最暗一段与卡片只差 17/255），
// 所以夜的下限抬到 0.22，保证最后一个分类仍然看得见。
const DONUT_COLORS_DAY = [
  'rgb(194 58 40)',
  'rgb(194 58 40 / 0.65)',
  'rgb(194 58 40 / 0.42)',
  'rgb(194 58 40 / 0.25)',
  'rgb(194 58 40 / 0.15)',
  'rgb(194 58 40 / 0.08)',
]
const DONUT_COLORS_NIGHT = [
  'rgb(224 74 50)',
  'rgb(224 74 50 / 0.74)',
  'rgb(224 74 50 / 0.56)',
  'rgb(224 74 50 / 0.42)',
  'rgb(224 74 50 / 0.31)',
  'rgb(224 74 50 / 0.22)',
]

function displayName(key: string, labels?: Record<string, string>): string {
  return labels?.[key] ?? key
}

function share(count: number, total: number) {
  return total > 0 ? Math.round((count / total) * 100) : 0
}

function BarList({ items, labels, accent = false, grandTotal }: { items: NameCount[]; labels?: Record<string, string>; accent?: boolean; grandTotal?: number }) {
  const peak = Math.max(...items.map(i => i.count), 1)
  const denominator = grandTotal || peak
  return (
    <ul className="space-y-2.5">
      {items.map(item => (
        <li key={item.name}>
          <div className="flex items-baseline justify-between gap-2 text-[13px]">
            <span className="truncate text-foreground">{displayName(item.name, labels)}</span>
            <span className="shrink-0 text-xs tabular-nums text-muted">
              {item.count} <span className="text-muted-3">· {share(item.count, denominator)}%</span>
            </span>
          </div>
          <div className="mt-1 h-2 overflow-hidden rounded-full bg-surface-hover">
            <div
              className={cn('h-full rounded-full', accent ? 'bg-primary' : 'bg-primary/55')}
              style={{ width: `${Math.max(4, Math.round((item.count / peak) * 100))}%` }}
            />
          </div>
        </li>
      ))}
    </ul>
  )
}

function DonutChart({ items, labels }: { items: NameCount[]; labels?: Record<string, string> }) {
  const isDark = useIsDarkTheme()
  const donutColors = isDark ? DONUT_COLORS_NIGHT : DONUT_COLORS_DAY
  const top = items.slice(0, 5)
  const total = top.reduce((sum, i) => sum + i.count, 0) || 1
  return (
    <div className="flex flex-col items-center gap-3 sm:flex-row xl:flex-col 2xl:flex-row">
      <div className="relative h-[116px] w-[116px] shrink-0">
        <ResponsiveContainer width="100%" height="100%">
          <PieChart>
            <Pie
              data={top}
              dataKey="count"
              nameKey="name"
              innerRadius={33}
              outerRadius={54}
              paddingAngle={2}
              strokeWidth={0}
            >
              {top.map((_, i) => (
                <Cell key={i} fill={donutColors[i % donutColors.length]} />
              ))}
            </Pie>
            <Tooltip
              formatter={(value, name) => [`${value} 个`, displayName(String(name), labels)]}
              contentStyle={{
                borderRadius: 12,
                border: '1px solid rgb(var(--border-c))',
                backgroundColor: 'rgb(var(--surface))',
                color: 'rgb(var(--text))',
                fontSize: 12,
              }}
              itemStyle={{ color: 'rgb(var(--text))' }}
              labelStyle={{ color: 'rgb(var(--text-2))' }}
            />
          </PieChart>
        </ResponsiveContainer>
      </div>
      <ul className="w-full min-w-0 flex-1 space-y-1.5 text-xs">
        {top.map((item, i) => (
          <li key={item.name} className="flex items-center justify-between gap-2">
            <span className="flex min-w-0 items-center gap-1.5 text-muted">
              <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: donutColors[i % donutColors.length] }} />
              <span className="truncate">{displayName(item.name, labels)}</span>
            </span>
            <span className="shrink-0 font-semibold tabular-nums text-foreground">{share(item.count, total)}%</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

function ChipCloud({ items, accent = false }: { items: NameCount[]; accent?: boolean }) {
  const peak = Math.max(...items.map(i => i.count), 1)
  return (
    <div className="flex flex-wrap gap-1.5">
      {items.map(item => {
        const ratio = item.count / peak
        const size = ratio > 0.66 ? 'text-[13px] font-semibold' : ratio > 0.33 ? 'text-xs' : 'text-[11px]'
        return (
          <span
            key={item.name}
            className={cn(
              'inline-flex items-center gap-1 rounded-full border px-2.5 py-1 transition-soft',
              size,
              ratio > 0.66 && accent
                ? 'border-primary/40 bg-accent-soft text-primary'
                : 'border-card-border bg-surface-hover text-muted'
            )}
            title={`${item.name}：出现 ${item.count} 次`}
          >
            {item.name}
            <span className="tabular-nums opacity-70">{item.count}</span>
          </span>
        )
      })}
    </div>
  )
}

function RankList({ items, logoByName }: { items: NameCount[]; logoByName?: Record<string, string> }) {
  const peak = Math.max(...items.map(i => i.count), 1)
  return (
    <ol className="space-y-2">
      {items.map((item, i) => (
        <li key={item.name} className="flex items-center gap-3">
          <span
            className={cn(
              'flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold tabular-nums',
              i === 0 ? 'bg-ink text-shell' : 'bg-surface-hover text-muted'
            )}
          >
            {i + 1}
          </span>
          {logoByName?.[item.name] && (
            <CompanyAvatar company={item.name} logoPath={logoByName[item.name]} size={20} />
          )}
          <span className="min-w-0 flex-1 truncate text-[13px] text-foreground">{item.name}</span>
          <div className="hidden h-1.5 w-20 overflow-hidden rounded-full bg-surface-hover sm:block">
            <div className="h-full rounded-full bg-primary/55" style={{ width: `${Math.round((item.count / peak) * 100)}%` }} />
          </div>
          <span className="w-8 shrink-0 text-right text-xs tabular-nums text-muted">{item.count}</span>
        </li>
      ))}
    </ol>
  )
}

function ModuleCard({ title, hint, children, className }: { title: string; hint?: string; children: React.ReactNode; className?: string }) {
  return (
    <section className={cn('rounded-module border border-card-border bg-card p-5 shadow-card', className)}>
      <div className="mb-4 flex items-baseline justify-between gap-2">
        <h3 className="text-[15px] font-semibold">{title}</h3>
        {hint && <span className="text-[11px] text-muted-3">{hint}</span>}
      </div>
      {children}
    </section>
  )
}

type Scope = 'all' | 'pass' | 'filtered'
type StatsTab = 'market' | 'weekly' | 'greeting'

const SCOPE_LABELS: Record<Scope, string> = {
  all: '全部岗位',
  pass: '过线岗位',
  filtered: '已过滤岗位',
}

const TAB_LABELS: Record<StatsTab, string> = {
  market: '市场画像',
  weekly: '求职周报',
  greeting: '招呼语洞察',
}

export default function StatsPage() {
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const rawTab = searchParams.get('tab')
  const activeTab: StatsTab = rawTab === 'weekly' || rawTab === 'greeting' ? rawTab : 'market'
  const setActiveTab = (tab: StatsTab) => {
    const next = new URLSearchParams(searchParams)
    if (tab === 'market') next.delete('tab')
    else next.set('tab', tab)
    setSearchParams(next, { replace: true })
  }
  const [scope, setScope] = useState<Scope>('all')
  const fetchSeqRef = useRef(0)
  const [stats, setStats] = useState<MarketStats | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const [reloadTick, setReloadTick] = useState(0)

  useEffect(() => {
    const seq = ++fetchSeqRef.current
    const controller = new AbortController()
    setLoading(true)
    fetch(`/api/market/stats?scope=${scope}`, { cache: 'no-store', signal: controller.signal })
      .then(async res => {
        const data = await res.json().catch(() => null)
        if (!res.ok) {
          const msg = data && typeof data === 'object' && 'error' in data ? String((data as { error?: unknown }).error || '') : ''
          throw new Error(msg || `市场数据加载失败（HTTP ${res.status}）`)
        }
        if (!data || typeof data.total !== 'number') {
          throw new Error('市场数据返回格式异常')
        }
        return data as MarketStats
      })
      .then(data => {
        if (seq !== fetchSeqRef.current) return
        setStats(data)
        setError('')
      })
      .catch(err => {
        if (controller.signal.aborted || seq !== fetchSeqRef.current) return
        setError(err instanceof Error && err.message ? err.message : '市场数据加载失败，请稍后重试')
      })
      .finally(() => {
        if (seq === fetchSeqRef.current) setLoading(false)
      })
    return () => controller.abort()
  }, [scope, reloadTick])

  const conclusions = useMemo(() => {
    if (!stats) return []
    const topCity = stats.city?.[0]
    // 后端 salary 按低→高薪资阶梯排序供柱状图展示，结论卡应取真实人数最多的有效区间
    const topSalary =
      stats.salary?.reduce<NameCount | undefined>((best, item) => {
        if (item.name === '未标注') return best
        if (!best || item.count > best.count) return item
        return best
      }, undefined) ?? stats.salary?.[0]
    const topEdu = stats.education?.[0]
    const cards = [
      { icon: Building2, label: '样本岗位', value: String(stats.total), hint: SCOPE_LABELS[scope] },
      topCity && { icon: MapPin, label: '最集中城市', value: displayName(topCity.name), hint: `占 ${share(topCity.count, stats.total)}%` },
      topSalary && { icon: Wallet, label: '主流薪资段', value: topSalary.name, hint: `${topSalary.count} 个岗位` },
      topEdu && { icon: GraduationCap, label: '主流学历', value: topEdu.name, hint: `占 ${share(topEdu.count, stats.total)}%` },
    ]
    return cards.filter(Boolean) as Array<{ icon: typeof Building2; label: string; value: string; hint: string }>
  }, [stats, scope])

  const summary = useMemo(() => {
    if (!stats) return ''
    const parts: string[] = []
    const topCity = stats.city?.[0]
    const topSkill = stats.skill_freq?.[0]
    const campus = stats.recruitment?.find(r => r.name === 'campus')
    if (topCity) parts.push(`「${displayName(topCity.name)}」岗位最集中（占 ${share(topCity.count, stats.total)}%）`)
    if (topSkill) parts.push(`JD 里「${topSkill.name}」出现最多（${topSkill.count} 次），可以在简历里重点呼应`)
    if (campus) parts.push(`实习/校招类占 ${share(campus.count, stats.total)}%`)
    return parts.length > 0 ? `${parts.join('；')}。` : ''
  }, [stats, scope])

  const headerTabs = (
    <div className="flex flex-wrap items-center gap-2">
      <div className="flex items-center gap-1 rounded-full border border-card-border bg-card p-1" role="tablist" aria-label="分析视图">
        {(Object.keys(TAB_LABELS) as StatsTab[]).map(key => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={activeTab === key}
            onClick={() => setActiveTab(key)}
            className={cn(
              'rounded-full px-3.5 py-1.5 text-xs font-semibold transition-soft',
              activeTab === key ? 'bg-primary text-white shadow-pop' : 'text-muted hover:text-foreground'
            )}
          >
            {TAB_LABELS[key]}
          </button>
        ))}
      </div>
      {activeTab === 'market' && (
        <div className="flex items-center gap-1 rounded-full border border-card-border bg-card p-1" role="group" aria-label="统计范围">
          {(Object.keys(SCOPE_LABELS) as Scope[]).map(key => (
            <button
              key={key}
              type="button"
              onClick={() => setScope(key)}
              className={cn(
                'rounded-full px-3.5 py-1.5 text-xs font-semibold transition-soft',
                scope === key ? 'bg-ink text-shell' : 'text-muted hover:text-foreground'
              )}
            >
              {SCOPE_LABELS[key]}
            </button>
          ))}
        </div>
      )}
    </div>
  )

  if (activeTab === 'weekly') {
    return (
      <div className="rise-in mx-auto max-w-[1440px] space-y-4">
        <header className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="t-h1 hidden lg:block">市场分析</h1>
            <p className="mt-1 text-[13px] text-muted">每周投递漏斗复盘、环比变化与待办清单，确认后可归档为 Markdown / Obsidian 笔记。</p>
          </div>
          {headerTabs}
        </header>
        <WeeklyReportPanel />
      </div>
    )
  }

  if (activeTab === 'greeting') {
    return (
      <div className="rise-in mx-auto max-w-[1440px] space-y-4">
        <header className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="t-h1 hidden lg:block">市场分析</h1>
            <p className="mt-1 text-[13px] text-muted">按招呼语字数与句式统计 HR 回复情况，辅助调优开场风格。</p>
          </div>
          {headerTabs}
        </header>
        <GreetingEffectivenessPanel />
      </div>
    )
  }

  if (loading) {
    return (
      <div className="rise-in mx-auto max-w-[1440px] space-y-4">
        <div className="skeleton h-8 w-48" />
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
          {[...Array(4)].map((_, i) => (
            <div key={i} className="skeleton h-24 w-full" />
          ))}
          <div className="skeleton h-56 w-full md:col-span-2 xl:col-span-3" />
        </div>
      </div>
    )
  }

  if (error) {
    return (
      <div className="rise-in mx-auto max-w-[1440px] space-y-4">
        <header className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="t-h1 hidden lg:block">市场分析</h1>
            <p className="mt-1 text-[13px] text-muted">基于{SCOPE_LABELS[scope]}的市场画像，随每轮采集自动更新。</p>
          </div>
          {headerTabs}
        </header>
        <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-danger/40 bg-danger/5 px-4 py-3 text-sm text-danger">
          <span>{error}</span>
          <button
            type="button"
            onClick={() => setReloadTick(t => t + 1)}
            className="rounded-full border border-danger/40 px-3 py-1 text-xs font-semibold text-danger transition-soft hover:bg-danger/10"
          >
            重试
          </button>
        </div>
      </div>
    )
  }

  if (!stats || stats.total === 0) {
    return (
      <div className="rise-in mx-auto max-w-[1440px] space-y-4">
        <header className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="t-h1 hidden lg:block">市场分析</h1>
            <p className="mt-1 text-[13px] text-muted">基于{SCOPE_LABELS[scope]}的市场画像，随每轮采集自动更新。</p>
          </div>
          {headerTabs}
        </header>
        <EmptyState
          icon={BarChart3}
          title="还没有岗位数据"
          description="先在工作台运行一次采集并评分，之后这里会生成市场画像。"
          action={
            <button
              type="button"
              onClick={() => navigate('/')}
              className="rounded-full bg-ink px-5 py-2 text-xs font-semibold text-shell transition-soft hover:-translate-y-px"
            >
              去工作台运行采集
            </button>
          }
        />
      </div>
    )
  }

  return (
    <div className="rise-in mx-auto max-w-[1440px] space-y-4">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="t-h1 hidden lg:block">市场分析</h1>
          <p className="mt-1 text-[13px] text-muted">
            基于{SCOPE_LABELS[scope]}（{stats.total} 个）的市场画像，随每轮采集自动更新。
          </p>
        </div>
        {headerTabs}
      </header>

      {/* 结论卡 */}
      <div className="stagger grid grid-cols-2 gap-3 xl:grid-cols-4">
        {conclusions.map(card => (
          <div key={card.label} className="rounded-card border border-card-border bg-card p-4 shadow-card">
            <div className="flex items-center gap-1.5 text-[11px] text-muted">
              <card.icon className="h-3.5 w-3.5" />
              {card.label}
            </div>
            <div className="mt-1.5 truncate text-xl font-semibold text-foreground">{card.value}</div>
            <div className="mt-0.5 text-[11px] text-muted-3">{card.hint}</div>
          </div>
        ))}
      </div>

      {/* 市场结论 */}
      {summary && (
        <div className="rounded-card border border-primary/20 bg-accent-soft px-5 py-3.5 text-[13px] leading-6 text-primary">
          <span className="mr-1.5 font-semibold">市场结论</span>
          {summary}
        </div>
      )}

      {/* 分布模块 */}
      <div className="stagger grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-12 [&>*]:min-w-0">
        {stats.city && stats.city.length > 0 && (
          <div className="xl:col-span-6">
            <ModuleCard title="城市分布" hint="岗位数 · 占全部岗位">
              <BarList items={stats.city.slice(0, 8)} grandTotal={stats.total} />
            </ModuleCard>
          </div>
        )}
        {stats.education && stats.education.length > 0 && (
          <div className="xl:col-span-3">
            <ModuleCard title="学历要求">
              <DonutChart items={stats.education} />
            </ModuleCard>
          </div>
        )}
        {stats.recruitment && stats.recruitment.length > 0 && (
          <div className="xl:col-span-3">
            <ModuleCard title="招聘类型">
              <DonutChart items={stats.recruitment} labels={RECRUITMENT_LABELS} />
            </ModuleCard>
          </div>
        )}
        {stats.salary && stats.salary.length > 0 && (
          <div className="xl:col-span-6">
            <ModuleCard title="薪资分布" hint="月薪 K / 日薪 · 占全部岗位">
              <BarList items={stats.salary.slice(0, 8)} accent grandTotal={stats.total} />
            </ModuleCard>
          </div>
        )}
        {stats.top_companies && stats.top_companies.length > 0 && (
          <div className="xl:col-span-3">
            <ModuleCard title="岗位最多的公司">
              <RankList
                items={stats.top_companies.slice(0, 6)}
                logoByName={Object.fromEntries(stats.top_companies.filter(c => c.logo_path).map(c => [c.name, c.logo_path as string]))}
              />
            </ModuleCard>
          </div>
        )}
        {stats.platform && stats.platform.length > 0 && (
          <div className="xl:col-span-3">
            <ModuleCard title="来源平台">
              <div className="flex flex-wrap gap-1.5">
                {stats.platform.map(p => (
                  <span key={p.name} className="inline-flex items-center gap-1 rounded-full bg-accent-soft px-3 py-1.5 text-xs font-semibold text-primary">
                    {displayName(p.name, PLATFORM_LABELS)}
                    <span className="tabular-nums opacity-70">{p.count}</span>
                  </span>
                ))}
              </div>
              {stats.experience && stats.experience.length > 0 && (
                <div className="mt-4 border-t border-card-border pt-3">
                  <div className="mb-2 text-xs text-muted">经验要求</div>
                  <BarList items={stats.experience.slice(0, 4)} />
                </div>
              )}
            </ModuleCard>
          </div>
        )}
        {stats.skill_freq && stats.skill_freq.length > 0 && (
          <div className="xl:col-span-6">
            <ModuleCard title="JD 技能关键词" hint="字号越大出现越多">
              <ChipCloud items={stats.skill_freq.slice(0, 18)} accent />
            </ModuleCard>
          </div>
        )}
        {stats.welfare_freq && stats.welfare_freq.length > 0 && (
          <div className="xl:col-span-6">
            <ModuleCard title="JD 福利关键词" hint="警惕与 JD 原文不符的标签">
              <ChipCloud items={stats.welfare_freq.slice(0, 18)} />
            </ModuleCard>
          </div>
        )}
      </div>
    </div>
  )
}
