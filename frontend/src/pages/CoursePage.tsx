import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, type CourseDetail } from '../api'
import { busy, StatusBadge } from './Home'
import { useIsAdmin } from '../App'

export default function CoursePage() {
  const id = Number(useParams().id)
  const nav = useNavigate()
  const isAdmin = useIsAdmin()
  const [c, setC] = useState<CourseDetail | null>(null)
  const load = () => api.course(id).then(setC)
  useEffect(() => { load() }, [id])
  useEffect(() => {
    if (!c || !busy(c.status)) return
    const t = setInterval(load, 2000)
    return () => clearInterval(t)
  }, [c])
  if (!c) return <div className="page muted">Loading…</div>

  const missing = c.chapters.some(ch => ch.sections.some(s => !s.has_lesson))
  return (
    <div className="page">
      <div className="row between">
        <h1>{c.title}</h1>
        <StatusBadge c={c} />
      </div>
      {c.status_detail && c.status !== 'generating' && <p className="error small">{c.status_detail}</p>}
      <div className="row gap">
        <Link className="btn" to={`/courses/${id}/study`}>Study due cards</Link>
        <Link className="btn ghost" to={`/courses/${id}/progress`}>Progress</Link>
        {isAdmin && missing && !busy(c.status) && (
          <button className="btn ghost" onClick={() => api.regenerate(id).then(load)}>Retry missing lessons</button>
        )}
        {isAdmin && <button className="btn ghost danger" onClick={async () => {
          if (confirm(`Delete "${c.title}" and all its review history?`)) { await api.deleteCourse(id); nav('/') }
        }}>Delete</button>}
      </div>
      <ol className="outline">
        {c.chapters.map(ch => (
          <li key={ch.id}>
            <h3>{ch.title}</h3>
            <ul>
              {ch.sections.map(s => (
                <li key={s.id} className="row between">
                  {s.has_lesson ? <Link to={`/sections/${s.id}`}>{s.title}</Link> : <span className="muted">{s.title}</span>}
                  <span className="muted small">
                    p.{s.page_start}{s.page_end !== s.page_start ? `–${s.page_end}` : ''} · {s.accepted} questions
                    {isAdmin && s.rejected > 0 && <> · {s.rejected} rejected</>}
                  </span>
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ol>
    </div>
  )
}
