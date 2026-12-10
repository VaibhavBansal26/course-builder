"""Claude calls: lesson + question generation, quality check, short-answer grading.

Set FAKE_LLM=1 to run the whole app offline with a crude heuristic generator
(useful for UI work and tests; the output is not meant to be good).
"""
from __future__ import annotations

import os
import random
import re
from typing import Literal

import anthropic
from pydantic import BaseModel, Field

MODEL = os.environ.get("COURSE_MODEL", "claude-opus-5-5")
FAKE = os.environ.get("FAKE_LLM") == "1"
_client: anthropic.Anthropic | None = None


def client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


class LLMRefusal(RuntimeError):
    pass


# ---------- schemas ----------

class GenQuestion(BaseModel):
    kind: Literal["mcq", "short", "flashcard"]
    prompt: str = Field(description="The question (or flashcard front).")
    options: list[str] = Field(description="Exactly 4 options for mcq; empty list otherwise.")
    correct_index: int = Field(description="Index of the correct option for mcq; -1 otherwise.")
    answer: str = Field(description="The correct answer (or flashcard back), concise.")
    explanation: str = Field(description="One or two sentences on why, grounded in the source.")
    passage_number: int = Field(description="The [P#] number of the passage that supports the answer.")
    source_quote: str = Field(description="A verbatim span (max ~40 words) copied from that passage that supports the answer.")


class Lesson(BaseModel):
    summary: str = Field(description="Lesson summary of the section, 120-250 words, plain prose.")
    key_points: list[str] = Field(description="3-6 short takeaways.")
    questions: list[GenQuestion]


class Verdict(BaseModel):
    index: int
    verdict: Literal["accept", "reject"]
    reason: str = Field(description="Short reason; for rejects name the problem: ambiguous, not answerable from text, wrong answer, trivial, multiple correct options, etc.")


class QualityReport(BaseModel):
    verdicts: list[Verdict]


class Grade(BaseModel):
    verdict: Literal["correct", "partial", "incorrect"]
    feedback: str = Field(description="One or two sentences addressed to the learner.")


# ---------- prompts ----------

GEN_SYSTEM = """You turn a section of a manual or textbook into a short lesson and practice items for spaced repetition.

Write for a learner who has not read the section. Everything you write must come from the passages given; do not add outside facts.

Questions:
- Write {n_mcq} multiple-choice, {n_short} short-answer and {n_flash} flashcard items, covering the most important ideas rather than trivia (no questions about page layout, figure numbers, or the author).
- Each item must be answerable from a single passage, and you must cite it with passage_number plus a verbatim source_quote copied exactly from that passage.
- Multiple choice: exactly one defensible correct option; distractors plausible to someone who skimmed, and similar in length and form to the correct one.
- Short answer: the expected answer is a word, phrase or one sentence that a grader can check unambiguously.
- Flashcards: a term or prompt on the front, a crisp answer on the back.
- Each question must stand alone: do not say "according to the passage" or "in this section"."""

QC_SYSTEM = """You review practice questions generated from a textbook section, before learners see them.

For each question decide accept or reject. Reject when any of these holds:
- ambiguous: a careful reader could reasonably give a different answer, or more than one option is defensible;
- not answerable from the cited passage alone (needs outside knowledge or a different passage);
- the stated answer is wrong or only partly supported by the text;
- the source quote is not actually in the passage, or does not support the answer;
- trivial or about incidental details (formatting, figure numbers, the author).
Accept otherwise. Judge only against the passages given. Return one verdict per question index."""

GRADE_SYSTEM = """You grade a learner's short answer against a reference answer and the source passage.
Mark "correct" if it captures the essential meaning, even with different wording, minor spelling errors or extra harmless detail.
Mark "partial" if it is on the right track but missing a key element, and "incorrect" otherwise. Be brief and encouraging in the feedback."""


def _numbered(passages: list[str]) -> str:
    return "\n\n".join(f"[P{i}]\n{p}" for i, p in enumerate(passages, start=1))


def _parse(system: str, user: str, schema: type[BaseModel], effort: str, max_tokens: int = 16000):
    resp = client().beta.messages.parse(
        model=MODEL,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_format=schema,
        output_config={"effort": effort},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    if resp.stop_reason == "refusal":
        cat = getattr(resp.stop_details, "category", None) if resp.stop_details else None
        raise LLMRefusal(f"Model declined this section (category: {cat})")
    if resp.stop_reason == "max_tokens" or resp.parsed_output is None:
        raise RuntimeError(f"Could not get structured output (stop_reason={resp.stop_reason})")
    return resp.parsed_output


def question_counts(words: int) -> tuple[int, int, int]:
    if words < 250:
        return 1, 1, 2
    if words < 900:
        return 3, 2, 3
    return 4, 3, 4


# ---------- public API ----------

def generate_lesson(course: str, chapter: str, section: str, passages: list[str]) -> Lesson:
    words = sum(len(p.split()) for p in passages)
    n_mcq, n_short, n_flash = question_counts(words)
    if FAKE:
        return _fake_lesson(passages, n_mcq, n_short, n_flash)
    user = (
        f"Course: {course}\nChapter: {chapter}\nSection: {section}\n\n"
        f"<passages>\n{_numbered(passages)}\n</passages>"
    )
    system = GEN_SYSTEM.format(n_mcq=n_mcq, n_short=n_short, n_flash=n_flash)
    return _parse(system, user, Lesson, effort="medium")


def quality_check(passages: list[str], questions: list[GenQuestion]) -> list[Verdict]:
    if FAKE:
        return [Verdict(index=i, verdict="accept", reason="fake mode") for i in range(len(questions))]
    items = []
    for i, q in enumerate(questions):
        opts = "".join(f"\n   {chr(65 + j)}. {o}" for j, o in enumerate(q.options)) if q.kind == "mcq" else ""
        items.append(
            f"<question index=\"{i}\" kind=\"{q.kind}\" cites=\"P{q.passage_number}\">\n"
            f"Q: {q.prompt}{opts}\nStated answer: {q.answer}\nSource quote: \"{q.source_quote}\"\n</question>"
        )
    user = f"<passages>\n{_numbered(passages)}\n</passages>\n\n<questions>\n" + "\n".join(items) + "\n</questions>"
    report = _parse(QC_SYSTEM, user, QualityReport, effort="medium")
    by_idx = {v.index: v for v in report.verdicts}
    # A question the reviewer skipped is not trusted.
    return [by_idx.get(i, Verdict(index=i, verdict="reject", reason="no verdict from reviewer"))
            for i in range(len(questions))]


def grade_short_answer(prompt: str, reference: str, source: str, response: str) -> Grade:
    if FAKE:
        a, r = set(_words(response)), set(_words(reference))
        overlap = len(a & r) / max(1, len(r))
        v = "correct" if overlap >= 0.6 else "partial" if overlap >= 0.3 else "incorrect"
        return Grade(verdict=v, feedback=f"Reference answer: {reference}")
    user = (
        f"<source>\n{source}\n</source>\n\nQuestion: {prompt}\nReference answer: {reference}\n"
        f"Learner's answer: {response}"
    )
    return _parse(GRADE_SYSTEM, user, Grade, effort="low", max_tokens=4000)


# ---------- fake generator ----------

def _words(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", s.lower()) if len(w) > 2]


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if 8 <= len(s.split()) <= 40]


def _fake_lesson(passages: list[str], n_mcq: int, n_short: int, n_flash: int) -> Lesson:
    rng = random.Random(hash(passages[0]) if passages else 0)
    sents = [(i, s) for i, p in enumerate(passages, start=1) for s in _sentences(p)]
    all_text = " ".join(passages)
    summary = " ".join(s for _, s in sents[:5]) or all_text[:600]
    key_points = [s for _, s in sents[:4]]
    vocab = sorted({w for w in re.findall(r"\b[A-Za-z][a-z]{6,}\b", all_text)})
    qs: list[GenQuestion] = []
    rng.shuffle(sents)
    for kind, n in (("mcq", n_mcq), ("short", n_short), ("flashcard", n_flash)):
        for _ in range(n):
            if not sents:
                break
            pno, s = sents.pop()
            cands = [w for w in re.findall(r"\b[A-Za-z][a-z]{6,}\b", s)]
            if not cands:
                continue
            target = max(cands, key=len)
            cloze = s.replace(target, "_____", 1)
            opts, ci = [], -1
            if kind == "mcq":
                distract = [w for w in vocab if w.lower() != target.lower()]
                rng.shuffle(distract)
                opts = distract[:3] + [target]
                rng.shuffle(opts)
                ci = opts.index(target)
            qs.append(GenQuestion(
                kind=kind, prompt=f"Fill in the blank: {cloze}", options=opts, correct_index=ci,
                answer=target, explanation=s, passage_number=pno, source_quote=s,
            ))
    return Lesson(summary=summary, key_points=key_points, questions=qs)
