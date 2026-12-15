"""Normalising keys used for dedupe and do-not-contact matching."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

_SUFFIXES = {
    "llc",
    "inc",
    "co",
    "corp",
    "corporation",
    "ltd",
    "company",
    "the",
    "pllc",
    "lp",
    "llp",
    "incorporated",
    "limited",
    "dba",
}


def phone_key(phone: str | None) -> str | None:
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) >= 7 else None


def format_phone(phone: str | None) -> str | None:
    key = phone_key(phone)
    if key and len(key) == 10:
        return f"({key[:3]}) {key[3:6]}-{key[6:]}"
    return phone.strip() if phone else None


def normalise_url(url: str | None) -> str | None:
    if not url:
        return None
    url = url.strip()
    if not url:
        return None
    if not re.match(r"^https?://", url, re.I):
        url = "http://" + url
    return url


def domain_of(url_or_email: str | None) -> str | None:
    if not url_or_email:
        return None
    s = url_or_email.strip().lower()
    if "@" in s and "://" not in s:
        s = s.rsplit("@", 1)[1]
    else:
        s = urlsplit(normalise_url(s) or "").hostname or ""
    s = s.strip(".")
    if s.startswith("www."):
        s = s[4:]
    return s or None


def name_key(name: str | None) -> str:
    if not name:
        return ""
    s = name.lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    words = [w for w in s.split() if w not in _SUFFIXES]
    return " ".join(words)


def city_key(city: str | None) -> str:
    return re.sub(r"[^a-z]", "", (city or "").lower())


def email_key(email: str | None) -> str | None:
    if not email:
        return None
    e = email.strip().lower()
    return e if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", e) else None


def title_case_name(name: str) -> str:
    """'KPOST ROOFING, LLC' -> 'Kpost Roofing, LLC'. Leaves mixed case alone."""
    if name.upper() != name:
        return name.strip()
    keep_upper = {"LLC", "INC", "LP", "LLP", "PLLC", "DFW", "USA", "TX", "II", "III", "HVAC", "A/C", "AC"}
    words = []
    for w in name.strip().split():
        core = w.strip(".,")
        words.append(w if core in keep_upper else w.capitalize())
    return " ".join(words)
