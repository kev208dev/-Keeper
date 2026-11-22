import type { NotificationSettings } from '../domain/types'

const rows: { key: keyof NotificationSettings; name: string; desc: string }[] = [
  { key: 'push', name: 'Push Notifications', desc: 'Receive browser alerts about important store events.' },
  { key: 'alert', name: 'Unusual Activity Detection', desc: 'When AI detects activity that needs review' },
  { key: 'door', name: 'Freezer Door Open', desc: 'When a door stays open for too long' },
  { key: 'inquiry', name: 'Customer Inquiries', desc: 'When a customer sends a new inquiry' },
  { key: 'camera', name: 'Camera Status', desc: 'When a camera disconnects or reconnects' },
  { key: 'sound', name: 'Notification Sound', desc: 'Play a sound when an alert arrives.' },
]

type Props = {
  settings: NotificationSettings
  onChange: (key: keyof NotificationSettings, enabled: boolean) => void
}

export default function NotificationSettingsPage({ settings, onChange }: Props) {
  return (
    <>
      <div className="simple-intro simple-intro--tight">
        <p>Choose the notifications you need.</p>
      </div>
      <div className="flat-list flat-group">
        {rows.map((row) => (
          <div className="flat-row" key={row.key}>
            <div className="left">
              <div className="name">{row.name}</div>
              <div className="desc">{row.desc}</div>
            </div>
            <button
              type="button"
              role="switch"
              className="switch"
              aria-checked={settings[row.key]}
              aria-label={row.name}
              onClick={() => onChange(row.key, !settings[row.key])}
            />
          </div>
        ))}
      </div>
      <div className="context-note">
        Settings are saved to your store account. In-app, sound, and browser alerts work while the app is open.
        Mobile push alerts while the app is closed are not yet supported.
      </div>
    </>
  )
}
