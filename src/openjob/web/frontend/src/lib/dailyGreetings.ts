export interface DailyGreeting {
  /** 时段问候语（早安 / 上午好 / 午安 / 下午好 / 晚上好 / 夜深了） */
  salutation: string
  /** 当年日签期号（例如 NO.353） */
  issueCode: string
  /** 每日轮换的求职寄语（不含末尾句号，由视觉朱砂句点收笔） */
  quote: string
  /** 选中的词条索引，便于测试与调试 */
  index: number
  /** 是否来自用户自定义语库 */
  isCustom?: boolean
}

export type SplashMode = 'daily' | 'off'

export interface SplashPrefs {
  /** 开机画面显示模式：daily=每天首次打开播放一次；off=关闭自动播放（仍可手动重播） */
  mode: SplashMode
  /** 用户自定义的每日寄语列表（每行一句） */
  customQuotes: string[]
  /** 为 true 且存在自定义寄语时，仅轮播用户自己的句子；否则与内置 36 句一起轮播 */
  customOnly: boolean
}

export const SPLASH_PREFS_STORAGE_KEY = 'openjob-splash-prefs'

export const DEFAULT_SPLASH_PREFS: SplashPrefs = {
  mode: 'daily',
  customQuotes: [],
  customOnly: false,
}

/** 36 句 OpenJob 晨刊日签：克制、清醒、温暖、零说教，连续一个多月每天不重样 */
export const DAILY_QUOTES: readonly string[] = [
  '好的机会不靠海投撞见，靠一次清醒的筛选',
  '慢一点没关系，把精力留给真正值得聊的团队',
  '已读不回只是筛选的噪音，不是对你的定义',
  '今天不必追所有岗位，挑最契合的那几个',
  '每一次认真改写简历，都是在梳理自己的底气',
  '求职是双向选择，你同样在面试未来的同行者',
  '把重复的琐碎交给机器，把笃定的判断留给自己',
  '没拿到回音的日子里，你的积累也在悄悄算数',
  '不必迎合每份 JD，只需让对的人一眼认出你',
  '与其焦虑未知的面试，不如先把今天的三份备好',
  '每一次复盘都在缩小运气的影响，放大实力的权重',
  '沉住气，真正契合的岗位值得多等几个工作日',
  '你走过的弯路和项目，都会在某个问题里接住你',
  '少一点自我怀疑，多一次直奔核心的表达',
  '节奏握在自己手里，求职就不会变成消耗战',
  '今天只做两件事：看清去处，讲清做过的成绩',
  '拒绝并不代表不够好，只是彼此坐标刚好错位',
  '好消息常常来得安静，在某个照常推进的下午',
  '先把自己安顿好，再去认真挑选下一段旅程',
  '投出去的不只是文档，是你认真生活的证据',
  '不必和别人的时间表赛跑，你的 Offer 自有花期',
  '把每场对话当成平等交流，而不是单向考场',
  '在信息嘈杂的招聘季，清醒本身就是稀缺竞争力',
  '高分岗位不在数量多，而在按下确认时的笃定',
  '偶尔停下来喝口水，节奏稳的人往往走得更远',
  '别忘了肯定自己，持续行动本身就很了不起',
  '真正欣赏你的团队，看重思考，不只是完美履历',
  '删繁就简，把最锋利的经历放在第一眼的位置',
  '所有看似平静的复盘，都在为那通来电铺路',
  '不盲投、不内耗，让每一次发出都有理有据',
  '你比一页简历能写下的内容，要立体和强大得多',
  '风大时稳住舵，把注意力放回当下可控的一小步',
  '愿今天的收件箱里，藏着一份让你舒展眉头的邀约',
  '每一次真诚沟通，都在把你拉近更合拍的下一站',
  '保持好奇，也保持挑剔，去配得上热爱的岗位',
  '新的一页已展开，愿今天合适的岗位更快找到你',
] as const

/** 按行清洗用户自定义寄语：去空白、去末尾多余句号、去重并限制合理条数与单句长度 */
export function parseCustomQuotes(rawText: string): string[] {
  const seen = new Set<string>()
  const out: string[] = []
  for (const line of String(rawText || '').split(/\r?\n/)) {
    const cleaned = line.trim().replace(/[。\.]+$/u, '').trim()
    if (!cleaned) continue
    const capped = cleaned.slice(0, 48)
    if (seen.has(capped)) continue
    seen.add(capped)
    out.push(capped)
    if (out.length >= 60) break
  }
  return out
}

export function normalizeSplashPrefs(raw: unknown): SplashPrefs {
  if (!raw || typeof raw !== 'object') return { ...DEFAULT_SPLASH_PREFS }
  const obj = raw as Record<string, unknown>
  const mode: SplashMode = obj.mode === 'off' ? 'off' : 'daily'
  const customQuotes = Array.isArray(obj.customQuotes)
    ? parseCustomQuotes(obj.customQuotes.map(item => String(item ?? '')).join('\n'))
    : []
  const customOnly = Boolean(obj.customOnly)
  return { mode, customQuotes, customOnly }
}

export function loadSplashPrefs(): SplashPrefs {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return { ...DEFAULT_SPLASH_PREFS }
    const raw = window.localStorage.getItem(SPLASH_PREFS_STORAGE_KEY)
    if (!raw) return { ...DEFAULT_SPLASH_PREFS }
    return normalizeSplashPrefs(JSON.parse(raw))
  } catch {
    return { ...DEFAULT_SPLASH_PREFS }
  }
}

export function saveSplashPrefs(prefs: SplashPrefs): SplashPrefs {
  const normalized = normalizeSplashPrefs(prefs)
  try {
    if (typeof window !== 'undefined' && window.localStorage) {
      window.localStorage.setItem(SPLASH_PREFS_STORAGE_KEY, JSON.stringify(normalized))
    }
  } catch {
    /* 浏览器禁用 localStorage 时静默忽略 */
  }
  return normalized
}

/** 计算当前生效的寄语池 */
export function getEffectiveQuotePool(prefs: SplashPrefs = DEFAULT_SPLASH_PREFS): {
  quotes: readonly string[]
  customCount: number
} {
  const custom = prefs.customQuotes || []
  if (custom.length > 0 && prefs.customOnly) {
    return { quotes: custom, customCount: custom.length }
  }
  if (custom.length > 0) {
    return { quotes: [...custom, ...DAILY_QUOTES], customCount: custom.length }
  }
  return { quotes: DAILY_QUOTES, customCount: 0 }
}

/** 按本地小时返回自然克制的时段问候 */
export function getTimeSalutation(date: Date = new Date()): string {
  const hour = date.getHours()
  if (hour >= 5 && hour < 9) return '早安'
  if (hour >= 9 && hour < 12) return '上午好'
  if (hour >= 12 && hour < 14) return '午安'
  if (hour >= 14 && hour < 18) return '下午好'
  if (hour >= 18 && hour < 22) return '晚上好'
  return '夜深了'
}

/** 计算给定日期在当年是第几天（1..366），使用本地日历日避免 UTC 跨日偏移 */
export function getDayOfYear(date: Date = new Date()): number {
  const start = new Date(date.getFullYear(), 0, 1)
  const current = new Date(date.getFullYear(), date.getMonth(), date.getDate())
  return Math.floor((current.getTime() - start.getTime()) / 86400000) + 1
}

/** 获取当日晨刊问候与日签：
 *  - 同一天自然打开始终得到同一句「今日专属日签」；
 *  - 跨年与连续多日平滑轮换，连续 36 天零重复；
 *  - 若用户配置了自定义寄语，自动合并或优先展示；
 *  - 手动重播时传入 seedOffset > 0 可顺次翻阅不同语句。 */
export function getDailyGreeting(
  date: Date = new Date(),
  seedOffset = 0,
  prefs?: SplashPrefs,
): DailyGreeting {
  const dayOfYear = getDayOfYear(date)
  const resolvedPrefs = prefs ?? loadSplashPrefs()
  const { quotes, customCount } = getEffectiveQuotePool(resolvedPrefs)
  const total = quotes.length
  const baseSeed = date.getFullYear() * 367 + dayOfYear
  const index = (((baseSeed + seedOffset) % total) + total) % total
  return {
    salutation: getTimeSalutation(date),
    issueCode: `NO.${String(dayOfYear).padStart(3, '0')}`,
    quote: quotes[index],
    index,
    isCustom: index < customCount,
  }
}
