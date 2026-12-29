import { NavLink, Outlet, useNavigate } from 'react-router-dom'
import { auth } from '../lib/api'
import { useApp } from '../lib/context'
import { useApi, useSocket } from '../lib/hooks'

const NAV = [
  ['/', 'Executive overview', '▦'],
  ['/map', 'Geospatial dashboard', '◎'],
  ['/irrigation', 'Irrigation monitoring', '💧'],
  ['/yield', 'Wheat yield', '🌾'],
  ['/remote-sensing', 'Remote sensing', '🛰'],
  ['/data', 'Data management', '⇪'],
  ['/products', 'Information products', '🗎'],
]

export default function Layout() {
  const nav = useNavigate()
  const { locationId, setLocationId, liveCount, setLiveCount } = useApp()
  const { data: locations } = useApi('/api/locations')
  const { data: health } = useApi('/api/health')
  const connected = useSocket('sensors', (m) => m.event === 'reading' && setLiveCount((c) => c + 1))
  const user = auth.user
  return (
    <div className="min-h-screen flex">
      <aside className="w-60 shrink-0 bg-brand-900 text-brand-50 flex flex-col">
        <div className="px-4 py-4 border-b border-brand-700">
          <div className="text-sm font-bold leading-tight">Smart Precision Agriculture</div>
          <div className="text-[11px] text-brand-100/70">Information System · Ethiopia</div>
        </div>
        <nav className="flex-1 py-2">
          {NAV.map(([to, label, icon]) => (
            <NavLink key={to} to={to} end={to === '/'}
              className={({ isActive }) => `flex items-center gap-2 px-4 py-2 text-sm ${isActive ? 'bg-brand-700 text-white' : 'text-brand-100 hover:bg-brand-700/50'}`}>
              <span className="w-5 text-center">{icon}</span>{label}
            </NavLink>
          ))}
          {user?.role === 'ADMINISTRATOR' && (
            <NavLink to="/admin" className={({ isActive }) => `flex items-center gap-2 px-4 py-2 text-sm ${isActive ? 'bg-brand-700 text-white' : 'text-brand-100 hover:bg-brand-700/50'}`}>
              <span className="w-5 text-center">⚙</span>Users & audit
            </NavLink>
          )}
        </nav>
        <div className="p-3 text-[11px] border-t border-brand-700 space-y-1">
          <div className="flex items-center gap-2">
            <span className={`w-2 h-2 rounded-full ${connected ? 'bg-emerald-400' : 'bg-amber-400'}`} />
            {connected ? `Live (WebSocket) · ${liveCount} new readings` : 'Auto-refresh every 20 s (WebSocket unavailable)'}
          </div>
          <div>MQTT: {health?.mqtt?.enabled ? (health.mqtt.connected ? 'connected' : 'not connected') : 'disabled'}</div>
          <div>Stream: {health?.simulator_mode === 'off' ? 'none (stored data)' : `simulator (${health?.simulator_mode})`}</div>
        </div>
      </aside>
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="bg-white border-b border-slate-200 px-5 py-2.5 flex items-center gap-4">
          <select className="input max-w-xs" value={locationId ?? ''} onChange={(e) => setLocationId(e.target.value ? Number(e.target.value) : null)}>
            <option value="">All locations</option>
            {(locations || []).map((l) => <option key={l.location_id} value={l.location_id}>{l.name}</option>)}
          </select>
          <div className="flex-1 text-[11px] text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-3 py-1.5">
            <b>SYNTHETIC DEMONSTRATION DATA.</b> Coordinates, plots, sensor readings and yields are generated, not measured.
            Irrigation commands are <b>SIMULATED</b>; no physical pump or valve is controlled.
          </div>
          <div className="text-right text-xs">
            <div className="font-semibold text-slate-700">{user?.full_name || user?.username}</div>
            <div className="text-slate-500">{user?.role?.replace('_', ' ')}</div>
          </div>
          <button className="btn-secondary" onClick={() => { auth.clear(); nav('/login') }}>Sign out</button>
        </header>
        <main className="p-5 flex-1 min-w-0"><Outlet /></main>
      </div>
    </div>
  )
}
