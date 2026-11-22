import { useEffect, useRef, useState } from 'react'
import { readToken } from '../api/session'

export default function LiveCamera({ cameraId, fullScreen = false }: { cameraId: string; fullScreen?: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const [connected, setConnected] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    setConnected(false)
    const next = async () => {
      try {
        const response = await fetch(`${import.meta.env.VITE_API_URL ?? ''}/api/cameras/${encodeURIComponent(cameraId)}/live-frame`, {
          headers: { Authorization: `Bearer ${readToken() ?? ''}` }, signal: controller.signal,
        })
        if (!response.ok) throw new Error('Waiting for input')
        const bitmap = await createImageBitmap(await response.blob())
        const element = canvas.current
        if (element && !controller.signal.aborted) {
          element.width = bitmap.width
          element.height = bitmap.height
          element.getContext('2d')?.drawImage(bitmap, 0, 0)
          setConnected(true)
        }
        bitmap.close()
      } catch { if (!controller.signal.aborted) setConnected(false) }
      if (!controller.signal.aborted) timer = setTimeout(next, 66)
    }
    void next()
    return () => { controller.abort(); clearTimeout(timer) }
  }, [cameraId])
  return <div style={fullScreen ? { position: 'fixed', inset: 0, background: '#000', zIndex: 1000 } : undefined}>
    <div className="preview" style={{ height: fullScreen ? '100%' : 'auto', aspectRatio: '16 / 9', borderRadius: fullScreen ? 0 : undefined }}>
      <canvas ref={canvas} className="scene" style={{ display: 'block', width: '100%', height: '100%', objectFit: 'contain', background: '#000' }} aria-label="Live CCTV video" />
      <div className="cam-top"><span className="cam-label">{connected ? '● LIVE' : 'Waiting for live feed'}</span></div>
    </div>
    {!fullScreen && <><p className="subline">{connected ? 'Live analysis is running. Event clips are saved automatically.' : 'Waiting for this camera to send a live feed.'}</p>
    <button type="button" className="wide-action" disabled={!connected} onClick={() => { window.location.search = new URLSearchParams({ live: cameraId }).toString() }}>Full Screen</button></>}
  </div>
}
