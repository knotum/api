"""Contract-level assertions over the generated OpenAPI document (API-1, API-4, API-5, AUTH-24)."""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.api.v1.common import ErrorResponse
from app.main import app

HTTP_METHODS = {"get", "put", "post", "delete", "patch", "head", "options", "trace"}
OPERATION_ID_PATTERN = re.compile(r"(auth|billing|calendar|crm|system)_[a-z0-9_]+")
COMMITTED_OPENAPI_PATH = Path(__file__).resolve().parents[2] / "openapi.json"


@pytest.fixture(scope="module")
def schema() -> dict[str, Any]:
    return app.openapi()


def test_committed_contract_survives_a_javascript_round_trip():
    """release-please's `json` extra-file updater rewrites the whole file with JavaScript's
    JSON.parse + JSON.stringify. JavaScript has one numeric type, so an integer-valued float like
    `50.0` comes back as `50`, and `just openapi-check` would then find the file stale on every
    release PR."""
    text = COMMITTED_OPENAPI_PATH.read_text()
    float_tokens: list[str] = []
    json.loads(text, parse_float=float_tokens.append)

    integer_valued = [token for token in float_tokens if float(token).is_integer()]
    assert integer_valued == []


def _operations(schema: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    return [
        (method.upper(), path, operation)
        for path, item in schema["paths"].items()
        for method, operation in item.items()
        if method in HTTP_METHODS
    ]


def test_every_secured_operation_references_the_one_security_scheme(schema: dict[str, Any]):
    secured = [
        (method, path, operation["security"])
        for method, path, operation in _operations(schema)
        if "security" in operation
    ]

    assert set(schema["components"]["securitySchemes"]) == {"OAuth2"}
    assert secured
    for method, path, security in secured:
        assert all(set(requirement) == {"OAuth2"} for requirement in security), f"{method} {path}"


def test_operation_ids_are_unique_and_prefixed_with_the_one_tag_of_their_domain(schema: dict[str, Any]):
    operations = _operations(schema)
    operation_ids = [operation["operationId"] for _, _, operation in operations]

    assert len(operation_ids) == len(set(operation_ids))
    for method, path, operation in operations:
        assert OPERATION_ID_PATTERN.fullmatch(operation["operationId"]), f"{method} {path}"
        assert operation["operationId"].startswith(f"{operation['tags'][0]}_"), f"{method} {path}"
        assert len(operation["tags"]) == 1, f"{method} {path}"


def test_bearer_auth_errors_are_documented_exactly_where_a_token_is_required(schema: dict[str, Any]):
    guarded = 0
    for method, path, operation in _operations(schema):
        responses = operation["responses"]
        if operation.get("security"):
            guarded += 1
            assert _documents_bearer_401(responses), f"{method} {path}"
            if _requires_a_scope(operation):
                assert _documents_scope_403(responses), f"{method} {path}"
            else:
                # Any valid token passes (``GET /auth/me``), so there is no 403 to document.
                assert "403" not in responses, f"{method} {path}"
        else:
            # An unguarded operation may own a 401 (the token endpoint's ``invalid_client``), but
            # never the derived bearer-token one, and no 403.
            assert not _documents_bearer_401(responses), f"{method} {path}"
            assert "403" not in responses, f"{method} {path}"

    assert guarded


def _requires_a_scope(operation: dict[str, Any]) -> bool:
    return any(scopes for requirement in operation["security"] for scopes in requirement.values())


def _documents_bearer_401(responses: dict[str, Any]) -> bool:
    examples = responses.get("401", {}).get("content", {}).get("application/json", {}).get("examples", {})
    return {"missing_token", "invalid_token"} <= set(examples)


def _documents_scope_403(responses: dict[str, Any]) -> bool:
    forbidden = responses.get("403", {})
    examples = forbidden.get("content", {}).get("application/json", {}).get("examples", {})
    return "forbidden" in examples and "Missing required scope" in forbidden.get("description", "")


# Older than the criterion and still undescribed: the client routes and the health checks.
UNDESCRIBED_SCHEMAS = re.compile(r"ApplicationClient\w*|CreatedClientSecretResponse|\w*HealthCheckResponse")
UNDESCRIBED_PATHS = ("/health", "/api/v1/auth/clients")


def test_every_property_and_parameter_is_described(schema: dict[str, Any]):
    """The standing criterion of the CRM API and user-authentication specs, over every domain: a generated client
    shows these descriptions, so none may be missing."""
    undescribed = [
        f"{name}.{prop}"
        for name, component in schema["components"]["schemas"].items()
        if not UNDESCRIBED_SCHEMAS.fullmatch(name)
        for prop, definition in component.get("properties", {}).items()
        if not definition.get("description", "").strip()
    ] + [
        f"{method} {path} {parameter['name']}"
        for method, path, operation in _operations(schema)
        if not path.startswith(UNDESCRIBED_PATHS)
        for parameter in operation.get("parameters", [])
        if not parameter.get("description", "").strip()
    ]

    assert undescribed == []


def test_framework_validation_schemas_are_not_part_of_the_contract(schema: dict[str, Any]):
    assert "HTTPValidationError" not in schema["components"]["schemas"]
    assert "ValidationError" not in schema["components"]["schemas"]


def test_contract_has_no_dangling_refs(schema: dict[str, Any]):
    known = {f"#/components/schemas/{name}" for name in schema["components"]["schemas"]}

    assert _refs(schema) - known == set()


def test_every_documented_error_body_is_the_envelope(schema: dict[str, Any]):
    envelope = {"$ref": "#/components/schemas/ErrorResponse"}
    checked = 0
    for method, path, operation in _operations(schema):
        for status, response in operation["responses"].items():
            if status.startswith("2") or "content" not in response:
                continue
            checked += 1
            assert response["content"]["application/json"]["schema"] == envelope, f"{method} {path} {status}"

    assert checked


def test_no_operation_returns_a_bare_array(schema: dict[str, Any]):
    bare = [
        f"{method} {path}"
        for method, path, operation in _operations(schema)
        for status, response in operation["responses"].items()
        if status.startswith("2")
        and response.get("content", {}).get("application/json", {}).get("schema", {}).get("type") == "array"
    ]

    assert bare == []


def test_every_list_takes_the_page_window_and_answers_a_page(schema: dict[str, Any]):
    """The window every list documents is the one ``PageParams`` enforces (API-4)."""
    lists = 0
    for method, path, operation in _operations(schema):
        answer = operation["responses"].get("200", {}).get("content", {}).get("application/json", {}).get("schema", {})
        if not answer.get("$ref", "").startswith("#/components/schemas/Page_"):
            continue
        lists += 1
        parameters = {parameter["name"]: parameter["schema"] for parameter in operation["parameters"]}
        limit, offset = parameters["limit"], parameters["offset"]
        assert (limit["default"], limit["minimum"], limit["maximum"]) == (50, 1, 100), f"{method} {path}"
        assert (offset["default"], offset["minimum"]) == (0, 0), f"{method} {path}"

    assert lists >= 6


def test_every_documented_error_example_is_a_valid_envelope(schema: dict[str, Any]):
    examples = [
        (f"{method} {path} {status}", example)
        for method, path, operation in _operations(schema)
        for status, response in operation["responses"].items()
        if not status.startswith("2")
        for example in _examples(response)
    ]

    assert len(examples) > 100
    for where, example in examples:
        envelope = ErrorResponse.model_validate(example)
        assert envelope.code, where


def _examples(response: dict[str, Any]) -> list[dict[str, Any]]:
    content = response.get("content", {}).get("application/json", {})
    named = [example["value"] for example in content.get("examples", {}).values()]
    return [*named, *([content["example"]] if "example" in content else [])]


def _refs(node: Any) -> set[str]:
    if isinstance(node, dict):
        own = {node["$ref"]} if isinstance(node.get("$ref"), str) else set()
        return own.union(*(_refs(value) for value in node.values()))
    if isinstance(node, list):
        return set().union(*(_refs(value) for value in node))
    return set()


# A Discord snowflake - of a user, guild, channel or role - by the name of the property or parameter holding it.
DISCORD_ID_NAME = re.compile(r"discord|guild|channel|snowflake")
JAVASCRIPT_MAX_SAFE_INTEGER = 2**53 - 1


def test_no_discord_id_is_a_json_number(schema: dict[str, Any]):
    """Snowflakes exceed 2^53, so JavaScript - the portal, release-please's rewrite of `openapi.json` - would round
    a JSON number: every Discord ID is a decimal string on the wire (bot-decoupling spec, decision I)."""
    discord_ids = [(where, node) for where, name, node in _named_schemas(schema) if DISCORD_ID_NAME.search(name)]

    assert discord_ids, "the contract names Discord IDs (`discord_user_id`), so the check must see some"
    assert [where for where, node in discord_ids if _admits_a_number(node)] == []


# A plaintext secret by the name of the property holding it; `token_type` is the token's kind, no secret.
SECRET_NAME = re.compile(r"(^|_)(token|secret)$")


def test_every_token_or_secret_a_response_carries_is_typed_plaintext_secret(schema: dict[str, Any]):
    """`no-store` follows from `PlaintextSecret` alone (AUTH-24): a secret typed plain `str` would leave its route
    cacheable unnoticed, so every `token` or `secret` string a response reaches says `format: password`."""
    secrets = [
        (where, strings)
        for where, name, node in _named_schemas(_response_schemas(schema))
        if SECRET_NAME.search(name) and name != "token_type" and (strings := _strings(node))
    ]

    assert secrets, "the responses carry tokens (`access_token`), so the check must see some"
    assert [where for where, strings in secrets if any(s.get("format") != "password" for s in strings)] == []


def test_the_committed_contract_holds_no_integer_javascript_would_round():
    """An example or a bound above 2^53, written as a JSON number, comes back changed from JavaScript's JSON.parse."""
    unsafe: list[str] = []

    def parse_int(token: str) -> int:
        if abs(int(token)) > JAVASCRIPT_MAX_SAFE_INTEGER:
            unsafe.append(token)
        return int(token)

    json.loads(COMMITTED_OPENAPI_PATH.read_text(), parse_int=parse_int)

    assert unsafe == []


def _named_schemas(node: Any, where: str = "#") -> Iterator[tuple[str, str, Any]]:
    """Every property and parameter of an OpenAPI document: where it sits, its name and its schema."""
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            for name, definition in properties.items():
                yield f"{where}/properties/{name}", name, definition
        if node.get("in") in ("path", "query", "header", "cookie") and isinstance(node.get("name"), str):
            yield where, node["name"], node.get("schema", {})
        for key, value in node.items():
            yield from _named_schemas(value, f"{where}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _named_schemas(value, f"{where}/{index}")


def _response_schemas(schema: dict[str, Any]) -> dict[str, Any]:
    """Every component schema a response reaches, through any number of `$ref`s - no request body's."""
    components = schema["components"]["schemas"]
    reached: dict[str, Any] = {}
    pending: list[Any] = [operation["responses"] for _, _, operation in _operations(schema)]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and (name := ref.rsplit("/", 1)[1]) not in reached:
                reached[name] = components[name]
                pending.append(components[name])
            pending.extend(node.values())
        elif isinstance(node, list):
            pending.extend(node)
    return reached


def _strings(node: Any) -> list[dict[str, Any]]:
    """The string schemas a property admits: itself, or the members of its `anyOf`."""
    if not isinstance(node, dict):
        return []
    return [member for member in [node, *node.get("anyOf", [])] if member.get("type") == "string"]


def _admits_a_number(node: Any) -> bool:
    """Whether a schema, or anything nested in it (`items`, `anyOf`), admits a JSON number."""
    if isinstance(node, dict):
        return node.get("type") in ("integer", "number") or any(_admits_a_number(value) for value in node.values())
    if isinstance(node, list):
        return any(_admits_a_number(value) for value in node)
    return False
