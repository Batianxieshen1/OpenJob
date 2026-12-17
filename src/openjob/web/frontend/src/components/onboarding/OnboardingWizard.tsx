import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import type { ChangeEvent } from 'react'
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Bot,
  Check,
  CheckCircle2,
  Chrome,
  Circle,
  Clipboard,
  ClipboardCheck,
  FileText,
  Globe,
  Loader2,
  RefreshCw,
  Rocket,
  Search,
  ShieldCheck,
  Upload,
  X,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { TagsInput } from '@/components/ui/tags-input'
import { Notice } from '@/components/ui/Notice'
import { BrandLogo } from '@/components/brand/Brand'
import { cn } from '@/lib/utils'

type StepKey = 'welcome' | 'ai' | 'browser' | 'resume' | 'search' | 'done'
type CheckStatus = 'idle' | 'loading' | 'ok' | 'fail'

interface CheckState {
  status: CheckStatus
  message?: string
}

interface CityOption {
  name: string
  code: string
}

const STEPS: Array<{ key: StepKey; title: string; hint: string }> = [
  { key: 'welcome', title: '欢迎', hint: '先了解边界' },
  { key: 'ai', title: '连接 AI', hint: '评分与改写' },
  { key: 'browser', title: '连接浏览器', hint: 'Chrome / Edge' },
  { key: 'resume', title: '上传简历', hint: '一页底稿' },
  { key: 'search', title: '搜索范围', hint: '关键词与城市' },
  { key: 'done', title: '开始使用', hint: '第一次采集' },
]

const AI_SERVICES = {
  deepseek: {
    label: 'DeepSeek（推荐）',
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
  anthropic: {
    label: 'Claude / Anthropic',
    provider: 'anthropic',
    baseUrl: '',
    defaultModel: 'claude-sonnet-4-6',
    keyEnv: 'ANTHROPIC_API_KEY',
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

const BROWSER_COMMAND = 'chrome --remote-debugging-port=9222'

async function fetchJson(url: string, init?: RequestInit): Promise<any> {
  const res = await fetch(url, { cache: 'no-store', ...init })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    throw new Error(data?.error || data?.message || `请求失败（${res.status}）`)
  }
  return data
}

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    try {
      const area = document.createElement('textarea')
      area.value = text
      area.style.position = 'fixed'
      area.style.opacity = '0'
      document.body.appendChild(area)
      area.select()
      document.execCommand('copy')
      document.body.removeChild(area)
      return true
    } catch {
      return false
    }
  }
}

function StepIcon({ status }: { status: CheckStatus }) {
  if (status === 'loading') return <Loader2 className="h-4 w-4 animate-spin text-primary" />
  if (status === 'ok') return <CheckCircle2 className="h-4 w-4 text-success" />
  if (status === 'fail') return <AlertTriangle className="h-4 w-4 text-danger" />
  return <Circle className="h-4 w-4 text-muted-3" />
}

function CheckLine({
  label,
  state,
  action,
}: {
  label: string
  state: CheckState
  action?: React.ReactNode
}) {
  return (
    <div className="flex items-start gap-2.5 rounded-xl border border-card-border bg-card px-3 py-2.5">
      <span className="mt-0.5 shrink-0"><StepIcon status={state.status} /></span>
      <div className="min-w-0 flex-1">
        <div className="text-sm font-semibold text-foreground">{label}</div>
        {state.message && (
          <p className={cn('mt-0.5 text-xs leading-5', state.status === 'fail' ? 'text-danger' : 'text-muted')}>
            {state.message}
          </p>
        )}
      </div>
      {action}
    </div>
  )
}

export function OnboardingWizard({
  open,
  onClose,
}: {
  open: boolean
  onClose: (completed: boolean) => void
}) {
  const navigate = useNavigate()
  const [step, setStep] = useState(0)
  const [config, setConfig] = useState<any>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')

  const [riskAccepted, setRiskAccepted] = useState(false)

  const [aiService, setAiService] = useState<AiService>('deepseek')
  const [aiModel, setAiModel] = useState('deepseek-chat')
  const [aiKey, setAiKey] = useState('')
  const [aiBaseUrl, setAiBaseUrl] = useState('')
  const [showAdvancedAi, setShowAdvancedAi] = useState(false)
  const [aiCheck, setAiCheck] = useState<CheckState>({ status: 'idle' })

  const [browserCheck, setBrowserCheck] = useState<CheckState>({ status: 'idle' })
  const [launching, setLaunching] = useState<'chrome' | 'edge' | null>(null)
  const [copied, setCopied] = useState(false)

  const [resume, setResume] = useState<any>(null)
  const [resumeUploading, setResumeUploading] = useState(false)
  const [resumeError, setResumeError] = useState('')

  const [keywords, setKeywords] = useState<string[]>([])
  const [cities, setCities] = useState<string[]>([])
  const [cityOptions, setCityOptions] = useState<CityOption[]>([])
  const [recruitmentType, setRecruitmentType] = useState('both')
  const [salaryMin, setSalaryMin] = useState(0)
  const [searchError, setSearchError] = useState('')

  const [busy, setBusy] = useState(false)
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!open) return
    let alive = true
    setLoading(true)
    setLoadError('')
    setError('')
    setStep(0)
    setRiskAccepted(false)
    setAiKey('')
    setAiCheck({ status: 'idle' })
    setBrowserCheck({ status: 'idle' })
    setResumeError('')
    setSearchError('')

    Promise.all([
      fetchJson('/api/config'),
      fetchJson('/api/resume').catch(() => null),
      fetchJson('/api/cities').catch(() => ({ cities: [] })),
    ])
      .then(([cfg, resumeInfo, cityData]) => {
        if (!alive) return
        setConfig(cfg)
        setResume(resumeInfo)
        const ai = cfg?.ai || {}
        const service = (ai.service || 'deepseek') as AiService
        setAiService(service in AI_SERVICES ? service : 'deepseek')
        setAiModel(ai.model || AI_SERVICES[service in AI_SERVICES ? service : 'deepseek'].defaultModel)
        setAiBaseUrl(ai.base_url || '')
        setKeywords(Array.isArray(cfg?.search?.keywords) ? cfg.search.keywords : [])
        const configuredCities = Array.isArray(cfg?.search?.cities) && cfg.search.cities.length
          ? cfg.search.cities
          : (Array.isArray(cfg?.profile?.target_cities) ? cfg.profile.target_cities : [])
        setCities(configuredCities)
        setRecruitmentType(cfg?.profile?.recruitment_type || 'both')
        setSalaryMin(Number(cfg?.profile?.salary_min) || 0)
        setCityOptions(Array.isArray(cityData?.cities) ? cityData.cities : [])
      })
      .catch((err) => {
        if (alive) setLoadError(err instanceof Error ? err.message : '配置加载失败')
      })
      .finally(() => {
        if (alive) setLoading(false)
      })

    return () => {
      alive = false
    }
  }, [open])

  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !starting && !busy) onClose(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose, starting, busy])

  const current = STEPS[step]

  const hasSavedKey = Boolean(config?.ai?.api_key_masked || config?.ai?.api_key || config?.ai?.auth_token_masked)
  const resumeReady = Boolean(resume?.filename)
  const searchReady = keywords.length > 0 && cities.length > 0

  const readiness = useMemo(() => {
    const aiState: CheckState = aiCheck.status === 'ok'
      ? { status: 'ok', message: '已连接' }
      : aiCheck.status === 'fail'
        ? { status: 'fail', message: aiCheck.message || '连接失败' }
        : hasSavedKey
          ? { status: 'idle', message: '已保存 Key，建议重新检测' }
          : { status: 'idle', message: '未配置' }
    const browserState: CheckState = browserCheck.status === 'ok'
      ? { status: 'ok', message: '已连接' }
      : browserCheck.status === 'fail'
        ? { status: 'fail', message: browserCheck.message || '连接失败' }
        : { status: 'idle', message: '未检测' }
    const resumeState: CheckState = resumeReady
      ? { status: 'ok', message: resume?.filename || '已上传' }
      : { status: 'idle', message: '未上传（可跳过）' }
    const searchState: CheckState = searchReady
      ? { status: 'ok', message: `${keywords.length} 个关键词 · ${cities.length} 个城市` }
      : { status: 'idle', message: '未填写' }
    return [
      { key: 'ai', label: 'AI 连接', ok: aiState.status === 'ok', state: aiState, step: 1 },
      { key: 'browser', label: '浏览器连接', ok: browserState.status === 'ok', state: browserState, step: 2 },
      { key: 'resume', label: '简历底稿', ok: resumeReady, state: resumeState, step: 3 },
      { key: 'search', label: '搜索范围', ok: searchReady, state: searchState, step: 4 },
    ]
  }, [aiCheck, browserCheck, resumeReady, resume, searchReady, hasSavedKey, keywords.length, cities.length])

  const saveConfig = async (mutator: (cfg: any) => any) => {
    const latest = await fetchJson('/api/config')
    const draft = mutator(JSON.parse(JSON.stringify(latest)))
    const res = await fetch('/api/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(draft),
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok || !data.success) {
      throw new Error(data?.error || '配置保存失败')
    }
    const refreshed = await fetchJson('/api/config')
    setConfig(refreshed)
    window.dispatchEvent(new Event('openjob-config-saved'))
    return refreshed
  }

  const handleAiServiceChange = (service: AiService) => {
    const preset = AI_SERVICES[service]
    setAiService(service)
    setAiModel(preset.defaultModel)
    setAiBaseUrl(preset.baseUrl)
    setAiKey('')
    setAiCheck({ status: 'idle' })
  }

  const handleSaveAndTestAi = async () => {
    if (!aiModel.trim()) {
      setAiCheck({ status: 'fail', message: '请先填写模型名称。' })
      return
    }
    setBusy(true)
    setAiCheck({ status: 'loading', message: '正在保存并检测…' })
    try {
      const preset = AI_SERVICES[aiService]
      await saveConfig((cfg) => ({
        ...cfg,
        ai: {
          ...cfg.ai,
          service: aiService,
          provider: preset.provider,
          model: aiModel.trim(),
          base_url: aiBaseUrl.trim(),
          ...(aiKey.trim() ? { api_key: aiKey.trim() } : {}),
        },
      }))
      const data = await fetchJson('/api/diagnostics/ai')
      const check = Array.isArray(data?.checks) ? data.checks[0] : null
      if (data?.ok) {
        setAiCheck({
          status: 'ok',
          message: check ? `${check.message || 'AI 连接正常'}${check.detail ? `：${check.detail}` : ''}` : 'AI 连接正常。',
        })
      } else {
        setAiCheck({
          status: 'fail',
          message: data?.messages?.[0] || check?.detail || 'AI 连接失败，请检查 Key、模型和服务地址。',
        })
      }
    } catch (err) {
      setAiCheck({ status: 'fail', message: err instanceof Error ? err.message : 'AI 检测失败' })
    } finally {
      setBusy(false)
    }
  }

  const handleCheckBrowser = async () => {
    setBrowserCheck({ status: 'loading', message: '正在检测浏览器连接…' })
    try {
      const data = await fetchJson('/api/workbench/preflight', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: 'monitor' }),
      })
      const checks = Array.isArray(data?.checks) ? data.checks : []
      const relevant = checks.filter((item: any) =>
        ['browser_runtime', 'chrome_connection', 'chrome_product'].includes(String(item.id)),
      )
      const failed = relevant.find((item: any) => item.status === 'error')
      if (data?.ok && !failed) {
        const chrome = relevant.find((item: any) => item.id === 'chrome_connection')
        setBrowserCheck({ status: 'ok', message: chrome?.message || '浏览器连接正常。' })
      } else {
        setBrowserCheck({
          status: 'fail',
          message: failed
            ? `${failed.message}${failed.detail ? `：${failed.detail}` : ''}`
            : (data?.messages?.[0] || '没有检测到已开启远程调试的 Chrome / Edge。'),
        })
      }
    } catch (err) {
      setBrowserCheck({ status: 'fail', message: err instanceof Error ? err.message : '浏览器检测失败' })
    }
  }

  const handleLaunchBrowser = async (engine: 'chrome' | 'edge') => {
    setLaunching(engine)
    setBrowserCheck({ status: 'loading', message: `正在启动 ${engine === 'edge' ? 'Edge' : 'Chrome'}…` })
    try {
      const data = await fetch('/api/browser/launch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ engine }),
      }).then(async (response) => {
        const payload = await response.json().catch(() => ({}))
        if (!response.ok) throw new Error(payload?.error || '启动浏览器失败')
        return payload
      })
      if (!data.ok) throw new Error(data.error || '启动浏览器失败')
      const name = data.browser || (engine === 'edge' ? 'Edge' : 'Chrome')
      setBrowserCheck({
        status: 'loading',
        message: data.already_running
          ? `检测到 ${name} 已开启调试端口，正在检测…`
          : `${name} 已启动，等待调试端口就绪…`,
      })
      await new Promise((resolve) => window.setTimeout(resolve, data.already_running ? 800 : 2500))
      await handleCheckBrowser()
    } catch (err) {
      setBrowserCheck({ status: 'fail', message: err instanceof Error ? err.message : '启动浏览器失败' })
    } finally {
      setLaunching(null)
    }
  }

  const handleCopyCommand = async () => {
    const ok = await copyText(BROWSER_COMMAND)
    setCopied(ok)
    window.setTimeout(() => setCopied(false), 1800)
  }

  const handleResumeUpload = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    setResumeUploading(true)
    setResumeError('')
    try {
      const form = new FormData()
      form.append('file', file)
      const res = await fetch('/api/resume/upload', { method: 'POST', body: form })
      const data = await res.json().catch(() => ({}))
      if (!res.ok || !data.success) {
        throw new Error(data?.error || '简历上传失败')
      }
      setResume({ filename: data.filename, size: data.size, path: data.path })
      await saveConfig((cfg) => ({
        ...cfg,
        profile: { ...cfg.profile, resume_path: data.path },
      }))
    } catch (err) {
      setResumeError(err instanceof Error ? err.message : '简历上传失败')
    } finally {
      setResumeUploading(false)
    }
  }

  const saveSearchConfig = async () => {
    await saveConfig((cfg) => {
      const cityCodes = cfg?.search?.city_codes || {}
      return {
        ...cfg,
        search: { ...cfg.search, keywords, cities, city_codes: cityCodes },
        profile: {
          ...cfg.profile,
          target_cities: cities,
          recruitment_type: recruitmentType,
          salary_min: Number(salaryMin) || 0,
        },
        platforms: {
          ...cfg.platforms,
          boss: {
            ...cfg.platforms?.boss,
            search: {
              ...cfg.platforms?.boss?.search,
              keywords,
              cities,
              city_codes: cityCodes,
            },
          },
        },
      }
    })
  }

  const markComplete = async () => {
    try {
      localStorage.setItem('openjob-onboarding-completed', '1')
      localStorage.removeItem('openjob-onboarding-dismissed')
    } catch {
      /* localStorage 不可用时忽略 */
    }
    await saveConfig((cfg) => ({
      ...cfg,
      ui: {
        ...(cfg.ui || {}),
        onboarding_completed: true,
        onboarding_completed_at: new Date().toISOString(),
      },
    }))
  }

  const goNext = async () => {
    setError('')
    if (current.key === 'search') {
      if (!keywords.length || !cities.length) {
        setSearchError('至少填写一个关键词和一个城市。')
        return
      }
      setBusy(true)
      try {
        await saveSearchConfig()
      } catch (err) {
        setSearchError(err instanceof Error ? err.message : '保存搜索范围失败')
        setBusy(false)
        return
      }
      setBusy(false)
      setSearchError('')
    }
    setStep((value) => Math.min(value + 1, STEPS.length - 1))
  }

  const startFirstCollection = async () => {
    setStarting(true)
    setError('')
    try {
      await saveSearchConfig()
      const cityCodes = config?.search?.city_codes || {}
      const options = {
        platform_order: ['boss'],
        auto_score: aiCheck.status === 'ok',
        platforms: {
          boss: {
            keywords,
            cities,
            city_codes: cityCodes,
            max_pages: 1,
            sort: 'default',
            recruitment_filter: recruitmentType === 'both' ? '' : recruitmentType,
            source_channels: ['search'],
          },
        },
      }
      await fetchJson('/api/workbench/task', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: 'collect', options }),
      })
      // 任务已成功启动；即使完成标记写盘失败，也不要把用户卡在向导里
      try {
        await markComplete()
      } catch {
        /* 本地标记已在 markComplete 内写入，配置写盘失败不阻塞进入工作台 */
      }
      onClose(true)
      navigate('/')
    } catch (err) {
      setError(err instanceof Error ? err.message : '启动采集失败')
      setStarting(false)
    }
  }

  const finishWithoutCollect = async () => {
    setBusy(true)
    setError('')
    try {
      await markComplete()
      onClose(true)
      navigate('/')
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存设置失败')
      setBusy(false)
    }
  }

  if (!open) return null

  if (loading) {
    return (
      <div className="fixed inset-0 z-[190] flex items-center justify-center bg-canvas/80 backdrop-blur-sm">
        <div className="flex items-center gap-3 rounded-shell border border-card-border bg-shell px-6 py-5 text-sm text-muted shadow-shell">
          <Loader2 className="h-4 w-4 animate-spin text-primary" />
          正在读取本地配置…
        </div>
      </div>
    )
  }

  if (loadError) {
    return (
      <div className="fixed inset-0 z-[190] flex items-center justify-center bg-canvas/80 p-4 backdrop-blur-sm">
        <div className="w-full max-w-md rounded-shell border border-card-border bg-shell p-6 shadow-shell">
          <h2 className="t-h2 text-foreground">无法读取配置</h2>
          <p className="mt-2 text-sm text-muted">{loadError}</p>
          <div className="mt-5 flex justify-end gap-2">
            <Button variant="secondary" onClick={() => onClose(false)}>关闭</Button>
            <Button onClick={() => window.location.reload()}>重新加载</Button>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="fixed inset-0 z-[190] flex items-center justify-center bg-canvas/80 p-2 backdrop-blur-sm sm:p-6">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="OpenJob 首次使用向导"
        className="pop-in flex h-[min(94dvh,780px)] w-full max-w-5xl overflow-hidden rounded-shell border border-card-border bg-shell shadow-shell"
      >
        {/* 左侧步骤轨（桌面） */}
        <aside className="hidden w-56 shrink-0 flex-col justify-between border-r border-card-border bg-surface-hover/40 p-5 md:flex">
          <div>
            <BrandLogo maxWidth={124} />
            <p className="mt-3 text-xs leading-5 text-muted">3 分钟完成设置，之后随时可以在配置页修改。</p>
            <ol className="mt-6 space-y-1">
              {STEPS.map((item, index) => {
                const active = index === step
                const state = readiness.find((entry) => entry.key === item.key)
                // 只有真正检测通过才打勾；仅仅"翻过去了"不算完成
                const done = state ? state.ok : index < step
                return (
                  <li key={item.key}>
                    <button
                      type="button"
                      disabled={index > 0 && !riskAccepted}
                      onClick={() => setStep(index)}
                      className={cn(
                        'flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-45',
                        active ? 'bg-card text-foreground shadow-sm' : 'text-muted hover:bg-card/60 hover:text-foreground',
                      )}
                    >
                      <span
                        className={cn(
                          'flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-[11px] font-bold',
                          active
                            ? 'border-primary bg-primary text-white'
                            : done
                              ? 'border-success/40 bg-success/10 text-success'
                              : 'border-card-border bg-card text-muted',
                        )}
                      >
                        {done ? <Check className="h-3.5 w-3.5" /> : index + 1}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-xs font-semibold">{item.title}</span>
                        <span className="block truncate text-[10px] text-muted">{item.hint}</span>
                      </span>
                      {state && state.ok && <CheckCircle2 className="h-3.5 w-3.5 text-success" />}
                    </button>
                  </li>
                )
              })}
            </ol>
          </div>
          <div className="rounded-xl border border-card-border bg-card p-3 text-[11px] leading-5 text-muted">
            <ShieldCheck className="mb-1 h-4 w-4 text-primary" />
            所有配置只写入本机 <span className="font-mono">config.yaml</span>，不会上传服务器。
          </div>
        </aside>

        {/* 右侧内容 */}
        <div className="flex min-w-0 flex-1 flex-col">
          <div className="flex items-center justify-between border-b border-card-border px-4 py-3 sm:px-6">
            <div className="min-w-0">
              <div className="text-[11px] font-bold uppercase tracking-wider text-muted">
                第 {step + 1} / {STEPS.length} 步
              </div>
              <h2 className="t-h2 truncate text-foreground">{current.title}</h2>
            </div>
            <button
              type="button"
              onClick={() => onClose(false)}
              aria-label="关闭向导"
              className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-muted transition-colors hover:bg-surface-hover hover:text-foreground"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          {/* 移动端进度条：窄屏没有左侧步骤轨，用分段条保持位置感 */}
          <div className="flex gap-1 px-4 pt-3 md:hidden" aria-hidden>
            {STEPS.map((item, index) => (
              <span
                key={item.key}
                className={cn('h-1 flex-1 rounded-full', index <= step ? 'bg-primary' : 'bg-card-border')}
              />
            ))}
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6">
            {step === 0 && (
              <div className="mx-auto max-w-2xl space-y-5">
                <div className="rounded-2xl border border-card-border bg-card p-5">
                  <BrandLogo maxWidth={150} />
                  <h3 className="t-h1 mt-4 text-foreground">先把工具跑起来，再决定投什么</h3>
                  <p className="mt-2 text-sm leading-6 text-muted">
                    OpenJob 帮你做重复劳动：采集岗位、评分排序、改写简历和招呼语。
                    所有对外发送都必须你逐条确认，不会偷跑。
                  </p>
                  <div className="mt-4 grid gap-2 sm:grid-cols-3">
                    {[
                      { icon: Search, title: '采集与评分', desc: '先看清市场再动手' },
                      { icon: FileText, title: '定制简历', desc: '只改文字，不动版式' },
                      { icon: ShieldCheck, title: '人工确认', desc: '每条消息你拍板' },
                    ].map((item) => (
                      <div key={item.title} className="rounded-xl border border-card-border bg-surface-hover/60 p-3">
                        <item.icon className="h-4 w-4 text-primary" />
                        <div className="mt-2 text-xs font-semibold text-foreground">{item.title}</div>
                        <div className="mt-0.5 text-[11px] leading-5 text-muted">{item.desc}</div>
                      </div>
                    ))}
                  </div>
                </div>

                <div className="rounded-2xl border border-warning/30 bg-warning/5 p-4">
                  <div className="flex items-start gap-2.5">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
                    <div>
                      <div className="text-sm font-semibold text-foreground">使用前请了解风险</div>
                      <p className="mt-1 text-xs leading-5 text-muted">
                        自动化访问招聘平台可能违反平台规则并带来账号风险。请只用自己的账号，
                        先用小号验证；本工具不会、也不应该用于代投或海投。
                      </p>
                    </div>
                  </div>
                  <label className="mt-3 flex cursor-pointer items-start gap-2 text-xs text-foreground">
                    <input
                      type="checkbox"
                      checked={riskAccepted}
                      onChange={(event) => setRiskAccepted(event.target.checked)}
                      className="mt-0.5 h-4 w-4 accent-primary"
                    />
                    我已了解风险，并只使用自己的账号。
                  </label>
                </div>
              </div>
            )}

            {step === 1 && (
              <div className="mx-auto max-w-2xl space-y-4">
                <div>
                  <h3 className="text-base font-semibold text-foreground">连接一个 AI 服务</h3>
                  <p className="mt-1 text-sm leading-6 text-muted">
                    评分、简历改写和招呼语都需要 AI。API Key 只保存在本机，界面只显示掩码。
                  </p>
                </div>
                <div className="grid gap-4 sm:grid-cols-2">
                  <label className="block text-xs font-bold text-muted">
                    服务商
                    <Select
                      className="mt-1"
                      value={aiService}
                      onChange={(event) => handleAiServiceChange(event.target.value as AiService)}
                    >
                      {Object.entries(AI_SERVICES).map(([value, preset]) => (
                        <option key={value} value={value}>{preset.label}</option>
                      ))}
                    </Select>
                  </label>
                  <label className="block text-xs font-bold text-muted">
                    模型名称
                    <Input
                      className="mt-1"
                      value={aiModel}
                      onChange={(event) => {
                        setAiModel(event.target.value)
                        setAiCheck({ status: 'idle' })
                      }}
                      placeholder="例如 deepseek-chat"
                    />
                  </label>
                </div>
                <label className="block text-xs font-bold text-muted">
                  API Key
                  <Input
                    className="mt-1"
                    type="password"
                    value={aiKey}
                    onChange={(event) => {
                      setAiKey(event.target.value)
                      setAiCheck({ status: 'idle' })
                    }}
                    placeholder={config?.ai?.api_key_masked || `留空则沿用环境变量 ${AI_SERVICES[aiService].keyEnv}`}
                  />
                  {hasSavedKey && !aiKey && (
                    <span className="mt-1 block text-[11px] font-normal text-muted">
                      本机已保存过 Key；留空会保留原值。
                    </span>
                  )}
                </label>
                <button
                  type="button"
                  onClick={() => setShowAdvancedAi((value) => !value)}
                  className="text-xs font-semibold text-primary hover:underline"
                >
                  {showAdvancedAi ? '收起高级选项' : '高级选项（自定义服务地址）'}
                </button>
                {showAdvancedAi && (
                  <label className="block text-xs font-bold text-muted">
                    Base URL
                    <Input
                      className="mt-1"
                      value={aiBaseUrl}
                      onChange={(event) => {
                        setAiBaseUrl(event.target.value)
                        setAiCheck({ status: 'idle' })
                      }}
                      placeholder="留空使用默认地址"
                    />
                  </label>
                )}
                <div className="flex items-center gap-2">
                  <Button onClick={handleSaveAndTestAi} disabled={busy}>
                    {busy ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <Bot className="mr-1.5 h-4 w-4" />}
                    保存并检测
                  </Button>
                  <span className="text-xs text-muted">只做模型列表请求，不消耗对话 Token。</span>
                </div>
                {aiCheck.status !== 'idle' && (
                  <Notice tone={aiCheck.status === 'ok' ? 'success' : aiCheck.status === 'fail' ? 'error' : 'info'}>
                    {aiCheck.message}
                  </Notice>
                )}
              </div>
            )}

            {step === 2 && (
              <div className="mx-auto max-w-2xl space-y-4">
                <div>
                  <h3 className="text-base font-semibold text-foreground">连接你自己的浏览器</h3>
                  <p className="mt-1 text-sm leading-6 text-muted">
                    OpenJob 不启动无头浏览器，而是操作你已登录的 Chrome / Edge。这样最不容易触发平台风控，
                    也不需要把账号密码交给工具。
                  </p>
                </div>

                <div className="rounded-2xl border border-primary/20 bg-accent-soft/40 p-4">
                  <div className="text-sm font-semibold text-foreground">一键启动（推荐）</div>
                  <p className="mt-1 text-xs leading-5 text-muted">
                    会打开一个 OpenJob 专用的浏览器窗口（独立配置，不影响日常浏览器），并自动打开 BOSS 直聘。
                  </p>
                  <div className="mt-3 flex flex-wrap gap-2">
                    <Button onClick={() => handleLaunchBrowser('chrome')} disabled={launching !== null}>
                      {launching === 'chrome' ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <Chrome className="mr-1.5 h-4 w-4" />}
                      启动 Chrome
                    </Button>
                    <Button variant="secondary" onClick={() => handleLaunchBrowser('edge')} disabled={launching !== null}>
                      {launching === 'edge' ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <Globe className="mr-1.5 h-4 w-4" />}
                      启动 Edge
                    </Button>
                  </div>
                  <p className="mt-2 text-[11px] leading-5 text-muted">
                    首次打开需要在窗口里手动登录 BOSS 直聘；登录态会保存在专用配置里。
                  </p>
                </div>

                <details className="rounded-xl border border-card-border bg-card px-3 py-2 text-xs text-muted">
                  <summary className="cursor-pointer font-semibold text-foreground">手动启动（高级）</summary>
                  <ol className="mt-2 list-decimal space-y-1 pl-4 leading-5">
                    <li>完全关闭所有浏览器窗口（包括后台常驻）。</li>
                    <li>用下面的命令启动专用浏览器；Windows 也可以打开 chrome://inspect/#remote-debugging 勾选 Allow remote debugging。</li>
                    <li>在窗口里登录 BOSS 直聘，回到这里点“检测连接”。</li>
                  </ol>
                  <div className="mt-2 flex items-center gap-2 rounded-xl border border-card-border bg-surface-hover px-3 py-2">
                    <code className="min-w-0 flex-1 overflow-x-auto whitespace-nowrap font-mono text-[11px] text-foreground">
                      {BROWSER_COMMAND}
                    </code>
                    <Button variant="secondary" size="sm" onClick={handleCopyCommand}>
                      {copied ? <ClipboardCheck className="mr-1 h-3.5 w-3.5 text-success" /> : <Clipboard className="mr-1 h-3.5 w-3.5" />}
                      {copied ? '已复制' : '复制'}
                    </Button>
                  </div>
                  <p className="mt-1 text-[11px] text-muted">Edge 将命令中的 chrome 换成 msedge。</p>
                </details>

                {browserCheck.status !== 'idle' && (
                  <Notice tone={browserCheck.status === 'ok' ? 'success' : browserCheck.status === 'fail' ? 'error' : 'info'}>
                    {browserCheck.message}
                  </Notice>
                )}
                {browserCheck.status === 'fail' && (
                  <details className="rounded-xl border border-card-border bg-card px-3 py-2 text-xs text-muted">
                    <summary className="cursor-pointer font-semibold text-foreground">还是连不上？常见原因</summary>
                    <ul className="mt-2 list-disc space-y-1 pl-4 leading-5">
                      <li>9222 端口已被其他浏览器或旧实例占用。</li>
                      <li>手动启动时没有加 --remote-debugging-port=9222。</li>
                      <li>没有在专用窗口里登录 BOSS 直聘。</li>
                      <li>浏览器版本过旧；建议更新 Chrome / Edge 后重试。</li>
                    </ul>
                  </details>
                )}
              </div>
            )}

            {step === 3 && (
              <div className="mx-auto max-w-2xl space-y-4">
                <div>
                  <h3 className="text-base font-semibold text-foreground">放一份简历底稿</h3>
                  <p className="mt-1 text-sm leading-6 text-muted">
                    推荐一页式 Word（.docx）。生成定制简历时只会替换正文文字，照片、栏目和版式不会被改动。
                  </p>
                </div>
                {resume?.filename ? (
                  <div className="flex items-center justify-between gap-3 rounded-2xl border border-success/30 bg-success/5 px-4 py-3">
                    <div className="flex min-w-0 items-center gap-3">
                      <CheckCircle2 className="h-5 w-5 shrink-0 text-success" />
                      <div className="min-w-0">
                        <div className="truncate text-sm font-semibold text-foreground">{resume.filename}</div>
                        <div className="text-xs text-muted">
                          {resume.size ? `${(Number(resume.size) / 1024).toFixed(0)} KB` : '已上传'}
                          {resume.path ? ` · ${resume.path}` : ''}
                        </div>
                      </div>
                    </div>
                    <label className="shrink-0 cursor-pointer text-xs font-semibold text-primary hover:underline">
                      重新上传
                      <input type="file" accept=".md,.docx,.pdf" className="hidden" onChange={handleResumeUpload} disabled={resumeUploading} />
                    </label>
                  </div>
                ) : (
                  <label className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-2xl border border-dashed border-card-border bg-card px-6 py-10 text-center transition-colors hover:border-primary/50">
                    {resumeUploading ? (
                      <Loader2 className="h-6 w-6 animate-spin text-primary" />
                    ) : (
                      <Upload className="h-6 w-6 text-muted" />
                    )}
                    <span className="text-sm font-semibold text-foreground">
                      {resumeUploading ? '正在上传…' : '点击选择简历文件'}
                    </span>
                    <span className="text-xs text-muted">支持 .md、.docx、带文字层的 .pdf；单文件不超过 10MB</span>
                    <input type="file" accept=".md,.docx,.pdf" className="hidden" onChange={handleResumeUpload} disabled={resumeUploading} />
                  </label>
                )}
                {resumeError && <Notice tone="error">{resumeError}</Notice>}
                <div className="rounded-xl border border-card-border bg-surface-hover px-3 py-2 text-xs leading-5 text-muted">
                  还没有底稿也没关系：可以先用示例数据体验采集和评分，之后再回来上传。
                </div>
              </div>
            )}

            {step === 4 && (
              <div className="mx-auto max-w-2xl space-y-4">
                <div>
                  <h3 className="text-base font-semibold text-foreground">告诉我想找什么</h3>
                  <p className="mt-1 text-sm leading-6 text-muted">
                    先小范围验证：1 个关键词、1 个城市、1 页。确认连接和结果都正常，再扩大范围。
                  </p>
                </div>
                <label className="block text-xs font-bold text-muted">
                  搜索关键词
                  <TagsInput
                    className="mt-1"
                    value={keywords}
                    onChange={setKeywords}
                    placeholder="输入后按回车，例如：数据分析"
                  />
                </label>
                <div className="block text-xs font-bold text-muted">
                  目标城市
                  <div className="mt-1 flex flex-wrap gap-1.5 rounded-control border border-card-border bg-card p-2">
                    {cityOptions.slice(0, 18).map((city) => {
                      const selected = cities.includes(city.name)
                      return (
                        <button
                          key={city.code || city.name}
                          type="button"
                          onClick={() => setCities((prev) => selected ? prev.filter((item) => item !== city.name) : [...prev, city.name])}
                          className={cn(
                            'rounded-lg border px-2 py-1 text-xs transition-colors',
                            selected
                              ? 'border-primary/50 bg-primary/10 text-primary'
                              : 'border-card-border bg-card text-muted hover:border-primary/40 hover:text-foreground',
                          )}
                        >
                          {city.name}
                        </button>
                      )
                    })}
                    {!cityOptions.length && <span className="px-1 py-1 text-xs text-muted">城市列表读取中…</span>}
                  </div>
                  {cities.length > 0 && (
                    <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs text-muted">
                      已选：
                      {cities.map((city) => (
                        <button key={city} type="button" onClick={() => setCities((prev) => prev.filter((item) => item !== city))} className="rounded-full bg-accent-soft px-2 py-0.5 text-primary">
                          {city} ×
                        </button>
                      ))}
                    </div>
                  )}
                </div>
                <div className="grid gap-4 sm:grid-cols-2">
                  <label className="block text-xs font-bold text-muted">
                    招聘类型
                    <Select className="mt-1" value={recruitmentType} onChange={(event) => setRecruitmentType(event.target.value)}>
                      <option value="both">实习和正式都看</option>
                      <option value="campus">只看实习 / 校招</option>
                      <option value="experienced">只看正式岗</option>
                    </Select>
                  </label>
                  <label className="block text-xs font-bold text-muted">
                    最低月薪（K，0 表示不限）
                    <Input
                      className="mt-1"
                      type="number"
                      min={0}
                      value={salaryMin}
                      onChange={(event) => setSalaryMin(Number(event.target.value) || 0)}
                    />
                  </label>
                </div>
                {searchError && <Notice tone="error">{searchError}</Notice>}
              </div>
            )}

            {step === 5 && (
              <div className="mx-auto max-w-2xl space-y-4">
                <div>
                  <h3 className="text-base font-semibold text-foreground">准备就绪</h3>
                  <p className="mt-1 text-sm leading-6 text-muted">
                    下面是当前状态。带警告的项可以先跳过，之后在配置页补齐。
                  </p>
                </div>
                <div className="space-y-2">
                  {readiness.map((item) => (
                    <CheckLine
                      key={item.key}
                      label={item.label}
                      state={item.state}
                      action={
                        !item.ok ? (
                          <Button variant="ghost" size="sm" onClick={() => setStep(item.step)}>去设置</Button>
                        ) : undefined
                      }
                    />
                  ))}
                </div>
                <div className="rounded-2xl border border-card-border bg-card p-4">
                  <div className="flex items-start gap-2.5">
                    <Rocket className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
                    <div>
                      <div className="text-sm font-semibold text-foreground">第一次建议只做“采集 + 评分”</div>
                      <p className="mt-1 text-xs leading-5 text-muted">
                        只采集 1 个关键词、1 个城市、1 页，评分后停在岗位池等你查看。
                        不会生成招呼语，也不会发送任何消息。
                      </p>
                    </div>
                  </div>
                </div>
                {!searchReady && (
                  <Notice tone="error">搜索范围还没填完整，无法开始第一次采集；可以先完成设置再回来。</Notice>
                )}
                {searchReady && browserCheck.status !== 'ok' && (
                  <Notice tone="info">
                    开始采集前，请先在「连接浏览器」里点一次“检测连接”。OpenJob 需要操作你已登录的 Chrome / Edge。
                  </Notice>
                )}
                {error && <Notice tone="error">{error}</Notice>}
                <div className="flex flex-wrap gap-2">
                  <Button
                    onClick={startFirstCollection}
                    disabled={starting || busy || !searchReady || browserCheck.status !== 'ok'}
                  >
                    {starting ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <Rocket className="mr-1.5 h-4 w-4" />}
                    开始第一次采集
                  </Button>
                  <Button variant="secondary" onClick={finishWithoutCollect} disabled={busy || starting}>
                    先逛逛工作台
                  </Button>
                </div>
                {aiCheck.status !== 'ok' && (
                  <p className="text-xs text-muted">
                    提示：AI 未连接时，本次采集不会自动评分；可以稍后在配置页连接 AI 再评分。
                  </p>
                )}
              </div>
            )}
          </div>

          {/* 底部操作 */}
          <div className="flex items-center justify-between gap-2 border-t border-card-border px-4 py-3 sm:px-6">
            <button
              type="button"
              onClick={() => onClose(false)}
              className="text-xs font-semibold text-muted transition-colors hover:text-foreground"
            >
              稍后再说
            </button>
            <div className="flex items-center gap-2">
              <Button variant="secondary" onClick={() => setStep((value) => Math.max(0, value - 1))} disabled={step === 0 || busy}>
                <ArrowLeft className="mr-1 h-4 w-4" />
                上一步
              </Button>
              {step === 2 ? (
                <div className="flex items-center gap-2">
                  <Button variant="secondary" onClick={() => setStep((value) => Math.min(value + 1, STEPS.length - 1))}>
                    跳过
                  </Button>
                  {browserCheck.status === 'ok' ? (
                    <Button onClick={() => setStep((value) => Math.min(value + 1, STEPS.length - 1))}>
                      下一步
                      <ArrowRight className="ml-1 h-4 w-4" />
                    </Button>
                  ) : (
                    <Button onClick={handleCheckBrowser} disabled={browserCheck.status === 'loading'}>
                      {browserCheck.status === 'loading'
                        ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />
                        : <RefreshCw className="mr-1.5 h-4 w-4" />}
                      检测连接
                    </Button>
                  )}
                </div>
              ) : step < STEPS.length - 1 ? (
                <Button onClick={goNext} disabled={busy || (step === 0 && !riskAccepted)}>
                  下一步
                  <ArrowRight className="ml-1 h-4 w-4" />
                </Button>
              ) : (
                <span className="text-xs text-muted">选择上面的操作完成设置</span>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
