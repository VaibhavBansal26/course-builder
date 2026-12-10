# Course Builder

Upload a manual or textbook (PDF) and get a structured course: per-section lessons, multiple-choice
and short-answer quizzes, and flashcards. Every question cites the passage it came from and passes a
second-model quality check. Learners study with FSRS spaced repetition, and a progress view shows weak
topics per learner and per course.

## Run it

```bash
docker compose up -d                      # Postgres 17 + pgvector on localhost:5544
cd frontend && npm install && npm run build && cd ..
cd backend && uv sync
ant auth login                            # or: export ANTHROPIC_API_KEY=...
uv run uvicorn app.main:app --port 8710   # serves the API and the built UI
```

Open http://localhost:8710 and create an account. **The first account becomes the admin**; later
sign-ups are learners (an admin can promote them on the People page). Learners who studied before
login existed keep their history by signing up with the same name. For frontend development, run `npm run dev` in `frontend/`
(http://localhost:5180, proxies `/api` to port 8710).

`FAKE_LLM=1 uv run uvicorn ...` runs the whole app offline with a crude heuristic generator
instead of Claude, for UI work and tests. `uv run python smoke_test.py` exercises the full flow
(upload → generate → study → progress) against a running server: `uv run python smoke_test.py <base_url> <pdf>` (defaults to `samples/hydrology.pdf`). Tested on a real textbook chapter (FAA *Pilot's Handbook*, ch. 12, 26 pages): 13 sections, 101 questions, ~80 s.

Environment: `DATABASE_URL` (default `postgresql+psycopg://course:course@localhost:5544/coursebuilder`),
`COURSE_MODEL` (default `claude-opus-5-5`), `GEN_WORKERS` (parallel sections, default 4),
`COOKIE_SECURE=1` when served over HTTPS, `OCR_LANG` (Tesseract languages, default `eng`, e.g. `eng+deu`),
`OCR_DPI` (default 300), `APP_URL` (base of reset links, default `http://localhost:8710`),
`SMTP_HOST` / `SMTP_PORT` (587) / `SMTP_USER` / `SMTP_PASSWORD` / `SMTP_FROM` / `SMTP_STARTTLS` (1) to email reset links,
`TRUST_PROXY=1` behind a reverse proxy that sets `X-Forwarded-For`, `RATE_LIMITS=0` to turn limits off, `EMBEDDINGS=0` to turn embeddings off, `EMBED_MODEL` (any 384-d fastembed model).

Requirements beyond `uv sync`: Docker (Postgres + pgvector) and, for scanned PDFs, Tesseract
(`brew install tesseract`). The embedding model (~130 MB) downloads on first start.

## How it works

| Step | Where | What happens |
|---|---|---|
| Ingestion | `backend/app/ingest.py` | PyMuPDF extracts text blocks with font sizes, drops running headers/footers, figure labels, captions and rotated text, and splits into chapters/sections using the PDF outline. Accessibility tag trees posing as outlines are ignored; then headings come from font styles (short bold/large lines followed by prose); failing that, fixed page windows. Tiny sections merge, huge ones split. Sections are cut into ~160-word passages. |
| Lessons + questions | `backend/app/llm.py` `generate_lesson` | One structured-output call per section returns a summary, key points and MCQ / short-answer / flashcard items. Each item cites a passage number and a verbatim quote. Multiple-choice options are shuffled on save (models tend to put the right answer first). |
| Quality check | `backend/app/pipeline.py`, `llm.quality_check` | Deterministic checks first (the quote must appear verbatim in the section; MCQs well-formed, no duplicate options), then a second Claude pass rejects ambiguous, unanswerable, wrong or trivial items. Rejected items are kept with their reason (visible on the lesson's “Rejected” tab) but never shown to learners. |
| Spaced repetition | `backend/app/srs.py` | FSRS (`fsrs` package, 90% target retention). A per-learner card is created on first answer. MCQ: right → Good, wrong → Again. Short answers are graded by Claude: correct → Good, partial → Hard, incorrect → Again. Flashcards are self-rated (Again/Hard/Good/Easy). |
| Progress | `main.py` progress endpoints | Per section: accuracy (30 days), current FSRS recall probability, lapses. Weakness = 0.6·(1−accuracy) + 0.4·(1−recall). Course view aggregates across learners. |
| OCR | `backend/app/ingest.py` | Pages with no text layer but a large image are read with Tesseract through PyMuPDF. OCR font sizes are clustered to find headings, and gibberish from diagrams is dropped; scans without consistent headings fall back to page-range sections. |
| Related passages | `backend/app/embeddings.py`, `GET /api/passages/{id}/related` | Passages are embedded locally (fastembed, `BAAI/bge-small-en-v1.5`, 384-d, no API key) and stored in a pgvector column with an HNSW index; related = nearest neighbours by cosine distance. Passages without a vector fall back to Postgres full-text search. Existing passages are backfilled on startup. |
| Accounts | `backend/app/auth.py` | Email + password (scrypt), server-side sessions in an httpOnly cookie (30 days). Admins upload/delete courses, see rejected questions, everyone's progress, and manage roles; learners study and see their own progress. |
| Password reset | `backend/app/auth.py` | "Forgot password?" emails a single-use link valid for 60 minutes (only its hash is stored). Without `SMTP_HOST` the link is written to the server log, and admins can make a link for anyone on the People page. Resetting signs the account out everywhere. The response is the same whether or not the email has an account. |
| Rate limits | `backend/app/ratelimit.py` | Login: 5 wrong passwords per email per IP and 20 per email in 15 min, 30 attempts per IP. Sign-up 10/hour per IP; reset requests 5 per IP per 15 min and 3 per email per hour; reset submissions 10 per IP per 15 min. Over the limit returns 429 with `Retry-After`. |

Tables: `learners` (accounts), `auth_sessions`, `courses`, `chapters`, `sections`, `passages`, `questions`, `learner_cards`
(per-learner FSRS state + due date), `reviews` (append-only review history).

## Database migrations

The schema is managed with Alembic (`backend/migrations`); the server runs `upgrade head` on start.
A database created before migrations existed is stamped at the baseline (`0001`) first.

```bash
cd backend
uv run alembic revision --autogenerate -m "describe the change"   # after editing app/db.py
uv run alembic upgrade head
uv run alembic check          # models and database agree
```

## Known limits

- OCR quality depends on the scan; headings on scanned pages are estimated from glyph sizes, so
  structure can be coarser than for digital PDFs.
- No email verification. Rate-limit counters are kept in memory: they reset on restart and
  aren't shared if you run several server processes.
- Daily charts bucket reviews by UTC date.
