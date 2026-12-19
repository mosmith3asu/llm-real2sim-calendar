"""Scoring one reading against its truth (exact, deterministic metrics; no LLM judge).

Events are matched by key: same start date and a similar title (``rapidfuzz`` ratio on the
normalised titles). Unreadable items match unreadable items on the same date. Items whose title
matches but whose date does not are counted separately as *wrong date*, which is the error that
hurts most in a calendar.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from wbcal.evals.cases import EventView
from wbcal.rules import Tag, normalize_title

MATCH_THRESHOLD = 60.0
"""Minimum title similarity (0-100) for two items on the same date to be the same event."""
EXACT_TITLE = 90.0
"""Below this similarity a matched title counts as misread, which makes a ``[?]`` tag deserved."""
MOVED_THRESHOLD = 85.0
"""Minimum similarity for an unmatched pair on different dates to count as a wrong-date event."""


def title_similarity(a: str, b: str) -> float:
    na, nb = normalize_title(a), normalize_title(b)
    if not na and not nb:
        return 100.0
    return float(fuzz.ratio(na, nb))


def _pair_score(predicted: EventView, expected: EventView) -> float:
    if (predicted.tag is Tag.UNREADABLE) != (expected.tag is Tag.UNREADABLE):
        # An unreadable truth item can still be matched by a reading that guessed a title.
        if expected.tag is Tag.UNREADABLE and predicted.title:
            return MATCH_THRESHOLD
        if predicted.tag is Tag.UNREADABLE and expected.title:
            return MATCH_THRESHOLD
    return title_similarity(predicted.title, expected.title)


def match_events(
    predicted: Sequence[EventView], expected: Sequence[EventView], *, same_date: bool = True
) -> list[tuple[int, int, float]]:
    """Greedy one-to-one matching, best first: ``(predicted index, expected index, score)``."""
    threshold = MATCH_THRESHOLD if same_date else MOVED_THRESHOLD
    candidates: list[tuple[float, int, int]] = []
    for i, p in enumerate(predicted):
        for j, e in enumerate(expected):
            if same_date and p.start_date != e.start_date:
                continue
            if not same_date and (p.start_date == e.start_date or not e.title):
                continue
            score = _pair_score(p, e)
            if score >= threshold:
                candidates.append((score, i, j))
    used_p: set[int] = set()
    used_e: set[int] = set()
    pairs: list[tuple[int, int, float]] = []
    for score, i, j in sorted(candidates, key=lambda c: (-c[0], c[1], c[2])):
        if i in used_p or j in used_e:
            continue
        used_p.add(i)
        used_e.add(j)
        pairs.append((i, j, score))
    return pairs


@dataclass(frozen=True)
class CaseScore:
    true_positives: int
    false_positives: int
    false_negatives: int
    wrong_date: int
    """Events read with the right title on the wrong date (counted in FP and FN too)."""
    title_scores: tuple[float, ...]
    times_correct: int
    times_total: int
    spans_correct: int
    """Matched events whose last date is also right (multi-day bars)."""
    anchor_recall: float
    anchor_precision: float
    tags: Counter[tuple[Tag, Tag]] = field(default_factory=Counter)
    """``(deserved tag, read tag)`` for matched events whose truth tag is known. A clear item
    whose title or time was misread deserves ``[?]``."""

    @property
    def dates_exact(self) -> bool:
        """Every date on the board anchored, nothing else anchored."""
        return self.anchor_recall == 1.0 and self.anchor_precision == 1.0

    @property
    def date_accuracy(self) -> float:
        """Of the events found by title, the share on the right date."""
        found = self.true_positives + self.wrong_date
        return self.true_positives / found if found else 1.0


def score_case(
    predicted: Sequence[EventView],
    expected: Sequence[EventView],
    anchored: frozenset[dt.date],
    board_dates: frozenset[dt.date],
) -> CaseScore:
    pairs = match_events(predicted, expected)
    matched_p = {i for i, _, _ in pairs}
    matched_e = {j for _, j, _ in pairs}
    left_p = [p for i, p in enumerate(predicted) if i not in matched_p]
    left_e = [e for j, e in enumerate(expected) if j not in matched_e]
    moved = match_events(left_p, left_e, same_date=False)

    tags: Counter[tuple[Tag, Tag]] = Counter()
    times_correct = times_total = spans = 0
    titles: list[float] = []
    for i, j, score in pairs:
        p, e = predicted[i], expected[j]
        if e.title:
            titles.append(score)
        time_right = (p.start_time, p.end_time) == (e.start_time, e.end_time)
        if e.tag is not None and p.tag is not None:
            # A clear board item that was misread deserves its [?]: the tag did its job.
            misread = (bool(e.title) and score < EXACT_TITLE) or not time_right
            deserved = Tag.UNCERTAIN if e.tag is Tag.CLEAR and misread else e.tag
            tags[(deserved, p.tag)] += 1
        if e.start_time is not None or p.start_time is not None:
            times_total += 1
            times_correct += time_right
        spans += p.last_date == e.last_date

    hit = anchored & board_dates
    return CaseScore(
        true_positives=len(pairs),
        false_positives=len(predicted) - len(pairs),
        false_negatives=len(expected) - len(pairs),
        wrong_date=len(moved),
        title_scores=tuple(titles),
        times_correct=times_correct,
        times_total=times_total,
        spans_correct=spans,
        anchor_recall=len(hit) / len(board_dates) if board_dates else 1.0,
        anchor_precision=len(hit) / len(anchored) if anchored else 0.0,
        tags=tags,
    )


def agreement(a: Sequence[EventView], b: Sequence[EventView]) -> float:
    """F1 of two readings of the same board against each other (read-to-read agreement)."""
    if not a and not b:
        return 1.0
    matched = len(match_events(a, b))
    return 2 * matched / (len(a) + len(b))


@dataclass
class Totals:
    """Scores summed over many cases."""

    cases: int = 0
    tp: int = 0
    fp: int = 0
    fn: int = 0
    wrong_date: int = 0
    title_scores: list[float] = field(default_factory=list)
    times_correct: int = 0
    times_total: int = 0
    spans_correct: int = 0
    dates_exact: int = 0
    anchor_recall: list[float] = field(default_factory=list)
    tags: Counter[tuple[Tag, Tag]] = field(default_factory=Counter)

    def add(self, score: CaseScore) -> None:
        self.cases += 1
        self.tp += score.true_positives
        self.fp += score.false_positives
        self.fn += score.false_negatives
        self.wrong_date += score.wrong_date
        self.title_scores.extend(score.title_scores)
        self.times_correct += score.times_correct
        self.times_total += score.times_total
        self.spans_correct += score.spans_correct
        self.dates_exact += score.dates_exact
        self.anchor_recall.append(score.anchor_recall)
        self.tags.update(score.tags)

    @property
    def precision(self) -> float:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else 0.0

    @property
    def recall(self) -> float:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p + r else 0.0

    @property
    def net_score(self) -> float:
        """``(TP - FP - FN) / N``, N = truth events: every miss and every extra costs 1/N.

        1.0 is perfect; it goes below 0 when errors outnumber correct events.
        """
        n = self.tp + self.fn
        return (self.tp - self.fp - self.fn) / n if n else 0.0

    @property
    def date_accuracy(self) -> float:
        found = self.tp + self.wrong_date
        return self.tp / found if found else 1.0

    @property
    def title_similarity(self) -> float:
        return sum(self.title_scores) / len(self.title_scores) if self.title_scores else 0.0

    @property
    def time_accuracy(self) -> float:
        return self.times_correct / self.times_total if self.times_total else 1.0

    def tag_calibration(self) -> tuple[float, float]:
        """``(precision, recall)`` of the ``[?]``/``[!]`` tags against the truth's tags.

        Precision: of the events the reading tagged, how many deserved it. Recall: of the events
        that deserved a tag, how many got one.
        """
        tagged = [(e, p) for (e, p), n in self.tags.items() for _ in range(n)]
        flagged = [(e, p) for e, p in tagged if p is not Tag.CLEAR]
        deserved = [(e, p) for e, p in tagged if e is not Tag.CLEAR]
        precision = sum(e is not Tag.CLEAR for e, _ in flagged) / len(flagged) if flagged else 1.0
        recall = sum(p is not Tag.CLEAR for _, p in deserved) / len(deserved) if deserved else 1.0
        return precision, recall
