"""Policy gate: refuses a source or action that is not allowed. Server-side, in code (rule B3)."""

from __future__ import annotations

from dataclasses import dataclass

from leadbeast.sourcing.registry import SourceDef

# Hard list, independent of configuration: these are refused even if a setting or registry says otherwise.
BLOCKED_IDS = frozenset({"google_maps_scrape", "linkedin_scrape", "google_search_scrape"})
BLOCKED_HOST_MARKERS = ("google.com/maps", "maps.google.", "linkedin.com", "google.com/search")


class PolicyError(PermissionError):
    code = "blocked_by_policy"

    def __init__(self, message: str, code: str = "blocked_by_policy"):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class SettingView:
    enabled: bool
    added: bool


def is_blocked(src: SourceDef) -> bool:
    return src.layer == "blocked" or src.id in BLOCKED_IDS


def check_switch(src: SourceDef, setting: SettingView, *, turn_on: bool, ai_bot_allowed: bool) -> None:
    """May this source be switched On? Raises PolicyError when not."""
    if not turn_on:
        return
    if is_blocked(src):
        raise PolicyError("Blocked by policy. This source can never be switched on.")
    if src.method == "ai_bot" and not ai_bot_allowed:
        raise PolicyError("Off until the owner decides (decision D1).", "ai_bot_disabled")
    if src.layer == "paid" and not setting.added:
        raise PolicyError("Add this paid source before switching it on.", "paid_not_added")


def check_run(src: SourceDef, setting: SettingView, *, ai_bot_allowed: bool, paid_approved: bool) -> None:
    """May this source collect in this run? Raises PolicyError when not."""
    if is_blocked(src):
        raise PolicyError("Blocked by policy")
    if not setting.enabled:
        raise PolicyError("Switched off", "off")
    if src.method == "ai_bot" and not ai_bot_allowed:
        raise PolicyError("Off until the owner decides (decision D1)", "ai_bot_disabled")
    if src.layer == "paid":
        if not setting.added:
            raise PolicyError("Paid source not added", "paid_not_added")
        if not paid_approved:
            raise PolicyError("Cost not approved by the owner for this run", "cost_not_approved")


def check_url(url: str) -> None:
    """No collector may fetch from a blocked service, whatever source asked."""
    low = url.lower()
    for marker in BLOCKED_HOST_MARKERS:
        if marker in low:
            raise PolicyError(f"Blocked by policy: {marker}")
