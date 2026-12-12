import { useEffect, useState } from 'react'
import Plot from '../components/Plot'
import { Loading, Notice, SourceBadge } from '../components/ui'
import { api, auth, imageUrl } from '../lib/api'
import { useApp } from '../lib/context'
import { fmt, fmtDate } from '../lib/format'
import { useApi, useSocket } from '../lib/hooks'

const WL = { green: 560, red: 665, red_edge: 705, nir: 842 }
const BAND_COLORS = { green: '#2e7d32', red: '#c62828', red_edge: '#ad1457', nir: '#4e342e' }

export default function RemoteSensing() {
  const { locationId } = useApp()
  const q = locationId ? `?location_id=${locationId}` : ''
  const { data: images, reload } = useApi(`/api/imagery${q}`)
  const { data: defs } = useApi('/api/imagery/indices/definitions')
  const { data: sig } = useApi('/api/spectral/signatures')
  const { data: spectra } = useApi(`/api/spectral/plots${q}`)
  const { data: viSum } = useApi('/api/vegetation-indices/summary')
  const { data: tex } = useApi(`/api/texture${q}`)
  const [sel, setSel] = useState(null)
  const [index, setIndex] = useState('NDVI')
  const [hist, setHist] = useState(null)
  const [png, setPng] = useState(null)
  const [pix, setPix] = useState(null)
  const [jobs, setJobs] = useState({})
  useSocket('analysis', (m) => { setJobs((j) => ({ ...j, [m.data.analysis_id]: m })); if (m.event === 'completed') reload() })
  useEffect(() => { if (!sel && images?.length) setSel(images.find((i) => i.kind === 'UAV') || images[0]) }, [images, sel])
  useEffect(() => {
    if (!sel) return
    setHist(null); setPng(null); setPix(null)
    const k = sel.kind.toLowerCase()
    api(`/api/imagery/${k}/${sel.image_id}/histograms`).then(setHist)
    let u
    imageUrl(`/api/imagery/${k}/${sel.image_id}/overlay.png?index=${index}`).then((x) => { u = x; setPng(x) })
    return () => u && URL.revokeObjectURL(u)
  }, [sel, index])
  const firstPlot = spectra?.find((s) => images && sel && s.source_type === sel.kind)
  const pixelEstimate = async () => {
    const plots = await api(`/api/plots${sel.farm_id ? `?farm_id=${sel.farm_id}` : `?location_id=${sel.location_id}`}`)
    if (plots.length) setPix({ plot: plots[0].code, ...(await api(`/api/yield/pixel-estimate/${sel.kind.toLowerCase()}/${sel.image_id}?plot_id=${plots[0].plot_id}`)) })
  }
  if (!images) return <Loading what="imagery" />
  return (
    <div className="space-y-4">
      <h1 className="text-lg font-bold text-slate-800">Remote sensing & spectral feature extraction</h1>
      <Notice>Imagery is SYNTHETIC: Sentinel-2-like (10 m) and UAV-like (1 m) 4-band GeoTIFFs rendered from the simulated canopy. The same pipeline processes real Sentinel-2 L2A or UAV uploads.</Notice>
      <div className="grid xl:grid-cols-[1fr_1fr] gap-4">
        <div className="card">
          <div className="card-title">Image catalogue</div>
          <div className="max-h-80 overflow-auto"><table className="table">
            <thead><tr><th>Kind</th><th>File</th><th>Date</th><th>Res.</th><th>Cloud %</th><th>Status</th><th /></tr></thead>
            <tbody>{images.map((i) => (
              <tr key={`${i.kind}${i.image_id}`} className={`cursor-pointer ${sel?.kind === i.kind && sel?.image_id === i.image_id ? 'bg-brand-50' : ''}`} onClick={() => setSel(i)}>
                <td>{i.kind}</td><td className="truncate max-w-[180px]">{i.file_path.split('/').pop()}</td><td>{fmtDate(i.acquired_at).split(',')[0]}</td><td>{i.resolution_m} m</td>
                <td>{fmt(i.cloud_cover, 1)}</td><td>{i.status} {i.is_synthetic && <SourceBadge synthetic />}</td>
                <td><button className="btn-secondary !py-0.5" disabled={!auth.can('process')} onClick={async (e) => { e.stopPropagation(); await api(`/api/imagery/${i.kind.toLowerCase()}/${i.image_id}/process`, { method: 'POST' }) }}>Process</button></td>
              </tr>))}</tbody></table></div>
          {Object.values(jobs).slice(-1).map((j) => <div key={j.data.analysis_id} className="text-[11px] text-slate-600 mt-1">Job {j.event}: {fmt(j.data.progress_pct, 0)}% {j.data.message}</div>)}
          {sel?.preprocessing_log && <div className="mt-3"><div className="label">Preprocessing log</div>
            <ul className="text-[11px] text-slate-600 list-disc pl-4">{sel.preprocessing_log.map((l, n) => <li key={n}>{l}</li>)}</ul></div>}
        </div>
        <div className="card">
          <div className="card-title">
            <span>Vegetation index map</span>
            <select className="input w-28" value={index} onChange={(e) => setIndex(e.target.value)}>{Object.keys(defs || { NDVI: 1 }).map((k) => <option key={k}>{k}</option>)}</select>
          </div>
          {png ? <img src={png} alt="index map" className="w-full max-h-80 object-contain bg-slate-50 rounded" /> : <Loading what="map" />}
          {defs?.[index] && <div className="text-[11px] text-slate-600 mt-2"><b>{index}</b> = {defs[index].formula} · bands: {defs[index].bands.join(', ')} · {defs[index].reference}</div>}
        </div>
        <div className="card">
          <div className="card-title">Reflectance histograms (individual band distributions)</div>
          {hist ? <Plot height={280} data={Object.entries(hist.bands).map(([k, h]) => ({ type: 'scatter', mode: 'lines', line: { shape: 'hvh', color: BAND_COLORS[k] }, name: `${k} (μ ${fmt(h.mean, 3)})`,
            x: h.edges.slice(0, -1), y: h.counts }))} layout={{ xaxis: { title: 'surface reflectance' }, yaxis: { title: 'pixels' } }} /> : <Loading what="histograms" />}
        </div>
        <div className="card">
          <div className="card-title">Spectral signatures (plot means)</div>
          <Plot height={280} data={[...(sig || []).map((s) => ({ type: 'scatter', mode: 'lines+markers', name: `${s.location_code} ${s.source_type}`,
            x: Object.values(WL), y: [s.green, s.red, s.red_edge, s.nir] })),
          ...(firstPlot ? [{ type: 'scatter', mode: 'lines', line: { dash: 'dot' }, name: `${firstPlot.plot_code}`, x: Object.values(WL), y: [firstPlot.green, firstPlot.red, firstPlot.red_edge, firstPlot.nir] }] : [])]}
            layout={{ xaxis: { title: 'wavelength (nm)' }, yaxis: { title: 'reflectance' } }} />
        </div>
        <div className="card">
          <div className="card-title">Plot-level spectral statistics (index means by location and source)</div>
          <div className="max-h-72 overflow-auto"><table className="table">
            <thead><tr><th>Location</th><th>Source</th><th>Index</th><th>Mean</th><th>SD between plots</th><th>n</th></tr></thead>
            <tbody>{(viSum || []).map((v, n) => <tr key={n}><td>{v.location_code}</td><td>{v.source_type}</td><td>{v.index_name}</td><td>{fmt(v.mean, 3)}</td><td>{fmt(v.sd_between_plots, 3)}</td><td>{v.n_plots}</td></tr>)}</tbody></table></div>
        </div>
        <div className="card">
          <div className="card-title">GLCM texture features (UAV, NDVI layer, 32 grey levels, d = 1, 4 directions)</div>
          <div className="max-h-72 overflow-auto"><table className="table">
            <thead><tr><th>Plot</th><th>Contrast</th><th>Dissim.</th><th>Homog.</th><th>Energy</th><th>Corr.</th><th>ASM</th><th>Entropy</th><th>CV %</th></tr></thead>
            <tbody>{(tex || []).map((t) => <tr key={t.plot_id}><td>{t.plot_code}</td><td>{fmt(t.contrast, 1)}</td><td>{fmt(t.dissimilarity)}</td><td>{fmt(t.homogeneity, 3)}</td>
              <td>{fmt(t.energy, 3)}</td><td>{fmt(t.correlation, 3)}</td><td>{fmt(t.asm, 4)}</td><td>{fmt(t.entropy)}</td><td>{fmt(t.cv_pct, 1)}</td></tr>)}</tbody></table></div>
        </div>
        <div className="card xl:col-span-2">
          <div className="card-title">Pixel-level yield estimate <button className="btn-secondary" disabled={!sel} onClick={pixelEstimate}>Estimate first plot of selected image</button></div>
          {pix && <div className="grid md:grid-cols-[260px_1fr] gap-3 text-xs">
            <div>Plot {pix.plot}: mean {fmt(pix.mean)} t/ha, SD {fmt(pix.sd)}, P10–P90 {fmt(pix.p10)}–{fmt(pix.p90)} ({pix.n_pixels} px)<br /><span className="text-slate-500">{pix.method}</span></div>
            <Plot height={200} data={[{ type: 'bar', x: pix.histogram.edges.slice(0, -1), y: pix.histogram.counts, marker: { color: '#a1887f' } }]} layout={{ xaxis: { title: 't/ha' }, yaxis: { title: 'pixels' } }} />
          </div>}
        </div>
      </div>
    </div>
  )
}
