import { EMPTY_JOB_FILTERS, type JobFilters } from '@/lib/jobFilters'

export interface SavedJobView {
  id: string
  name: string
  filters: JobFilters
  builtin?: boolean
}

export const SAVED_VIEWS_STORAGE_KEY = 'openjob-job-saved-views'
const MAX_CUSTOM_VIEWS = 12

export const PRESET_JOB_VIEWS: SavedJobView[] = [
  {
    id: 'preset-all',
    name: '全部岗位',
    filters: { ...EMPTY_JOB_FILTERS },
    builtin: true,
  },
  {
    id: 'preset-high-ready',
    name: '高分待投',
    filters: { ...EMPTY_JOB_FILTERS, status: 'ready', minScore: '80' },
    builtin: true,
  },
  {
    id: 'preset-sent',
    name: '已投待回复',
    filters: { ...EMPTY_JOB_FILTERS, status: 'sent' },
    builtin: true,
  },
  {
    id: 'preset-interview',
    name: '面试推进中',
    filters: { ...EMPTY_JOB_FILTERS, status: 'interview' },
    builtin: true,
  },
  {
    id: 'preset-error',
    name: '发送失败待救',
    filters: { ...EMPTY_JOB_FILTERS, status: 'error' },
    builtin: true,
  },
]

const FILTER_KEYS: Array<keyof JobFilters> = [
  'query',
  'minScore',
  'salaryMin',
  'salaryMax',
  'status',
  'createdWithin',
  'sourcePlatform',
  'sourceChannel',
  'education',
  'recruitmentType',
]

export function normalizeFilters(raw: Partial<JobFilters> | null | undefined): JobFilters {
  const out: JobFilters = { ...EMPTY_JOB_FILTERS }
  if (!raw || typeof raw !== 'object') return out
  for (const key of FILTER_KEYS) {
    const val = raw[key]
    out[key] = typeof val === 'string' ? val.trim() : ''
  }
  return out
}

export function filtersEqual(a: JobFilters, b: JobFilters): boolean {
  return FILTER_KEYS.every(key => (a[key] || '').trim() === (b[key] || '').trim())
}

export function loadCustomJobViews(rawJson?: string | null): SavedJobView[] {
  const text = rawJson !== undefined
    ? rawJson
    : (() => {
        try {
          return localStorage.getItem(SAVED_VIEWS_STORAGE_KEY)
        } catch {
          return null
        }
      })()
  if (!text) return []
  try {
    const parsed = JSON.parse(text)
    if (!Array.isArray(parsed)) return []
    const out: SavedJobView[] = []
    for (const item of parsed) {
      if (!item || typeof item !== 'object') continue
      const id = String((item as Record<string, unknown>).id || '').trim()
      const name = String((item as Record<string, unknown>).name || '').trim()
      if (!id || !name) continue
      out.push({
        id,
        name: name.slice(0, 24),
        filters: normalizeFilters((item as Record<string, unknown>).filters as Partial<JobFilters>),
        builtin: false,
      })
      if (out.length >= MAX_CUSTOM_VIEWS) break
    }
    return out
  } catch {
    return []
  }
}

export function upsertCustomJobView(
  existing: SavedJobView[],
  name: string,
  filters: JobFilters,
): SavedJobView[] {
  const cleanName = name.trim().slice(0, 24)
  if (!cleanName) return existing
  const normalized = normalizeFilters(filters)
  const hitIdx = existing.findIndex(v => v.name === cleanName)
  if (hitIdx >= 0) {
    return existing.map((v, i) => (i === hitIdx ? { ...v, filters: normalized } : v))
  }
  const next: SavedJobView = {
    id: `custom-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
    name: cleanName,
    filters: normalized,
    builtin: false,
  }
  return [next, ...existing].slice(0, MAX_CUSTOM_VIEWS)
}

export function persistCustomJobViews(views: SavedJobView[]): void {
  try {
    localStorage.setItem(SAVED_VIEWS_STORAGE_KEY, JSON.stringify(views))
  } catch {
    // Ignore quota/private-mode errors
  }
}
