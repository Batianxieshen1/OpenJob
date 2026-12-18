export type CommandGroup = 'navigation' | 'action' | 'job'

export interface CommandItem {
  id: string
  group: CommandGroup
  title: string
  subtitle?: string
  keywords?: string[]
  shortcut?: string
  route?: string
  actionId?: 'toggle-theme' | 'open-onboarding' | 'replay-splash'
  jobId?: string
  badge?: string
}

export const STATIC_COMMANDS: CommandItem[] = [
  {
    id: 'nav-dashboard',
    group: 'navigation',
    title: '前往工作台',
    subtitle: '今日待办、自动化控制与近 7 日趋势',
    keywords: ['dashboard', 'home', 'gzt', '首页', '工作台', '采集'],
    route: '/',
  },
  {
    id: 'nav-jobs',
    group: 'navigation',
    title: '前往岗位池',
    subtitle: '筛选、评分、批量管理全部已采集岗位',
    keywords: ['jobs', 'pool', 'gwc', '岗位池', '职位', '搜索'],
    route: '/jobs',
  },
  {
    id: 'nav-confirm',
    group: 'navigation',
    title: '前往投递确认',
    subtitle: '人工拍板分拣与安全队列投递',
    keywords: ['confirm', 'queue', 'tdqr', '确认', '投递', '分拣'],
    route: '/confirm',
  },
  {
    id: 'nav-resume',
    group: 'navigation',
    title: '前往简历工作台',
    subtitle: '按 JD 定向改写、逐块 Diff 审阅与导出',
    keywords: ['resume', 'cv', 'jl', '简历', '定制', '导出'],
    route: '/resume',
  },
  {
    id: 'nav-stats',
    group: 'navigation',
    title: '前往市场分析',
    subtitle: '薪资分布、城市与技能词频统计',
    keywords: ['stats', 'market', 'scfx', '统计', '市场', '图表'],
    route: '/stats',
  },
  {
    id: 'nav-monitor',
    group: 'navigation',
    title: '前往监测执行',
    subtitle: 'HR 回复监测、运行记录与 SSE 实时日志',
    keywords: ['monitor', 'logs', 'jczx', '监测', '日志', '运行'],
    route: '/monitor',
  },
  {
    id: 'nav-inbox',
    group: 'navigation',
    title: '前往回复工作台',
    subtitle: '关联未匹配会话并生成回复草稿',
    keywords: ['inbox', 'reply', 'hf', '回复', '会话', 'HR'],
    route: '/inbox',
  },
  {
    id: 'nav-config',
    group: 'navigation',
    title: '前往系统配置',
    subtitle: '求职画像、AI 连接、浏览器与节奏安全',
    keywords: ['config', 'settings', 'pz', '配置', '设置', 'API', '浏览器'],
    route: '/config',
  },
  {
    id: 'act-jobs-error',
    group: 'action',
    title: '查看发送失败的岗位',
    subtitle: '直达岗位池并筛选状态为「发送失败」',
    keywords: ['error', 'failed', '失败', '重试', '异常'],
    route: '/jobs?status=error',
  },
  {
    id: 'act-weekly-report',
    group: 'action',
    title: '查看求职周报并归档',
    subtitle: '预览上周漏斗环比、待办清单与 Markdown 归档',
    keywords: ['weekly', 'report', 'zhoubao', '周报', '复盘', 'obsidian'],
    route: '/stats?tab=weekly',
  },
  {
    id: 'act-greeting-insights',
    group: 'action',
    title: '查看招呼语风格洞察',
    subtitle: '按字数与结尾句式对比 HR 回复率',
    keywords: ['greeting', 'style', '招呼语', '回复率', '话术'],
    route: '/stats?tab=greeting',
  },
  {
    id: 'act-doctor-check',
    group: 'action',
    title: '系统一键体检（doctor）',
    subtitle: '检查浏览器连接、AI 配置、数据库与风控锁状态',
    keywords: ['doctor', 'health', 'tijian', '体检', '诊断', '排障'],
    route: '/monitor',
  },
  {
    id: 'act-config-schedule',
    group: 'action',
    title: '配置定时采集计划',
    subtitle: '直达系统配置 → 定时采集（可选）',
    keywords: ['schedule', 'cron', '定时', '计划任务'],
    route: '/config?section=collection_schedule',
  },
  {
    id: 'act-toggle-theme',
    group: 'action',
    title: '切换晨刊 / 绛夜主题',
    subtitle: '在浅色与深色界面之间即时切换',
    keywords: ['theme', 'dark', 'light', '主题', '深色', '浅色', '夜间'],
    actionId: 'toggle-theme',
  },
  {
    id: 'act-onboarding',
    group: 'action',
    title: '打开新手设置向导',
    subtitle: '重新检查浏览器、AI 连接与简历底稿',
    keywords: ['help', 'onboarding', 'wizard', '向导', '帮助', '引导'],
    actionId: 'open-onboarding',
  },
  {
    id: 'act-replay-splash',
    group: 'action',
    title: '重播今日开屏动画',
    subtitle: '再次播放「朱砂启封 · 光刃启扉」入场动画',
    keywords: ['splash', 'intro', 'boot', '开屏', '启动页', '动画', '重播'],
    actionId: 'replay-splash',
  },
]

export function filterCommands(items: CommandItem[], query: string): CommandItem[] {
  const tokens = query
    .trim()
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)
  if (!tokens.length) return items
  return items.filter(item => {
    const haystack = [
      item.title,
      item.subtitle || '',
      item.badge || '',
      ...(item.keywords || []),
    ]
      .join(' ')
      .toLowerCase()
    return tokens.every(token => haystack.includes(token))
  })
}
