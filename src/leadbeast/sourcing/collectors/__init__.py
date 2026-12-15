"""Collectors by registry key. Blocked sources have no collector at all."""

from __future__ import annotations

from leadbeast.sourcing.collectors.base import Collector
from leadbeast.sourcing.collectors.hand import HandCollector
from leadbeast.sourcing.collectors.listing_apis import (
    ContactFinderCollector,
    DirectoriesCollector,
    GooglePlacesCollector,
    NotConnectedCollector,
    SearchConsoleCollector,
    TexasRegistryCollector,
)
from leadbeast.sourcing.collectors.overture import OvertureCollector
from leadbeast.sourcing.collectors.permits import SocrataPermitsCollector

COLLECTORS: dict[str, type] = {
    "overture": OvertureCollector,
    "socrata_permits": SocrataPermitsCollector,
    "texas_registry": TexasRegistryCollector,
    "hand": HandCollector,
    "directories": DirectoriesCollector,
    "search_console": SearchConsoleCollector,
    "not_connected": NotConnectedCollector,
    "google_places": GooglePlacesCollector,
    "contact_finder": ContactFinderCollector,
    # "websites" is the crawl step (enrich), see sourcing.websites.
    # "ai_bot" has no collector: decision D1 keeps it Off.
}


def collector_for(key: str | None) -> Collector | None:
    cls = COLLECTORS.get(key or "")
    return cls() if cls else None
