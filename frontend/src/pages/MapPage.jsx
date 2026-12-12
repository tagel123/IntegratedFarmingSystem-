import L from 'leaflet'
import { useEffect, useMemo, useState } from 'react'
import { GeoJSON, ImageOverlay, LayersControl, MapContainer, TileLayer, useMap } from 'react-leaflet'
import PlotPanel from '../components/PlotPanel'
import { Notice } from '../components/ui'
import { api, imageUrl } from '../lib/api'
import { useApp } from '../lib/context'
import { BLUES, BROWNS, STATUS_COLORS, colorRamp, fmt } from '../lib/format'
import { useApi } from '../lib/hooks'

const ATTRS = {
  irrigation_status: { label: 'Irrigation status' },
  latest_vwc_pct: { label: 'Soil moisture (VWC %)', min: 28, max: 44, stops: BLUES },
  ndvi: { label: 'Crop condition – NDVI (Sentinel-2)', min: 0.78, max: 0.9 },
  ndre: { label: 'Crop condition – NDRE (UAV)', min: 0.28, max: 0.37 },
  predicted_yield_t_ha: { label: 'Forecast wheat yield (t/ha)', min: 3.3, max: 5.0 },
  ph: { label: 'Soil pH', min: 5.0, max: 7.6, stops: ['#d73027', '#fc8d59', '#fee090', '#e0f3f8', '#91bfdb', '#4575b4'] },
  organic_matter_pct: { label: 'Soil organic matter (%)', min: 1.8, max: 4.2, stops: BROWNS },
}

function FitBounds({ data }) {
  const map = useMap()
  useEffect(() => {
    if (data?.features?.length) {
      const b = L.geoJSON(data).getBounds()
      if (b.isValid()) map.fitBounds(b, { padding: [20, 20] })
    }
  }, [data, map])
  return null
}

export default function MapPage() {
  const { locationId } = useApp()
  const q = locationId ? `?location_id=${locationId}` : ''
  const [attr, setAttr] = useState('irrigation_status')
  const [selected, setSelected] = useState(null)
  const [overlay, setOverlay] = useState({ image: '', index: 'NDVI', texture: '' })
  const [ovData, setOvData] = useState(null)
  const { data: locs } = useApi('/api/locations/geojson')
  const { data: farms } = useApi(`/api/farms/geojson${q}`)
  const { data: plots } = useApi(`/api/plots/geojson${q}`)
  const { data: stations } = useApi(`/api/sensors/stations/geojson${q}`)
  const { data: soil } = useApi(`/api/soil/samples/geojson${q}`)
  const { data: infra } = useApi(`/api/irrigation/infrastructure/geojson${q}`)
  const { data: images } = useApi(`/api/imagery${q}`)

  useEffect(() => {
    let url
    setOvData(null)
    if (!overlay.image) return
    const [kind, id] = overlay.image.split(':')
    const qs = `index=${overlay.index}${overlay.texture ? `&texture=${overlay.texture}` : ''}`
    ;(async () => {
      const meta = await api(`/api/imagery/${kind.toLowerCase()}/${id}/overlay?${qs}`)
      url = await imageUrl(meta.png_url)
      setOvData({ url, bounds: meta.bounds, vmin: meta.vmin, vmax: meta.vmax })
    })().catch(() => setOvData(null))
    return () => url && URL.revokeObjectURL(url)
  }, [overlay])

  const style = useMemo(() => (f) => {
    const p = f.properties
    const a = ATTRS[attr]
    const fill = attr === 'irrigation_status' ? (STATUS_COLORS[p.irrigation_status] || '#bdbdbd') : colorRamp(p[attr], a.min, a.max, a.stops)
    return { color: selected === p.plot_id ? '#000' : '#ffffff', weight: selected === p.plot_id ? 3 : 1, fillColor: fill, fillOpacity: overlay.image ? 0.15 : 0.8 }
  }, [attr, selected, overlay.image])

  const onEach = (f, layer) => {
    const p = f.properties
    layer.bindTooltip(`<b>${p.code}</b><br/>${ATTRS[attr].label}: ${attr === 'irrigation_status' ? p.irrigation_status : fmt(p[attr], 3)}`)
    layer.on('click', () => setSelected(p.plot_id))
  }
  const infraStyle = (f) => ({ color: f.properties.infra_type === 'MAIN_PIPE' ? '#01579b' : '#29b6f6', weight: f.properties.infra_type === 'MAIN_PIPE' ? 3 : 1.5 })
  const infraPoint = (f, latlng) => {
    const t = f.properties.infra_type
    const fault = f.properties.operational_status === 'FAULT' || f.properties.comm_status === 'LOST'
    return L.circleMarker(latlng, { radius: t === 'VALVE' ? 3 : 5, color: fault ? '#d50000' : t === 'PUMP' ? '#e65100' : '#0277bd', fillOpacity: 1, weight: fault ? 3 : 1 })
      .bindTooltip(`${f.properties.code}<br/>${t} · ${f.properties.operational_status}/${f.properties.comm_status}`)
  }
  const a = ATTRS[attr]
  return (
    <div className="grid xl:grid-cols-[1fr_380px] gap-4">
      <div className="space-y-3">
        <div className="card flex flex-wrap gap-3 items-end">
          <label><span className="label">Plot symbology</span>
            <select className="input" value={attr} onChange={(e) => setAttr(e.target.value)}>
              {Object.entries(ATTRS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
            </select></label>
          <label><span className="label">Imagery overlay</span>
            <select className="input" value={overlay.image} onChange={(e) => setOverlay({ ...overlay, image: e.target.value })}>
              <option value="">none</option>
              {(images || []).map((i) => <option key={`${i.kind}:${i.image_id}`} value={`${i.kind}:${i.image_id}`}>{i.kind} {i.image_id} · {i.file_path.split('/').pop()}</option>)}
            </select></label>
          <label><span className="label">Index</span>
            <select className="input" value={overlay.index} onChange={(e) => setOverlay({ ...overlay, index: e.target.value })}>
              {['NDVI', 'NDRE', 'GNDVI', 'SAVI', 'OSAVI', 'CIRE', 'CIG', 'MTCI', 'EVI2'].map((i) => <option key={i}>{i}</option>)}
            </select></label>
          <label><span className="label">Texture map (GLCM)</span>
            <select className="input" value={overlay.texture} onChange={(e) => setOverlay({ ...overlay, texture: e.target.value })}>
              <option value="">off</option>{['contrast', 'homogeneity', 'entropy', 'energy', 'correlation', 'dissimilarity'].map((t) => <option key={t}>{t}</option>)}
            </select></label>
          {ovData && <div className="text-[11px] text-slate-500">overlay range {fmt(ovData.vmin, 3)} – {fmt(ovData.vmax, 3)}</div>}
        </div>
        <div className="card p-0 overflow-hidden" style={{ height: '72vh' }}>
          <MapContainer center={[8.6, 38.6]} zoom={8} style={{ height: '100%', width: '100%' }}>
            <LayersControl position="topright">
              <LayersControl.BaseLayer checked name="OpenStreetMap">
                <TileLayer url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" attribution="&copy; OpenStreetMap contributors" maxZoom={19} />
              </LayersControl.BaseLayer>
              <LayersControl.BaseLayer name="Esri World Imagery">
                <TileLayer url="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}" attribution="Esri" maxZoom={19} />
              </LayersControl.BaseLayer>
              {locs && <LayersControl.Overlay checked name="Study locations"><GeoJSON key={`l${locationId}`} data={locs} style={{ color: '#6d4c41', weight: 2, dashArray: '6 4', fillOpacity: 0.03 }}
                onEachFeature={(f, l) => l.bindTooltip(f.properties.name)} /></LayersControl.Overlay>}
              {farms && <LayersControl.Overlay checked name="Farm boundaries"><GeoJSON key={`f${locationId}`} data={farms} style={{ color: '#1b5e20', weight: 2.5, fillOpacity: 0 }}
                onEachFeature={(f, l) => l.bindTooltip(`${f.properties.name} (${f.properties.irrigation_system})`)} /></LayersControl.Overlay>}
              {plots && <LayersControl.Overlay checked name="Agricultural plots"><GeoJSON key={`p${locationId}${attr}${selected}${overlay.image}`} data={plots} style={style} onEachFeature={onEach} /></LayersControl.Overlay>}
              {infra && <LayersControl.Overlay checked name="Irrigation infrastructure"><GeoJSON key={`i${locationId}`} data={infra} style={infraStyle} pointToLayer={infraPoint} /></LayersControl.Overlay>}
              {soil && <LayersControl.Overlay name="Soil sampling locations"><GeoJSON key={`s${locationId}`} data={soil}
                pointToLayer={(f, ll) => L.circleMarker(ll, { radius: 3, color: '#795548', fillOpacity: 1 }).bindTooltip(`${f.properties.sample_code}<br/>pH ${fmt(f.properties.ph, 1)} · OM ${fmt(f.properties.organic_matter_pct, 1)} %`)} /></LayersControl.Overlay>}
              {stations && <LayersControl.Overlay checked name="IoT sensor stations">
                <GeoJSON key={`st${locationId}`} data={stations} pointToLayer={(f, ll) => {
                  const p = f.properties
                  const c = p.status === 'ACTIVE' ? '#00c853' : p.status === 'WARNING' ? '#ffab00' : '#d50000'
                  return L.circleMarker(ll, { radius: p.station_type === 'WEATHER_STATION' ? 7 : 4, color: '#000', weight: 1, fillColor: c, fillOpacity: 1 })
                    .bindTooltip(`${p.station_code} (${p.station_type})<br/>${p.status}${p.vwc_pct != null ? ` · ${fmt(p.vwc_pct, 1)} % VWC [${p.quality_flag}]` : ''}<br/>source: ${p.data_source || 'n/a'}`)
                }} /></LayersControl.Overlay>}
            </LayersControl>
            {ovData && <ImageOverlay url={ovData.url} bounds={ovData.bounds} opacity={0.9} />}
            <FitBounds data={plots} />
          </MapContainer>
        </div>
        <div className="flex flex-wrap gap-3 text-[11px] items-center">
          <b>{a.label}:</b>
          {attr === 'irrigation_status'
            ? Object.entries(STATUS_COLORS).map(([s, c]) => <span key={s} className="flex items-center gap-1"><i className="w-3 h-3 inline-block rounded" style={{ background: c }} />{s}</span>)
            : <span className="flex items-center gap-1">{fmt(a.min)} {(a.stops || ['#d73027', '#fc8d59', '#fee08b', '#d9ef8b', '#91cf60', '#1a9850']).map((c) => <i key={c} className="w-5 h-3 inline-block" style={{ background: c }} />)} {fmt(a.max)}</span>}
          <span className="ml-4">Sensors: <i className="w-2 h-2 inline-block rounded-full bg-[#00c853]" /> active <i className="w-2 h-2 inline-block rounded-full bg-[#ffab00]" /> warning <i className="w-2 h-2 inline-block rounded-full bg-[#d50000]" /> offline</span>
        </div>
      </div>
      <div className="space-y-3">
        {selected ? <PlotPanel plotId={selected} onClose={() => setSelected(null)} />
          : <div className="card text-sm text-slate-500">Click a plot to inspect soil, irrigation, crop condition and yield information.</div>}
        <Notice>All geometries are SYNTHETIC: farm and plot layouts were generated near the named locations for demonstration and are not real parcels. Storage CRS EPSG:4326; areas computed in EPSG:32637.</Notice>
      </div>
    </div>
  )
}
