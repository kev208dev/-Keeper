import { useState } from 'react'
import CameraPreview from '../components/CameraPreview'
import { AlertFeedEntry, SectionHead, Sheet } from '../components/common'
import { Chevron, Icon } from '../components/icons'
import {
  getConnectedCount,
  getHomeCaption,
  getHomeStats,
  getIntegrationBadge,
  getRecentAlerts,
  isNormalUsage,
} from '../domain/rules'
import { formatKstDate } from '../domain/time'
import type { AlertItem, Camera, Inquiry, Integration, Store } from '../domain/types'

type Props = {
  store: Store
  integration: Integration
  cameras: Camera[]
  alerts: AlertItem[]
  inquiries: Inquiry[]
  now: Date
}

export default function HomePage({ store, integration, cameras, alerts, inquiries, now }: Props) {
  const [showStore, setShowStore] = useState(false)
  const stats = getHomeStats(alerts, inquiries, now)
  const badge = getIntegrationBadge(integration)
  const connected = getConnectedCount(cameras)
  const recent = getRecentAlerts(alerts)
  const usage = alerts.filter(isNormalUsage).sort((a, b) => Date.parse(b.occurredAt) - Date.parse(a.occurredAt))
  const [firstCamera] = cameras

  return (
    <>
      <div className="today-head">
        <div>
          <div className="today-label">{formatKstDate(now)} · Store Overview</div>
          <div className="today-store">
            {store.name}
            <button type="button" className="today-store__more" aria-label="Select Store" onClick={() => setShowStore(true)}>
              <Chevron size={20} />
            </button>
          </div>
        </div>
        <div className={`today-state today-state--${badge.tone}`}>
          <i />
          {badge.label}
        </div>
      </div>

      <a className="home-main" href="#alerts">
        <div className="eyebrow">Alerts to Review</div>
        <strong className="num">
          <span>{stats.unconfirmedAlerts}</span>
        </strong>
        <div className="mini">{getHomeCaption(cameras, alerts, now)}</div>
        <span className="home-main-visual">
          <Icon name="bell" />
        </span>
        <div className="main-cta">
          Review Alerts <Chevron size={17} />
        </div>
      </a>

      <SectionHead title="Quick Menu" />
      <div className="primary-actions">
        <a className="feature blue" href="#cctv">
          <span className="feature-symbol">
            <Icon name="video" size={22} />
          </span>
          <span>
            <div className="feature-name">Live CCTV</div>
            <div className="feature-sub">{connected} connected cameras</div>
          </span>
        </a>
        <a className="feature mint" href="#inquiries">
          <span className="feature-symbol">
            <Icon name="chatProcessing" size={22} />
          </span>
          <span>
            <div className="feature-name">Customer Inquiries</div>
            <div className="feature-sub">{inquiries.length} inquiries received</div>
          </span>
        </a>
      </div>

      <SectionHead title="Today's Activity" link={{ label: 'Reports', href: '#report' }} />
      <div className="mini-stats">
        {[
          { label: 'Detected Events', value: stats.detected, unit: stats.detected === 1 ? 'event' : 'events' },
          { label: 'To Review', value: stats.unconfirmedAlerts, unit: stats.unconfirmedAlerts === 1 ? 'event' : 'events' },
          { label: 'Connection Status', value: connected, unit: 'cameras' },
        ].map((item) => (
          <div className="mini-stat" key={item.label}>
            <div className="stat-lab">{item.label}</div>
            <div className="stat-val">
              <span className="metric-number">{item.value}</span>
              <span className="metric-unit">{item.unit}</span>
            </div>
          </div>
        ))}
      </div>

      <SectionHead title="Recent Detections" link={{ label: 'View All', href: '#alerts' }} />
      <div className="feed">
        {recent.length === 0 ? (
          <p className="feed-empty">No activity recorded yet.</p>
        ) : (
          recent.map((alert) => <AlertFeedEntry key={alert.id} alert={alert} cameras={cameras} now={now} />)
        )}
      </div>

      {usage.length > 0 && <>
        <SectionHead title="Normal Visits" />
        <p className="page-x subline">Verified payments and normal exits are logged automatically.</p>
        <div className="feed">
          {usage.slice(0, 5).map((record) => <AlertFeedEntry key={record.id} alert={record} cameras={cameras} now={now} />)}
        </div>
      </>}
      <SectionHead title="Store Cameras" link={{ label: 'View All', href: '#cctv' }} />
      <div className="page-x">
        {firstCamera ? (
          <a aria-label="Open Camera View" href="#cctv">
            <CameraPreview
              title={firstCamera.location}
              caption={firstCamera.name}
              connected={firstCamera.status === 'connected'}
            />
          </a>
        ) : (
          <p className="feed-empty feed-empty--card">No cameras registered.</p>
        )}
      </div>

      {showStore && (
        <Sheet
          title="Select Store"
          description={`One store is connected: ${store.name}.`}
          onClose={() => setShowStore(false)}
        />
      )}
    </>
  )
}
