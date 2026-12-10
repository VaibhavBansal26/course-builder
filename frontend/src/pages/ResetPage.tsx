import { useState } from 'react'
import { api, type User } from '../api'

export default function ResetPage({ onDone }: { onDone: (u: User) => void }) {
  const token = new URLSearchParams(window.location.search).get('token') ?? ''
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (password !== confirm) { setError("The passwords don't match"); return }
    setBusy(true); setError(null)
    try { onDone(await api.resetPassword(token, password)) } catch (err) { setError((err as Error).message) }
    setBusy(false)
  }

  return (
    <div className="auth">
      <form className="card auth-card" onSubmit={submit}>
        <h1>Choose a new password</h1>
        {!token ? <p className="error small">This link is missing its token. Ask for a new reset link.</p> : <>
          <label>New password
            <input type="password" value={password} onChange={e => setPassword(e.target.value)} minLength={8} required autoComplete="new-password" />
          </label>
          <label>Repeat it
            <input type="password" value={confirm} onChange={e => setConfirm(e.target.value)} minLength={8} required autoComplete="new-password" />
          </label>
          <p className="muted small">At least 8 characters. You'll be signed out on every other device.</p>
          {error && <p className="error small">{error}</p>}
          <button className="btn" disabled={busy}>{busy ? '…' : 'Set password and sign in'}</button>
        </>}
        <a className="small" href="/">Back to sign in</a>
      </form>
    </div>
  )
}
