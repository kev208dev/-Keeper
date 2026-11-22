import { useCallback, useEffect, useRef, useState } from 'react'
import type { KeeperApi } from './api/types'
import BottomNav from './components/BottomNav'
import { BackBar, StatusBar, TopBar } from './components/common'
import { getIntegrationNotice, getTodayClips, isNormalUsage, needsAlertReview } from './domain/rules'
import type { NotificationSettings, Resolution } from './domain/types'
import { useDashboard } from './hooks/useDashboard'
import { useNotifier } from './hooks/useNotifier'
import { useNow } from './hooks/useNow'
import { requestPushPermission } from './notifications'
import AlertDetailPage from './pages/AlertDetailPage'
import AlertsPage from './pages/AlertsPage'
import CctvPage from './pages/CctvPage'
import HomePage from './pages/HomePage'
import InquiriesPage from './pages/InquiriesPage'
import NoticesPage from './pages/NoticesPage'
import NotificationSettingsPage from './pages/NotificationSettingsPage'
import ReportPage from './pages/ReportPage'
import SettingsPage from './pages/SettingsPage'
import { parseRoute, type Route } from './tabs'

const TOAST_MS = 2300

type Layout = {
  className: string
  nav: boolean
  title?: string
  topBar?: boolean
  back?: { title: string; fallback: string }
}

const layouts: Record<Route['page'], Layout> = {
  home: { className: '', nav: true, topBar: true },
  cctv: { className: '', nav: true, topBar: true, title: 'Live CCTV' },
  alerts: { className: 'inner-page alerts-page', nav: true },
  alertDetail: {
    className: 'inner-page plain-page detail-v7',
    nav: false,
    back: { title: 'Alert Details', fallback: '#alerts' },
  },
  inquiries: { className: '', nav: true, topBar: true, title: 'Customer Inquiries' },
  report: { className: '', nav: true, topBar: true, title: 'Operations Report' },
  settings: { className: 'inner-page settings-v7', nav: true, topBar: true, title: 'Settings' },
  notificationSettings: {
    className: 'inner-page plain-page',
    nav: false,
    back: { title: 'Alert Settings', fallback: '#settings' },
  },
  notices: {
    className: 'inner-page plain-page',
    nav: false,
    back: { title: 'Announcements', fallback: '#settings' },
  },
}

const resolutionMessages: Record<Resolution, string> = {
  confirmed: 'Marked as reviewed',
  normal: 'Logged as normal activity',
}

type Props = {
  api: KeeperApi
  startAt: Date
  pollMs: number
  onUnauthorized?: () => void
  onLogout?: () => void
}

export default function OwnerApp({ api, startAt, pollMs, onUnauthorized, onLogout }: Props) {
  const now = useNow(startAt)
  const {
    data,
    failed,
    revision,
    refresh,
    confirmAlert,
    markInquiryRead,
    replyInquiry,
    renameStore,
    updateKioskVoice,
    updateAssistantConfig,
    updateNotificationSettings,
  } = useDashboard(api, now, { pollMs, onUnauthorized })
  const [route, setRoute] = useState(() => parseRoute(window.location.hash))
  const [previousHash, setPreviousHash] = useState<string | null>(null)
  const [cameraId, setCameraId] = useState<string | null>(null)
  const [toast, setToast] = useState<string | null>(null)
  const screenRef = useRef<HTMLDivElement>(null)
  const toastTimer = useRef<ReturnType<typeof setTimeout>>(undefined)

  const showToast = useCallback((message: string) => {
    setToast(message)
    clearTimeout(toastTimer.current)
    toastTimer.current = setTimeout(() => setToast(null), TOAST_MS)
  }, [])

  useNotifier(data, showToast)

  useEffect(() => {
    const onHashChange = (event: HashChangeEvent) => {
      setPreviousHash(new URL(event.oldURL).hash || '#home')
      setRoute(parseRoute(window.location.hash))
    }
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [])

  useEffect(() => {
    screenRef.current?.scrollTo(0, 0)
  }, [route])

  if (!data) {
    return (
      <main className="device">
        <div className="status-screen">
          {failed ? (
            <>
              <p>Unable to reach the server.</p>
              <button type="button" className="wide-action" onClick={() => void refresh()}>
                Try Again
              </button>
            </>
          ) : (
            <p>Loading...</p>
          )}
        </div>
      </main>
    )
  }

  const { store, integration, cameras, alerts, clips, inquiries, notificationSettings } = data
  const layout = layouts[route.page]
  const hasPendingAlerts = alerts.some(needsAlertReview)
  const notice = failed
    ? 'Server unavailable. Showing the latest saved data.'
    : getIntegrationNotice(integration, now)

  const resolveAlert = async (id: string, resolution: Resolution) => {
    if (await confirmAlert(id, resolution)) showToast(resolutionMessages[resolution])
    else showToast('Could not save the update. Please try again.')
  }

  const sendReply = async (id: string, body: string) => {
    const sent = await replyInquiry(id, body)
    showToast(sent ? 'Reply sent' : 'Could not send the reply. Please try again.')
    return sent
  }

  const changeSetting = async (key: keyof NotificationSettings, enabled: boolean) => {
    if (key === 'push' && enabled && !(await requestPushPermission())) {
      showToast('Allow notifications in your browser to receive alerts.')
      return
    }
    const saved = await updateNotificationSettings({ ...notificationSettings, [key]: enabled })
    if (!saved) showToast('Settings could not be saved.')
  }

  return (
    <main className={`device ${layout.className}`.trim()}>
      <StatusBar now={now} />
      {layout.topBar && <TopBar title={layout.title} hasPendingAlerts={hasPendingAlerts} />}
      {layout.back && <BackBar title={route.page === 'alertDetail' && alerts.some((alert) => alert.id === route.alertId && isNormalUsage(alert)) ? 'Visit Record' : layout.back.title} href={previousHash ?? layout.back.fallback} />}
      <div className="scroll" ref={screenRef}>
        {notice && (
          <p className="connection-banner" role="status">
            {notice}
          </p>
        )}
        {route.page === 'home' && (
          <HomePage
            store={store}
            integration={integration}
            cameras={cameras}
            alerts={alerts}
            inquiries={inquiries}
            now={now}
          />
        )}
        {route.page === 'cctv' && (
          <CctvPage
            cameras={cameras}
            clips={getTodayClips(clips, alerts, now)}
            cameraId={cameraId}
            onSelectCamera={setCameraId}
            loadMediaUrl={api.getMediaUrl}
          />
        )}
        {route.page === 'alerts' && <AlertsPage alerts={alerts} cameras={cameras} now={now} />}
        {route.page === 'alertDetail' && (
          <AlertDetailPage
            key={route.alertId}
            alertId={route.alertId}
            alerts={alerts}
            clips={clips}
            cameras={cameras}
            now={now}
            revision={revision}
            loadAlert={api.getAlert}
            loadMediaUrl={api.getMediaUrl}
            onResolve={(id, resolution) => void resolveAlert(id, resolution)}
          />
        )}
        {route.page === 'inquiries' && (
          <InquiriesPage
            inquiries={inquiries}
            now={now}
            onRead={(id) => void markInquiryRead(id)}
            onReply={sendReply}
          />
        )}
        {route.page === 'report' && (
          <ReportPage loadAlerts={api.getAlerts} cameras={cameras} revision={revision} now={now} />
        )}
        {route.page === 'settings' && (
          <SettingsPage
            store={store}
            integration={integration}
            cameras={cameras}
            onRename={renameStore}
            onVoiceChange={updateKioskVoice}
            onAssistantChange={updateAssistantConfig}
            onLogout={onLogout}
          />
        )}
        {route.page === 'notificationSettings' && (
          <NotificationSettingsPage
            settings={notificationSettings}
            onChange={(key, enabled) => void changeSetting(key, enabled)}
          />
        )}
        {route.page === 'notices' && <NoticesPage loadNotices={api.getNotices} />}
      </div>
      {layout.nav && <BottomNav active={route.page} hasPendingAlerts={hasPendingAlerts} />}
      <div className="home-indicator" aria-hidden />
      <div className={toast ? 'toast show' : 'toast'} role="status" aria-live="polite">
        {toast}
      </div>
    </main>
  )
}
