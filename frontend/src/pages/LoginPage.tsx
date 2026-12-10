import { useState } from 'react'
import { api, type User } from '../api'

export default function LoginPage({ onSignedIn }: { onSignedIn: (u: User) => void }) {
  const [mode, setMode] = useState<'login' | 'register' | 'forgot'>('login')
  const [notice, setNotice] = useState<string | null>(null)
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true); setError(null); setNotice(null)
    try {
      if (mode === 'forgot') { setNotice((await api.forgot(email)).message); setBusy(false); return }
      onSignedIn(mode === 'login' ? await api.login(email, password) : await api.register(name, email, password))
    } catch (err) {
      setError((err as Error).message)
    }
    setBusy(false)
  }

  return (
    <div className="auth">
      <form className="card auth-card" onSubmit={submit}>
        <h1>Course Builder</h1>
        <nav className="tabs">
          <button type="button" className={mode === 'login' ? 'on' : ''} onClick={() => setMode('login')}>Sign in</button>
          <button type="button" className={mode === 'register' ? 'on' : ''} onClick={() => setMode('register')}>Create account</button>
        </nav>
        {mode === 'register' && (
          <label>Name<input value={name} onChange={e => setName(e.target.value)} autoComplete="name" required /></label>
        )}
        <label>Email<input type="email" value={email} onChange={e => setEmail(e.target.value)} autoComplete="email" required /></label>
        {mode !== 'forgot' && <label>Password
          <input type="password" value={password} onChange={e => setPassword(e.target.value)} required
            minLength={mode === 'register' ? 8 : undefined}
            autoComplete={mode === 'login' ? 'current-password' : 'new-password'} />
        </label>}
        {mode === 'forgot' && <p className="muted small">Enter your account email and we'll send a link to choose a new password.
          If email isn't set up for this app, ask an admin for a reset link.</p>}
        {mode === 'register' && (
          <p className="muted small">At least 8 characters. The first account created becomes the admin.
            If you studied here before login existed, use the same name to keep your history.</p>
        )}
        {error && <p className="error small">{error}</p>}
        {notice && <p className="small">{notice}</p>}
        <button className="btn" disabled={busy}>
          {busy ? '…' : mode === 'login' ? 'Sign in' : mode === 'register' ? 'Create account' : 'Send reset link'}</button>
        {mode === 'login' && <button type="button" className="link small" onClick={() => { setMode('forgot'); setError(null) }}>Forgot password?</button>}
        {mode === 'forgot' && <button type="button" className="link small" onClick={() => { setMode('login'); setNotice(null) }}>Back to sign in</button>}
      </form>
    </div>
  )
}
