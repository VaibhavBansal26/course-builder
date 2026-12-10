import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api, type QuestionItem } from '../api'
import QuizPlayer from '../components/QuizPlayer'

export default function StudyPage() {
  const id = Number(useParams().id)
  const [newLimit, setNewLimit] = useState(10)
  const [q, setQ] = useState<{ items: QuestionItem[]; due: number; new: number; next_due?: string | null } | null>(null)
  const [session, setSession] = useState(0)

  useEffect(() => {
    api.queue(id, { newLimit }).then(setQ)
  }, [id, newLimit, session])

  if (!q) return <div className="page muted">Loading…</div>

  return (
    <div className="page">
      <div className="row between">
        <h1>Study</h1>
        <Link to={`/courses/${id}/progress`}>Progress →</Link>
      </div>
      <div className="row gap muted small">
        <span><strong>{q.due}</strong> due</span>
        <span><strong>{q.new}</strong> new</span>
        <label>New cards per session{' '}
          <select value={newLimit} onChange={e => setNewLimit(Number(e.target.value))}>
            {[0, 5, 10, 20, 50].map(n => <option key={n}>{n}</option>)}
          </select>
        </label>
      </div>
      {q.items.length === 0 ? (
        <div className="quiz done">
          <h2>All caught up</h2>
          <p className="muted">
            {q.next_due ? `Next card is due ${new Date(q.next_due).toLocaleString()}.` : 'No cards scheduled yet.'}
          </p>
        </div>
      ) : (
        <QuizPlayer key={session} items={q.items} />
      )}
      {q.items.length > 0 && (
        <p><button className="link" onClick={() => setSession(s => s + 1)}>Refresh queue</button></p>
      )}
    </div>
  )
}
