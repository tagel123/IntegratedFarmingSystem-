import { useCallback, useEffect, useRef, useState } from 'react'
import { api, wsUrl } from './api'

export function useApi(path, deps = []) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(!!path)
  const load = useCallback(async () => {
    if (!path) return
    setLoading(true)
    try { setData(await api(path)); setError(null) } catch (e) { setError(e) } finally { setLoading(false) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ...deps])
  useEffect(() => { load() }, [load])
  return { data, error, loading, reload: load, setData }
}

const POLL_MS = 20000

// Live updates over WebSocket. Where WebSockets are unavailable (some serverless/container
// hosts), fall back to polling while disconnected: the 'analysis' channel replays job
// progress from /api/analytics/history; other channels emit a periodic 'refresh' event.
export function useSocket(channel, onMessage) {
  const [connected, setConnected] = useState(false)
  const cb = useRef(onMessage)
  cb.current = onMessage
  useEffect(() => {
    let ws, timer, alive = true, isOpen = false, failures = 0
    const seen = {}
    const connect = () => {
      try { ws = new WebSocket(wsUrl(channel)) } catch { failures += 1; timer = setTimeout(connect, 60000); return }
      ws.onopen = () => { isOpen = true; failures = 0; setConnected(true) }
      ws.onclose = () => {
        isOpen = false; setConnected(false); failures += 1
        if (alive) timer = setTimeout(connect, Math.min(60000, 3000 * failures))
      }
      ws.onmessage = (e) => { try { const m = JSON.parse(e.data); cb.current && cb.current(m) } catch { /* pong */ } }
    }
    const poll = async () => {
      if (!alive || isOpen || !cb.current) return
      if (channel === 'analysis') {
        try {
          const rows = await api('/api/analytics/history?limit=20')
          for (const r of rows || []) {
            const key = `${r.status}:${r.progress_pct}`
            if (seen[r.analysis_id] === key) continue
            const first = !(r.analysis_id in seen)
            seen[r.analysis_id] = key
            if (first && r.status !== 'RUNNING') continue
            const event = r.status === 'RUNNING' ? 'progress' : (r.status === 'COMPLETED' ? 'completed' : 'failed')
            cb.current({ channel, event, data: { analysis_id: r.analysis_id, status: r.status, progress_pct: r.progress_pct, message: r.message } })
          }
        } catch { /* ignore */ }
      } else if (channel !== 'sensors') {
        cb.current({ channel, event: 'refresh', data: {} })
      }
    }
    connect()
    const ping = setInterval(() => ws && ws.readyState === 1 && ws.send('ping'), 25000)
    const poller = setInterval(poll, POLL_MS)
    if (channel === 'analysis') poll()
    return () => { alive = false; clearTimeout(timer); clearInterval(ping); clearInterval(poller); ws && ws.close() }
  }, [channel])
  return connected
}
