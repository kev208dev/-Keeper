import { useState, type FormEvent, type ReactNode } from 'react'
import { Sheet } from '../components/common'
import { Chevron, Icon, type IconName } from '../components/icons'
import { getConnectedCount, getIntegrationBadge } from '../domain/rules'
import type { Camera, Integration, KioskVoice, Store, StoreAssistantConfig } from '../domain/types'
import { NOTICES_HASH, NOTIFICATION_SETTINGS_HASH } from '../tabs'

const MAX_STORE_NAME_LENGTH = 100
const KIOSK_VOICES: { value: KioskVoice; label: string }[] = [
  { value: 'F1', label: '여성 1 (F1)' },
  { value: 'F2', label: '여성 2 (F2)' },
  { value: 'F3', label: '여성 3 (F3)' },
  { value: 'F4', label: '여성 4 (F4)' },
  { value: 'F5', label: '여성 5 (F5)' },
  { value: 'M1', label: '남성 1 (M1)' },
  { value: 'M2', label: '남성 2 (M2)' },
  { value: 'M3', label: '남성 3 (M3)' },
  { value: 'M4', label: '남성 4 (M4)' },
  { value: 'M5', label: '남성 5 (M5)' },
]

const guides = {
  help: {
    title: '서비스 도움말',
    description:
      '홈에서 지금 확인할 알림을 보고, 알림을 눌러 감지 정보를 확인한 뒤 처리하세요. 고객 문의는 문의 탭에서 답변하면 매장 키오스크로 전달됩니다.',
  },
  privacy: {
    title: '개인정보 및 보안',
    description:
      '매장 데이터는 로그인한 점주만 볼 수 있고 다른 매장에서는 접근할 수 없습니다. 비밀번호와 기기 키는 원문을 저장하지 않습니다.',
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
    <Sheet title="매장 정보" description="매장 이름을 바꾸면 점주 앱 전체에 반영됩니다." onClose={onClose}>
      <form className="store-form" onSubmit={(event) => void submit(event)}>
        <label htmlFor="store-name">매장 이름</label>
        <input
          id="store-name"
          maxLength={MAX_STORE_NAME_LENGTH}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
        />
        <button type="submit" className="btn primary btn--block" disabled={saving || !draft.trim()}>
          저장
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
      title="키오스크 음성"
      description="저장하면 연결된 키오스크가 약 5초 안에 새 음성을 사용합니다."
      onClose={onClose}
    >
      <form className="store-form" onSubmit={(event) => void submit(event)}>
        <label htmlFor="kiosk-voice">음성 모델</label>
        <select
          id="kiosk-voice"
          value={draft}
          onChange={(event) => setDraft(event.target.value as KioskVoice)}
        >
          <optgroup label="여성 음성">
            {KIOSK_VOICES.slice(0, 5).map((option) => (
              <option key={option.value} value={option.value}>{option.label}</option>
            ))}
          </optgroup>
          <optgroup label="남성 음성">
            {KIOSK_VOICES.slice(5).map((option) => (
              <option key={option.value} value={option.value}>{option.label}</option>
            ))}
          </optgroup>
        </select>
        <button type="submit" className="btn primary btn--block" disabled={saving}>
          저장
        </button>
      </form>
    </Sheet>
  )
}

const ASSISTANT_FIELDS: { key: Exclude<keyof StoreAssistantConfig, 'faqs'>; label: string; placeholder: string }[] = [
  { key: 'intro', label: '매장 소개', placeholder: '예: 24시간 운영하는 무인 편의점입니다.' },
  { key: 'hours', label: '영업시간', placeholder: '예: 매일 오전 6시부터 자정까지' },
  { key: 'location', label: '위치 안내', placeholder: '주소와 찾아오는 방법' },
  { key: 'paymentGuide', label: '결제 안내', placeholder: '지원하는 결제 수단과 결제 방법' },
  { key: 'refundPolicy', label: '환불·교환 정책', placeholder: '환불·교환 조건과 문의 방법' },
  { key: 'accessGuide', label: '출입 안내', placeholder: '입장과 퇴장 방법' },
  { key: 'contact', label: '연락처', placeholder: '전화번호 또는 문의 방법' },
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
      title="AI 매장 안내"
      description="저장된 내용만 키오스크 답변에 사용하며, 모르는 질문은 점주 문의로 전환됩니다."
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
          <strong>자주 묻는 질문</strong>
          <span>{draft.faqs.length}/20</span>
        </div>
        {draft.faqs.map((faq, index) => (
          <fieldset className="assistant-faq" key={index}>
            <legend>FAQ {index + 1}</legend>
            <label>
              <span>FAQ 질문</span>
              <input
                aria-label="FAQ 질문"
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
              <span>FAQ 답변</span>
              <textarea
                aria-label="FAQ 답변"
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
              aria-label={`FAQ ${index + 1} 삭제`}
              onClick={() => setDraft((current) => ({
                ...current,
                faqs: current.faqs.filter((_, itemIndex) => itemIndex !== index),
              }))}
            >
              삭제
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
          FAQ 추가
        </button>
        <button type="submit" className="btn primary btn--block" disabled={saving || !faqsValid}>
          AI 안내 저장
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
        <h1 className="page-heading">설정</h1>
      </div>
      <div className="store-summary">
        <span className="store-icon">
          <Icon name="store" />
        </span>
        <span className="item-grow">
          <div className="store-summary__name">{store.name}</div>
          <div className="row-desc">{connected > 0 ? `카메라 ${connected}대 연결됨` : '연결된 카메라 없음'}</div>
        </span>
        <span className={badge.tone === 'green' ? 'tag green' : 'tag orange'}>{badge.label}</span>
      </div>

      <div className="group-title">매장 관리</div>
      <div className="settings-list">
        <SettingButton onClick={() => setSheet('store')}>
          <SettingRow icon="store" name="매장 정보" desc="이름 및 매장 기본 정보" />
        </SettingButton>
        <SettingButton onClick={() => setSheet('camera')}>
          <SettingRow icon="video" name="카메라 연결" desc={`${connected}대 연결됨`} />
        </SettingButton>
        <SettingButton onClick={() => setSheet('voice')}>
          <SettingRow icon="information" name="키오스크 음성" desc={`${store.voice} · 여성 5개 / 남성 5개`} />
        </SettingButton>
        <SettingButton onClick={() => setSheet('assistant')}>
          <SettingRow icon="information" name="AI 매장 안내" desc={`기본 안내 · FAQ ${store.assistant.faqs.length}개`} />
        </SettingButton>
      </div>

      <div className="group-title">알림 및 소식</div>
      <div className="settings-list">
        <a className="setting setting--wide" href={NOTIFICATION_SETTINGS_HASH}>
          <SettingRow icon="cctv" name="알림 설정" desc="감지·문의·카메라 알림" />
        </a>
        <a className="setting setting--wide" href={NOTICES_HASH}>
          <SettingRow icon="information" name="공지사항" desc="서비스 변경 및 안내" />
        </a>
      </div>

      <div className="group-title">도움말</div>
      <div className="settings-list">
        <SettingButton onClick={() => setSheet('help')}>
          <SettingRow icon="information" name={guides.help.title} desc="앱 사용 안내" />
        </SettingButton>
        <SettingButton onClick={() => setSheet('privacy')}>
          <SettingRow icon="alert" name={guides.privacy.title} desc="매장 데이터 보호 안내" />
        </SettingButton>
      </div>

      {onLogout && (
        <button type="button" className="wide-action wide-action--quiet" onClick={onLogout}>
          로그아웃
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
          title="카메라 연결"
          description={`전체 ${cameras.length}대 중 ${connected}대가 연결되어 있습니다. 카메라 추가와 이름 변경은 매장의 관리용 앱에서 할 수 있습니다.`}
          onClose={closeSheet}
        />
      )}
      {(sheet === 'help' || sheet === 'privacy') && <Sheet {...guides[sheet]} onClose={closeSheet} />}
    </>
  )
}
