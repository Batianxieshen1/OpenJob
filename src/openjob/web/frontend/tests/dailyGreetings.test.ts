import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import {
  DAILY_QUOTES,
  getDailyGreeting,
  getDayOfYear,
  getEffectiveQuotePool,
  getTimeSalutation,
  parseCustomQuotes,
} from '@/lib/dailyGreetings'

describe('dailyGreetings', () => {
  it('returns distinct time-of-day salutations across all 24 hours', () => {
    assert.equal(getTimeSalutation(new Date(2026, 5, 1, 6, 30)), '早安')
    assert.equal(getTimeSalutation(new Date(2026, 5, 1, 10, 0)), '上午好')
    assert.equal(getTimeSalutation(new Date(2026, 5, 1, 12, 45)), '午安')
    assert.equal(getTimeSalutation(new Date(2026, 5, 1, 15, 20)), '下午好')
    assert.equal(getTimeSalutation(new Date(2026, 5, 1, 19, 10)), '晚上好')
    assert.equal(getTimeSalutation(new Date(2026, 5, 1, 23, 5)), '夜深了')
    assert.equal(getTimeSalutation(new Date(2026, 5, 1, 3, 40)), '夜深了')
  })

  it('produces deterministic daily quotes with no repeats across a full cycle', () => {
    const d1 = new Date(2026, 11, 19, 9, 0)
    const d1Later = new Date(2026, 11, 19, 20, 0)
    assert.equal(getDailyGreeting(d1).quote, getDailyGreeting(d1Later).quote)
    assert.equal(getDailyGreeting(d1).issueCode, `NO.${String(getDayOfYear(d1)).padStart(3, '0')}`)

    const seen = new Set<string>()
    for (let day = 0; day < DAILY_QUOTES.length; day += 1) {
      const d = new Date(2026, 0, 1 + day, 10, 0)
      seen.add(getDailyGreeting(d).quote)
    }
    assert.equal(seen.size, DAILY_QUOTES.length)
  })

  it('cycles to fresh quotes when replay offset advances and keeps quotes concise', () => {
    const today = new Date(2026, 11, 19, 10, 0)
    const first = getDailyGreeting(today, 0)
    const next = getDailyGreeting(today, 1)
    assert.notEqual(first.quote, next.quote)
    assert.ok(DAILY_QUOTES.length >= 30)
    for (const q of DAILY_QUOTES) {
      assert.ok(q.length >= 10 && q.length <= 28, `Quote length out of ideal display range: ${q}`)
    }
  })

  it('parses custom quotes cleanly and supports custom-only or mixed rotation', () => {
    const parsed = parseCustomQuotes('  专注当下。\n\n专注当下\n保持节奏...\n')
    assert.deepEqual(parsed, ['专注当下', '保持节奏'])

    const mixed = getEffectiveQuotePool({ mode: 'daily', customQuotes: parsed, customOnly: false })
    assert.equal(mixed.quotes.length, DAILY_QUOTES.length + 2)
    assert.equal(mixed.customCount, 2)

    const onlyCustom = getEffectiveQuotePool({ mode: 'daily', customQuotes: parsed, customOnly: true })
    assert.deepEqual(onlyCustom.quotes, parsed)

    const picked = getDailyGreeting(new Date(2026, 11, 19, 9, 0), 0, {
      mode: 'daily',
      customQuotes: ['自定义专属寄语测试'],
      customOnly: true,
    })
    assert.equal(picked.quote, '自定义专属寄语测试')
    assert.equal(picked.isCustom, true)
  })
})
