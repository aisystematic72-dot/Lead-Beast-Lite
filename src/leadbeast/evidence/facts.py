"""Facts: the evidence ledger folded into the latest state per signal. Pure, no database.

A missing fact is never "no" (rule B5). ``not_detected`` means "we looked and did not find it",
which is stored apart from ``observed_no`` (an explicit no) and from ``unknown`` (could not check).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

STATES = (
    "observed_yes",
    "observed_no",
    "not_detected",
    "unknown",
    "inferred",
    "manually_verified",
)


@dataclass(frozen=True)
class Fact:
    signal: str
    state: str
    value: Any
    source_id: str
    observed_at: datetime
    confidence: float
    id: int = 0
    source_url: str | None = None

    @property
    def checked(self) -> bool:
        return self.state != "unknown"

    @property
    def truthy(self) -> bool | None:
        """Boolean reading of the fact; None when it was not checked."""
        if self.state == "unknown":
            return None
        if self.state == "observed_yes":
            return True if self.value is None else bool(self.value)
        if self.state in ("observed_no", "not_detected"):
            return False
        return bool(self.value)

    def number(self) -> float | None:
        if self.state == "unknown":
            return None
        if self.state in ("observed_no", "not_detected") and self.value is None:
            return 0.0
        try:
            return float(self.value)
        except (TypeError, ValueError):
            return None


class Facts:
    def __init__(self, facts: dict[str, Fact]):
        self._facts = facts

    def get(self, signal: str) -> Fact | None:
        return self._facts.get(signal)

    def checked(self, signal: str) -> bool:
        f = self._facts.get(signal)
        return f is not None and f.checked

    def is_yes(self, signal: str) -> bool | None:
        f = self._facts.get(signal)
        return None if f is None else f.truthy

    def value(self, signal: str) -> Any:
        f = self._facts.get(signal)
        return None if f is None else f.value

    def all(self) -> list[Fact]:
        return list(self._facts.values())

    def __contains__(self, signal: str) -> bool:
        return signal in self._facts

    def __len__(self) -> int:
        return len(self._facts)


def fold(rows: Iterable[Fact]) -> Facts:
    """Latest fact per signal by observed_at, then id. Higher confidence wins a tie."""
    latest: dict[str, Fact] = {}
    for f in rows:
        cur = latest.get(f.signal)
        if cur is None or (f.observed_at, f.id, f.confidence) > (cur.observed_at, cur.id, cur.confidence):
            latest[f.signal] = f
    return Facts(latest)
