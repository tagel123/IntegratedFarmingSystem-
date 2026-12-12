import { useApp } from '../lib/context'
import { STATUS_COLORS, STATUS_ORDER, fmt, fmtDate } from '../lib/format'
import { useApi, useSocket } from '../lib/hooks'
import Plot from '../components/Plot'
import { ErrorBox, Kpi, Loading, Notice } from '../components/ui'

export default function Overview() {
  const { locationId } = useApp()
  const q = locationId ? `?location_id=${locationId}` : ''
  const { data, error, reload } = useApi(`/api/analytics/overview${q}`)
  const { data: prod } = useApi('/api/yield/production')
  const { data: alerts } = useApi(`/api/information-products/alerts/list${q}`)
  const { data: weather } = useApi('/api/weather/summary')
  useSocket('dashboard', () => reload())
  if (error) return <ErrorBox error={error} />
  if (!data) return <Loading what="overview" />
  const irr = data.irrigation_status || {}
  const env = data.environment || {}
  const y = data.yield_forecast || {}
  const src = env.any_live ? 'live sensors' : env.any_simulated ? 'SIMULATED stream' : 'stored SYNTHETIC series'
  return (
    <div className="space-y-4">
      <div className="flex items-end justify-between">
        <div>
          <h1 className="text-lg font-bold text-slate-800">Executive overview</h1>
          <p className="text-xs text-slate-500">Latest observation {fmtDate(env.as_of)} · source: {src}</p>
        </div>
      </div>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <Kpi label="Monitored agricultural area" value={fmt(data.plots.plot_area_ha, 1)} unit="ha" sub={`${data.plots.n_farms} farms`} />
        <Kpi label="Monitored plots" value={data.plots.n_plots} sub="wheat, current season" />
        <Kpi label="Active sensors" value={data.sensors.active} unit={`/ ${data.sensors.total}`} sub={`${data.sensors.warning} warning · ${data.sensors.offline} offline`} />
        <Kpi label="Average soil moisture" value={fmt(env.avg_vwc, 1)} unit="% VWC" sub="valid readings only" accent="text-sky-700" />
        <Kpi label="Average relative humidity" value={fmt(env.avg_rh, 0)} unit="%" sub={`air temperature ${fmt(env.avg_temp, 1)} °C`} accent="text-sky-700" />
        <Kpi label="Plots needing irrigation" value={irr['IRRIGATION REQUIRED'] || 0} unit={`/ ${data.plots.n_plots}`}
          sub={`${irr.MONITOR || 0} monitor · ${irr['RAINFALL DELAY'] || 0} rain delay`} accent="text-red-700" />
        <Kpi label={`Forecast wheat yield ${y.season_label || ''}`} value={fmt(y.mean_yield_t_ha)} unit="t/ha" sub={y.validation_status} accent="text-amber-700" />
        <Kpi label="Total estimated production" value={fmt(y.total_production_t, 0)} unit="t"
          sub={`90% PI ${fmt(y.production_lower_t, 0)}–${fmt(y.production_upper_t, 0)} t`} accent="text-amber-700" />
      </div>
      <Notice>Yield figures are SYNTHETIC DEMONSTRATION predictions from models trained on generated data. They become
        validated only after comparison with harvested yield measurements.</Notice>
      <div className="grid lg:grid-cols-3 gap-4">
        <div className="card">
          <div className="card-title">Irrigation status (plots)</div>
          <Plot height={260} data={[{ type: 'pie', hole: 0.55, labels: STATUS_ORDER.filter((s) => irr[s]), values: STATUS_ORDER.filter((s) => irr[s]).map((s) => irr[s]),
            marker: { colors: STATUS_ORDER.filter((s) => irr[s]).map((s) => STATUS_COLORS[s]) }, textinfo: 'value' }]}
            layout={{ margin: { l: 10, r: 10, t: 10, b: 10 }, legend: { orientation: 'v', x: 1, y: 0.5 } }} />
        </div>
        <div className="card">
          <div className="card-title">Forecast production by location (t)</div>
          {prod && <Plot height={260} data={[{ type: 'bar', x: prod.locations.map((l) => l.name.replace(' Agricultural Research Center', ' ARC')),
            y: prod.locations.map((l) => l.production_t), marker: { color: '#8d6e63' },
            error_y: { type: 'data', symmetric: false, array: prod.locations.map((l) => l.production_upper_t - l.production_t),
              arrayminus: prod.locations.map((l) => l.production_t - l.production_lower_t) } }]} layout={{ yaxis: { title: 't' } }} />}
        </div>
        <div className="card">
          <div className="card-title">Historical mean yield (harvests, t/ha)</div>
          {prod && <Plot height={260} data={['BSH', 'AMB', 'ASL'].map((c, i) => {
            const h = prod.historical.filter((r) => r.location_code === c)
            return { type: 'scatter', mode: 'lines+markers', name: c, x: h.map((r) => r.season_label), y: h.map((r) => r.mean_yield_t_ha),
              line: { color: ['#2e7d32', '#1565c0', '#ef6c00'][i] } }
          })} layout={{ yaxis: { title: 't/ha' } }} />}
        </div>
      </div>
      <div className="grid lg:grid-cols-2 gap-4">
        <div className="card">
          <div className="card-title">Open alerts <span className="text-xs font-normal text-slate-500">{alerts?.length || 0}</span></div>
          <div className="max-h-72 overflow-auto space-y-1">
            {(alerts || []).slice(0, 40).map((a) => (
              <div key={a.alert_id} className="text-xs flex gap-2 items-start border-b border-slate-100 pb-1">
                <span className={`chip ${a.severity === 'CRITICAL' ? 'bg-red-100 text-red-800' : a.severity === 'WARNING' ? 'bg-amber-100 text-amber-800' : 'bg-sky-100 text-sky-800'}`}>{a.severity}</span>
                <span className="flex-1">{a.message}</span>
              </div>
            ))}
          </div>
        </div>
        <div className="card">
          <div className="card-title">Season-to-date weather (synthetic AWS)</div>
          <table className="table">
            <thead><tr><th>Location</th><th>Tmax</th><th>Tmin</th><th>RH %</th><th>Rain mm</th><th>ETo mm</th><th>ETo mm/d</th><th>Days</th></tr></thead>
            <tbody>{(weather || []).map((w) => (
              <tr key={w.code}><td>{w.name}</td><td>{fmt(w.tmax, 1)}</td><td>{fmt(w.tmin, 1)}</td><td>{fmt(w.rh, 0)}</td><td>{fmt(w.rain_mm, 0)}</td>
                <td>{fmt(w.et0_mm, 0)}</td><td>{fmt(w.et0_mean)}</td><td>{w.n_days}</td></tr>))}</tbody>
          </table>
          <p className="text-[11px] text-slate-500 mt-2">ETo by FAO-56 Penman-Monteith. Relative humidity affects atmospheric demand only; irrigation decisions use root-zone soil moisture.</p>
        </div>
      </div>
    </div>
  )
}
