import { CategoryScale, Chart as ChartJS, Filler, Legend, LinearScale, LineElement, PointElement, TimeScale, Tooltip, BarElement } from 'chart.js'
import 'chartjs-adapter-date-fns'
import { Bar, Line } from 'react-chartjs-2'

ChartJS.register(CategoryScale, LinearScale, PointElement, LineElement, BarElement, TimeScale, Tooltip, Legend, Filler)

const base = (yTitle) => ({
  responsive: true, maintainAspectRatio: false, animation: false, interaction: { mode: 'index', intersect: false },
  plugins: { legend: { labels: { boxWidth: 10, font: { size: 10 } } } },
  scales: { x: { type: 'time', time: { tooltipFormat: 'PPpp', minUnit: 'hour', displayFormats: { hour: 'MMM d HH:mm', day: 'MMM d' } }, ticks: { font: { size: 10 }, maxTicksLimit: 8, maxRotation: 0 } },
    y: { title: { display: true, text: yTitle, font: { size: 10 } }, ticks: { font: { size: 10 } } } },
})

export default function SensorCharts({ series, thresholds }) {
  const pts = (k) => series.map((d) => ({ x: d.observed_at, y: d[k] }))
  const flat = (v) => series.length ? [{ x: series[0].observed_at, y: v }, { x: series[series.length - 1].observed_at, y: v }] : []
  const sm = {
    datasets: [
      { label: 'Soil moisture (VWC %)', data: pts('vwc_pct'), borderColor: '#1565c0', pointRadius: 0, borderWidth: 1.5,
        segment: { borderDash: (ctx) => (series[ctx.p1DataIndex]?.data_source === 'SIMULATED' ? [4, 3] : undefined) } },
      ...(thresholds ? [
        { label: 'Field capacity', data: flat(thresholds.field_capacity_vwc_pct), borderColor: '#2e7d32', borderDash: [6, 4], pointRadius: 0, borderWidth: 1 },
        { label: 'Monitor level', data: flat(Number(thresholds.monitor_vwc_pct)), borderColor: '#f9a825', borderDash: [6, 4], pointRadius: 0, borderWidth: 1 },
        { label: 'Irrigation threshold (RAW)', data: flat(thresholds.threshold_vwc_pct), borderColor: '#c62828', borderDash: [6, 4], pointRadius: 0, borderWidth: 1.5 },
        { label: 'Wilting point', data: flat(thresholds.wilting_point_vwc_pct), borderColor: '#6d4c41', borderDash: [2, 2], pointRadius: 0, borderWidth: 1 },
      ] : []),
    ],
  }
  return (
    <div className="grid md:grid-cols-2 gap-3">
      <div className="h-56 md:col-span-2"><Line data={sm} options={base('VWC %')} /></div>
      <div className="h-44"><Line data={{ datasets: [{ label: 'Relative humidity (%)', data: pts('relative_humidity_pct'), borderColor: '#00838f', pointRadius: 0, borderWidth: 1.2 }] }} options={base('%')} /></div>
      <div className="h-44"><Line data={{ datasets: [
        { label: 'Air temperature (°C)', data: pts('air_temp_c'), borderColor: '#ef6c00', pointRadius: 0, borderWidth: 1.2 },
        { label: 'Soil temperature (°C)', data: pts('soil_temp_c'), borderColor: '#8d6e63', pointRadius: 0, borderWidth: 1.2 }] }} options={base('°C')} /></div>
      <div className="h-40 md:col-span-2"><Bar data={{ datasets: [{ label: 'Rainfall (mm/h)', data: pts('rainfall_mm'), backgroundColor: '#42a5f5' }] }} options={base('mm')} /></div>
    </div>
  )
}
