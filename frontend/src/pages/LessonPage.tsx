import { useEffect, useState } from 'react'
import { Link, useLocation, useParams } from 'react-router-dom'
import { api, type Related, type SectionDetail } from '../api'
import { useIsAdmin } from '../App'
import QuizPlayer from '../components/QuizPlayer'

export default function LessonPage() {
  const id = Number(useParams().id)
  const isAdmin = useIsAdmin()
  const { hash } = useLocation()
  const [s, setS] = useState<SectionDetail | null>(null)
  const [tab, setTab] = useState<'lesson' | 'source' | 'quiz' | 'review'>('lesson')
  const [related, setRelated] = useState<{ pid: number; items: Related[] } | null>(null)

  useEffect(() => {
    setS(null); setRelated(null)
    api.section(id).then(setS)
    setTab(hash.startsWith('#p') ? 'source' : 'lesson')
  }, [id])
  useEffect(() => {
    if (tab === 'source' && hash.startsWith('#p')) {
      setTimeout(() => document.getElementById(hash.slice(1))?.scrollIntoView({ block: 'center' }), 50)
    }
  }, [tab, s, hash])

  if (!s) return <div className="page muted">Loading…</div>

  return (
    <div className="page reader">
      <div className="crumbs muted small">
        <Link to={`/courses/${s.course.id}`}>{s.course.title}</Link> › {s.chapter.title}
      </div>
      <h1>{s.title}</h1>
      <div className="muted small">Pages {s.page_start}{s.page_end !== s.page_start && `–${s.page_end}`}</div>

      <nav className="tabs">
        <button className={tab === 'lesson' ? 'on' : ''} onClick={() => setTab('lesson')}>Lesson</button>
        <button className={tab === 'source' ? 'on' : ''} onClick={() => setTab('source')}>Source text</button>
        <button className={tab === 'quiz' ? 'on' : ''} onClick={() => setTab('quiz')}>Quiz ({s.questions.length})</button>
        {isAdmin && s.rejected.length > 0 &&
          <button className={tab === 'review' ? 'on' : ''} onClick={() => setTab('review')}>Rejected ({s.rejected.length})</button>}
      </nav>

      {tab === 'lesson' && (
        <article>
          {s.summary ? <p className="summary">{s.summary}</p> : <p className="muted">No lesson generated for this section yet.</p>}
          {s.key_points.length > 0 && (
            <>
              <h3>Key points</h3>
              <ul className="keypoints">{s.key_points.map((k, i) => <li key={i}>{k}</li>)}</ul>
            </>
          )}
          <button className="btn" onClick={() => setTab('quiz')} disabled={!s.questions.length}>Test yourself</button>
        </article>
      )}

      {tab === 'source' && (
        <article className="source">
          {s.passages.map(p => (
            <div key={p.id} id={`p${p.id}`} className={`passage ${hash === `#p${p.id}` ? 'hl' : ''}`}>
              <div className="row between muted small">
                <span>p.{p.page}</span>
                <button className="link" onClick={async () =>
                  setRelated({ pid: p.id, items: await api.related(p.id) })}>Related passages</button>
              </div>
              {p.text.split('\n').map((t, i) => <p key={i}>{t}</p>)}
              {related?.pid === p.id && (
                <div className="related">
                  {related.items.length === 0 && <span className="muted small">Nothing related elsewhere in this course.</span>}
                  {related.items.length > 0 && <span className="muted small">
                    {related.items[0].method === 'embedding' ? 'Closest in meaning' : 'Sharing key terms'}</span>}
                  {related.items.map(r => (
                    <div key={r.id}>
                      <Link to={`/sections/${r.section_id}#p${r.id}`}>{r.title}, p.{r.page}</Link>
                      {r.method === 'embedding' && <span className="muted small"> · {Math.round(r.score * 100)}% similar</span>}
                      <div className="small" dangerouslySetInnerHTML={{ __html: '…' + r.snippet + '…' }} />
                    </div>
                  ))}
                </div>
              )}
            </div>
          ))}
        </article>
      )}

      {tab === 'quiz' && (
        <QuizPlayer key={s.id} items={s.questions} />
      )}

      {tab === 'review' && (
        <div>
          <p className="muted small">These items were generated but rejected by the quality check, so learners never see them.</p>
          {s.rejected.map(r => (
            <div className="rejected" key={r.id}>
              <div><span className="badge">{r.kind}</span> {r.prompt}</div>
              {r.options && <ol type="A">{r.options.map((o, i) => <li key={i}>{o}</li>)}</ol>}
              <div className="small"><span className="muted">Answer:</span> {r.answer}</div>
              <div className="small error">Rejected: {r.reason}</div>
            </div>
          ))}
        </div>
      )}

      <div className="row between pager">
        {s.prev_id ? <Link to={`/sections/${s.prev_id}`}>← Previous section</Link> : <span />}
        {s.next_id ? <Link to={`/sections/${s.next_id}`}>Next section →</Link> : <span />}
      </div>
    </div>
  )
}
