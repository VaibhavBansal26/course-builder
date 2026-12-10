import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, type CourseSummary } from '../api'
import { useIsAdmin } from '../App'

export const busy = (s: string) => s === 'pending' || s === 'parsing' || s === 'generating'

export function StatusBadge({ c }: { c: CourseSummary }) {
  const label = c.status === 'generating' ? `generating ${c.status_detail ?? ''}` : c.status
  return <span className={`badge ${c.status}`}>{label}</span>
}

export default function Home() {
  const isAdmin = useIsAdmin()
  const [courses, setCourses] = useState<CourseSummary[]>([])
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  const load = () => api.courses().then(setCourses).catch(e => setError(String(e.message ?? e)))
  useEffect(() => { load() }, [])
  useEffect(() => {
    if (!courses.some(c => busy(c.status))) return
    const t = setInterval(load, 2000)
    return () => clearInterval(t)
  }, [courses])

  const onFile = async (f: File | undefined) => {
    if (!f) return
    setUploading(true); setError(null)
    try { await api.upload(f); await load() } catch (e) { setError((e as Error).message) }
    setUploading(false)
    if (fileRef.current) fileRef.current.value = ''
  }

  return (
    <div className="page">
      <h1>Courses</h1>
      {isAdmin && <label
        className={`dropzone ${uploading ? 'disabled' : ''}`}
        onDragOver={e => e.preventDefault()}
        onDrop={e => { e.preventDefault(); onFile(e.dataTransfer.files[0]) }}
      >
        <input ref={fileRef} type="file" accept="application/pdf" hidden onChange={e => onFile(e.target.files?.[0])} />
        <strong>{uploading ? 'Uploading…' : 'Upload a manual or textbook (PDF)'}</strong>
        <span className="muted">It is split into chapters and sections, then each section gets a lesson summary,
          quiz questions and flashcards, each checked by a second review pass. Scanned pages are read with OCR.</span>
      </label>}
      {error && <p className="error">{error}</p>}
      <div className="cards">
        {courses.map(c => (
          <div className="card" key={c.id}>
            <div className="row between">
              <Link to={`/courses/${c.id}`} className="card-title">{c.title}</Link>
              <StatusBadge c={c} />
            </div>
            <div className="muted small">{c.filename} · {c.page_count || '?'} pages · {c.sections ?? 0} sections · {c.questions ?? 0} questions
              {c.ocr_pages > 0 && <> · {c.ocr_pages} page{c.ocr_pages === 1 ? '' : 's'} read with OCR</>}</div>
            {c.status === 'failed' && <p className="error small">{c.status_detail}</p>}
            {c.status === 'ready' && (
              <div className="row gap">
                <Link className="btn" to={`/courses/${c.id}/study`}>Study</Link>
                <Link className="btn ghost" to={`/courses/${c.id}`}>Lessons</Link>
                <Link className="btn ghost" to={`/courses/${c.id}/progress`}>Progress</Link>
              </div>
            )}
          </div>
        ))}
        {!courses.length && <p className="muted">No courses yet.{!isAdmin && ' An admin can upload one.'}</p>}
      </div>
    </div>
  )
}
