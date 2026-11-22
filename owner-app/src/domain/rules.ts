import { formatDayLabel, formatEventTime, formatKstDateTime, kstDay, kstHour, listDays, shiftDay, weekdayOf } from './time'
import type {
  AlertFilter,
  AlertItem,
  AlertKind,
  Camera,
  Clip,
  ClipView,
  DoorStateSnapshot,
  Inquiry,
  Integration,
  NotificationSettings,
  Period,
  Resolution,
  Tone,
} from './types'

const SLOT_HOURS = 4
const WEEK_DAYS = 7
const MIN_PASSWORD_LENGTH = 8
const AI_SENDER = 'AI'
const CUSTOMER_SENDER = 'Customer'

function formatElapsedSeconds(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds))
  return `${String(Math.floor(whole / 60)).padStart(2, '0')}:${String(whole % 60).padStart(2, '0')}`
}

export const alertKindLabels: Record<AlertKind, string> = {
  movement: 'Item Movement',
  duration: 'Door Open',
  product: 'Product Damage',
  behavior: 'Video-Based Event',
}

const behaviorCategoryLabels = {
  theft_suspected: 'Possible Theft',
  camera_tampering: 'Possible Camera Tampering',
  person_lying: 'Possible Fall or Lying Down',
  door_open_suspected: 'Possible Fridge or Freezer Door Left Open',
  entrance_exit: 'Entrance or Exit Activity',
  payment_confirmed: 'Kiosk Payment Linked',
} as const

const doorStateLabels: Record<DoorStateSnapshot['state'], string> = {
  open: 'Open',
  closed: 'Closed',
  unknown: 'Unknown',
}

const applianceTypeLabels = {
  display_fridge: 'Beverage Fridge',
  freezer: 'Freezer',
  ice_cream_freezer: 'Ice Cream Freezer',
} as const

const VIDEO_REVIEW = 'Please review the video.'

function isPropertyDamage(alert: AlertItem): boolean {
  return alert.kind === 'product' && alert.target === 'property'
}

function formatPercent(value: number | null | undefined): string {
  return value == null ? 'Unknown' : `${Math.round(value)}%`
}

// 냉장고 문별 상태. 개방률은 보정 기준 대비 추정치다
export function getDoorOpenings(alert: AlertItem): { doorId: string; label: string; percentage: number | null }[] {
  if (alert.kind !== 'behavior' || !alert.doors) return []
  return alert.doors.map((door) => ({
    doorId: door.doorId,
    label: `${doorStateLabels[door.state]} · Estimated opening ${formatPercent(door.openPercentage)} · confidence ${Math.round(door.confidence * 100)}%`,
    percentage: door.state === 'unknown' ? null : door.openPercentage,
  }))
}

export const reportPresets = [
  { id: 'day', label: 'Today', name: 'Today', days: 1 },
  { id: 'week', label: '7 Days', name: 'Last 7 Days', days: 7 },
  { id: 'month', label: '30 Days', name: 'Last 30 Days', days: 30 },
] as const

export type ReportPresetId = (typeof reportPresets)[number]['id']

function newestFirst<T extends { occurredAt: string }>(items: T[]): T[] {
  return [...items].sort((a, b) => Date.parse(b.occurredAt) - Date.parse(a.occurredAt))
}

function isToday(value: string, now: Date): boolean {
  return kstDay(value) === kstDay(now)
}

function needsOwner(inquiry: Inquiry): boolean {
  return inquiry.status === 'forwarded' && !inquiry.read
}

function inPeriod(alert: AlertItem, { start, end }: Period): boolean {
  const day = kstDay(alert.occurredAt)
  return start <= day && day <= end
}

function withScale<T extends { count: number }>(points: T[]) {
  const max = Math.max(0, ...points.map((point) => point.count))
  return points.map((point) => ({
    ...point,
    ratio: max === 0 ? 0 : point.count / max,
    isPeak: max > 0 && point.count === max,
  }))
}

function toClipView(clip: Clip, alert: AlertItem, now: Date): ClipView {
  return {
    id: clip.id,
    alertId: alert.id,
    kind: alert.kind,
    title: alert.title,
    time: formatEventTime(alert.occurredAt, now),
    cameraId: alert.cameraId,
    duration: clip.duration,
    mediaId: clip.mediaId,
  }
}

export function getSignupError(form: {
  storeName: string
  email: string
  password: string
  passwordConfirm: string
}): string | null {
  if (!form.storeName.trim()) return 'Enter the store name.'
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(form.email.trim())) return 'Enter a valid email address.'
  if (form.password.length < MIN_PASSWORD_LENGTH) return `Use at least ${MIN_PASSWORD_LENGTH} characters for your password.`
  if (form.password !== form.passwordConfirm) return 'Passwords do not match.'
  return null
}

export function confirmAlert(alerts: AlertItem[], id: string, resolution: Resolution = 'confirmed'): AlertItem[] {
  return alerts.map((alert) =>
    alert.id === id ? { ...alert, confirmed: true, resolution: alert.resolution ?? resolution } : alert,
  )
}

export function markInquiryRead(inquiries: Inquiry[], id: string): Inquiry[] {
  return inquiries.map((inquiry) => (inquiry.id === id ? { ...inquiry, read: true } : inquiry))
}

// A payment does not clear unrelated safety or damage events for the same person.
export function isNormalUsage(alert: AlertItem): boolean {
  return alert.kind === 'behavior' && alert.paymentStatus === 'paid' &&
    (alert.category === 'payment_confirmed' ||
      (alert.category === 'entrance_exit' && alert.exitStatus === 'paid_exit'))
}

export function needsAlertReview(alert: AlertItem): boolean {
  return !isNormalUsage(alert) && !alert.confirmed
}

export function getHomeStats(alerts: AlertItem[], inquiries: Inquiry[], now: Date) {
  return {
    detected: alerts.filter((alert) => !isNormalUsage(alert) && isToday(alert.occurredAt, now)).length,
    unconfirmedAlerts: alerts.filter(needsAlertReview).length,
    inquiries: inquiries.filter(needsOwner).length,
  }
}

export function getConnectedCount(cameras: Camera[]): number {
  return cameras.filter((camera) => camera.status === 'connected').length
}

export function getHomeCaption(cameras: Camera[], alerts: AlertItem[], now: Date): string {
  const [latest] = newestFirst(alerts)
  const detection = latest ? `Last detection ${formatEventTime(latest.occurredAt, now)}` : 'No detections'
  const connected = getConnectedCount(cameras)
  return `${connected} connected ${connected === 1 ? "camera" : "cameras"} · ${detection}`
}

export function getCameraCaption(cameras: Camera[]): string {
  if (cameras.length === 0) return 'No cameras registered.'
  const connected = getConnectedCount(cameras)
  if (connected === cameras.length) return `${connected} ${connected === 1 ? "camera" : "cameras"} connected.`
  return `${connected} of ${cameras.length} cameras connected.`
}

// 삭제된 카메라의 지난 알림은 관리용 앱이 보낸 카메라 번호를 그대로 보여준다
export function getCameraLabel(cameras: Camera[], cameraId: string): string {
  const camera = cameras.find((item) => item.id === cameraId)
  return camera ? `${camera.location} · ${camera.name}` : cameraId
}

export function getIntegrationBadge({ status }: Integration): { label: string; tone: Tone } {
  if (status === 'waiting') return { label: 'Waiting for Connection', tone: 'orange' }
  if (status === 'offline') return { label: 'Check Connection', tone: 'red' }
  return { label: 'Online', tone: 'green' }
}

// 숫자가 0이어도 이상이 없다는 뜻이 아닐 때만 문구를 돌려준다
export function getIntegrationNotice({ status, lastSeenAt }: Integration, now: Date): string | null {
  if (status === 'waiting') return 'Tracking will start when the store device connects.'
  if (status === 'offline' && lastSeenAt) {
    return `Store device disconnected. No events have been received since ${formatEventTime(lastSeenAt, now)}.`
  }
  return null
}

export function getAlertStatus(alert: AlertItem): { label: string; done: boolean } {
  if (alert.kind === 'behavior' && isNormalUsage(alert)) return { label: alert.category === 'payment_confirmed' ? 'Payment Verified' : 'Normal Visit Complete', done: true }
  if (!alert.confirmed) return { label: 'To Review', done: false }
  return { label: alert.resolution === 'normal' ? 'Normal Activity' : 'Reviewed', done: true }
}

export function getRecentAlerts(alerts: AlertItem[], limit = 5): AlertItem[] {
  return newestFirst(alerts.filter((alert) => !isNormalUsage(alert))).slice(0, limit)
}

// 지난 알림은 확인 전까지 목록에 남는다
export function getVisibleAlerts(alerts: AlertItem[], now: Date): AlertItem[] {
  return newestFirst(alerts.filter((alert) => needsAlertReview(alert) || isToday(alert.occurredAt, now)))
}

export function filterAlerts(alerts: AlertItem[], filter: AlertFilter): AlertItem[] {
  if (filter === 'activity') return alerts.filter(isNormalUsage)
  const actionable = alerts.filter((alert) => !isNormalUsage(alert))
  if (filter === 'all') return actionable
  return actionable.filter((alert) => alert.confirmed === (filter === 'done'))
}

export function groupAlertsByDay(alerts: AlertItem[], now: Date) {
  const groups: { day: string; label: string; alerts: AlertItem[] }[] = []
  for (const alert of alerts) {
    const day = kstDay(alert.occurredAt)
    const group = groups.find((item) => item.day === day)
    if (group) group.alerts.push(alert)
    else {
      const label = day === kstDay(now) ? `Today · ${formatDayLabel(day)}` : formatDayLabel(day)
      groups.push({ day, label, alerts: [alert] })
    }
  }
  return groups
}

// 상품 이동은 미결제로 판단된 경우에만 정황과 클립을 보여준다
export function canViewClip(alert: AlertItem, clips: Clip[]): boolean {
  if (alert.kind === 'movement' && !alert.unpaid && alert.source !== 'analysis') return false
  return clips.some((clip) => clip.alertId === alert.id)
}

export function getDoorStatus(alert: Extract<AlertItem, { kind: 'duration' }>, now: Date) {
  const end = alert.closedAt ? Date.parse(alert.closedAt) : now.getTime()
  const elapsedMinutes = Math.max(0, Math.floor((end - Date.parse(alert.openedAt)) / 60_000))
  return {
    isOpen: alert.closedAt === null,
    elapsedMinutes,
    progress: Math.min(100, Math.round((elapsedMinutes / alert.limitMinutes) * 100)),
    label: alert.closedAt === null ? `${elapsedMinutes} min elapsed` : `Closed after ${elapsedMinutes} min`,
  }
}

export function getAlertDescription(alert: AlertItem, now: Date): string {
  switch (alert.kind) {
    case 'movement':
      if (alert.source === 'analysis' && alert.paymentStatus === 'paid') {
        return `${alert.from} → ${alert.to} · ${alert.personId ?? 'Tracked Person'} · Payment verified.`
      }
      if (alert.source === 'analysis') return `${alert.from} → ${alert.to} · Please review the video.`
      return `${alert.from} → ${alert.to} · ${alert.unpaid ? 'Please verify payment.' : 'Payment verified.'}`
    case 'duration': {
      const door = getDoorStatus(alert, now)
      return door.isOpen ? `Door open for ${door.elapsedMinutes} min.` : `Door closed after ${door.elapsedMinutes} min.`
    }
    case 'product':
      if (isPropertyDamage(alert)) return 'Possible property damage detected. Please review the video.'
      return `Detected item: ${alert.product ?? 'Item unidentified'}`
    case 'behavior': {
      const person = alert.personId ?? 'Person unidentified'
      if (alert.category === 'entrance_exit' && alert.exitStatus) {
        const dwell = alert.dwellSeconds != null ? ` · Dwell ${formatElapsedSeconds(alert.dwellSeconds)}` : ''
        return alert.exitStatus === 'paid_exit'
          ? `${person} · Exited after payment${dwell}`
          : `${person} · Payment unverified${dwell} · ${VIDEO_REVIEW}`
      }
      if (alert.category === 'door_open_suspected' && alert.applianceLabel) {
        return `${alert.applianceLabel} ${alert.doorId ?? ''} · Estimated opening ${formatPercent(alert.openPercentage)} · ${VIDEO_REVIEW}`
      }
      return `${behaviorCategoryLabels[alert.category]} · ${person} · ${VIDEO_REVIEW}`
    }
  }
}

export function getAlertGuide(alert: AlertItem): string {
  if (alert.kind === 'behavior' && isNormalUsage(alert)) return alert.category === 'payment_confirmed'
    ? 'The kiosk payment was linked to this person and logged automatically. No owner action is needed.'
    : 'This customer exited after a verified payment. The visit was logged automatically.'
  switch (alert.kind) {
    case 'movement':
      if (alert.source === 'analysis') {
        if (alert.paymentStatus === 'paid') {
          return 'A kiosk payment was linked to the person in front of it. The clip shows the person and their dwell time.'
        }
        return 'A person moved between monitored areas. Check the footage and payment records to verify payment.'
      }
      return alert.unpaid
        ? 'The video shows an item being moved. Compare the clip with payment records before drawing a conclusion.'
        : 'Item movement was detected and payment was verified. No action is needed.'
    case 'duration':
      return 'An open door can affect product freshness. Check that the door is closed and inspect the items.'
    case 'product':
      if (isPropertyDamage(alert)) {
        return 'Possible property damage detected. Review the footage and inspect the store to verify it.'
      }
      return 'Possible product damage detected. Review the footage and inspect the item before confirming damage.'
    case 'behavior':
      if (alert.category === 'entrance_exit' && alert.exitStatus === 'payment_check_required') {
        return 'The person exited without a linked kiosk payment. Review payment records and footage before drawing a conclusion.'
      }
      return `${alert.reason} Review the video to verify the alert.`
  }
}

export function getAlertFacts(alert: AlertItem, cameras: Camera[], now: Date): { label: string; value: string }[] {
  const facts = [
    { label: 'Event Time', value: formatKstDateTime(alert.occurredAt) },
    { label: 'Camera', value: getCameraLabel(cameras, alert.cameraId) },
    { label: 'Event Type', value: isPropertyDamage(alert) ? 'Property Damage' : alertKindLabels[alert.kind] },
  ]
  switch (alert.kind) {
    case 'movement':
      facts.push({ label: 'Route', value: `${alert.from} → ${alert.to}` })
      if (alert.source === 'analysis') {
        facts.push({ label: 'Detection Source', value: 'Video Analysis' })
        if (alert.confidence != null) facts.push({ label: 'Confidence', value: `${Math.round(alert.confidence * 100)}%` })
        if (alert.personId) facts.push({ label: 'Tracked Person', value: alert.personId })
        if (alert.dwellSeconds != null) facts.push({ label: 'Dwell Time', value: formatElapsedSeconds(alert.dwellSeconds) })
        facts.push({
          label: 'Payment Status',
          value: alert.paymentStatus === 'paid' ? 'Payment Verified (Kiosk)' : 'No Payment Data',
        })
      } else {
        facts.push({ label: 'Payment Status', value: alert.unpaid ? 'Payment Unverified' : 'Payment Verified' })
      }
      break
    case 'duration':
      facts.push({ label: 'Time Open', value: getDoorStatus(alert, now).label })
      facts.push({ label: 'Time Limit', value: `${alert.limitMinutes} min` })
      break
    case 'product':
      if (isPropertyDamage(alert)) {
        if (alert.source === 'analysis') facts.push({ label: 'Detection Source', value: 'Video Analysis' })
        if (alert.confidence != null) facts.push({ label: 'Confidence', value: `${Math.round(alert.confidence * 100)}%` })
        if (alert.personId) facts.push({ label: 'Tracked Person', value: alert.personId })
        facts.push({ label: 'Assessment', value: 'Review Video (Damage Unconfirmed)' })
        break
      }
      facts.push({ label: 'Detected Item', value: alert.product ?? 'Item unidentified' })
      break
    case 'behavior':
      facts.push({ label: 'Behavior', value: behaviorCategoryLabels[alert.category] })
      facts.push({ label: 'Confidence', value: `${Math.round(alert.confidence * 100)}%` })
      if (alert.personId) facts.push({ label: 'Tracked Person', value: alert.personId })
      if (alert.detectionBasis) {
        facts.push({
          label: 'Detection Method',
          value: alert.detectionBasis === 'pose' ? 'Pose-Based' : 'Bounding Box Ratio (Low Confidence)',
        })
      }
      if (alert.enteredAtSeconds != null) facts.push({ label: 'Entry', value: `Video ${formatElapsedSeconds(alert.enteredAtSeconds)}` })
      if (alert.exitedAtSeconds != null) facts.push({ label: 'Exit', value: `Video ${formatElapsedSeconds(alert.exitedAtSeconds)}` })
      if (alert.dwellSeconds != null) facts.push({ label: 'Dwell Time', value: formatElapsedSeconds(alert.dwellSeconds) })
      if (alert.lastZone) facts.push({ label: 'Last Location', value: alert.lastZone })
      if (alert.paymentStatus) {
        facts.push({
          label: 'Payment Status',
          value:
            alert.paymentStatus === 'paid'
              ? `Paid (kiosk event ${alert.paymentEventId ?? '-'})`
              : 'Verify Payment',
        })
      }
      if (alert.paymentLinkedAtSeconds != null) {
        facts.push({ label: 'Payment Link', value: `Video ${formatElapsedSeconds(alert.paymentLinkedAtSeconds)}` })
      }
      if (alert.applianceLabel || alert.applianceType) {
        const type = alert.applianceType ? applianceTypeLabels[alert.applianceType] : 'Device'
        facts.push({ label: 'Device', value: `${alert.applianceLabel ?? type} (${alert.applianceId ?? type})` })
      }
      for (const door of getDoorOpenings(alert)) facts.push({ label: `Door ${door.doorId}`, value: door.label })
      facts.push({ label: 'Evidence', value: alert.reason })
      break
  }
  return [...facts, { label: 'Review Status', value: getAlertStatus(alert).label }]
}

export function getTodayClips(clips: Clip[], alerts: AlertItem[], now: Date): ClipView[] {
  return newestFirst(alerts.filter((alert) => isToday(alert.occurredAt, now) && canViewClip(alert, clips))).flatMap(
    (alert) => clips.filter((clip) => clip.alertId === alert.id).map((clip) => toClipView(clip, alert, now)),
  )
}

// 선택했던 카메라가 사라지면 첫 번째 카메라를 보여준다
export function getActiveCamera(cameras: Camera[], cameraId: string | null): Camera | null {
  return cameras.find((camera) => camera.id === cameraId) ?? cameras[0] ?? null
}

export function getInquirySummary(inquiries: Inquiry[]) {
  return { total: inquiries.length, needsOwner: inquiries.filter(needsOwner).length }
}

export function getInquiryState(inquiry: Inquiry): { label: string; done: boolean } {
  if (inquiry.status === 'ai_resolved' || inquiry.replies.length > 0) return { label: 'Replied', done: true }
  if (inquiry.read) return { label: 'Reviewed', done: true }
  return { label: 'To Review', done: false }
}

export function getInquiryMeta(inquiry: Inquiry, now: Date): string {
  const handler = inquiry.status === 'ai_resolved' ? 'AI Answered' : 'Sent to Owner'
  return `${formatEventTime(inquiry.occurredAt, now)} · ${handler}`
}

// 관리용 앱은 대화를 "보낸 사람: 내용" 줄로 보낸다
export function parseTranscriptLine(line: string): { sender: string; text: string; fromCustomer: boolean } {
  const match = /^([^:]{1,10}):\s*(.*)$/s.exec(line)
  if (!match) return { sender: 'Record', text: line, fromCustomer: false }
  const [, sender, text] = match
  return {
    sender: sender === AI_SENDER ? 'AI Assistant' : sender === '고객' ? CUSTOMER_SENDER : sender,
    text,
    fromCustomer: sender === CUSTOMER_SENDER || sender === '고객',
  }
}

type NotificationSource = {
  alerts: AlertItem[]
  inquiries: Inquiry[]
  cameras: Camera[]
  notificationSettings: NotificationSettings
}

// 직전 조회와 비교해 점주가 켜 둔 종류의 새 소식만 돌려준다
export function getNewNotifications(previous: NotificationSource, next: NotificationSource): string[] {
  const settings = next.notificationSettings
  const known = (items: { id: string }[]) => new Set(items.map((item) => item.id))
  const knownAlerts = known(previous.alerts)
  const knownInquiries = known(previous.inquiries)

  const alerts = next.alerts
    .filter((alert) => !knownAlerts.has(alert.id) && !isNormalUsage(alert))
    .filter((alert) => (alert.kind === 'duration' ? settings.door : settings.alert))
    .map((alert) => alert.title)
  const inquiries = settings.inquiry
    ? next.inquiries.filter((inquiry) => !knownInquiries.has(inquiry.id)).map((inquiry) => `New inquiry: ${inquiry.title}`)
    : []
  const cameras = settings.camera
    ? next.cameras.flatMap((camera) => {
        const before = previous.cameras.find((item) => item.id === camera.id)
        if (!before || before.status === camera.status) return []
        return [`${camera.location} camera ${camera.status === 'connected' ? 'reconnected' : 'disconnected'}`]
      })
    : []
  return [...alerts, ...inquiries, ...cameras]
}

export function getPresetPeriod(days: number, now: Date): Period {
  const end = kstDay(now)
  return { start: shiftDay(end, 1 - days), end }
}

export function getReportStats(alerts: AlertItem[], period: Period) {
  const events = alerts.filter((alert) => !isNormalUsage(alert) && inPeriod(alert, period))
  const resolved = events.filter((alert) => alert.confirmed).length
  return {
    detected: events.length,
    resolved,
    unconfirmed: events.length - resolved,
  }
}

// 하루는 시간대별, 일주일까지는 요일별, 그보다 길면 7일씩 묶어 보여준다
export function getReportTrend(alerts: AlertItem[], period: Period) {
  const events = alerts.filter((alert) => !isNormalUsage(alert) && inPeriod(alert, period))
  const days = listDays(period)

  if (days.length === 1) {
    return withScale(
      Array.from({ length: 24 / SLOT_HOURS }, (_, index) => ({
        label: `${String(index * SLOT_HOURS).padStart(2, '0')}:00`,
        count: events.filter((alert) => Math.floor(kstHour(alert.occurredAt) / SLOT_HOURS) === index).length,
      })),
    )
  }

  if (days.length <= WEEK_DAYS) {
    return withScale(
      days.map((day) => ({
        label: weekdayOf(day),
        count: events.filter((alert) => kstDay(alert.occurredAt) === day).length,
      })),
    )
  }

  return withScale(
    Array.from({ length: Math.ceil(days.length / WEEK_DAYS) }, (_, index) => {
      const week = days.slice(index * WEEK_DAYS, (index + 1) * WEEK_DAYS)
      return {
        label: `Week ${index + 1}`,
        count: events.filter((alert) => week.includes(kstDay(alert.occurredAt))).length,
      }
    }),
  )
}
