"""One-off: randomise the correct-answer position of existing multiple-choice questions."""
from sqlalchemy import select

from app.db import Question, SessionLocal
from app.pipeline import shuffle_options

with SessionLocal.begin() as db:
    n = 0
    for q in db.scalars(select(Question).where(Question.kind == "mcq")):
        if q.options and q.correct_index is not None and 0 <= q.correct_index < len(q.options):
            q.options, q.correct_index = shuffle_options(list(q.options), q.correct_index)
            n += 1
print(f"reshuffled {n} questions")
