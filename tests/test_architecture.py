"""The rules only the source shows: the import boundaries of ``ARCHITECTURE.md`` and the AST rules of the domains
(``docs/testing.md``: OPS-4, DP-8, BIL-5, BIL-8, API-3, API-6).

Every check reads the source as it is; none of them is tested on its own (``docs/testing.md``, "Tests of a test
helper"). A static check cannot see a name built at run time (``getattr`` with a computed string, string formatting).
"""

import ast
import re
from collections.abc import Iterable
from pathlib import Path
from typing import TypeIs, cast

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Table, UniqueConstraint

from app.core.db.models import SevdeskContact
from app.main import app
from app.services.billing import payers

REPO_ROOT = Path(__file__).resolve().parents[1]
APP = REPO_ROOT / "app"


def _relative(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def _package(path: Path) -> str:
    return ".".join(path.parent.relative_to(REPO_ROOT).parts)


def _sources(*paths: str) -> list[Path]:
    """The Python files of each path: a file as it is, a directory with its subpackages."""
    found: list[Path] = []
    for path in map(REPO_ROOT.joinpath, paths):
        found += [path] if path.is_file() else sorted(path.rglob("*.py"))
    return found


def _imports(tree: ast.AST, *, package: str) -> set[str]:
    """Every name a module imports, relative imports resolved: ``re`` for ``import re``, ``app.services.jobs`` for
    ``from app.services import jobs`` - each imported name is judged, not the package it comes from."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package.split(".")
            prefix = ".".join(base[: len(base) - (node.level - 1)]) if node.level else ""
            module = ".".join(part for part in (prefix, node.module or "") if part)
            names.update(f"{module}.{alias.name}" for alias in node.names)
    return names


def _within(name: str, prefixes: Iterable[str]) -> bool:
    return any(name == prefix or name.startswith(f"{prefix}.") for prefix in prefixes)


def _mentions(tree: ast.AST, names: set[str]) -> list[str]:
    """Where a module names one of ``names``: as a name, an attribute, an imported name or a string (``getattr``)."""
    found = []
    for node in ast.walk(tree):
        match node:
            case (
                ast.Name(id=name) | ast.Attribute(attr=name) | ast.alias(name=name) | ast.Constant(value=str(name))
            ) if name in names:
                found.append(f"{name} at line {node.lineno}")
    return found


# --- Import boundaries (OPS-4) ---

CROSSINGS: dict[str, tuple[str, ...]] = {
    "app/core/config.py": (
        "app.integrations.sevdesk.config",
        "app.integrations.graph.config",
        "app.integrations.alerts.config",
    )
}
"""The one direction the layering is crossed: ``Settings`` nests the integrations' settings (``ARCHITECTURE.md``)."""


@pytest.mark.parametrize(
    ("paths", "allowed"),
    [
        pytest.param(("app/core",), ("app.core",), id="core"),
        pytest.param(("app/integrations",), ("app.core", "app.integrations"), id="integrations"),
        pytest.param(("app/services/crm",), ("app.core", "app.services.crm"), id="crm-services"),
        pytest.param(
            ("app/api/v1/crm",),
            ("app.core", "app.api.v1.common", "app.services.crm", "app.api.v1.crm"),
            id="crm-api",
        ),
        pytest.param(("app/services/auth",), ("app.core", "app.services.auth"), id="auth-services"),
        # `accounts` imports the link service for the exchange's look-up and `action_tokens` imports `accounts`, so
        # the link service builds on `audit` and `errors` only, a lazy import included (bot-decoupling spec, P1-1).
        pytest.param(
            ("app/services/auth/discord_links.py",),
            ("app.core", "app.services.auth.audit", "app.services.auth.errors"),
            id="auth-discord-links",
        ),
        pytest.param(
            ("app/services/billing",),
            ("app.core", "app.integrations", "app.services.crm", "app.services.jobs", "app.services.billing"),
            id="billing-services",
        ),
        # The billing services translate integration errors; an endpoint does not even name one (billing spec,
        # "Errors from an integration").
        pytest.param(
            ("app/api/v1/billing",),
            ("app.core", "app.api.v1.common", "app.services.crm", "app.services.billing", "app.api.v1.billing"),
            id="billing-api",
        ),
        pytest.param(("app/services/jobs",), ("app.core", "app.services.jobs"), id="jobs"),
        pytest.param(
            ("app/services/calendar",),
            ("app.core", "app.integrations", "app.services.jobs", "app.services.calendar"),
            id="calendar-services",
        ),
        pytest.param(
            ("app/api/v1/calendar",),
            ("app.core", "app.api.v1.common", "app.services.calendar", "app.api.v1.calendar"),
            id="calendar-api",
        ),
        pytest.param(
            ("app/api/graph",),
            ("app.core", "app.api.v1.common", "app.services.calendar", "app.api.graph"),
            id="graph-routes",
        ),
    ],
)
def test_each_layer_imports_nothing_of_app_but_what_its_boundary_allows(
    paths: tuple[str, ...], allowed: tuple[str, ...]
):
    files = _sources(*paths)
    imported = {path: _imports(ast.parse(path.read_text()), package=_package(path)) for path in files}

    assert any(_within(name, ("app",)) for names in imported.values() for name in names), "the check sees imports"
    offenders = {
        _relative(path): found
        for path in files
        if (
            found := {
                name
                for name in imported[path]
                if _within(name, ("app",)) and not _within(name, allowed + CROSSINGS.get(_relative(path), ()))
            }
        )
    }
    assert offenders == {}


# --- The rule modules are pure: no session, no integration, no clock (OPS-4; money rule 7) ---

# What reads a clock (`datetime.now`, `date.today`, `time.*`, `uuid1`, `os.times`, the event loop's `time()`) or
# reaches out (a dynamic import, a file, the console).
FORBIDDEN_NAMES = {
    "now", "today", "utcnow", "time", "time_ns", "monotonic", "perf_counter", "process_time", "localtime", "gmtime",
    "uuid1", "times", "__import__", "import_module", "eval", "exec", "open", "print", "breakpoint", "input",
}  # fmt: skip


@pytest.mark.parametrize(
    ("path", "allowed"),
    [
        pytest.param(
            "app/services/billing/calendar_rules.py",
            {
                "re",
                "unicodedata",
                "collections.Counter",
                "collections.abc.Mapping",
                "dataclasses.dataclass",
                "dataclasses.field",
                "datetime.UTC",
                "datetime.datetime",
                "datetime.timedelta",
                "enum.StrEnum",
                "uuid.UUID",
            },
            id="billing-calendar-rules",
        ),
        pytest.param("app/services/billing/money.py", set(), id="billing-money"),
        pytest.param("app/services/billing/texts.py", set(), id="billing-texts"),
        pytest.param(
            "app/services/billing/berlin.py",
            {"datetime.date", "datetime.datetime", "zoneinfo.ZoneInfo"},
            id="billing-berlin",
        ),
        pytest.param(
            "app/services/billing/builder.py",
            {
                "collections.abc.Iterable",
                "collections.abc.Mapping",
                "collections.abc.Sequence",
                "dataclasses.dataclass",
                "datetime.date",
                "datetime.datetime",
                "datetime.timedelta",
                "enum.StrEnum",
                "uuid.UUID",
                "app.services.billing.texts",
                "app.services.billing.berlin.BILLING_TIME_ZONE",
                "app.services.billing.berlin.berlin_day",
                "app.services.billing.money.amount_cents",
                "app.services.billing.money.quantity",
            },
            id="billing-builder",
        ),
        pytest.param(
            "app/services/calendar/rules.py",
            {
                "re",
                "collections.abc.Iterable",
                "dataclasses.dataclass",
                "dataclasses.field",
                "enum.StrEnum",
                "typing.Protocol",
            },
            id="calendar-category-rules",
        ),
    ],
)
def test_the_rule_modules_import_only_their_allowlist_and_read_no_clock(path: str, allowed: set[str]):
    """Exactly what each module imports - a new import is a decision the allowlist records - and no use of
    ``FORBIDDEN_NAMES``. What an allowed import does inside (``re``, ``datetime``) is trusted."""
    (source,) = _sources(path)
    tree = ast.parse(source.read_text())

    assert (_imports(tree, package=_package(source)), _mentions(tree, FORBIDDEN_NAMES)) == (allowed, [])


# --- Outbound calls (DP-8) ---

TRANSPORT = "app/integrations/transport.py"
NETWORK_MODULES = (
    "httpx", "httpx2", "httpcore", "httpcore2", "requests", "aiohttp", "urllib3", "urllib.request", "http.client",
    "socket", "ssl", "asyncio.open_connection", "importlib",
)  # fmt: skip
NETWORK_CALLS = {"open_connection", "create_connection", "sock_connect", "__import__"}


def _network_use(path: Path) -> list[str]:
    """The network modules a module imports and the network calls it names."""
    tree = ast.parse(path.read_text())
    imported = sorted(name for name in _imports(tree, package=_package(path)) if _within(name, NETWORK_MODULES))
    return imported + _mentions(tree, NETWORK_CALLS)


def test_only_the_transport_reaches_the_network():
    offenders = {_relative(path): found for path in _sources("app") if (found := _network_use(path))}

    assert offenders.pop(TRANSPORT, None), "the check sees the transport's own use"
    assert offenders == {}


def test_only_the_graph_token_request_sends_a_form_as_a_read():
    """``IntegrationHttp.read_form`` sends a POST past ``dry_run`` and ``OutcomeUnknownError`` (ADR 0010, points 3 and
    6), so only the token request, which changes nothing, may name it."""
    users = {_relative(path) for path in _sources("app") if _mentions(ast.parse(path.read_text()), {"read_form"})}

    assert users == {"app/integrations/graph/credential.py"}


# --- Endpoints carry no boilerplate (API-3, API-6; api-conventions spec) ---

ROUTE_DECORATORS = {"get", "post", "put", "patch", "delete"}
# Where the type of an endpoint parameter may come from: the package's own vocabulary and the shared one.
ALIAS_SOURCES = {".params", ".schemas", "app.api.v1.common"}


def _endpoints(tree: ast.AST) -> list[ast.AsyncFunctionDef]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef)
        and any(
            isinstance(decorator, ast.Call)
            and isinstance(decorator.func, ast.Attribute)
            and decorator.func.attr in ROUTE_DECORATORS
            for decorator in node.decorator_list
        )
    ]


def _boilerplate(tree: ast.AST) -> list[str]:
    """A caught error (``try/except``, ``suppress``), an ``HTTPException``, and an endpoint parameter that is not a bare
    alias imported from the vocabulary (an inline ``Path()``, ``Query()`` or ``Depends()`` hides in a default)."""
    found = [f"try/except at line {node.lineno}" for node in ast.walk(tree) if isinstance(node, (ast.Try, ast.TryStar))]
    found += _mentions(tree, {"HTTPException", "suppress"})
    imported_from = {
        alias.asname or alias.name: "." * node.level + (node.module or "")
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }
    for endpoint in _endpoints(tree):
        if endpoint.args.defaults or any(default is not None for default in endpoint.args.kw_defaults):
            found.append(f"{endpoint.name}: a parameter has a default")
        if endpoint.args.vararg or endpoint.args.kwarg:
            found.append(f"{endpoint.name}: takes *args or **kwargs")
        for argument in [*endpoint.args.posonlyargs, *endpoint.args.args, *endpoint.args.kwonlyargs]:
            if argument.arg == "_":
                found.append(f"{endpoint.name}: parameter named _")
            annotation = argument.annotation
            is_alias = isinstance(annotation, ast.Name) and (
                imported_from.get(annotation.id) in ALIAS_SOURCES
                or (annotation.id == "Response" and imported_from.get("Response") == "fastapi")
            )
            if not is_alias:
                found.append(f"{endpoint.name}: parameter {argument.arg} is not typed by an alias")
    return found


@pytest.mark.parametrize("package", ["app/api/v1/crm", "app/api/v1/billing", "app/api/v1/calendar", "app/api/graph"])
def test_the_endpoints_neither_catch_errors_nor_raise_http_exceptions_and_type_every_parameter_by_an_alias(
    package: str,
):
    trees = {_relative(path): ast.parse(path.read_text()) for path in _sources(package)}

    assert any(_endpoints(tree) for tree in trees.values())
    assert {module: found for module, tree in trees.items() if (found := _boilerplate(tree))} == {}


# --- Billing ---

LESSONS = "/api/v1/billing/lessons"
LESSON_ID = "00000000-0000-0000-0000-0000000000aa"


async def test_no_route_deletes_a_lesson():
    """BIL-5, money rule 14: "remove" is `not_held`; only the calendar import deletes, and never through a route.
    Both the contract and the running app are asked, so a route left out of the schema cannot hide."""
    documented = {
        method for template, item in app.openapi()["paths"].items() if template.startswith(LESSONS) for method in item
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        statuses = [(await client.delete(path)).status_code for path in (LESSONS, f"{LESSONS}/{LESSON_ID}")]

    assert documented == {"get", "post", "patch", "put"}
    assert statuses == [405, 405]


def test_the_contact_link_lookup_covers_every_unique_key_of_its_table():
    """BIL-8: ``link_sevdesk_contact`` retries an insert that did nothing while its look finds nothing in the way; a
    unique key the look does not cover would make it retry forever, so every key of the table is one it covers."""
    table = cast(Table, SevdeskContact.__table__)
    unique_keys = {tuple(table.primary_key.columns.keys())}
    unique_keys |= {
        tuple(constraint.columns.keys()) for constraint in table.constraints if isinstance(constraint, UniqueConstraint)
    }
    unique_keys |= {tuple(index.columns.keys()) for index in table.indexes if index.unique}

    assert unique_keys == {(key.key,) for key in payers.SEVDESK_CONTACT_KEYS}


@pytest.mark.parametrize(
    "path",
    [
        "app/services/billing/payment_requests.py",
        "app/services/billing/money.py",
        "app/services/billing/builder.py",
        "app/services/billing/preview.py",
        "app/services/billing/prepaid.py",
        "app/services/billing/statement.py",
        "app/services/billing/invoice_create.py",
        "app/services/billing/invoice_actions.py",
        "app/services/billing/payment_state.py",
        "app/services/billing/topups.py",
    ],
)
def test_a_money_module_holds_no_float(path: str):
    """BIL-16, money rule 1: an amount is ``int`` cents - the lookup's open amount from ``Money``, the builders' and
    the preview's from rule G, a credit account's balance summed in SQL, a refresh's paid and open amounts - with no
    ``float``, no float literal and no true division in the module."""
    (source,) = _sources(path)
    tree = ast.parse(source.read_text())
    found = _mentions(tree, {"float"})
    found += [
        f"a float literal at line {node.lineno}"
        for node in ast.walk(tree)
        if type(node) is ast.Constant and type(node.value) is float
    ]
    found += [
        f"a true division at line {node.lineno}"
        for node in ast.walk(tree)
        if isinstance(node, (ast.BinOp, ast.AugAssign)) and isinstance(node.op, ast.Div)
    ]

    assert found == []


OWN_SESSIONS = {"app/api/v1/billing/invoices.py": {"create_invoice"}, "app/api/v1/billing/prepaid.py": {"create_topup"}}
"""The billing endpoints whose service opens its own sessions: the create - of a top-up too - commits its pending row
before the sevDesk call and stores the outcome after it (billing spec, SF6-1, SFP-2a)."""
DATABASE_NAMES = {"BillingDatabase", "Database", "get_database"}


def test_only_the_invoice_create_takes_the_database_every_other_billing_endpoint_the_request_session():
    """BIL-50, money rule 8: the request's ``DBSession`` is one transaction that commits after the endpoint returns,
    so an endpoint that calls sevDesk on it would send before its pending row is committed."""
    found: dict[str, set[str]] = {}
    for path in _sources("app/api/v1/billing"):
        tree = ast.parse(path.read_text())
        imported = {
            alias.asname or alias.name: alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            for alias in node.names
        }
        for endpoint in _endpoints(tree):
            # Every name in the parameters' annotations and defaults, under the name it was imported as: the alias,
            # or the type or its dependency spelled out (`Annotated[Database, Depends(get_database)]`).
            named = {
                imported.get(name, name)
                for node in ast.walk(endpoint.args)
                if isinstance(node, ast.Name | ast.Attribute)
                for name in [node.id if isinstance(node, ast.Name) else node.attr]
            }
            if named & DATABASE_NAMES:
                found.setdefault(_relative(path), set()).add(endpoint.name)

    assert found == OWN_SESSIONS


SEVDESK_WRITES = {"save_invoice"}
"""The sevDesk client's writes: ``saveInvoice``, which creates a draft (decision B; SF6-8 adds the send call)."""
REFUSED_SEVDESK_CALLS = {"send", "enshrine", "cancel", "book", "remind", "delete"}
"""Words no method name of the client holds (``bookkeeping_version`` reads)."""


def test_the_sevdesk_client_writes_drafts_only_and_no_billing_service_reaches_past_it():
    """BIL-20: the client's one write is ``saveInvoice``; no method sends, enshrines, cancels, books, reminds or
    deletes, and no billing service touches the client's raw ``http``, which the spike alone uses."""
    tree = ast.parse((APP / "integrations" / "sevdesk" / "client.py").read_text())
    [client] = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "SevdeskClient"]
    methods = [node for node in client.body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
    writers = {
        method.name
        for method in methods
        for node in ast.walk(method)
        if isinstance(node, ast.Attribute) and node.attr == "write"
    }
    refused = [method.name for method in methods if REFUSED_SEVDESK_CALLS & set(method.name.split("_"))]
    raw = [
        f"{_relative(path)}:{node.lineno}"
        for path in _sources("app/services/billing")
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Attribute) and node.attr == "http"
    ]

    assert (writers, refused, raw) == (SEVDESK_WRITES, [], [])


SEVDESK_CONTACT_WRITER = "app/services/billing/payers.py"
# The table named in SQL text: qualified by its schema, quoted or not, or right after a keyword that writes or reads.
SEVDESK_CONTACT_IN_TEXT = re.compile(
    r'\bext"?\s*\.\s*"?sevdesk_contact\b|\b(?:from|into|update|join|table)\s+"?sevdesk_contact\b', re.IGNORECASE
)
TABLE_CONSTRUCTORS = {"table", "Table", "TableClause"}


def _sevdesk_contact_uses(source: str) -> list[str]:
    """What in a source file could write ``ext.sevdesk_contact``.

    Flagged: the model under any name it is imported as, unless it is a type annotation or the owner of a column
    used as an operand (``SevdeskContact.party_id == ...``, the CRM's delete guard) - so a construction, ``insert``,
    ``update``, ``delete``, ``select`` (whose rows could be changed), ``__table__`` and a column's ``.table`` are
    flagged; the party's relationship ``.sevdesk_contact``; the table built by name (``table("sevdesk_contact")``);
    and the table named in SQL text (``SEVDESK_CONTACT_IN_TEXT``), docstrings aside.

    Not seen: the table unqualified in SQL text outside the keywords above (a ``search_path`` that includes ``ext``),
    the table reached by iterating the metadata, or a write through an instance some other path loaded without naming
    the model.
    """
    tree = ast.parse(source)
    parents = {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    imported = {
        alias.asname or alias.name: alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }
    names = {"SevdeskContact"} | {name for name, original in imported.items() if original == "SevdeskContact"}
    constructors = TABLE_CONSTRUCTORS | {name for name, original in imported.items() if original in TABLE_CONSTRUCTORS}
    columns = set(SevdeskContact.__table__.columns.keys())

    def is_model(node: ast.AST) -> TypeIs[ast.Name | ast.Attribute]:
        return (isinstance(node, ast.Name) and node.id in names) or (
            isinstance(node, ast.Attribute) and node.attr == "SevdeskContact"
        )

    def is_operand(column: ast.Attribute) -> bool:
        """A column read as it is - not the receiver of another attribute such as ``.table``."""
        parent = parents.get(id(column))
        return not (isinstance(parent, ast.Attribute) and parent.value is column)

    annotations = [
        node.annotation for node in ast.walk(tree) if isinstance(node, (ast.arg, ast.AnnAssign)) and node.annotation
    ] + [
        node.returns
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns
    ]
    reads = {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr in columns and is_model(node.value) and is_operand(node)
    } | {id(node) for annotation in annotations for node in ast.walk(annotation)}
    found = [
        f"SevdeskContact at line {node.lineno}" for node in ast.walk(tree) if is_model(node) and id(node) not in reads
    ]
    found += [
        f"Party.sevdesk_contact at line {node.lineno}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr == "sevdesk_contact"
    ]
    found += [
        f"the table built by name at line {node.lineno}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Name) and node.func.id in constructors)
            or (isinstance(node.func, ast.Attribute) and node.func.attr in TABLE_CONSTRUCTORS)
        )
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and node.args[0].value == "sevdesk_contact"
    ]
    # A string that is a statement of its own - a docstring - does nothing.
    docstrings = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    found += [
        f"the table in text at line {node.lineno}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and SEVDESK_CONTACT_IN_TEXT.search(node.value)
        and id(node) not in docstrings
    ]
    return found


def test_only_the_payer_service_writes_sevdesk_contacts():
    """BIL-8, OPS-4: ``payers.py`` is the one writer of ``ext.sevdesk_contact`` (billing spec, SF3-1); the models that
    define the table are no writer."""
    models = APP / "core/db/models"
    writers = {
        _relative(path)
        for path in _sources("app")
        if models not in path.parents and _sevdesk_contact_uses(path.read_text())
    }

    assert writers == {SEVDESK_CONTACT_WRITER}
