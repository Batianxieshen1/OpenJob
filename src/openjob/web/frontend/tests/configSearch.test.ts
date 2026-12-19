import test from 'node:test'
import assert from 'node:assert/strict'
import { CONFIG_SECTIONS, matchConfigSections } from '../src/lib/configSearch.ts'

test('returns all sections when query is blank', () => {
  const res = matchConfigSections('   ')
  assert.equal(res.size, CONFIG_SECTIONS.length)
})

test('matches Chinese synonyms, English terms, and multi-token queries', () => {
  assert.ok(matchConfigSections('额度').has('collection'))
  assert.ok(matchConfigSections('Edge').has('browser'))
  assert.ok(matchConfigSections('deepseek key').has('ai'))
  assert.ok(matchConfigSections('定时 采集').has('collection_schedule'))
  assert.ok(matchConfigSections('黑名单').has('profile'))
  assert.ok(matchConfigSections('开机 寄语').has('appearance'))
  assert.equal(matchConfigSections('完全不存在的词xyz').size, 0)
})
