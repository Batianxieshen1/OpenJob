import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { ApiError, apiEnvelope, apiJson, extractApiError } from '@/lib/api'

describe('api helpers', () => {
  it('unwraps flat and envelope error payloads without [object Object]', () => {
    assert.equal(extractApiError({ error: '配置保存失败' }), '配置保存失败')
    assert.equal(
      extractApiError({ success: false, error: { code: 'FORBIDDEN', message: '拒绝跨站写请求' } }),
      '拒绝跨站写请求',
    )
    assert.equal(extractApiError({ messages: ['缺少城市', '缺少关键词'] }), '缺少城市；缺少关键词')
    assert.equal(extractApiError(null, '默认兜底'), '默认兜底')
  })

  it('throws ApiError with HTTP status and code on non-OK responses', async () => {
    const originalFetch = globalThis.fetch
    globalThis.fetch = (async () =>
      new Response(JSON.stringify({ success: false, error: { code: 'INVALID_REQUEST', message: '非法任务 ID' } }), {
        status: 400,
        headers: { 'Content-Type': 'application/json' },
      })) as typeof fetch

    try {
      await assert.rejects(
        () => apiJson('/api/test'),
        (err: unknown) => {
          assert.ok(err instanceof ApiError)
          assert.equal(err.status, 400)
          assert.equal(err.code, 'INVALID_REQUEST')
          assert.equal(err.message, '非法任务 ID')
          return true
        },
      )
    } finally {
      globalThis.fetch = originalFetch
    }
  })

  it('unwraps envelope data on success', async () => {
    const originalFetch = globalThis.fetch
    globalThis.fetch = (async () =>
      new Response(JSON.stringify({ success: true, data: { count: 42 } }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })) as typeof fetch

    try {
      const data = await apiEnvelope<{ count: number }>('/api/envelope')
      assert.deepEqual(data, { count: 42 })
    } finally {
      globalThis.fetch = originalFetch
    }
  })
})
