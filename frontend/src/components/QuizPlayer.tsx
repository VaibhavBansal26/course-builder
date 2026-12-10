import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, type AnswerResult, type QuestionItem } from '../api'

const RATINGS = [
  { v: 1, label: 'Again', hint: 'forgot' },
  { v: 2, label: 'Hard', hint: 'barely' },
  { v: 3, label: 'Good', hint: 'recalled' },
  { v: 4, label: 'Easy', hint: 'instant' },
]

function when(days: number) {
  if (days < 1 / 24) return `${Math.max(1, Math.round(days * 24 * 60))} min`
  if (days < 1) return `${Math.round(days * 24)} h`
  return `${Math.round(days)} day${Math.round(days) === 1 ? '' : 's'}`
}

export default function QuizPlayer({ items, onDone }: {
  items: QuestionItem[]; onDone?: (score: { correct: number; total: number }) => void
}) {
  const [i, setI] = useState(0)
  const [choice, setChoice] = useState<number | null>(null)
  const [text, setText] = useState('')
  const [revealed, setRevealed] = useState(false) // flashcard back shown
  const [result, setResult] = useState<AnswerResult | null>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [score, setScore] = useState({ correct: 0, total: 0 })

  const q = items[i]
  if (!q) {
    return (
      <div className="quiz done">
        <h2>Session complete</h2>
        <p>{score.correct} of {score.total} correct.</p>
      </div>
    )
  }

  const submit = async (body: { choice_index?: number; response?: string; self_rating?: number }) => {
    setPending(true); setError(null)
    try {
      const r = await api.answer({ question_id: q.id, ...body })
      setResult(r)
      setScore(s => ({ correct: s.correct + (r.verdict === 'correct' ? 1 : 0), total: s.total + 1 }))
    } catch (e) { setError((e as Error).message) }
    setPending(false)
  }

  const next = () => {
    const n = i + 1
    setI(n); setChoice(null); setText(''); setRevealed(false); setResult(null)
    if (n >= items.length) onDone?.(score)
  }

  return (
    <div className="quiz">
      <div className="row between muted small">
        <span>{i + 1} / {items.length} · {q.kind === 'mcq' ? 'Multiple choice' : q.kind === 'short' ? 'Short answer' : 'Flashcard'}
          {q.state === 'due' && ' · review'}{q.state === 'new' && ' · new'}</span>
        <span>{score.correct}/{score.total} correct</span>
      </div>
      <div className="progressbar"><div style={{ width: `${(i / items.length) * 100}%` }} /></div>
      <h2 className="prompt">{q.prompt}</h2>

      {q.kind === 'mcq' && q.options && (
        <div className="options">
          {q.options.map((o, j) => {
            let cls = 'option'
            if (result) {
              if (j === result.correct_index) cls += ' right'
              else if (j === choice) cls += ' wrong'
            } else if (j === choice) cls += ' selected'
            return (
              <button key={j} className={cls} disabled={!!result || pending}
                onClick={() => { setChoice(j); submit({ choice_index: j }) }}>
                <span className="letter">{String.fromCharCode(65 + j)}</span>{o}
              </button>
            )
          })}
        </div>
      )}

      {q.kind === 'short' && (
        <form className="short" onSubmit={e => { e.preventDefault(); if (!result) submit({ response: text }) }}>
          <textarea rows={3} value={text} onChange={e => setText(e.target.value)} disabled={!!result || pending}
            placeholder="Type your answer" autoFocus
            onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); if (!result && text.trim()) submit({ response: text }) } }} />
          {!result && <button className="btn" disabled={pending || !text.trim()}>{pending ? 'Grading…' : 'Check'}</button>}
        </form>
      )}

      {q.kind === 'flashcard' && !result && (
        !revealed
          ? <button className="btn" onClick={() => setRevealed(true)}>Show answer</button>
          : <FlashBack q={q} pending={pending} onRate={v => submit({ self_rating: v })} />
      )}

      {error && <p className="error">{error}</p>}

      {result && (
        <div className={`feedback ${result.verdict}`}>
          <strong>{result.verdict === 'correct' ? 'Correct' : result.verdict === 'partial' ? 'Partly right' : 'Not quite'}</strong>
          {result.feedback && <p>{result.feedback}</p>}
          {q.kind !== 'mcq' && <p><span className="muted">Answer:</span> {result.answer}</p>}
          {result.explanation && <p className="muted">{result.explanation}</p>}
          <blockquote>
            “{result.source.quote}”
            <footer>
              <Link to={`/sections/${result.source.section_id}#p${result.source.passage_id ?? ''}`} target="_blank">
                {result.source.section_title}, p.{result.source.page}
              </Link>
            </footer>
          </blockquote>
          <div className="row between">
            <span className="muted small">Next review in {when(result.interval_days)}</span>
            <button className="btn" onClick={next} autoFocus>Continue</button>
          </div>
        </div>
      )}
    </div>
  )
}

function FlashBack({ q, pending, onRate }: { q: QuestionItem; pending: boolean; onRate: (v: number) => void }) {
  return (
    <div>
      <div className="flashback">{q.answer}</div>
      <p className="muted small">How well did you recall it?</p>
      <div className="row gap">
        {RATINGS.map(r => (
          <button key={r.v} className={`btn rate r${r.v}`} disabled={pending} onClick={() => onRate(r.v)}>
            {r.label}<span className="small">{r.hint}</span>
          </button>
        ))}
      </div>
    </div>
  )
}
