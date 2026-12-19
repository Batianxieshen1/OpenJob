export type ConfigSectionKey =
  | 'profile'
  | 'search'
  | 'ai'
  | 'browser'
  | 'collection_schedule'
  | 'scoring'
  | 'collection'
  | 'monitor'
  | 'follow_up'
  | 'dedup'
  | 'appearance'

export interface ConfigSectionMeta {
  key: ConfigSectionKey
  label: string
  group: 'basic' | 'advanced'
  keywords: string[]
}

export const CONFIG_SECTIONS: ConfigSectionMeta[] = [
  {
    key: 'profile',
    label: '简历与个人信息',
    group: 'basic',
    keywords: ['简历', '底稿', '素材', '个人', '学历', '实习', '管培', '排除关键词', '黑名单', 'jd', 'resume'],
  },
  {
    key: 'search',
    label: '搜索范围',
    group: 'basic',
    keywords: ['关键词', '城市', '职位', '搜索', '平台', 'boss', '智联', '51job', '前程无忧', '推荐页', '薪资'],
  },
  {
    key: 'ai',
    label: 'AI 连接',
    group: 'basic',
    keywords: ['ai', 'key', 'api', '模型', 'deepseek', 'claude', 'anthropic', '豆包', '火山方舟', 'openai', '测试连接'],
  },
  {
    key: 'browser',
    label: '浏览器',
    group: 'basic',
    keywords: ['chrome', 'edge', '浏览器', '调试', '端口', '启动', 'cdp', 'profile'],
  },
  {
    key: 'collection_schedule',
    label: '定时采集',
    group: 'advanced',
    keywords: ['定时', '计划', '任务', '闹钟', '工作日', '每天', '自动采集', '暂停', 'schedule'],
  },
  {
    key: 'scoring',
    label: '评分阈值',
    group: 'advanced',
    keywords: ['评分', '分数', '阈值', '过滤', '过线', '门槛', 'score'],
  },
  {
    key: 'collection',
    label: '节奏与安全',
    group: 'advanced',
    keywords: ['每日上限', '额度', '发送窗口', '时间窗', '频率', '冷却', '间隔', '倍率', '风控', '安全', '页数', 'throttle'],
  },
  {
    key: 'monitor',
    label: '回复监测',
    group: 'advanced',
    keywords: ['监测', '回复', '轮询', '通知', '桌面提醒', 'monitor'],
  },
  {
    key: 'follow_up',
    label: '自动跟进',
    group: 'advanced',
    keywords: ['跟进', '追问', '间隔', '天数', 'follow'],
  },
  {
    key: 'dedup',
    label: '去重与历史',
    group: 'advanced',
    keywords: ['去重', '历史', '重复', '文件', 'dedup', 'history'],
  },
  {
    key: 'appearance',
    label: '外观与开机画面',
    group: 'advanced',
    keywords: ['外观', '开机', '启动页', '动画', '寄语', '日签', '问候', '励志', '主题', 'splash', 'greeting'],
  },
]

export function matchConfigSections(query: string): Set<ConfigSectionKey> {
  const tokens = query
    .trim()
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)

  if (tokens.length === 0) {
    return new Set(CONFIG_SECTIONS.map(section => section.key))
  }

  const matched = new Set<ConfigSectionKey>()
  for (const section of CONFIG_SECTIONS) {
    const groupText = section.group === 'basic' ? '基础 必填' : '高级 进阶 可选'
    const haystack = `${section.label} ${section.key} ${groupText} ${section.keywords.join(' ')}`.toLowerCase()
    if (tokens.every(token => haystack.includes(token))) {
      matched.add(section.key)
    }
  }
  return matched
}
