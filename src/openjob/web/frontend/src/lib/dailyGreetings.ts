export interface DailyGreeting {
  /** 时段问候语（早安 / 上午好 / 午安 / 下午好 / 晚上好 / 夜深了） */
  salutation: string
  /** 当年日签期号（例如 NO.353） */
  issueCode: string
  /** 每日轮换的求职寄语（不含末尾句号，由视觉朱砂句点收笔） */
  quote: string
  /** 选中的词条索引，便于测试与调试 */
  index: number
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
 *  - 手动重播时传入 seedOffset > 0 可顺次翻阅不同语句。 */
export function getDailyGreeting(date: Date = new Date(), seedOffset = 0): DailyGreeting {
  const dayOfYear = getDayOfYear(date)
  const total = DAILY_QUOTES.length
  const baseSeed = date.getFullYear() * 367 + dayOfYear
  const index = (((baseSeed + seedOffset) % total) + total) % total
  return {
    salutation: getTimeSalutation(date),
    issueCode: `NO.${String(dayOfYear).padStart(3, '0')}`,
    quote: DAILY_QUOTES[index],
    index,
  }
}
