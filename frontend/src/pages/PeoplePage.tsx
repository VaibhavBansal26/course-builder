import { useEffect, useState } from 'react'
import { api, type User } from '../api'
import { useIsAdmin, useUser } from '../App'

export default function PeoplePage() {
  const me = useUser()
  const isAdmin = useIsAdmin()
  const [users, setUsers] = useState<User[]>([])
  const [error, setError] = useState<string | null>(null)
  const [link, setLink] = useState<{ name: string; url: string } | null>(null)
  useEffect(() => { if (isAdmin) api.users().then(setUsers).catch(e => setError(e.message)) }, [isAdmin])
  if (!isAdmin) return <div className="page muted">Admins only.</div>

  const toggle = async (u: User) => {
    setError(null)
    try {
      const updated = await api.setRole(u.id, u.role === 'admin' ? 'learner' : 'admin')
      setUsers(us => us.map(x => (x.id === u.id ? { ...x, ...updated } : x)))
    } catch (e) { setError((e as Error).message) }
  }

  return (
    <div className="page">
      <h1>People</h1>
      <p className="muted small">Admins can upload and delete courses, see rejected questions, and see everyone's progress.</p>
      {error && <p className="error small">{error}</p>}
      {link && (
        <div className="panel">
          <p className="small">One-time reset link for <strong>{link.name}</strong>, valid for 60 minutes. Send it to them privately;
            anyone with it can set their password.</p>
          <div className="row gap-s">
            <input readOnly value={link.url} onFocus={e => e.target.select()} style={{ flex: 1 }} />
            <button className="btn ghost" onClick={() => navigator.clipboard.writeText(link.url)}>Copy</button>
            <button className="link small" onClick={() => setLink(null)}>Close</button>
          </div>
        </div>
      )}
      <table>
        <thead><tr><th>Name</th><th>Email</th><th>Role</th><th /></tr></thead>
        <tbody>
          {users.map(u => (
            <tr key={u.id}>
              <td>{u.name}</td>
              <td>{u.email ?? <span className="muted">no account yet</span>}</td>
              <td>{u.role}</td>
              <td className="row gap-s">{u.can_sign_in && u.id !== me.id && <>
                <button className="link small" onClick={() => toggle(u)}>{u.role === 'admin' ? 'Make learner' : 'Make admin'}</button>
                <button className="link small" onClick={async () => {
                  setError(null)
                  try { setLink({ name: u.name, url: (await api.resetLink(u.id)).link }) } catch (e) { setError((e as Error).message) }
                }}>Reset link</button>
              </>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
