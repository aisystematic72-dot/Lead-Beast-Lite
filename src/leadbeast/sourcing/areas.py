"""Resolve a campaign's free-text area into a known area with a bounding box."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Area:
    key: str
    name: str
    city: str
    region: str
    region_code: str
    south: float
    north: float
    west: float
    east: float
    permits_key: str | None = None
    aliases: tuple[str, ...] = field(default_factory=tuple)

    @property
    def region_words(self) -> list[str]:
        return [w for w in (self.region_code, self.region) if w]


class UnknownArea(ValueError):
    pass


@lru_cache(maxsize=1)
def _areas() -> dict[str, Area]:
    data = yaml.safe_load(Path(__file__).with_name("areas.yaml").read_text(encoding="utf-8"))
    out = {}
    for key, a in data["areas"].items():
        s, n, w, e = a["bbox"]
        out[key] = Area(
            key,
            a["name"],
            a["city"],
            a.get("region", ""),
            a.get("region_code", ""),
            s,
            n,
            w,
            e,
            a.get("permits_key"),
            tuple(a.get("aliases", [])),
        )
    return out


def known_areas() -> list[Area]:
    return list(_areas().values())


def resolve(text: str) -> Area:
    t = " ".join(text.lower().replace(",", ", ").split()).strip()
    plain = t.replace(",", "")
    for a in _areas().values():
        if t in a.aliases or plain in {x.replace(",", "") for x in a.aliases} or t == a.name.lower():
            return a
    m = re.fullmatch(
        r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*", text
    )
    if m:
        s, w, n, e = (float(x) for x in m.groups())
        return Area("custom", text.strip(), "", "", "", min(s, n), max(s, n), min(w, e), max(w, e))
    names = ", ".join(a.name for a in _areas().values())
    raise UnknownArea(f"Area not known. Use one of: {names}, or 'south,west,north,east'.")
