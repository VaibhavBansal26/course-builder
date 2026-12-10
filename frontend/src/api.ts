export type User = { id: number; name: string; email: string | null; role: 'admin' | 'learner'; can_sign_in?: boolean }

export type CourseSummary = {
  id: number; title: string; filename: string; status: string; status_detail: string | null
  page_count: number; ocr_pages: number; created_at: string; sections?: number; questions?: number
}
export type SectionRef = {
  id: number; title: string; page_start: number; page_end: number
  has_lesson: boolean; accepted: number; rejected: number
}
export type CourseDetail = CourseSummary & { chapters: { id: number; title: string; sections: SectionRef[] }[] }

export type QuestionItem = {
  id: number; kind: 'mcq' | 'short' | 'flashcard'; prompt: string; options: string[] | null
  section_id: number; state?: 'due' | 'new'; answer?: string
}
export type SectionDetail = {
  id: number; title: string; chapter: { id: number; title: string }; course: { id: number; title: string }
  page_start: number; page_end: number; summary: string | null; key_points: string[]
  passages: { id: number; page: number; text: string }[]
  questions: QuestionItem[]
  rejected: (QuestionItem & { answer: string; reason: string; source_quote: string })[]
  prev_id: number | null; next_id: number | null
}
export type AnswerResult = {
  verdict: 'correct' | 'partial' | 'incorrect'; rating: number; feedback: string | null
  correct_index: number | null; answer: string; explanation: string | null
  source: { quote: string; section_id: number; section_title: string; passage_id: number | null; page: number; passage: string | null }
  next_due: string; interval_days: number
}
export type SectionStat = {
  section_id: number; title: string; chapter: string; reviews: number
  accuracy: number | null; retrievability: number | null; weakness: number | null
  questions?: number; seen?: number; lapses?: number; learners?: number
}
export type LearnerProgress = {
  totals: { questions: number; seen: number; due_now: number; reviews: number; accuracy: number | null; mature: number }
  sections: SectionStat[]; weak_topics: SectionStat[]
  timeline: { date: string; reviews: number; correct: number; accuracy: number | null }[]
  forecast: { day: number; cards: number }[]
}
export type CourseProgress = {
  sections: SectionStat[]; weak_topics: SectionStat[]
  learners: { learner_id: number; name: string; reviews: number; accuracy: number | null; seen: number; due_now: number
    weak_topics: { section_id: number; title: string; accuracy: number }[] }[]
}
export type Related = { id: number; page: number; section_id: number; title: string; snippet: string; score: number; method: 'embedding' | 'fulltext' }

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, init)
  if (r.status === 401 && !path.startsWith('/api/auth/')) {
    window.dispatchEvent(new Event('auth-expired'))
  }
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`
    try { msg = (await r.json()).detail ?? msg } catch { /* not json */ }
    throw new Error(msg)
  }
  return r.json()
}
const post = <T,>(path: string, body: unknown) =>
  req<T>(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

export const api = {
  me: () => req<User>('/api/auth/me'),
  login: (email: string, password: string) => post<User>('/api/auth/login', { email, password }),
  register: (name: string, email: string, password: string) => post<User>('/api/auth/register', { name, email, password }),
  logout: () => post('/api/auth/logout', {}),
  forgot: (email: string) => post<{ ok: boolean; message: string }>('/api/auth/forgot', { email }),
  resetPassword: (token: string, password: string) => post<User>('/api/auth/reset', { token, password }),
  resetLink: (id: number) => post<{ link: string; expires_minutes: number }>(`/api/learners/${id}/reset-link`, {}),
  users: () => req<User[]>('/api/learners'),
  setRole: (id: number, role: 'admin' | 'learner') =>
    req<User>(`/api/learners/${id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ role }) }),
  courses: () => req<CourseSummary[]>('/api/courses'),
  course: (id: number) => req<CourseDetail>(`/api/courses/${id}`),
  deleteCourse: (id: number) => req(`/api/courses/${id}`, { method: 'DELETE' }),
  regenerate: (id: number) => req(`/api/courses/${id}/regenerate`, { method: 'POST' }),
  upload: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return req<CourseSummary>('/api/courses', { method: 'POST', body: fd })
  },
  section: (id: number) => req<SectionDetail>(`/api/sections/${id}`),
  related: (passageId: number) => req<Related[]>(`/api/passages/${passageId}/related`),
  queue: (cid: number, opts: { sectionId?: number; newLimit?: number } = {}) =>
    req<{ items: QuestionItem[]; due: number; new: number; next_due?: string | null }>(
      `/api/me/courses/${cid}/queue?new_limit=${opts.newLimit ?? 10}` +
      (opts.sectionId ? `&section_id=${opts.sectionId}` : '')),
  answer: (body: { question_id: number; choice_index?: number; response?: string; self_rating?: number }) =>
    post<AnswerResult>('/api/me/answer', body),
  myProgress: (cid: number) => req<LearnerProgress>(`/api/me/courses/${cid}/progress`),
  learnerProgress: (lid: number, cid: number) => req<LearnerProgress>(`/api/learners/${lid}/courses/${cid}/progress`),
  courseProgress: (cid: number) => req<CourseProgress>(`/api/courses/${cid}/progress`),
}

export const pct = (x: number | null | undefined) => (x == null ? '—' : `${Math.round(x * 100)}%`)
