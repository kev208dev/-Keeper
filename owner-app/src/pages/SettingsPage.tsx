import { useState, type FormEvent, type ReactNode } from 'react'
import { Sheet } from '../components/common'
import { Chevron, Icon, type IconName } from '../components/icons'
import { getConnectedCount, getIntegrationBadge } from '../domain/rules'
import type { Camera, Integration, KioskVoice, Store, StoreAssistantConfig } from '../domain/types'
import { NOTICES_HASH, NOTIFICATION_SETTINGS_HASH } from '../tabs'

const MAX_STORE_NAME_LENGTH = 100
const KIOSK_VOICES: { value: KioskVoice; label: string }[] = [
  { value: 'F1', label: 'Female 1 (F1)' },
  { value: 'F2', label: 'Female 2 (F2)' },
  { value: 'F3', label: 'Female 3 (F3)' },
  { value: 'F4', label: 'Female 4 (F4)' },
  { value: 'F5', label: 'Female 5 (F5)' },
  { value: 'M1', label: 'Male 1 (M1)' },
  { value: 'M2', label: 'Male 2 (M2)' },
  { value: 'M3', label: 'Male 3 (M3)' },
  { value: 'M4', label: 'Male 4 (M4)' },
  { value: 'M5', label: 'Male 5 (M5)' },
]

const guides = {
  help: {
    title: 'Help Center',
    description:
      'Open an alert from Home to review the detection and record an outcome. Replies sent from Inquiries appear on the store kiosk.',
  },
  privacy: {
    title: 'Privacy and Security',
    description:
      'Store data is visible only to authorized owners. Passwords and device keys are stored securely.',
  },
}

function SettingRow({ icon, name, desc }: { icon: IconName; name: string; desc: string }) {
  return (
    <>
      <span className="link-icon">
        <Icon name={icon} size={19} />
      </span>
      <span className="copy">
        <div className="name">{name}</div>
        <div className="desc">{desc}</div>
      </span>
      <Chevron size={17} />
    </>
  )
}

function SettingButton({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return (
    <button type="button" className="setting setting--wide" onClick={onClick}>
      {children}
    </button>
  )
}

function StoreForm({
  name,
  onRename,
  onClose,
}: {
  name: string
  onRename: (name: string) => Promise<boolean>
  onClose: () => void
}) {
  const [draft, setDraft] = useState(name)
  const [saving, setSaving] = useState(false)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    const next = draft.trim()
    if (!next || saving) return
    setSaving(true)
    if (await onRename(next)) onClose()
    else setSaving(false)
  }

  return (
    <Sheet title="Store Information" description="The store name appears throughout the Owner App." onClose={onClose}>
      <form className="store-form" onSubmit={(event) => void submit(event)}>
        <label htmlFor="store-name">Store Name</label>
        <input
          id="store-name"
          maxLength={MAX_STORE_NAME_LENGTH}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
        />
        <button type="submit" className="btn primary btn--block" disabled={saving || !draft.trim()}>
          Save
        </button>
      </form>
    </Sheet>
  )
}

function VoiceForm({
  voice,
  onSave,
  onClose,
}: {
  voice: KioskVoice
  onSave: (voice: KioskVoice) => Promise<boolean>
  onClose: () => void
}) {
  const [draft, setDraft] = useState(voice)
  const [saving, setSaving] = useState(false)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (saving) return
    setSaving(true)
    if (await onSave(draft)) onClose()
    else setSaving(false)
  }

  return (
    <Sheet
      title="Kiosk Voice"
      description="Connected kiosks switch voices within about five seconds after saving."
      onClose={onClose}
    >
      <form className="store-form" onSubmit={(event) => void submit(event)}>
        <label htmlFor="kiosk-voice">Voice</label>
        <select
          id="kiosk-voice"
          value={draft}
          onChange={(event) => setDraft(event.target.value as KioskVoice)}
        >
          <optgroup label="Female Voices">
            {KIOSK_VOICES.slice(0, 5).map((option) => (
              <option key={option.value} value={option.value}>{option.label}</option>
            ))}
          </optgroup>
          <optgroup label="Male Voices">
            {KIOSK_VOICES.slice(5).map((option) => (
              <option key={option.value} value={option.value}>{option.label}</option>
            ))}
          </optgroup>
        </select>
        <button type="submit" className="btn primary btn--block" disabled={saving}>
          Save
        </button>
      </form>
    </Sheet>
  )
}

const ASSISTANT_FIELDS: { key: Exclude<keyof StoreAssistantConfig, 'faqs'>; label: string; placeholder: string }[] = [
  { key: 'intro', label: 'Store Overview', placeholder: 'Example: An unstaffed convenience store open 24 hours.' },
  { key: 'hours', label: 'Opening Hours', placeholder: 'Example: Daily, 6 AM to midnight' },
  { key: 'location', label: 'Location', placeholder: 'Address and directions' },
  { key: 'paymentGuide', label: 'Payment Instructions', placeholder: 'Accepted payment methods and instructions' },
  { key: 'refundPolicy', label: 'Returns and Exchanges', placeholder: 'Conditions and how to request help' },
  { key: 'accessGuide', label: 'Store Access', placeholder: 'How to enter and exit' },
  { key: 'contact', label: 'Contact', placeholder: 'Phone number or contact instructions' },
]

function AssistantForm({
  config,
  onSave,
  onClose,
}: {
  config: StoreAssistantConfig
  onSave: (config: StoreAssistantConfig) => Promise<boolean>
  onClose: () => void
}) {
  const [draft, setDraft] = useState<StoreAssistantConfig>(() => ({
    ...config,
    faqs: config.faqs.map((faq) => ({ ...faq })),
  }))
  const [saving, setSaving] = useState(false)
  const faqsValid = draft.faqs.every((faq) => faq.question.trim() && faq.answer.trim())

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (saving || !faqsValid) return
    const next = {
      ...draft,
      faqs: draft.faqs.map((faq) => ({ question: faq.question.trim(), answer: faq.answer.trim() })),
    }
    setSaving(true)
    if (await onSave(next)) onClose()
    else setSaving(false)
  }

  return (
    <Sheet
      title="AI Store Assistant"
      description="The assistant answers from saved store information and refers other questions to the owner."
      onClose={onClose}
    >
      <form className="assistant-form" onSubmit={(event) => void submit(event)}>
        {ASSISTANT_FIELDS.map((field) => (
          <label className="assistant-field" key={field.key}>
            <span>{field.label}</span>
            <textarea
              aria-label={field.label}
              maxLength={1000}
              placeholder={field.placeholder}
              value={draft[field.key]}
              onChange={(event) => setDraft((current) => ({ ...current, [field.key]: event.target.value }))}
            />
          </label>
        ))}
        <div className="assistant-faq-head">
          <strong>Frequently Asked Questions</strong>
          <span>{draft.faqs.length}/20</span>
        </div>
        {draft.faqs.map((faq, index) => (
          <fieldset className="assistant-faq" key={index}>
            <legend>FAQ {index + 1}</legend>
            <label>
              <span>FAQ Question</span>
              <input
                aria-label="FAQ Question"
                maxLength={200}
                value={faq.question}
                onChange={(event) => setDraft((current) => ({
                  ...current,
                  faqs: current.faqs.map((item, itemIndex) =>
                    itemIndex === index ? { ...item, question: event.target.value } : item),
                }))}
              />
            </label>
            <label>
              <span>FAQ Answer</span>
              <textarea
                aria-label="FAQ Answer"
                maxLength={1000}
                value={faq.answer}
                onChange={(event) => setDraft((current) => ({
                  ...current,
                  faqs: current.faqs.map((item, itemIndex) =>
                    itemIndex === index ? { ...item, answer: event.target.value } : item),
                }))}
              />
            </label>
            <button
              type="button"
              className="assistant-remove"
              aria-label={`Remove FAQ ${index + 1}`}
              onClick={() => setDraft((current) => ({
                ...current,
                faqs: current.faqs.filter((_, itemIndex) => itemIndex !== index),
              }))}
            >
              Remove
            </button>
          </fieldset>
        ))}
        <button
          type="button"
          className="assistant-add"
          disabled={draft.faqs.length >= 20}
          onClick={() => setDraft((current) => ({
            ...current,
            faqs: [...current.faqs, { question: '', answer: '' }],
          }))}
        >
          Add FAQ
        </button>
        <button type="submit" className="btn primary btn--block" disabled={saving || !faqsValid}>
          Save Assistant Settings
        </button>
      </form>
    </Sheet>
  )
}

type SheetId = 'store' | 'voice' | 'assistant' | 'camera' | keyof typeof guides

type Props = {
  store: Store
  integration: Integration
  cameras: Camera[]
  onRename: (name: string) => Promise<boolean>
  onVoiceChange: (voice: KioskVoice) => Promise<boolean>
  onAssistantChange: (config: StoreAssistantConfig) => Promise<boolean>
  onLogout?: () => void
}

export default function SettingsPage({ store, integration, cameras, onRename, onVoiceChange, onAssistantChange, onLogout }: Props) {
  const [sheet, setSheet] = useState<SheetId | null>(null)
  const badge = getIntegrationBadge(integration)
  const connected = getConnectedCount(cameras)
  const closeSheet = () => setSheet(null)

  return (
    <>
      <div className="page-intro">
        <h1 className="page-heading">Settings</h1>
      </div>
      <div className="store-summary">
        <span className="store-icon">
          <Icon name="store" />
        </span>
        <span className="item-grow">
          <div className="store-summary__name">{store.name}</div>
          <div className="row-desc">{connected > 0 ? `${connected} cameras connected` : 'No Cameras Connected'}</div>
        </span>
        <span className={badge.tone === 'green' ? 'tag green' : 'tag orange'}>{badge.label}</span>
      </div>

      <div className="group-title">Store Management</div>
      <div className="settings-list">
        <SettingButton onClick={() => setSheet('store')}>
          <SettingRow icon="store" name="Store Information" desc="Store Name and Details" />
        </SettingButton>
        <SettingButton onClick={() => setSheet('camera')}>
          <SettingRow icon="video" name="Camera Connections" desc={`${connected} connected`} />
        </SettingButton>
        <SettingButton onClick={() => setSheet('voice')}>
          <SettingRow icon="information" name="Kiosk Voice" desc={`${store.voice} · 5 female and 5 male voices`} />
        </SettingButton>
        <SettingButton onClick={() => setSheet('assistant')}>
          <SettingRow icon="information" name="AI Store Assistant" desc={`Store guidance · ${store.assistant.faqs.length} FAQs`} />
        </SettingButton>
      </div>

      <div className="group-title">Alerts and Updates</div>
      <div className="settings-list">
        <a className="setting setting--wide" href={NOTIFICATION_SETTINGS_HASH}>
          <SettingRow icon="cctv" name="Alert Settings" desc="Event, Inquiry, and Camera Alerts" />
        </a>
        <a className="setting setting--wide" href={NOTICES_HASH}>
          <SettingRow icon="information" name="Announcements" desc="Service Updates" />
        </a>
      </div>

      <div className="group-title">Help</div>
      <div className="settings-list">
        <SettingButton onClick={() => setSheet('help')}>
          <SettingRow icon="information" name={guides.help.title} desc="Using the App" />
        </SettingButton>
        <SettingButton onClick={() => setSheet('privacy')}>
          <SettingRow icon="alert" name={guides.privacy.title} desc="How We Protect Store Data" />
        </SettingButton>
      </div>

      {onLogout && (
        <button type="button" className="wide-action wide-action--quiet" onClick={onLogout}>
          Sign Out
        </button>
      )}

      {sheet === 'store' && <StoreForm name={store.name} onRename={onRename} onClose={closeSheet} />}
      {sheet === 'voice' && (
        <VoiceForm voice={store.voice} onSave={onVoiceChange} onClose={closeSheet} />
      )}
      {sheet === 'assistant' && (
        <AssistantForm config={store.assistant} onSave={onAssistantChange} onClose={closeSheet} />
      )}
      {sheet === 'camera' && (
        <Sheet
          title="Camera Connections"
          description={`${connected} of ${cameras.length} cameras connected. Use the store device to add or rename cameras.`}
          onClose={closeSheet}
        />
      )}
      {(sheet === 'help' || sheet === 'privacy') && <Sheet {...guides[sheet]} onClose={closeSheet} />}
    </>
  )
}
