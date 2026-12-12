import { STATUS_COLORS } from '../lib/format'

export function StatusChip({ status }) {
  const c = STATUS_COLORS[status] || '#9e9e9e'
  return <span className="chip text-white" style={{ background: c }}>{status || 'n/a'}</span>
}

export function SourceBadge({ source, synthetic }) {
  const map = {
    SYNTHETIC: ['bg-amber-100 text-amber-800 border-amber-300', 'SYNTHETIC'],
    SIMULATED: ['bg-violet-100 text-violet-800 border-violet-300', 'SIMULATED'],
    IOT_LIVE: ['bg-emerald-100 text-emerald-800 border-emerald-300', 'LIVE SENSOR'],
  }
  const key = source || (synthetic ? 'SYNTHETIC' : null)
  const [cls, label] = map[key] || ['bg-slate-100 text-slate-700 border-slate-300', key || 'REAL']
  return <span className={`chip border ${cls}`}>{label}</span>
}

export function Kpi({ label, value, unit, sub, accent = 'text-brand-700' }) {
  return (
    <div className="card">
      <div className="text-xs text-slate-500">{label}</div>
      <div className={`text-2xl font-bold ${accent}`}>{value}<span className="text-sm font-medium text-slate-500 ml-1">{unit}</span></div>
      {sub && <div className="text-[11px] text-slate-500 mt-1">{sub}</div>}
    </div>
  )
}

export function Loading({ what = 'data' }) {
  return <div className="text-sm text-slate-500 p-4 animate-pulse">Loading {what}…</div>
}

export function ErrorBox({ error }) {
  if (!error) return null
  return <div className="text-sm bg-red-50 border border-red-200 text-red-700 rounded-lg p-3">{error.message || String(error)}</div>
}

export function Notice({ children, tone = 'amber' }) {
  const t = { amber: 'bg-amber-50 border-amber-300 text-amber-900', violet: 'bg-violet-50 border-violet-300 text-violet-900',
    blue: 'bg-sky-50 border-sky-300 text-sky-900', red: 'bg-red-50 border-red-300 text-red-900' }[tone]
  return <div className={`text-xs border rounded-lg px-3 py-2 ${t}`}>{children}</div>
}

export function Field({ label, children }) {
  return <label className="block"><span className="label">{label}</span>{children}</label>
}
