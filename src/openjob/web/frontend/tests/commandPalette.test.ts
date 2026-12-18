import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { STATIC_COMMANDS, filterCommands } from '@/lib/commandPalette'

describe('commandPalette', () => {
  it('returns all static commands when query is blank', () => {
    assert.equal(filterCommands(STATIC_COMMANDS, '   ').length, STATIC_COMMANDS.length)
  })

  it('matches Chinese labels, English aliases, and multi-token queries', () => {
    const byPinyin = filterCommands(STATIC_COMMANDS, 'gwc')
    assert.ok(byPinyin.some(item => item.route === '/jobs'))

    const byAction = filterCommands(STATIC_COMMANDS, 'dark theme')
    assert.ok(byAction.some(item => item.actionId === 'toggle-theme'))

    const bySplash = filterCommands(STATIC_COMMANDS, '开屏 splash')
    assert.ok(bySplash.some(item => item.actionId === 'replay-splash'))

    const byMultiToken = filterCommands(STATIC_COMMANDS, '发送 失败')
    assert.ok(byMultiToken.some(item => item.route === '/jobs?status=error'))

    assert.deepEqual(filterCommands(STATIC_COMMANDS, '不可能存在的指令xyz'), [])
  })
})
