import { useState } from 'react'
import { Activity, AlertTriangle, CheckCircle2, Download, ShieldCheck, XCircle } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { useToast } from '@/components/ui/ToastProvider'
import { extractApiError } from '@/lib/api'

interface DoctorItem {
  item: string
  status: 'pass' | 'warn' | 'fail' | string
  summary: string
  fix?: string
}

interface DoctorPayload {
  checked_at: string
  summary: {
    total: number
    pass: number
    warn: number
    fail: number
  }
  items: DoctorItem[]
}

export function DoctorPanel() {
  const { toast } = useToast()
  const [result, setResult] = useState<DoctorPayload | null>(null)
  const [running, setRunning] = useState(false)
  const [error, setError] = useState('')
  const [includeLogs, setIncludeLogs] = useState(false)
  const [exporting, setExporting] = useState(false)

  const runCheck = async () => {
    if (running) return
    setRunning(true)
    setError('')
    try {
      const res = await fetch('/api/diagnostics/doctor', { cache: 'no-store' })
      const payload = await res.json().catch(() => null)
      if (!res.ok || payload?.success === false || !payload?.data) {
        throw new Error(extractApiError(payload, '系统体检失败'))
      }
      setResult(payload.data as DoctorPayload)
    } catch (err) {
      const msg = err instanceof Error ? err.message : '系统体检失败'
      setError(msg)
      toast({ title: '系统体检失败', description: msg, tone: 'error' })
    } finally {
      setRunning(false)
    }
  }

  const downloadPackage = async () => {
    if (exporting) return
    setExporting(true)
    try {
      const res = await fetch('/api/diagnostics/package', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ include_logs: includeLogs }),
      })
      if (!res.ok) {
        const data = await res.json().catch(() => null)
        throw new Error(extractApiError(data, '导出诊断包失败'))
      }
      const blob = await res.blob()
      const disposition = res.headers.get('Content-Disposition') || ''
      const filename = disposition.match(/filename="?([^";]+)"?/i)?.[1] || 'openjob-diagnostic.zip'
      const url = window.URL.createObjectURL(blob)
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = filename
      anchor.click()
      window.URL.revokeObjectURL(url)
      toast({ title: `已导出脱敏诊断包：${filename}`, tone: 'success' })
    } catch (err) {
      toast({ title: '导出诊断包失败', description: err instanceof Error ? err.message : '请稍后重试', tone: 'error' })
    } finally {
      setExporting(false)
    }
  }

  return (
    <section id="monitor-doctor-panel" className="scroll-mt-24 rounded-overlay border border-card-border bg-card p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-primary" />
            <h2 className="text-[15px] font-semibold">系统一键体检（openjob doctor）</h2>
          </div>
          <p className="mt-1 text-xs text-muted">
            一键检查浏览器调试连接、AI 配置、数据库完整性、磁盘空间、备份新鲜度与风控锁状态（只读零修改）。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="inline-flex cursor-pointer items-center gap-1.5 text-[11px] text-muted">
            <input
              type="checkbox"
              checked={includeLogs}
              onChange={e => setIncludeLogs(e.target.checked)}
              className="h-3.5 w-3.5 accent-primary"
            />
            诊断包含脱敏日志
          </label>
          <Button variant="secondary" size="sm" disabled={exporting} onClick={() => void downloadPackage()}>
            <Download className="mr-1 h-3.5 w-3.5" />
            {exporting ? '打包中…' : '导出脱敏诊断包'}
          </Button>
          <Button size="sm" disabled={running} onClick={() => void runCheck()}>
            <Activity className="mr-1 h-3.5 w-3.5" />
            {running ? '体检中…' : result ? '重新体检' : '立即体检'}
          </Button>
        </div>
      </div>

      {error && (
        <div role="alert" className="mt-3 rounded-xl border border-danger/30 bg-danger/10 px-3 py-2 text-xs text-danger">
          {error}
        </div>
      )}

      {result && (
        <div className="mt-4 space-y-3">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="rounded-full bg-success/15 px-2.5 py-1 font-semibold text-success tabular-nums">
              通过 {result.summary.pass}
            </span>
            <span className="rounded-full bg-warning/15 px-2.5 py-1 font-semibold text-warning tabular-nums">
              需关注 {result.summary.warn}
            </span>
            <span className="rounded-full bg-danger/15 px-2.5 py-1 font-semibold text-danger tabular-nums">
              异常 {result.summary.fail}
            </span>
            <span className="ml-auto text-[11px] text-muted-3">检查时间：{result.checked_at}</span>
          </div>

          <div className="grid gap-2.5 md:grid-cols-2 xl:grid-cols-3">
            {result.items.map(check => {
              const isPass = check.status === 'pass'
              const isWarn = check.status === 'warn'
              return (
                <div
                  key={check.item}
                  className={`rounded-2xl border p-3.5 ${
                    isPass
                      ? 'border-card-border bg-surface-hover/50'
                      : isWarn
                        ? 'border-warning/35 bg-warning/5'
                        : 'border-danger/35 bg-danger/5'
                  }`}
                >
                  <div className="flex items-center gap-2 text-xs font-semibold text-foreground">
                    {isPass ? (
                      <CheckCircle2 className="h-4 w-4 shrink-0 text-success" />
                    ) : isWarn ? (
                      <AlertTriangle className="h-4 w-4 shrink-0 text-warning" />
                    ) : (
                      <XCircle className="h-4 w-4 shrink-0 text-danger" />
                    )}
                    <span>{check.item}</span>
                  </div>
                  <p className="mt-1.5 text-xs leading-5 text-muted">{check.summary}</p>
                  {check.fix && (
                    <p className="mt-1.5 rounded-lg bg-card px-2.5 py-1.5 text-[11px] leading-5 text-foreground">
                      <span className="font-semibold text-primary">修复建议：</span>
                      {check.fix}
                    </p>
                  )}
                </div>
              )
            })}
          </div>
        </div>
      )}
    </section>
  )
}
