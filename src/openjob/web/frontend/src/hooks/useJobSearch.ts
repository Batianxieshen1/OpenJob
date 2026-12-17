import { useCallback, useEffect, useState } from 'react'
import type { Job } from '@/hooks/useDashboard'
import { hasInvalidSalaryRange, useDebouncedValue, type JobFilters } from '@/lib/jobFilters'
import { extractApiError } from '@/lib/api'

interface JobSearchResponse {
  items: Job[]
  total: number
  all_total: number
  filtered_total?: number
  limit: number
  offset: number
}

export type JobSortKey = 'salary' | 'education' | 'score' | 'status' | 'hr_active' | 'created_at'
export type JobSortOrder = 'asc' | 'desc'

export function useJobSearch(
  filters: JobFilters,
  page: number,
  pageSize: number,
  sortBy: JobSortKey = 'created_at',
  sortOrder: JobSortOrder = 'desc',
) {
  const debouncedQuery = useDebouncedValue(filters.query, 250)
  const [items, setItems] = useState<Job[]>([])
  const [total, setTotal] = useState(0)
  const [allTotal, setAllTotal] = useState(0)
  const [filteredTotal, setFilteredTotal] = useState<number | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)

  useEffect(() => {
    if (hasInvalidSalaryRange(filters)) {
      setItems([])
      setTotal(0)
      setFilteredTotal(0)
      setLoading(false)
      setError('')
      return
    }

    const controller = new AbortController()
    const params = new URLSearchParams({
      limit: String(pageSize),
      offset: String(page * pageSize),
    })
    if (debouncedQuery.trim()) params.set('q', debouncedQuery.trim())
    if (filters.minScore) params.set('min_score', filters.minScore)
    if (filters.salaryMin) params.set('salary_min', filters.salaryMin)
    if (filters.salaryMax) params.set('salary_max', filters.salaryMax)
    if (filters.status) params.set('status', filters.status)
    if (filters.createdWithin) params.set('created_within', filters.createdWithin)
    if (filters.sourcePlatform) params.set('source_platform', filters.sourcePlatform)
    if (filters.sourceChannel) params.set('source_channel', filters.sourceChannel)
    if (filters.education) params.set('education', filters.education)
    if (filters.recruitmentType) params.set('recruitment_type', filters.recruitmentType)
    params.set('sort_by', sortBy)
    params.set('sort_order', sortOrder)

    setLoading(true)
    fetch(`/api/jobs/search?${params.toString()}`, { cache: 'no-store', signal: controller.signal })
      .then(async response => {
        const data = await response.json().catch(() => null)
        if (!response.ok) throw new Error(extractApiError(data, '岗位筛选失败'))
        return data as JobSearchResponse
      })
      .then(data => {
        setItems(Array.isArray(data.items) ? data.items : [])
        setTotal(Number(data.total) || 0)
        setAllTotal(Number(data.all_total) || 0)
        setFilteredTotal(typeof data.filtered_total === 'number' ? data.filtered_total : null)
        setError('')
      })
      .catch(cause => {
        if (cause instanceof DOMException && cause.name === 'AbortError') return
        setError(cause instanceof Error ? cause.message : '岗位筛选失败')
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })

    return () => controller.abort()
  }, [debouncedQuery, filters.minScore, filters.salaryMin, filters.salaryMax, filters.status, filters.createdWithin, filters.sourcePlatform, filters.sourceChannel, filters.education, filters.recruitmentType, page, pageSize, sortBy, sortOrder, revision])

  const refresh = useCallback(() => setRevision(value => value + 1), [])

  return { items, total, allTotal, filteredTotal, loading, error, refresh }
}
