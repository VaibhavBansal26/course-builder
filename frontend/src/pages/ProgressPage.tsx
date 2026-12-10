import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { api, pct, type CourseProgress, type LearnerProgress, type SectionStat } from '../api'
import { useIsAdmin, useUser } from '../App'

const BLUE = 'var(--series-1)'
const AXIS = { stroke: 'var(--text-secondary)', fontSize: 12, tickLine: false, axisLine: false }
const GRID = <CartesianGrid stroke="var(--grid)" vertical={false} />
const TIP = { contentStyle: { background: 'var(--surface-2)', border: '1px solid var(--border)', borderRadius: 8, fontSize: 13 },
  labelStyle: { color: 'var(--text-primary)' }, itemStyle: { color: 'var(--text-primary)' }, cursor: { fill: 'var(--hover)' } }
const shortDate = (d: string) => d.slice(5)

function Stat({ label, value }: { label: string; value: string | number }) {
  return <div className="stat"><div className="stat-value">{value}</div><div className="muted small">{label}</div></div>
}

function WeakTopics({ items, empty }: { items: SectionStat[]; empty: string }) {
  if (!items.length) return <p className="muted small">{empty}</p>
  return (
    <ol className="weak">
      {items.map(w => (
        <li key={w.section_id}>
          <Link to={`/sections/${w.section_id}`}>{w.title}</Link>
          <span className="muted small"> · {w.chapter}</span>
          <div className="small">accuracy {pct(w.accuracy)} · recall now {pct(w.retrievability)} · {w.reviews} reviews</div>
        </li>
      ))}
    </ol>
  )
}

function SectionChart({ data }: { data: SectionStat[] }) {
  const rows = data.filter(s => s.reviews > 0).map(s => ({ name: s.title, accuracy: Math.round((s.accuracy ?? 0) * 100), reviews: s.reviews }))
  if (!rows.length) return <p className="muted small">No reviews yet.</p>
  return (
    <ResponsiveContainer width="100%" height={Math.max(140, rows.length * 34 + 40)}>
      <BarChart data={rows} layout="vertical" margin={{ left: 8, right: 24 }}>
        <CartesianGrid stroke="var(--grid)" horizontal={false} />
        <XAxis type="number" domain={[0, 100]} unit="%" {...AXIS} />
        <YAxis type="category" dataKey="name" width={200} {...AXIS} tick={{ fill: 'var(--text-primary)', fontSize: 12 }} />
        <Tooltip {...TIP} formatter={(v, _n, p) => [`${v}% over ${(p.payload as { reviews: number }).reviews} reviews`, 'Accuracy']} />
        <Bar dataKey="accuracy" fill={BLUE} barSize={14} radius={[0, 4, 4, 0]} />
      </BarChart>
    </ResponsiveContainer>
  )
}

function LearnerView({ p }: { p: LearnerProgress }) {
  const t = p.totals
  return (
    <>
      <div className="stats">
        <Stat label="due now" value={t.due_now} />
        <Stat label="cards seen" value={`${t.seen} / ${t.questions}`} />
        <Stat label="reviews (30 days)" value={t.reviews} />
        <Stat label="accuracy (30 days)" value={pct(t.accuracy)} />
        <Stat label="mature cards (≥21 d)" value={t.mature} />
      </div>
      <div className="grid2">
        <section className="panel">
          <h3>Weak topics</h3>
          <WeakTopics items={p.weak_topics} empty="Answer a few questions per section to see weak topics." />
        </section>
        <section className="panel">
          <h3>Reviews due, next 14 days</h3>
          <ResponsiveContainer width="100%" height={200}>
            <BarChart data={p.forecast.map(f => ({ ...f, label: f.day === 0 ? 'today' : `+${f.day}d` }))}>
              {GRID}
              <XAxis dataKey="label" {...AXIS} interval={1} />
              <YAxis allowDecimals={false} {...AXIS} width={28} />
              <Tooltip {...TIP} formatter={v => [v, 'cards due']} />
              <Bar dataKey="cards" fill={BLUE} radius={[4, 4, 0, 0]} maxBarSize={22} />
            </BarChart>
          </ResponsiveContainer>
        </section>
        <section className="panel">
          <h3>Reviews per day</h3>
          <ResponsiveContainer width="100%" height={200}>
            <BarChart data={p.timeline}>
              {GRID}
              <XAxis dataKey="date" tickFormatter={shortDate} {...AXIS} minTickGap={24} />
              <YAxis allowDecimals={false} {...AXIS} width={28} />
              <Tooltip {...TIP} formatter={v => [v, 'reviews']} />
              <Bar dataKey="reviews" fill={BLUE} radius={[4, 4, 0, 0]} maxBarSize={14} />
            </BarChart>
          </ResponsiveContainer>
        </section>
        <section className="panel">
          <h3>Daily accuracy</h3>
          <ResponsiveContainer width="100%" height={200}>
            <LineChart data={p.timeline.map(d => ({ ...d, acc: d.accuracy == null ? null : Math.round(d.accuracy * 100) }))}>
              {GRID}
              <XAxis dataKey="date" tickFormatter={shortDate} {...AXIS} minTickGap={24} />
              <YAxis domain={[0, 100]} unit="%" {...AXIS} width={40} />
              <Tooltip {...TIP} cursor={{ stroke: 'var(--text-secondary)' }} formatter={v => [`${v}%`, 'accuracy']} />
              <Line dataKey="acc" stroke={BLUE} strokeWidth={2} dot={{ r: 4, fill: BLUE, stroke: 'var(--surface-1)', strokeWidth: 2 }} connectNulls />
            </LineChart>
          </ResponsiveContainer>
        </section>
      </div>
      <section className="panel">
        <h3>Accuracy by section</h3>
        <SectionChart data={p.sections} />
        <SectionTable rows={p.sections} />
      </section>
    </>
  )
}

function SectionTable({ rows }: { rows: SectionStat[] }) {
  return (
    <details>
      <summary className="muted small">Table view</summary>
      <table>
        <thead><tr><th>Section</th><th>Reviews</th><th>Accuracy</th><th>Recall now</th><th>Weakness</th></tr></thead>
        <tbody>
          {rows.map(s => (
            <tr key={s.section_id}>
              <td><Link to={`/sections/${s.section_id}`}>{s.title}</Link></td>
              <td>{s.reviews}</td><td>{pct(s.accuracy)}</td><td>{pct(s.retrievability)}</td>
              <td>{s.weakness == null ? '—' : s.weakness.toFixed(2)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  )
}

function CourseView({ p, onPick }: { p: CourseProgress; onPick: (lid: number, name: string) => void }) {
  return (
    <>
      <div className="grid2">
        <section className="panel">
          <h3>Hardest topics across learners</h3>
          <WeakTopics items={p.weak_topics} empty="Not enough reviews yet." />
        </section>
        <section className="panel">
          <h3>Learners</h3>
          {p.learners.length === 0 ? <p className="muted small">Nobody has studied this course yet.</p> : (
            <table>
              <thead><tr><th>Learner</th><th>Reviews</th><th>Accuracy</th><th>Due</th><th>Weakest</th></tr></thead>
              <tbody>
                {p.learners.map(l => (
                  <tr key={l.learner_id}>
                    <td><button className="link" onClick={() => onPick(l.learner_id, l.name)}>{l.name}</button></td><td>{l.reviews}</td><td>{pct(l.accuracy)}</td><td>{l.due_now}</td>
                    <td className="small">{l.weak_topics.map(w => `${w.title} (${pct(w.accuracy)})`).join(', ') || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      </div>
      <section className="panel">
        <h3>Accuracy by section, all learners</h3>
        <SectionChart data={p.sections} />
        <SectionTable rows={p.sections} />
      </section>
    </>
  )
}

export default function ProgressPage() {
  const id = Number(useParams().id)
  const me = useUser()
  const isAdmin = useIsAdmin()
  // 'me' | 'course' | another learner's id (admins only)
  const [view, setView] = useState<'me' | 'course' | { lid: number; name: string }>('me')
  const [lp, setLp] = useState<LearnerProgress | null>(null)
  const [cp, setCp] = useState<CourseProgress | null>(null)
  const [title, setTitle] = useState('')

  useEffect(() => { api.course(id).then(c => setTitle(c.title)) }, [id])
  useEffect(() => {
    setLp(null)
    if (view === 'me') api.myProgress(id).then(setLp)
    else if (view === 'course') api.courseProgress(id).then(setCp)
    else api.learnerProgress(view.lid, id).then(setLp)
  }, [view, id])

  const other = typeof view === 'object' ? view : null
  return (
    <div className="page wide">
      <div className="crumbs muted small"><Link to={`/courses/${id}`}>{title}</Link></div>
      <div className="row between">
        <h1>Progress</h1>
        <nav className="tabs">
          <button className={view === 'me' ? 'on' : ''} onClick={() => setView('me')}>Me ({me.name})</button>
          {other && <button className="on">{other.name}</button>}
          {isAdmin && <button className={view === 'course' ? 'on' : ''} onClick={() => setView('course')}>Whole course</button>}
        </nav>
      </div>
      {view !== 'course' && (lp ? <LearnerView p={lp} /> : <p className="muted">Loading…</p>)}
      {view === 'course' && (cp ? <CourseView p={cp} onPick={(lid, name) => setView(lid === me.id ? 'me' : { lid, name })} />
        : <p className="muted">Loading…</p>)}
    </div>
  )
}
