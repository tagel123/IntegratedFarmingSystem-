import { useState } from 'react'
import { ErrorBox, Field } from '../components/ui'
import { api } from '../lib/api'
import { fmtDate } from '../lib/format'
import { useApi } from '../lib/hooks'

export default function Admin() {
  const { data: users, reload, error } = useApi('/api/users')
  const { data: log } = useApi('/api/users/audit-log?limit=200')
  const { data: roles } = useApi('/api/users/roles')
  const [form, setForm] = useState({ username: '', password: '', role: 'GENERAL_USER', full_name: '' })
  const [err, setErr] = useState(null)
  return (
    <div className="space-y-4">
      <h1 className="text-lg font-bold text-slate-800">Users, roles & audit log</h1>
      <ErrorBox error={error || err} />
      <div className="grid xl:grid-cols-2 gap-4">
        <div className="card">
          <div className="card-title">Users</div>
          <table className="table"><thead><tr><th>User</th><th>Role</th><th>Active</th><th>Last login</th><th /></tr></thead>
            <tbody>{(users || []).map((u) => <tr key={u.user_id}><td>{u.username}<div className="text-[10px] text-slate-500">{u.full_name}</div></td><td>{u.role}</td><td>{u.is_active ? 'yes' : 'no'}</td><td>{fmtDate(u.last_login)}</td>
              <td><button className="btn-secondary !py-0" onClick={async () => { await api(`/api/users/${u.user_id}`, { method: 'PATCH', body: { is_active: !u.is_active } }); reload() }}>{u.is_active ? 'Disable' : 'Enable'}</button></td></tr>)}</tbody></table>
          <div className="grid grid-cols-2 gap-2 mt-3 border-t pt-3">
            <Field label="Username"><input className="input" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} /></Field>
            <Field label="Password (min 10)"><input className="input" type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></Field>
            <Field label="Full name"><input className="input" value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} /></Field>
            <Field label="Role"><select className="input" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>{(roles?.roles || []).map((r) => <option key={r}>{r}</option>)}</select></Field>
            <button className="btn-primary" onClick={async () => { try { await api('/api/users', { method: 'POST', body: form }); setErr(null); reload() } catch (e) { setErr(e) } }}>Create user</button>
          </div>
        </div>
        <div className="card">
          <div className="card-title">Role permissions</div>
          <table className="table"><thead><tr><th>Permission</th><th>Roles</th></tr></thead>
            <tbody>{Object.entries(roles?.permissions || {}).map(([p, r]) => <tr key={p}><td>{p}</td><td>{r.join(', ')}</td></tr>)}</tbody></table>
        </div>
      </div>
      <div className="card">
        <div className="card-title">Audit log</div>
        <div className="max-h-[28rem] overflow-auto"><table className="table"><thead><tr><th>Time</th><th>User</th><th>Action</th><th>Resource</th><th>Outcome</th><th>Details</th></tr></thead>
          <tbody>{(log || []).map((a) => <tr key={a.audit_id}><td>{fmtDate(a.created_at)}</td><td>{a.username}</td><td>{a.action}</td><td>{a.resource}</td>
            <td className={a.outcome === 'DENIED' ? 'text-red-700 font-semibold' : ''}>{a.outcome}</td><td className="text-[10px] max-w-md truncate">{JSON.stringify(a.details)}</td></tr>)}</tbody></table></div>
      </div>
    </div>
  )
}
