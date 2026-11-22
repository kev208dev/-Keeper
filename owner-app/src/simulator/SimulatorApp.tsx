import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ApiError, createHttpApi } from '../api/httpApi'
import { clearToken, readToken, saveToken } from '../api/session'
import { formatKstTime, kstDayStart } from '../domain/time'
import type { Camera } from '../domain/types'
import LoginPage from '../pages/LoginPage'
import { createDeviceApi, forgetDeviceKey, loadDeviceKey, type WaitingReply } from './deviceApi'
import {
  buildScenario,
  cameraEvent,
  clipEvent,
  damageEvent,
  doorClosedEvent,
  doorOpenEvent,
  inquiryEvent,
  movementEvent,
  newEventId,
  SIM_CAMERAS,
  type DeviceEvent,
  type Step,
} from './events'

const API_BASE_URL = import.meta.env.VITE_API_URL ?? ''
const REPLY_POLL_MS = 5_000
const STEP_MS = 2_000
const MAX_LOG = 100

type LogEntry = {
  id: number
  time: string
  message: string
  result: string
  failed: boolean
}

function occurredNow(): string {
  return new Date().toISOString()
}

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function SimulatorPage({
  token,
  stepMs,
  onUnauthorized,
}: {
  token: string
  stepMs: number
  onUnauthorized: () => void
}) {
  const owner = useMemo(() => createHttpApi(API_BASE_URL, token), [token])
  const [deviceKey, setDeviceKey] = useState<string | null>(null)
  const device = useMemo(() => (deviceKey ? createDeviceApi(API_BASE_URL, deviceKey) : null), [deviceKey])
  const [storeName, setStoreName] = useState<string | null>(null)
  const [cameras, setCameras] = useState<Camera[]>([])
  const [problem, setProblem] = useState<string | null>(null)
  const [log, setLog] = useState<LogEntry[]>([])
  const [replies, setReplies] = useState<WaitingReply[]>([])
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null)
  const [sending, setSending] = useState(false)
  const [movementId, setMovementId] = useState<string | null>(null)
  const [doorId, setDoorId] = useState<string | null>(null)
  const [intervalMs, setIntervalMs] = useState(stepMs)
  const [manualSteps, setManualSteps] = useState<Step[] | null>(null)
  const [manualIndex, setManualIndex] = useState(0)
  const [uploadCamera, setUploadCamera] = useState(SIM_CAMERAS[0].id)
  const logCount = useRef(0)
  const stopped = useRef(false)
  const acknowledged = useRef(new Set<string>())

  const addLog = useCallback((message: string, result: string, failed = false) => {
    logCount.current += 1
    const entry = { id: logCount.current, time: formatKstTime(new Date()), message, result, failed }
    setLog((current) => [entry, ...current].slice(0, MAX_LOG))
  }, [])

  const handleOwnerFailure = useCallback(
    (failure: unknown) => {
      if (failure instanceof ApiError && failure.status === 401) onUnauthorized()
      else if (failure instanceof ApiError && failure.status === 429) {
        setProblem('Too many device keys created. Try again shortly.')
      } else setProblem('Unable to reach the server.')
    },
    [onUnauthorized],
  )

  // 서버 DB가 바뀌면 저장해 둔 키가 무효가 되므로 새로 발급받는다
  const handleDeviceFailure = useCallback((failure: unknown) => {
    if (failure instanceof ApiError && failure.status === 401) {
      forgetDeviceKey()
      setDeviceKey(null)
    } else setProblem('Unable to reach the server.')
  }, [])

  const refresh = useCallback(async () => {
    try {
      const dashboard = await owner.getDashboard(kstDayStart(new Date()))
      setStoreName(dashboard.store.name)
      setCameras(dashboard.cameras)
    } catch (failure) {
      handleOwnerFailure(failure)
    }
  }, [owner, handleOwnerFailure])

  useEffect(() => {
    if (deviceKey) return
    let active = true
    loadDeviceKey(API_BASE_URL, token)
      .then((key) => {
        if (active) setDeviceKey(key)
      })
      .catch((failure) => {
        if (active) handleOwnerFailure(failure)
      })
    return () => {
      active = false
    }
  }, [deviceKey, token, handleOwnerFailure])

  useEffect(() => {
    if (!device) return
    const listen = async () => {
      try {
        const received = await device.receiveReplies()
        setProblem(null)
        setReplies((current) => {
          const added = received.filter((reply) => !current.some((known) => known.id === reply.id))
          return [...added.reverse(), ...current]
        })
      } catch (failure) {
        handleDeviceFailure(failure)
      }
    }
    void listen()
    void refresh()
    const timer = setInterval(listen, REPLY_POLL_MS)
    return () => clearInterval(timer)
  }, [device, refresh, handleDeviceFailure])

  // 이 effect는 답변이 React 화면에 반영된 다음 실행되므로 표시 전 ACK를 방지한다.
  useEffect(() => {
    if (!device) return
    for (const reply of replies) {
      if (acknowledged.current.has(reply.id)) continue
      acknowledged.current.add(reply.id)
      device.acknowledgeReply(reply.id).catch((failure) => {
        acknowledged.current.delete(reply.id)
        handleDeviceFailure(failure)
      })
    }
  }, [device, replies, handleDeviceFailure])

  useEffect(
    () => () => {
      stopped.current = true
    },
    [],
  )

  const deliver = async (message: string, event: DeviceEvent): Promise<boolean> => {
    try {
      const status = await device!.send(event)
      addLog(message, status === 'accepted' ? 'Applied' : 'Duplicate ignored')
      return true
    } catch (failure) {
      addLog(message, 'Failed', true)
      handleDeviceFailure(failure)
      return false
    }
  }

  const sendOne = async (message: string, event: DeviceEvent, onSent?: () => void) => {
    setSending(true)
    if (await deliver(message, event)) onSent?.()
    await refresh()
    setSending(false)
  }

  const runScenario = async () => {
    const steps = buildScenario()
    stopped.current = false
    setProgress({ done: 0, total: steps.length })
    for (const [index, step] of steps.entries()) {
      if (index > 0) await wait(intervalMs)
      if (stopped.current || !(await deliver(step.message, step.build(occurredNow())))) break
      setProgress({ done: index + 1, total: steps.length })
      await refresh()
    }
    setProgress(null)
    addLog(stopped.current ? 'Stop Scenario' : 'Scenario Complete', '')
  }

  const prepareManual = () => {
    setManualSteps(buildScenario())
    setManualIndex(0)
  }

  const sendNextManual = async () => {
    const step = manualSteps?.[manualIndex]
    if (!step) return
    setSending(true)
    if (await deliver(step.message, step.build(occurredNow()))) {
      setManualIndex((current) => current + 1)
      await refresh()
    }
    setSending(false)
  }

  const uploadRecording = async (file: File | undefined) => {
    if (!file) return
    setSending(true)
    try {
      await owner.uploadRecording(uploadCamera, file)
      addLog(`${file.name} registered`, 'Applied')
      await refresh()
    } catch (failure) {
      addLog(`Register ${file.name}`, 'Failed', true)
      handleOwnerFailure(failure)
    } finally {
      setSending(false)
    }
  }

  if (storeName === null) {
    return (
      <div className="status-screen sim-loading">
        {problem ? <p role="alert">{problem}</p> : <p>Loading...</p>}
      </div>
    )
  }

  const running = progress !== null
  const ready = device !== null && !running && !sending

  const sendMovement = () => {
    const id = newEventId('movement')
    void sendOne('Item movement with unverified payment', movementEvent(id, occurredNow()), () => setMovementId(id))
  }

  const sendClip = () => {
    void sendOne('Create Item Movement Clip', clipEvent(newEventId('clip'), movementId!, occurredNow()), () =>
      setMovementId(null),
    )
  }

  const sendDoorOpen = () => {
    const id = newEventId('door')
    void sendOne('Fridge door left open', doorOpenEvent(id, occurredNow()), () => setDoorId(id))
  }

  const sendDoorClosed = () => {
    void sendOne('Fridge door closed', doorClosedEvent(newEventId('door-closed'), doorId!, occurredNow()), () =>
      setDoorId(null),
    )
  }

  return (
    <div className="sim">
      <header className="sim-head">
        <div>
          <span className="logo"><img src="/brand/wordmark.svg?v=keeper-blue" alt="#Keeper" /></span>
          <h1>Simulator</h1>
          <p className="subline subline--flat">
            <strong className="sim-store">{storeName}</strong> receives events through the same API as the store device.
          </p>
        </div>
        <a className="btn sim-open" href="./" target="_blank" rel="noreferrer">
          Open Owner App
        </a>
      </header>

      {problem && (
        <p className="connection-banner sim-banner" role="alert">
          {problem}
        </p>
      )}

      <div className="sim-columns">
        <div className="sim-column">
          <section className="card sim-card" aria-label="Full Scenario">
            <h2>Full Scenario</h2>
            <p className="subline subline--flat">
              Send camera status, unusual activity, and customer inquiries in sequence.
            </p>
            <label className="sim-field">
              Event Interval (seconds)
              <input
                type="number"
                min="0"
                step="0.5"
                value={intervalMs / 1000}
                onChange={(event) => setIntervalMs(Math.max(0, Number(event.target.value) * 1000))}
                disabled={running}
              />
            </label>
            {running ? (
              <div className="sim-actions">
                <button type="button" className="btn" onClick={() => (stopped.current = true)}>
                  Pause
                </button>
                <button type="button" className="btn" onClick={() => (stopped.current = true)}>
                  Stop ({progress.done}/{progress.total})
                </button>
              </div>
            ) : (
              <button type="button" className="btn primary full" disabled={!ready} onClick={runScenario}>
                Run Scenario
              </button>
            )}
            <div className="sim-manual">
              {manualSteps === null ? (
                <button type="button" className="btn" disabled={!ready} onClick={prepareManual}>
                  Prepare Manual Scenario
                </button>
              ) : (
                <>
                  <span>{manualIndex} / {manualSteps.length} steps</span>
                  <div className="sim-actions">
                    <button
                      type="button"
                      className="btn primary"
                      disabled={!ready || manualIndex >= manualSteps.length}
                      onClick={() => void sendNextManual()}
                    >
                      Next Step
                    </button>
                    <button type="button" className="btn" disabled={!ready} onClick={prepareManual}>
                      Start Over
                    </button>
                  </div>
                </>
              )}
            </div>
          </section>

          <section className="card sim-card" aria-label="Send Individual Events">
            <h2>Send Individual Events</h2>
            <div className="sim-actions">
              <button type="button" className="btn" disabled={!ready} onClick={sendMovement}>
                Detect Item Movement
              </button>
              <button type="button" className="btn" disabled={!ready || !movementId} onClick={sendClip}>
                Create Event Clip
              </button>
              <button type="button" className="btn" disabled={!ready} onClick={sendDoorOpen}>
                Fridge Door Open
              </button>
              <button type="button" className="btn" disabled={!ready || !doorId} onClick={sendDoorClosed}>
                Fridge door closed
              </button>
              <button
                type="button"
                className="btn"
                disabled={!ready}
                onClick={() => sendOne('Possible Product Damage', damageEvent(newEventId('damage'), occurredNow()))}
              >
                Possible Product Damage
              </button>
              <button
                type="button"
                className="btn"
                disabled={!ready}
                onClick={() =>
                  sendOne(
                    'Customer Inquiry (Forwarded to Owner)',
                    inquiryEvent(newEventId('inquiry'), 'forwarded', occurredNow()),
                  )
                }
              >
                Inquiry (Forwarded to Owner)
              </button>
              <button
                type="button"
                className="btn"
                disabled={!ready}
                onClick={() =>
                  sendOne('Customer Inquiry (Resolved by AI)', inquiryEvent(newEventId('inquiry'), 'ai_resolved', occurredNow()))
                }
              >
                Inquiry (AI Resolved)
              </button>
            </div>
          </section>

          <section className="card sim-card" aria-label="Camera">
            <h2>Camera</h2>
            <div className="sim-upload">
              <label className="sim-field">
                Video Camera
                <select value={uploadCamera} onChange={(event) => setUploadCamera(event.target.value)}>
                  {SIM_CAMERAS.map((camera) => <option key={camera.id} value={camera.id}>{camera.name}</option>)}
                </select>
              </label>
              <label className="sim-field">
                CCTV Video File
                <input
                  type="file"
                  accept="video/mp4,video/quicktime,video/webm,.m4v"
                  disabled={!ready}
                  onChange={(event) => void uploadRecording(event.target.files?.[0])}
                />
              </label>
            </div>
            <ul className="sim-list">
              {SIM_CAMERAS.map((camera) => {
                const connected = cameras.some((item) => item.id === camera.id && item.status === 'connected')
                const next = connected ? 'disconnected' : 'connected'
                const action = connected ? 'Disconnect' : 'Connect'
                return (
                  <li key={camera.id} className="sim-camera">
                    <div className="item-grow">
                      <strong>{camera.name}</strong>
                      <span className="sim-note">{camera.location}</span>
                    </div>
                    <span className={`tag ${connected ? 'green' : 'neutral'}`}>{connected ? 'Connected' : 'Offline'}</span>
                    <button
                      type="button"
                      className="btn sim-small"
                      aria-label={`${camera.name} ${action}`}
                      disabled={!ready}
                      onClick={() =>
                        sendOne(
                          `${camera.name} ${connected ? 'Disconnected' : 'Connect'}`,
                          cameraEvent(newEventId(`${camera.id}-${next}`), camera.id, next, occurredNow()),
                        )
                      }
                    >
                      {action}
                    </button>
                  </li>
                )
              })}
            </ul>
          </section>
        </div>

        <div className="sim-column">
          <section className="card sim-card" aria-label="Kiosk Replies">
            <h2>Kiosk Replies</h2>
            {replies.length === 0 ? (
              <p className="subline subline--flat">Replies sent from the Owner App appear here.</p>
            ) : (
              <ul className="sim-list">
                {replies.map((reply) => (
                  <li key={reply.id}>
                    {reply.body}
                    <span className="sim-note">{formatKstTime(reply.sentAt)} delivered</span>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="card sim-card" aria-label="Event History">
            <h2>Event History</h2>
            {log.length === 0 ? (
              <p className="subline subline--flat">No events sent yet.</p>
            ) : (
              <ol className="sim-list sim-log">
                {log.map((entry) => (
                  <li key={entry.id}>
                    <span className="sim-note">{entry.time}</span>
                    {entry.message}
                    {entry.result && (
                      <span className={entry.failed ? 'sim-result sim-result--failed' : 'sim-result'}>
                        {entry.result}
                      </span>
                    )}
                  </li>
                ))}
              </ol>
            )}
          </section>
        </div>
      </div>
    </div>
  )
}

export default function SimulatorApp({ stepMs = STEP_MS }: { stepMs?: number }) {
  const [token, setToken] = useState(readToken)

  const signOut = useCallback(() => {
    clearToken()
    setToken(null)
  }, [])

  const signIn = (next: string) => {
    saveToken(next)
    setToken(next)
  }

  if (!token) {
    return <LoginPage baseUrl={API_BASE_URL} onLogin={signIn} onSignup={() => window.location.assign('./')} />
  }
  return <SimulatorPage token={token} stepMs={stepMs} onUnauthorized={signOut} />
}
