"""check_ai: the gate every AI wording must pass (doc 2, section 10). Pure."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from leadbeast.normalize import domain_of

_URL = re.compile(
    r"(https?://[^\s]+|www\.[^\s]+|\b[a-z0-9][a-z0-9-]*\.(?:com|net|org|io|co|biz|us|info|ai|app|site|xyz)\b)",
    re.I,
)
_EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", re.I)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_PROMISE = re.compile(r"\b(guarantee[sd]?|guaranteeing|promise[sd]?|promising|assure[sd]?)\b", re.I)
_PERCENT = re.compile(r"(\d\s*%|\bper\s?cent\b|\bpercentage\b)", re.I)


@dataclass(frozen=True)
class CheckResult:
    ok: bool
    reason: str = ""


def numbers_in(text: str) -> set[str]:
    return {_norm_num(n) for n in _NUMBER.findall(text)}


def _norm_num(n: str) -> str:
    n = n.replace(",", "")
    try:
        f = float(n)
    except ValueError:
        return n
    return str(int(f)) if f == int(f) else str(f)


def check_ai(
    text: str,
    *,
    allowed_numbers: Iterable[str],
    business_domain: str | None,
    max_length: int,
    placeholder: str,
    banned_phrases: Iterable[str],
) -> CheckResult:
    t = text.strip()
    low = t.lower()
    if not t:
        return CheckResult(False, "empty text")
    if len(t) > max_length:
        return CheckResult(False, f"longer than {max_length} characters")
    if placeholder not in t:
        return CheckResult(False, f"the {placeholder} placeholder is missing")
    if _PROMISE.search(t):
        return CheckResult(False, "it makes a promise or guarantee")
    if _PERCENT.search(t):
        return CheckResult(False, "it uses a percentage")
    for phrase in banned_phrases:
        if phrase.lower() in low:
            return CheckResult(False, f'it says "{phrase}"')
    own = (business_domain or "").lower()
    for m in _EMAIL.findall(t):
        if not own or domain_of(m) != own:
            return CheckResult(False, "it has an email address that is not the business's own")
    stripped = _EMAIL.sub(" ", t)
    for m in _URL.findall(stripped):
        if not own or domain_of(m) != own:
            return CheckResult(False, "it has a link that is not the business's own")
    allowed = {_norm_num(n) for n in allowed_numbers}
    for n in numbers_in(_URL.sub(" ", stripped)):
        if n not in allowed:
            return CheckResult(False, f"it has the number {n}, which is not in the facts")
    return CheckResult(True, "passed")
