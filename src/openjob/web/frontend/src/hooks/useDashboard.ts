import { useState, useEffect, useRef, useCallback } from 'react'
import { extractApiError } from '@/lib/api'

interface FunnelData {
  [key: string]: number
}

interface ActivityData {
  day: string
  action: string
  cnt: number
}

interface Job {
  id: string
  source_platform?: 'boss' | 'zhilian' | string
  source_job_id?: string | null
  source_keyword?: string | null
  source_city_code?: string | null
  title: string
  company: string
  salary: string
  city: string
  experience: string
  education?: string
  recruitment_type?: 'campus' | 'experienced' | 'unknown' | string
  jd: string
  score: number
  score_reason: string
  greeting: string
  status: string
  hr_name: string
  hr_title: string
  hr_active: string
  hr_avatar_path?: string | null
  hr_avatar_url?: string | null
  hr_messages?: number
  hr_last_at?: string | null
  company_size: string
  company_industry: string
  company_logo_path?: string | null
  company_logo_url?: string | null
  company_intro?: string | null
  company_intro_url?: string | null
  url: string
  created_at: string
  updated_at?: string
  deleted_at?: string | null
  deleted_reason?: string | null
  resume_path?: string
  last_error?: string
  greeting_fact_status?: string
  source_channel?: string
  source_channels?: string[]
  source_labels?: string[]
  reply_count?: number
  replied_at?: string | null
  last_reply_snippet?: string | null
  interview_at?: string | null
  closed_at?: string | null
  closed_reason?: string | null
}

interface TopCompany {
  company: string
  avg_score: number
  job_count: number
}

export interface WorkbenchTask {
  id: string
  mode: 'full' | 'collect' | 'rescore' | 'monitor' | 'deliver'
  label: string
  status: string
  logs: string[]
  error?: string
  deadline_at?: string
  stop_reason?: string
  stop_requested: boolean
  metrics?: Record<string, number>
  progress?: CollectionProgress
}

export interface CollectionPlatformProgress {
  status: string
  new: number
  target: number | null
  percent?: number | null
  seen?: number
  duplicate?: number
  filtered?: number
  parse_failed?: number
  save_failed?: number
  keyword?: string
  city?: string
  page?: number
  max_pages?: number
  phase?: string
  reason_code?: string
  message?: string
  current_source?: string
  sources?: Record<string, {
    label?: string
    status?: string
    seen?: number
    new?: number
    duplicate?: number
    filtered?: number
    parse_failed?: number
    reason_code?: string
  }>
  source_results?: Record<string, { status?: string; reason_code?: string; message?: string }>
}

export interface CollectionProgress {
  run_id?: string
  outcome?: string
  current_platform?: string
  platform_index?: number
  platform_total?: number
  platforms?: Record<string, CollectionPlatformProgress>
  collected_job_ids?: string[]
}

export interface ScheduledCollectionRun {
  schedule_date: string
  schedule_time: string
  status: 'claimed' | 'running' | 'completed' | 'failed' | 'stopped' | 'skipped' | string
  reason: string
  task_id?: string | null
  new_jobs_count: number
  high_score_count: number
  created_at?: string
  finished_at?: string | null
}

export interface ScheduledCollectionSummary {
  enabled: boolean
  next_run_at: string | null
  today_executed: number
  last_run: ScheduledCollectionRun | null
  last_skip_reason: string
  pause_today: boolean
  times: string[]
}

export interface WorkbenchData {
  funnel: FunnelData
  funnel_today: FunnelData
  pending_confirmation: Job[]
  pending_greetings: Job[]
  send_errors: Job[]
  needs_resume: Job[]
  send_quota: { daily_limit: number; sent: number; remaining: number; exhausted: boolean }
  today_day_off?: boolean
  delivery_aging?: {
    approved_total: number
    approved_overdue_7d: number
    stale_total: number
    pending_replies: number
  }
  task: WorkbenchTask | null
  last_task: WorkbenchTask | null
  scheduled_collection: ScheduledCollectionSummary
}

interface HistoryDetailPayload {
  schema: string
  hr_question: string
  ai_reply: string
  system_reason?: string
  conversation_tail?: Array<{
    sender: string
    text: string
  }>
}

interface HistoryItem {
  id: number
  job_id: string
  action: string
  detail: string
  detail_payload?: HistoryDetailPayload
  created_at: string
  company: string
  title: string
  resume_path?: string
  resolved?: boolean
}

const emptyWorkbench: WorkbenchData = {
  funnel: {},
  funnel_today: {},
  pending_confirmation: [],
  pending_greetings: [],
  send_errors: [],
  needs_resume: [],
  send_quota: { daily_limit: 30, sent: 0, remaining: 30, exhausted: false },
  task: null,
  last_task: null,
  scheduled_collection: {
    enabled: false,
    next_run_at: null,
    today_executed: 0,
    last_run: null,
    last_skip_reason: '',
    pause_today: false,
    times: [],
  },
}

type DashboardDataScope = 'workbench' | 'jobs' | 'monitor' | 'all'

export function useDashboard(scope: DashboardDataScope = 'all') {
  const [workbench, setWorkbench] = useState<WorkbenchData>(emptyWorkbench)
  const [history, setHistory] = useState<HistoryItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [refreshing, setRefreshing] = useState(false)
  const [lastRefreshedAt, setLastRefreshedAt] = useState<Date | null>(null)
  const refreshingRef = useRef(false)
  const pendingForceRef = useRef(false)
  const abortRef = useRef<AbortController | null>(null)
  const mountedRef = useRef(true)

  const fetchAll = useCallback(async (force = false) => {
    if (refreshingRef.current) {
      if (force) pendingForceRef.current = true
      return
    }
    refreshingRef.current = true
    setRefreshing(true)
    const controller = new AbortController()
    abortRef.current = controller
    try {
      const needsWorkbench = scope === 'all' || scope === 'workbench'
      const needsHistory = scope === 'all' || scope === 'monitor'
      const fetchOptions: RequestInit = { cache: 'no-store', signal: controller.signal }
      const [workbenchRes, historyRes] = await Promise.all([
        needsWorkbench ? fetch('/api/workbench', fetchOptions) : Promise.resolve(null),
        needsHistory ? fetch('/api/history?limit=50&include_unresolved=1', fetchOptions) : Promise.resolve(null),
      ])
      if (workbenchRes && !workbenchRes.ok) {
        const errPayload = await workbenchRes.json().catch(() => ({}))
        throw new Error(extractApiError(errPayload, `控制台数据请求失败（HTTP ${workbenchRes.status}）`))
      }
      if (historyRes && !historyRes.ok) {
        const errPayload = await historyRes.json().catch(() => ({}))
        throw new Error(extractApiError(errPayload, `历史记录请求失败（HTTP ${historyRes.status}）`))
      }
      const [workbenchData, historyData] = await Promise.all([
        workbenchRes ? workbenchRes.json() : Promise.resolve(undefined),
        historyRes ? historyRes.json() : Promise.resolve(undefined),
      ])

      if (!mountedRef.current) return
      if (workbenchData && typeof workbenchData === 'object' && Array.isArray(workbenchData.pending_confirmation)) {
        setWorkbench(workbenchData)
      }
      if (Array.isArray(historyData)) setHistory(historyData)
      setLastRefreshedAt(new Date())
      setError('')
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') return
      if (!mountedRef.current) return
      console.error('Failed to fetch dashboard data:', err)
      setError(err instanceof Error ? err.message : '无法读取本地控制台数据')
    } finally {
      refreshingRef.current = false
      if (mountedRef.current) {
        setRefreshing(false)
        setLoading(false)
      }
      if (pendingForceRef.current && mountedRef.current) {
        pendingForceRef.current = false
        void fetchAll(false)
      }
    }
  }, [scope])

  const startTask = useCallback(async (mode: 'full' | 'collect' | 'rescore' | 'monitor' | 'deliver', options?: Record<string, unknown>) => {
    const res = await fetch('/api/workbench/task', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode, ...(options ? { options } : {}) }),
    })
    if (!res.ok) {
      const data = await res.json().catch(() => ({}))
      const details = Array.isArray(data.messages) ? data.messages.map(String).filter(Boolean).join('；') : ''
      throw new Error([extractApiError(data, '启动失败'), details].filter(Boolean).join('：'))
    }
    const task = await res.json() as WorkbenchTask
    setWorkbench(prev => ({ ...prev, task, last_task: task }))
    void fetchAll(true)
    return task
  }, [fetchAll])

  const stopTask = useCallback(async (taskId: string) => {
    const res = await fetch(`/api/workbench/task/${taskId}/stop`, { method: 'POST' })
    if (!res.ok) {
      const data = await res.json().catch(() => ({}))
      throw new Error(extractApiError(data, '停止失败'))
    }
    const task = await res.json() as WorkbenchTask
    setWorkbench(prev => ({ ...prev, task, last_task: task }))
    void fetchAll(true)
    return task
  }, [fetchAll])

  useEffect(() => {
    mountedRef.current = true
    void fetchAll()
    const interval = window.setInterval(() => { void fetchAll() }, 5000)
    return () => {
      mountedRef.current = false
      window.clearInterval(interval)
      abortRef.current?.abort()
    }
  }, [fetchAll])

  return {
    workbench,
    history,
    loading,
    error,
    refreshing,
    lastRefreshedAt,
    refresh: fetchAll,
    startTask,
    stopTask,
  }
}

export type { FunnelData, ActivityData, Job, TopCompany, HistoryDetailPayload, HistoryItem }
