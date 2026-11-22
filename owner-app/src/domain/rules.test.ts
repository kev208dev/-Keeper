import { describe, expect, test } from 'vitest'
import {
  canViewClip,
  confirmAlert,
  filterAlerts,
  getActiveCamera,
  getAlertDescription,
  getAlertFacts,
  getAlertGuide,
  getAlertStatus,
  getCameraCaption,
  getCameraLabel,
  getConnectedCount,
  getDoorOpenings,
  getDoorStatus,
  getHomeCaption,
  getHomeStats,
  getIntegrationBadge,
  getIntegrationNotice,
  getInquiryMeta,
  getInquiryState,
  getInquirySummary,
  getNewNotifications,
  getPresetPeriod,
  getRecentAlerts,
  getReportStats,
  getReportTrend,
  getSignupError,
  getTodayClips,
  getVisibleAlerts,
  groupAlertsByDay,
  markInquiryRead,
  parseTranscriptLine,
} from './rules'
import type { AlertItem, Camera, Inquiry, Integration, NotificationSettings, Period } from './types'

const NOW = new Date('2026-10-23T15:00:00+09:00')
const WEEK: Period = { start: '2026-10-17', end: '2026-10-23' }
const ONLINE: Integration = { status: 'online', lastSeenAt: '2026-10-23T14:59:00+09:00' }
const WAITING: Integration = { status: 'waiting', lastSeenAt: null }
const OFFLINE: Integration = { status: 'offline', lastSeenAt: '2026-10-23T12:30:00+09:00' }

const CAMERAS: Camera[] = [
  { id: 'one', name: 'Camera 01', location: '입구', status: 'connected' },
  { id: 'two', name: 'Camera 02', location: '진열대', status: 'disconnected' },
]

function makeAlert(id: string, occurredAt: string, confirmed = false): AlertItem {
  return {
    id,
    kind: 'product',
    product: 'Chocolate Ice Cream',
    label: 'Unusual Activity Detection',
    tone: 'red',
    title: `알림 ${id}`,
    occurredAt,
    cameraId: 'one',
    confirmed,
    resolution: null,
  }
}

function makeDoorAlert(overrides: { openedAt?: string; closedAt?: string | null; limitMinutes?: number } = {}) {
  return {
    ...makeAlert('door', '2026-10-23T14:42:00+09:00'),
    kind: 'duration' as const,
    openedAt: '2026-10-23T14:32:00+09:00',
    closedAt: null,
    limitMinutes: 35,
    ...overrides,
  }
}

function makeMovementAlert(unpaid: boolean): AlertItem {
  return { ...makeAlert('move', '2026-10-23T14:08:00+09:00'), kind: 'movement', from: '입구', to: 'Freezer', unpaid }
}

function makeInquiry(id: string, overrides: Partial<Inquiry> = {}): Inquiry {
  return {
    id,
    title: `문의 ${id}`,
    note: '',
    transcript: [],
    occurredAt: '2026-10-23T10:00:00+09:00',
    status: 'forwarded',
    read: false,
    replies: [],
    ...overrides,
  }
}

describe('회원가입 입력 검사', () => {
  const valid = {
    storeName: '역삼 무인점',
    email: 'owner@keeper.test',
    password: 'test-password',
    passwordConfirm: 'test-password',
  }

  test('올바른 입력은 오류가 없다', () => {
    expect(getSignupError(valid)).toBeNull()
  })

  test('매장 이름이 비어 있으면 오류다', () => {
    expect(getSignupError({ ...valid, storeName: '   ' })).toContain('store name')
  })

  test.each(['', 'not-an-email', 'a@b', 'a b@keeper.test'])('이메일 "%s"은 오류다', (email) => {
    expect(getSignupError({ ...valid, email })).toContain('email address')
  })

  test('앞뒤 공백이 있는 이메일은 허용한다', () => {
    expect(getSignupError({ ...valid, email: ' owner@keeper.test ' })).toBeNull()
  })

  test('비밀번호는 8자부터 허용한다', () => {
    expect(getSignupError({ ...valid, password: '1234567', passwordConfirm: '1234567' })).toContain('8 characters')
    expect(getSignupError({ ...valid, password: '12345678', passwordConfirm: '12345678' })).toBeNull()
  })

  test('비밀번호 확인이 다르면 오류다', () => {
    expect(getSignupError({ ...valid, passwordConfirm: 'different-password' })).toContain('Passwords do not match')
  })
})

describe('홈 집계', () => {
  test('오늘 감지는 오늘 생긴 알림 수이고 미확인은 확인하지 않은 알림 수다', () => {
    const alerts = [
      makeAlert('a', '2026-10-23T09:00:00+09:00'),
      makeAlert('b', '2026-10-23T10:00:00+09:00', true),
      makeAlert('c', '2026-10-23T11:00:00+09:00', true),
    ]

    expect(getHomeStats(alerts, [], NOW)).toMatchObject({ detected: 3, unconfirmedAlerts: 1 })
  })

  test('알림을 확인하면 미확인만 줄고 오늘 감지는 그대로다', () => {
    const before = [makeAlert('a', '2026-10-23T09:00:00+09:00')]
    const after = [makeAlert('a', '2026-10-23T09:00:00+09:00', true)]

    expect(getHomeStats(before, [], NOW)).toMatchObject({ detected: 1, unconfirmedAlerts: 1 })
    expect(getHomeStats(after, [], NOW)).toMatchObject({ detected: 1, unconfirmedAlerts: 0 })
  })

  test('어제 확인하지 않은 알림은 오늘 감지에서 빠지고 미확인에는 남는다', () => {
    const alerts = [makeAlert('a', '2026-10-22T23:00:00+09:00')]

    expect(getHomeStats(alerts, [], NOW)).toMatchObject({ detected: 0, unconfirmedAlerts: 1 })
  })

  test('오늘의 기준은 UTC가 아니라 한국 시간 자정이다', () => {
    const alerts = [makeAlert('before', '2026-10-22T14:59:59Z'), makeAlert('after', '2026-10-22T15:00:00Z')]

    expect(getHomeStats(alerts, [], NOW).detected).toBe(1)
  })

  test('고객 문의는 점주에게 전달되고 읽지 않은 문의만 센다', () => {
    const inquiries = [
      makeInquiry('unread'),
      makeInquiry('read', { read: true }),
      makeInquiry('ai', { status: 'ai_resolved' }),
    ]

    expect(getHomeStats([], inquiries, NOW).inquiries).toBe(1)
  })

  test('카메라 수와 최근 감지 시각을 문구로 만든다', () => {
    const alerts = [makeAlert('old', '2026-10-23T09:00:00+09:00'), makeAlert('new', '2026-10-23T14:32:00+09:00')]

    expect(getHomeCaption(CAMERAS, alerts, NOW)).toBe('1 connected camera · Last detection 2:32 PM')
  })

  test('감지 기록이 없으면 없다고 말한다', () => {
    expect(getHomeCaption([], [], NOW)).toBe('0 connected cameras · No detections')
  })
})

describe('카메라 표시', () => {
  test('연결된 카메라만 센다', () => {
    expect(getConnectedCount(CAMERAS)).toBe(1)
  })

  test('전부 연결되면 연결 대수만 말한다', () => {
    expect(getCameraCaption([CAMERAS[0]])).toBe('1 camera connected.')
  })

  test('끊긴 카메라가 있으면 전체 대수도 말한다', () => {
    expect(getCameraCaption(CAMERAS)).toBe('1 of 2 cameras connected.')
  })

  test('카메라가 없으면 없다고 말한다', () => {
    expect(getCameraCaption([])).toBe('No cameras registered.')
  })

  test('위치와 이름을 함께 보여준다', () => {
    expect(getCameraLabel(CAMERAS, 'two')).toBe('진열대 · Camera 02')
  })

  test('사라진 카메라는 관리용 앱이 보낸 번호를 그대로 보여준다', () => {
    expect(getCameraLabel(CAMERAS, 'cam-99')).toBe('cam-99')
  })
})

describe('확인 처리', () => {
  test('지정한 알림만 확인 처리하고 원본은 바꾸지 않는다', () => {
    const alerts = [makeAlert('a', '2026-10-23T09:00:00+09:00'), makeAlert('b', '2026-10-23T10:00:00+09:00')]

    const result = confirmAlert(alerts, 'a')

    expect(result.map((alert) => alert.confirmed)).toEqual([true, false])
    expect(alerts[0].confirmed).toBe(false)
  })

  test('같은 알림을 두 번 확인해도 미확인은 한 번만 줄어든다', () => {
    const alerts = [makeAlert('a', '2026-10-23T09:00:00+09:00'), makeAlert('b', '2026-10-23T10:00:00+09:00')]

    const result = confirmAlert(confirmAlert(alerts, 'a'), 'a')

    expect(getHomeStats(result, [], NOW).unconfirmedAlerts).toBe(1)
  })

  test('판단을 기록하고 처음 내린 판단을 유지한다', () => {
    const alerts = [makeAlert('a', '2026-10-23T09:00:00+09:00')]

    const result = confirmAlert(confirmAlert(alerts, 'a', 'normal'), 'a', 'confirmed')

    expect(result[0].resolution).toBe('normal')
  })

  test('지정한 문의만 읽음 처리하고 홈 고객 문의 수가 줄어든다', () => {
    const inquiries = [makeInquiry('a'), makeInquiry('b')]

    const result = markInquiryRead(inquiries, 'a')

    expect(result.map((inquiry) => inquiry.read)).toEqual([true, false])
    expect(getHomeStats([], result, NOW).inquiries).toBe(1)
  })
})

describe('관리용 앱 연결 상태', () => {
  test('연결 전, 정상, 끊김을 서로 다른 배지로 보여준다', () => {
    expect(getIntegrationBadge(WAITING)).toEqual({ label: 'Waiting for Connection', tone: 'orange' })
    expect(getIntegrationBadge(ONLINE)).toEqual({ label: 'Online', tone: 'green' })
    expect(getIntegrationBadge(OFFLINE)).toEqual({ label: 'Check Connection', tone: 'red' })
  })

  test('연결 전에는 집계를 시작하지 않았다고 안내한다', () => {
    expect(getIntegrationNotice(WAITING, NOW)).toContain('Tracking will start')
  })

  test('정상일 때는 안내가 없다', () => {
    expect(getIntegrationNotice(ONLINE, NOW)).toBeNull()
  })

  test('끊기면 마지막 수신 시각을 알려준다', () => {
    expect(getIntegrationNotice(OFFLINE, NOW)).toContain('since 12:30 PM')
  })

  test('어제 끊겼으면 날짜도 함께 알려준다', () => {
    const yesterday: Integration = { status: 'offline', lastSeenAt: '2026-10-22T23:10:00+09:00' }

    expect(getIntegrationNotice(yesterday, NOW)).toContain('since Oct 22 11:10 PM')
  })

  test('마지막 수신 시각을 모르면 시각 없는 안내를 만들지 않는다', () => {
    expect(getIntegrationNotice({ status: 'offline', lastSeenAt: null }, NOW)).toBeNull()
  })
})

describe('Recent Detections', () => {
  test('알림을 최신순으로 다섯 건까지 보여준다', () => {
    const alerts = ['08', '14', '12', '13', '10', '09'].map((hour) =>
      makeAlert(hour, `2026-10-23T${hour}:00:00+09:00`),
    )

    expect(getRecentAlerts(alerts).map((item) => item.id)).toEqual(['14', '13', '12', '10', '09'])
  })

  test('건수를 지정할 수 있다', () => {
    const alerts = [makeAlert('a', '2026-10-23T09:00:00+09:00'), makeAlert('b', '2026-10-23T10:00:00+09:00')]

    expect(getRecentAlerts(alerts, 1).map((item) => item.id)).toEqual(['b'])
  })
})

describe('알림 상태', () => {
  test('확인 전에는 확인 필요로 표시한다', () => {
    expect(getAlertStatus(makeAlert('a', '2026-10-23T09:00:00+09:00'))).toEqual({ label: 'To Review', done: false })
  })

  test('확인한 알림은 확인 완료로 표시한다', () => {
    const alert = { ...makeAlert('a', '2026-10-23T09:00:00+09:00', true), resolution: 'confirmed' as const }

    expect(getAlertStatus(alert)).toEqual({ label: 'Reviewed', done: true })
  })

  test('정상 행동으로 판단한 알림은 그렇게 표시한다', () => {
    const alert = { ...makeAlert('a', '2026-10-23T09:00:00+09:00', true), resolution: 'normal' as const }

    expect(getAlertStatus(alert)).toEqual({ label: 'Normal Activity', done: true })
  })

  test('판단을 기록하기 전에 확인한 알림도 확인 완료로 표시한다', () => {
    expect(getAlertStatus(makeAlert('a', '2026-10-23T09:00:00+09:00', true)).label).toBe('Reviewed')
  })
})

describe('Alerts', () => {
  const alerts = [
    makeAlert('past-done', '2026-10-22T09:00:00+09:00', true),
    makeAlert('past-todo', '2026-10-22T10:00:00+09:00'),
    makeAlert('today-done', '2026-10-23T09:00:00+09:00', true),
  ]

  test('오늘 알림과 지난 미확인 알림을 최신순으로 보여주고 지난 확인 알림은 뺀다', () => {
    expect(getVisibleAlerts(alerts, NOW).map((alert) => alert.id)).toEqual(['today-done', 'past-todo'])
  })

  test('필터는 확인 상태로 나눈다', () => {
    expect(filterAlerts(alerts, 'all')).toHaveLength(3)
    expect(filterAlerts(alerts, 'pending').map((alert) => alert.id)).toEqual(['past-todo'])
    expect(filterAlerts(alerts, 'done').map((alert) => alert.id)).toEqual(['past-done', 'today-done'])
  })

  test('날짜별로 묶고 오늘은 오늘이라고 표시한다', () => {
    const groups = groupAlertsByDay(getVisibleAlerts(alerts, NOW), NOW)

    expect(groups.map((group) => group.label)).toEqual(['Today · Oct 23', 'Oct 22'])
    expect(groups[0].alerts.map((alert) => alert.id)).toEqual(['today-done'])
  })

  test('같은 날 알림은 한 묶음이 된다', () => {
    const sameDay = [makeAlert('a', '2026-10-23T09:00:00+09:00'), makeAlert('b', '2026-10-23T10:00:00+09:00')]

    expect(groupAlertsByDay(sameDay, NOW)).toHaveLength(1)
  })
})

describe('알림 설명', () => {
  test('미결제 상품 이동은 경로와 확인 요청을 말한다', () => {
    expect(getAlertDescription(makeMovementAlert(true), NOW)).toBe('입구 → Freezer · Please verify payment.')
  })

  test('결제된 상품 이동은 확인을 요청하지 않는다', () => {
    expect(getAlertDescription(makeMovementAlert(false), NOW)).toBe('입구 → Freezer · Payment verified.')
  })

  test('열려 있는 문은 경과 시간을 말한다', () => {
    expect(getAlertDescription(makeDoorAlert(), NOW)).toBe('Door open for 28 min.')
  })

  test('닫힌 문은 열려 있던 시간을 말한다', () => {
    const closed = makeDoorAlert({ closedAt: '2026-10-23T14:50:00+09:00' })

    expect(getAlertDescription(closed, NOW)).toBe('Door closed after 18 min.')
  })

  test('상품 훼손은 상품 이름을 말한다', () => {
    expect(getAlertDescription(makeAlert('a', '2026-10-23T09:00:00+09:00'), NOW)).toBe('Detected item: Chocolate Ice Cream')
  })

  test('상품을 알아내지 못하면 그렇게 말한다', () => {
    const unknown: AlertItem = { ...makeAlert('a', '2026-10-23T09:00:00+09:00'), kind: 'product', product: null }

    expect(getAlertDescription(unknown, NOW)).toBe('Detected item: Item unidentified')
  })
})

describe('Alert Details', () => {
  function fact(alert: AlertItem, label: string) {
    return getAlertFacts(alert, CAMERAS, NOW).find((item) => item.label === label)?.value
  }

  test('공통 정보를 보여준다', () => {
    const alert = makeAlert('a', '2026-10-23T14:32:00+09:00')

    expect(fact(alert, 'Event Time')).toBe('Oct 23 2:32 PM')
    expect(fact(alert, 'Camera')).toBe('입구 · Camera 01')
    expect(fact(alert, 'Event Type')).toBe('Product Damage')
    expect(fact(alert, 'Review Status')).toBe('To Review')
  })

  test('상품 이동은 경로와 결제 상태를 보여준다', () => {
    expect(fact(makeMovementAlert(true), 'Route')).toBe('입구 → Freezer')
    expect(fact(makeMovementAlert(true), 'Payment Status')).toBe('Payment Unverified')
    expect(fact(makeMovementAlert(false), 'Payment Status')).toBe('Payment Verified')
  })

  test('문 개방은 개방 시간과 허용 시간을 보여준다', () => {
    expect(fact(makeDoorAlert(), 'Time Open')).toBe('28 min elapsed')
    expect(fact(makeDoorAlert(), 'Time Limit')).toBe('35 min')
  })

  test('상품 훼손은 상품을 보여주고 모르면 확인 불가로 표시한다', () => {
    const unknown: AlertItem = { ...makeAlert('a', '2026-10-23T09:00:00+09:00'), kind: 'product', product: null }

    expect(fact(makeAlert('a', '2026-10-23T09:00:00+09:00'), 'Detected Item')).toBe('Chocolate Ice Cream')
    expect(fact(unknown, 'Detected Item')).toBe('Item unidentified')
  })

  test('의심 알림의 안내는 AI 결과만으로 단정하지 않는다고 말한다', () => {
    expect(getAlertGuide(makeMovementAlert(true))).toContain('before drawing a conclusion')
    expect(getAlertGuide(makeAlert('a', '2026-10-23T09:00:00+09:00'))).toContain('inspect the item before confirming damage')
  })

  test('결제된 이동과 문 개방은 각자의 안내를 보여준다', () => {
    expect(getAlertGuide(makeMovementAlert(false))).toContain('payment was verified')
    expect(getAlertGuide(makeDoorAlert())).toContain('Check that the door is closed')
  })
})

describe('클립 확인 버튼', () => {
  const clips = [{ id: 'c1', alertId: 'move', duration: '00:10' }]

  test('미결제 상품 이동은 클립을 볼 수 있다', () => {
    expect(canViewClip(makeMovementAlert(true), clips)).toBe(true)
  })

  test('미결제가 아닌 상품 이동은 클립이 있어도 볼 수 없다', () => {
    expect(canViewClip(makeMovementAlert(false), clips)).toBe(false)
  })

  test('클립이 없는 알림은 볼 수 없다', () => {
    expect(canViewClip(makeAlert('other', '2026-10-23T09:00:00+09:00'), clips)).toBe(false)
  })
})

describe('Fridge Door Open', () => {
  test('열려 있는 동안 현재 시각까지의 경과 시간을 보여준다', () => {
    expect(getDoorStatus(makeDoorAlert(), NOW)).toEqual({
      isOpen: true,
      elapsedMinutes: 28,
      progress: 80,
      label: '28 min elapsed',
    })
  })

  test('시간이 지나면 경과 시간이 늘어난다', () => {
    const later = new Date('2026-10-23T15:03:00+09:00')

    expect(getDoorStatus(makeDoorAlert(), later).elapsedMinutes).toBe(31)
  })

  test('기준 시간의 2배가 넘어도 진행률은 100을 넘지 않는다', () => {
    const later = new Date('2026-10-23T16:00:00+09:00')

    expect(getDoorStatus(makeDoorAlert(), later).progress).toBe(100)
  })

  test('문이 닫히면 경과 시간이 멈춘다', () => {
    const closed = makeDoorAlert({ closedAt: '2026-10-23T14:50:00+09:00' })

    expect(getDoorStatus(closed, NOW)).toMatchObject({ isOpen: false, elapsedMinutes: 18, label: 'Closed after 18 min' })
  })

  test('기기 시각이 개방 시각보다 빨라도 음수가 되지 않는다', () => {
    const earlier = new Date('2026-10-23T14:00:00+09:00')

    expect(getDoorStatus(makeDoorAlert(), earlier).elapsedMinutes).toBe(0)
  })
})

describe('오늘의 클립', () => {
  test('오늘 알림의 클립만 최신순으로 알림 정보와 묶어 보여준다', () => {
    const alerts = [
      makeAlert('morning', '2026-10-23T09:00:00+09:00'),
      makeAlert('noon', '2026-10-23T12:00:00+09:00'),
      makeAlert('yesterday', '2026-10-22T23:59:00+09:00'),
    ]
    const clips = [
      { id: 'c1', alertId: 'morning', duration: '00:10' },
      { id: 'c2', alertId: 'noon', duration: '00:20' },
      { id: 'c3', alertId: 'yesterday', duration: '00:30' },
    ]

    expect(getTodayClips(clips, alerts, NOW)).toEqual([
      {
        id: 'c2',
        alertId: 'noon',
        kind: 'product',
        title: '알림 noon',
        time: '12:00 PM',
        cameraId: 'one',
        duration: '00:20',
      },
      {
        id: 'c1',
        alertId: 'morning',
        kind: 'product',
        title: '알림 morning',
        time: '9:00 AM',
        cameraId: 'one',
        duration: '00:10',
      },
    ])
  })

  test('원본 알림이 없는 클립은 뺀다', () => {
    expect(getTodayClips([{ id: 'c1', alertId: 'gone', duration: '00:10' }], [], NOW)).toEqual([])
  })

  test('결제가 확인된 상품 이동의 클립은 뺀다', () => {
    expect(getTodayClips([{ id: 'c1', alertId: 'move', duration: '00:10' }], [makeMovementAlert(false)], NOW)).toEqual([])
  })

  test('영상 분석 이동은 결제 상태를 확정하지 않고 근거 클립을 보여준다', () => {
    const analysis = {
      ...makeMovementAlert(false),
      source: 'analysis' as const,
      confidence: 0.73,
      reason: '사람 추적 대상이 이동해 영상 확인이 필요합니다.',
    }
    const clip = { id: 'analysis-clip', alertId: analysis.id, duration: '00:10', mediaId: 'media-1' }

    expect(canViewClip(analysis, [clip])).toBe(true)
    expect(getAlertDescription(analysis, NOW)).toContain('Please review the video')
    expect(getAlertDescription(analysis, NOW)).not.toContain('Payment verified')
    expect(getAlertFacts(analysis, CAMERAS, NOW)).toContainEqual({ label: 'Payment Status', value: 'No Payment Data' })
    expect(getAlertFacts(analysis, CAMERAS, NOW)).toContainEqual({ label: 'Confidence', value: '73%' })
    expect(getAlertGuide(analysis)).toContain('Check the footage and payment records')
  })

  test('키오스크 결제 알림과 단일 인물이 연결되면 대상과 체류 시간을 보여준다', () => {
    const paidAnalysis = {
      ...makeMovementAlert(false),
      source: 'analysis',
      confidence: 0.82,
      personId: 'Human 1',
      dwellSeconds: 13.6,
      paymentStatus: 'paid',
      paymentEventId: 'pay-1',
    } as Extract<AlertItem, { kind: 'movement' }>

    expect(getAlertDescription(paidAnalysis, NOW)).toContain('Human 1 · Payment verified')
    expect(getAlertFacts(paidAnalysis, CAMERAS, NOW)).toContainEqual({ label: 'Tracked Person', value: 'Human 1' })
    expect(getAlertFacts(paidAnalysis, CAMERAS, NOW)).toContainEqual({ label: 'Dwell Time', value: '00:13' })
    expect(getAlertFacts(paidAnalysis, CAMERAS, NOW)).toContainEqual({
      label: 'Payment Status',
      value: 'Payment Verified (Kiosk)',
    })
    expect(getAlertGuide(paidAnalysis)).toContain('A kiosk payment was linked')
  })

  test('영상 행동 감지는 근거와 신뢰도와 추적 대상을 보여준다', () => {
    const behavior = {
      ...makeAlert('lying', '2026-10-23T14:20:00+09:00'),
      kind: 'behavior' as const,
      category: 'person_lying' as const,
      confidence: 0.86,
      reason: '가로형 사람 박스가 지속됐습니다.',
      personId: 'Human 2',
    }

    expect(getAlertDescription(behavior, NOW)).toBe('Possible Fall or Lying Down · Human 2 · Please review the video.')
    expect(getAlertFacts(behavior, CAMERAS, NOW)).toContainEqual({ label: 'Confidence', value: '86%' })
    expect(getAlertFacts(behavior, CAMERAS, NOW)).toContainEqual({ label: 'Tracked Person', value: 'Human 2' })
    expect(getAlertGuide(behavior)).toContain('Review the video to verify the alert')
  })

  test('영상 분석 기물 파손은 확정하지 않고 영상 확인을 요청한다', () => {
    const damage: AlertItem = {
      ...makeAlert('damage', '2026-10-23T14:20:00+09:00'),
      kind: 'product',
      product: null,
      target: 'property',
      source: 'analysis',
      confidence: 0.62,
      reason: 'Possible property damage detected. Please review the video.',
      personId: 'Human 1',
    }

    expect(getAlertDescription(damage, NOW)).toBe('Possible property damage detected. Please review the video.')
    expect(getAlertFacts(damage, CAMERAS, NOW)).toContainEqual({ label: 'Event Type', value: 'Property Damage' })
    expect(getAlertFacts(damage, CAMERAS, NOW)).toContainEqual({ label: 'Assessment', value: 'Review Video (Damage Unconfirmed)' })
    expect(getAlertFacts(damage, CAMERAS, NOW)).not.toContainEqual({ label: 'Detected Item', value: 'Item unidentified' })
    expect(getAlertGuide(damage)).toContain('inspect the store to verify it')
  })

  test('관절 기반 쓰러짐은 판단 방식을 보여준다', () => {
    const lying: AlertItem = {
      ...makeAlert('lying', '2026-10-23T14:20:00+09:00'),
      kind: 'behavior',
      category: 'person_lying',
      confidence: 0.81,
      reason: '관절 기반 몸통 기울기와 자세가 지속돼 쓰러짐·눕기 의심입니다. 영상 확인 필요.',
      personId: 'Human 2',
      detectionBasis: 'box_fallback',
    }

    expect(getAlertDescription(lying, NOW)).toBe('Possible Fall or Lying Down · Human 2 · Please review the video.')
    expect(getAlertFacts(lying, CAMERAS, NOW)).toContainEqual({ label: 'Detection Method', value: 'Bounding Box Ratio (Low Confidence)' })
  })

  test('퇴장 알림은 입장·퇴장·체류와 결제 연결을 보여준다', () => {
    const base = {
      ...makeAlert('exit', '2026-10-23T14:20:00+09:00'),
      kind: 'behavior' as const,
      category: 'entrance_exit' as const,
      confidence: 1,
      reason: 'Exit',
      personId: 'Human 1',
      enteredAtSeconds: 2,
      exitedAtSeconds: 33,
      dwellSeconds: 31,
      lastZone: '출입구',
    }
    const paid: AlertItem = {
      ...base,
      paymentStatus: 'paid',
      paymentEventId: 'kiosk-pay-1',
      paymentLinkedAtSeconds: 24,
      exitStatus: 'paid_exit',
    }
    const unpaid: AlertItem = { ...base, paymentStatus: 'unknown', exitStatus: 'payment_check_required' }

    expect(getAlertDescription(paid, NOW)).toBe('Human 1 · Exited after payment · Dwell 00:31')
    expect(getAlertFacts(paid, CAMERAS, NOW)).toEqual(
      expect.arrayContaining([
        { label: 'Entry', value: 'Video 00:02' },
        { label: 'Exit', value: 'Video 00:33' },
        { label: 'Dwell Time', value: '00:31' },
        { label: 'Last Location', value: '출입구' },
        { label: 'Payment Status', value: 'Paid (kiosk event kiosk-pay-1)' },
        { label: 'Payment Link', value: 'Video 00:24' },
      ]),
    )
    expect(getAlertDescription(unpaid, NOW)).toBe('Human 1 · Payment unverified · Dwell 00:31 · Please review the video.')
    expect(getAlertFacts(unpaid, CAMERAS, NOW)).toContainEqual({ label: 'Payment Status', value: 'Verify Payment' })
    expect(getAlertGuide(unpaid)).toContain('Review payment records and footage before drawing a conclusion')
    expect(getAlertGuide(unpaid)).not.toContain('theft')
  })

  test('냉장고 문 알림은 기기와 문별 개방률 추정치를 보여준다', () => {
    const door: AlertItem = {
      ...makeAlert('fridge', '2026-10-23T14:20:00+09:00'),
      kind: 'behavior',
      category: 'door_open_suspected',
      confidence: 0.81,
      reason: '문 상태 확인이 필요합니다.',
      personId: null,
      applianceId: 'fridge-01',
      applianceLabel: 'Beverage Fridge',
      applianceType: 'display_fridge',
      doorId: 'door-01',
      openPercentage: 68,
      doors: [
        { doorId: 'door-01', state: 'open', openPercentage: 68, confidence: 0.81, observedAtSeconds: 24 },
        { doorId: 'door-02', state: 'unknown', openPercentage: null, confidence: 0, observedAtSeconds: 24 },
      ],
    }

    expect(getAlertDescription(door, NOW)).toBe('Beverage Fridge door-01 · Estimated opening 68% · Please review the video.')
    expect(getAlertFacts(door, CAMERAS, NOW)).toEqual(
      expect.arrayContaining([
        { label: 'Device', value: 'Beverage Fridge (fridge-01)' },
        { label: 'Door door-01', value: 'Open · Estimated opening 68% · confidence 81%' },
        { label: 'Door door-02', value: 'Unknown · Estimated opening Unknown · confidence 0%' },
      ]),
    )
    expect(getDoorOpenings(door).map((item) => item.percentage)).toEqual([68, null])
  })

  test('자정 전후 클립은 각각 자기 날짜에 들어간다', () => {
    const alerts = [makeAlert('before', '2026-10-22T23:59:00+09:00'), makeAlert('after', '2026-10-23T00:01:00+09:00')]
    const clips = [
      { id: 'c1', alertId: 'before', duration: '00:10' },
      { id: 'c2', alertId: 'after', duration: '00:10' },
    ]

    expect(getTodayClips(clips, alerts, NOW).map((clip) => clip.id)).toEqual(['c2'])
  })
})

describe('선택 카메라', () => {
  test('카메라가 없으면 null을 돌려준다', () => {
    expect(getActiveCamera([], null)).toBeNull()
  })

  test('선택한 카메라를 돌려준다', () => {
    expect(getActiveCamera(CAMERAS, 'two')).toBe(CAMERAS[1])
  })

  test('선택한 카메라가 삭제되면 첫 번째 카메라를 돌려준다', () => {
    expect(getActiveCamera(CAMERAS, 'deleted')).toBe(CAMERAS[0])
  })
})

describe('Inquiries', () => {
  test('전체 문의와 점주 확인이 필요한 문의를 센다', () => {
    const inquiries = [
      makeInquiry('forwarded'),
      makeInquiry('ai', { status: 'ai_resolved' }),
      makeInquiry('past', { occurredAt: '2026-10-22T10:00:00+09:00' }),
      makeInquiry('read', { read: true }),
    ]

    expect(getInquirySummary(inquiries)).toEqual({ total: 4, needsOwner: 2 })
  })

  test('문의 상태를 고른다', () => {
    const reply = { id: 'r', body: '답변', sentAt: '2026-10-23T10:00:00+09:00', delivered: false }

    expect(getInquiryState(makeInquiry('a'))).toEqual({ label: 'To Review', done: false })
    expect(getInquiryState(makeInquiry('b', { read: true }))).toEqual({ label: 'Reviewed', done: true })
    expect(getInquiryState(makeInquiry('c', { status: 'ai_resolved' }))).toEqual({ label: 'Replied', done: true })
    expect(getInquiryState(makeInquiry('d', { read: true, replies: [reply] }))).toEqual({ label: 'Replied', done: true })
  })

  test('시각과 응대 주체를 함께 보여준다', () => {
    expect(getInquiryMeta(makeInquiry('a'), NOW)).toBe('10:00 AM · Sent to Owner')
    expect(getInquiryMeta(makeInquiry('b', { status: 'ai_resolved' }), NOW)).toBe('10:00 AM · AI Answered')
  })

  test('고객의 말과 AI의 말을 구분한다', () => {
    expect(parseTranscriptLine('고객: 문이 안 열려요')).toEqual({ sender: 'Customer', text: '문이 안 열려요', fromCustomer: true })
    expect(parseTranscriptLine('AI: 전달했습니다')).toEqual({ sender: 'AI Assistant', text: '전달했습니다', fromCustomer: false })
  })

  test('보낸 사람이 없는 줄도 내용을 잃지 않는다', () => {
    expect(parseTranscriptLine('시스템 기록입니다')).toEqual({ sender: 'Record', text: '시스템 기록입니다', fromCustomer: false })
  })

  test('내용 안의 콜론은 보낸 사람으로 착각하지 않는다', () => {
    expect(parseTranscriptLine('고객: 3:12 PM에 결제했어요').text).toBe('3:12 PM에 결제했어요')
    expect(parseTranscriptLine('아주 긴 문장으로 시작하는 줄입니다: 내용').sender).toBe('Record')
  })
})

describe('새 소식 알림', () => {
  const allOn: NotificationSettings = { push: true, alert: true, door: true, inquiry: true, camera: true, sound: true }
  const empty = { alerts: [], inquiries: [], cameras: [], notificationSettings: allOn }
  const offline = { ...CAMERAS[0], status: 'disconnected' as const }

  test('새 알림과 새 문의를 알려준다', () => {
    const next = {
      ...empty,
      alerts: [makeAlert('a', '2026-10-23T09:00:00+09:00'), makeDoorAlert()],
      inquiries: [makeInquiry('q')],
    }

    expect(getNewNotifications(empty, next)).toEqual(['알림 a', '알림 door', 'New inquiry: 문의 q'])
  })

  test('이미 본 항목은 다시 알리지 않는다', () => {
    const current = { ...empty, alerts: [makeAlert('a', '2026-10-23T09:00:00+09:00')], inquiries: [makeInquiry('q')] }

    expect(getNewNotifications(current, current)).toEqual([])
  })

  test('카메라 끊김과 복구를 알려준다', () => {
    const on = { ...empty, cameras: [CAMERAS[0]] }
    const off = { ...empty, cameras: [offline] }

    expect(getNewNotifications(on, off)).toEqual(['입구 camera disconnected'])
    expect(getNewNotifications(off, on)).toEqual(['입구 camera reconnected'])
  })

  test('처음 연결된 카메라는 알리지 않는다', () => {
    expect(getNewNotifications(empty, { ...empty, cameras: [CAMERAS[0]] })).toEqual([])
  })

  test('꺼 둔 종류는 알리지 않는다', () => {
    const next = {
      alerts: [makeAlert('a', '2026-10-23T09:00:00+09:00'), makeDoorAlert()],
      inquiries: [makeInquiry('q')],
      cameras: [offline],
      notificationSettings: { ...allOn, alert: false, door: false, inquiry: false, camera: false },
    }

    expect(getNewNotifications({ ...empty, cameras: [CAMERAS[0]] }, next)).toEqual([])
  })

  test('문 개방과 이상 행동은 따로 끌 수 있다', () => {
    const alerts = [makeAlert('a', '2026-10-23T09:00:00+09:00'), makeDoorAlert()]

    expect(
      getNewNotifications(empty, { ...empty, alerts, notificationSettings: { ...allOn, door: false } }),
    ).toEqual(['알림 a'])
    expect(
      getNewNotifications(empty, { ...empty, alerts, notificationSettings: { ...allOn, alert: false } }),
    ).toEqual(['알림 door'])
  })
})

describe('리포트 기간', () => {
  test('오늘은 하루짜리 기간이다', () => {
    expect(getPresetPeriod(1, NOW)).toEqual({ start: '2026-10-23', end: '2026-10-23' })
  })

  test('7일은 오늘을 포함한 최근 7일이다', () => {
    expect(getPresetPeriod(7, NOW)).toEqual({ start: '2026-10-17', end: '2026-10-23' })
  })

  test('월말을 넘겨도 시작일을 계산한다', () => {
    expect(getPresetPeriod(30, NOW)).toEqual({ start: '2026-09-24', end: '2026-10-23' })
  })
})

describe('Reports', () => {
  const alerts = [
    makeAlert('before', '2026-10-16T23:59:00+09:00', true),
    makeAlert('first', '2026-10-17T00:00:00+09:00', true),
    makeAlert('peak-1', '2026-10-20T09:00:00+09:00', true),
    makeAlert('peak-2', '2026-10-20T10:00:00+09:00'),
    makeAlert('last', '2026-10-23T23:59:00+09:00', true),
    makeAlert('after', '2026-10-24T00:00:00+09:00'),
  ]

  function total(period: Period, items = alerts) {
    return getReportTrend(items, period).reduce((sum, point) => sum + point.count, 0)
  }

  test('기간의 첫날과 마지막 날을 포함해 집계한다', () => {
    expect(getReportStats(alerts, WEEK)).toEqual({ detected: 4, resolved: 3, unconfirmed: 1 })
  })

  test('총 이벤트는 처리 완료와 미확인의 합이다', () => {
    const { detected, resolved, unconfirmed } = getReportStats(alerts, WEEK)

    expect(resolved + unconfirmed).toBe(detected)
  })

  test('7일 추이는 요일별이고 이벤트가 없는 날도 포함한다', () => {
    const trend = getReportTrend(alerts, WEEK)

    expect(trend.map((point) => point.label)).toEqual(['Sat', 'Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri'])
    expect(trend[1]).toMatchObject({ count: 0, ratio: 0 })
  })

  test('7일 추이의 합계는 총 이벤트와 같다', () => {
    expect(total(WEEK)).toBe(getReportStats(alerts, WEEK).detected)
  })

  test('가장 많은 날을 기준으로 막대 비율을 계산하고 강조한다', () => {
    const trend = getReportTrend(alerts, WEEK)

    expect(trend[0]).toMatchObject({ count: 1, ratio: 0.5, isPeak: false })
    expect(trend[3]).toMatchObject({ count: 2, ratio: 1, isPeak: true })
  })

  test('기간 내 이벤트가 없으면 비율이 0이고 강조하지 않는다', () => {
    expect(getReportTrend([], WEEK).every((point) => point.ratio === 0 && !point.isPeak)).toBe(true)
  })

  test('오늘 추이는 4시간 단위 여섯 구간이다', () => {
    const day = { start: '2026-10-20', end: '2026-10-20' }

    expect(getReportTrend(alerts, day).map((point) => point.label)).toEqual(['00:00', '04:00', '08:00', '12:00', '16:00', '20:00'])
    expect(total(day)).toBe(2)
  })

  test('시간대는 한국 시간으로 나누고 구간 경계는 뒤 구간에 넣는다', () => {
    const day = { start: '2026-10-20', end: '2026-10-20' }
    const edges = [makeAlert('a', '2026-10-20T03:59:00+09:00'), makeAlert('b', '2026-10-20T04:00:00+09:00')]

    expect(getReportTrend(edges, day).map((point) => point.count)).toEqual([1, 1, 0, 0, 0, 0])
  })

  test('30일 추이는 7일씩 묶고 합계는 총 이벤트와 같다', () => {
    const month = getPresetPeriod(30, NOW)
    const trend = getReportTrend(alerts, month)

    expect(trend.map((point) => point.label)).toEqual(['Week 1', 'Week 2', 'Week 3', 'Week 4', 'Week 5'])
    expect(total(month)).toBe(getReportStats(alerts, month).detected)
  })

  test('8일부터 주 단위로 묶는다', () => {
    const period = { start: '2026-10-16', end: '2026-10-23' }

    expect(getReportTrend(alerts, period).map((point) => point.label)).toEqual(['Week 1', 'Week 2'])
  })
})
