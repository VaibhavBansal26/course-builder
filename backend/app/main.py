from __future__ import annotations

import html
import logging
import os
import re
import tempfile
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from . import embeddings, llm, srs
from .auth import create_reset_link, current_user, require_admin, router as auth_router, user_out
from .db import (
    Chapter, Course, Learner, LearnerCard, Passage, Question, Review, Section,
    SessionLocal, init_db, utcnow,
)
from .pipeline import generate_course, ingest_course

logging.basicConfig(level=logging.INFO)
app = FastAPI(title="Course Builder")
app.include_router(auth_router)


@app.on_event("startup")
def _startup() -> None:
    init_db()
    embeddings.backfill_in_background()


def get_db():
    with SessionLocal() as db:
        yield db


# ---------------- learners ----------------

class RoleIn(BaseModel):
    role: str


@app.get("/api/learners")
def list_learners(db: Session = Depends(get_db), _: Learner = Depends(require_admin)):
    return [{**user_out(l), "can_sign_in": bool(l.password_hash)}
            for l in db.scalars(select(Learner).order_by(Learner.name))]


@app.patch("/api/learners/{lid}")
def set_role(lid: int, body: RoleIn, db: Session = Depends(get_db), admin: Learner = Depends(require_admin)):
    if body.role not in ("admin", "learner"):
        raise HTTPException(400, "role must be admin or learner")
    l = _learner(db, lid)
    if l.id == admin.id and body.role != "admin":
        raise HTTPException(400, "You can't remove your own admin role")
    l.role = body.role
    db.commit()
    return user_out(l)


@app.post("/api/learners/{lid}/reset-link")
def admin_reset_link(lid: int, db: Session = Depends(get_db), _: Learner = Depends(require_admin)):
    """For when email isn't set up: an admin makes a one-time link and passes it on."""
    l = _learner(db, lid)
    if not l.password_hash:
        raise HTTPException(400, "This learner has no account yet; they can sign up with their name.")
    return {"link": create_reset_link(db, l), "expires_minutes": 60}


# ---------------- courses ----------------

def _course_out(c: Course, counts: dict | None = None):
    return {
        "id": c.id, "title": c.title, "filename": c.filename, "status": c.status,
        "status_detail": c.status_detail, "page_count": c.page_count, "ocr_pages": c.ocr_pages,
        "created_at": c.created_at.isoformat(), **(counts or {}),
    }


@app.post("/api/courses")
async def upload_course(bg: BackgroundTasks, file: UploadFile = File(...), db: Session = Depends(get_db),
                        _: Learner = Depends(require_admin)):
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "Please upload a PDF")
    fd, path = tempfile.mkstemp(suffix=".pdf")
    with os.fdopen(fd, "wb") as f:
        while chunk := await file.read(1 << 20):
            f.write(chunk)
    c = Course(title=Path(file.filename).stem, filename=file.filename, status="pending")
    db.add(c)
    db.commit()
    bg.add_task(ingest_course, c.id, path)
    return _course_out(c)


@app.get("/api/courses")
def list_courses(db: Session = Depends(get_db), _: Learner = Depends(current_user)):
    sec_counts = dict(db.execute(
        select(Chapter.course_id, func.count(Section.id)).join(Section).group_by(Chapter.course_id)
    ).all())
    q_counts = dict(db.execute(
        select(Chapter.course_id, func.count(Question.id))
        .join(Section, Section.chapter_id == Chapter.id).join(Question, Question.section_id == Section.id)
        .where(Question.status == "accepted").group_by(Chapter.course_id)
    ).all())
    return [
        _course_out(c, {"sections": sec_counts.get(c.id, 0), "questions": q_counts.get(c.id, 0)})
        for c in db.scalars(select(Course).order_by(Course.created_at.desc()))
    ]


@app.get("/api/courses/{course_id}")
def get_course(course_id: int, db: Session = Depends(get_db), _: Learner = Depends(current_user)):
    c = db.get(Course, course_id)
    if not c:
        raise HTTPException(404)
    qstats = defaultdict(Counter)
    for sid, status in db.execute(
        select(Question.section_id, Question.status).join(Section).join(Chapter).where(Chapter.course_id == course_id)
    ):
        qstats[sid][status] += 1
    return {
        **_course_out(c),
        "chapters": [
            {
                "id": ch.id, "title": ch.title,
                "sections": [
                    {
                        "id": s.id, "title": s.title, "page_start": s.page_start, "page_end": s.page_end,
                        "has_lesson": s.summary is not None,
                        "accepted": qstats[s.id]["accepted"], "rejected": qstats[s.id]["rejected"],
                    }
                    for s in ch.sections
                ],
            }
            for ch in c.chapters
        ],
    }


@app.delete("/api/courses/{course_id}")
def delete_course(course_id: int, db: Session = Depends(get_db), _: Learner = Depends(require_admin)):
    c = db.get(Course, course_id)
    if not c:
        raise HTTPException(404)
    db.delete(c)
    db.commit()
    return {"ok": True}


@app.post("/api/courses/{course_id}/regenerate")
def regenerate(course_id: int, bg: BackgroundTasks, only_missing: bool = True, db: Session = Depends(get_db),
               _: Learner = Depends(require_admin)):
    c = db.get(Course, course_id)
    if not c:
        raise HTTPException(404)
    if c.status in ("parsing", "generating"):
        raise HTTPException(409, "Course is still processing")
    bg.add_task(generate_course, course_id, only_missing)
    return {"ok": True}


# ---------------- sections / lessons ----------------

def _q_public(q: Question):
    out = {"id": q.id, "kind": q.kind, "prompt": q.prompt, "options": q.options, "section_id": q.section_id}
    if q.kind == "flashcard":  # self-graded, so the back is shown before rating
        out["answer"] = q.answer
    return out


@app.get("/api/sections/{section_id}")
def get_section(section_id: int, db: Session = Depends(get_db), user: Learner = Depends(current_user)):
    s = db.get(Section, section_id)
    if not s:
        raise HTTPException(404)
    ch = s.chapter
    siblings = [(c2.id, sec.id) for c2 in ch.course.chapters for sec in c2.sections]
    idx = [sid for _, sid in siblings].index(s.id)
    qs = db.scalars(select(Question).where(Question.section_id == s.id).order_by(Question.id)).all()
    return {
        "id": s.id, "title": s.title, "chapter": {"id": ch.id, "title": ch.title},
        "course": {"id": ch.course.id, "title": ch.course.title},
        "page_start": s.page_start, "page_end": s.page_end,
        "summary": s.summary, "key_points": s.key_points or [],
        "passages": [{"id": p.id, "page": p.page, "text": p.text} for p in s.passages],
        "questions": [_q_public(q) for q in qs if q.status == "accepted"],
        "rejected": [
            {**_q_public(q), "answer": q.answer, "reason": q.reject_reason, "source_quote": q.source_quote}
            for q in qs if q.status == "rejected" and user.role == "admin"
        ],
        "prev_id": siblings[idx - 1][1] if idx > 0 else None,
        "next_id": siblings[idx + 1][1] if idx + 1 < len(siblings) else None,
    }


_STOP = set("""a an the and or of to in on for with by is are was were be been being as at from that this these those
it its into than then there their they them which who whom what when where while can could should would may might
will shall not no yes also such each other more most some any all only very""".split())


@app.get("/api/passages/{passage_id}/related")
def related_passages(passage_id: int, limit: int = 5, db: Session = Depends(get_db),
                     _: Learner = Depends(current_user)):
    """Related passages elsewhere in the same course: nearest neighbours by embedding (pgvector),
    or Postgres full-text search for passages that have no embedding yet."""
    p = db.get(Passage, passage_id)
    if not p:
        raise HTTPException(404)
    course_id = p.section.chapter.course_id
    if p.embedding is not None:
        rows = db.execute(text("""
            SELECT ps.id, ps.page, s.id AS section_id, s.title, ps.text,
                   1 - (ps.embedding <=> src.embedding) AS score
            FROM passages ps JOIN sections s ON s.id = ps.section_id JOIN chapters c ON c.id = s.chapter_id,
                 (SELECT embedding FROM passages WHERE id = :pid) src
            WHERE c.course_id = :cid AND ps.section_id <> :sid AND ps.embedding IS NOT NULL
            ORDER BY ps.embedding <=> src.embedding LIMIT :lim
        """), {"pid": p.id, "cid": course_id, "sid": p.section_id, "lim": limit}).mappings().all()
        out = []
        for r in rows:
            words = r["text"].split()
            snippet = html.escape(" ".join(words[:40]))
            out.append({"id": r["id"], "page": r["page"], "section_id": r["section_id"], "title": r["title"],
                        "snippet": snippet, "score": round(float(r["score"]), 3), "method": "embedding"})
        return out

    words = [w for w in re.findall(r"[a-z]{4,}", p.text.lower()) if w not in _STOP]
    terms = [w for w, _ in Counter(words).most_common(10)]
    if not terms:
        return []
    rows = db.execute(text("""
        SELECT ps.id, ps.page, s.id AS section_id, s.title,
               ts_headline('english', ps.text, q, 'MaxWords=40,MinWords=20,StartSel=\x02,StopSel=\x03') AS snippet,
               ts_rank(to_tsvector('english', ps.text), q) AS score
        FROM passages ps JOIN sections s ON s.id = ps.section_id JOIN chapters c ON c.id = s.chapter_id,
             to_tsquery('english', :q) q
        WHERE c.course_id = :cid AND ps.section_id <> :sid AND to_tsvector('english', ps.text) @@ q
        ORDER BY score DESC LIMIT :lim
    """), {"q": " | ".join(terms), "cid": course_id, "sid": p.section_id, "lim": limit}).mappings().all()
    def safe(snippet: str) -> str:  # escape PDF text, then turn the match markers into <b>
        return html.escape(snippet).replace("\x02", "<b>").replace("\x03", "</b>")
    return [{**dict(r), "snippet": safe(r["snippet"]), "score": round(float(r["score"]), 3), "method": "fulltext"}
            for r in rows]


# ---------------- study ----------------

def _learner(db: Session, lid: int) -> Learner:
    l = db.get(Learner, lid)
    if not l:
        raise HTTPException(404, "learner not found")
    return l


def _course_questions(course_id: int):
    return (
        select(Question).join(Section).join(Chapter)
        .where(Chapter.course_id == course_id, Question.status == "accepted")
    )


@app.get("/api/me/courses/{course_id}/queue")
def study_queue(course_id: int, new_limit: int = 10, section_id: int | None = None,
                db: Session = Depends(get_db), user: Learner = Depends(current_user)):
    """Due cards first (most overdue first), then up to `new_limit` unseen cards in course order.
    With section_id: every accepted question of that section (lesson quiz)."""
    lid = user.id
    now = utcnow()
    if section_id:
        qs = db.scalars(select(Question).where(Question.section_id == section_id, Question.status == "accepted")
                        .order_by(Question.id)).all()
        return {"items": [_q_public(q) for q in qs], "due": 0, "new": len(qs)}

    due_rows = db.execute(
        _course_questions(course_id).add_columns(LearnerCard.due)
        .join(LearnerCard, (LearnerCard.question_id == Question.id) & (LearnerCard.learner_id == lid))
        .where(LearnerCard.due <= now).order_by(LearnerCard.due)
    ).all()
    seen = select(LearnerCard.question_id).where(LearnerCard.learner_id == lid)
    new_qs = db.scalars(
        _course_questions(course_id).where(Question.id.not_in(seen))
        .order_by(Chapter.position, Section.position, Question.id).limit(new_limit)
    ).all()
    items = [{**_q_public(q), "state": "due"} for q, _ in due_rows] + [{**_q_public(q), "state": "new"} for q in new_qs]
    next_due = db.scalar(
        select(func.min(LearnerCard.due)).join(Question).join(Section).join(Chapter)
        .where(LearnerCard.learner_id == lid, Chapter.course_id == course_id, LearnerCard.due > now)
    )
    return {"items": items, "due": len(due_rows), "new": len(new_qs),
            "next_due": next_due.isoformat() if next_due else None}


class AnswerIn(BaseModel):
    question_id: int
    choice_index: int | None = None  # mcq
    response: str | None = None      # short answer
    self_rating: int | None = None   # flashcards (1-4); optional Hard/Easy on correct answers


@app.post("/api/me/answer")
def answer(body: AnswerIn, db: Session = Depends(get_db), user: Learner = Depends(current_user)):
    lid = user.id
    q = db.get(Question, body.question_id)
    if not q or q.status != "accepted":
        raise HTTPException(404, "question not found")
    feedback = None
    if q.kind == "mcq":
        if body.choice_index is None:
            raise HTTPException(400, "choice_index required")
        verdict = "correct" if body.choice_index == q.correct_index else "incorrect"
        response = q.options[body.choice_index] if 0 <= body.choice_index < len(q.options) else None
    elif q.kind == "short":
        response = (body.response or "").strip()
        if not response:
            verdict, feedback = "incorrect", "No answer given."
        else:
            g = llm.grade_short_answer(q.prompt, q.answer, q.passage.text if q.passage else q.source_quote, response)
            verdict, feedback = g.verdict, g.feedback
    else:  # flashcard: self-graded
        if body.self_rating is None:
            raise HTTPException(400, "self_rating required for flashcards")
        response = None
        verdict = "incorrect" if body.self_rating == 1 else "correct"

    rating = srs.rating_for(q.kind, verdict, body.self_rating)
    now = utcnow()
    card = db.scalar(select(LearnerCard).where(LearnerCard.learner_id == lid, LearnerCard.question_id == q.id))
    new_state, due, r_before = srs.review(card.fsrs_card if card else None, rating, now)
    if not card:
        card = LearnerCard(learner_id=lid, question_id=q.id, lapses=0, reps=0)
        db.add(card)
    card.fsrs_card, card.due = new_state, due
    card.reps += 1
    card.lapses += rating == 1
    db.add(Review(learner_id=lid, question_id=q.id, reviewed_at=now, response=response,
                  correct=verdict == "correct", rating=rating, retrievability_before=r_before, due_after=due))
    db.commit()
    return {
        "verdict": verdict, "rating": rating, "feedback": feedback,
        "correct_index": q.correct_index, "answer": q.answer, "explanation": q.explanation,
        "source": {
            "quote": q.source_quote, "section_id": q.section_id, "section_title": q.section.title,
            "passage_id": q.passage_id, "page": q.passage.page if q.passage else q.section.page_start,
            "passage": q.passage.text if q.passage else None,
        },
        "next_due": due.isoformat(),
        "interval_days": round((due - now).total_seconds() / 86400, 2),
    }


# ---------------- progress ----------------

def _section_rows(db: Session, course_id: int):
    return db.execute(
        select(Section.id, Section.title, Chapter.title, Chapter.position, Section.position)
        .join(Chapter).where(Chapter.course_id == course_id).order_by(Chapter.position, Section.position)
    ).all()


def _weakness(acc: float | None, ret: float | None) -> float:
    a = acc if acc is not None else 1.0
    r = ret if ret is not None else 1.0
    return round(0.6 * (1 - a) + 0.4 * (1 - r), 3)


@app.get("/api/me/courses/{course_id}/progress")
def my_progress(course_id: int, days: int = 30, db: Session = Depends(get_db), user: Learner = Depends(current_user)):
    return learner_progress_for(db, user.id, course_id, days)


@app.get("/api/learners/{lid}/courses/{course_id}/progress")
def learner_progress(lid: int, course_id: int, days: int = 30, db: Session = Depends(get_db),
                     _: Learner = Depends(require_admin)):
    _learner(db, lid)
    return learner_progress_for(db, lid, course_id, days)


def learner_progress_for(db: Session, lid: int, course_id: int, days: int):
    now = utcnow()
    since = now - timedelta(days=days)
    sections = _section_rows(db, course_id)
    q_by_sec = Counter(db.scalars(_course_questions(course_id).with_only_columns(Question.section_id)))

    reviews = db.execute(
        select(Review.reviewed_at, Review.correct, Question.section_id)
        .join(Question).join(Section).join(Chapter)
        .where(Review.learner_id == lid, Chapter.course_id == course_id, Review.reviewed_at >= since)
    ).all()
    cards = db.execute(
        select(LearnerCard.fsrs_card, LearnerCard.due, LearnerCard.lapses, Question.section_id)
        .join(Question).join(Section).join(Chapter)
        .where(LearnerCard.learner_id == lid, Chapter.course_id == course_id, Question.status == "accepted")
    ).all()

    sec_stats = defaultdict(lambda: {"reviews": 0, "correct": 0, "ret": [], "lapses": 0, "seen": 0})
    for _, correct, sid in reviews:
        sec_stats[sid]["reviews"] += 1
        sec_stats[sid]["correct"] += correct
    forecast = Counter()
    for fc, due, lapses, sid in cards:
        st = sec_stats[sid]
        st["seen"] += 1
        st["lapses"] += lapses
        st["ret"].append(srs.retrievability(fc, now))
        d = max(0, (due - now).days) if due > now else 0
        if d < 14:
            forecast[d] += 1

    out_secs = []
    for sid, title, ch_title, _, _ in sections:
        st = sec_stats[sid]
        acc = st["correct"] / st["reviews"] if st["reviews"] else None
        ret = sum(st["ret"]) / len(st["ret"]) if st["ret"] else None
        out_secs.append({
            "section_id": sid, "title": title, "chapter": ch_title, "questions": q_by_sec.get(sid, 0),
            "seen": st["seen"], "reviews": st["reviews"], "accuracy": acc, "retrievability": ret,
            "lapses": st["lapses"], "weakness": _weakness(acc, ret) if st["reviews"] else None,
        })
    weak = sorted([s for s in out_secs if s["reviews"] >= 2], key=lambda s: -s["weakness"])[:5]

    daily = defaultdict(lambda: {"reviews": 0, "correct": 0})
    for at, correct, _ in reviews:
        k = at.date().isoformat()
        daily[k]["reviews"] += 1
        daily[k]["correct"] += correct
    timeline = []
    for i in range(days - 1, -1, -1):
        k = (now - timedelta(days=i)).date().isoformat()
        d = daily.get(k, {"reviews": 0, "correct": 0})
        timeline.append({"date": k, **d, "accuracy": d["correct"] / d["reviews"] if d["reviews"] else None})

    total_q = sum(q_by_sec.values())
    return {
        "totals": {
            "questions": total_q, "seen": len(cards),
            "due_now": sum(1 for c in cards if c.due <= now),
            "reviews": len(reviews),
            "accuracy": sum(r.correct for r in reviews) / len(reviews) if reviews else None,
            "mature": sum(1 for c in cards if (c.fsrs_card.get("stability") or 0) >= 21),
        },
        "sections": out_secs, "weak_topics": weak, "timeline": timeline,
        "forecast": [{"day": d, "cards": forecast.get(d, 0)} for d in range(14)],
    }


@app.get("/api/courses/{course_id}/progress")
def course_progress(course_id: int, days: int = 30, db: Session = Depends(get_db),
                    _: Learner = Depends(require_admin)):
    """Aggregate across all learners: which topics the cohort finds hard."""
    if not db.get(Course, course_id):
        raise HTTPException(404)
    now = utcnow()
    since = now - timedelta(days=days)
    sections = _section_rows(db, course_id)
    rows = db.execute(
        select(Review.learner_id, Review.correct, Question.section_id, Learner.name)
        .join(Question).join(Section).join(Chapter).join(Learner, Learner.id == Review.learner_id)
        .where(Chapter.course_id == course_id, Review.reviewed_at >= since)
    ).all()
    cards = db.execute(
        select(LearnerCard.learner_id, LearnerCard.fsrs_card, LearnerCard.due, Question.section_id)
        .join(Question).join(Section).join(Chapter)
        .where(Chapter.course_id == course_id, Question.status == "accepted")
    ).all()

    sec = defaultdict(lambda: {"reviews": 0, "correct": 0, "learners": set(), "ret": []})
    learners = defaultdict(lambda: {"name": "", "reviews": 0, "correct": 0, "due_now": 0, "seen": 0,
                                    "sec": defaultdict(lambda: [0, 0])})
    for lid, correct, sid, name in rows:
        sec[sid]["reviews"] += 1
        sec[sid]["correct"] += correct
        sec[sid]["learners"].add(lid)
        L = learners[lid]
        L["name"] = name
        L["reviews"] += 1
        L["correct"] += correct
        L["sec"][sid][0] += 1
        L["sec"][sid][1] += correct
    for lid, fc, due, sid in cards:
        sec[sid]["ret"].append(srs.retrievability(fc, now))
        learners[lid]["seen"] += 1
        learners[lid]["due_now"] += due <= now
    names = dict(db.execute(select(Learner.id, Learner.name)).all())
    title_of = {sid: t for sid, t, *_ in sections}

    out_secs = []
    for sid, title, ch_title, _, _ in sections:
        s = sec[sid]
        acc = s["correct"] / s["reviews"] if s["reviews"] else None
        ret = sum(s["ret"]) / len(s["ret"]) if s["ret"] else None
        out_secs.append({"section_id": sid, "title": title, "chapter": ch_title, "reviews": s["reviews"],
                         "learners": len(s["learners"]), "accuracy": acc, "retrievability": ret,
                         "weakness": _weakness(acc, ret) if s["reviews"] else None})
    out_learners = []
    for lid, L in learners.items():
        weakest = sorted(((c / n, sid) for sid, (n, c) in L["sec"].items() if n >= 2))[:3]
        out_learners.append({
            "learner_id": lid, "name": L["name"] or names.get(lid, "?"), "reviews": L["reviews"],
            "accuracy": L["correct"] / L["reviews"] if L["reviews"] else None,
            "seen": L["seen"], "due_now": L["due_now"],
            "weak_topics": [{"section_id": sid, "title": title_of.get(sid), "accuracy": a} for a, sid in weakest],
        })
    return {
        "sections": out_secs,
        "weak_topics": sorted([s for s in out_secs if s["reviews"] >= 3], key=lambda s: -s["weakness"])[:5],
        "learners": sorted(out_learners, key=lambda l: l["name"]),
    }


# ---------------- frontend ----------------

DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        return FileResponse(DIST / "index.html")
