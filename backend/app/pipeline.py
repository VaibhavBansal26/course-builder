"""Background job: parse a PDF into a course, then generate and vet lessons per section."""
from __future__ import annotations

import logging
import os
import random
import re
from concurrent.futures import ThreadPoolExecutor, as_completed

from sqlalchemy import select

from . import embeddings, llm
from .db import Chapter, Course, Passage, Question, SessionLocal, Section
from .ingest import parse_pdf, passages_for

log = logging.getLogger("pipeline")
WORKERS = int(os.environ.get("GEN_WORKERS", "4"))


def _n(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def shuffle_options(options: list[str], correct_index: int) -> tuple[list[str], int]:
    """Models tend to put the right answer first; randomise its position."""
    order = list(range(len(options)))
    random.shuffle(order)
    return [options[i] for i in order], order.index(correct_index)


def _set_status(course_id: int, status: str, detail: str | None = None) -> None:
    with SessionLocal.begin() as db:
        c = db.get(Course, course_id)
        c.status, c.status_detail = status, detail


def ingest_course(course_id: int, pdf_path: str) -> None:
    try:
        _set_status(course_id, "parsing")
        title, pages, chapters, ocr_pages = parse_pdf(pdf_path)
        with SessionLocal.begin() as db:
            course = db.get(Course, course_id)
            course.page_count = pages
            course.ocr_pages = ocr_pages
            if title and course.title == os.path.splitext(course.filename)[0]:
                course.title = title[:300]
            for ci, ch in enumerate(chapters):
                chapter = Chapter(course_id=course_id, position=ci, title=ch.title[:300])
                db.add(chapter)
                for si, sec in enumerate(ch.sections):
                    section = Section(
                        chapter=chapter, position=si, title=sec.title[:300],
                        page_start=sec.blocks[0].page, page_end=sec.blocks[-1].page,
                        text="\n\n".join(b.text for b in sec.blocks),
                    )
                    db.add(section)
                    for pi, p in enumerate(passages_for(sec)):
                        db.add(Passage(section=section, position=pi, page=p.page, text=p.text))
        try:  # embeddings power "related passages"; a failure here must not block the course
            embeddings.embed_missing(course_id)
        except Exception:  # noqa: BLE001
            log.exception("embedding failed; related passages will use full-text search")
        generate_course(course_id)
    except Exception as e:  # noqa: BLE001 - surface any failure to the UI
        log.exception("ingest failed")
        _set_status(course_id, "failed", str(e)[:2000])
    finally:
        try:
            os.remove(pdf_path)
        except OSError:
            pass


def generate_course(course_id: int, only_missing: bool = False) -> None:
    with SessionLocal() as db:
        course = db.get(Course, course_id)
        q = select(Section.id).join(Chapter).where(Chapter.course_id == course_id)
        if only_missing:
            q = q.where(Section.summary.is_(None))
        section_ids = list(db.scalars(q.order_by(Chapter.position, Section.position)))
        course_title = course.title
    total = len(section_ids)
    done, failures = 0, []
    _set_status(course_id, "generating", f"0/{total} sections")
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futs = {pool.submit(generate_section, sid, course_title): sid for sid in section_ids}
        for f in as_completed(futs):
            done += 1
            try:
                f.result()
            except Exception as e:  # noqa: BLE001
                log.exception("section %s failed", futs[f])
                failures.append(f"section {futs[f]}: {e}")
            _set_status(course_id, "generating", f"{done}/{total} sections")
    if failures and len(failures) == total:
        _set_status(course_id, "failed", "; ".join(failures)[:2000])
    else:
        detail = f"{len(failures)} section(s) failed: " + "; ".join(failures)[:1500] if failures else None
        _set_status(course_id, "ready", detail)


def generate_section(section_id: int, course_title: str) -> None:
    with SessionLocal() as db:
        sec = db.get(Section, section_id)
        passages = list(sec.passages)
        texts = [p.text for p in passages]
        chapter_title, section_title = sec.chapter.title, sec.title

    lesson = llm.generate_lesson(course_title, chapter_title, section_title, texts)

    # Deterministic checks first: citation must exist and be verbatim; MCQ must be well-formed.
    pre_reject: dict[int, str] = {}
    resolved_passage: dict[int, int] = {}
    for i, q in enumerate(lesson.questions):
        quote = _n(q.source_quote)
        idx = q.passage_number - 1
        if 0 <= idx < len(texts) and quote and quote in _n(texts[idx]):
            resolved_passage[i] = idx
        else:
            hit = next((j for j, t in enumerate(texts) if quote and quote in _n(t)), None)
            if hit is None:
                pre_reject[i] = "source quote not found verbatim in the section text"
            else:
                resolved_passage[i] = hit
        if q.kind == "mcq":
            opts = [_n(o) for o in q.options]
            if len(q.options) < 3 or not (0 <= q.correct_index < len(q.options)):
                pre_reject[i] = "malformed multiple-choice options"
            elif len(set(opts)) != len(opts):
                pre_reject[i] = "duplicate options"

    to_check = [i for i in range(len(lesson.questions)) if i not in pre_reject]
    verdicts = {}
    if to_check:
        vs = llm.quality_check(texts, [lesson.questions[i] for i in to_check])
        verdicts = {to_check[v_i]: v for v_i, v in enumerate(vs)}

    with SessionLocal.begin() as db:
        sec = db.get(Section, section_id)
        sec.summary = lesson.summary
        sec.key_points = lesson.key_points
        for old in db.scalars(select(Question).where(Question.section_id == section_id)):
            db.delete(old)
        for i, q in enumerate(lesson.questions):
            if i in pre_reject:
                status, reason = "rejected", pre_reject[i]
            else:
                v = verdicts[i]
                status = "accepted" if v.verdict == "accept" else "rejected"
                reason = None if status == "accepted" else v.reason
            p_idx = resolved_passage.get(i)
            options, correct = (shuffle_options(q.options, q.correct_index) if q.kind == "mcq"
                                and 0 <= q.correct_index < len(q.options) else (q.options, q.correct_index))
            db.add(Question(
                section_id=section_id,
                passage_id=passages[p_idx].id if p_idx is not None else None,
                kind=q.kind, prompt=q.prompt,
                options=options if q.kind == "mcq" else None,
                correct_index=correct if q.kind == "mcq" else None,
                answer=q.answer, explanation=q.explanation, source_quote=q.source_quote,
                status=status, reject_reason=reason,
            ))
