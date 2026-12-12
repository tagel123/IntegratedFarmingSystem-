import { fmt, fmtDate } from '../lib/format'
import { useApi } from '../lib/hooks'
import { Loading, SourceBadge, StatusChip } from './ui'

export default function PlotPanel({ plotId, onClose }) {
  const { data: p } = useApi(plotId ? `/api/plots/${plotId}` : null, [plotId])
  if (!plotId) return null
  if (!p) return <div className="card"><Loading what="plot" /></div>
  const r = p.recommendation || {}
  const top = (p.soil_samples || []).find((s) => s.depth_top_cm === 0) || {}
  const vi = Object.fromEntries((p.vegetation_indices || []).filter((v) => v.source_type === 'UAV').map((v) => [v.index_name, v.mean]))
  return (
    <div className="card space-y-3 text-xs">
      <div className="flex items-center justify-between">
        <div>
          <div className="text-base font-bold text-slate-800">{p.code}</div>
          <div className="text-slate-500">{p.farm_code} · {p.location_code} · {fmt(p.area_ha, 2)} ha</div>
        </div>
        <div className="flex gap-1 items-center"><SourceBadge synthetic={p.is_synthetic} /><button className="btn-secondary" onClick={onClose}>✕</button></div>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <div><span className="label">Crop</span>Wheat · {p.crop?.variety} · sown {p.crop?.sowing_date}</div>
        <div><span className="label">Growth stage</span>{r.growth_stage} (DAS {fmt(r.das, 0)})</div>
        <div><span className="label">Irrigation status</span><StatusChip status={r.status} /></div>
        <div><span className="label">Soil moisture / threshold</span>{fmt(r.soil_moisture_vwc_pct, 1)} % / {fmt(r.threshold_vwc_pct, 1)} %</div>
        <div><span className="label">Depletion / RAW / TAW</span>{fmt(r.depletion_mm, 0)} / {fmt(r.raw_mm, 0)} / {fmt(r.taw_mm, 0)} mm</div>
        <div><span className="label">Recommended gross depth</span>{fmt(r.gross_irrigation_mm, 1)} mm · {fmt(r.duration_min, 0)} min</div>
        <div><span className="label">Forecast yield</span>{fmt(p.predicted_yield_t_ha)} t/ha ({fmt(p.lower_t_ha)}–{fmt(p.upper_t_ha)})</div>
        <div><span className="label">Forecast production</span>{fmt(p.predicted_production_t, 1)} t</div>
      </div>
      <div>
        <span className="label">Topsoil (0–30 cm)</span>
        pH {fmt(top.ph, 1)} · OM {fmt(top.organic_matter_pct, 1)} % · EC {fmt(top.ec_ds_m, 2)} dS/m · {top.texture_class} (clay {fmt(top.clay_pct, 0)} %) ·
        FC {fmt(top.field_capacity_vwc, 3)} · WP {fmt(top.wilting_point_vwc, 3)} · AWC {fmt(top.available_water_capacity_mm_m, 0)} mm/m
      </div>
      <div><span className="label">UAV indices</span>NDVI {fmt(vi.NDVI, 3)} · NDRE {fmt(vi.NDRE, 3)} · GNDVI {fmt(vi.GNDVI, 3)} · CIre {fmt(vi.CIRE, 2)}</div>
      <div>
        <span className="label">Yield history (t/ha)</span>
        <div className="flex flex-wrap gap-1">{(p.yield_history || []).map((h) => <span key={h.season_label} className="chip bg-slate-100">{h.season_label}: {fmt(h.grain_yield_t_ha)}</span>)}</div>
      </div>
      <div>
        <span className="label">Recent irrigation events</span>
        {(p.irrigation_events || []).slice(0, 4).map((e) => (
          <div key={e.event_id}>{fmtDate(e.started_at)} · {fmt(e.applied_depth_mm, 0)} mm · {e.status} · <b>{e.actuation}</b></div>
        ))}
      </div>
      {r.rationale && <div className="bg-slate-50 rounded p-2 text-[11px] text-slate-600">{r.rationale}</div>}
    </div>
  )
}
