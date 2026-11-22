import { useState, type FormEvent } from 'react'
import { ApiError, login } from '../api/httpApi'

function loginFailureMessage(failure: unknown): string {
  if (failure instanceof ApiError && failure.status === 401) return 'Incorrect email address or password.'
  if (failure instanceof ApiError && failure.status === 429) return 'Too many attempts. Try again shortly.'
  return 'Unable to reach the server.'
}

type Props = {
  baseUrl: string
  onLogin: (token: string) => void
  onSignup: () => void
}

export default function LoginPage({ baseUrl, onLogin, onSignup }: Props) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setSubmitting(true)
    setError(null)
    try {
      onLogin(await login(baseUrl, email, password))
    } catch (failure) {
      setError(loginFailureMessage(failure))
      setSubmitting(false)
    }
  }

  return (
    <div className="app">
      <main className="login">
        <form className="card login__form" onSubmit={submit}>
          <span className="logo"><img src="/brand/wordmark.svg?v=keeper-blue" alt="#Keeper" /></span>
          <h1>Store Owner Sign In</h1>
          <label htmlFor="login-email">
            Email
            <input
              id="login-email"
              type="email"
              autoComplete="username"
              required
              value={email}
              onChange={(event) => setEmail(event.target.value)}
            />
          </label>
          <label htmlFor="login-password">
            Password
            <input
              id="login-password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
          </label>
          {error && (
            <p className="field-error" role="alert">
              {error}
            </p>
          )}
          <button type="submit" className="confirm-button login__submit" disabled={submitting}>
            Sign In
          </button>
          <button type="button" className="login__switch" onClick={onSignup}>
            Create Account
          </button>
        </form>
      </main>
    </div>
  )
}
