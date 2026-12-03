"""The image builds and runs on the Python that ``.python-version`` names, on one Debian release.

The builder installs the dependencies into ``.venv/lib/python3.X``; the runtime stage only finds them under its own
minor version, and their native modules need the builder's C library. A bump of one ``FROM`` line alone (as an
automated update does) builds fine and fails at the first import. This test turns that into a red ``check``.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILDER = re.compile(
    r"^FROM ghcr\.io/astral-sh/uv:python(?P<version>3\.\d+)-(?P<distro>[a-z]+)-slim(?:@\S+)? AS builder$", re.MULTILINE
)
RUNTIME = re.compile(r"^FROM python:(?P<version>3\.\d+)-slim-(?P<distro>[a-z]+)(?:@\S+)? AS runtime$", re.MULTILINE)


def _stage(pattern: re.Pattern[str], stage: str) -> re.Match[str]:
    match = pattern.search((ROOT / "dockerfile").read_text())
    assert match, f"no `FROM ... AS {stage}` line with a Python minor version and a Debian release in dockerfile"
    return match


def test_builder_and_runtime_share_the_python_minor_and_the_debian_release() -> None:
    pinned = (ROOT / ".python-version").read_text().strip()
    builder, runtime = _stage(BUILDER, "builder"), _stage(RUNTIME, "runtime")

    assert builder["version"] == pinned
    assert runtime["version"] == pinned
    assert builder["distro"] == runtime["distro"]
