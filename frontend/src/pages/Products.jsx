import { useEffect, useState } from 'react'
import { ErrorBox, Field, Notice } from '../components/ui'
import { api, auth, download, imageUrl } from '../lib/api'
import { useApp } from '../lib/context'
import { fmt, fmtDate } from '../lib/format'
import { useApi } from '../lib/hooks'

export default function Products() {
  const { locationId } = useApp()
  const { data: cat } = useApi('/api/information-products/catalog')
  const { data: products, reload } = useApi('/api/information-products')
  const { data: alerts, reload: reloadAlerts } = useApi(`/api/information-products/alerts/list${locationId ? `?location_id=${locationId}` : ''}`)
  const { data: recs } = useApi(`/api/irrigation/recommendations${locationId ? `?location_id=${locationId}` : ''}&status=IRRIGATION%20REQUIRED`.replace('recommendations&', 'recommendations?'))
  const { data: images } = useApi('/api/imagery')
  const [layer, setLayer] = useState('irrigation_requirement')
  const [preview, setPreview] = useState(null)
  const [busy, setBusy] = useState(null)
  const [err, setErr] = useState(null)
  const [report, setReport] = useState('irrigation')
  const [dataset, setDataset] = useState('plots')
  const [format, setFormat] = useState('XLSX')
  const [img, setImg] = useState('UAV:1')
  const [index, setIndex] = useState('NDVI')
  const can = auth.can('generate_products')
  useEffect(() => {
    let u
    setPreview(null)
    imageUrl(`/api/information-products/map-preview.png?layer=${layer}${locationId ? `&location_id=${locationId}` : ''}`).then((x) => { u = x; setPreview(x) }).catch(() => {})
    return () => u && URL.revokeObjectURL(u)
  }, [layer, locationId])
  const run = async (key, path, body) => {
    setBusy(key); setErr(null)
    try { const r = await api(path, { method: 'POST', body: { ...body, location_id: locationId } }); await download(r.download_url); reload() } catch (e) { setErr(e) } finally { setBusy(null) }
  }
  return (
    <div className="space-y-4">
      <h1 className="text-lg font-bold text-slate-800">Agricultural information products</h1>
      <Notice>Every product records location, date, data sources, methodology and limitations. Products built from the demonstration database are labelled SYNTHETIC DEMONSTRATION DATA.</Notice>
      <ErrorBox error={err} />
      <div className="grid xl:grid-cols-[1.3fr_1fr] gap-4">
        <div className="card space-y-2">
          <div className="card-title"><span>Spatial information products (maps)</span>
            <div className="flex gap-2"><select className="input" value={layer} onChange={(e) => setLayer(e.target.value)}>{Object.entries(cat?.maps || {}).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
              <button className="btn-primary" disabled={!can || busy} onClick={() => run('map', '/api/information-products/maps', { layer })}>{busy === 'map' ? '…' : 'PNG'}</button></div></div>
          {preview ? <img src={preview} alt="map preview" className="w-full rounded border" /> : <div className="text-sm text-slate-500 p-8">Rendering map…</div>}
        </div>
        <div className="space-y-4">
          <div className="card space-y-2">
            <div className="card-title">Analytical reports (PDF)</div>
            <Field label="Report"><select className="input" value={report} onChange={(e) => setReport(e.target.value)}>{Object.entries(cat?.reports || {}).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
            <button className="btn-primary" disabled={!can || busy} onClick={() => run('report', '/api/information-products/reports', { report_type: report })}>{busy === 'report' ? 'Generating…' : 'Generate PDF report'}</button>
          </div>
          <div className="card space-y-2">
            <div className="card-title">Dataset exports</div>
            <div className="grid grid-cols-2 gap-2">
              <Field label="Dataset"><select className="input" value={dataset} onChange={(e) => setDataset(e.target.value)}>{(cat?.datasets || []).map((d) => <option key={d}>{d}</option>)}</select></Field>
              <Field label="Format"><select className="input" value={format} onChange={(e) => setFormat(e.target.value)}>{['CSV', 'XLSX', 'GEOJSON'].map((f) => <option key={f}>{f}</option>)}</select></Field>
            </div>
            <button className="btn-primary" disabled={!can || busy} onClick={() => run('export', '/api/information-products/exports', { dataset, format })}>{busy === 'export' ? '…' : 'Export'}</button>
          </div>
          <div className="card space-y-2">
            <div className="card-title">Raster products (GeoTIFF)</div>
            <div className="grid grid-cols-2 gap-2">
              <Field label="Image"><select className="input" value={img} onChange={(e) => setImg(e.target.value)}>{(images || []).map((i) => <option key={`${i.kind}:${i.image_id}`} value={`${i.kind}:${i.image_id}`}>{i.kind} {i.image_id}</option>)}</select></Field>
              <Field label="Index"><select className="input" value={index} onChange={(e) => setIndex(e.target.value)}>{['NDVI', 'NDRE', 'GNDVI', 'SAVI', 'OSAVI', 'CIRE', 'EVI2'].map((i) => <option key={i}>{i}</option>)}</select></Field>
            </div>
            <div className="flex gap-2">
              <button className="btn-primary" disabled={!can || busy} onClick={() => run('tif', '/api/information-products/rasters', { product: 'index_geotiff', kind: img.split(':')[0], image_id: Number(img.split(':')[1]), index })}>Index GeoTIFF</button>
              <button className="btn-secondary" disabled={!can || busy || !locationId} title={locationId ? '' : 'Select a location in the header'} onClick={() => run('idw', '/api/information-products/rasters', { product: 'soil_moisture_idw' })}>Soil-moisture surface (IDW)</button>
            </div>
          </div>
        </div>
      </div>
      <div className="grid xl:grid-cols-2 gap-4">
        <div className="card">
          <div className="card-title">Operational alerts & notifications</div>
          <div className="max-h-80 overflow-auto space-y-1">{(alerts || []).map((a) => (
            <div key={a.alert_id} className="text-xs flex gap-2 items-center border-b border-slate-100 pb-1">
              <span className={`chip ${a.severity === 'CRITICAL' ? 'bg-red-100 text-red-800' : a.severity === 'WARNING' ? 'bg-amber-100 text-amber-800' : 'bg-sky-100 text-sky-800'}`}>{a.alert_type.replace('_', ' ')}</span>
              <span className="flex-1">{a.message}</span>
              <button className="btn-secondary !py-0" onClick={async () => { await api(`/api/information-products/alerts/${a.alert_id}/acknowledge`, { method: 'POST' }); reloadAlerts() }}>Ack</button>
            </div>))}</div>
        </div>
        <div className="card">
          <div className="card-title">Current irrigation recommendations (IRRIGATION REQUIRED)</div>
          <table className="table"><thead><tr><th>Plot</th><th>VWC %</th><th>Gross mm</th><th>Minutes</th><th>m³</th></tr></thead>
            <tbody>{(recs || []).map((r) => <tr key={r.plot_id}><td>{r.plot_code}</td><td>{fmt(r.soil_moisture_vwc_pct, 1)}</td><td>{fmt(r.gross_irrigation_mm, 0)}</td><td>{fmt(r.duration_min, 0)}</td><td>{fmt(r.irrigation_volume_m3, 0)}</td></tr>)}</tbody></table>
        </div>
      </div>
      <div className="card">
        <div className="card-title">Generated products</div>
        <div className="max-h-96 overflow-auto"><table className="table">
          <thead><tr><th>Title</th><th>Category</th><th>Format</th><th>Size</th><th>Generated</th><th>By</th><th>Limitations</th><th /></tr></thead>
          <tbody>{(products || []).map((p) => <tr key={p.product_id}><td>{p.title}</td><td>{p.category}</td><td>{p.file_format}</td><td>{fmt((p.file_size_bytes || 0) / 1024, 0)} kB</td>
            <td>{fmtDate(p.generated_at)}</td><td>{p.generated_by}</td><td className="text-[10px] max-w-xs truncate" title={p.limitations}>{p.limitations}</td>
            <td><button className="btn-secondary !py-0" onClick={() => download(`/api/information-products/${p.product_id}/download`)}>Download</button></td></tr>)}</tbody>
        </table></div>
      </div>
    </div>
  )
}
