export const STATUS_COLORS = {
  NORMAL: '#2e7d32',
  MONITOR: '#f9a825',
  'IRRIGATION REQUIRED': '#c62828',
  'RAINFALL DELAY': '#1565c0',
  'SENSOR WARNING': '#6a1b9a',
  'SYSTEM ERROR': '#212121',
}
export const STATUS_ORDER = Object.keys(STATUS_COLORS)

export const fmt = (v, d = 2) => (v === null || v === undefined || Number.isNaN(v) ? '–' : Number(v).toFixed(d))
export const fmtInt = (v) => (v === null || v === undefined ? '–' : Math.round(v).toLocaleString())
export const fmtDate = (v) => (v ? new Date(v).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : '–')
export const fmtDay = (v) => (v ? new Date(v).toLocaleDateString(undefined, { dateStyle: 'medium' }) : '–')

export function colorRamp(value, min, max, stops = ['#d73027', '#fc8d59', '#fee08b', '#d9ef8b', '#91cf60', '#1a9850']) {
  if (value === null || value === undefined || Number.isNaN(value)) return '#bdbdbd'
  const t = Math.max(0, Math.min(1, (value - min) / (max - min || 1)))
  return stops[Math.min(stops.length - 1, Math.floor(t * stops.length))]
}

export const BLUES = ['#eff3ff', '#c6dbef', '#9ecae1', '#6baed6', '#3182bd', '#08519c']
export const BROWNS = ['#fff7bc', '#fee391', '#fec44f', '#fe9929', '#d95f0e', '#993404']
