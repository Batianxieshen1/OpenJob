import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { computeLengthBudget, computeTextDiff, tokenizeForDiff } from '@/lib/textDiff'

describe('textDiff', () => {
  it('keeps English identifiers and numbers intact while splitting CJK characters', () => {
    const tokens = tokenizeForDiff('基于SQL与A/B提升11%')
    assert.ok(tokens.includes('SQL'))
    assert.ok(tokens.includes('A/B'))
    assert.ok(tokens.includes('11'))
    assert.ok(tokens.includes('基'))
  })

  it('produces reversible inline diff segments', () => {
    const before = '熟悉数据分析与产品原型设计，具备跨团队协作能力。'
    const after = '具备 AI Agent 与 SQL 数据分析实战经验，具备跨团队协作能力。'
    const segments = computeTextDiff(before, after)

    const reconstructedBefore = segments.filter(s => s.type !== 'add').map(s => s.text).join('')
    const reconstructedAfter = segments.filter(s => s.type !== 'del').map(s => s.text).join('')
    assert.equal(reconstructedBefore, before)
    assert.equal(reconstructedAfter, after)
    assert.ok(segments.some(s => s.type === 'equal' && s.text.includes('具备跨团队协作能力。')))
    assert.ok(segments.some(s => s.type === 'add' && s.text.includes('SQL')))
  })

  it('classifies single-page length budget risk accurately', () => {
    assert.equal(computeLengthBudget('熟悉数据分析与建模', '擅长数据分析与建模').tone, 'safe')
    assert.equal(
      computeLengthBudget('熟悉SQL数据分析与看板搭建工作。', '擅长SQL数据分析与指标中台看板搭建并推动增长。').tone,
      'caution',
    )
    assert.equal(
      computeLengthBudget(
        '负责页面和接口开发。',
        '主导开源求职工作台 0-1 落地，设计完整人机协作闭环，构建事实核验与 SSE 实时日志流，累计 840+ 用例。',
      ).tone,
      'overflow',
    )
  })
})
