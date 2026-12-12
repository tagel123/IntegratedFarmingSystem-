import { useState } from 'react'
import { ErrorBox, Field, Notice } from '../components/ui'
import { api, auth, uploadWithProgress } from '../lib/api'
import { fmt, fmtDate } from '../lib/format'
import { useApi, useSocket } from '../lib/hooks'

const TYPES = {
  SOIL: 'Soil dataset (CSV, Excel, GeoJSON, Shapefile ZIP, GeoPackage)',
  IMAGERY_SATELLITE: 'Satellite imagery (GeoTIFF)', IMAGERY_UAV: 'UAV imagery (multiband GeoTIFF)',
  SPECTRAL: 'Spectral reflectance (CSV, Excel – pixel or plot level)', YIELD: 'Wheat yield measurements',
  CROP_OBSERVATION: 'Crop observations', IRRIGATION: 'Irrigation records', WEATHER: 'Weather observations',
  SENSOR: 'Sensor measurements', FIELD_SURVEY: 'Field survey dataset',
}

function QualityReport({ res }) {
  const q = res.quality_report || {}
  return (
    <div className="space-y-2 text-xs">
      <div className="flex gap-3 flex-wrap">
        <span><b>Status:</b> {res.status}</span><span><b>Format:</b> {res.file_format}</span><span><b>CRS:</b> {res.crs_detected || '–'}</span>
        {q.n_rows != null && <span><b>Rows:</b> {q.n_rows}</span>}{q.n_columns != null && <span><b>Columns:</b> {q.n_columns}</span>}
        {q.duplicate_rows != null && <span><b>Duplicates:</b> {q.duplicate_rows}</span>}
        {q.geometry_types && <span><b>Geometry:</b> {JSON.stringify(q.geometry_types)}</span>}
      </div>
      {q.issues?.length > 0 && <div className="bg-red-50 text-red-800 rounded p-2"><b>Issues (must fix):</b><ul className="list-disc pl-4">{q.issues.map((i) => <li key={i}>{i}</li>)}</ul></div>}
      {q.warnings?.length > 0 && <div className="bg-amber-50 text-amber-900 rounded p-2"><b>Warnings:</b><ul className="list-disc pl-4">{q.warnings.map((i) => <li key={i}>{i}</li>)}</ul></div>}
      {q.missing_values && Object.keys(q.missing_values).length > 0 && <div><b>Missing values:</b> {Object.entries(q.missing_values).map(([k, v]) => `${k}: ${v}`).join(', ')}</div>}
      {q.column_mapping && Object.keys(q.column_mapping).length > 0 && <div><b>Recognised columns:</b> {Object.entries(q.column_mapping).map(([k, v]) => `${k}→${v}`).join(', ')}</div>}
      {q.raster && <div><b>Raster:</b> {q.raster.width}×{q.raster.height} px, {q.raster.count} bands, {q.raster.dtype}, resolution {q.raster.resolution?.map((r) => fmt(r, 2)).join(' × ')}, bands {JSON.stringify(q.band_mapping)}</div>}
      {res.preview?.rows?.length > 0 && (
        <div className="max-h-56 overflow-auto border rounded"><table className="table">
          <thead><tr>{res.preview.columns.slice(0, 14).map((c) => <th key={c}>{c}</th>)}</tr></thead>
          <tbody>{res.preview.rows.slice(0, 12).map((r, n) => <tr key={n}>{res.preview.columns.slice(0, 14).map((c) => <td key={c}>{String(r[c] ?? '')}</td>)}</tr>)}</tbody>
        </table></div>
      )}
    </div>
  )
}

export default function DataManagement() {
  const { data: uploads, reload, error } = useApi('/api/uploads')
  const { data: history, reload: reloadHist } = useApi('/api/analytics/history?limit=40')
  const { data: locations } = useApi('/api/locations')
  const { data: farms } = useApi('/api/farms')
  const { data: plots } = useApi('/api/plots')
  const [dataType, setDataType] = useState('SOIL')
  const [progress, setProgress] = useState(null)
  const [result, setResult] = useState(null)
  const [err, setErr] = useState(null)
  const [drag, setDrag] = useState(false)
  const [sel, setSel] = useState({ location_id: '', farm_id: '', plot_id: '', observation_date: '', analysis_type: 'AUTO', authorize_training: false, is_synthetic: false })
  const [live, setLive] = useState({})
  useSocket('analysis', (m) => { setLive((l) => ({ ...l, [m.data.analysis_id]: m.data })); if (m.event !== 'progress') { reload(); reloadHist() } })
  const canUpload = auth.can('upload')

  const send = async (file) => {
    setErr(null); setResult(null); setProgress(0)
    try { setResult(await uploadWithProgress(file, dataType, setProgress)); reload() } catch (e) { setErr(e) } finally { setProgress(null) }
  }
  const confirm = async () => {
    const body = Object.fromEntries(Object.entries(sel).map(([k, v]) => [k, v === '' ? null : (['location_id', 'farm_id', 'plot_id'].includes(k) ? Number(v) : v)]))
    try { const r = await api(`/api/uploads/${result.dataset_id}/confirm`, { method: 'POST', body: { ...body, data_type: result.data_type } }); setResult({ ...result, status: 'PROCESSING', analysis_id: r.analysis_id }); reload(); reloadHist() } catch (e) { setErr(e) }
  }
  return (
    <div className="space-y-4">
      <h1 className="text-lg font-bold text-slate-800">Data management & upload portal</h1>
      <div className="grid xl:grid-cols-2 gap-4">
        <div className="card space-y-3">
          <div className="card-title">1 · Upload a dataset</div>
          <Field label="Data type"><select className="input" value={dataType} onChange={(e) => setDataType(e.target.value)}>{Object.entries(TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
          <label onDragOver={(e) => { e.preventDefault(); setDrag(true) }} onDragLeave={() => setDrag(false)}
            onDrop={(e) => { e.preventDefault(); setDrag(false); canUpload && e.dataTransfer.files[0] && send(e.dataTransfer.files[0]) }}
            className={`block border-2 border-dashed rounded-xl p-8 text-center text-sm cursor-pointer ${drag ? 'border-brand-500 bg-brand-50' : 'border-slate-300'}`}>
            <input type="file" className="hidden" disabled={!canUpload} onChange={(e) => e.target.files[0] && send(e.target.files[0])} />
            {canUpload ? 'Drag & drop a file here, or click to choose' : 'Your role cannot upload data'}
            <div className="text-[11px] text-slate-500 mt-1">Validated for size, format and content before anything is stored in the database.</div>
          </label>
          {progress !== null && <div className="w-full bg-slate-200 rounded h-2"><div className="bg-brand-600 h-2 rounded" style={{ width: `${progress}%` }} /></div>}
          <ErrorBox error={err} />
          <Notice tone="blue">Sample files to try: <code>data/samples/</code> in the repository (soil CSV, spectral CSV, yield CSV, weather CSV, sensor CSV, plots GeoJSON).</Notice>
        </div>
        <div className="card space-y-3">
          <div className="card-title">2 · Review data quality and confirm</div>
          {!result ? <div className="text-sm text-slate-500">Upload a file to see its metadata, CRS, attributes, missing values, duplicates and preview.</div> : (
            <>
              <div className="text-xs font-semibold">{result.dataset_id}</div>
              <QualityReport res={result} />
              {result.status === 'VALIDATED' && (
                <div className="grid grid-cols-2 gap-2 border-t pt-3">
                  <Field label="Study location"><select className="input" value={sel.location_id} onChange={(e) => setSel({ ...sel, location_id: e.target.value })}><option value="">–</option>{(locations || []).map((l) => <option key={l.location_id} value={l.location_id}>{l.name}</option>)}</select></Field>
                  <Field label="Farm"><select className="input" value={sel.farm_id} onChange={(e) => setSel({ ...sel, farm_id: e.target.value })}><option value="">–</option>{(farms || []).filter((f) => !sel.location_id || f.location_id === Number(sel.location_id)).map((f) => <option key={f.farm_id} value={f.farm_id}>{f.code}</option>)}</select></Field>
                  <Field label="Plot (if not in file)"><select className="input" value={sel.plot_id} onChange={(e) => setSel({ ...sel, plot_id: e.target.value })}><option value="">–</option>{(plots || []).filter((p) => !sel.farm_id || p.farm_id === Number(sel.farm_id)).map((p) => <option key={p.plot_id} value={p.plot_id}>{p.code}</option>)}</select></Field>
                  <Field label="Observation date"><input className="input" type="date" value={sel.observation_date} onChange={(e) => setSel({ ...sel, observation_date: e.target.value })} /></Field>
                  <Field label="Analysis type"><select className="input" value={sel.analysis_type} onChange={(e) => setSel({ ...sel, analysis_type: e.target.value })}>
                    {['AUTO', 'SOIL_PROPERTY_ANALYSIS', 'SPATIAL_INTERPOLATION', 'RASTER_PREPROCESSING', 'VEGETATION_INDICES', 'YIELD_VALIDATION', 'INGEST_ONLY'].map((a) => <option key={a}>{a}</option>)}</select></Field>
                  <div className="text-xs space-y-1 pt-4">
                    <label className="flex gap-2"><input type="checkbox" checked={sel.is_synthetic} onChange={(e) => setSel({ ...sel, is_synthetic: e.target.checked })} />Data are synthetic/test data</label>
                    {result.data_type === 'YIELD' && <label className="flex gap-2"><input type="checkbox" disabled={!auth.can('train_models')} checked={sel.authorize_training} onChange={(e) => setSel({ ...sel, authorize_training: e.target.checked })} />Authorise adding to model training data</label>}
                  </div>
                  <div className="col-span-2 flex gap-2">
                    <button className="btn-primary" onClick={confirm}>Confirm & insert into database</button>
                    <button className="btn-secondary" onClick={async () => { await api(`/api/uploads/${result.dataset_id}/reject`, { method: 'POST' }); setResult(null); reload() }}>Reject</button>
                  </div>
                </div>
              )}
              {result.analysis_id && live[result.analysis_id] && <div className="text-xs">Processing: {fmt(live[result.analysis_id].progress_pct, 0)}% – {live[result.analysis_id].message || live[result.analysis_id].status}</div>}
            </>
          )}
        </div>
      </div>
      <div className="card">
        <div className="card-title">Uploaded datasets</div>
        <ErrorBox error={error} />
        <div className="max-h-80 overflow-auto"><table className="table">
          <thead><tr><th>File</th><th>Type</th><th>Format</th><th>Size</th><th>Status</th><th>CRS</th><th>By</th><th>Uploaded</th><th>Issues / warnings</th></tr></thead>
          <tbody>{(uploads || []).map((u) => <tr key={u.dataset_id} className="cursor-pointer hover:bg-slate-50" onClick={async () => setResult(await api(`/api/uploads/${u.dataset_id}`))}>
            <td>{u.original_filename}</td><td>{u.data_type}</td><td>{u.file_format}</td><td>{fmt(u.file_size_bytes / 1024, 0)} kB</td>
            <td><span className={`chip ${u.status === 'PROCESSED' ? 'bg-emerald-100 text-emerald-800' : u.status === 'FAILED' || u.status === 'INVALID' ? 'bg-red-100 text-red-800' : 'bg-slate-100'}`}>{u.status}</span></td>
            <td>{u.crs_detected}</td><td>{u.username}</td><td>{fmtDate(u.uploaded_at)}</td><td className="text-[10px]">{[...(u.issues || []), ...(u.warnings || [])].join('; ').slice(0, 120) || u.error_message}</td></tr>)}</tbody>
        </table></div>
      </div>
      <div className="card">
        <div className="card-title">Analysis history & processing status</div>
        <div className="max-h-80 overflow-auto"><table className="table">
          <thead><tr><th>Type</th><th>Status</th><th>Progress</th><th>Message</th><th>User</th><th>Started</th><th>Finished</th></tr></thead>
          <tbody>{(history || []).map((h) => { const l = live[h.analysis_id]; return <tr key={h.analysis_id}><td>{h.analysis_type}</td><td>{l?.status || h.status}</td><td>{fmt(l?.progress_pct ?? h.progress_pct, 0)}%</td>
            <td className="max-w-xs truncate">{l?.message || h.message}</td><td>{h.username}</td><td>{fmtDate(h.started_at)}</td><td>{fmtDate(h.finished_at)}</td></tr> })}</tbody>
        </table></div>
      </div>
    </div>
  )
}
