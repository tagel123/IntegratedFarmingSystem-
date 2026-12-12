const TOKEN_KEY = 'agri_token'
const USER_KEY = 'agri_user'

export const auth = {
  get token() { return localStorage.getItem(TOKEN_KEY) },
  get user() { try { return JSON.parse(localStorage.getItem(USER_KEY)) } catch { return null } },
  save(data) {
    localStorage.setItem(TOKEN_KEY, data.access_token)
    localStorage.setItem(USER_KEY, JSON.stringify({ ...data.user, permissions: data.permissions }))
  },
  clear() { localStorage.removeItem(TOKEN_KEY); localStorage.removeItem(USER_KEY) },
  can(p) { return (auth.user?.permissions || []).includes(p) },
}

export class ApiError extends Error {
  constructor(status, detail) {
    super(typeof detail === 'string' ? detail : detail?.message || JSON.stringify(detail))
    this.status = status
    this.detail = detail
  }
}

export async function api(path, { method = 'GET', body, form, raw } = {}) {
  const headers = {}
  if (auth.token) headers.Authorization = `Bearer ${auth.token}`
  let payload
  if (form) payload = form
  else if (body !== undefined) { headers['Content-Type'] = 'application/json'; payload = JSON.stringify(body) }
  const res = await fetch(path, { method, headers, body: payload })
  if (res.status === 401) {
    auth.clear()
    if (!location.pathname.startsWith('/login')) location.href = '/login'
  }
  if (!res.ok) {
    let detail
    try { detail = (await res.json()).detail } catch { detail = res.statusText }
    throw new ApiError(res.status, detail)
  }
  if (raw) return res
  const ct = res.headers.get('content-type') || ''
  return ct.includes('json') ? res.json() : res.text()
}

export async function download(path, filename) {
  const res = await api(path, { raw: true })
  const blob = await res.blob()
  const cd = res.headers.get('content-disposition') || ''
  const m = cd.match(/filename="?([^";]+)"?/)
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = filename || (m ? m[1] : 'download')
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 5000)
}

export async function imageUrl(path) {
  const res = await api(path, { raw: true })
  return URL.createObjectURL(await res.blob())
}

export function uploadWithProgress(file, dataType, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    const form = new FormData()
    form.append('file', file)
    form.append('data_type', dataType)
    xhr.open('POST', '/api/uploads')
    xhr.setRequestHeader('Authorization', `Bearer ${auth.token}`)
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(Math.round((100 * e.loaded) / e.total))
    xhr.onload = () => {
      let data
      try { data = JSON.parse(xhr.responseText) } catch { data = { detail: xhr.responseText } }
      xhr.status < 300 ? resolve(data) : reject(new ApiError(xhr.status, data.detail))
    }
    xhr.onerror = () => reject(new ApiError(0, 'network error'))
    xhr.send(form)
  })
}

export function wsUrl(channel) {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  return `${proto}://${location.host}/ws/${channel}?token=${encodeURIComponent(auth.token || '')}`
}
