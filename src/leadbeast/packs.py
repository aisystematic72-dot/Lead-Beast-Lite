"""Versioned packs. A published version is never edited; a change makes a new version (rule B10).

Each pack lives in ``<pack_dir>/<name>/<version>.yaml``. The highest version is active unless
``<pack_dir>/<name>/ACTIVE`` names one. ``<pack_dir>/PUBLISHED.sha256`` records the hash of every
published file; ``verify_published`` refuses a pack whose bytes changed after publishing.
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from leadbeast.config import get_settings


class PackError(RuntimeError):
    pass


def _version_key(v: str) -> tuple[int, ...]:
    return tuple(int(p) for p in v.split("."))


def pack_dir() -> Path:
    return Path(get_settings().pack_dir)


def published_hashes(root: Path | None = None) -> dict[str, str]:
    root = root or pack_dir()
    path = root / "PUBLISHED.sha256"
    out: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                digest, rel = line.split(maxsplit=1)
                out[rel.strip()] = digest
    return out


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def verify_published(root: Path | None = None) -> list[str]:
    """Return a list of problems; empty means every published pack is unchanged."""
    root = root or pack_dir()
    problems = []
    for rel, digest in published_hashes(root).items():
        p = root / rel
        if not p.exists():
            problems.append(f"{rel}: published pack is missing")
        elif file_hash(p) != digest:
            problems.append(f"{rel}: published pack was edited. Make a new version instead.")
    return problems


@lru_cache(maxsize=32)
def load_pack(name: str, version: str | None = None) -> dict[str, Any]:
    root = pack_dir() / name
    if not root.is_dir():
        raise PackError(f"No pack named {name} in {pack_dir()}")
    if version is None:
        active = root / "ACTIVE"
        if active.exists():
            version = active.read_text(encoding="utf-8").strip()
        else:
            versions = [p.stem for p in root.glob("*.yaml")]
            if not versions:
                raise PackError(f"Pack {name} has no versions")
            version = max(versions, key=_version_key)
    path = root / f"{version}.yaml"
    if not path.exists():
        raise PackError(f"Pack {name} has no version {version}")
    rel = f"{name}/{version}.yaml"
    digest = published_hashes().get(rel)
    if digest is not None and file_hash(path) != digest:
        raise PackError(f"{rel} was edited after publishing. Make a new version instead.")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if str(data.get("version")) != version:
        raise PackError(f"{rel} says version {data.get('version')}")
    data["_ref"] = f"{name}@{version}"
    return dict(data)


def clear_pack_cache() -> None:
    load_pack.cache_clear()
