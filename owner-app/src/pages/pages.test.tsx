import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, test, vi } from 'vitest'
import type { AlertItem } from '../domain/types'
import { alerts, cameras, clips, demoNow, inquiries, notices, notificationSettings, onlineIntegration, store } from '../test/fixtures'
import AlertDetailPage from './AlertDetailPage'
import AlertsPage from './AlertsPage'
import CctvPage from './CctvPage'
import HomePage from './HomePage'
import InquiriesPage from './InquiriesPage'
import NoticesPage from './NoticesPage'
import NotificationSettingsPage from './NotificationSettingsPage'
import ReportPage from './ReportPage'
import SettingsPage from './SettingsPage'

function stat(label: string) {
  return screen.getByText(label).parentElement!
}

describe('Home', () => {
  function renderHome(props: Partial<Parameters<typeof HomePage>[0]> = {}) {
    render(
      <HomePage
        store={store}
        integration={onlineIntegration}
        cameras={cameras}
        alerts={alerts}
        inquiries={inquiries}
        now={demoNow}
        {...props}
      />,
    )
  }

  test('서버 데이터로 계산한 숫자를 보여준다', () => {
    renderHome()

    expect(stat('Detected Events')).toHaveTextContent('3events')
    expect(stat('To Review')).toHaveTextContent('1event')
    expect(stat('Connection Status')).toHaveTextContent('3cameras')
    expect(screen.getByText('2 inquiries received')).toBeInTheDocument()
    expect(screen.getByText('3 connected cameras')).toBeInTheDocument()
    expect(screen.getByText('3 connected cameras · Last detection 2:42 PM')).toBeInTheDocument()
  })

  test('날짜, 매장 이름, 운영 상태를 보여준다', () => {
    renderHome()

    expect(screen.getByText('Fri, Oct 23 · Store Overview')).toBeInTheDocument()
    expect(screen.getByText(store.name)).toBeInTheDocument()
    expect(screen.getByText('Online')).toBeInTheDocument()
  })

  test('최근 감지는 최신순으로 다섯 건이고 누르면 상세로 간다', () => {
    renderHome()

    const links = screen.getAllByRole('link').filter((link) => link.getAttribute('href')?.startsWith('#alerts/'))

    expect(links).toHaveLength(5)
    expect(links[0]).toHaveAttribute('href', '#alerts/e1')
    expect(links[0]).toHaveTextContent('냉장고 문 장시간 개방')
    expect(links[0]).toHaveTextContent('냉동고 구역 · 카메라 03 · 2:42 PM · To Review')
  })

  test('이벤트가 없으면 0건과 빈 상태를 보여준다', () => {
    renderHome({ alerts: [], inquiries: [], cameras: [] })

    expect(stat('Detected Events')).toHaveTextContent('0events')
    expect(stat('Connection Status')).toHaveTextContent('0cameras')
    expect(screen.getByText('No activity recorded yet.')).toBeInTheDocument()
    expect(screen.getByText('No cameras registered.')).toBeInTheDocument()
  })

  test('첫 번째 카메라를 영상이 아니라고 밝히며 보여준다', () => {
    renderHome()

    expect(screen.getByRole('link', { name: 'Open Camera View' })).toHaveTextContent('매장 입구')
    expect(screen.getByText('Waiting for video')).toBeInTheDocument()
  })

  test('매장 선택을 누르면 연결된 매장을 안내하고 닫을 수 있다', async () => {
    renderHome()

    await userEvent.click(screen.getByRole('button', { name: 'Select Store' }))
    expect(screen.getByRole('dialog')).toHaveTextContent(`One store is connected: ${store.name}.`)

    await userEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})

describe('CCTV', () => {
  function renderCctv(props: Partial<Parameters<typeof CctvPage>[0]> = {}) {
    const onSelectCamera = vi.fn()
    render(
      <CctvPage
        cameras={cameras}
        clips={[]}
        cameraId={null}
        onSelectCamera={onSelectCamera}
        loadMediaUrl={vi.fn()}
        {...props}
      />,
    )
    return onSelectCamera
  }

  test('첫 번째 카메라를 기본으로 선택한다', () => {
    renderCctv()

    expect(screen.getByRole('button', { name: /매장 입구/ })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('3 cameras connected.')).toBeInTheDocument()
  })

  test('카메라를 고르면 알려주고 고른 카메라를 표시한다', async () => {
    const onSelectCamera = renderCctv({ cameraId: 'cam-02' })

    expect(screen.getByRole('button', { name: /상품 진열대/ })).toHaveAttribute('aria-pressed', 'true')

    await userEvent.click(screen.getByRole('button', { name: /냉동고 구역/ }))
    expect(onSelectCamera).toHaveBeenCalledWith('cam-03')
  })

  test('등록된 녹화영상은 실제 video 컨트롤로 재생한다', async () => {
    renderCctv({
      cameras: [{ ...cameras[0], mediaId: 'recording-1' }],
      loadMediaUrl: vi.fn(async () => 'blob:recording-1'),
    })

    const video = await screen.findByRole('video', { name: '매장 입구 video' })
    expect(video).toHaveAttribute('src', 'blob:recording-1')
    expect(video).toHaveAttribute('controls')
    expect(screen.queryByText('Waiting for video')).not.toBeInTheDocument()
  })

  test('보호 영상을 받지 못하면 오류와 대체 화면을 보여준다', async () => {
    renderCctv({
      cameras: [{ ...cameras[0], mediaId: 'missing' }],
      loadMediaUrl: vi.fn(async () => Promise.reject(new Error('missing'))),
    })

    expect(await screen.findByRole('alert')).toHaveTextContent('Video unavailable')
    expect(screen.getByText('Waiting for video')).toBeInTheDocument()
  })

  test('끊긴 카메라는 끊겼다고 표시한다', () => {
    const list = [{ ...cameras[0], status: 'disconnected' as const }, cameras[1]]
    renderCctv({ cameras: list })

    expect(screen.getByText('Disconnected')).toBeInTheDocument()
    expect(screen.getByText('Offline')).toBeInTheDocument()
    expect(screen.getByText('1 of 2 cameras connected.')).toBeInTheDocument()
  })

  test('카메라가 없으면 안내만 보여준다', () => {
    renderCctv({ cameras: [] })

    expect(screen.getByText('No cameras registered.')).toBeInTheDocument()
    expect(screen.getByText('Connected cameras appear here.')).toBeInTheDocument()
  })

  test('오늘의 클립을 누르면 알림 상세로 간다', () => {
    renderCctv({
      clips: [
        {
          id: 'c1',
          alertId: 'e1',
          kind: 'duration',
          title: '냉장고 문 장시간 개방',
          time: '2:42 PM',
          cameraId: 'cam-03',
          duration: '00:22',
        },
      ],
    })

    expect(screen.getByRole('link', { name: /냉장고 문 장시간 개방/ })).toHaveAttribute('href', '#alerts/e1')
  })

  test('클립이 없으면 없다고 말한다', () => {
    renderCctv()

    expect(screen.getByText('No event clips today.')).toBeInTheDocument()
  })

  test('카메라 관리 정보를 볼 수 있다', async () => {
    renderCctv()

    await userEvent.click(screen.getByRole('button', { name: 'View Camera Setup' }))

    expect(screen.getByRole('dialog')).toHaveTextContent('3 of 3 cameras connected.')
  })
})

describe('Alerts', () => {
  function renderAlerts(items: AlertItem[] = alerts) {
    render(<AlertsPage alerts={items} cameras={cameras} now={demoNow} />)
  }

  test('오늘 알림을 날짜 제목과 함께 보여주고 지난 확인 알림은 뺀다', () => {
    renderAlerts()

    expect(screen.getByText('Today · Oct 23')).toBeInTheDocument()
    expect(screen.getAllByRole('link').filter((link) => link.getAttribute('href')?.startsWith('#alerts/'))).toHaveLength(3)
  })

  test('각 알림을 누르면 상세로 간다', () => {
    renderAlerts()

    expect(screen.getByRole('link', { name: /상품 이동 감지/ })).toHaveAttribute('href', '#alerts/e2')
  })

  test('필터로 확인 상태별로 볼 수 있다', async () => {
    renderAlerts()

    await userEvent.click(screen.getByRole('button', { name: 'To Review' }))
    expect(screen.queryByText('상품 이동 감지')).not.toBeInTheDocument()
    expect(screen.getByText('냉장고 문 장시간 개방')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Reviewed' }))
    expect(screen.getByText('상품 이동 감지')).toBeInTheDocument()
    expect(screen.queryByText('냉장고 문 장시간 개방')).not.toBeInTheDocument()
  })

  test('알림이 하나도 없으면 집계 전이라고 말한다', () => {
    renderAlerts([])

    expect(screen.getByText('No alerts recorded yet.')).toBeInTheDocument()
  })

  test('필터 결과만 비어 있으면 다르게 말한다', async () => {
    renderAlerts([alerts[0]])

    await userEvent.click(screen.getByRole('button', { name: 'Reviewed' }))

    expect(screen.getByText('No matching alerts.')).toBeInTheDocument()
  })

  test('알림 설정으로 갈 수 있다', () => {
    renderAlerts()

    expect(screen.getByRole('link', { name: 'Alert Settings' })).toHaveAttribute('href', '#settings/notifications')
  })
})

describe('Alert Details', () => {
  function renderDetail(props: Partial<Parameters<typeof AlertDetailPage>[0]> = {}) {
    const handlers = { onResolve: vi.fn(), loadAlert: vi.fn(() => Promise.reject(new Error('none'))) }
    render(
      <AlertDetailPage
        alertId="e2"
        alerts={alerts}
        clips={clips}
        cameras={cameras}
        now={demoNow}
        revision={0}
        {...handlers}
        {...props}
      />,
    )
    return handlers
  }

  test('감지 정보와 안내를 보여준다', () => {
    renderDetail()

    expect(screen.getByRole('heading', { name: '상품 이동 감지' })).toBeInTheDocument()
    expect(screen.getByText('입구 진열대 → 냉동고 구역')).toBeInTheDocument()
    expect(screen.getByText('Payment Unverified')).toBeInTheDocument()
    expect(screen.getByText('Event Clip 00:14')).toBeInTheDocument()
    expect(screen.getByText(/Compare the clip with payment records/)).toBeInTheDocument()
  })

  test('확인 전 알림은 두 가지로 처리할 수 있다', async () => {
    const { onResolve } = renderDetail({ alertId: 'e1' })

    await userEvent.click(screen.getByRole('button', { name: 'Normal Activity' }))
    await userEvent.click(screen.getByRole('button', { name: 'Reviewed' }))

    expect(onResolve.mock.calls).toEqual([
      ['e1', 'normal'],
      ['e1', 'confirmed'],
    ])
  })

  test('처리한 알림은 다시 처리할 수 없다', () => {
    renderDetail()

    expect(screen.getByRole('button', { name: 'Normal Activity' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Resolved' })).toBeDisabled()
  })

  test('문 개방 알림은 경과를 막대로 보여준다', () => {
    renderDetail({ alertId: 'e1' })

    expect(screen.getByRole('progressbar', { name: 'Time Door Was Open' })).toHaveAttribute('aria-valuenow', '80')
  })

  test('냉장고 문 알림은 판단 가능한 문만 개방률 막대로 보여준다', () => {
    const door = {
      ...alerts[0],
      id: 'fridge-door',
      kind: 'behavior',
      title: 'Possible Fridge or Freezer Door Left Open',
      category: 'door_open_suspected',
      confidence: 0.81,
      reason: '문 상태 확인이 필요합니다.',
      personId: null,
      applianceId: 'fridge-01',
      applianceLabel: 'Beverage Fridge',
      doorId: 'door-01',
      openPercentage: 68,
      doors: [
        { doorId: 'door-01', state: 'open', openPercentage: 68, confidence: 0.81, observedAtSeconds: 24 },
        { doorId: 'door-02', state: 'unknown', openPercentage: null, confidence: 0, observedAtSeconds: 24 },
      ],
    } as AlertItem
    renderDetail({ alertId: 'fridge-door', alerts: [door] })

    expect(screen.getByRole('progressbar', { name: 'door-01 estimated opening' })).toHaveAttribute('aria-valuenow', '68')
    expect(screen.queryByRole('progressbar', { name: 'door-02 estimated opening' })).not.toBeInTheDocument()
    expect(screen.getByText('Unknown · Estimated opening Unknown · confidence 0%')).toBeInTheDocument()
  })

  test('결제가 확인된 상품 이동은 영상을 보여주지 않는다', () => {
    const paid = { ...alerts[1], unpaid: false } as AlertItem
    renderDetail({ alerts: [paid] })

    expect(screen.queryByText('Waiting for video')).not.toBeInTheDocument()
  })

  test('클립이 없으면 없다고 말한다', () => {
    renderDetail({ clips: [] })

    expect(screen.getByText('No event clip yet')).toBeInTheDocument()
  })

  test('사라진 카메라의 알림도 열린다', () => {
    renderDetail({ cameras: [] })

    expect(screen.getByRole('heading', { name: '상품 이동 감지' })).toBeInTheDocument()
    expect(screen.getByText('Disconnected')).toBeInTheDocument()
  })

  test('오늘 목록에 없는 지난 알림은 서버에서 불러온다', async () => {
    const loadAlert = vi.fn(async () => ({ alert: alerts[3], clip: null }))
    renderDetail({ alertId: alerts[3].id, alerts: [], loadAlert })

    expect(screen.getByText('Loading...')).toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: alerts[3].title })).toBeInTheDocument()
    expect(loadAlert).toHaveBeenCalledWith(alerts[3].id)
  })

  test('없는 알림은 찾을 수 없다고 말한다', async () => {
    renderDetail({ alertId: 'none', alerts: [] })

    expect(await screen.findByText('Alert not found.')).toBeInTheDocument()
  })

  test('화면을 떠난 뒤 도착한 응답은 무시한다', async () => {
    let finish: (value: { alert: AlertItem; clip: null }) => void = () => {}
    const loadAlert = () => new Promise<{ alert: AlertItem; clip: null }>((resolve) => (finish = resolve))
    const { unmount } = render(
      <AlertDetailPage
        alertId={alerts[3].id}
        alerts={[]}
        clips={[]}
        cameras={cameras}
        now={demoNow}
        revision={0}
        loadAlert={loadAlert}
        onResolve={vi.fn()}
      />,
    )

    unmount()
    await act(async () => finish({ alert: alerts[3], clip: null }))

    expect(screen.queryByRole('heading')).not.toBeInTheDocument()
  })
})

describe('Customer Inquiries', () => {
  function renderInquiries(props: Partial<Parameters<typeof InquiriesPage>[0]> = {}) {
    const handlers = { onRead: vi.fn(), onReply: vi.fn(async () => true) }
    render(<InquiriesPage inquiries={inquiries} now={demoNow} {...handlers} {...props} />)
    return handlers
  }

  function trigger(name: string | RegExp) {
    return screen.getByRole('button', { name })
  }

  test('문의 수와 확인이 필요한 수를 보여준다', () => {
    renderInquiries()

    expect(screen.getByText(/2 recent inquiries/)).toHaveTextContent('· 1 to review')
  })

  test('문의가 없으면 없다고 말한다', () => {
    renderInquiries({ inquiries: [] })

    expect(screen.getByText('No inquiries yet.')).toBeInTheDocument()
  })

  test('누르면 대화가 펼쳐지고 읽음 처리한다', async () => {
    const { onRead } = renderInquiries()

    await userEvent.click(trigger(/결제 후 상품이 나오지 않아요/))

    expect(trigger(/결제 후 상품이 나오지 않아요/)).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('AI 상담에서 해결되지 않아 점주에게 전달됨')).toBeInTheDocument()
    expect(screen.getAllByText('Customer')[0]).toBeInTheDocument()
    expect(onRead).toHaveBeenCalledWith('q1')
  })

  test('다시 누르면 접힌다', async () => {
    renderInquiries()

    await userEvent.click(trigger(/결제 후 상품이 나오지 않아요/))
    await userEvent.click(trigger(/결제 후 상품이 나오지 않아요/))

    expect(trigger(/결제 후 상품이 나오지 않아요/)).toHaveAttribute('aria-expanded', 'false')
  })

  test('이미 읽은 문의는 다시 읽음 처리하지 않는다', async () => {
    const { onRead } = renderInquiries({ inquiries: [{ ...inquiries[0], read: true }] })

    await userEvent.click(trigger(/결제 후 상품이 나오지 않아요/))

    expect(onRead).not.toHaveBeenCalled()
  })

  test('답변을 보내면 입력칸을 비운다', async () => {
    const { onReply } = renderInquiries()
    await userEvent.click(trigger(/결제 후 상품이 나오지 않아요/))
    const panel = screen.getByRole('region', { name: /결제 후 상품이 나오지 않아요/ })
    const input = within(panel).getByLabelText('Enter Customer Reply')

    await userEvent.type(input, '  환불해 드릴게요  ')
    await userEvent.click(within(panel).getByRole('button', { name: 'Send Reply' }))

    expect(onReply).toHaveBeenCalledWith('q1', '환불해 드릴게요')
    await waitFor(() => expect(input).toHaveValue(''))
  })

  test('전송에 실패하면 입력한 내용을 남긴다', async () => {
    renderInquiries({ onReply: vi.fn(async () => false) })
    await userEvent.click(trigger(/결제 후 상품이 나오지 않아요/))
    const panel = screen.getByRole('region', { name: /결제 후 상품이 나오지 않아요/ })
    const input = within(panel).getByLabelText('Enter Customer Reply')

    await userEvent.type(input, '환불해 드릴게요{Enter}')

    await waitFor(() => expect(within(panel).getByRole('button', { name: 'Send Reply' })).toBeEnabled())
    expect(input).toHaveValue('환불해 드릴게요')
  })

  test('빈 답변은 보내지 않는다', async () => {
    const { onReply } = renderInquiries()
    await userEvent.click(trigger(/결제 후 상품이 나오지 않아요/))
    const panel = screen.getByRole('region', { name: /결제 후 상품이 나오지 않아요/ })

    await userEvent.click(within(panel).getByRole('button', { name: 'Send Reply' }))

    expect(onReply).not.toHaveBeenCalled()
  })

  test('보낸 답변과 전달 상태를 보여준다', () => {
    const replies = [
      { id: 'r1', body: '확인 중입니다', sentAt: '2026-10-23T14:10:00+09:00', delivered: true },
      { id: 'r2', body: '환불했습니다', sentAt: '2026-10-23T14:20:00+09:00', delivered: false },
    ]
    renderInquiries({ inquiries: [{ ...inquiries[0], replies }] })

    expect(screen.getByText('Owner · 2:10 PM · Delivered to Kiosk')).toBeInTheDocument()
    expect(screen.getByText('Owner · 2:20 PM · Pending Delivery')).toBeInTheDocument()
    expect(screen.getByText('Replied')).toBeInTheDocument()
  })
})

describe('Reports', () => {
  function renderReport(props: Partial<Parameters<typeof ReportPage>[0]> = {}) {
    const loadAlerts = vi.fn(async () => alerts)
    render(<ReportPage loadAlerts={loadAlerts} cameras={cameras} revision={0} now={demoNow} {...props} />)
    return loadAlerts
  }

  test('처음에는 최근 7일을 불러와 집계한다', async () => {
    const loadAlerts = renderReport()

    expect(await screen.findByText('Last 7 Days Detected Events')).toBeInTheDocument()
    expect(loadAlerts).toHaveBeenCalledWith({ start: '2026-10-17', end: '2026-10-23' })
    expect(screen.getByText('Reviewed').parentElement).toHaveTextContent('11')
    expect(screen.getByText('To Review').parentElement).toHaveTextContent('1')
  })

  test('기간을 바꾸면 그 기간을 다시 불러온다', async () => {
    const loadAlerts = renderReport()
    await screen.findByText('Last 7 Days Detected Events')

    await userEvent.click(screen.getByRole('button', { name: 'Today' }))
    expect(await screen.findByText('Today Detected Events')).toBeInTheDocument()
    expect(loadAlerts).toHaveBeenLastCalledWith({ start: '2026-10-23', end: '2026-10-23' })

    await userEvent.click(screen.getByRole('button', { name: '30 Days' }))
    expect(await screen.findByText('Last 30 Days Detected Events')).toBeInTheDocument()
    expect(loadAlerts).toHaveBeenLastCalledWith({ start: '2026-09-24', end: '2026-10-23' })
  })

  test('추이의 막대는 건수를 기간 단위로 보여준다', async () => {
    renderReport()
    const chart = await screen.findByRole('list', { name: 'Events by Period' })

    expect(within(chart).getAllByRole('listitem')).toHaveLength(7)
    expect(chart).toHaveTextContent('Fri')
  })

  test('주요 기록은 최신순 여섯 건이고 상세로 연결된다', async () => {
    renderReport()
    await screen.findByText('Last 7 Days Detected Events')

    const links = screen.getAllByRole('link')

    expect(links).toHaveLength(6)
    expect(links[0]).toHaveAttribute('href', '#alerts/e1')
  })

  test('이벤트가 없으면 비어 있다고 말한다', async () => {
    renderReport({ loadAlerts: async () => [] })

    expect(await screen.findByText('No events recorded yet.')).toBeInTheDocument()
    expect(screen.getByText('No detections in this period.')).toBeInTheDocument()
  })

  test('불러오기 실패를 알리고 다시 시도할 수 있다', async () => {
    const loadAlerts = vi.fn(async () => alerts).mockRejectedValueOnce(new Error('down'))
    renderReport({ loadAlerts })

    await userEvent.click(await screen.findByRole('button', { name: 'Try Again' }))

    expect(await screen.findByText('Last 7 Days Detected Events')).toBeInTheDocument()
    expect(screen.queryByText('Could not load the report.')).not.toBeInTheDocument()
  })

  test('먼저 고른 기간의 늦은 응답이 나중 결과를 덮어쓰지 않는다', async () => {
    let finishWeek: (value: AlertItem[]) => void = () => {}
    const loadAlerts = vi.fn((period: { start: string }) =>
      period.start === '2026-10-23' ? Promise.resolve([]) : new Promise<AlertItem[]>((resolve) => (finishWeek = resolve)),
    )
    renderReport({ loadAlerts })

    await userEvent.click(screen.getByRole('button', { name: 'Today' }))
    await screen.findByText('Today Detected Events')
    await act(async () => finishWeek(alerts))

    expect(screen.getByText('Today Detected Events')).toBeInTheDocument()
  })

  test('늦게 도착한 실패도 나중 결과에 영향을 주지 않는다', async () => {
    let failWeek: (reason: Error) => void = () => {}
    const loadAlerts = vi.fn((period: { start: string }) =>
      period.start === '2026-10-23' ? Promise.resolve([]) : new Promise<AlertItem[]>((_, reject) => (failWeek = reject)),
    )
    renderReport({ loadAlerts })

    await userEvent.click(screen.getByRole('button', { name: 'Today' }))
    await screen.findByText('Today Detected Events')
    await act(async () => failWeek(new Error('down')))

    expect(screen.queryByText('Could not load the report.')).not.toBeInTheDocument()
  })
})

describe('Settings', () => {
  function renderSettings(props: Partial<Parameters<typeof SettingsPage>[0]> = {}) {
    const handlers = {
      onRename: vi.fn(async () => true),
      onVoiceChange: vi.fn(async () => true),
      onAssistantChange: vi.fn(async () => true),
      onLogout: vi.fn(),
    }
    render(<SettingsPage store={store} integration={onlineIntegration} cameras={cameras} {...handlers} {...props} />)
    return handlers
  }

  test('매장 이름과 연결 상태를 보여준다', () => {
    renderSettings()

    expect(screen.getByText(store.name)).toBeInTheDocument()
    expect(screen.getByText('Online')).toBeInTheDocument()
    expect(screen.getByText('3 cameras connected')).toBeInTheDocument()
  })

  test('연동 전에는 정상으로 표시하지 않는다', () => {
    renderSettings({ integration: { status: 'waiting', lastSeenAt: null }, cameras: [] })

    expect(screen.getByText('Waiting for Connection')).toBeInTheDocument()
    expect(screen.getByText('No Cameras Connected')).toBeInTheDocument()
  })

  test('알림 설정과 공지사항으로 갈 수 있다', () => {
    renderSettings()

    expect(screen.getByRole('link', { name: /Alert Settings/ })).toHaveAttribute('href', '#settings/notifications')
    expect(screen.getByRole('link', { name: /Announcements/ })).toHaveAttribute('href', '#settings/notices')
  })

  test('매장 이름을 바꾸면 저장하고 창을 닫는다', async () => {
    const { onRename } = renderSettings()

    await userEvent.click(screen.getByRole('button', { name: /Store Information/ }))
    const input = screen.getByLabelText('Store Name')
    await userEvent.clear(input)
    await userEvent.type(input, ' 새 매장 ')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))

    expect(onRename).toHaveBeenCalledWith('새 매장')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  test('점주가 키오스크 음성을 여성과 남성 모델 중에서 선택한다', async () => {
    const onVoiceChange = vi.fn(async () => true)
    renderSettings({ onVoiceChange })

    await userEvent.click(screen.getByRole('button', { name: /Kiosk Voice/ }))
    await userEvent.selectOptions(screen.getByLabelText('Voice'), 'M4')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))

    expect(onVoiceChange).toHaveBeenCalledWith('M4')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  test('저장된 AI 매장 안내와 FAQ를 불러온다', async () => {
    renderSettings()

    await userEvent.click(screen.getByRole('button', { name: /AI Store Assistant/ }))

    expect(screen.getByLabelText('Store Overview')).toHaveValue(store.assistant.intro)
    expect(screen.getByLabelText('Opening Hours')).toHaveValue(store.assistant.hours)
    expect(screen.getByLabelText('FAQ Question')).toHaveValue(store.assistant.faqs[0].question)
    expect(screen.getByLabelText('FAQ Answer')).toHaveValue(store.assistant.faqs[0].answer)
  })

  test('AI 안내를 편집하고 FAQ를 추가해 저장한다', async () => {
    const onAssistantChange = vi.fn(async () => true)
    renderSettings({ onAssistantChange })
    await userEvent.click(screen.getByRole('button', { name: /AI Store Assistant/ }))

    await userEvent.clear(screen.getByLabelText('Store Overview'))
    await userEvent.type(screen.getByLabelText('Store Overview'), '새 매장 소개')
    await userEvent.click(screen.getByRole('button', { name: 'Add FAQ' }))
    const questions = screen.getAllByLabelText('FAQ Question')
    const answers = screen.getAllByLabelText('FAQ Answer')
    await userEvent.type(questions[1], '와이파이가 있나요?')
    await userEvent.type(answers[1], '무료 와이파이는 제공하지 않습니다.')
    await userEvent.click(screen.getByRole('button', { name: 'Save Assistant Settings' }))

    expect(onAssistantChange).toHaveBeenCalledWith({
      ...store.assistant,
      intro: '새 매장 소개',
      faqs: [
        ...store.assistant.faqs,
        { question: '와이파이가 있나요?', answer: '무료 와이파이는 제공하지 않습니다.' },
      ],
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  test('기존 FAQ를 삭제할 수 있다', async () => {
    const onAssistantChange = vi.fn(async () => true)
    renderSettings({ onAssistantChange })
    await userEvent.click(screen.getByRole('button', { name: /AI Store Assistant/ }))

    await userEvent.click(screen.getByRole('button', { name: 'Remove FAQ 1' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save Assistant Settings' }))

    expect(onAssistantChange).toHaveBeenCalledWith({ ...store.assistant, faqs: [] })
  })

  test('FAQ는 20개를 넘게 추가할 수 없다', async () => {
    const fullStore = {
      ...store,
      assistant: {
        ...store.assistant,
        faqs: Array.from({ length: 20 }, (_, index) => ({ question: `질문 ${index + 1}`, answer: '답변' })),
      },
    }
    renderSettings({ store: fullStore })
    await userEvent.click(screen.getByRole('button', { name: /AI Store Assistant/ }))

    expect(screen.getByRole('button', { name: 'Add FAQ' })).toBeDisabled()
  })

  test('AI 안내 저장 실패 시 편집 창을 유지해 다시 시도할 수 있다', async () => {
    renderSettings({ onAssistantChange: vi.fn(async () => false) })
    await userEvent.click(screen.getByRole('button', { name: /AI Store Assistant/ }))

    await userEvent.click(screen.getByRole('button', { name: 'Save Assistant Settings' }))

    await waitFor(() => expect(screen.getByRole('button', { name: 'Save Assistant Settings' })).toBeEnabled())
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  test('저장에 실패하면 창을 닫지 않고 다시 시도할 수 있다', async () => {
    renderSettings({ onRename: vi.fn(async () => false) })

    await userEvent.click(screen.getByRole('button', { name: /Store Information/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled())
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  test('이름을 비우면 저장할 수 없다', async () => {
    const { onRename } = renderSettings()

    await userEvent.click(screen.getByRole('button', { name: /Store Information/ }))
    await userEvent.clear(screen.getByLabelText('Store Name'))
    await userEvent.type(screen.getByLabelText('Store Name'), '{Enter}')

    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    expect(onRename).not.toHaveBeenCalled()
  })

  test('카메라 연결 현황을 볼 수 있다', async () => {
    renderSettings()

    await userEvent.click(screen.getByRole('button', { name: /Camera Connections/ }))

    expect(screen.getByRole('dialog')).toHaveTextContent('3 of 3 cameras connected.')
  })

  test.each([
    [/Help Center/, 'Replies sent from Inquiries'],
    [/Privacy and Security/, 'stored securely'],
  ])('%s 안내를 보여준다', async (name, text) => {
    renderSettings()

    await userEvent.click(screen.getByRole('button', { name }))

    expect(screen.getByRole('dialog')).toHaveTextContent(text)
  })

  test('창 바깥을 누르면 닫힌다', async () => {
    renderSettings()

    await userEvent.click(screen.getByRole('button', { name: /Help Center/ }))
    await userEvent.click(screen.getByRole('dialog').parentElement!)

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  test('창 안쪽을 눌러도 닫히지 않는다', async () => {
    renderSettings()

    await userEvent.click(screen.getByRole('button', { name: /Help Center/ }))
    await userEvent.click(screen.getByRole('dialog'))

    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  test('로그아웃할 수 있다', async () => {
    const { onLogout } = renderSettings()

    await userEvent.click(screen.getByRole('button', { name: 'Sign Out' }))

    expect(onLogout).toHaveBeenCalled()
  })

  test('서버 없는 화면에는 로그아웃이 없다', () => {
    renderSettings({ onLogout: undefined })

    expect(screen.queryByRole('button', { name: 'Sign Out' })).not.toBeInTheDocument()
  })
})

describe('Alert Settings', () => {
  test('현재 설정을 보여준다', () => {
    render(<NotificationSettingsPage settings={notificationSettings} onChange={vi.fn()} />)

    expect(screen.getByRole('switch', { name: 'Push Notifications' })).not.toBeChecked()
    expect(screen.getByRole('switch', { name: 'Unusual Activity Detection' })).toBeChecked()
    expect(screen.getAllByRole('switch')).toHaveLength(6)
  })

  test('스위치를 누르면 반대 값으로 바꾸라고 알려준다', async () => {
    const onChange = vi.fn()
    render(<NotificationSettingsPage settings={notificationSettings} onChange={onChange} />)

    await userEvent.click(screen.getByRole('switch', { name: 'Customer Inquiries' }))
    await userEvent.click(screen.getByRole('switch', { name: 'Push Notifications' }))

    expect(onChange.mock.calls).toEqual([
      ['inquiry', false],
      ['push', true],
    ])
  })
})

describe('Announcements', () => {
  test('공지를 불러와 날짜와 함께 보여준다', async () => {
    render(<NoticesPage loadNotices={async () => notices} />)

    expect(screen.getByText('Loading...')).toBeInTheDocument()
    expect(await screen.findByText('점주 앱 화면 개편 안내')).toBeInTheDocument()
    expect(screen.getByText('2026.10.20')).toBeInTheDocument()
    expect(screen.getByText('새벽 2시에 점검합니다.')).toBeInTheDocument()
  })

  test('공지가 없으면 없다고 말한다', async () => {
    render(<NoticesPage loadNotices={async () => []} />)

    expect(await screen.findByText('No announcements yet.')).toBeInTheDocument()
  })

  test('불러오지 못하면 알려준다', async () => {
    render(<NoticesPage loadNotices={() => Promise.reject(new Error('down'))} />)

    expect(await screen.findByText('Could not load announcements.')).toBeInTheDocument()
  })

  test('화면을 떠난 뒤 도착한 응답은 무시한다', async () => {
    let finish: (value: typeof notices) => void = () => {}
    let fail: (reason: Error) => void = () => {}
    const first = render(<NoticesPage loadNotices={() => new Promise((resolve) => (finish = resolve))} />)
    const second = render(<NoticesPage loadNotices={() => new Promise((_, reject) => (fail = reject))} />)

    first.unmount()
    second.unmount()
    await act(async () => {
      finish(notices)
      fail(new Error('down'))
    })

    expect(screen.queryByText('점주 앱 화면 개편 안내')).not.toBeInTheDocument()
  })
})
