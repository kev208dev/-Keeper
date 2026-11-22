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

export type BehaviorCategory =
  | 'theft_suspected'
  | 'camera_tampering'
  | 'person_lying'
  | 'door_open_suspected'
  | 'entrance_exit'
  | 'payment_confirmed'

export type ApplianceType = 'display_fridge' | 'freezer' | 'ice_cream_freezer'

// 보정된 닫힘 기준 대비 개방률 추정치. 물리적인 문 각도가 아니다
export type DoorStateSnapshot = {
  doorId: string
  state: 'open' | 'closed' | 'unknown'
  openPercentage: number | null
  confidence: number
  observedAtSeconds: number
}

// 영상 분석이 덧붙이는 퇴장 요약과 냉장고 문 상태. 시각은 영상 시작 기준 초
export type BehaviorDetails = {
  detectionBasis?: 'pose' | 'box_fallback' | null
  enteredAtSeconds?: number | null
  exitedAtSeconds?: number | null
  dwellSeconds?: number | null
  lastPosition?: [number, number] | null
  lastZone?: string | null
  paymentStatus?: 'paid' | 'unknown' | null
  paymentEventId?: string | null
  paymentLinkedAtSeconds?: number | null
  exitStatus?: 'paid_exit' | 'payment_check_required' | null
  applianceId?: string | null
  applianceLabel?: string | null
  applianceType?: ApplianceType | null
  doorId?: string | null
  openPercentage?: number | null
  doors?: DoorStateSnapshot[] | null
}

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
  | {
      kind: 'product'
      product: string | null
      // property는 기물 파손 의심. 영상만으로 파손을 확정하지 않는다
      target?: 'product' | 'property' | null
      source?: 'manual' | 'analysis'
      confidence?: number | null
      reason?: string | null
      personId?: string | null
    }
  | ({
      kind: 'behavior'
      category: BehaviorCategory
      confidence: number
      reason: string
      personId: string | null
    } & BehaviorDetails)
)

export type AlertKind = AlertItem['kind']

export type AlertFilter = 'all' | 'pending' | 'done' | 'activity'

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
