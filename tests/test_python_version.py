"""The image builds and runs on the Python that ``.python-version`` names.

The builder installs the dependencies into ``.venv/lib/python3.X``; the runtime stage only finds them under its own
minor version. A bump of one ``FROM`` line alone (as an automated update does) builds fine and fails at the first
import. This test turns that into a red ``check``.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILDER = re.compile(r"^FROM ghcr\.io/astral-sh/uv:python(?P<version>3\.\d+)-\S+ AS builder$", re.MULTILINE)
RUNTIME = re.compile(r"^FROM python:(?P<version>3\.\d+)-\S+ AS runtime$", re.MULTILINE)


def _stage_version(pattern: re.Pattern[str], stage: str) -> str:
    match = pattern.search((ROOT / "dockerfile").read_text())
    assert match, f"no `FROM ... AS {stage}` line with a Python minor version in dockerfile"
    return match["version"]


def test_builder_runtime_and_python_version_name_the_same_minor() -> None:
    pinned = (ROOT / ".python-version").read_text().strip()

    assert _stage_version(BUILDER, "builder") == pinned
    assert _stage_version(RUNTIME, "runtime") == pinned
