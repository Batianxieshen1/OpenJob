import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { formatUtcTime, parseUtc } from '@/lib/datetime'

describe('datetime helpers', () => {
  it('parses naive SQLite CURRENT_TIMESTAMP strings as UTC', () => {
    const parsed = parseUtc('2026-12-17 06:10:00')
    assert.ok(parsed !== null)
    assert.equal(parsed.toISOString(), '2026-12-17T06:10:00.000Z')
  })

  it('preserves explicit ISO offsets and rejects invalid dates', () => {
    const withOffset = parseUtc('2026-12-17T14:10:00+08:00')
    assert.equal(withOffset?.toISOString(), '2026-12-17T06:10:00.000Z')
    assert.equal(parseUtc(''), null)
    assert.equal(parseUtc('not-a-date'), null)
    assert.equal(formatUtcTime('not-a-date'), 'not-a-date')
  })
})
