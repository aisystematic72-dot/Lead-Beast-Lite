"""Opportunity gap, priority, confidence and sort (doc 2, section 8). Pure; numbers from the pack."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

PRIORITY_ORDER = {"top": 0, "good": 1, "low": 2, "needs_data": 3, "excluded": 4}
PRIORITY_LABEL = {
    "top": "Top candidate",
    "good": "Good",
    "low": "Low",
    "needs_data": "Needs data",
    "excluded": "Closed - excluded",
}


@dataclass(frozen=True)
class Score:
    opportunity: int | None
    priority: str
    confidence: str | None
    known_count: int


def effective_weights(
    pack: dict[str, Any], services: list[str] | None, override: Mapping[str, float] | None = None
) -> dict[str, float]:
    """Pack weights, optionally overridden by the campaign; unsold lights get weight 0."""
    weights = {k: float(v) for k, v in pack["weights"].items()}
    if override:
        for k, v in override.items():
            if k in weights:
                weights[k] = float(v)
    if services:
        sold = set(services)
        weights = {k: (v if k in sold else 0.0) for k, v in weights.items()}
    return weights


def confidence_for(known: int, pack: dict[str, Any]) -> str | None:
    c = pack["confidence"]
    if known >= c["high_min_known"]:
        return "high"
    if known >= c["medium_min_known"]:
        return "medium"
    if known >= pack["min_known_lights"]:
        return "low"
    return None


def score(
    health: Mapping[str, float | None],
    weights: Mapping[str, float],
    pack: dict[str, Any],
    closed: bool = False,
) -> Score:
    """``health`` maps light -> 0..100, or None when the light is Unknown."""
    counted = {k: h for k, h in health.items() if h is not None and weights.get(k, 0.0) > 0}
    known = len(counted)
    if known < pack["min_known_lights"]:
        opportunity = None
    else:
        total_w = sum(weights[k] for k in counted)
        mean = sum(weights[k] * h for k, h in counted.items()) / total_w
        opportunity = int(round(100 - mean))
    if closed:
        return Score(opportunity, "excluded", confidence_for(known, pack), known)
    if opportunity is None:
        return Score(None, "needs_data", None, known)
    p = pack["priority"]
    if opportunity >= p["top_gap"] and (known >= p["top_min_known"] or opportunity >= p["top_gap_any_known"]):
        prio = "top"
    elif opportunity >= p["good_gap"]:
        prio = "good"
    else:
        prio = "low"
    return Score(opportunity, prio, confidence_for(known, pack), known)


def sort_key(priority: str, opportunity: int | None, name: str) -> tuple[int, int, str]:
    gap = opportunity if opportunity is not None else -1
    return (PRIORITY_ORDER.get(priority, 9), -gap, name.lower())
