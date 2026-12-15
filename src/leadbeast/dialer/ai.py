"""Optional AI wording (decision D6). Lite ships with no model: the writer reports that plainly.

The AI only rewrites words from the facts and standard text it is given (rule B11). It never
fetches data, never changes evidence and never scores. Its output must pass ``check_ai``.
"""

from __future__ import annotations

from typing import Protocol


class AiUnavailable(RuntimeError):
    pass


class AiWriter(Protocol):
    prompt_version: str

    async def rewrite(self, standard_text: str, facts: list[str]) -> str: ...


class NoModel:
    prompt_version = "dialer-v1"

    async def rewrite(self, standard_text: str, facts: list[str]) -> str:
        raise AiUnavailable("no AI model is set up yet (decision D6)")


_writer: AiWriter = NoModel()


def get_writer() -> AiWriter:
    return _writer


def set_writer(writer: AiWriter) -> None:
    """Used by tests, and by a future model integration once D6 is decided."""
    global _writer
    _writer = writer
