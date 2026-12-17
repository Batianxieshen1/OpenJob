import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { classifyLogLine, filterLogLines } from '@/lib/logStream'

describe('logStream', () => {
  it('classifies errors, warnings, successes, and normal progress accurately', () => {
    assert.equal(classifyLogLine('[14:10:26] 错误：AI 评分失败（限流 429），3 秒后自动重试'), 'error')
    assert.equal(classifyLogLine('[14:10:15] 警告：某公司主页加载超时，已自动跳过画像补全'), 'warning')
    assert.equal(classifyLogLine('[14:10:30] 重试成功：完成全部 18 条岗位评分'), 'success')
    assert.equal(classifyLogLine('[14:10:09] 预筛通过 18 条，跳过 6 条（薪资不符）'), 'info')
  })

  it('filters lines by level and case-insensitive keyword while preserving original line numbers', () => {
    const lines = [
      '启动采集任务',
      '警告：主页超时',
      'ERROR: API 限流失败',
      '本轮采集完成',
    ]

    const errorsOnly = filterLogLines(lines, '', 'error')
    assert.equal(errorsOnly.length, 1)
    assert.equal(errorsOnly[0].lineNumber, 3)

    const warnAndErr = filterLogLines(lines, '', 'warning')
    assert.deepEqual(warnAndErr.map(item => item.lineNumber), [2, 3])

    const keyword = filterLogLines(lines, 'api', 'all')
    assert.deepEqual(keyword.map(item => item.lineNumber), [3])
  })
})
