import { useConfig } from '@/hooks/useConfig'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Slider } from '@/components/ui/slider'
import { TagsInput } from '@/components/ui/tags-input'
import { ConfirmDialog } from '@/components/ui/ConfirmDialog'
import { useToast } from '@/components/ui/ToastProvider'
import { extractApiError } from '@/lib/api'
import { CityMultiSelect, type CityOption } from '@/components/config/CityMultiSelect'
import { BaseResumes } from '@/components/config/BaseResumes'
import { ResumeMaterials } from '@/components/config/ResumeMaterials'
import { SplashPrefsPanel } from '@/components/config/SplashPrefsPanel'
import { Card } from '@/components/ui/card'
import { Save, RotateCcw, Upload, Trash2, ChevronDown, ChevronRight, Compass, CheckCircle2, Circle, RefreshCw, Search, X } from 'lucide-react'
import { useMemo, useState, useEffect } from 'react'
import { useSearchParams } from 'react-router-dom'
import { LoadingState } from '@/components/ui/Loading'
import { CONFIG_SECTIONS, matchConfigSections, type ConfigSectionKey } from '@/lib/configSearch'

const AI_SERVICES = {
  anthropic: {
    label: 'Claude / Anthropic',
    provider: 'anthropic',
    baseUrl: '',
    defaultModel: 'claude-sonnet-4-6',
    keyEnv: 'ANTHROPIC_API_KEY',
  },
  deepseek: {
    label: 'DeepSeek',
    provider: 'openai_compatible',
    baseUrl: 'https://api.deepseek.com',
    defaultModel: 'deepseek-chat',
    keyEnv: 'DEEPSEEK_API_KEY',
  },
  doubao: {
    label: '豆包 / 火山方舟',
    provider: 'openai_compatible',
    baseUrl: 'https://ark.cn-beijing.volces.com/api/v3',
    defaultModel: '',
    keyEnv: 'ARK_API_KEY',
  },
  custom: {
    label: '其他 OpenAI 兼容接口',
    provider: 'openai_compatible',
    baseUrl: '',
    defaultModel: '',
    keyEnv: 'OPENAI_API_KEY',
  },
} as const

type AiService = keyof typeof AI_SERVICES
type PlatformId = 'boss' | 'zhilian' | '51job'
const SCHEDULE_PLATFORMS: Array<{ id: PlatformId; label: string }> = [
  { id: 'boss', label: 'BOSS 直聘' },
  { id: 'zhilian', label: '智联招聘' },
  { id: '51job', label: '前程无忧' },
]

export default function ConfigPage() {
  const { config, loading, saving, dirty, error, message, updateConfig, saveConfig, resetConfig } = useConfig()
  const { toast } = useToast()
  const [searchParams] = useSearchParams()
  const requestedSection = searchParams.get('section')
  const [expandedSections, setExpandedSections] = useState<Record<string, boolean>>(() => ({
    profile: true,
    search: true,
    ...(requestedSection ? { [requestedSection]: true } : {}),
  }))
  // 深链 ?section=xxx：展开对应分区并滚到它（原来靠整页刷新才生效，而且不会滚动）
  useEffect(() => {
    if (!requestedSection || loading) return
    setExpandedSections(prev => (prev[requestedSection] ? prev : { ...prev, [requestedSection]: true }))
    const timer = window.setTimeout(() => {
      document.getElementById(`section-${requestedSection}`)?.scrollIntoView({ block: 'start' })
    }, 120)
    return () => window.clearTimeout(timer)
  }, [requestedSection, loading])

  // 未保存更改防误关闭提示
  useEffect(() => {
    if (!dirty) return
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [dirty])

  const [resumeInfo, setResumeInfo] = useState<any>(null)
  const [resumeUploadError, setResumeUploadError] = useState('')
  const [resumeDragging, setResumeDragging] = useState(false)
  const [confirmDeleteResume, setConfirmDeleteResume] = useState(false)
  const [confirmResetOpen, setConfirmResetOpen] = useState(false)
  const [pendingAiService, setPendingAiService] = useState<AiService | null>(null)
  const [aiTest, setAiTest] = useState<{ testing: boolean; ok?: boolean; message?: string }>({ testing: false })
  const [cityOptions, setCityOptions] = useState<CityOption[]>([])
  const [zhilianCityOptions, setZhilianCityOptions] = useState<CityOption[]>([])
  const [job51CityOptions, setJob51CityOptions] = useState<CityOption[]>([])
  const [cityRefreshing, setCityRefreshing] = useState(false)
  const [cityMessage, setCityMessage] = useState('')
  const [browserStatus, setBrowserStatus] = useState<{ connected?: boolean; accepted?: boolean; engine?: string; browser_name?: string; browser_product?: string } | null>(null)
  const [browserChecking, setBrowserChecking] = useState(false)
  const [browserLaunching, setBrowserLaunching] = useState<'chrome' | 'edge' | null>(null)
  const [browserMessage, setBrowserMessage] = useState('')
  const [sectionQuery, setSectionQuery] = useState('')

  const matchedSections = useMemo(() => matchConfigSections(sectionQuery), [sectionQuery])
  const isFilteringSections = sectionQuery.trim().length > 0
  const hasVisibleBasic = CONFIG_SECTIONS.some(s => s.group === 'basic' && matchedSections.has(s.key))
  const hasVisibleAdvanced = CONFIG_SECTIONS.some(s => s.group === 'advanced' && matchedSections.has(s.key))
  const allExpanded = CONFIG_SECTIONS.every(s => expandedSections[s.key])

  const expandAllSections = () => {
    const next: Record<string, boolean> = {}
    for (const s of CONFIG_SECTIONS) next[s.key] = true
    setExpandedSections(next)
  }

  const collapseToBasic = () => {
    setExpandedSections({ profile: true, search: true })
  }

  const refreshBrowserStatus = async () => {
    setBrowserChecking(true)
    setBrowserMessage('')
    try {
      const res = await fetch('/api/diagnostics/browser', { cache: 'no-store' })
      const data = await res.json()
      if (!res.ok) throw new Error(data.error || '浏览器状态检测失败')
      setBrowserStatus(data)
    } catch (err) {
      setBrowserStatus(null)
      setBrowserMessage(err instanceof Error ? err.message : '浏览器状态检测失败')
    } finally {
      setBrowserChecking(false)
    }
  }

  const launchBrowser = async (engine: 'chrome' | 'edge') => {
    setBrowserLaunching(engine)
    setBrowserMessage('')
    try {
      const res = await fetch('/api/browser/launch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ engine }),
      })
      const data = await res.json()
      if (!res.ok || !data.ok) throw new Error(data.error || '浏览器启动失败')
      setBrowserMessage(`${data.browser || (engine === 'edge' ? 'Microsoft Edge' : 'Google Chrome')} 已启动，正在检测连接…`)
      await new Promise(resolve => window.setTimeout(resolve, 2500))
      await refreshBrowserStatus()
    } catch (err) {
      setBrowserMessage(err instanceof Error ? err.message : '浏览器启动失败')
    } finally {
      setBrowserLaunching(null)
    }
  }

  useEffect(() => {
    void refreshBrowserStatus()
  }, [])

  useEffect(() => {
    fetch('/api/resume', { cache: 'no-store' })
      .then(async r => (r.ok ? r.json() : null))
      .then(data => { if (data && data.filename) setResumeInfo(data); else setResumeInfo(null) })
      .catch(() => {})
    fetch('/api/cities', { cache: 'no-store' })
      .then(r => r.json())
      .then(data => {
        if (Array.isArray(data.cities)) setCityOptions(data.cities)
        if (!data.ok) setCityMessage(data.error || '本地城市列表读取失败')
      })
      .catch(() => setCityMessage('本地城市列表读取失败'))
    fetch('/api/cities?platform=zhilian', { cache: 'no-store' })
      .then(r => r.json())
      .then(data => {
        if (Array.isArray(data.cities)) setZhilianCityOptions(data.cities)
      })
      .catch(() => {})
    fetch('/api/cities?platform=51job', { cache: 'no-store' })
      .then(r => r.json())
      .then(data => {
        if (Array.isArray(data.cities)) setJob51CityOptions(data.cities)
      })
      .catch(() => {})
  }, [])

  const toggleSection = (key: string) => {
    setExpandedSections(prev => ({ ...prev, [key]: !prev[key] }))
  }

  const jumpToSection = (key: string) => {
    setExpandedSections(prev => ({ ...prev, [key]: true }))
    window.setTimeout(() => {
      document.getElementById(`section-${key}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    }, 60)
  }

  const uploadResumeFile = async (file: File) => {
    setResumeUploadError('')
    const form = new FormData()
    form.append('file', file)
    try {
      const res = await fetch('/api/resume/upload', { method: 'POST', body: form })
      const data = await res.json().catch(() => null)
      if (!res.ok || !data?.success) {
        setResumeUploadError(extractApiError(data, '简历上传失败'))
        return
      }
      setResumeInfo({ filename: data.filename, size: data.size, path: data.path })
      updateConfig('profile.resume_path', data.path)
      toast({ title: `已上传简历：${data.filename}`, tone: 'success' })
    } catch {
      setResumeUploadError('网络错误，简历上传失败')
    }
  }

  const handleResumeUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    await uploadResumeFile(file)
  }

  const handleResumeDelete = async () => {
    setConfirmDeleteResume(false)
    setResumeUploadError('')
    try {
      const res = await fetch('/api/resume', { method: 'DELETE' })
      const data = await res.json().catch(() => null)
      if (!res.ok) {
        setResumeUploadError(extractApiError(data, '简历删除失败，请重试'))
        return
      }
      setResumeInfo(null)
      updateConfig('profile.resume_path', '')
      toast({ title: '已删除简历文件', tone: 'info' })
    } catch {
      setResumeUploadError('网络错误，简历删除失败，请重试')
    }
  }

  const handleAiTest = async () => {
    if (dirty) {
      setAiTest({ testing: false, ok: false, message: '请先保存当前配置，再测试 AI 连接。' })
      return
    }
    setAiTest({ testing: true })
    try {
      const res = await fetch('/api/diagnostics/ai', { cache: 'no-store' })
      const data = await res.json()
      const check = Array.isArray(data.checks) ? data.checks[0] : null
      setAiTest({
        testing: false,
        ok: Boolean(res.ok && data.ok),
        message: check ? `${check.message}：${check.detail}` : (data.messages?.[0] || 'AI 接口未返回检测结果'),
      })
    } catch {
      setAiTest({ testing: false, ok: false, message: '无法连接本地检测接口，请确认 OpenJob 后端正在运行。' })
    }
  }

  const applyAiServiceChange = (service: AiService) => {
    const preset = AI_SERVICES[service] ?? AI_SERVICES.custom
    updateConfig('ai.service', service)
    updateConfig('ai.provider', preset.provider)
    updateConfig('ai.base_url', preset.baseUrl)
    updateConfig('ai.model', preset.defaultModel)
    updateConfig('ai.api_key', '')
    updateConfig('ai.api_key_masked', '')
    updateConfig('ai.auth_token_masked', '')
    updateConfig('ai.clear_credentials', true)
    setAiTest({ testing: false })
  }

  const handleAiServiceChange = (service: AiService) => {
    const rawService = config?.ai?.service || (config?.ai?.provider === 'openai_compatible' ? 'custom' : 'anthropic')
    const currentService = (rawService in AI_SERVICES ? rawService : 'custom') as AiService
    if (service === currentService) return
    if (config?.ai?.api_key || config?.ai?.api_key_masked || config?.ai?.auth_token_masked) {
      setPendingAiService(service)
      return
    }
    applyAiServiceChange(service)
  }

  const handleCityRefresh = async () => {
    setCityRefreshing(true)
    setCityMessage('')
    try {
      const res = await fetch('/api/cities/refresh', { method: 'POST' })
      const data = await res.json()
      if (Array.isArray(data.cities)) setCityOptions(data.cities)
      if (!res.ok || !data.ok) throw new Error(data.error || '刷新失败，继续使用本地城市列表')
      setCityMessage(`已刷新 ${data.count} 个城市。`)
    } catch (error) {
      setCityMessage(error instanceof Error ? error.message : '刷新失败，继续使用本地城市列表')
    } finally {
      setCityRefreshing(false)
    }
  }

  const platformSearch = (platform: PlatformId) => {
    const legacy = platform === 'boss' && config?.search && typeof config.search === 'object' ? config.search : {}
    const specific = config?.platforms?.[platform]?.search && typeof config.platforms[platform].search === 'object'
      ? config.platforms[platform].search
      : {}
    return {
      ...legacy,
      ...specific,
      keywords: specific.keywords?.length ? specific.keywords : legacy.keywords,
      cities: specific.cities?.length ? specific.cities : legacy.cities,
      city_codes: Object.keys(specific.city_codes || {}).length ? specific.city_codes : legacy.city_codes,
      max_pages: specific.max_pages || legacy.max_pages || (platform === 'boss' ? 3 : 1),
      sort: specific.sort || legacy.sort || 'default',
    }
  }

  const updatePlatformSearch = (platform: PlatformId, key: string, value: any) => {
    updateConfig(`platforms.${platform}.search.${key}`, value)
    if (platform === 'boss') updateConfig(`search.${key}`, value)
  }

  const updatePlatformCities = (platform: PlatformId, cities: string[]) => {
    const platformCityOptions = platform === 'zhilian' ? zhilianCityOptions : job51CityOptions
    const cityCodes = platform !== 'boss'
      ? Object.fromEntries(cities.map(city => {
        const found = platformCityOptions.find(option => option.name.replace(/市$/, '') === city.replace(/市$/, ''))
        return [city, found?.code || '']
      }).filter(([, code]) => code))
      : Object.fromEntries(cityOptions.filter(city => cities.includes(city.name)).map(city => [city.name, city.code]))
    updatePlatformSearch(platform, 'cities', cities)
    updatePlatformSearch(platform, 'city_codes', cityCodes)
    if (platform === 'boss') updateConfig('profile.target_cities', cities)
  }

  const setPlatformEnabled = (platform: PlatformId, enabled: boolean) => {
    updateConfig(`platforms.${platform}.enabled`, enabled)
    const currentOrder: PlatformId[] = Array.isArray(config?.collection?.default_order)
      ? config.collection.default_order.filter((item: unknown): item is PlatformId => item === 'boss' || item === 'zhilian' || item === '51job')
      : ['boss'] as PlatformId[]
    const nextOrder = enabled
      ? [...currentOrder, ...(!currentOrder.includes(platform) ? [platform] : [])]
      : currentOrder.filter(item => item !== platform)
    updateConfig('collection.default_order', nextOrder.length ? nextOrder : ['boss'])
  }

  const setCollectionOrder = (value: string) => {
    const enabled = (['boss', 'zhilian', '51job'] as PlatformId[]).filter(platform => config?.platforms?.[platform]?.enabled !== false)
    const requested = value.split(',').filter((item): item is PlatformId => item === 'boss' || item === 'zhilian' || item === '51job')
    const next = [...requested, ...enabled.filter(platform => !requested.includes(platform))]
    updateConfig('collection.default_order', next.length ? next : ['boss'])
  }

  const setScheduledPlatform = (platform: PlatformId, enabled: boolean) => {
    const current = Array.isArray(config?.collection_schedule?.platforms)
      ? (config.collection_schedule.platforms as unknown[]).filter((item: unknown): item is PlatformId => item === 'boss' || item === 'zhilian' || item === '51job')
      : ['boss'] as PlatformId[]
    const next = enabled
      ? [...current, ...(!current.includes(platform) ? [platform] : [])]
      : current.filter(item => item !== platform)
    updateConfig('collection_schedule.platforms', next.length ? next : ['boss'])
  }

  const localNow = new Date()
  const todayLocal = `${localNow.getFullYear()}-${String(localNow.getMonth() + 1).padStart(2, '0')}-${String(localNow.getDate()).padStart(2, '0')}`

  if (loading) {
    return <LoadingState />
  }

  if (error || !config) {
    return (
      <div className="flex h-full items-center justify-center">
        <div className="max-w-md rounded-2xl border border-card-border bg-surface-hover p-6 text-center">
          <div className="text-sm font-semibold text-foreground">配置加载失败</div>
          <p className="mt-2 text-xs leading-6 text-muted">
            请确认后端服务已启动：在项目根目录运行 openjob web，或启动 127.0.0.1:8686 后刷新页面。
          </p>
          {error && <p className="mt-3 rounded-lg bg-danger/10 px-3 py-2 text-xs text-danger">{error}</p>}
          <Button className="mt-4" size="sm" onClick={resetConfig}>重试</Button>
        </div>
      </div>
    )
  }

  const bossSearchEstimate = platformSearch('boss')
  const bossEstimateKeywords = Array.isArray(bossSearchEstimate.keywords) ? bossSearchEstimate.keywords : []
  const bossEstimateCities = Array.isArray(bossSearchEstimate.cities) && bossSearchEstimate.cities.length
    ? bossSearchEstimate.cities
    : (config.profile?.target_cities || [])
  const bossEstimateMaxPages = Math.max(Number(bossSearchEstimate.max_pages) || 1, 1)
  const bossTheoreticalPages = bossEstimateKeywords.length * bossEstimateCities.length * bossEstimateMaxPages
  const bossDailySearchLimit = Math.max(Number(config.collection?.daily_search_page_limit) || 60, 1)
  const bossTheoreticalExceedsLimit = bossTheoreticalPages > bossDailySearchLimit

  const aiConfigured = Boolean(config?.ai?.api_key || config?.ai?.api_key_masked || config?.ai?.auth_token_masked)
  const keywordCount = Array.isArray(config?.search?.keywords) ? config.search.keywords.length : 0
  const cityCount = Array.isArray(config?.search?.cities) && config.search.cities.length
    ? config.search.cities.length
    : (Array.isArray(config?.profile?.target_cities) ? config.profile.target_cities.length : 0)
  const basicChecks = [
    {
      key: 'profile',
      label: '简历底稿',
      ok: Boolean(resumeInfo?.filename),
      detail: resumeInfo?.filename || '还没有上传简历',
    },
    {
      key: 'search',
      label: '搜索范围',
      ok: keywordCount > 0 && cityCount > 0,
      detail: keywordCount > 0 || cityCount > 0 ? `${keywordCount} 个关键词 · ${cityCount} 个城市` : '还没有填写关键词和城市',
    },
    {
      key: 'ai',
      label: 'AI 连接',
      ok: aiConfigured,
      detail: aiConfigured ? '已保存凭证，可测试连接' : '还没有配置 AI Key',
    },
  ]

  const rawAiService = config?.ai?.service || (config?.ai?.provider === 'openai_compatible' ? 'custom' : 'anthropic')
  const safeAiService: AiService = (rawAiService in AI_SERVICES ? rawAiService : 'custom') as AiService
  const currentCollectionOrder = Array.isArray(config.collection?.default_order) ? config.collection.default_order.join(',') : 'boss'
  const collectionOrderOptions: Array<{ value: string; label: string }> = [
    { value: 'boss', label: 'BOSS 直聘' },
    { value: 'zhilian', label: '智联招聘' },
    { value: '51job', label: '前程无忧' },
    { value: 'boss,zhilian', label: 'BOSS 直聘 → 智联招聘' },
    { value: 'zhilian,boss', label: '智联招聘 → BOSS 直聘' },
    { value: 'boss,51job', label: 'BOSS 直聘 → 前程无忧' },
    { value: '51job,boss', label: '前程无忧 → BOSS 直聘' },
    { value: 'zhilian,51job', label: '智联招聘 → 前程无忧' },
    { value: 'boss,zhilian,51job', label: 'BOSS → 智联 → 前程无忧' },
  ]
  if (currentCollectionOrder && !collectionOrderOptions.some(o => o.value === currentCollectionOrder)) {
    collectionOrderOptions.push({ value: currentCollectionOrder, label: currentCollectionOrder.replace(/,/g, ' → ') })
  }

  return (
    <div className="mx-auto max-w-[1440px] space-y-4">
      <header>
        <h1 className="t-h1 hidden lg:block">配置</h1>
        <p className="mt-1 text-[13px] text-muted">所有设置只保存在本地 config.yaml，修改后记得保存。</p>
      </header>
        {/* Actions bar：左侧页内配置检索 + 右侧状态与保存 */}
        <div className="sticky top-0 z-20 -mx-1 flex flex-wrap items-center justify-between gap-2 border-b border-card-border bg-background/95 px-1 py-2 backdrop-blur">
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
            <label className="relative block w-full max-w-xs">
              <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-muted" />
              <input
                type="search"
                value={sectionQuery}
                onChange={e => setSectionQuery(e.target.value)}
                placeholder="搜配置项：额度 / 浏览器 / 定时 / 黑名单…"
                aria-label="搜索配置项"
                className="h-8 w-full rounded-full border border-card-border bg-card pl-8 pr-7 text-xs text-foreground placeholder:text-muted-3 focus:border-primary/50 focus:outline-none"
              />
              {isFilteringSections && (
                <button
                  type="button"
                  aria-label="清空配置搜索"
                  onClick={() => setSectionQuery('')}
                  className="absolute right-2 top-2 text-muted hover:text-foreground"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </label>
            {isFilteringSections && (
              <span className="text-[11px] text-muted">
                匹配 {matchedSections.size} 个分组
              </span>
            )}
            {dirty && <span className="text-xs font-medium text-warning">有未保存的更改</span>}
            {message && (
              <span className={`truncate text-xs ${message.type === 'success' ? 'text-success' : 'text-danger'}`}>
                {message.text}
              </span>
            )}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <Button variant="ghost" size="sm" onClick={() => (dirty ? setConfirmResetOpen(true) : resetConfig())}><RotateCcw className="w-3 h-3 mr-1" />重置</Button>
            <Button size="sm" onClick={saveConfig} disabled={saving || !dirty}><Save className="w-3 h-3 mr-1" />{saving ? '保存中...' : '保存'}</Button>
          </div>
        </div>

        {/* 快捷分组定位条：一目了然全页 10 个设置分区，点击直达 */}
        <nav aria-label="配置分区目录" className="flex flex-wrap items-center gap-1.5 text-xs">
          <span className="mr-1 text-[11px] font-medium text-muted-3">快捷定位</span>
          {CONFIG_SECTIONS.map(sec => {
            const matched = matchedSections.has(sec.key)
            const active = Boolean(expandedSections[sec.key])
            return (
              <button
                key={sec.key}
                type="button"
                onClick={() => {
                  if (isFilteringSections) setSectionQuery('')
                  jumpToSection(sec.key)
                }}
                className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] transition-soft ${
                  !matched && isFilteringSections
                    ? 'border-card-border bg-card text-muted-3 opacity-45'
                    : sec.group === 'basic'
                      ? active
                        ? 'border-primary/40 bg-accent-soft/60 font-semibold text-primary'
                        : 'border-card-border bg-card font-medium text-foreground hover:border-primary/35'
                      : active
                        ? 'border-card-border bg-surface-hover font-semibold text-foreground'
                        : 'border-transparent bg-surface-hover/65 text-muted hover:border-card-border hover:text-foreground'
                }`}
              >
                {sec.label}
              </button>
            )
          })}
          <button
            type="button"
            onClick={() => (allExpanded ? collapseToBasic() : expandAllSections())}
            className="ml-auto text-[11px] font-medium text-muted transition-soft hover:text-primary"
          >
            {allExpanded ? '仅展开基础项' : '全部展开'}
          </button>
        </nav>

        {!isFilteringSections && (
        <Card className="p-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <div className="text-sm font-semibold">第一次使用只需要这三项</div>
              <p className="mt-1 text-xs text-muted">其余设置保持默认即可；需要时再到下方“高级设置”调整。</p>
            </div>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => window.dispatchEvent(new Event('openjob-open-onboarding'))}
            >
              <Compass className="w-3 h-3 mr-1" />
              打开设置向导
            </Button>
          </div>
          <div className="mt-3 grid gap-2 sm:grid-cols-3">
            {basicChecks.map(item => (
              <button
                key={item.key}
                type="button"
                onClick={() => jumpToSection(item.key)}
                className="rounded-xl border border-card-border bg-surface-hover/60 p-3 text-left transition-soft hover:border-primary/40"
              >
                <span className="flex items-center gap-2 text-xs font-semibold text-foreground">
                  {item.ok
                    ? <CheckCircle2 className="h-4 w-4 text-success" />
                    : <Circle className="h-4 w-4 text-muted-3" />}
                  {item.label}
                </span>
                <span className="mt-1 block text-[11px] leading-5 text-muted">{item.detail}</span>
                <span className="mt-1 block text-[11px] font-semibold text-primary">去设置 →</span>
              </button>
            ))}
          </div>
        </Card>
        )}

        {isFilteringSections && matchedSections.size === 0 && (
          <Card className="p-6 text-center">
            <p className="text-sm font-medium text-foreground">没有找到与「{sectionQuery.trim()}」相关的配置项</p>
            <p className="mt-1 text-xs text-muted">可以试试搜索：简历、城市、AI、浏览器、定时、额度、监测、黑名单</p>
            <Button variant="secondary" size="sm" className="mt-3" onClick={() => setSectionQuery('')}>清空搜索</Button>
          </Card>
        )}

        {hasVisibleBasic && (
        <div className="flex items-center justify-between pt-2">
          <h2 className="text-sm font-semibold text-foreground">基础设置</h2>
          <span className="text-[11px] text-muted">日常只需要改这些</span>
        </div>
        )}

        {/* Profile Section */}
        <SectionCard title="简历与个人信息" sectionKey="profile" expanded={expandedSections} toggle={toggleSection} visible={matchedSections.has('profile')} forceOpen={isFilteringSections}>
          <div className="space-y-4">
            {/* 品牌识别：与标题同行靠右，不再独占一行留空 */}
            {/* Resume upload */}
            <div>
              <label className="block text-xs text-foreground mb-2">简历文件</label>
              {resumeInfo ? (
                <div className="flex items-center gap-3 rounded-control border border-card-border bg-surface-hover p-3">
                  <span className="text-sm font-bold text-foreground">{resumeInfo.filename}</span>
                  <span className="text-xs text-muted">({(Number(resumeInfo.size || 0) / 1024).toFixed(1)} KB)</span>
                  <button type="button" onClick={() => setConfirmDeleteResume(true)} aria-label="删除该简历文件" title="删除该简历文件" className="ml-auto rounded-control p-1.5 text-danger transition-soft hover:bg-danger/10">
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              ) : (
                <label
                  onDragOver={event => { event.preventDefault(); setResumeDragging(true) }}
                  onDragLeave={() => setResumeDragging(false)}
                  onDrop={event => {
                    event.preventDefault()
                    setResumeDragging(false)
                    const file = event.dataTransfer.files?.[0]
                    if (file) void uploadResumeFile(file)
                  }}
                  className={`flex cursor-pointer flex-col items-center justify-center rounded-lg border-2 border-dashed p-6 transition-colors ${
                    resumeDragging ? 'border-primary bg-accent-soft/50' : 'border-card-border hover:border-primary/50 hover:bg-surface-hover'
                  }`}
                >
                  <Upload className="mb-2 h-6 w-6 text-muted" />
                  <span className="text-sm text-muted">拖拽或点击上传 (.md、.docx、.pdf)</span>
                  <input type="file" accept=".md,.docx,.pdf,application/pdf" onChange={handleResumeUpload} className="hidden" />
                </label>
              )}
              {resumeUploadError && (
                <p className="mt-2 rounded-lg bg-danger/10 px-3 py-2 text-xs text-danger">{resumeUploadError}</p>
              )}
            </div>
            <BaseResumes />
            <ResumeMaterials config={config} updateConfig={updateConfig} />
            <div className="grid grid-cols-2 gap-4">
              <Field label="最高学历">
                <Select value={config.profile?.education || ''} onChange={e => updateConfig('profile.education', e.target.value)}>
                  <option value="">未设置</option>
                  <option value="博士">博士</option>
                  <option value="硕士">硕士</option>
                  <option value="本科">本科</option>
                  <option value="大专">大专</option>
                  <option value="其他">其他</option>
                </Select>
              </Field>
              <Field label="求职招聘类型">
                <Select value={config.profile?.recruitment_type || ''} onChange={e => updateConfig('profile.recruitment_type', e.target.value)}>
                  <option value="">未设置</option>
                  <option value="campus">校招</option>
                  <option value="experienced">社招</option>
                  <option value="both">校招、社招均可</option>
                </Select>
              </Field>
            </div>
            <Field label="招呼语偏好">
              <textarea
                value={config.profile?.greeting_preference || ''}
                onChange={e => updateConfig('profile.greeting_preference', e.target.value)}
                placeholder="例如：语气简洁；不要主动询问薪资；不要提能否出差"
                rows={3}
                maxLength={500}
                className="w-full resize-y rounded-control border border-card-border bg-surface-hover px-3 py-2 text-sm text-foreground outline-none placeholder:text-muted focus:border-primary"
              />
              <p className="mt-1 text-xs text-muted">仅补充语气和内容偏好，不能覆盖真实简历与安全规则。</p>
            </Field>
            <NumberRangeField
              label="期望薪资范围（K）"
              minValue={config.profile?.salary_min ?? 0}
              maxValue={config.profile?.salary_max ?? 0}
              onMinChange={value => updateConfig('profile.salary_min', value)}
              onMaxChange={value => updateConfig('profile.salary_max', value)}
              min={0}
              max={200}
            />
            <Field label="排除关键词">
              <TagsInput value={config.profile?.deal_breakers || []} onChange={v => updateConfig('profile.deal_breakers', v)} placeholder="如：外包、996" />
            </Field>
            <Field label="JD 排除关键词">
              <TagsInput value={config.profile?.jd_deal_breakers || []} onChange={v => updateConfig('profile.jd_deal_breakers', v)} placeholder="如：需频繁出差、纯销售" />
              <p className="mt-1 text-xs text-muted">完整 JD 含这些词时会在 AI 评分前跳过。</p>
            </Field>
            <Field label="屏蔽公司">
              <TagsInput value={config.profile?.blocked_companies || []} onChange={v => updateConfig('profile.blocked_companies', v)} placeholder="输入公司名称或关键词" />
              <p className="mt-1 text-xs text-muted">公司名包含这些词时不采集，也不会进入 AI 评分。</p>
            </Field>
            <div className="flex items-center justify-between">
              <label className="text-xs text-foreground">接受实习/管培岗位</label>
              <Switch checked={config.profile?.allow_internship ?? false} onChange={v => updateConfig('profile.allow_internship', v)} />
            </div>
          </div>
        </SectionCard>

        {/* Search Section */}
        <SectionCard title="搜索范围" sectionKey="search" expanded={expandedSections} toggle={toggleSection} visible={matchedSections.has('search')} forceOpen={isFilteringSections}>
          <div className="space-y-4">
            <div className="overflow-x-auto rounded-2xl border border-card-border bg-surface-hover">
              <table className="w-full min-w-[620px] text-left text-xs">
                <caption className="px-3 pt-3 text-left text-sm font-semibold text-foreground">平台能力边界</caption>
                <thead className="text-muted">
                  <tr className="border-b border-card-border">
                    <th className="px-3 py-2 font-medium">平台</th><th className="px-3 py-2 font-medium">采集</th><th className="px-3 py-2 font-medium">AI 评分</th><th className="px-3 py-2 font-medium">招呼语</th><th className="px-3 py-2 font-medium">发送</th><th className="px-3 py-2 font-medium">回复监听</th>
                  </tr>
                </thead>
                <tbody className="text-foreground">
                  <tr className="border-b border-card-border"><td className="px-3 py-2 font-medium">BOSS 直聘</td><td className="px-3 py-2">支持</td><td className="px-3 py-2">支持</td><td className="px-3 py-2">支持</td><td className="px-3 py-2">人工确认后</td><td className="px-3 py-2">支持</td></tr>
                  <tr className="border-b border-card-border"><td className="px-3 py-2 font-medium">智联招聘</td><td className="px-3 py-2">支持</td><td className="px-3 py-2">支持</td><td className="px-3 py-2">生成文本</td><td className="px-3 py-2">不支持</td><td className="px-3 py-2">不支持</td></tr>
                  <tr><td className="px-3 py-2 font-medium">前程无忧</td><td className="px-3 py-2">支持</td><td className="px-3 py-2">支持</td><td className="px-3 py-2">生成文本</td><td className="px-3 py-2">不支持</td><td className="px-3 py-2">不支持</td></tr>
                </tbody>
              </table>
              <p className="border-t border-card-border px-3 py-2 text-xs leading-5 text-muted">智联和前程无忧会提供原平台链接；请在原平台完成投递后，再手动标记“已发送”。“多平台”不代表全平台一键投递。</p>
            </div>
            {(['boss', 'zhilian', '51job'] as PlatformId[]).map(platform => {
              const search = platformSearch(platform)
              const label = platform === 'boss' ? 'BOSS 直聘' : platform === 'zhilian' ? '智联招聘' : '前程无忧'
              const platformCityOptions = platform === 'zhilian' ? zhilianCityOptions : job51CityOptions
              const enabled = config.platforms?.[platform]?.enabled ?? platform === 'boss'
              const cities = Array.isArray(search.cities) && search.cities.length
                ? search.cities
                : platform === 'boss' ? (config.profile?.target_cities || []) : []
              return (
                <div key={platform} className={`rounded-2xl border p-4 ${enabled ? 'border-primary/30 bg-surface-hover' : 'border-card-border bg-card opacity-70'}`}>
                  <div className="flex items-center justify-between gap-3">
                    <label className="flex items-center gap-2 text-sm font-semibold text-foreground">
                      <input type="checkbox" checked={enabled} onChange={event => setPlatformEnabled(platform, event.target.checked)} className="h-4 w-4 accent-primary" />
                      {label}
                    </label>
                    <span className="text-xs text-muted">{enabled ? '已启用' : '未启用'}</span>
                  </div>
                  {enabled && <div className="mt-4 space-y-3">
                    <Field label="搜索关键词">
                      <TagsInput value={Array.isArray(search.keywords) ? search.keywords : []} onChange={value => updatePlatformSearch(platform, 'keywords', value)} placeholder="如：人力、产品运营" />
                    </Field>
                    <Field label="搜索城市">
                      {platform === 'boss' ? <CityMultiSelect
                        options={cityOptions}
                        value={cities}
                        onChange={value => updatePlatformCities(platform, value)}
                        onRefresh={handleCityRefresh}
                        refreshing={cityRefreshing}
                        message={cityMessage}
                      /> : <>
                        <TagsInput
                          value={cities}
                          onChange={value => updatePlatformCities(platform, value)}
                          placeholder={platform === '51job' ? '输入城市按回车添加，如：上海' : '输入城市按回车添加，如：深圳'}
                        />
                        <p className="mt-1 text-xs text-muted">{platform === 'zhilian' ? '智联' : '51job'}只使用已验证的城市编码；当前内置 {platformCityOptions.length} 个城市。</p>
                        {!!cities.length && <div className="mt-2 flex flex-wrap gap-1">{cities.map((city: string) => {
                          const matched = platformCityOptions.find(option => option.name.replace(/市$/, '') === city.replace(/市$/, ''))
                          return <span key={city} className={`rounded-full px-2 py-1 text-xs ${matched ? 'bg-success/10 text-success' : 'bg-warning/10 text-warning'}`}>{city} · {matched ? '已自动识别' : '暂未收录'}</span>
                        })}</div>}
                      </>}
                    </Field>
                    <div className="grid gap-3 md:grid-cols-2">
                      <Field label="最大页数">
                        <Input type="number" value={search.max_pages || (platform === 'boss' ? 3 : 1)} onChange={event => updatePlatformSearch(platform, 'max_pages', Number(event.target.value))} min={1} max={10} />
                      </Field>
                      <Field label="排序">
                        <Select value={search.sort || 'default'} onChange={event => updatePlatformSearch(platform, 'sort', event.target.value)}>
                          <option value="default">默认</option>
                          {platform !== '51job' && <option value="newest">最新</option>}
                        </Select>
                      </Field>
                    </div>
                    {platform === 'boss' && bossTheoreticalPages > 0 && (
                      <p className={`rounded-lg px-3 py-2 text-xs ${bossTheoreticalExceedsLimit ? 'bg-warning/10 font-bold text-warning' : 'bg-success/10 text-success'}`}>
                        理论最多 {bossTheoreticalPages} 页（{bossEstimateKeywords.length} 个关键词 × {bossEstimateCities.length} 个城市 × {bossEstimateMaxPages} 页）。
                        {bossTheoreticalExceedsLimit
                          ? ` 已超过每日 ${bossDailySearchLimit} 页上限，到达上限后会提示并停止 BOSS 当前轮。`
                          : ` 未超过每日 ${bossDailySearchLimit} 页上限。`}
                      </p>
                    )}
                  </div>}
                </div>
              )
            })}
            <div className="grid gap-3 md:grid-cols-2">
              <Field label="默认执行顺序">
                <Select value={currentCollectionOrder} onChange={event => setCollectionOrder(event.target.value)}>
                  {collectionOrderOptions.map(opt => (
                    <option key={opt.value} value={opt.value}>{opt.label}</option>
                  ))}
                </Select>
              </Field>
              <div className="flex items-center justify-between rounded-xl border border-card-border bg-surface-hover px-3 py-2 text-xs font-bold text-muted">
                采集后自动评分
                <Switch checked={config.collection?.auto_score_default ?? false} onChange={value => updateConfig('collection.auto_score_default', value)} />
              </div>
            </div>
          </div>
        </SectionCard>
        {/* AI Section */}
        <SectionCard title="AI 连接" sectionKey="ai" expanded={expandedSections} toggle={toggleSection} visible={matchedSections.has('ai')} forceOpen={isFilteringSections}>
          <div className="space-y-4">
            <Field label="提供商">
              <Select
                value={safeAiService}
                onChange={e => handleAiServiceChange(e.target.value as AiService)}
              >
                {Object.entries(AI_SERVICES).map(([value, preset]) => (
                  <option key={value} value={value}>{preset.label}</option>
                ))}
              </Select>
              <p className="mt-1 text-xs text-muted">
                OpenJob 会自动配置协议和服务地址；也可安全复用环境变量 {(AI_SERVICES[safeAiService] ?? AI_SERVICES.custom).keyEnv}，不会在前端显示其内容。
              </p>
            </Field>
            <Field label="模型名称">
              <Input value={config.ai?.model || ''} onChange={e => {
                updateConfig('ai.model', e.target.value)
                setAiTest({ testing: false })
              }} placeholder="填写服务商当前支持的模型 ID" />
            </Field>
            <Field label="API Key">
              <Input type="password" value={config.ai?.api_key || ''} onChange={e => {
                updateConfig('ai.api_key', e.target.value)
                setAiTest({ testing: false })
              }} placeholder={config.ai?.api_key_masked || '也可通过环境变量设置'} />
            </Field>
            <Field label="Base URL">
              <Input value={config.ai?.base_url || ''} onChange={e => {
                updateConfig('ai.base_url', e.target.value)
                setAiTest({ testing: false })
              }} placeholder="留空使用默认" />
            </Field>
            <div className="grid gap-4 md:grid-cols-2">
              <Field label="Thinking 模式">
                <Select
                  value={config.ai?.thinking || 'auto'}
                  onChange={e => updateConfig('ai.thinking', e.target.value)}
                >
                  <option value="auto">自动兼容（推荐）</option>
                  <option value="disabled">强制关闭</option>
                  <option value="enabled">强制开启</option>
                  <option value="off">不发送参数</option>
                </Select>
                <p className="mt-1 text-xs text-muted">自动模式优先获取纯文本；接口不支持 thinking 参数时会安全回退。</p>
              </Field>
              <Field label="Thinking 预算 Token">
                <Input
                  type="number"
                  value={config.ai?.thinking_budget || 2048}
                  onChange={e => updateConfig('ai.thinking_budget', Number(e.target.value))}
                  min={1024}
                  max={32768}
                  disabled={(config.ai?.thinking || 'auto') !== 'enabled'}
                />
              </Field>
            </div>
            <Field label="AI 请求超时 (秒)">
              <Input
                type="number"
                value={config.ai?.timeout_seconds || 180}
                onChange={e => updateConfig('ai.timeout_seconds', Number(e.target.value))}
                min={5}
                max={600}
              />
            </Field>
            <Field label="AI 评分并发数">
              <Select
                value={String(config.ai?.scoring_concurrency || 1)}
                onChange={e => updateConfig('ai.scoring_concurrency', Number(e.target.value))}
              >
                {[1, 2, 3].map(value => <option key={value} value={value}>{value}</option>)}
              </Select>
              <p className="mt-1 text-xs text-muted">默认 1；提高并发会增加 API 限流风险。</p>
            </Field>
            <div className="flex items-center justify-between rounded-lg border border-card-border bg-surface-hover p-3">
              <div>
                <label className="text-xs font-bold text-foreground">临界评分二次复核</label>
                <p className="mt-1 text-xs text-muted">默认关闭；开启后会增加 AI 调用次数。</p>
              </div>
              <Switch checked={config.ai?.scoring_second_review ?? false} onChange={v => updateConfig('ai.scoring_second_review', v)} />
            </div>
            <div className="rounded-2xl border border-card-border bg-surface-hover p-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <div className="text-sm font-semibold text-foreground">AI 连接检测</div>
                  <p className="mt-1 text-xs text-muted">不会消耗对话 Token；检测已保存的 Key、Base URL 和服务可用性。</p>
                </div>
                <Button variant="secondary" size="sm" onClick={handleAiTest} disabled={aiTest.testing}>
                  {aiTest.testing ? '检测中...' : '测试连接'}
                </Button>
              </div>
              {aiTest.message && (
                <p className={`mt-2 rounded-lg px-3 py-2 text-xs ${
                  aiTest.ok ? 'bg-success/10 text-success' : 'bg-danger/10 text-danger'
                }`}>
                  {aiTest.message}
                </p>
              )}
            </div>
          </div>
        </SectionCard>

        <SectionCard title="浏览器" sectionKey="browser" expanded={expandedSections} toggle={toggleSection} visible={matchedSections.has('browser')} forceOpen={isFilteringSections}>
          <div className="space-y-4">
            <div className="rounded-xl border border-primary/20 bg-accent-soft px-3 py-2.5 text-xs leading-5 text-primary">
              OpenJob 通过 Chrome DevTools Protocol 连接你已登录的专用浏览器。Chrome 和 Edge 任选其一；
              切换后请用对应浏览器重新打开工作台并登录招聘平台。
            </div>
            <Field label="允许连接的浏览器">
              <Select
                value={config.browser?.engine || 'auto'}
                onChange={event => updateConfig('browser.engine', event.target.value)}
              >
                <option value="auto">自动（Chrome 或 Edge，推荐）</option>
                <option value="chrome">仅 Google Chrome</option>
                <option value="edge">仅 Microsoft Edge</option>
              </Select>
              <p className="mt-1 text-xs text-muted">保存后立即生效；下次启动时用所选浏览器打开专用 Profile。</p>
            </Field>
            <div className="rounded-xl border border-card-border bg-surface-hover px-3 py-3 text-xs leading-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-semibold text-foreground">当前连接</div>
                <div className="flex flex-wrap items-center gap-2">
                  <Button variant="secondary" size="sm" onClick={() => void launchBrowser('chrome')} disabled={browserLaunching !== null}>
                    {browserLaunching === 'chrome' ? '启动中…' : '启动 Chrome'}
                  </Button>
                  <Button variant="secondary" size="sm" onClick={() => void launchBrowser('edge')} disabled={browserLaunching !== null}>
                    {browserLaunching === 'edge' ? '启动中…' : '启动 Edge'}
                  </Button>
                  <Button variant="secondary" size="sm" onClick={() => void refreshBrowserStatus()} disabled={browserChecking}>
                    <RefreshCw className={`mr-1.5 h-3.5 w-3.5 ${browserChecking ? 'animate-spin' : ''}`} />
                    {browserChecking ? '检测中' : '重新检测'}
                  </Button>
                </div>
              </div>
              <div className="mt-2">
                {browserStatus?.connected ? (
                  <div className={browserStatus.accepted ? 'text-success' : 'text-warning'}>
                    {browserStatus.accepted ? '已连接' : '已连接但不匹配设置'}：
                    {browserStatus.browser_name || browserStatus.browser_product || '未知浏览器'}
                    {browserStatus.browser_product ? `（${browserStatus.browser_product}）` : ''}
                  </div>
                ) : (
                  <div className="text-muted">尚未检测到浏览器调试端口。</div>
                )}
                {browserStatus?.connected && !browserStatus?.accepted && (
                  <p className="mt-1 text-warning">
                    当前设置只允许 {browserStatus.engine === 'edge' ? 'Microsoft Edge' : 'Google Chrome'}；
                    请切换设置，或改用对应浏览器启动。
                  </p>
                )}
                {!browserStatus?.connected && (
                  <p className="mt-1 text-muted">
                    Windows 可运行：scripts\windows\start_openjob.ps1 -Browser Auto|Chrome|Edge
                  </p>
                )}
                {browserMessage && <p className="mt-1 text-danger">{browserMessage}</p>}
              </div>
            </div>
          </div>
        </SectionCard>

        {hasVisibleAdvanced && (
        <div className="flex items-center justify-between pt-4">
          <h2 className="text-sm font-semibold text-foreground">高级设置</h2>
          <span className="text-[11px] text-muted">保持默认即可；会影响采集与发送节奏</span>
        </div>
        )}

        <SectionCard title="定时采集（可选）" sectionKey="collection_schedule" expanded={expandedSections} toggle={toggleSection} visible={matchedSections.has('collection_schedule')} forceOpen={isFilteringSections}>
          <div className="space-y-4">
            <div className="rounded-xl border border-primary/20 bg-accent-soft px-3 py-2.5 text-xs leading-5 text-primary">
              本功能只采集 + AI 评分，且仅在 OpenJob 工作台正在运行时按时执行。不会自动发送招呼语、简历、跟进或 HR 回复；错过时段、浏览器未连接或风控锁生效时只记录跳过，不补跑。
            </div>
            <div className="flex items-center justify-between rounded-xl border border-card-border bg-surface-hover px-3 py-2.5">
              <div>
                <div className="text-xs font-bold text-foreground">启用工作台内定时采集</div>
                <div className="mt-0.5 text-[11px] text-muted">关闭后不会创建任何计划任务。</div>
              </div>
              <Switch checked={config.collection_schedule?.enabled ?? false} onChange={value => updateConfig('collection_schedule.enabled', value)} />
            </div>
            <Field label="每日执行时间">
              <TagsInput
                value={Array.isArray(config.collection_schedule?.times) ? config.collection_schedule.times : []}
                onChange={value => updateConfig('collection_schedule.times', value)}
                placeholder="输入 09:30 后按回车添加"
              />
              <p className="mt-1 text-xs text-muted">使用 24 小时制 HH:MM；同一时间点每天最多执行一次。</p>
            </Field>
            <div className="grid gap-3 md:grid-cols-2">
              <div className="flex items-center justify-between rounded-xl border border-card-border bg-surface-hover px-3 py-2.5 text-xs font-bold text-muted">
                仅工作日运行
                <Switch checked={config.collection_schedule?.weekdays_only ?? true} onChange={value => updateConfig('collection_schedule.weekdays_only', value)} />
              </div>
              <div className="flex items-center justify-between rounded-xl border border-card-border bg-surface-hover px-3 py-2.5 text-xs font-bold text-muted">
                今日暂停
                <Switch
                  checked={config.collection_schedule?.pause_today_date === todayLocal}
                  onChange={value => updateConfig('collection_schedule.pause_today_date', value ? todayLocal : '')}
                />
              </div>
            </div>
            <Field label="每轮每平台最大搜索页数">
              <Input
                type="number"
                min={1}
                max={10}
                value={config.collection_schedule?.max_pages ?? 1}
                onChange={event => updateConfig('collection_schedule.max_pages', Number(event.target.value))}
              />
              <p className="mt-1 text-xs text-muted">只作用于计划任务，不会改动你手动采集时的页数设置。</p>
            </Field>
            <div>
              <div className="text-xs font-semibold text-foreground">计划采集平台</div>
              <div className="mt-2 grid gap-2 sm:grid-cols-3">
                {SCHEDULE_PLATFORMS.map(platform => {
                  const selected = (config.collection_schedule?.platforms || ['boss']).includes(platform.id)
                  return (
                    <label key={platform.id} className={`flex cursor-pointer items-center gap-2 rounded-xl border px-3 py-2.5 text-xs font-semibold transition-soft ${selected ? 'border-primary/30 bg-accent-soft text-primary' : 'border-card-border bg-card text-muted'}`}>
                      <input type="checkbox" checked={selected} onChange={event => setScheduledPlatform(platform.id, event.target.checked)} className="h-3.5 w-3.5 accent-primary" />
                      {platform.label}
                    </label>
                  )
                })}
              </div>
              <p className="mt-2 text-xs leading-5 text-muted">平台仍需在“搜索设置”中填写关键词与城市；智联和前程无忧只采集、评分和生成文字，不会自动发送或监听。</p>
            </div>
          </div>
        </SectionCard>

        {/* Scoring Section */}
        <SectionCard title="评分阈值" sectionKey="scoring" expanded={expandedSections} toggle={toggleSection} visible={matchedSections.has('scoring')} forceOpen={isFilteringSections}>
          <div className="space-y-4">
            <Field label={`通过阈值: ${config.scoring?.threshold ?? 60}`}>
              <Slider value={config.scoring?.threshold ?? 60} onChange={v => updateConfig('scoring.threshold', v)} min={0} max={100} />
            </Field>
            <Field label="每轮最大候选数">
              <Input type="number" value={config.scoring?.max_candidates ?? 20} onChange={e => updateConfig('scoring.max_candidates', Number(e.target.value))} min={1} max={100} />
            </Field>
          </div>
        </SectionCard>


        {/* Anti-monitoring Section */}
        <SectionCard title="节奏与安全（高级）" sectionKey="collection" expanded={expandedSections} toggle={toggleSection} visible={matchedSections.has('collection')} forceOpen={isFilteringSections}>
          <div className="space-y-4">
            <div className="grid gap-4 md:grid-cols-2">
              <Field label="BOSS 单日搜索页上限">
                <Input type="number" value={config.collection?.daily_search_page_limit ?? 60} onChange={e => updateConfig('collection.daily_search_page_limit', Number(e.target.value))} min={1} max={200} />
                {bossTheoreticalPages > 0 && (
                  <p className={`mt-1 text-xs ${bossTheoreticalExceedsLimit ? 'font-bold text-warning' : 'text-muted'}`}>
                    当前搜索组合理论最多 {bossTheoreticalPages} 页；{bossTheoreticalExceedsLimit ? `超过本上限 ${bossDailySearchLimit} 页，会在设置处和执行时提示。` : '未超过本上限。'}
                  </p>
                )}
              </Field>
              <Field label="BOSS 单日详情页尝试上限">
                <Input type="number" value={config.collection?.daily_detail_page_limit ?? 150} onChange={e => updateConfig('collection.daily_detail_page_limit', Number(e.target.value))} min={1} max={500} />
              </Field>
              <Field label="BOSS 连续页面失败停止阈值">
                <Input type="number" value={config.collection?.max_consecutive_page_failures ?? 3} onChange={e => updateConfig('collection.max_consecutive_page_failures', Number(e.target.value))} min={1} max={10} />
              </Field>
              <NumberRangeField
                label="BOSS 风险暂停范围（分钟）"
                minValue={config.collection?.risk_pause_min_minutes ?? 5}
                maxValue={config.collection?.risk_pause_max_minutes ?? 10}
                onMinChange={value => updateConfig('collection.risk_pause_min_minutes', value)}
                onMaxChange={value => updateConfig('collection.risk_pause_max_minutes', value)}
                min={1}
                max={60}
              />
              <Field label="BOSS 操作间隔倍率">
                <Input type="number" value={config.collection?.collection_delay_multiplier ?? 1.5} onChange={e => updateConfig('collection.collection_delay_multiplier', Number(e.target.value))} min={1} max={5} step={0.1} />
                <p className="mt-1 text-xs text-muted">同时作用于 BOSS 采集和监测的页面操作与每轮等待；数值越大，间隔越长。</p>
              </Field>
              <NumberRangeField
                label="BOSS 采集后投递冷却范围（分钟）"
                minValue={config.collection?.delivery_cooldown_min_minutes ?? 5}
                maxValue={config.collection?.delivery_cooldown_max_minutes ?? 15}
                onMinChange={value => updateConfig('collection.delivery_cooldown_min_minutes', value)}
                onMaxChange={value => updateConfig('collection.delivery_cooldown_max_minutes', value)}
                min={0}
                max={240}
              />
            </div>
            <p className="text-xs text-muted">完成 BOSS 采集后，每次会在设定区间内随机等待一次再投递；默认为 5–15 分钟，单独采集不受影响。</p>
            <Field label="BOSS 单日页面访问总上限">
              <Input type="number" value={config.safety?.daily_platform_page_limit ?? 500} onChange={e => updateConfig('safety.daily_platform_page_limit', Number(e.target.value))} min={1} max={2000} />
              <p className="mt-1 text-xs text-muted">只合计 BOSS 采集、自动投递和监测打开的页面；智联和 51job 不占用。</p>
            </Field>
            <div className="grid gap-4 md:grid-cols-2">
              <Field label="每日发送上限">
                <Input type="number" value={config.throttle?.daily_limit || 30} onChange={e => updateConfig('throttle.daily_limit', Number(e.target.value))} />
              </Field>
              <NumberRangeField
                label="发送间隔范围（秒）"
                minValue={config.throttle?.interval_min ?? 60}
                maxValue={config.throttle?.interval_max ?? 180}
                onMinChange={value => updateConfig('throttle.interval_min', value)}
                onMaxChange={value => updateConfig('throttle.interval_max', value)}
                min={10}
                max={600}
              />
            </div>
            <div className="grid items-end gap-4 md:grid-cols-2">
              <div className="flex h-9 items-center justify-between rounded-control border border-card-border bg-surface-hover px-3">
                <label className="text-xs text-foreground">发送前模拟浏览</label>
                <Switch checked={config.throttle?.browse_before_greet ?? true} onChange={v => updateConfig('throttle.browse_before_greet', v)} />
              </div>
              <NumberRangeField
                label="模拟浏览时长范围（秒）"
                minValue={config.throttle?.browse_duration_min ?? 15}
                maxValue={config.throttle?.browse_duration_max ?? 30}
                onMinChange={value => updateConfig('throttle.browse_duration_min', value)}
                onMaxChange={value => updateConfig('throttle.browse_duration_max', value)}
                min={5}
                max={120}
                disabled={!(config.throttle?.browse_before_greet ?? true)}
              />
            </div>
            <div className="grid gap-4 md:grid-cols-2">
              <Field label="发送时间窗口">
                <TagsInput value={config.throttle?.send_windows || ['09:00-16:00']} onChange={v => updateConfig('throttle.send_windows', v)} placeholder="HH:MM-HH:MM" />
                <p className="mt-1 text-xs text-muted">当天最后一个窗口结束时自动停止。</p>
              </Field>
              <Field label="随机休息概率">
                <Input type="number" value={config.throttle?.day_off_probability ?? 0.05} onChange={e => updateConfig('throttle.day_off_probability', Number(e.target.value))} step={0.01} min={0} max={1} />
              </Field>
            </div>
          </div>
        </SectionCard>

        {/* Monitor Section */}
        <SectionCard title="回复监测（高级）" sectionKey="monitor" expanded={expandedSections} toggle={toggleSection} visible={matchedSections.has('monitor')} forceOpen={isFilteringSections}>
          <div className="space-y-4">
            <Field label="检查间隔 (分钟)">
              <Input type="number" value={config.monitor?.interval || 30} onChange={e => updateConfig('monitor.interval', Number(e.target.value))} min={1} max={120} />
            </Field>
            <Field label="全流程首次监测冷却 (分钟)">
              <Input type="number" value={config.monitor?.initial_cooldown_minutes ?? 10} onChange={e => updateConfig('monitor.initial_cooldown_minutes', Number(e.target.value))} min={0} max={120} />
              <p className="mt-1 text-xs text-muted">仅运行全流程发送结束后生效；单独监测立即检查，停止任务可取消等待。</p>
            </Field>
            <Field label="聊天页 URL">
              <Input value={config.monitor?.chat_url || ''} onChange={e => updateConfig('monitor.chat_url', e.target.value)} />
            </Field>
            <Field label="每轮最多处理对话数">
              <Input type="number" value={config.monitor?.max_conversations_per_cycle ?? 5} onChange={e => updateConfig('monitor.max_conversations_per_cycle', Number(e.target.value))} min={1} max={20} />
            </Field>
            <Field label="连续页面失败停止阈值">
              <Input type="number" value={config.monitor?.max_consecutive_page_failures ?? 3} onChange={e => updateConfig('monitor.max_consecutive_page_failures', Number(e.target.value))} min={1} max={10} />
            </Field>
            <Field label="每轮最多发简历数">
              <Input type="number" value={config.monitor?.max_resume_sends_per_cycle || 5} onChange={e => updateConfig('monitor.max_resume_sends_per_cycle', Number(e.target.value))} min={1} />
            </Field>
            <div className="flex items-center justify-between rounded-2xl border border-card-border bg-surface-hover p-4">
              <div>
                <label className="text-sm font-semibold text-foreground">检测到 HR 问题时自动回复</label>
                <p className="mt-1 text-xs text-muted">默认关闭。关闭时只生成回复建议，需要你在“监测执行”中确认后发送。</p>
              </div>
              <Switch checked={config.monitor?.auto_reply_hr_questions ?? false} onChange={v => updateConfig('monitor.auto_reply_hr_questions', v)} />
            </div>
          </div>
        </SectionCard>

        {/* Follow-up Section */}
        <SectionCard title="自动跟进（可选）" sectionKey="follow_up" expanded={expandedSections} toggle={toggleSection} visible={matchedSections.has('follow_up')} forceOpen={isFilteringSections}>
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <label className="text-xs text-foreground">启用自动跟进</label>
              <Switch checked={config.follow_up?.enabled ?? false} onChange={v => updateConfig('follow_up.enabled', v)} />
            </div>
            <Field label="跟进间隔 (小时)">
              <Input type="number" value={config.follow_up?.interval_hours || 48} onChange={e => updateConfig('follow_up.interval_hours', Number(e.target.value))} min={12} max={168} />
            </Field>
            <div className="flex items-center justify-between">
              <label className="text-xs text-foreground">跳过周末节假日</label>
              <Switch checked={config.follow_up?.skip_weekends ?? true} onChange={v => updateConfig('follow_up.skip_weekends', v)} />
            </div>
          </div>
        </SectionCard>

        {/* Dedup Section */}
        <SectionCard title="去重与历史" sectionKey="dedup" expanded={expandedSections} toggle={toggleSection} visible={matchedSections.has('dedup')} forceOpen={isFilteringSections}>
          <div className="space-y-4">
            <Field label="历史记录文件路径">
              <Input value={config.dedup?.history_file || ''} onChange={e => updateConfig('dedup.history_file', e.target.value)} />
            </Field>
          </div>
        </SectionCard>

        {/* Appearance & Splash Section */}
        <SectionCard title="外观与开机画面" sectionKey="appearance" expanded={expandedSections} toggle={toggleSection} visible={matchedSections.has('appearance')} forceOpen={isFilteringSections}>
          <SplashPrefsPanel />
        </SectionCard>

        <ConfirmDialog
          open={confirmDeleteResume}
          onClose={() => setConfirmDeleteResume(false)}
          onConfirm={() => void handleResumeDelete()}
          title="删除当前简历文件？"
          description="删除后默认简历底稿将被清空，已生成保存的定制简历版本不受影响。"
          confirmLabel="确认删除"
          variant="danger"
        />

        <ConfirmDialog
          open={confirmResetOpen}
          onClose={() => setConfirmResetOpen(false)}
          onConfirm={() => { setConfirmResetOpen(false); resetConfig() }}
          title="放弃未保存的更改？"
          description="将重新从本地 config.yaml 加载配置，当前页面上尚未保存的修改会丢失。"
          confirmLabel="放弃并重置"
          variant="danger"
        />

        <ConfirmDialog
          open={pendingAiService !== null}
          onClose={() => setPendingAiService(null)}
          onConfirm={() => {
            if (pendingAiService) applyAiServiceChange(pendingAiService)
            setPendingAiService(null)
          }}
          title="切换 AI 服务商？"
          description="切换 AI 服务商会清除当前保存的 AI 凭证，你需要为新服务商重新填写 API Key 并保存。"
          confirmLabel="确认切换"
          variant="danger"
        />
    </div>
  )
}

// Helper components
function SectionCard({ title, sectionKey, expanded, toggle, visible = true, forceOpen = false, children }: {
  title: React.ReactNode; sectionKey: ConfigSectionKey; expanded: Record<string, boolean>; toggle: (k: string) => void; visible?: boolean; forceOpen?: boolean; children: React.ReactNode
}) {
  if (!visible) return null
  const isExpanded = forceOpen || (expanded[sectionKey] ?? false)
  return (
    <Card id={`section-${sectionKey}`} className="scroll-mt-24">
      <button
        type="button"
        aria-expanded={isExpanded}
        className="w-full flex items-center justify-between p-4 transition-colors hover:bg-surface-hover"
        onClick={() => toggle(sectionKey)}
      >
        <span className="text-sm font-semibold text-foreground">{title}</span>
        {isExpanded ? <ChevronDown className="w-4 h-4 text-foreground" /> : <ChevronRight className="w-4 h-4 text-foreground" />}
      </button>
      {isExpanded && <div className="px-4 pb-4">{children}</div>}
    </Card>
  )
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <label className="block text-xs text-foreground mb-1.5">{label}</label>
      {children}
    </div>
  )
}

function NumberRangeField({
  label,
  minValue,
  maxValue,
  onMinChange,
  onMaxChange,
  min,
  max,
  step,
  disabled = false,
}: {
  label: string
  minValue: number
  maxValue: number
  onMinChange: (value: number) => void
  onMaxChange: (value: number) => void
  min?: number
  max?: number
  step?: number
  disabled?: boolean
}) {
  const inputClassName = 'h-9 min-w-0 flex-1 bg-transparent px-2 text-center text-sm text-foreground outline-none disabled:cursor-not-allowed disabled:text-muted'

  return (
    <Field label={label}>
      <div className="flex h-9 items-center overflow-hidden rounded-control border border-card-border bg-card focus-within:border-primary focus-within:ring-2 focus-within:ring-primary/30">
        <span className="shrink-0 pl-3 text-[11px] text-muted">最少</span>
        <input
          aria-label={`${label}最少`}
          className={inputClassName}
          type="number"
          value={minValue}
          onChange={event => onMinChange(Number(event.target.value))}
          min={min}
          max={max}
          step={step}
          disabled={disabled}
        />
        <span className="flex h-full shrink-0 items-center border-x border-card-border bg-surface-hover px-3 text-xs font-bold text-muted">至</span>
        <span className="shrink-0 pl-3 text-[11px] text-muted">最多</span>
        <input
          aria-label={`${label}最多`}
          className={inputClassName}
          type="number"
          value={maxValue}
          onChange={event => onMaxChange(Number(event.target.value))}
          min={min}
          max={max}
          step={step}
          disabled={disabled}
        />
      </div>
    </Field>
  )
}
