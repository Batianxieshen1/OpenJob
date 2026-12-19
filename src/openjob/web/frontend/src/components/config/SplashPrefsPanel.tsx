import { useMemo, useState } from 'react'
import { Play, RotateCcw, Sparkles } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import { useToast } from '@/components/ui/ToastProvider'
import {
  DAILY_QUOTES,
  DEFAULT_SPLASH_PREFS,
  getEffectiveQuotePool,
  loadSplashPrefs,
  parseCustomQuotes,
  saveSplashPrefs,
  type SplashMode,
  type SplashPrefs,
} from '@/lib/dailyGreetings'

/** 外观与开机画面偏好设置（仅存本机浏览器 localStorage，即时生效） */
export function SplashPrefsPanel() {
  const { toast } = useToast()
  const [prefs, setPrefs] = useState<SplashPrefs>(() => loadSplashPrefs())
  const [rawText, setRawText] = useState(() => loadSplashPrefs().customQuotes.join('\n'))

  const parsedQuotes = useMemo(() => parseCustomQuotes(rawText), [rawText])
  const previewPrefs = useMemo<SplashPrefs>(
    () => ({ ...prefs, customQuotes: parsedQuotes }),
    [prefs, parsedQuotes],
  )
  const poolInfo = useMemo(() => getEffectiveQuotePool(previewPrefs), [previewPrefs])

  const commitPrefs = (next: SplashPrefs, notify = false) => {
    const saved = saveSplashPrefs(next)
    setPrefs(saved)
    if (notify) {
      toast({
        title: '开机画面偏好已保存',
        description:
          saved.mode === 'off'
            ? '已关闭每日自动播放（仍可随时通过 Ctrl+K 手动重播）'
            : `已启用每日一次自动播放，当前共 ${getEffectiveQuotePool(saved).quotes.length} 句晨刊寄语轮换`,
        tone: 'success',
      })
    }
  }

  const handleModeChange = (mode: SplashMode) => {
    commitPrefs({ ...previewPrefs, mode }, true)
  }

  const handleCustomOnlyChange = (customOnly: boolean) => {
    commitPrefs({ ...previewPrefs, customOnly }, true)
  }

  const handleQuotesBlur = () => {
    const cleaned = parseCustomQuotes(rawText)
    if (cleaned.join('\n') !== prefs.customQuotes.join('\n')) {
      commitPrefs({ ...prefs, customQuotes: cleaned }, true)
    }
  }

  const handleReplayNow = () => {
    commitPrefs(previewPrefs, false)
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      toast({
        title: '当前系统已开启「减弱动态效果」',
        description: '为保护舒适度，开机动画在系统减弱动态模式下默认不播放。',
        tone: 'info',
      })
      return
    }
    window.dispatchEvent(new Event('openjob-replay-splash'))
  }

  const handleReset = () => {
    setRawText('')
    commitPrefs({ ...DEFAULT_SPLASH_PREFS }, true)
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-control border border-card-border bg-surface-hover/60 px-3.5 py-2.5">
        <div>
          <p className="text-xs font-semibold text-foreground">开机启动动画</p>
          <p className="mt-0.5 text-[11px] text-muted">
            仅保存在本机浏览器并立即生效；即使关闭，也可随时按 <kbd className="rounded border border-card-border bg-card px-1 py-0.5 font-mono text-[10px]">Ctrl+K</kbd> 搜「开屏」重播。
          </p>
        </div>
        <div role="radiogroup" aria-label="开机启动动画模式" className="inline-flex rounded-full border border-card-border bg-card p-0.5 text-xs">
          <button
            type="button"
            role="radio"
            aria-checked={prefs.mode === 'daily'}
            onClick={() => handleModeChange('daily')}
            className={`rounded-full px-3 py-1 font-medium transition-soft ${
              prefs.mode === 'daily' ? 'bg-ink text-shell shadow-sm' : 'text-muted hover:text-foreground'
            }`}
          >
            每天一次
          </button>
          <button
            type="button"
            role="radio"
            aria-checked={prefs.mode === 'off'}
            onClick={() => handleModeChange('off')}
            className={`rounded-full px-3 py-1 font-medium transition-soft ${
              prefs.mode === 'off' ? 'bg-ink text-shell shadow-sm' : 'text-muted hover:text-foreground'
            }`}
          >
            关闭自动播放
          </button>
        </div>
      </div>

      <div>
        <div className="mb-1.5 flex items-center justify-between gap-2">
          <label htmlFor="custom-splash-quotes" className="flex items-center gap-1.5 text-xs font-medium text-foreground">
            <Sparkles className="h-3.5 w-3.5 text-primary" />
            自定义每日晨刊寄语（每行一句，最多 60 句）
          </label>
          <span className="text-[11px] text-muted tabular-nums">
            自定义 {parsedQuotes.length} 句 · 生效词库 {poolInfo.quotes.length} 句
          </span>
        </div>
        <textarea
          id="custom-splash-quotes"
          rows={4}
          value={rawText}
          onChange={e => setRawText(e.target.value)}
          onBlur={handleQuotesBlur}
          placeholder={`留空则自动轮播内置 ${DAILY_QUOTES.length} 句求职日签。每行写一句你最想对自己说的话，例如：\n把简历打磨到无可挑剔，好机会自会登门\n沉住气，每一场面试都是在校准最佳匹配`}
          className="w-full rounded-control border border-card-border bg-card px-3 py-2 text-xs leading-relaxed text-foreground placeholder:text-muted-3 focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/25"
        />
        <div className="mt-2 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Switch
              checked={prefs.customOnly}
              onChange={handleCustomOnlyChange}
              disabled={parsedQuotes.length === 0}
            />
            <span className={`text-xs ${parsedQuotes.length === 0 ? 'text-muted-3' : 'text-foreground'}`}>
              仅轮播我的自定义寄语（不混入内置 {DAILY_QUOTES.length} 句）
            </span>
          </div>
          <div className="flex items-center gap-2">
            <Button type="button" size="sm" variant="secondary" onClick={handleReset}>
              <RotateCcw className="h-3.5 w-3.5" />
              恢复默认
            </Button>
            <Button type="button" size="sm" onClick={handleReplayNow}>
              <Play className="h-3.5 w-3.5" />
              立即试播
            </Button>
          </div>
        </div>
      </div>
    </div>
  )
}
