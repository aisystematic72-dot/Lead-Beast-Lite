"""Vercel entry point. Vercel's FastAPI preset looks for an ``app`` object in this file.

Locally, use ``leadbeast serve`` instead.
"""

from __future__ import annotations

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from leadbeast.web.app import create_app  # noqa: E402

app = create_app()
