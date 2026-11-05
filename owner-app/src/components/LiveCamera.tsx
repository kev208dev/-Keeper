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
        if (!response.ok) throw new Error('입력 대기')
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
      <canvas ref={canvas} className="scene" style={{ display: 'block', width: '100%', height: '100%', objectFit: 'contain', background: '#000' }} aria-label="실시간 CCTV 영상" />
      <div className="cam-top"><span className="cam-label">{connected ? '● LIVE' : '라이브 입력 대기'}</span></div>
    </div>
    {!fullScreen && <><p className="subline">{connected ? '실시간 분석 중 · 감지 시 사건 영상이 자동 저장됩니다.' : '이 카메라의 실시간 입력을 기다리고 있습니다.'}</p>
    <button type="button" className="wide-action" disabled={!connected} onClick={() => { window.location.search = new URLSearchParams({ live: cameraId }).toString() }}>실시간 영상 전체화면</button></>}
  </div>
}
