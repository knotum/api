import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.core.auth import AuthSettings, Scope, validate_access_token
from app.core.db.models import (
    ApplicationClient,
    ApplicationClientScopeGrant,
    ApplicationClientSecret,
    ApplicationClientStatus,
    AuthAuditLog,
    PermissionScope,
)
from app.services.auth import (
    ApplicationClientAlreadyExistsError,
    ApplicationClientSecretNotFoundError,
    BootstrappedApplicationClient,
    InvalidClientCredentialsError,
    InvalidClientScopeError,
    bootstrap_application_client,
    create_application_client,
    create_application_client_secret,
    create_client_secret,
    grant_application_client_scopes,
    issue_client_token,
    list_application_clients,
    revoke_application_client_scope,
    revoke_application_client_secret,
    seed_default_scopes,
    update_application_client,
)


@pytest.mark.db
async def test_bootstrap_application_client_creates_the_client_once_and_keeps_its_usable_secret(session):
    first = await _bootstrap_integration_client(session)
    second = await _bootstrap_integration_client(session)
    clients = (await session.execute(select(ApplicationClient))).scalars().all()
    secrets = (await session.execute(select(ApplicationClientSecret))).scalars().all()
    audit_logs = (await session.execute(select(AuthAuditLog))).scalars().all()
    grants = (await session.execute(select(ApplicationClientScopeGrant))).scalars().all()

    assert first.created_client is True
    assert first.created_secret is not None
    assert first.created_secret.plaintext not in first.created_secret.secret.secret_hash
    assert first.client.client_id == "integration"
    assert first.client.status == ApplicationClientStatus.ACTIVE
    assert first.granted_scopes == frozenset({"auth:clients:manage", "auth:users:manage"})
    assert (second.created_client, second.created_secret) == (False, None)
    assert (len(clients), len(secrets)) == (1, 1)
    assert sorted(grant.scope_key for grant in grants) == ["auth:clients:manage", "auth:users:manage"]
    assert [log.event_type for log in audit_logs] == [
        "application_client.created",
        "scope_grant.added",
        "scope_grant.added",
        "client_secret.created",
    ]


@pytest.mark.db
async def test_bootstrap_application_client_creates_new_secret_when_existing_is_revoked(session):
    first_result = await _bootstrap_integration_client(session)
    assert first_result.created_secret is not None
    first_result.created_secret.secret.revoked_at = datetime.now(UTC)
    await session.flush()

    second_result = await _bootstrap_integration_client(session)
    secrets = (await session.execute(select(ApplicationClientSecret))).scalars().all()

    assert second_result.created_secret is not None
    assert len(secrets) == 2


@pytest.mark.db
async def test_create_application_client_lists_client_and_writes_audit(session):
    client = await create_application_client(
        session,
        client_id="integration",
        name="Integration",
        description="External integration",
    )
    clients, total = await list_application_clients(session)
    audit_logs = (await session.execute(select(AuthAuditLog))).scalars().all()

    assert client.client_id == "integration"
    assert [client.client_id for client in clients] == ["integration"]
    assert total == 1
    assert [(log.event_type, log.success) for log in audit_logs] == [("application_client.created", True)]


@pytest.mark.db
async def test_list_application_clients_pages_by_client_id_and_counts_all(session):
    for client_id in ("delta", "alpha", "charlie", "bravo"):
        await create_application_client(session, client_id=client_id, name=client_id.title())

    page, total = await list_application_clients(session, limit=2, offset=1)

    assert [client.client_id for client in page] == ["bravo", "charlie"]
    assert total == 4


@pytest.mark.db
async def test_create_application_client_rejects_duplicate_client_id(session):
    await create_application_client(session, client_id="integration", name="Integration")

    with pytest.raises(ApplicationClientAlreadyExistsError):
        await create_application_client(session, client_id="integration", name="Integration 2")


@pytest.mark.db
async def test_update_application_client_can_disable_and_clear_description(session):
    await create_application_client(session, client_id="integration", name="Integration", description="old")

    client = await update_application_client(
        session,
        client_id="integration",
        name="Integration API",
        description=None,
        update_description=True,
        status=ApplicationClientStatus.DISABLED,
    )
    audit_logs = (await session.execute(select(AuthAuditLog))).scalars().all()

    assert client.name == "Integration API"
    assert client.description is None
    assert client.status == ApplicationClientStatus.DISABLED
    assert [log.event_type for log in audit_logs] == [
        "application_client.created",
        "application_client.disabled",
    ]


@pytest.mark.db
async def test_create_application_client_secret_and_revoke_by_client_id(session):
    client = await create_application_client(session, client_id="integration", name="Integration")
    created_secret = await create_application_client_secret(session, client_id="integration", label="primary")

    await revoke_application_client_secret(session, client_id="integration", secret_id=created_secret.secret.id)
    audit_logs = (await session.execute(select(AuthAuditLog))).scalars().all()

    assert created_secret.plaintext not in created_secret.secret.secret_hash
    assert created_secret.secret.application_client_id == client.id
    assert created_secret.secret.revoked_at is not None
    assert [log.event_type for log in audit_logs] == [
        "application_client.created",
        "client_secret.created",
        "client_secret.revoked",
    ]


@pytest.mark.db
async def test_revoke_application_client_secret_rejects_unknown_secret(session):
    await create_application_client(session, client_id="integration", name="Integration")

    with pytest.raises(ApplicationClientSecretNotFoundError):
        await revoke_application_client_secret(
            session,
            client_id="integration",
            secret_id=uuid.uuid4(),
        )


@pytest.mark.db
async def test_grant_and_revoke_application_client_scopes(session):
    await seed_default_scopes(session)
    await create_application_client(session, client_id="integration", name="Integration")

    client = await grant_application_client_scopes(
        session,
        client_id="integration",
        scopes=[Scope.AUTH_CLIENTS_MANAGE, Scope.AUTH_USERS_MANAGE],
    )
    await revoke_application_client_scope(session, client_id="integration", scope_key=Scope.AUTH_CLIENTS_MANAGE.value)
    grants = (await session.execute(select(ApplicationClientScopeGrant))).scalars().all()
    audit_logs = (await session.execute(select(AuthAuditLog))).scalars().all()

    assert sorted(grant.scope_key for grant in client.scope_grants) == ["auth:clients:manage", "auth:users:manage"]
    assert [grant.scope_key for grant in grants] == ["auth:users:manage"]
    assert [log.event_type for log in audit_logs] == [
        "application_client.created",
        "scope_grant.added",
        "scope_grant.added",
        "scope_grant.removed",
    ]


@pytest.mark.parametrize(
    ("granted", "requested", "expected"),
    [
        pytest.param(
            ["auth:clients:manage", "auth:users:manage"], ["auth:users:manage"], "auth:users:manage", id="one of two"
        ),
        pytest.param(
            ["auth:users:manage", "auth:clients:manage"],
            None,
            "auth:clients:manage auth:users:manage",
            id="nothing requested",
        ),
        pytest.param(
            ["auth:users:manage", "auth:clients:manage"],
            "auth:users:manage auth:clients:manage",
            "auth:clients:manage auth:users:manage",
            id="a space-separated string",
        ),
        pytest.param(["crm:read"], "crm:read:own", "crm:read:own", id="the own variant of a grant"),
    ],
)
@pytest.mark.db
async def test_issue_client_token_issues_the_requested_or_every_granted_scope(
    session, granted: list[str], requested: list[str] | str | None, expected: str
):
    client, secret, plaintext_secret = await _create_client_with_secret_and_scopes(session, scopes=granted)

    token = await issue_client_token(
        session,
        _settings(),
        client_id=client.client_id,
        client_secret=plaintext_secret,
        requested_scopes=requested,
        now=datetime.now(UTC),
    )
    principal = validate_access_token(token.access_token, _settings())
    audit_logs = await _token_audit_logs(session)

    assert token.scope == expected
    assert principal.principal_id == client.id
    assert principal.client_id == client.client_id
    assert principal.scopes == frozenset(expected.split())
    assert secret.last_used_at is not None
    assert [(log.event_type, log.success) for log in audit_logs] == [("token.issued", True)]


@pytest.mark.parametrize("breakage", ["wrong secret", "disabled client", "revoked secret", "expired secret"])
@pytest.mark.db
async def test_issue_client_token_refuses_every_broken_client_credential_and_records_the_denial(session, breakage):
    # An expired secret is created expired: the service must keep the expiry it is given.
    expires_at = datetime.now(UTC) - timedelta(minutes=1) if breakage == "expired secret" else None
    client, secret, plaintext_secret = await _create_client_with_secret_and_scopes(
        session, scopes=["auth:clients:manage"], expires_at=expires_at
    )
    match breakage:
        case "wrong secret":
            plaintext_secret = "wrong-secret"
        case "disabled client":
            client.status = ApplicationClientStatus.DISABLED
        case "revoked secret":
            secret.revoked_at = datetime.now(UTC)
    await session.flush()

    with pytest.raises(InvalidClientCredentialsError):
        await issue_client_token(session, _settings(), client_id=client.client_id, client_secret=plaintext_secret)

    audit_logs = await _token_audit_logs(session)
    assert [(log.event_type, log.success, log.principal_id) for log in audit_logs] == [
        ("token.denied", False, str(client.id))
    ]


@pytest.mark.db
async def test_issue_client_token_ignores_inactive_grants(session):
    client, _secret, plaintext_secret = await _create_client_with_secret_and_scopes(
        session,
        scopes=["auth:clients:manage"],
        active=False,
    )

    with pytest.raises(InvalidClientScopeError):
        await issue_client_token(
            session,
            _settings(),
            client_id=client.client_id,
            client_secret=plaintext_secret,
        )


async def _create_client_with_secret_and_scopes(
    session,
    *,
    scopes: list[str],
    active: bool = True,
    expires_at: datetime | None = None,
) -> tuple[ApplicationClient, ApplicationClientSecret, str]:
    client = ApplicationClient(client_id="integration", name="Integration")
    session.add(client)
    await session.flush()

    created_secret = await create_client_secret(session, application_client_id=client.id, expires_at=expires_at)

    for scope_key in scopes:
        permission_scope = PermissionScope(
            key=scope_key,
            description=f"{scope_key} scope",
            active=active,
        )
        session.add(permission_scope)
        session.add(ApplicationClientScopeGrant(application_client=client, permission_scope=permission_scope))

    await session.flush()
    return client, created_secret.secret, created_secret.plaintext


async def _bootstrap_integration_client(session) -> BootstrappedApplicationClient:
    return await bootstrap_application_client(
        session, client_id="integration", scopes=(Scope.AUTH_CLIENTS_MANAGE, Scope.AUTH_USERS_MANAGE)
    )


def _settings() -> AuthSettings:
    return AuthSettings(secret_key=SecretStr("test-signing-secret-with-at-least-32-bytes"))


async def _token_audit_logs(session) -> list[AuthAuditLog]:
    return (
        (
            await session.execute(
                select(AuthAuditLog).where(AuthAuditLog.event_type.in_(["token.issued", "token.denied"]))
            )
        )
        .scalars()
        .all()
    )
