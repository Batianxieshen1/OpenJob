import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useIsDarkTheme } from './brand/Brand'

export interface SplashScreenProps {
  /** 揭幕（光刃劈开双扉）开始的瞬间触发，用于驱动背后工作台立体推进 */
  onRevealStart?: () => void
  /** 启动页彻底退场后触发 */
  onDone: () => void
  /** 手动重播时为 true（提示文案微调） */
  replaying?: boolean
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
  { code: '01', label: '双通道采集' },
  { code: '02', label: '五维可解释评分' },
  { code: '03', label: '人工确认闸门', highlight: true },
  { code: '04', label: '风控节奏发送' },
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

/** 高 DPI 舞台画布：精密对焦罗盘 + 纸飞机破空光弧 + 朱砂金尘 + 落印冲击波 */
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

    // 56 颗景深微尘：朱砂与暖金交替，保证昼夜主题下均有温润质感
    const particles: EmberParticle[] = Array.from({ length: 56 }, (_, i) => {
      const depth = 0.45 + ((i * 37) % 10) / 14
      return {
        x: ((i * 197.3) % 100) / 100 * width,
        y: ((i * 131.7) % 100) / 100 * height,
        vx: (((i * 23) % 11) - 5) * 0.03 * depth,
        vy: -(0.16 + ((i * 41) % 10) * 0.038) * depth,
        size: (1.0 + ((i * 19) % 7) * 0.34) * depth,
        alpha: 0.22 + ((i * 29) % 10) * 0.045,
        phase: (i * 1.13) % (Math.PI * 2),
        hot: i % 4 === 0,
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
      const minDim = Math.min(width, height)

      // 在朱砂方印「启」落定的瞬间触发双圈冲击波，并向外轻推附近微尘
      if (!shockTriggered && shockwaveAtRef.current !== null && now >= shockwaveAtRef.current) {
        shockTriggered = true
        waves.push(
          { bornAt: now, maxRadius: Math.max(width, height) * 0.44, duration: 920, lineWidth: 2.2 },
          { bornAt: now + 90, maxRadius: Math.max(width, height) * 0.32, duration: 760, lineWidth: 1.2 },
        )
        for (const p of particles) {
          const dx = p.x - cx
          const dy = p.y - cy
          const dist = Math.hypot(dx, dy) || 1
          if (dist < minDim * 0.48) {
            const impulse = (1 - dist / (minDim * 0.48)) * 3.1
            p.vx += (dx / dist) * impulse
            p.vy += (dy / dist) * impulse
          }
        }
      }

      ctx.clearRect(0, 0, width, height)

      // 1. 中心精密对焦罗盘：双层刻度环缓慢旋转并在前 0.9s 内优雅收敛对焦
      const focusK = Math.min(1, elapsed / 920)
      const focusEase = 1 - Math.pow(1 - focusK, 3)
      const outerR = minDim * (0.31 - 0.065 * focusEase)
      const innerR = outerR * 0.76
      const ringAlpha = Math.min(1, elapsed / 380) * (isDark ? 0.24 : 0.2)

      ctx.save()
      ctx.translate(cx, cy)

      // 外虚线精密环
      ctx.save()
      ctx.rotate(t * 0.14)
      ctx.strokeStyle = isDark ? `rgba(224, 96, 68, ${ringAlpha})` : `rgba(194, 58, 40, ${ringAlpha * 0.9})`
      ctx.lineWidth = 1
      ctx.setLineDash([4, 9])
      ctx.beginPath()
      ctx.arc(0, 0, outerR, 0, Math.PI * 2)
      ctx.stroke()
      ctx.restore()

      // 内刻度罗盘（36 刻度，4 主轴微长）
      ctx.save()
      ctx.rotate(-t * 0.09)
      ctx.setLineDash([])
      for (let i = 0; i < 36; i += 1) {
        const angle = (i / 36) * Math.PI * 2
        const major = i % 9 === 0
        const r0 = innerR - (major ? 7 : 3)
        const r1 = innerR + (major ? 4 : 2)
        ctx.strokeStyle = major
          ? isDark
            ? `rgba(244, 186, 126, ${ringAlpha * 1.45})`
            : `rgba(194, 58, 40, ${ringAlpha * 1.4})`
          : isDark
            ? `rgba(240, 224, 210, ${ringAlpha * 0.72})`
            : `rgba(92, 74, 58, ${ringAlpha * 0.65})`
        ctx.lineWidth = major ? 1.4 : 0.8
        ctx.beginPath()
        ctx.moveTo(Math.cos(angle) * r0, Math.sin(angle) * r0)
        ctx.lineTo(Math.cos(angle) * r1, Math.sin(angle) * r1)
        ctx.stroke()
      }
      ctx.restore()

      // 柔光氛围圈（呼吸）
      const breath = 0.92 + 0.08 * Math.sin(t * 2.2)
      const halo = ctx.createRadialGradient(0, 0, 0, 0, 0, outerR * 1.35 * breath)
      if (isDark) {
        halo.addColorStop(0, 'rgba(224, 74, 50, 0.22)')
        halo.addColorStop(0.45, 'rgba(217, 154, 78, 0.07)')
        halo.addColorStop(1, 'rgba(0, 0, 0, 0)')
      } else {
        halo.addColorStop(0, 'rgba(194, 58, 40, 0.13)')
        halo.addColorStop(0.48, 'rgba(217, 154, 78, 0.07)')
        halo.addColorStop(1, 'rgba(246, 240, 228, 0)')
      }
      ctx.fillStyle = halo
      ctx.beginPath()
      ctx.arc(0, 0, outerR * 1.35 * breath, 0, Math.PI * 2)
      ctx.fill()
      ctx.restore()

      // 2. 破空航迹弧线（0 - 950ms）：从左下优雅划向中心纸飞机
      if (elapsed < 1250) {
        const arcProgress = Math.min(1, elapsed / 680)
        const arcEase = 1 - Math.pow(1 - arcProgress, 3)
        const fadeOut = elapsed > 680 ? Math.max(0, 1 - (elapsed - 680) / 520) : 1
        const startX = width * 0.12
        const startY = height * 0.78
        const ctrlX = width * 0.34
        const ctrlY = height * 0.56
        const endX = cx
        const endY = cy - 72

        const steps = 42
        const maxSeg = Math.max(2, Math.floor(steps * arcEase))
        ctx.save()
        ctx.lineCap = 'round'
        for (let i = 1; i <= maxSeg; i += 1) {
          const u0 = (i - 1) / steps
          const u1 = i / steps
          const px0 = (1 - u0) * (1 - u0) * startX + 2 * (1 - u0) * u0 * ctrlX + u0 * u0 * endX
          const py0 = (1 - u0) * (1 - u0) * startY + 2 * (1 - u0) * u0 * ctrlY + u0 * u0 * endY
          const px1 = (1 - u1) * (1 - u1) * startX + 2 * (1 - u1) * u1 * ctrlX + u1 * u1 * endX
          const py1 = (1 - u1) * (1 - u1) * startY + 2 * (1 - u1) * u1 * ctrlY + u1 * u1 * endY
          const tailRatio = i / maxSeg
          const segAlpha = Math.pow(tailRatio, 2.2) * (isDark ? 0.72 : 0.62) * fadeOut
          ctx.strokeStyle = tailRatio > 0.78
            ? `rgba(244, 198, 122, ${segAlpha})`
            : isDark
              ? `rgba(228, 88, 58, ${segAlpha})`
              : `rgba(194, 58, 40, ${segAlpha})`
          ctx.lineWidth = 0.8 + tailRatio * 2.2
          ctx.beginPath()
          ctx.moveTo(px0, py0)
          ctx.lineTo(px1, py1)
          ctx.stroke()
        }
        ctx.restore()
      }

      // 3. 朱砂方印落定冲击波
      for (const w of waves) {
        const age = now - w.bornAt
        if (age < 0 || age > w.duration) continue
        const p = age / w.duration
        const ease = 1 - Math.pow(1 - p, 3)
        const radius = 24 + w.maxRadius * ease
        const alpha = (1 - p) * (1 - p) * (isDark ? 0.56 : 0.44)
        ctx.save()
        ctx.strokeStyle = isDark ? `rgba(236, 102, 70, ${alpha})` : `rgba(194, 58, 40, ${alpha})`
        ctx.lineWidth = w.lineWidth * (1 - p * 0.55)
        ctx.beginPath()
        ctx.arc(cx, cy, radius, 0, Math.PI * 2)
        ctx.stroke()
        ctx.restore()
      }

      // 4. 朱砂金尘微粒（带轻阻尼，响应冲击波）
      for (const p of particles) {
        p.vx *= 0.978
        p.vy = p.vy * 0.985 - 0.004 * p.depth
        p.x += p.vx + Math.sin(t * 0.9 + p.phase) * 0.14 * p.depth
        p.y += p.vy
        if (p.y < -12) {
          p.y = height + 12
          p.x = ((p.x + width * 0.37) % width + width) % width
        }
        if (p.x < -12) p.x = width + 12
        if (p.x > width + 12) p.x = -12

        const twinkle = 0.55 + 0.45 * Math.sin(t * 2.4 + p.phase * 2.3)
        const a = p.alpha * twinkle * (isDark ? 1 : 0.78)
        ctx.fillStyle = p.hot
          ? isDark
            ? `rgba(255, 209, 118, ${a})`
            : `rgba(206, 134, 48, ${a})`
          : isDark
            ? `rgba(228, 92, 64, ${a})`
            : `rgba(194, 58, 40, ${a * 0.92})`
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

/** OpenJob 每日启动页（朱砂启封 · 光刃启扉）
 *  设计约束：
 *  - 原生跟随当前「晨刊暖纸 / 绛夜深墨」主题，零黑/白闪屏割裂
 *  - 4 幕精密时序：纸飞机破空描边 → OPENJOB 衬线聚拢与朱砂方印「启」冲击波 → 四道闸门脉动 → 光刃劈幕 + 双扉启开 + 工作台立体推进
 *  - 全程 2.35s；点击任意处或按 Esc / Space / Enter 立即快进至光刃启扉，绝不拖延
 *  - prefers-reduced-motion 用户由 App 层直接跳过且 CSS 侧同样静态兜底 */
export function SplashScreen({ onRevealStart, onDone, replaying = false }: SplashScreenProps) {
  const isDark = useIsDarkTheme()
  const [phase, setPhase] = useState<'intro' | 'slash' | 'reveal'>('intro')
  const [stamped, setStamped] = useState(false)
  const shockwaveAtRef = useRef<number | null>(performance.now() + 860)
  const canvasRef = useCinematicCanvas(isDark, shockwaveAtRef)
  const onDoneRef = useRef(onDone)
  const onRevealStartRef = useRef(onRevealStart)
  onDoneRef.current = onDone
  onRevealStartRef.current = onRevealStart

  const editionDate = useMemo(() => formatEditionDate(), [])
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
      const slashDelay = fast ? 70 : 120
      const doorDuration = fast ? 420 : 580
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
    // 860ms：朱砂方印「启」敲下，触发落印震感与冲击波
    const tStamp = window.setTimeout(() => setStamped(true), 860)
    // 1660ms：自动触发光刃劈幕 → 双扉拉开 → 推入工作台
    const tReveal = window.setTimeout(() => triggerReveal(false), 1660)
    timersRef.current.push(tStamp, tReveal)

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
      className={`splash-root fixed inset-0 z-[200] select-none overflow-hidden ${isSlashing ? 'is-slashing' : ''} ${isRevealing ? 'is-revealing' : ''} ${stamped ? 'is-stamped' : ''}`}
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
          <span>数据本地自持</span>
        </div>
        <div className="splash-chrome splash-chrome-br">
          <span>{replaying ? '重播预览 · 点击或按 Esc 返回' : '点击任意处或按 Esc 立即进入'}</span>
        </div>
      </div>

      {/* 高 DPI 动态光尘与对焦罗盘画布 */}
      <canvas ref={canvasRef} aria-hidden className="splash-stage-canvas pointer-events-none absolute inset-0" />

      {/* 极细宣纸网格纹理（不刺眼，提升晨刊/仪器精密感） */}
      <div aria-hidden className="splash-paper-grid pointer-events-none absolute inset-0" />

      {/* 中央光刃：揭幕那一帧横贯全屏劈开双扉 */}
      <div aria-hidden className="splash-horizon-slash pointer-events-none" />

      {/* 中央核心舞台 */}
      <div className="splash-center relative z-10 flex h-full w-full flex-col items-center justify-center px-6">
        {/* 品牌矢量纸飞机徽标：先折痕描边 → 再实体弹簧充盈 → 揭幕瞬间沿右上 35° 破空疾飞 */}
        <div className="splash-emblem" aria-hidden>
          <div className="splash-emblem-halo" />
          <svg
            viewBox="0 0 512 512"
            className="splash-plane-svg h-[72px] w-[72px] sm:h-[82px] sm:w-[82px]"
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
            {/* 实体机身：弹簧充盈 */}
            <path
              className="splash-plane-fill"
              d="M50 254 446 76Q468 66 462 93L300 426Q291 445 272 426L217 291 64 273Q38 268 50 254Z"
              fill="url(#splashFlightGrad)"
            />
            {/* 外轮廓精雕描边 */}
            <path
              className="splash-plane-outline"
              d="M50 254 446 76Q468 66 462 93L300 426Q291 445 272 426L217 291 64 273Q38 268 50 254Z"
              stroke={isDark ? '#FFD599' : '#C23A28'}
              strokeWidth="12"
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

        {/* 文案与工序统一包层：揭幕瞬间整体清屏消散，不受子元素 animation fill-mode 压制 */}
        <div className="splash-copy-group flex flex-col items-center">
          {/* 晨刊超大字标：逐字由外向内聚拢落位 + 扫光 */}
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
                        '--char-delay': `${210 + Math.abs(offsetFromCenter) * 46}ms`,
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

          {/* 衬线品牌宣言 + 朱砂方印「启」 */}
          <div className="splash-motto-row mt-5 flex items-center justify-center gap-3.5">
            <p className="splash-motto">
              <span className="splash-motto-soft">AI 只建议，</span>
              <span className="splash-motto-strong">你拍板。</span>
            </p>
            <span className="splash-seal" aria-hidden>
              启
            </span>
          </div>

          {/* 四道工序精密光脉 */}
          <div className="splash-pipeline mt-7 flex flex-wrap items-center justify-center gap-y-2" aria-hidden>
            {PIPELINE_STEPS.map((step, idx) => (
              <div
                key={step.code}
                className={`splash-node ${'highlight' in step && step.highlight ? 'is-highlight' : ''}`}
                style={{ animationDelay: `${980 + idx * 105}ms` }}
              >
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
