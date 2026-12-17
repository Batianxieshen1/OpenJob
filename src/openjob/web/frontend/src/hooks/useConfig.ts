import { useState, useEffect, useCallback, useRef } from 'react'
import { extractApiError } from '@/lib/api'

export function useConfig() {
  const [config, setConfig] = useState<Record<string, any> | null>(null)
  const [schema, setSchema] = useState<any>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<{ type: 'success' | 'error'; text: string } | null>(null)
  const msgTimerRef = useRef<number | null>(null)

  const flashMessage = useCallback((next: { type: 'success' | 'error'; text: string }) => {
    if (msgTimerRef.current !== null) window.clearTimeout(msgTimerRef.current)
    setMessage(next)
    msgTimerRef.current = window.setTimeout(() => {
      setMessage(null)
      msgTimerRef.current = null
    }, 3500)
  }, [])

  useEffect(() => () => {
    if (msgTimerRef.current !== null) window.clearTimeout(msgTimerRef.current)
  }, [])

  const fetchConfig = useCallback(async ({ preserveExistingOnError = false }: { preserveExistingOnError?: boolean } = {}) => {
    try {
      setError(null)
      const [configRes, schemaRes] = await Promise.all([
        fetch('/api/config', { cache: 'no-store' }),
        fetch('/api/config/schema', { cache: 'no-store' }),
      ])
      if (!configRes.ok) {
        const err = await configRes.json().catch(() => ({}))
        throw new Error(extractApiError(err, '配置接口请求失败'))
      }
      if (!schemaRes.ok) {
        const err = await schemaRes.json().catch(() => ({}))
        throw new Error(extractApiError(err, '配置结构接口请求失败'))
      }
      const configData = await configRes.json()
      const schemaData = await schemaRes.json()
      setConfig(configData)
      setSchema(schemaData)
      setDirty(false)
      return true
    } catch (err) {
      console.error('Failed to fetch config:', err)
      if (!preserveExistingOnError) {
        setConfig(null)
        setError(err instanceof Error ? err.message : '配置加载失败')
      }
      return false
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void fetchConfig()
  }, [fetchConfig])

  const updateConfig = useCallback((path: string, value: any) => {
    setConfig(prev => {
      if (!prev) return prev
      const keys = path.split('.')
      const next = JSON.parse(JSON.stringify(prev))
      let obj = next
      for (let i = 0; i < keys.length - 1; i++) {
        if (!obj[keys[i]]) obj[keys[i]] = {}
        obj = obj[keys[i]]
      }
      obj[keys[keys.length - 1]] = value
      return next
    })
    setDirty(true)
  }, [])

  const saveConfig = async (): Promise<boolean> => {
    if (!config || saving) return false
    setSaving(true)
    setMessage(null)
    try {
      const res = await fetch('/api/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(config),
      })
      const data = await res.json().catch(() => ({}))
      if (res.ok && data.success) {
        const refreshed = await fetchConfig({ preserveExistingOnError: true })
        window.dispatchEvent(new Event('openjob-config-saved'))
        setDirty(false)
        flashMessage({
          type: 'success',
          text: refreshed ? '配置已保存' : '配置已保存（刷新展示失败，请稍后刷新页面）',
        })
        return true
      }
      flashMessage({ type: 'error', text: extractApiError(data, `保存失败（HTTP ${res.status}）`) })
      return false
    } catch {
      flashMessage({ type: 'error', text: '网络错误，配置未保存' })
      return false
    } finally {
      setSaving(false)
    }
  }

  const resetConfig = () => {
    setLoading(true)
    void fetchConfig()
  }

  return { config, schema, loading, saving, dirty, error, message, updateConfig, saveConfig, resetConfig }
}
