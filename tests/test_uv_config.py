"""uv must not resolve a release younger than three days (supply-chain protection).

Malicious releases are usually found within days. ``exclude-newer`` in ``pyproject.toml`` covers every resolution:
Renovate's lock-file maintenance, ``uv add`` and ``uv lock --upgrade``. These tests keep the window from being
shortened, replaced by a fixed date, or dropped. ``knotum/site`` holds the same guard for pnpm.
"""

from __future__ import annotations

import re
import tomllib
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIN_AGE = timedelta(days=3)
UNIT_SECONDS = {"hour": 3600, "day": 86400, "week": 604800}
FRIENDLY_DURATION = re.compile(r"^(?P<count>\d+) (?P<unit>hour|day|week)s?$")


def _exclude_newer() -> object:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    return pyproject.get("tool", {}).get("uv", {}).get("exclude-newer")


def test_uv_waits_at_least_three_days_before_resolving_a_release() -> None:
    value = _exclude_newer()

    # A fixed date or timestamp would age with every day; only a relative duration keeps the window.
    assert isinstance(value, str), "[tool.uv] exclude-newer is missing"
    match = FRIENDLY_DURATION.match(value)
    assert match, f"exclude-newer must be a relative duration in hours, days or weeks, not {value!r}"
    window = timedelta(seconds=int(match["count"]) * UNIT_SECONDS[match["unit"]])
    assert window >= MIN_AGE
