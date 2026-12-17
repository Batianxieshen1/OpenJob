import { useCallback, useEffect, useState } from 'react'
import { MessageSquareText, RefreshCw, Info } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/EmptyState'
import { extractApiError } from '@/lib/api'

interface BucketStat {
  total: number
  replied: number
}

interface GreetingEffectivenessPayload {
  total_with_style: number
  buckets: Record<string, BucketStat>
  note: string
}

function pct(replied: number, total: number): number {
  return total > 0 ? Math.round((replied / total) * 100) : 0
}

function CompareGroup({
  title,
  hint,
  keys,
  buckets,
}: {
  title: string
  hint: string
  keys: string[]
  buckets: Record<string, BucketStat>
}) {
  const rows = keys.map(key => {
    const stat = buckets[key] || { total: 0, replied: 0 }
    return { key, total: stat.total, replied: stat.replied, rate: pct(stat.replied, stat.total) }
  })
  const peak = Math.max(...rows.map(r => r.rate), 1)

  return (
    <section className="rounded-module border border-card-border bg-card p-5 shadow-card">
      <div className="mb-4 flex items-baseline justify-between gap-2">
        <h3 className="text-[15px] font-semibold">{title}</h3>
        <span className="text-[11px] text-muted-3">{hint}</span>
      </div>
      <div className="space-y-4">
        {rows.map(row => (
          <div key={row.key}>
            <div className="flex items-baseline justify-between gap-2 text-sm">
              <span className="font-semibold text-foreground">{row.key}</span>
              <span className="text-xs text-muted tabular-nums">
                回复 {row.replied} / {row.total} · <span className="font-semibold text-primary">{row.rate}%</span>
              </span>
            </div>
            <div className="mt-1.5 h-2.5 overflow-hidden rounded-full bg-surface-hover">
              <div
                className="h-full rounded-full bg-primary/80 transition-all duration-300"
                style={{ width: row.total > 0 ? `${Math.max(4, Math.round((row.rate / peak) * 100))}%` : '0%' }}
              />
            </div>
          </div>
        ))}
      </div>
    </section>
  )
}

export function GreetingEffectivenessPanel() {
  const [data, setData] = useState<GreetingEffectivenessPayload | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const res = await fetch('/api/greeting-effectiveness', { cache: 'no-store' })
      const payload = await res.json().catch(() => null)
      if (!res.ok || payload?.success === false || !payload?.data) {
        throw new Error(extractApiError(payload, '招呼语风格数据加载失败'))
      }
      setData(payload.data as GreetingEffectivenessPayload)
    } catch (err) {
      setError(err instanceof Error ? err.message : '招呼语风格数据加载失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  if (loading) {
    return (
      <div className="grid gap-4 md:grid-cols-2">
        <div className="skeleton h-48 w-full" />
        <div className="skeleton h-48 w-full" />
      </div>
    )
  }

  if (error || !data) {
    return (
      <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-danger/40 bg-danger/5 px-4 py-3 text-sm text-danger">
        <span>{error || '无法加载招呼语洞察'}</span>
        <Button size="sm" variant="secondary" onClick={() => void load()}>重试</Button>
      </div>
    )
  }

  if (data.total_with_style === 0) {
    return (
      <EmptyState
        icon={MessageSquareText}
        title="还没有带风格标记的招呼语样本"
        description="后续通过 AI 生成并投递招呼语后，系统会自动记录字数与结尾句式，并在这里对比不同风格的 HR 回复情况。"
      />
    )
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-card-border bg-card px-4 py-3 shadow-card">
        <div className="text-xs text-muted">
          已纳入分析样本：<span className="font-semibold text-foreground tabular-nums">{data.total_with_style}</span> 条带风格记录的招呼语
        </div>
        <Button variant="ghost" size="sm" onClick={() => void load()}>
          <RefreshCw className="mr-1 h-3.5 w-3.5" />刷新统计
        </Button>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <CompareGroup
          title="按字数长度对比"
          hint="精简开场 vs 详细阐述"
          keys={['≤60字', '>60字']}
          buckets={data.buckets}
        />
        <CompareGroup
          title="按结尾句式对比"
          hint="互动提问 vs 直接陈述"
          keys={['问句结尾', '陈述结尾']}
          buckets={data.buckets}
        />
      </div>

      <div className="flex items-start gap-2 rounded-card border border-primary/20 bg-accent-soft px-4 py-3 text-xs leading-5 text-primary">
        <Info className="mt-0.5 h-4 w-4 shrink-0" />
        <span>{data.note || '相关≠因果：回复率受岗位质量、时机等多因素影响，本数据只作参考，不做因果结论。'}</span>
      </div>
    </div>
  )
}
