import { useState } from 'react'
import CameraPreview from '../components/CameraPreview'
import LiveCamera from '../components/LiveCamera'
import { SectionHead, Sheet, alertIcons } from '../components/common'
import { Chevron, Icon } from '../components/icons'
import { getActiveCamera, getCameraCaption, getCameraLabel, getConnectedCount } from '../domain/rules'
import type { Camera, ClipView } from '../domain/types'
import { alertHash } from '../tabs'

type Props = {
  cameras: Camera[]
  clips: ClipView[]
  cameraId: string | null
  onSelectCamera: (id: string) => void
  loadMediaUrl?: (id: string) => Promise<string>
}

export default function CctvPage({ cameras, clips, cameraId, onSelectCamera, loadMediaUrl }: Props) {
  const [showInfo, setShowInfo] = useState(false)
  const active = getActiveCamera(cameras, cameraId)

  return (
    <>
      <div className="page-intro">
        <h1 className="page-heading">Camera</h1>
        <p className="subline subline--flat">{getCameraCaption(cameras)}</p>
      </div>

      {active ? (
        <>
          <div className="page-x">
            <LiveCamera cameraId={active.id} />
            {active.status !== 'connected' && <span className="tag orange">Disconnected</span>}
            {active.mediaId && <details><summary>Saved Recording</summary>
            <CameraPreview
              title={active.location}
              caption={active.name}
              connected={active.status === 'connected'}
              mediaId={active.mediaId}
              loadMediaUrl={loadMediaUrl}
            />
            </details>}
          </div>
          <p className="subline page-x cam-hint">Select a camera to switch views.</p>
          <div className="cam-tabs">
            {cameras.map((camera) => (
              <button
                type="button"
                key={camera.id}
                className={camera.id === active.id ? 'cam-tab selected' : 'cam-tab'}
                aria-pressed={camera.id === active.id}
                onClick={() => onSelectCamera(camera.id)}
              >
                <strong>{camera.location}</strong>
                <span>{camera.name}</span>
              </button>
            ))}
          </div>

          <SectionHead title="Camera Status" />
          <div className="feed">
            {cameras.map((camera) => {
              const connected = camera.status === 'connected'
              return (
                <div className="feed-entry" key={camera.id}>
                  <span className="link-icon blue">
                    <Icon name="cctv" size={21} />
                  </span>
                  <span className="item-grow">
                    <div className="feed-title">{camera.location}</div>
                    <div className="feed-description">
                      {camera.name} · {connected ? 'Connection Healthy' : 'Disconnected'}
                    </div>
                  </span>
                  <span className={connected ? 'tag green' : 'tag orange'}>{connected ? 'Normal' : 'Offline'}</span>
                </div>
              )
            })}
          </div>
        </>
      ) : (
        <p className="feed-empty feed-empty--card page-gutter">Connected cameras appear here.</p>
      )}

      <SectionHead title="Today's Event Clips" />
      <div className="feed">
        {clips.length === 0 ? (
          <p className="feed-empty">No event clips today.</p>
        ) : (
          clips.map((clip) => (
            <a className="feed-entry" key={clip.id} href={alertHash(clip.alertId)}>
              <span className="link-icon orange">
                <Icon name={alertIcons[clip.kind]} size={20} />
              </span>
              <span className="item-grow">
                <div className="feed-title">{clip.title}</div>
                <div className="feed-description">
                  {getCameraLabel(cameras, clip.cameraId)} · {clip.time} · {clip.duration}
                </div>
              </span>
              <Chevron />
            </a>
          ))
        )}
      </div>

      <button type="button" className="wide-action" onClick={() => setShowInfo(true)}>
        View Camera Setup
      </button>
      <p className="bottom-note">LIVE shows the current feed. Event clips include footage from before and after detection.</p>

      {showInfo && (
        <Sheet
          title="Camera Connections"
          description={`${getConnectedCount(cameras)} of ${cameras.length} cameras connected. Use the store device to add or rename cameras.`}
          onClose={() => setShowInfo(false)}
        />
      )}
    </>
  )
}
