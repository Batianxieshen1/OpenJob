import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { computePipelineProgress } from '@/lib/pipeline'

describe('computePipelineProgress', () => {
  it('stays at 0% and reports backlog when today has no activity yet', () => {
    const res = computePipelineProgress({}, 6)
    assert.equal(res.overall, 0)
    assert.equal(res.lineWidthPercent, 0)
    assert.deepEqual(
      res.stages.map(s => s.status),
      ['idle', 'idle', 'idle', 'idle', 'idle'],
    )
    assert.ok(res.backlogNotice?.includes('6'))
  })

  it('never skips AI scoring when today collected jobs but historical backlog exists', () => {
    const res = computePipelineProgress({ 采集总数: 20, 初筛通过: 12, AI评分: 0, 发送: 0 }, 5)
    assert.equal(res.overall, 40)
    assert.deepEqual(
      res.stages.map(s => s.status),
      ['done', 'done', 'current', 'idle', 'idle'],
    )
    assert.ok(res.backlogNotice?.includes('不计入今日 AI 评分进度'))
  })

  it('does not falsely check 0-count collection/scoring when only historical backlog was sent today', () => {
    const res = computePipelineProgress({ 采集总数: 0, 初筛通过: 0, AI评分: 0, 发送: 2 }, 3)
    assert.equal(res.overall, 20)
    assert.deepEqual(
      res.stages.map(s => s.status),
      ['idle', 'idle', 'idle', 'current', 'done'],
    )
  })

  it('highlights confirmation queue at 60% after collection, filter, and AI scoring', () => {
    const res = computePipelineProgress({ 采集总数: 30, 初筛通过: 18, AI评分: 15, 发送: 0 }, 4)
    assert.equal(res.overall, 60)
    assert.equal(res.isFlowing, true)
    assert.deepEqual(
      res.stages.map(s => s.status),
      ['done', 'done', 'done', 'current', 'idle'],
    )
    assert.equal(res.backlogNotice, null)
  })

  it('keeps confirmation stage current at 80% when some jobs were sent but queue still has pending items', () => {
    const res = computePipelineProgress({ 采集总数: 30, 初筛通过: 18, AI评分: 15, 发送: 2 }, 2)
    assert.equal(res.overall, 80)
    assert.deepEqual(
      res.stages.map(s => s.status),
      ['done', 'done', 'done', 'current', 'done'],
    )
  })

  it('reaches 100% only when all 5 stages are complete and confirmation queue is cleared', () => {
    const res = computePipelineProgress({ 采集总数: 30, 初筛通过: 18, AI评分: 15, 发送: 4 }, 0)
    assert.equal(res.overall, 100)
    assert.equal(res.lineWidthPercent, 100)
    assert.equal(res.isFlowing, false)
    assert.deepEqual(
      res.stages.map(s => s.status),
      ['done', 'done', 'done', 'done', 'done'],
    )
  })
})
