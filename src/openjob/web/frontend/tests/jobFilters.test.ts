import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import type { Job } from '@/hooks/useDashboard'
import { EMPTY_JOB_FILTERS, filterJobs, hasActiveJobFilters, hasInvalidSalaryRange } from '@/lib/jobFilters'

function makeJob(partial: Partial<Job>): Job {
  return {
    id: 'job-1',
    title: '产品经理',
    company: '星河科技',
    salary: '15-25K',
    city: '杭州',
    score: 82,
    status: 'ready',
    url: 'https://www.zhipin.com/job_detail/1.html',
    jd: '负责 AI 产品规划与数据分析',
    score_reason: '匹配度高',
    created_at: new Date().toISOString(),
    source_platform: 'boss',
    source_channel: 'search',
    source_channels: ['search'],
    ...partial,
  } as Job
}

describe('jobFilters', () => {
  it('detects active filters and inverted salary ranges', () => {
    assert.equal(hasActiveJobFilters(EMPTY_JOB_FILTERS), false)
    assert.equal(hasActiveJobFilters({ ...EMPTY_JOB_FILTERS, query: 'AI' }), true)
    assert.equal(hasInvalidSalaryRange({ ...EMPTY_JOB_FILTERS, salaryMin: '30', salaryMax: '20' }), true)
    assert.equal(hasInvalidSalaryRange({ ...EMPTY_JOB_FILTERS, salaryMin: '15', salaryMax: '25' }), false)
  })

  it('filters by keyword, score, channel, and salary overlap', () => {
    const jobs = [
      makeJob({ id: 'j1', title: 'AI 产品经理', jd: '负责大模型与 AI 产品规划', salary: '20-30K', score: 88, source_channels: ['search', 'recommendation'] }),
      makeJob({ id: 'j2', title: '运营专员', jd: '负责用户增长与活动策划', salary: '8-12K', score: 65, source_channels: ['search'] }),
      makeJob({ id: 'j3', title: '数据分析实习生', jd: '负责 SQL 报表与 BI 看板', salary: '面议', score: 80, source_channels: ['recommendation'] }),
    ]

    assert.deepEqual(filterJobs(jobs, { ...EMPTY_JOB_FILTERS, query: 'ai' }).map(j => j.id), ['j1'])
    assert.deepEqual(filterJobs(jobs, { ...EMPTY_JOB_FILTERS, minScore: '80' }).map(j => j.id), ['j1', 'j3'])
    assert.deepEqual(filterJobs(jobs, { ...EMPTY_JOB_FILTERS, sourceChannel: 'recommendation' }).map(j => j.id), ['j1', 'j3'])
    assert.deepEqual(filterJobs(jobs, { ...EMPTY_JOB_FILTERS, salaryMin: '15', salaryMax: '25' }).map(j => j.id), ['j1'])
    assert.deepEqual(filterJobs(jobs, { ...EMPTY_JOB_FILTERS, salaryMin: '30', salaryMax: '10' }), [])
  })
})
