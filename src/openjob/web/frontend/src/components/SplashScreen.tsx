import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useIsDarkTheme } from './brand/Brand'
import { getDailyGreeting } from '@/lib/dailyGreetings'

export interface SplashScreenProps {
  /** 揭幕（光刃劈开双扉）开始的瞬间触发，用于驱动背后工作台立体推进 */
  onRevealStart?: () => void
  /** 启动页彻底退场后触发 */
  onDone: () => void
  /** 手动重播时为 true（提示文案微调） */
  replaying?: boolean
  /** 日签偏移量：首次打开为 0（当日专属日签），手动重播时递增可依次翻阅不同语句 */
  quoteOffset?: number
}

interface EmberParticle {
  x: number
  y: number
  vx: number
  vy: number
  size: number
  alpha: number
  phase: number
  hot: boolean
  depth: number
}

interface Shockwave {
  bornAt: number
  maxRadius: number
  duration: number
  lineWidth: number
}

const PIPELINE_STEPS = [
  { code: '01', label: '采集' },
  { code: '02', label: '评分' },
  { code: '03', label: '确认', highlight: true },
  { code: '04', label: '发送' },
] as const

const TITLE_LETTERS = 'OPENJOB'.split('')

function formatEditionDate(): { cn: string; en: string } {
  const now = new Date()
  const y = now.getFullYear()
  const m = String(now.getMonth() + 1).padStart(2, '0')
  const d = String(now.getDate()).padStart(2, '0')
  const weekdaysCn = ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六']
  const weekdaysEn = ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT']
  return {
    cn: `${y}年${m}月${d}日 · ${weekdaysCn[now.getDay()]}`,
    en: `${y}.${m}.${d} · ${weekdaysEn[now.getDay()]}`,
  }
}

/** 高 DPI 精密舞台画布：
 *  1. 徕卡取景器式微十字坐标点阵（替代硬方格，更通透高级）
 *  2. 双层精密刻度罗盘（缓慢旋转并收敛锁定）
 *  3. 与纸飞机飞入严丝合缝的破空流光尾迹 + 落位冲击波
 *  4. 景深朱砂暖金微尘（响应纸飞机落位冲击波轻推扩散） */
function useCinematicCanvas(isDark: boolean, shockwaveAtRef: React.MutableRefObject<number | null>) {
  const canvasRef = useRef<HTMLCanvasElement>(null)

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return

    let width = window.innerWidth
    let height = window.innerHeight
    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2)
      width = window.innerWidth
      height = window.innerHeight
      canvas.width = Math.max(1, Math.floor(width * dpr))
      canvas.height = Math.max(1, Math.floor(height * dpr))
      canvas.style.width = `${width}px`
      canvas.style.height = `${height}px`
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    }
    resize()
    window.addEventListener('resize', resize)

    // 52 颗景深微尘：朱砂与暖金交替，保证昼夜主题下均有温润高级质感
    const particles: EmberParticle[] = Array.from({ length: 52 }, (_, i) => {
      const depth = 0.45 + ((i * 37) % 10) / 14
      return {
        x: (((i * 197.3) % 100) / 100) * width,
        y: (((i * 131.7) % 100) / 100) * height,
        vx: (((i * 23) % 11) - 5) * 0.028 * depth,
        vy: -(0.15 + ((i * 41) % 10) * 0.036) * depth,
        size: (0.95 + ((i * 19) % 7) * 0.32) * depth,
        alpha: 0.22 + ((i * 29) % 10) * 0.042,
        phase: (i * 1.13) % (Math.PI * 2),
        hot: i % 3 === 0,
        depth,
      }
    })

    const waves: Shockwave[] = []
    let shockTriggered = false
    const t0 = performance.now()
    let raf = 0

    const render = (now: number) => {
      const elapsed = now - t0
      const t = elapsed / 1000
      const cx = width * 0.5
      const cy = height * 0.48
      const planeCy = cy - 92
      const minDim = Math.min(width, height)

      // 纸飞机锁定悬停瞬间从机心扩散双圈暖金/朱砂波纹，轻推微尘
      if (!shockTriggered && shockwaveAtRef.current !== null && now >= shockwaveAtRef.current) {
        shockTriggered = true
        waves.push(
          { bornAt: now, maxRadius: Math.max(width, height) * 0.42, duration: 960, lineWidth: 2.0 },
          { bornAt: now + 110, maxRadius: Math.max(width, height) * 0.3, duration: 820, lineWidth: 1.1 },
        )
        for (const p of particles) {
          const dx = p.x - cx
          const dy = p.y - planeCy
          const dist = Math.hypot(dx, dy) || 1
          if (dist < minDim * 0.46) {
            const impulse = (1 - dist / (minDim * 0.46)) * 2.8
            p.vx += (dx / dist) * impulse
            p.vy += (dy / dist) * impulse
          }
        }
      }

      ctx.clearRect(0, 0, width, height)

      // 1. 中心精密对焦罗盘：双层刻度环缓慢旋转并在前 0.75s 内优雅收敛锁定
      const focusK = Math.min(1, elapsed / 760)
      const focusEase = 1 - Math.pow(1 - focusK, 3)
      const outerR = minDim * (0.32 - 0.072 * focusEase)
      const innerR = outerR * 0.77
      const ringAlpha = Math.min(1, elapsed / 320) * (isDark ? 0.25 : 0.21)

      ctx.save()
      ctx.translate(cx, cy)

      // 外虚线精密环
      ctx.save()
      ctx.rotate(t * 0.13)
      ctx.strokeStyle = isDark ? `rgba(228, 102, 74, ${ringAlpha})` : `rgba(194, 58, 40, ${ringAlpha * 0.88})`
      ctx.lineWidth = 1
      ctx.setLineDash([3, 10])
      ctx.beginPath()
      ctx.arc(0, 0, outerR, 0, Math.PI * 2)
      ctx.stroke()
      ctx.restore()

      // 内精密刻度环（48 刻度，4 主轴微长）
      ctx.save()
      ctx.rotate(-t * 0.08)
      ctx.setLineDash([])
      for (let i = 0; i < 48; i += 1) {
        const angle = (i / 48) * Math.PI * 2
        const major = i % 12 === 0
        const mid = i % 4 === 0
        const r0 = innerR - (major ? 8 : mid ? 4 : 2)
        const r1 = innerR + (major ? 4 : 2)
        ctx.strokeStyle = major
          ? isDark
            ? `rgba(244, 192, 128, ${ringAlpha * 1.55})`
            : `rgba(194, 58, 40, ${ringAlpha * 1.45})`
          : isDark
            ? `rgba(240, 224, 210, ${ringAlpha * (mid ? 0.85 : 0.45)})`
            : `rgba(92, 74, 58, ${ringAlpha * (mid ? 0.72 : 0.38)})`
        ctx.lineWidth = major ? 1.4 : 0.8
        ctx.beginPath()
        ctx.moveTo(Math.cos(angle) * r0, Math.sin(angle) * r0)
        ctx.lineTo(Math.cos(angle) * r1, Math.sin(angle) * r1)
        ctx.stroke()
      }
      ctx.restore()

      // 柔光氛围圈（温和呼吸）
      const breath = 0.93 + 0.07 * Math.sin(t * 2.1)
      const halo = ctx.createRadialGradient(0, -32, 0, 0, -32, outerR * 1.4 * breath)
      if (isDark) {
        halo.addColorStop(0, 'rgba(228, 78, 52, 0.24)')
        halo.addColorStop(0.45, 'rgba(228, 162, 78, 0.08)')
        halo.addColorStop(1, 'rgba(0, 0, 0, 0)')
      } else {
        halo.addColorStop(0, 'rgba(194, 58, 40, 0.13)')
        halo.addColorStop(0.48, 'rgba(217, 154, 78, 0.08)')
        halo.addColorStop(1, 'rgba(246, 240, 228, 0)')
      }
      ctx.fillStyle = halo
      ctx.beginPath()
      ctx.arc(0, -32, outerR * 1.4 * breath, 0, Math.PI * 2)
      ctx.fill()
      ctx.restore()

      // 2. 连贯破空尾迹（0 - 1150ms）：与纸飞机从左下飞入中心完美接驳，尾迹柔和收束消散
      if (elapsed < 1180) {
        const headP = Math.min(1, elapsed / 560)
        const headEase = 1 - Math.pow(1 - headP, 3)
        const tailP = elapsed > 260 ? Math.min(1, (elapsed - 260) / 820) : 0
        const tailEase = tailP * tailP * (3 - 2 * tailP)
        const startX = cx - Math.min(width * 0.34, 420)
        const startY = planeCy + Math.min(height * 0.34, 280)
        const ctrlX = cx - Math.min(width * 0.16, 190)
        const ctrlY = planeCy + Math.min(height * 0.12, 95)
        const endX = cx - 10
        const endY = planeCy + 8

        const steps = 48
        const iStart = Math.max(1, Math.floor(steps * tailEase))
        const iEnd = Math.max(iStart + 1, Math.floor(steps * headEase))
        const globalFade = elapsed > 660 ? Math.max(0, 1 - (elapsed - 660) / 520) : 1

        ctx.save()
        ctx.lineCap = 'round'
        for (let i = iStart; i <= iEnd; i += 1) {
          const u0 = (i - 1) / steps
          const u1 = i / steps
          const px0 = (1 - u0) * (1 - u0) * startX + 2 * (1 - u0) * u0 * ctrlX + u0 * u0 * endX
          const py0 = (1 - u0) * (1 - u0) * startY + 2 * (1 - u0) * u0 * ctrlY + u0 * u0 * endY
          const px1 = (1 - u1) * (1 - u1) * startX + 2 * (1 - u1) * u1 * ctrlX + u1 * u1 * endX
          const py1 = (1 - u1) * (1 - u1) * startY + 2 * (1 - u1) * u1 * ctrlY + u1 * u1 * endY
          const segRatio = (i - iStart) / Math.max(1, iEnd - iStart)
          const segAlpha = Math.pow(segRatio, 1.9) * (isDark ? 0.78 : 0.68) * globalFade
          ctx.strokeStyle =
            segRatio > 0.72
              ? `rgba(244, 202, 126, ${segAlpha})`
              : isDark
                ? `rgba(232, 90, 60, ${segAlpha})`
                : `rgba(194, 58, 40, ${segAlpha})`
          ctx.lineWidth = 0.7 + segRatio * 2.6
          ctx.beginPath()
          ctx.moveTo(px0, py0)
          ctx.lineTo(px1, py1)
          ctx.stroke()
        }
        ctx.restore()
      }

      // 3. 机心落定冲击波（以纸飞机重心为圆心扩散）
      for (const w of waves) {
        const age = now - w.bornAt
        if (age < 0 || age > w.duration) continue
        const p = age / w.duration
        const ease = 1 - Math.pow(1 - p, 3)
        const radius = 18 + w.maxRadius * ease
        const alpha = (1 - p) * (1 - p) * (isDark ? 0.52 : 0.42)
        ctx.save()
        ctx.strokeStyle = isDark ? `rgba(240, 128, 86, ${alpha})` : `rgba(194, 58, 40, ${alpha})`
        ctx.lineWidth = w.lineWidth * (1 - p * 0.55)
        ctx.beginPath()
        ctx.arc(cx, planeCy, radius, 0, Math.PI * 2)
        ctx.stroke()
        ctx.restore()
      }

      // 4. 朱砂暖金微尘（带轻阻尼，响应冲击波）
      for (const p of particles) {
        p.vx *= 0.978
        p.vy = p.vy * 0.985 - 0.0038 * p.depth
        p.x += p.vx + Math.sin(t * 0.85 + p.phase) * 0.13 * p.depth
        p.y += p.vy
        if (p.y < -12) {
          p.y = height + 12
          p.x = (((p.x + width * 0.37) % width) + width) % width
        }
        if (p.x < -12) p.x = width + 12
        if (p.x > width + 12) p.x = -12

        const twinkle = 0.55 + 0.45 * Math.sin(t * 2.2 + p.phase * 2.3)
        const a = p.alpha * twinkle * (isDark ? 1 : 0.78)
        ctx.fillStyle = p.hot
          ? isDark
            ? `rgba(255, 212, 126, ${a})`
            : `rgba(206, 134, 48, ${a})`
          : isDark
            ? `rgba(228, 92, 64, ${a})`
            : `rgba(194, 58, 40, ${a * 0.9})`
        ctx.beginPath()
        ctx.arc(p.x, p.y, p.size, 0, Math.PI * 2)
        ctx.fill()
      }

      raf = requestAnimationFrame(render)
    }

    raf = requestAnimationFrame(render)
    return () => {
      cancelAnimationFrame(raf)
      window.removeEventListener('resize', resize)
    }
  }, [isDark, shockwaveAtRef])

  return canvasRef
}

/** OpenJob 每日启动页（破空启扉 · 双主题电影级入场）
 *  设计约束：
 *  - 原生跟随当前「晨刊暖纸 / 绛夜深墨」主题，零黑/白闪屏割裂
 *  - 4 幕精密节奏：纸飞机沿流光弧线破空落位并扩散冲击波 → OPENJOB 衬线聚拢与双栏细线 → 核心宣言与 4 节点刻度条从容定格 → 光刃横劈双扉 + 纸飞机右上起飞 + 工作台立体推进
 *  - 全程 ~2.45s；点击任意处或按 Esc / Space / Enter 立即快进至光刃启扉，绝不拖延
 *  - prefers-reduced-motion 用户由 App 层直接跳过且 CSS 侧同样静态兜底 */
export function SplashScreen({ onRevealStart, onDone, replaying = false, quoteOffset = 0 }: SplashScreenProps) {
  const isDark = useIsDarkTheme()
  const [phase, setPhase] = useState<'intro' | 'slash' | 'reveal'>('intro')
  // 560ms：纸飞机精准落位悬停瞬间触发机心扩散冲击波
  const shockwaveAtRef = useRef<number | null>(performance.now() + 560)
  const canvasRef = useCinematicCanvas(isDark, shockwaveAtRef)
  const onDoneRef = useRef(onDone)
  const onRevealStartRef = useRef(onRevealStart)
  onDoneRef.current = onDone
  onRevealStartRef.current = onRevealStart

  const editionDate = useMemo(() => formatEditionDate(), [])
  const greeting = useMemo(() => getDailyGreeting(new Date(), quoteOffset), [quoteOffset])
  const timersRef = useRef<number[]>([])
  const revealedRef = useRef(false)
  const finishedRef = useRef(false)

  const clearTimers = useCallback(() => {
    for (const id of timersRef.current) window.clearTimeout(id)
    timersRef.current = []
  }, [])

  const finishNow = useCallback(() => {
    if (finishedRef.current) return
    finishedRef.current = true
    clearTimers()
    onDoneRef.current()
  }, [clearTimers])

  const triggerReveal = useCallback(
    (fast = false) => {
      if (revealedRef.current) return
      revealedRef.current = true
      clearTimers()
      setPhase('slash')
      const slashDelay = fast ? 70 : 130
      const doorDuration = fast ? 420 : 600
      const tDoor = window.setTimeout(() => {
        setPhase('reveal')
        onRevealStartRef.current?.()
      }, slashDelay)
      const tEnd = window.setTimeout(finishNow, slashDelay + doorDuration)
      timersRef.current.push(tDoor, tEnd)
    },
    [clearTimers, finishNow],
  )

  useEffect(() => {
    // 2120ms：留足约 1 秒从容读完今日晨刊问候与寄语后，自动触发光刃劈幕 → 双扉拉开 → 推入工作台
    const tReveal = window.setTimeout(() => triggerReveal(false), 2120)
    timersRef.current.push(tReveal)

    const onPointerDown = () => triggerReveal(true)
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' || event.key === ' ' || event.key === 'Enter') {
        event.preventDefault()
        triggerReveal(true)
      }
    }
    window.addEventListener('pointerdown', onPointerDown, { once: true })
    window.addEventListener('keydown', onKeyDown)
    return () => {
      clearTimers()
      window.removeEventListener('pointerdown', onPointerDown)
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [clearTimers, triggerReveal])

  const isRevealing = phase === 'reveal'
  const isSlashing = phase === 'slash' || phase === 'reveal'

  return (
    <div
      role="status"
      aria-live="polite"
      aria-label="OpenJob 工作台启动画面，点击任意处或按 Esc 立即进入"
      data-theme={isDark ? 'dark' : 'light'}
      data-phase={phase}
      className={`splash-root fixed inset-0 z-[200] select-none overflow-hidden ${isSlashing ? 'is-slashing' : ''} ${isRevealing ? 'is-revealing' : ''}`}
    >
      {/* 上下双扉幕布：合拢时无缝成画，四角报刊元信息嵌在扉面上随门一体滑开（100% GPU translate3d） */}
      <div aria-hidden className="splash-door splash-door-top">
        <div className="splash-chrome splash-chrome-tl">
          <span className="splash-chrome-dot" />
          <span>OPENJOB DAILY</span>
          <span className="splash-chrome-sep">/</span>
          <span>{isDark ? '绛夜版' : '晨刊版'}</span>
        </div>
        <div className="splash-chrome splash-chrome-tr">
          <span>{editionDate.en}</span>
          <span className="splash-chrome-pill">LOCAL-FIRST</span>
        </div>
      </div>
      <div aria-hidden className="splash-door splash-door-bottom">
        <div className="splash-chrome splash-chrome-bl">
          <span>{editionDate.cn}</span>
          <span className="splash-chrome-sep">·</span>
          <span>AI 只建议，你拍板</span>
        </div>
        <div className="splash-chrome splash-chrome-br">
          <span>{replaying ? '重播预览 · 点击或按 Esc 返回' : '点击任意处或按 Esc 立即进入'}</span>
        </div>
      </div>

      {/* 高 DPI 动态光尘、航迹与对焦罗盘画布 */}
      <canvas ref={canvasRef} aria-hidden className="splash-stage-canvas pointer-events-none absolute inset-0" />

      {/* 极克制的精密点阵纹理（替代硬方格，提升高级通透感） */}
      <div aria-hidden className="splash-dot-matrix pointer-events-none absolute inset-0" />

      {/* 揭幕瞬间的极柔和晨光透光层（单次温和渐隐，零频闪） */}
      <div aria-hidden className="splash-portal-bloom pointer-events-none absolute inset-0" />

      {/* 中央三层炽光刃：揭幕那一帧横贯全屏劈开双扉 */}
      <div aria-hidden className="splash-horizon-slash pointer-events-none" />

      {/* 中央核心舞台 */}
      <div className="splash-center relative z-10 flex h-full w-full flex-col items-center justify-center px-6">
        {/* 品牌矢量纸飞机徽标：从左下沿尾迹破空飞入悬停锁定 → 揭幕瞬间沿右上 35° 加速冲出 */}
        <div className="splash-emblem" aria-hidden>
          <div className="splash-emblem-halo" />
          <svg
            viewBox="0 0 512 512"
            className="splash-plane-svg h-[76px] w-[76px] sm:h-[86px] sm:w-[86px]"
            fill="none"
            xmlns="http://www.w3.org/2000/svg"
          >
            <defs>
              <linearGradient id="splashFlightGrad" x1="0" y1="1" x2="1" y2="0">
                <stop offset="0%" stopColor="#C23A28" />
                <stop offset="52%" stopColor="#E85F42" />
                <stop offset="100%" stopColor="#E4A24E" />
              </linearGradient>
            </defs>
            {/* 实体机身：随航迹滑入并轻弹定格 */}
            <path
              className="splash-plane-fill"
              d="M50 254 446 76Q468 66 462 93L300 426Q291 445 272 426L217 291 64 273Q38 268 50 254Z"
              fill="url(#splashFlightGrad)"
            />
            {/* 外轮廓精雕流光描边 */}
            <path
              className="splash-plane-outline"
              d="M50 254 446 76Q468 66 462 93L300 426Q291 445 272 426L217 291 64 273Q38 268 50 254Z"
              stroke={isDark ? '#FFD599' : '#C23A28'}
              strokeWidth="11"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
            {/* 内部折痕 */}
            <path
              className="splash-plane-fold"
              d="M50 254 217 291 462 93M217 291 272 426 300 426 296 282"
              stroke="#FFFBF5"
              strokeWidth="19"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
            <path
              className="splash-plane-fold-sub"
              d="M217 291 296 282"
              stroke="#FFFBF5"
              strokeWidth="15"
              strokeLinecap="round"
              opacity="0.62"
            />
            {/* 金色重心圆点 */}
            <circle className="splash-plane-core" cx="217" cy="291" r="17" fill="#FFD176" />
          </svg>
        </div>

        {/* 文案与工序统一包层：揭幕瞬间整体优雅清屏 */}
        <div className="splash-copy-group flex flex-col items-center">
          {/* 晨刊超大衬线字标：逐字由外向内聚拢落位 + 扫光 */}
          <div className="splash-wordmark relative mt-5">
            <div className="splash-wordmark-row" aria-label="OPENJOB">
              {TITLE_LETTERS.map((ch, idx) => {
                const offsetFromCenter = idx - 3
                return (
                  <span
                    key={idx}
                    className="splash-char"
                    style={
                      {
                        '--char-x': `${offsetFromCenter * 18}px`,
                        '--char-delay': `${240 + Math.abs(offsetFromCenter) * 42}ms`,
                      } as React.CSSProperties
                    }
                  >
                    {ch}
                  </span>
                )
              })}
            </div>
            <span aria-hidden className="splash-wordmark-sheen" />
          </div>

          {/* 报刊双栏细线（呼应工作台 .rule-double） */}
          <div aria-hidden className="splash-double-rule" />

          {/* 时段问候 + 当年晨刊日签期号 */}
          <div className="splash-greeting-meta mt-5">
            <span className="splash-greeting-salutation">{greeting.salutation}</span>
            <span className="splash-greeting-sep" aria-hidden>·</span>
            <span>每日晨签</span>
            <span className="splash-greeting-sep" aria-hidden>·</span>
            <span className="splash-greeting-issue">{greeting.issueCode}</span>
          </div>

          {/* 每日不重样的晨刊求职寄语（句末以一颗微光朱砂圆点极简收笔） */}
          <p className="splash-motto mt-2.5">
            <span className="splash-motto-strong">{greeting.quote}</span>
            <span className="splash-motto-dot" aria-hidden />
          </p>

          {/* 精简瑞士精表风四节点工序轨：760ms - 1060ms 全部亮齐，留足从容阅读时间 */}
          <div className="splash-pipeline mt-7 flex items-center justify-center" aria-hidden>
            {PIPELINE_STEPS.map((step, idx) => (
              <div
                key={step.code}
                className={`splash-node ${'highlight' in step && step.highlight ? 'is-highlight' : ''}`}
                style={{ animationDelay: `${760 + idx * 95}ms` }}
              >
                <span className="splash-node-pip" />
                <span className="splash-node-code">{step.code}</span>
                <span className="splash-node-label">{step.label}</span>
                {idx < PIPELINE_STEPS.length - 1 && <span className="splash-node-line" />}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
