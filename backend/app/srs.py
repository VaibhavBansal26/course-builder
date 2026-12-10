"""Spaced repetition with FSRS (the `fsrs` package)."""
from __future__ import annotations

from datetime import datetime

from fsrs import Card, Rating, Scheduler

scheduler = Scheduler(desired_retention=0.9)


def new_card() -> Card:
    return Card()


def load(d: dict) -> Card:
    return Card.from_dict(d)


def review(card_dict: dict | None, rating: int, now: datetime) -> tuple[dict, datetime, float | None]:
    """Apply one review. Returns (new card dict, next due, retrievability before review)."""
    card = load(card_dict) if card_dict else new_card()
    r_before = scheduler.get_card_retrievability(card, now) if card.last_review else None
    card, _log = scheduler.review_card(card, Rating(rating), review_datetime=now)
    return card.to_dict(), card.due, r_before


def retrievability(card_dict: dict, now: datetime) -> float:
    return scheduler.get_card_retrievability(load(card_dict), now)


def rating_for(kind: str, verdict: str, self_rating: int | None) -> int:
    """Map an answer to an FSRS rating. Wrong answers always reset to Again."""
    if kind == "flashcard":
        return max(1, min(4, self_rating or 1))
    if verdict == "incorrect":
        return int(Rating.Again)
    if verdict == "partial":
        return int(Rating.Hard)
    # Correct: the learner may optionally say it was easy (or hard).
    if self_rating in (int(Rating.Hard), int(Rating.Easy)):
        return self_rating
    return int(Rating.Good)
