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

export function useSocket(channel, onMessage) {
  const [connected, setConnected] = useState(false)
  const cb = useRef(onMessage)
  cb.current = onMessage
  useEffect(() => {
    let ws, timer, alive = true
    const connect = () => {
      ws = new WebSocket(wsUrl(channel))
      ws.onopen = () => setConnected(true)
      ws.onclose = () => { setConnected(false); if (alive) timer = setTimeout(connect, 3000) }
      ws.onmessage = (e) => { try { const m = JSON.parse(e.data); cb.current && cb.current(m) } catch { /* pong */ } }
    }
    connect()
    const ping = setInterval(() => ws && ws.readyState === 1 && ws.send('ping'), 25000)
    return () => { alive = false; clearTimeout(timer); clearInterval(ping); ws && ws.close() }
  }, [channel])
  return connected
}
