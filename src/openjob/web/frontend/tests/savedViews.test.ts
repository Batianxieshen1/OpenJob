import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { EMPTY_JOB_FILTERS } from '@/lib/jobFilters'
import {
  PRESET_JOB_VIEWS,
  filtersEqual,
  loadCustomJobViews,
  upsertCustomJobView,
} from '@/lib/savedViews'

describe('savedViews', () => {
  it('matches filters with trimmed equivalence', () => {
    const a = { ...EMPTY_JOB_FILTERS, status: 'ready', minScore: '80 ' }
    const b = { ...EMPTY_JOB_FILTERS, status: 'ready', minScore: '80' }
    assert.equal(filtersEqual(a, b), true)
    assert.equal(filtersEqual(a, PRESET_JOB_VIEWS[0].filters), false)
  })

  it('upserts custom views without duplicates and parses stored JSON safely', () => {
    const first = upsertCustomJobView([], '杭州AI高分', { ...EMPTY_JOB_FILTERS, query: 'AI', minScore: '85' })
    assert.equal(first.length, 1)
    assert.equal(first[0].name, '杭州AI高分')

    const updated = upsertCustomJobView(first, '杭州AI高分', { ...EMPTY_JOB_FILTERS, query: 'Agent', minScore: '88' })
    assert.equal(updated.length, 1)
    assert.equal(updated[0].filters.query, 'Agent')

    const loaded = loadCustomJobViews(JSON.stringify(updated))
    assert.equal(loaded.length, 1)
    assert.equal(loaded[0].filters.minScore, '88')

    assert.deepEqual(loadCustomJobViews('broken-json{'), [])
  })
})
