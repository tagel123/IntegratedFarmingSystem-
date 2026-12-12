import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, auth } from '../lib/api'

const DEMO = [['admin', 'Administrator'], ['researcher', 'Researcher'], ['agronomist', 'Agronomist'], ['manager', 'Farm manager'], ['viewer', 'General user']]

export default function Login() {
  const nav = useNavigate()
  const [username, setUsername] = useState('admin')
  const [password, setPassword] = useState('')
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    try {
      auth.save(await api('/api/auth/login', { method: 'POST', body: { username, password } }))
      nav('/')
    } catch (err) { setError(err.message) } finally { setBusy(false) }
  }
  return (
    <div className="min-h-screen grid place-items-center bg-gradient-to-br from-brand-900 to-brand-600 p-4">
      <form onSubmit={submit} className="bg-white rounded-2xl shadow-xl p-8 w-full max-w-md space-y-4">
        <div>
          <h1 className="text-xl font-bold text-brand-900">Integrated Smart Precision Agriculture</h1>
          <p className="text-sm text-slate-500">Irrigation monitoring · Wheat yield forecasting · Agricultural information</p>
          <p className="text-xs text-slate-500 mt-1">Bishoftu · Ambo · Asella Agricultural Research Center</p>
        </div>
        <label className="block"><span className="label">Username</span>
          <input className="input" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" /></label>
        <label className="block"><span className="label">Password</span>
          <input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" /></label>
        {error && <div className="text-sm text-red-600">{error}</div>}
        <button className="btn-primary w-full justify-center" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
        <div className="text-[11px] text-slate-500 border-t pt-3">
          Demo accounts (local demonstration only; passwords are listed in the README):
          <div className="flex flex-wrap gap-1 mt-1">
            {DEMO.map(([u, r]) => <button type="button" key={u} className="chip bg-slate-100 hover:bg-slate-200" onClick={() => setUsername(u)}>{u} · {r}</button>)}
          </div>
        </div>
      </form>
    </div>
  )
}
