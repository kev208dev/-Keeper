// 관리용 앱이 보내는 이벤트를 만든다. server/simulator.py의 시나리오와 같은 내용이다
export type DeviceEvent = { eventId: string; type: string; occurredAt: string } & Record<string, unknown>

export type Step = {
  message: string
  build: (occurredAt: string) => DeviceEvent
}

export type InquiryKind = 'forwarded' | 'ai_resolved'

export const SIM_CAMERAS = [
  { id: 'cam-01', name: 'Camera 01', location: 'Store Entrance' },
  { id: 'cam-02', name: 'Camera 02', location: 'Product Shelves' },
  { id: 'cam-03', name: 'Camera 03', location: 'Freezer Area' },
]

const INQUIRIES = {
  forwarded: {
    title: 'I paid, but the door is still locked.',
    note: 'AI could not resolve the question and forwarded it to the owner.',
    answer: 'AI: I have forwarded your question to the store owner.',
  },
  ai_resolved: {
    title: 'Where can I get my receipt?',
    note: 'AI explained how to print a receipt.',
    answer: 'AI: Print a receipt from Payment History on the kiosk.',
  },
}

export function newEventId(name: string): string {
  return `sim-${crypto.randomUUID().slice(0, 8)}-${name}`
}

export function cameraEvent(eventId: string, cameraId: string, status: string, occurredAt: string): DeviceEvent {
  const { name, location } = SIM_CAMERAS.find((camera) => camera.id === cameraId)!
  return { eventId, type: 'camera.status', occurredAt, cameraId, name, location, status }
}

export function movementEvent(eventId: string, occurredAt: string): DeviceEvent {
  return {
    eventId,
    type: 'alert.movement',
    occurredAt,
    cameraId: 'cam-02',
    from: 'Entrance Display',
    to: 'Store Entrance',
    unpaid: true,
  }
}

export function clipEvent(eventId: string, alertEventId: string, occurredAt: string): DeviceEvent {
  return { eventId, type: 'clip.ready', occurredAt, alertEventId, duration: '00:14' }
}

export function doorOpenEvent(eventId: string, occurredAt: string): DeviceEvent {
  const openedAt = new Date(new Date(occurredAt).getTime() - 10 * 60_000).toISOString()
  return { eventId, type: 'alert.door_open', occurredAt, cameraId: 'cam-03', openedAt, limitMinutes: 35 }
}

export function doorClosedEvent(eventId: string, alertEventId: string, occurredAt: string): DeviceEvent {
  return { eventId, type: 'door.closed', occurredAt, alertEventId }
}

export function damageEvent(eventId: string, occurredAt: string): DeviceEvent {
  return { eventId, type: 'alert.product_damage', occurredAt, cameraId: 'cam-02', product: null }
}

export function inquiryEvent(eventId: string, kind: InquiryKind, occurredAt: string): DeviceEvent {
  const { title, note, answer } = INQUIRIES[kind]
  return {
    eventId,
    type: 'inquiry.created',
    occurredAt,
    title,
    note,
    transcript: [`Customer: ${title}`, answer],
    status: kind,
  }
}

// 실행할 때마다 eventId가 달라야 새 이벤트로 집계된다
export function buildScenario(): Step[] {
  const movementId = newEventId('movement')
  const doorId = newEventId('door')

  return [
    ...SIM_CAMERAS.map((camera) => ({
      message: `${camera.name} connected`,
      build: (at: string) => cameraEvent(newEventId(`${camera.id}-on`), camera.id, 'connected', at),
    })),
    { message: 'Item movement with unverified payment', build: (at) => movementEvent(movementId, at) },
    { message: 'Create Item Movement Clip', build: (at) => clipEvent(newEventId('clip'), movementId, at) },
    { message: 'Resend the same event to simulate a missing response.', build: (at) => movementEvent(movementId, at) },
    { message: 'Fridge door left open', build: (at) => doorOpenEvent(doorId, at) },
    { message: 'Possible Product Damage (Item Unidentified)', build: (at) => damageEvent(newEventId('damage'), at) },
    {
      message: 'Customer Inquiry (AI Escalated to Owner)',
      build: (at) => inquiryEvent(newEventId('inquiry'), 'forwarded', at),
    },
    { message: 'Customer Inquiry (Resolved by AI)', build: (at) => inquiryEvent(newEventId('inquiry'), 'ai_resolved', at) },
    { message: 'Camera 02 disconnected', build: (at) => cameraEvent(newEventId('cam-02-off'), 'cam-02', 'disconnected', at) },
    { message: 'Camera 02 reconnected', build: (at) => cameraEvent(newEventId('cam-02-back'), 'cam-02', 'connected', at) },
    { message: 'Fridge door closed', build: (at) => doorClosedEvent(newEventId('door-closed'), doorId, at) },
  ]
}
