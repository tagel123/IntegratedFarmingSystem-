import { useEffect, useMemo, useState } from 'react'
import SensorCharts from '../components/SensorCharts'
import { ErrorBox, Field, Kpi, Loading, Notice, SourceBadge, StatusChip } from '../components/ui'
import { api, auth } from '../lib/api'
import { useApp } from '../lib/context'
import { STATUS_ORDER, fmt, fmtDate } from '../lib/format'
import { useApi, useSocket } from '../lib/hooks'

function ControlPanel({ rec, state, onDone }) {
  const [duration, setDuration] = useState('')
  const [override, setOverride] = useState(false)
  const [reason, setReason] = useState('')
  const [msg, setMsg] = useState(null)
  const can = auth.can('irrigation_command')
  const canStop = auth.can('emergency_stop')
  const farm = state?.farms?.find((f) => f.farm_id === rec.farm_id)
  const running = state?.running?.find((r) => r.plot_code === rec.plot_code)
  const act = async (fn) => { try { setMsg({ ok: true, text: JSON.stringify(await fn(), null, 1).slice(0, 400) }); onDone() } catch (e) { setMsg({ ok: false, text: e.message }) } }
  return (
    <div className="card space-y-2">
      <div className="card-title">Irrigation control (SIMULATED) <span className="chip bg-violet-100 text-violet-800">no physical actuation</span></div>
      <div className="text-xs grid grid-cols-2 gap-1">
        <div>Farm mode: <b>{farm?.operating_mode}</b></div>
        <div>Emergency lock: <b className={farm?.emergency_stop ? 'text-red-700' : ''}>{farm?.emergency_stop ? 'ACTIVE' : 'off'}</b></div>
        <div>Pump: {farm?.pump_status}/{farm?.pump_comm}</div>
        <div>Max duration: {fmt(farm?.max_duration_min, 0)} min</div>
      </div>
      {running ? (
        <div className="text-xs bg-sky-50 border border-sky-200 rounded p-2 flex items-center justify-between">
          Running since {fmtDate(running.started_at)} ({fmt(running.planned_duration_min, 0)} min, {running.actuation})
          <button className="btn-secondary" disabled={!can} onClick={() => act(() => api(`/api/irrigation/control/stop/${running.event_id}`, { method: 'POST' }))}>Stop</button>
        </div>
      ) : (
        <div className="space-y-2">
          <Field label={`Duration (min) – empty = recommended ${fmt(rec.duration_min, 0)} min`}>
            <input className="input" type="number" min="1" value={duration} onChange={(e) => setDuration(e.target.value)} /></Field>
          {rec.status === 'SENSOR WARNING' && (
            <div className="text-xs space-y-1">
              <label className="flex gap-2 items-center"><input type="checkbox" checked={override} onChange={(e) => setOverride(e.target.checked)} />
                Manual override of sensor-failure protection</label>
              {override && <input className="input" placeholder="Reason (min. 10 characters, logged)" value={reason} onChange={(e) => setReason(e.target.value)} />}
            </div>
          )}
          <button className="btn-primary" disabled={!can} onClick={() => act(() => api('/api/irrigation/control/start', { method: 'POST',
            body: { plot_id: rec.plot_id, duration_min: duration ? Number(duration) : null, override_sensor_protection: override, reason: reason || null } }))}>
            Start simulated irrigation</button>
          {!can && <div className="text-[11px] text-slate-500">Your role cannot issue irrigation commands.</div>}
        </div>
      )}
      <div className="flex flex-wrap gap-2 pt-2 border-t">
        <button className="btn-danger" disabled={!canStop} onClick={() => act(() => api('/api/irrigation/control/emergency-stop', { method: 'POST', body: { farm_id: rec.farm_id, reason: 'Dashboard emergency stop' } }))}>Emergency stop (farm)</button>
        <button className="btn-secondary" disabled={!can || !farm?.emergency_stop} onClick={() => act(() => api('/api/irrigation/control/emergency-reset', { method: 'POST', body: { farm_id: rec.farm_id } }))}>Reset lock</button>
        <button className="btn-secondary" disabled={!can} onClick={() => act(() => api(`/api/irrigation/control/farms/${rec.farm_id}`, { method: 'PUT',
          body: { operating_mode: farm?.operating_mode === 'AUTOMATIC' ? 'MANUAL' : 'AUTOMATIC' } }))}>Switch to {farm?.operating_mode === 'AUTOMATIC' ? 'MANUAL' : 'AUTOMATIC'}</button>
      </div>
      {msg && <pre className={`text-[10px] whitespace-pre-wrap rounded p-2 ${msg.ok ? 'bg-emerald-50 text-emerald-900' : 'bg-red-50 text-red-800'}`}>{msg.text}</pre>}
      <Notice tone="violet">{state?.notice} Physical actuation requires hardware integration, calibration, testing and administrator authorisation.</Notice>
    </div>
  )
}

export default function Irrigation() {
  const { locationId } = useApp()
  const q = locationId ? `?location_id=${locationId}` : ''
  const { data: recs, error, reload } = useApi(`/api/irrigation/recommendations${q}`)
  const { data: state, reload: reloadState } = useApi('/api/irrigation/control/state')
  const { data: events, reload: reloadEvents } = useApi(`/api/irrigation/events${q}${q ? '&' : '?'}limit=60`)
  const { data: water } = useApi(`/api/irrigation/water-use${q}`)
  const [filter, setFilter] = useState('')
  const [plotId, setPlotId] = useState(null)
  const [hours, setHours] = useState(168)
  const [series, setSeries] = useState(null)
  const [busy, setBusy] = useState(false)
  useSocket('irrigation', () => { reload(); reloadState(); reloadEvents() })
  useSocket('sensors', (m) => {
    if (m.event === 'reading' && m.data.plot_id === plotId) {
      setSeries((s) => s && { ...s, series: [...s.series, { observed_at: m.data.observed_at, vwc_pct: m.data.vwc_pct, relative_humidity_pct: m.data.relative_humidity_pct,
        air_temp_c: m.data.air_temp_c, soil_temp_c: m.data.soil_temp_c, rainfall_mm: m.data.rainfall_mm, data_source: m.data.data_source }] })
    }
  })
  useEffect(() => { if (!plotId && recs?.length) setPlotId((recs.find((r) => r.status === 'IRRIGATION REQUIRED') || recs[0]).plot_id) }, [recs, plotId])
  useEffect(() => {
    if (!plotId) return
    setSeries(null)
    api(`/api/sensors/timeseries?plot_id=${plotId}&hours=${hours}&fill_gaps=true`).then(setSeries).catch(() => setSeries({ series: [] }))
  }, [plotId, hours])
  const rec = useMemo(() => recs?.find((r) => r.plot_id === plotId), [recs, plotId])
  const counts = useMemo(() => (recs || []).reduce((a, r) => ({ ...a, [r.status]: (a[r.status] || 0) + 1 }), {}), [recs])
  if (error) return <ErrorBox error={error} />
  if (!recs) return <Loading what="recommendations" />
  const rows = recs.filter((r) => !filter || r.status === filter)
  const runEngine = async () => { setBusy(true); try { await api('/api/irrigation/evaluate', { method: 'POST', body: {} }); reload() } finally { setBusy(false) } }
  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-bold text-slate-800">Irrigation monitoring & decision support</h1>
          <p className="text-xs text-slate-500">FAO-56 root-zone water balance · last engine run {fmtDate(recs[0]?.as_of)} ({recs[0]?.details?.evaluation_mode === 'latest_observation' ? 'evaluated at latest observation time' : 'wall-clock'})</p>
        </div>
        <button className="btn-primary" disabled={busy || !auth.can('process')} onClick={runEngine}>{busy ? 'Running…' : 'Re-run decision engine'}</button>
      </div>
      <div className="flex flex-wrap gap-2">
        <button className={`chip ${!filter ? 'bg-slate-800 text-white' : 'bg-slate-200'}`} onClick={() => setFilter('')}>All {recs.length}</button>
        {STATUS_ORDER.map((s) => counts[s] ? <button key={s} onClick={() => setFilter(s)} className={filter === s ? 'ring-2 ring-offset-1 ring-slate-800 rounded-full' : ''}><StatusChip status={`${s}`} /> <span className="text-xs">{counts[s]}</span></button> : null)}
      </div>
      <div className="grid xl:grid-cols-[1fr_420px] gap-4">
        <div className="space-y-4 min-w-0">
          {rec && (
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <Kpi label={`${rec.plot_code} · current soil moisture`} value={fmt(rec.soil_moisture_vwc_pct ?? rec.details?.latest_reading_vwc_pct, 1)} unit="% VWC" sub={<StatusChip status={rec.status} />} accent="text-sky-700" />
              <Kpi label="Soil moisture threshold (RAW)" value={fmt(rec.threshold_vwc_pct, 1)} unit="%" sub={`FC ${fmt(rec.field_capacity_vwc_pct, 1)} · WP ${fmt(rec.wilting_point_vwc_pct, 1)}`} />
              <Kpi label="Relative humidity / temperature" value={`${fmt(rec.rh_pct, 0)} %`} unit={`${fmt(rec.air_temp_c, 1)} °C`} sub={`VPD ${fmt(rec.vpd_kpa)} kPa · ${rec.details?.atmospheric_demand} demand`} />
              <Kpi label="Crop growth stage" value={(rec.growth_stage || '').replace('_', ' ')} sub={`DAS ${fmt(rec.das, 0)} · Kc ${fmt(rec.kc)} · Zr ${fmt(rec.root_depth_m)} m`} accent="text-brand-700 text-base" />
              <Kpi label="Irrigation requirement (net / gross)" value={`${fmt(rec.net_irrigation_mm, 1)} / ${fmt(rec.gross_irrigation_mm, 1)}`} unit="mm" sub={`ETc ${fmt(rec.etc_mm_day)} mm/day · ETo ${fmt(rec.et0_mm_day)}`} />
              <Kpi label="Recommended duration" value={fmt(rec.duration_min, 0)} unit="min" sub={`${fmt(rec.irrigation_volume_m3, 0)} m³${rec.details?.duration_capped ? ' · capped (split sets)' : ''}`} />
              <Kpi label="Last irrigation event" value={events?.find((e) => e.plot_id === rec.plot_id) ? fmt(events.find((e) => e.plot_id === rec.plot_id).applied_depth_mm, 0) : '–'} unit="mm"
                sub={fmtDate(events?.find((e) => e.plot_id === rec.plot_id)?.started_at)} />
              <Kpi label="Next monitoring time" value={new Date(rec.next_monitoring_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                sub={`${fmtDate(rec.next_monitoring_at)} · system ${state?.farms?.find((f) => f.farm_id === rec.farm_id)?.pump_status || ''}`} />
            </div>
          )}
          <div className="card">
            <div className="card-title">
              <span>Sensor trends – {rec?.plot_code} {series?.sources?.map((s) => <SourceBadge key={s} source={s} />)}</span>
              <select className="input w-32" value={hours} onChange={(e) => setHours(Number(e.target.value))}>
                {[[24, '24 h'], [72, '3 days'], [168, '7 days'], [720, '30 days'], [1700, 'season']].map(([h, l]) => <option key={h} value={h}>{l}</option>)}
              </select>
            </div>
            {series ? (series.series.length ? <SensorCharts series={series.series} thresholds={series.thresholds} /> : <div className="text-sm text-slate-500">No observations.</div>) : <Loading what="series" />}
            <p className="text-[11px] text-slate-500 mt-1">Short gaps (≤3 h) are interpolated and flagged; dashed soil-moisture segments are SIMULATED stream readings. Humidity informs atmospheric demand only.</p>
          </div>
          {rec?.rationale && <div className="card text-xs"><div className="card-title">Decision rationale</div>{rec.rationale}{rec.details?.sensor_issues?.length ? <div className="mt-2 text-violet-800">Sensor issues: {rec.details.sensor_issues.join('; ')}</div> : null}</div>}
          <div className="card">
            <div className="card-title">Plot recommendations</div>
            <div className="max-h-96 overflow-auto">
              <table className="table">
                <thead><tr><th>Plot</th><th>Status</th><th>VWC %</th><th>Thr. %</th><th>Dr mm</th><th>RAW mm</th><th>ETc</th><th>Gross mm</th><th>Min</th><th>Stage</th><th>Next check</th></tr></thead>
                <tbody>{rows.map((r) => (
                  <tr key={r.plot_id} onClick={() => setPlotId(r.plot_id)} className={`cursor-pointer hover:bg-slate-50 ${r.plot_id === plotId ? 'bg-brand-50' : ''}`}>
                    <td className="font-medium">{r.plot_code}</td><td><StatusChip status={r.status} /></td><td>{fmt(r.soil_moisture_vwc_pct, 1)}</td><td>{fmt(r.threshold_vwc_pct, 1)}</td>
                    <td>{fmt(r.depletion_mm, 0)}</td><td>{fmt(r.raw_mm, 0)}</td><td>{fmt(r.etc_mm_day, 1)}</td><td>{fmt(r.gross_irrigation_mm, 0)}</td><td>{fmt(r.duration_min, 0)}</td>
                    <td>{r.growth_stage}</td><td>{new Date(r.next_monitoring_at).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })}</td>
                  </tr>))}</tbody>
              </table>
            </div>
          </div>
        </div>
        <div className="space-y-4">
          {rec && <ControlPanel rec={rec} state={state} onDone={() => { reload(); reloadState(); reloadEvents() }} />}
          <div className="card">
            <div className="card-title">Irrigation event history</div>
            <div className="max-h-80 overflow-auto">
              <table className="table"><thead><tr><th>Plot</th><th>Start</th><th>mm</th><th>Mode</th><th>Status</th></tr></thead>
                <tbody>{(events || []).map((e) => <tr key={e.event_id} title={e.notes}><td>{e.plot_code}</td><td>{fmtDate(e.started_at)}</td><td>{fmt(e.applied_depth_mm, 0)}</td>
                  <td>{e.operating_mode}<div className="text-[10px] text-violet-700">{e.actuation}</div></td><td>{e.status}</td></tr>)}</tbody></table>
            </div>
          </div>
          <div className="card">
            <div className="card-title">Water requirement & use by farm</div>
            <table className="table"><thead><tr><th>Farm</th><th>System</th><th>Events</th><th>Depth mm</th><th>Volume m³</th></tr></thead>
              <tbody>{(water || []).map((w) => <tr key={w.farm_code}><td>{w.farm_code}</td><td>{w.irrigation_system}</td><td>{w.n_events}</td><td>{fmt(w.total_depth_mm, 0)}</td><td>{fmtInt(w.total_volume_m3)}</td></tr>)}</tbody></table>
            <div className="text-[11px] text-slate-500 mt-2">Pending requirement (IRRIGATION REQUIRED plots): {fmt(recs.reduce((a, r) => a + (r.irrigation_volume_m3 || 0), 0), 0)} m³</div>
          </div>
        </div>
      </div>
    </div>
  )
}
function fmtInt(v) { return v == null ? '–' : Math.round(v).toLocaleString() }
