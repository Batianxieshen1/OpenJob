import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { reassembleResume } from '@/lib/resumeReassemble'

describe('resumeReassemble', () => {
  it('applies only adopted blocks and preserves unadopted original text', () => {
    const base = '# 简历\n\n原文一段。\n\n原文二段。'
    const result = reassembleResume(base, [
      { before: '原文一段。', after: '微调后的一段。', adopted: true },
      { before: '原文二段。', after: '未采纳改写。', adopted: false },
    ])
    assert.equal(result, '# 简历\n\n微调后的一段。\n\n原文二段。')
  })

  it('falls back to existing content_md when base_md is empty', () => {
    assert.equal(reassembleResume('', [], '既有内容'), '既有内容')
    assert.equal(reassembleResume(null, [], '兜底'), '兜底')
  })
})
