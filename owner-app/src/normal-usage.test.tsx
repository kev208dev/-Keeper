import { render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { filterAlerts, getAlertStatus, getHomeStats, getNewNotifications, getReportStats, isNormalUsage } from './domain/rules'
import type { AlertItem } from './domain/types'
import AlertDetailPage from './pages/AlertDetailPage'

const now = new Date('2026-11-05T17:00:00+09:00')
const paid: AlertItem = {
  id: 'paid', kind: 'behavior', category: 'payment_confirmed',
  title: 'Kiosk Payment Linked', label: 'Payment Verified', tone: 'green',
  occurredAt: now.toISOString(), cameraId: 'camera', confirmed: false, resolution: null,
  confidence: 1, reason: '단일 추적 대상과 결제 연결', personId: 'Human 1',
  paymentStatus: 'paid', paymentEventId: 'demo-pay',
}
const exit: AlertItem = { ...paid, id: 'exit', category: 'entrance_exit', exitStatus: 'paid_exit', title: 'Exited After Payment' }
const damage: AlertItem = { ...paid, id: 'damage', kind: 'product', product: null, target: 'property', title: 'Possible Property Damage' }
const unpaid: AlertItem = { ...exit, id: 'unpaid', paymentStatus: 'unknown', exitStatus: 'payment_check_required' }

test('결제 및 정상 퇴장 기록은 조치 대상이 아니며 별도 내역에 남는다', () => {
  const records = [paid, exit, damage, unpaid]
  expect(getAlertStatus(paid)).toEqual({ label: 'Payment Verified', done: true })
  expect(getAlertStatus(exit)).toEqual({ label: 'Normal Visit Complete', done: true })
  expect(filterAlerts(records, 'pending')).toEqual([damage, unpaid])
  expect(filterAlerts(records, 'all')).toEqual([damage, unpaid])
  expect(filterAlerts(records, 'activity')).toEqual([paid, exit])
  expect(getHomeStats(records, [], now).unconfirmedAlerts).toBe(2)
  expect(getReportStats(records, { start: '2026-11-05', end: '2026-11-05' })).toEqual({ detected: 2, resolved: 0, unconfirmed: 2 })
})

test('결제한 손님이라도 별도 파손 알림은 유지한다', () => {
  expect(isNormalUsage(damage)).toBe(false)
  expect(getAlertStatus(damage).done).toBe(false)
  expect(isNormalUsage({ ...paid, category: 'person_lying' })).toBe(false)
})

test('정상 이용 기록은 새 알림이나 소리의 원인이 되지 않는다', () => {
  const previous = { alerts: [], inquiries: [], cameras: [], notificationSettings: { alert: true, door: true, inquiry: true, camera: true, push: true, sound: true } }
  expect(getNewNotifications(previous, { ...previous, alerts: [paid, exit] })).toEqual([])
  expect(getNewNotifications(previous, { ...previous, alerts: [paid, damage] })).toEqual(['Possible Property Damage'])
})

test('정상 기록 상세에는 확인 필요와 수동 처리 버튼이 없다', () => {
  render(<AlertDetailPage alertId={exit.id} alerts={[exit]} clips={[]} cameras={[]} now={now}
    revision={0} loadAlert={vi.fn()} onResolve={vi.fn()} />)
  expect(screen.getAllByText('Normal Visit Complete').length).toBeGreaterThan(0)
  expect(screen.queryByText('To Review')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Normal Activity' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Reviewed' })).not.toBeInTheDocument()
})
