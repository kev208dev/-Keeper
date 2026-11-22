import type { AlertItem, Notice, Reply } from '../domain/types'
import type { AlertDetail, Dashboard, KeeperApi, MediaUpload } from './types'

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export async function request(baseUrl: string, path: string, init: RequestInit = {}): Promise<Response> {
  let response: Response
  try {
    response = await fetch(`${baseUrl}${path}`, init)
  } catch {
    throw new ApiError(0, 'Unable to reach the server.')
  }
  if (!response.ok) {
    throw new ApiError(response.status, `Request failed (${response.status}).`)
  }
  return response
}

export async function login(baseUrl: string, email: string, password: string): Promise<string> {
  const response = await request(baseUrl, '/api/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password }),
  })
  const body: { token: string } = await response.json()
  return body.token
}

export async function signup(
  baseUrl: string,
  account: { email: string; password: string; storeName: string },
): Promise<{ token: string; deviceKey: string }> {
  const response = await request(baseUrl, '/api/auth/signup', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(account),
  })
  return (await response.json()) as { token: string; deviceKey: string }
}

export function createHttpApi(baseUrl: string, token: string): KeeperApi & { logout(): Promise<void> } {
  const authorized = (path: string, method = 'GET') =>
    request(baseUrl, path, { method, headers: { Authorization: `Bearer ${token}` } })

  const send = (path: string, method: string, body: unknown) =>
    request(baseUrl, path, {
      method,
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })

  return {
    getDashboard: async (since) => {
      const response = await authorized(`/api/dashboard?${new URLSearchParams({ since })}`)
      return (await response.json()) as Dashboard
    },
    getAlerts: async ({ start, end }) => {
      const response = await authorized(`/api/alerts?${new URLSearchParams({ start, end })}`)
      return (await response.json()) as AlertItem[]
    },
    getAlert: async (id) => {
      const response = await authorized(`/api/alerts/${encodeURIComponent(id)}`)
      return (await response.json()) as AlertDetail
    },
    getMediaUrl: async (id) => {
      const response = await authorized(`/api/media/${encodeURIComponent(id)}`)
      return URL.createObjectURL(await response.blob())
    },
    uploadRecording: async (cameraId, file) => {
      const query = new URLSearchParams({ filename: file.name })
      const response = await request(baseUrl, `/api/cameras/${encodeURIComponent(cameraId)}/recordings?${query}`, {
          method: 'POST',
          headers: { Authorization: `Bearer ${token}`, 'Content-Type': file.type || 'application/octet-stream' },
          body: file,
      })
      return (await response.json()) as MediaUpload
    },
    confirmAlert: async (id, resolution) => {
      await send(`/api/alerts/${encodeURIComponent(id)}/confirm`, 'POST', { resolution })
    },
    markInquiryRead: async (id) => {
      await authorized(`/api/inquiries/${encodeURIComponent(id)}/read`, 'POST')
    },
    replyInquiry: async (id, body) => {
      const response = await send(`/api/inquiries/${encodeURIComponent(id)}/replies`, 'POST', { body })
      return (await response.json()) as Reply
    },
    renameStore: async (name) => {
      await send('/api/store', 'PATCH', { name })
    },
    updateKioskVoice: async (voice) => {
      await send('/api/store/voice', 'PUT', { voice })
    },
    updateAssistantConfig: async (config) => {
      await send('/api/store/assistant', 'PUT', config)
    },
    updateNotificationSettings: async (settings) => {
      await send('/api/notification-settings', 'PUT', settings)
    },
    getNotices: async () => {
      const response = await authorized('/api/notices')
      return (await response.json()) as Notice[]
    },
    logout: async () => {
      await authorized('/api/auth/logout', 'POST')
    },
  }
}
