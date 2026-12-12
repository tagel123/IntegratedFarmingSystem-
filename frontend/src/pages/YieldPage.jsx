import { useMemo, useState } from 'react'
import Plot from '../components/Plot'
import { ErrorBox, Loading, Notice } from '../components/ui'
import { api, auth } from '../lib/api'
import { useApp } from '../lib/context'
import { fmt, fmtDate } from '../lib/format'
import { useApi, useSocket } from '../lib/hooks'

const MODEL_LABELS = { MLR: 'Multiple linear regression', RANDOM_FOREST: 'Random forest', XGBOOST: 'XGBoost', LIGHTGBM: 'LightGBM', SVR: 'Support vector regression', ENSEMBLE: 'Ensemble (top-3)' }

export default function YieldPage() {
  const { locationId } = useApp()
  const q = locationId ? `?location_id=${locationId}` : ''
  const { data: preds, error, reload } = useApi(`/api/yield/predictions${q}`)
  const { data: prod, reload: reloadProd } = useApi('/api/yield/production')
  const { data: models, reload: reloadModels } = useApi('/api/yield/models')
  const { data: vi } = useApi(`/api/vegetation-indices?index_name=NDRE&source_type=UAV${locationId ? `&location_id=${locationId}` : ''}`)
  const [job, setJob] = useState(null)
  const [model, setModel] = useState('ENSEMBLE')
  useSocket('analysis', (m) => {
    if (job && m.data.analysis_id === job.analysis_id) {
      setJob({ ...job, ...m.data, event: m.event })
      if (m.event === 'completed') { reload(); reloadProd(); reloadModels() }
    }
  })
  const sorted = useMemo(() => [...(preds || [])].sort((a, b) => b.predicted_yield_t_ha - a.predicted_yield_t_ha), [preds])
  if (error) return <ErrorBox error={error} />
  if (!preds || !models) return <Loading what="yield forecasts" />
  const m = models.find((x) => x.model_name === model) || models[0]
  const explained = models.find((x) => x.feature_importance?.permutation)
  const perm = (explained?.feature_importance?.permutation || []).slice(0, 15).reverse()
  const groups = explained?.feature_importance?.groups || {}
  const viMap = Object.fromEntries((vi || []).map((v) => [v.plot_id, v.mean]))
  const train = async () => setJob(await api('/api/yield/train', { method: 'POST' }))
  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-bold text-slate-800">Wheat yield estimation & forecasting</h1>
          <p className="text-xs text-slate-500">Season {preds[0]?.season_label} · model version {preds[0]?.model_version} · {fmtDate(preds[0]?.predicted_at)}</p>
        </div>
        <div className="flex items-center gap-2">
          {job && <span className="text-xs text-slate-600">{job.event || 'running'} {fmt(job.progress_pct, 0)}% {job.message}</span>}
          <button className="btn-primary" disabled={!auth.can('train_models') || (job && !['completed', 'failed'].includes(job.event))} onClick={train}>Retrain & forecast</button>
        </div>
      </div>
      <Notice>All forecasts below are <b>SYNTHETIC DEMONSTRATION</b> predictions (validation status: {preds[0]?.validation_status}). Models were trained on generated plot-seasons
        and are not validated against harvested yields. Uploading harvest records marks predictions VALIDATED_AGAINST_HARVEST.</Notice>
      <div className="grid lg:grid-cols-3 gap-4">
        {(prod?.locations || []).map((l) => (
          <div key={l.location_id} className="card">
            <div className="text-xs text-slate-500">{l.name}</div>
            <div className="text-2xl font-bold text-amber-700">{fmt(l.production_t, 1)} t <span className="text-sm text-slate-500">({fmt(l.production_lower_t, 0)}–{fmt(l.production_upper_t, 0)})</span></div>
            <div className="text-xs text-slate-600">{fmt(l.mean_yield_t_ha)} t/ha mean · CV {fmt(l.cv_pct, 1)} % · {l.n_plots} plots · {fmt(l.area_ha, 0)} ha</div>
          </div>
        ))}
      </div>
      <div className="card">
        <div className="card-title">Plot-level yield forecast with 90 % prediction interval (t/ha)</div>
        <Plot height={320} data={[{ type: 'bar', x: sorted.map((p) => p.plot_code), y: sorted.map((p) => p.predicted_yield_t_ha),
          marker: { color: sorted.map((p) => ({ 1: '#2e7d32', 2: '#1565c0', 3: '#ef6c00' }[p.location_id])) },
          error_y: { type: 'data', symmetric: false, array: sorted.map((p) => p.upper_t_ha - p.predicted_yield_t_ha), arrayminus: sorted.map((p) => p.predicted_yield_t_ha - p.lower_t_ha), thickness: 1, width: 2 } }]}
          layout={{ xaxis: { tickangle: -60, tickfont: { size: 8 } }, yaxis: { title: 't/ha' }, margin: { b: 80, l: 50, r: 10, t: 10 } }} />
        <div className="text-[11px] text-slate-500">Colours: green = Bishoftu, blue = Ambo, orange = Asella ARC. Interval = ensemble ± 1.645·√(RMSE²<sub>CV</sub> + model spread²).</div>
      </div>
      <div className="grid lg:grid-cols-2 gap-4">
        <div className="card">
          <div className="card-title">Model comparison (farm-grouped hold-out test set)</div>
          <table className="table">
            <thead><tr><th>Model</th><th>R²</th><th>RMSE</th><th>MAE</th><th>MAPE %</th><th>CV RMSE</th><th>Temporal R²</th></tr></thead>
            <tbody>{models.map((x) => (
              <tr key={x.model_name} onClick={() => setModel(x.model_name)} className={`cursor-pointer ${x.model_name === model ? 'bg-brand-50' : ''}`}>
                <td>{MODEL_LABELS[x.model_name]}</td><td>{fmt(x.metrics.test.r2, 3)}</td><td>{fmt(x.metrics.test.rmse, 3)}</td><td>{fmt(x.metrics.test.mae, 3)}</td>
                <td>{fmt(x.metrics.test.mape_pct, 1)}</td><td>{fmt(x.cv_metrics?.rmse, 3)}</td><td>{fmt(x.metrics.temporal?.r2, 3)}</td></tr>))}</tbody>
          </table>
          <p className="text-[11px] text-slate-500 mt-2">{models[0]?.split_strategy}. n train = {models[0]?.n_train}, n test = {models[0]?.n_test}. Ensemble members: {models.find((x) => x.model_name === 'ENSEMBLE')?.metrics?.members?.join(', ')}.</p>
        </div>
        <div className="card">
          <div className="card-title">Observed vs predicted – {MODEL_LABELS[m.model_name]} (test farms)</div>
          <Plot height={280} data={[{ type: 'scatter', mode: 'markers', x: m.metrics.test_points.map((p) => p.observed), y: m.metrics.test_points.map((p) => p.predicted), marker: { size: 6, color: '#6d4c41', opacity: 0.7 }, name: 'test plots' },
            { type: 'scatter', mode: 'lines', x: [2.5, 6], y: [2.5, 6], line: { dash: 'dash', color: '#9e9e9e' }, name: '1:1' }]}
            layout={{ xaxis: { title: 'observed (t/ha, synthetic)' }, yaxis: { title: 'predicted (t/ha)' } }} />
        </div>
        <div className="card">
          <div className="card-title">Feature importance – permutation ({explained?.model_name})</div>
          <Plot height={360} data={[{ type: 'bar', orientation: 'h', y: perm.map((p) => p.feature), x: perm.map((p) => p.importance), error_x: { type: 'data', array: perm.map((p) => p.std) }, marker: { color: '#558b2f' } }]}
            layout={{ margin: { l: 150, r: 10, t: 10, b: 40 }, xaxis: { title: 'Δ RMSE when permuted (t/ha)' } }} />
        </div>
        <div className="card">
          <div className="card-title">Importance by feature group</div>
          <Plot height={360} data={[{ type: 'pie', labels: Object.keys(groups), values: Object.values(groups).map((v) => Math.max(v, 0)), hole: 0.4 }]} layout={{ margin: { l: 10, r: 10, t: 10, b: 10 } }} />
        </div>
        <div className="card">
          <div className="card-title">Vegetation index analysis – NDRE (UAV) vs forecast yield</div>
          <Plot height={280} data={[{ type: 'scatter', mode: 'markers', x: preds.map((p) => viMap[p.plot_id]), y: preds.map((p) => p.predicted_yield_t_ha), text: preds.map((p) => p.plot_code),
            marker: { color: preds.map((p) => ({ 1: '#2e7d32', 2: '#1565c0', 3: '#ef6c00' }[p.location_id])) } }]} layout={{ xaxis: { title: 'NDRE (plot mean)' }, yaxis: { title: 'forecast t/ha' } }} />
        </div>
        <div className="card">
          <div className="card-title">Farm-level production (t)</div>
          <div className="max-h-72 overflow-auto"><table className="table">
            <thead><tr><th>Farm</th><th>Plots</th><th>Area ha</th><th>Mean t/ha</th><th>SD</th><th>Production t</th><th>90% PI</th></tr></thead>
            <tbody>{(prod?.farms || []).filter((f) => !locationId || f.location_code === ({ 1: 'BSH', 2: 'AMB', 3: 'ASL' })[locationId]).map((f) => (
              <tr key={f.farm_id}><td>{f.farm_code}</td><td>{f.n_plots}</td><td>{fmt(f.area_ha, 1)}</td><td>{fmt(f.mean_yield_t_ha)}</td><td>{fmt(f.sd_yield_t_ha)}</td>
                <td>{fmt(f.production_t, 1)}</td><td>{fmt(f.production_lower_t, 0)}–{fmt(f.production_upper_t, 0)}</td></tr>))}</tbody></table></div>
        </div>
      </div>
    </div>
  )
}
