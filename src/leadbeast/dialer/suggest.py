"""Standard suggested words, built from saved facts only (doc 2, section 10). Pure."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from leadbeast.business360.lights import LABELS, weak_lines
from leadbeast.evidence.facts import Facts


@dataclass
class Suggestion:
    say: str
    subject: str
    body: str
    light: str | None
    fact: str | None
    services: list[str]


def _lower_first(s: str) -> str:
    return s[:1].lower() + s[1:] if s else s


def pick_light(lights: dict[str, dict[str, Any]], order: list[str], sold: list[str] | None) -> str | None:
    """First Red light, else first Amber, in W S G C A order. Only sold services if given."""
    allowed = [n for n in order if not sold or n in sold]
    for colour in ("red", "amber"):
        for n in allowed:
            if lights.get(n, {}).get("colour") == colour:
                return n
    return None


def weak_services(lights: dict[str, dict[str, Any]], order: list[str], sold: list[str] | None) -> list[str]:
    allowed = [n for n in order if not sold or n in sold]
    red = [n for n in allowed if lights.get(n, {}).get("colour") == "red"]
    amber = [n for n in allowed if lights.get(n, {}).get("colour") == "amber"]
    return (red + amber)[:2]


def join_services(names: list[str]) -> str:
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    return f"{names[0]} and {names[1]}"


def standard(
    *,
    business_name: str,
    industry: str,
    city: str,
    lights: dict[str, dict[str, Any]],
    facts: Facts,
    pack: dict[str, Any],
    light_order: list[str],
    sold: list[str] | None = None,
    contact_name: str | None = None,
) -> Suggestion:
    ph = pack["placeholder"]
    svc_names: dict[str, str] = pack["service_names"]
    ind = industry.lower()
    where = f" in {city}" if city else ""
    light = pick_light(lights, light_order, sold)
    fact: str | None = None
    if light:
        lines = weak_lines(light, facts)
        fact = lines[0] if lines else (lights[light].get("reason") or None)
    services = [svc_names.get(n, LABELS[n]) for n in weak_services(lights, light_order, sold)]
    svc = join_services(services)

    if light and fact:
        say = (
            f"Hi, this is {ph}. I was looking at {ind} businesses{where} and checked {business_name} online. "
            f"One thing I noticed: {_lower_first(fact)}. "
            f"We help {ind} businesses with {svc}. Would you have a few minutes to talk about it?"
        )
        subject = f"A quick idea for {business_name}"
        opener = f"I was looking at {business_name} online and noticed one thing: {_lower_first(fact)}."
        offer = f"We help {ind} businesses with {svc}."
    elif any(v.get("colour") in ("green",) for v in lights.values()):
        say = (
            f"Hi, this is {ph}. I was looking at {ind} businesses{where} and checked {business_name} online. "
            f"Your online presence looks in good shape. Would you be open to a short chat about growing it?"
        )
        subject = f"A quick note for {business_name}"
        opener = f"I was looking at {business_name} online and it looks in good shape."
        offer = "We help local businesses keep growing online."
    else:
        say = (
            f"Hi, this is {ph}. I was looking at {ind} businesses{where} and could not find much about "
            f"{business_name} online yet. Could I ask how customers usually find you?"
        )
        subject = f"A quick question for {business_name}"
        opener = f"I was looking at {business_name} online and could not find much about it yet."
        offer = f"We help {ind} businesses get found online."
    greet = f"Hi {contact_name.split()[0]}," if contact_name else "Hi there,"
    body = f"{greet}\n\n{opener}\n\n{offer} Would a short call next week be useful?\n\nThanks,\n{ph}"
    return Suggestion(say=say, subject=subject, body=body, light=light, fact=fact, services=services)
