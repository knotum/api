"""The calendar domain imports no other (calendar-categories spec, "Layers" and the standing criteria): the modules of
``app/services/calendar/`` import nothing of ``app`` but ``app.core``, ``app.integrations``, the job queue and
themselves. The core, which holds the calendar settings, imports nothing of ``app`` but itself and the integrations
(which integrations, ``CORE_TO_INTEGRATIONS`` in ``tests/integrations/test_integrations_architecture.py`` decides).

Both checks judge each imported name: ``from app.services import jobs`` imports ``app.services.jobs`` and passes,
``from app.services import billing`` does not, and ``import app.services`` names the whole package and does not."""

from pathlib import Path

import pytest

from tests.test_billing_calendar_rules import _imports as _imported_names

REPO_ROOT = Path(__file__).resolve().parents[1]
CALENDAR = REPO_ROOT / "app/services/calendar"
CORE = REPO_ROOT / "app/core"
PACKAGE = "app.services.calendar"
CALENDAR_ALLOWED = ("app.core", "app.integrations", "app.services.jobs", PACKAGE)
CORE_ALLOWED = ("app.core", "app.integrations")


def _violations(source: str, *, package: str, allowed: tuple[str, ...]) -> set[str]:
    """Return the ``app`` names a source file imports from outside ``allowed``; relative imports resolved."""
    return {
        name
        for name in _imported_names(source, package=package)
        if (name == "app" or name.startswith("app."))
        and not any(name == prefix or name.startswith(f"{prefix}.") for prefix in allowed)
    }


def _package(path: Path) -> str:
    return ".".join(path.parent.relative_to(REPO_ROOT).parts)


def test_the_calendar_services_import_no_other_domain():
    files = sorted(CALENDAR.rglob("*.py"))

    assert {path.name for path in files} >= {"__init__.py", "rules.py"}
    offenders = {
        path.relative_to(REPO_ROOT).as_posix(): found
        for path in files
        if (found := _violations(path.read_text(), package=_package(path), allowed=CALENDAR_ALLOWED))
    }
    assert offenders == {}


@pytest.mark.parametrize(
    "source",
    [
        "from app.services.billing import calendar_rules",
        "import app.services.billing.calendar_rules",
        "from app.services.crm import parties",
        "from app.services import auth",
        "from app.services import jobs, billing",
        "from app.services.system import heartbeat_service",
        "from app.api.v1.common import Page",
        "from app.workers import jobs",
        "from app import services",
        "import app.services",
        "import app.services.jobs, app.services.crm",
        "from .. import billing",
        "from ..billing.calendar_rules import is_phone_number",
        "from ... import workers",
        "import app",
    ],
)
def test_the_calendar_check_catches_every_import_form(source: str):
    assert _violations(source, package=PACKAGE, allowed=CALENDAR_ALLOWED)


def test_the_calendar_check_lets_the_core_the_integrations_the_queue_and_the_package_pass():
    allowed = (
        "from app.core.config import CalendarSettings\nfrom app.integrations.graph import client\n"
        "from app.services.jobs import queue\nfrom app.services import jobs\nfrom .. import jobs\n"
        "from ..jobs.queue import enqueue\nimport app.services.jobs.queue\nfrom . import rules\n"
        "from .rules import classify\nimport re"
    )

    assert _violations(allowed, package=PACKAGE, allowed=CALENDAR_ALLOWED) == set()


def test_the_core_imports_nothing_but_itself_and_the_integrations():
    files = sorted(CORE.rglob("*.py"))

    assert files
    offenders = {
        path.relative_to(REPO_ROOT).as_posix(): found
        for path in files
        if (found := _violations(path.read_text(), package=_package(path), allowed=CORE_ALLOWED))
    }
    assert offenders == {}


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("from app.services.calendar import rules", True),
        ("import app.services.calendar.rules", True),
        ("from ..services.calendar.rules import classify", True),
        ("from ..api.v1.common import Page", True),
        ("from app.workers import jobs", True),
        ("from app import cli", True),
        ("import app.cli", True),
        ("from app.main import app", True),
        ("from .. import main", True),
        ("import app", True),
        ("from app.integrations.alerts.config import AlertSettings", False),
        ("from .auth.config import AuthSettings\nfrom app.core.db import models\nimport pydantic", False),
    ],
)
def test_the_core_check_catches_every_import_form(source: str, found: bool):
    assert bool(_violations(source, package="app.core", allowed=CORE_ALLOWED)) is found
