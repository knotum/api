"""The calendar domain imports no other (calendar-categories spec, "Layers" and the standing criteria): the modules of
``app/services/calendar/`` import nothing of ``app`` but ``app.core``, ``app.integrations``, the job queue and
themselves. The core, which holds the calendar settings, imports nothing of ``app`` but itself and the integrations
(which integrations, ``CORE_TO_INTEGRATIONS`` in ``tests/integrations/test_integrations_architecture.py`` decides).

Both checks judge each imported name: ``from app.services import jobs`` imports ``app.services.jobs`` and passes,
``from app.services import billing`` does not, and ``import app.services`` names the whole package and does not."""

import ast
from pathlib import Path

import pytest

from tests.api.test_crm_architecture import _boilerplate, _endpoints
from tests.test_billing_calendar_rules import _imports as _imported_names

REPO_ROOT = Path(__file__).resolve().parents[1]
CALENDAR = REPO_ROOT / "app/services/calendar"
CORE = REPO_ROOT / "app/core"
API_PACKAGE = REPO_ROOT / "app/api/v1/calendar"
PACKAGE = "app.services.calendar"
CALENDAR_ALLOWED = ("app.core", "app.integrations", "app.services.jobs", PACKAGE)
CORE_ALLOWED = ("app.core", "app.integrations")
# The CRM's shape (`ALLOWED` in tests/api/test_crm_architecture.py): the core, the shared API vocabulary, the domain's
# services and the package itself - no other domain, and no integration.
API_PACKAGE_NAME = "app.api.v1.calendar"
API_ALLOWED = ("app.core", "app.api.v1.common", PACKAGE, API_PACKAGE_NAME)
# The routes Graph calls, outside `/api/v1`, in the same shape.
GRAPH_PACKAGE = REPO_ROOT / "app/api/graph"
GRAPH_PACKAGE_NAME = "app.api.graph"
GRAPH_ALLOWED = ("app.core", "app.api.v1.common", PACKAGE, GRAPH_PACKAGE_NAME)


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

    assert {path.name for path in files} >= {
        "__init__.py",
        "errors.py",
        "jobs.py",
        "mailboxes.py",
        "notifications.py",
        "rules.py",
    }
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


def test_the_calendar_endpoints_carry_no_boilerplate():
    """The CRM's check: no ``try/except``, no ``HTTPException``, every parameter typed by an alias."""
    modules = sorted(API_PACKAGE.glob("*.py"))
    endpoints = [endpoint.name for module in modules for endpoint in _endpoints(ast.parse(module.read_text()))]

    assert endpoints == ["list_mailboxes", "create_mailbox", "update_mailbox", "sync_mailbox"]
    for module in modules:
        assert _boilerplate(module.read_text()) == [], module.name


def test_the_calendar_api_imports_nothing_but_the_core_the_common_vocabulary_the_calendar_and_itself():
    files = sorted(API_PACKAGE.rglob("*.py"))

    assert {path.name for path in files} >= {"__init__.py", "mailboxes.py", "schemas.py"}
    offenders = {
        path.relative_to(REPO_ROOT).as_posix(): found
        for path in files
        if (found := _violations(path.read_text(), package=_package(path), allowed=API_ALLOWED))
    }
    assert offenders == {}


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("from app.services.crm.inputs import require_storable_text", True),
        ("from app.services.billing import calendar", True),
        ("from app.integrations.graph.config import MAILBOX_ADDRESS", True),
        ("from app.api.v1.billing.params import LessonId", True),
        ("from ..crm import schemas", True),
        ("from app.services import calendar, crm", True),
        ("import app", True),
        (
            "from app.api.v1.common import Page\nfrom app.core.config import CalendarRule\n"
            "from app.services.calendar import mailboxes\nfrom .params import MailboxId\nfrom . import mailboxes",
            False,
        ),
    ],
)
def test_the_calendar_api_check_catches_every_outside_import(source: str, found: bool):
    assert bool(_violations(source, package=API_PACKAGE_NAME, allowed=API_ALLOWED)) is found


def test_the_graph_routes_carry_no_boilerplate():
    modules = sorted(GRAPH_PACKAGE.glob("*.py"))
    endpoints = [endpoint.name for module in modules for endpoint in _endpoints(ast.parse(module.read_text()))]

    assert endpoints == ["receive_notifications", "receive_lifecycle"]
    for module in modules:
        assert _boilerplate(module.read_text()) == [], module.name


def test_the_graph_routes_import_nothing_but_the_core_the_common_vocabulary_the_calendar_and_themselves():
    files = sorted(GRAPH_PACKAGE.rglob("*.py"))

    assert {path.name for path in files} >= {"__init__.py", "notifications.py", "params.py"}
    offenders = {
        path.relative_to(REPO_ROOT).as_posix(): found
        for path in files
        if (found := _violations(path.read_text(), package=_package(path), allowed=GRAPH_ALLOWED))
    }
    assert offenders == {}
