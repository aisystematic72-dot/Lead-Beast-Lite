"""Source plan for one run (doc 2, section 5.2). Pure."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from leadbeast.sourcing.policy import PolicyError, SettingView, check_run, is_blocked
from leadbeast.sourcing.registry import SourceDef

NOT_RELEVANT = "not relevant to this Industry"


@dataclass
class Plan:
    chosen: list[SourceDef] = field(default_factory=list)
    skipped: list[tuple[SourceDef, str]] = field(default_factory=list)

    @property
    def chosen_ids(self) -> list[str]:
        return [s.id for s in self.chosen]


def relevant(src: SourceDef, industry: str) -> bool:
    return src.scope == "all" or src.scope.lower() == industry.lower()


def relevance_label(src: SourceDef, industry: str | None) -> str:
    if is_blocked(src):
        return "Blocked by policy"
    if industry and not relevant(src, industry):
        return f"Not for {industry}"
    return "Relevant"


def build_plan(
    all_sources: Iterable[SourceDef],
    settings: Mapping[str, SettingView],
    industry: str,
    *,
    paid_approved: Iterable[str] = (),
    ai_bot_allowed: bool = False,
) -> Plan:
    approved = set(paid_approved)
    plan = Plan()
    for src in all_sources:
        st = settings.get(src.id, SettingView(enabled=False, added=False))
        if is_blocked(src):
            plan.skipped.append((src, "Blocked by policy"))
            continue
        if not st.enabled:
            plan.skipped.append((src, "Switched off"))
            continue
        if not relevant(src, industry):
            plan.skipped.append((src, NOT_RELEVANT))
            continue
        try:
            check_run(src, st, ai_bot_allowed=ai_bot_allowed, paid_approved=src.id in approved)
        except PolicyError as exc:
            plan.skipped.append((src, str(exc)))
            continue
        plan.chosen.append(src)
    return plan
