import { createContext, useContext, useEffect, useState } from 'react'
import { BrowserRouter, Link, Route, Routes } from 'react-router-dom'
import { api, type User } from './api'
import Home from './pages/Home'
import CoursePage from './pages/CoursePage'
import LessonPage from './pages/LessonPage'
import StudyPage from './pages/StudyPage'
import ProgressPage from './pages/ProgressPage'
import LoginPage from './pages/LoginPage'
import PeoplePage from './pages/PeoplePage'
import ResetPage from './pages/ResetPage'

const UserCtx = createContext<User | null>(null)
/** The signed-in user. Every page below the login gate can rely on it being set. */
export const useUser = () => useContext(UserCtx)!
export const useIsAdmin = () => useContext(UserCtx)?.role === 'admin'

export default function App() {
  const [user, setUser] = useState<User | null | undefined>(undefined) // undefined = still checking

  useEffect(() => {
    api.me().then(setUser).catch(() => setUser(null))
    const expired = () => setUser(null)
    window.addEventListener('auth-expired', expired)
    return () => window.removeEventListener('auth-expired', expired)
  }, [])

  // A reset link works whether or not someone is signed in on this browser.
  if (window.location.pathname === '/reset') {
    return <ResetPage onDone={u => { window.history.replaceState(null, '', '/'); setUser(u) }} />
  }
  if (user === undefined) return <div className="page muted">Loading…</div>
  if (user === null) return <LoginPage onSignedIn={setUser} />

  return (
    <BrowserRouter>
      <UserCtx.Provider value={user}>
        <header className="topbar">
          <Link to="/" className="brand">Course Builder</Link>
          <div className="row gap-s">
            {user.role === 'admin' && <Link to="/admin/people" className="small">People</Link>}
            <span className="small">{user.name}{user.role === 'admin' && <span className="badge">admin</span>}</span>
            <button className="link small" onClick={async () => { await api.logout(); setUser(null) }}>Sign out</button>
          </div>
        </header>
        <main>
          <Routes>
            <Route path="/" element={<Home />} />
            <Route path="/courses/:id" element={<CoursePage />} />
            <Route path="/courses/:id/study" element={<StudyPage />} />
            <Route path="/courses/:id/progress" element={<ProgressPage />} />
            <Route path="/sections/:id" element={<LessonPage />} />
            <Route path="/admin/people" element={<PeoplePage />} />
          </Routes>
        </main>
      </UserCtx.Provider>
    </BrowserRouter>
  )
}
