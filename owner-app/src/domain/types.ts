export type Tone = 'red' | 'orange' | 'green' | 'blue'

export type KioskVoice = 'F1' | 'F2' | 'F3' | 'F4' | 'F5' | 'M1' | 'M2' | 'M3' | 'M4' | 'M5'

export type StoreFaq = {
  question: string
  answer: string
}

export type StoreAssistantConfig = {
  intro: string
  hours: string
  location: string
  paymentGuide: string
  refundPolicy: string
  accessGuide: string
  contact: string
  faqs: StoreFaq[]
}

export type Store = {
  name: string
  voice: KioskVoice
  assistant: StoreAssistantConfig
}

// waiting은 관리용 앱이 한 번도 연결된 적 없음, offline은 연결이 끊긴 상태
export type Integration = {
  status: 'waiting' | 'online' | 'offline'
  lastSeenAt: string | null
}

// confirmed는 확인 완료, normal은 정상 행동으로 판단한 알림
export type Resolution = 'confirmed' | 'normal'

export type AlertItem = {
  id: string
  label: string
  tone: Tone
  title: string
  occurredAt: string
  cameraId: string
  confirmed: boolean
  resolution: Resolution | null
} & (
  | {
      kind: 'movement'
      from: string
      to: string
      unpaid: boolean
      source?: 'manual' | 'analysis'
      confidence?: number | null
      reason?: string | null
      personId?: string | null
      dwellSeconds?: number | null
      paymentStatus?: 'paid' | 'unknown' | null
      paymentEventId?: string | null
    }
  | { kind: 'duration'; openedAt: string; closedAt: string | null; limitMinutes: number }
  | { kind: 'product'; product: string | null }
)

export type AlertKind = AlertItem['kind']

export type AlertFilter = 'all' | 'pending' | 'done'

export type Camera = {
  id: string
  name: string
  location: string
  status: 'connected' | 'disconnected'
  mediaId?: string
}

export type Clip = {
  id: string
  alertId: string
  duration: string
  mediaId?: string
}

export type ClipView = {
  id: string
  alertId: string
  kind: AlertKind
  title: string
  time: string
  cameraId: string
  duration: string
  mediaId?: string
}

export type Reply = {
  id: string
  body: string
  sentAt: string
  delivered: boolean
}

export type Inquiry = {
  id: string
  title: string
  note: string
  transcript: string[]
  occurredAt: string
  status: 'forwarded' | 'ai_resolved'
  read: boolean
  replies: Reply[]
}

export type NotificationSettings = {
  push: boolean
  alert: boolean
  door: boolean
  inquiry: boolean
  camera: boolean
  sound: boolean
}

export type Notice = {
  id: number
  title: string
  body: string
  publishedAt: string
}

// 날짜는 한국 시간 기준 YYYY-MM-DD 문자열
export type Period = {
  start: string
  end: string
}
