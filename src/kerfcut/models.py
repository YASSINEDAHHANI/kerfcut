"""Plain data types shared by every stage. Times are seconds on the timeline named in each docstring."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict


@dataclass
class Word:
    """One spoken word with its time span."""

    text: str
    start: float
    end: float
    prob: float = 1.0


@dataclass
class Island:
    """A stretch of speech found by audio energy (source timeline)."""

    id: int
    start: float
    end: float
    peak_db: float
    words: list[Word] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words).strip()

    @property
    def duration(self) -> float:
        return self.end - self.start


@dataclass
class Decision:
    """Keep or drop one island, and why."""

    island_id: int
    keep: bool
    reason: str = ""


@dataclass
class Segment:
    """A kept range of the source, and where it lands in the output."""

    start: float
    end: float
    island_ids: list[int]
    out_start: float = 0.0
    out_end: float = 0.0

    @property
    def duration(self) -> float:
        return self.end - self.start


def to_dict(obj):
    """dataclass (or list of them) -> JSON-ready structure."""
    if isinstance(obj, list):
        return [to_dict(o) for o in obj]
    return asdict(obj)
