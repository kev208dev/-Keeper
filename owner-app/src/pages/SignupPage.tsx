import { useState, type FormEvent } from 'react'
import { ApiError, signup } from '../api/httpApi'
import { getSignupError } from '../domain/rules'

function signupFailureMessage(failure: unknown): string {
  if (failure instanceof ApiError && failure.status === 409) return 'This email address is already registered.'
  if (failure instanceof ApiError && failure.status === 422) return 'Check the information you entered.'
  if (failure instanceof ApiError && failure.status === 429) return 'Too many attempts. Try again shortly.'
  return 'Unable to reach the server.'
}

type Account = { token: string; deviceKey: string }

function DeviceKeyStep({ account, onDone }: { account: Account; onDone: (token: string) => void }) {
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'failed'>('idle')

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(account.deviceKey)
      setCopyState('copied')
    } catch {
      setCopyState('failed')
    }
  }

  return (
    <div className="app">
      <main className="login">
        <section className="card login__form">
          <span className="logo"><img src="/brand/wordmark.svg?v=keeper-blue" alt="#Keeper" /></span>
          <h1>Account Created</h1>
          <p className="caption">
            Enter this device key in the store device to connect it. Save the key securely because it is shown only once.
          </p>
          <code className="device-key">{account.deviceKey}</code>
          <button type="button" className="pill-button login__copy" onClick={() => void copy()}>
            Copy Device Key
          </button>
          {copyState === 'copied' && (
            <p className="caption" role="status">
              Copied.
            </p>
          )}
          {copyState === 'failed' && (
            <p className="field-error" role="alert">
              Could not copy. Select the key and copy it manually.
            </p>
          )}
          <button type="button" className="confirm-button login__submit" onClick={() => onDone(account.token)}>
            Get Started
          </button>
        </section>
      </main>
    </div>
  )
}

type Props = {
  baseUrl: string
  onDone: (token: string) => void
  onBack: () => void
}

export default function SignupPage({ baseUrl, onDone, onBack }: Props) {
  const [storeName, setStoreName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [passwordConfirm, setPasswordConfirm] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [account, setAccount] = useState<Account | null>(null)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    const invalid = getSignupError({ storeName, email, password, passwordConfirm })
    setError(invalid)
    if (invalid) return

    setSubmitting(true)
    try {
      setAccount(await signup(baseUrl, { storeName, email, password }))
    } catch (failure) {
      setError(signupFailureMessage(failure))
      setSubmitting(false)
    }
  }

  if (account) return <DeviceKeyStep account={account} onDone={onDone} />

  return (
    <div className="app">
      <main className="login">
        <form className="card login__form" onSubmit={submit} noValidate>
          <span className="logo"><img src="/brand/wordmark.svg?v=keeper-blue" alt="#Keeper" /></span>
          <h1>Create Store Owner Account</h1>
          <label htmlFor="signup-store">
            Store Name
            <input
              id="signup-store"
              autoComplete="organization"
              value={storeName}
              onChange={(event) => setStoreName(event.target.value)}
            />
          </label>
          <label htmlFor="signup-email">
            Email
            <input
              id="signup-email"
              type="email"
              autoComplete="username"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
            />
          </label>
          <label htmlFor="signup-password">
            Password (8+ characters)
            <input
              id="signup-password"
              type="password"
              autoComplete="new-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
          </label>
          <label htmlFor="signup-password-confirm">
            Confirm Password
            <input
              id="signup-password-confirm"
              type="password"
              autoComplete="new-password"
              value={passwordConfirm}
              onChange={(event) => setPasswordConfirm(event.target.value)}
            />
          </label>
          {error && (
            <p className="field-error" role="alert">
              {error}
            </p>
          )}
          <button type="submit" className="confirm-button login__submit" disabled={submitting}>
            Create Account
          </button>
          <button type="button" className="login__switch" onClick={onBack}>
            I Already Have an Account
          </button>
        </form>
      </main>
    </div>
  )
}
