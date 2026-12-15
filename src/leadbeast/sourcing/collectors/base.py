"""Collector interface. A collector returns raw records; it never writes to the database itself."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from leadbeast.config import Settings
from leadbeast.evidence.ledger import NewFact
from leadbeast.sourcing.areas import Area
from leadbeast.sourcing.fetcher import Fetcher
from leadbeast.sourcing.registry import SourceDef


@dataclass
class RawRecord:
    source_id: str
    name: str
    city: str = ""
    address: str | None = None
    phone: str | None = None
    website: str | None = None
    emails: list[str] = field(default_factory=list)
    contact_name: str | None = None
    contact_role: str | None = None
    external_ref: str | None = None
    closed_reason: str | None = None
    facts: list[NewFact] = field(default_factory=list)
    weight: float = 0.0  # ordering hint within a source (higher first)


@dataclass
class CollectResult:
    records: list[RawRecord] = field(default_factory=list)
    requested: int = 0
    errors: int = 0
    error_message: str | None = None
    note: str | None = None
    cost: float = 0.0


@dataclass
class Context:
    industry: str
    keywords: list[str]
    categories: list[str]
    area: Area
    cap: int
    fetcher: Fetcher
    settings: Settings
    source: SourceDef
    key_ref: str | None
    hand_rows: Callable[[], Awaitable[list[Any]]] | None = None
    cache_dir: Any = None


class SourceFailed(RuntimeError):
    """A collector could not do its job. The run records it and continues."""


class Collector(Protocol):
    async def collect(self, ctx: Context) -> CollectResult: ...
