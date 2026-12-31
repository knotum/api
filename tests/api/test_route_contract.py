"""One test per route the app serves: who may call it, and what each of its domain errors answers.

AUTH-2, AUTH-3, AUTH-24, BIL-1, CAL-10 and CRM-14 (the guard), API-2, API-3 and API-5 (the domain errors and their
documentation). ``ROUTES`` names every route with the scope it demands, which must follow its domain's rule; a route
added without a row fails here, one left out of `openapi.json` too unless ``HIDDEN`` names it. Each error row stubs
the service function the route calls, raises the error with an internal message and pins the status, ``code`` and
``detail`` a client sees; every route documents exactly the codes of its rows and its ``declared`` ones.

A second test per route guards AUTH-25: `no-store` exactly where a response carries a plaintext secret.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute, iter_route_contexts

from app.core.auth import DiscordLogin, Login, PasswordLogin, Principal, Scope, UserPrincipal
from app.core.auth import dependencies as auth_dependencies
from app.core.auth.roles import Role
from app.core.auth.scopes import CLIENT_ONLY_SCOPES, VOUCHED_SCOPES
from app.core.errors import DomainError
from app.main import app
from app.services.auth import (
    ApplicationClientAlreadyExistsError,
    ApplicationClientNotFoundError,
    ApplicationClientScopeGrantNotFoundError,
    ApplicationClientSecretNotFoundError,
    InvalidClientScopeError,
)
from app.services.auth import action_tokens as action_tokens_service
from app.services.auth.errors import (
    DiscordAccountAlreadyLinkedError,
    DiscordLinkNotFoundError,
    InvalidActionTokenError,
    LinkPartyNotAPersonError,
    UnknownLinkPartyError,
    UserSessionNotFoundError,
    WeakPasswordError,
)
from app.services.auth.results import SelfServiceDenial
from app.services.billing import errors as billing
from app.services.calendar.errors import MailboxAlreadyExistsError, MailboxNotFoundError
from app.services.crm import errors as crm
from tests.api.stubbed_app import SETTINGS, application_headers, person_headers, stubbed_client

HTTP_METHODS = {"get", "put", "post", "delete", "patch"}
ID = "00000000-0000-0000-0000-0000000000aa"
OTHER_ID = "00000000-0000-0000-0000-0000000000bb"
SNOWFLAKE = "123456789012345678"
PATH_VALUES = {
    "account_id": ID,
    "alias_id": ID,
    "client_id": "x",
    "contact_info_id": ID,
    "dependency_name": "database",
    "discord_user_id": SNOWFLAKE,
    "entry_id": OTHER_ID,
    "event_id": ID,
    "invoice_id": ID,
    "invoice_number": "RE-1000",
    "lesson_id": ID,
    "mailbox_id": ID,
    "mode": "application",
    "party_id": ID,
    "role": "admin",
    "scope_key": "auth:clients:manage",
    "secret_id": ID,
    "session_id": ID,
    "subject_id": "1",
    "to_party_id": OTHER_ID,
    "type": "parent_of",
    "user_id": ID,
    "valid_from": "2026-09-01",
    "worker_name": "jobs",
}
INTERNAL = "internal: row 7f3a of lessons.quokka@example.org"
FORBIDDEN = {"detail": "Not enough permissions", "code": "forbidden"}
DERIVED_CODES = {"validation_error", "missing_token", "invalid_token", "forbidden"}

type Error = tuple[Exception, int, str, str]
"""A domain error a route answers: the raised error, the status, the ``code`` and the ``detail`` a client sees."""


@dataclass(frozen=True)
class Route:
    scope: Scope | None
    """What the guard demands; ``None``: any valid token."""
    stub: str | None = None
    """The service function the route calls, raising each of ``errors``."""
    errors: tuple[Error, ...] = ()
    json: dict[str, Any] | None = None
    reach: bool = False
    """Reach-aware (``require_access``): a person restricted to ``:own`` passes, an application with it does not."""
    client_only: bool = False
    """A client-only scope's route: an application principal alone, never a person's token."""
    person_only: bool = False
    """A self-service route: a person's live password login alone, never an application's token, a vouched one or one
    whose session has ended."""
    declared: frozenset[str] = frozenset()
    """Error codes the route documents whose answers the DB tests drive; ``errors`` adds its own."""
    public: bool = False
    """No guard at all: the document names no security requirement."""


def _public(*declared: str) -> Route:
    return Route(None, public=True, declared=frozenset(declared))


PUBLIC = _public()
NOT_FOUND, STATE = "user_account_not_found", "user_account_state"


def _users(*declared: str, json: dict[str, Any] | None = None) -> Route:
    """An account route: its answers need the database, so `tests/db/auth/` drives them and the row pins the codes."""
    return Route(Scope.AUTH_USERS_MANAGE, declared=frozenset(declared), json=json)


def _own(stub: str | None, *errors: Error, **fields: Any) -> Route:
    """A self-service route: `account:self`, a person who logged in with their password."""
    service = stub and f"app.services.auth.self_service.{stub}"
    return Route(Scope.ACCOUNT_SELF, service, errors, person_only=True, **fields)


def _crm(stub: str, *errors: Error, scope: Scope = Scope.CRM_WRITE, **fields: Any) -> Route:
    return Route(scope, f"app.services.crm.{stub}", errors, **fields)


def _billing(stub: str, *errors: Error, scope: Scope = Scope.BILLING_WRITE, **fields: Any) -> Route:
    return Route(scope, f"app.services.billing.{stub}", errors, **fields)


def _mailboxes(stub: str, *errors: Error, **fields: Any) -> Route:
    return Route(Scope.CALENDAR_MANAGE, f"app.services.calendar.mailboxes.{stub}", errors, **fields)


def _clients(stub: str, *errors: Error, **fields: Any) -> Route:
    return Route(Scope.AUTH_CLIENTS_MANAGE, f"app.api.v1.auth.clients.{stub}", errors, **fields)


PARTY_NOT_FOUND: Error = (crm.PartyNotFoundError(INTERNAL), 404, "party_not_found", "Party not found")
PERSON_NOT_FOUND: Error = (crm.PersonNotFoundError(INTERNAL), 404, "person_not_found", "Person not found")
ROLE_NOT_FOUND: Error = (crm.RoleNotFoundError(INTERNAL), 404, "role_not_found", "Role not assigned")
UNKNOWN_SUBJECTS: Error = (
    crm.UnknownSubjectError("Unknown subject: 5, 7"),
    422,
    "unknown_subject",
    "Unknown subject: 5, 7",
)
CONTACT_INFO_EXISTS: Error = (
    crm.ContactInfoAlreadyExistsError(INTERNAL),
    409,
    "contact_info_already_exists",
    "Contact info already exists for this party",
)
CONTACT_INFO_NOT_FOUND: Error = (
    crm.ContactInfoNotFoundError(INTERNAL),
    404,
    "contact_info_not_found",
    "Contact info not found",
)
SUBJECT_NOT_FOUND: Error = (crm.SubjectNotFoundError(INTERNAL), 404, "subject_not_found", "Subject not found")
SUBJECT_EXISTS: Error = (
    crm.SubjectAlreadyExistsError(INTERNAL),
    409,
    "subject_already_exists",
    "Subject already exists",
)
PARTY_IN_USE = "Party is still in use"
INVALID_RELATION = "Invalid party relation"
PERSON = {"firstname": "Max", "lastname": "Mustermann"}
SUBJECT = {"title": "Mathematics"}

LESSON_NOT_FOUND: Error = (billing.LessonNotFoundError(INTERNAL), 404, "lesson_not_found", "Lesson not found")
PREPAID_ACCOUNT_NOT_FOUND: Error = (
    billing.PrepaidAccountNotFoundError(INTERNAL),
    404,
    "prepaid_account_not_found",
    "Credit account not found",
)
PREPAID_ACCOUNT_ALREADY_OPEN: Error = (
    billing.PrepaidAccountAlreadyOpenError(INTERNAL),
    409,
    "prepaid_account_already_open",
    "The payer already has an open credit account",
)
PREPAID_ACCOUNT_NOT_SETTLED: Error = (
    billing.PrepaidAccountNotSettledError(INTERNAL),
    409,
    "prepaid_account_not_settled",
    "A credit account closes only at balance 0",
)
TOPUP_AMOUNT_OUT_OF_RANGE: Error = (
    billing.TopupAmountOutOfRangeError(INTERNAL),
    422,
    "topup_amount_out_of_range",
    "The top-up's amount is out of range: at least 1 cent, whole hours unless it pays the minus exactly",
)
UNKNOWN_STUDENT: Error = (billing.UnknownStudentError(INTERNAL), 422, "unknown_student", "Unknown student")
NOT_QUARTER_HOUR: Error = (
    billing.RateNotQuarterHourError(INTERNAL),
    422,
    "rate_not_quarter_hour",
    "A rate must be at least 0 cents per hour and divisible by 4",
)
MIXED_PAYERS = "The lessons or positions do not all belong to the payer billed"
NOT_STARTED = "A lesson can be held only from 30 minutes before its start"
LESSON_NOT_STARTED: Error = (billing.LessonNotStartedError(INTERNAL), 422, "lesson_not_started", NOT_STARTED)
LESSON_EXISTS: Error = (
    billing.LessonAlreadyExistsError(INTERNAL),
    409,
    "lesson_already_exists",
    "The student already has a lesson at this start",
)
ALIAS_EXISTS: Error = (
    billing.CalendarAliasAlreadyExistsError(INTERNAL),
    409,
    "calendar_alias_already_exists",
    "An alias for this calendar name already exists",
)
EVENT_NOT_FOUND: Error = (
    billing.CalendarEventNotFoundError(INTERNAL),
    404,
    "calendar_event_not_found",
    "Calendar event not found",
)
LESSON_CHARGED: Error = (
    billing.LessonChargedError(INTERNAL),
    409,
    "lesson_charged",
    "The lesson has an active charge",
)
PREPAID_ACCOUNT_CLOSED: Error = (
    billing.PrepaidAccountClosedError(INTERNAL),
    409,
    "prepaid_account_closed",
    "The credit account is closed",
)
SEVDESK_UNAVAILABLE: Error = (
    billing.SevdeskUnavailableError(INTERNAL),
    502,
    "sevdesk_unavailable",
    "sevDesk could not be read",
)
INVOICE_NOT_FOUND: Error = (billing.InvoiceNotFoundError(INTERNAL), 404, "invoice_not_found", "Invoice not found")
INVOICE_STATE: Error = (
    billing.InvoiceStateError(INTERNAL),
    409,
    "invoice_state",
    "The invoice's state does not allow this action",
)
RECONCILE_TOO_EARLY: Error = (
    billing.InvoiceReconcileTooEarlyError(INTERNAL),
    409,
    "invoice_reconcile_too_early",
    "The invoice cannot be reconciled yet: sevDesk may still be saving its draft",
)
SEVDESK_REFUSED: Error = (
    billing.SevdeskRefusedError(INTERNAL),
    502,
    "sevdesk_refused",
    "The knotum API refused to use sevDesk: the configuration or the account could not be confirmed",
)
LESSON = {"student_id": ID, "subject": "Mathe", "starts_at": "2026-11-02T16:00:00+01:00", "minutes": 60}

MAILBOX_NOT_FOUND: Error = (MailboxNotFoundError(INTERNAL), 404, "mailbox_not_found", "Mailbox not found")

CLIENT_NOT_FOUND: Error = (
    ApplicationClientNotFoundError(INTERNAL),
    404,
    "application_client_not_found",
    "Application client not found",
)
LINK_NOT_FOUND: Error = (DiscordLinkNotFoundError(INTERNAL), 404, "discord_link_not_found", "Discord link not found")
ALREADY_LINKED: Error = (
    DiscordAccountAlreadyLinkedError(INTERNAL),
    409,
    "discord_account_already_linked",
    "The Discord account is linked to another party",
)
DISCORD_LINKS = "app.services.auth.discord_links"

ROUTES: dict[tuple[str, str], Route] = {
    ("GET", "/"): PUBLIC,
    ("GET", "/health"): PUBLIC,
    ("GET", "/health/live"): PUBLIC,
    ("GET", "/health/dependencies"): PUBLIC,
    ("GET", "/health/dependencies/{dependency_name}"): PUBLIC,
    ("GET", "/health/workers"): PUBLIC,
    ("GET", "/health/workers/{worker_name}"): PUBLIC,
    ("POST", "/api/v1/auth/token"): _public(
        "unsupported_grant_type",
        "invalid_scope",
        "invalid_grant",
        "unauthorized_client",
        "invalid_client",
        "invalid_request",
    ),
    # auth: the token's own principal, the clients, the accounts, the Discord links, the login client's routes
    ("GET", "/api/v1/auth/me"): Route(None),
    ("POST", "/api/v1/auth/me/password"): _own(
        "change_password",
        (WeakPasswordError(INTERNAL), 422, "weak_password", "Password must be text of 8 to 128 characters"),
        declared=frozenset({"invalid_current_password"}),
        json={"current_password": "correct horse battery staple", "new_password": "another horse battery staple"},
    ),
    ("GET", "/api/v1/auth/me/sessions"): _own(None),
    ("DELETE", "/api/v1/auth/me/sessions/{session_id}"): _own(
        "revoke_own_session", (UserSessionNotFoundError(INTERNAL), 404, "user_session_not_found", "Session not found")
    ),
    ("GET", "/api/v1/auth/clients"): Route(Scope.AUTH_CLIENTS_MANAGE),
    ("POST", "/api/v1/auth/clients"): _clients(
        "create_application_client",
        (
            ApplicationClientAlreadyExistsError(INTERNAL),
            409,
            "application_client_already_exists",
            "Application client already exists",
        ),
        json={"client_id": "x", "name": "X"},
    ),
    ("GET", "/api/v1/auth/clients/{client_id}"): _clients("get_application_client", CLIENT_NOT_FOUND),
    ("PATCH", "/api/v1/auth/clients/{client_id}"): _clients(
        "update_application_client", CLIENT_NOT_FOUND, json={"name": "Y"}
    ),
    ("POST", "/api/v1/auth/clients/{client_id}/secrets"): _clients(
        "create_application_client_secret", CLIENT_NOT_FOUND, json={}
    ),
    ("DELETE", "/api/v1/auth/clients/{client_id}/secrets/{secret_id}"): _clients(
        "revoke_application_client_secret",
        CLIENT_NOT_FOUND,
        (
            ApplicationClientSecretNotFoundError(INTERNAL),
            404,
            "application_client_secret_not_found",
            "Application client secret not found",
        ),
    ),
    ("POST", "/api/v1/auth/clients/{client_id}/scopes"): _clients(
        "grant_application_client_scopes",
        CLIENT_NOT_FOUND,
        (InvalidClientScopeError(INTERNAL), 400, "invalid_scope", "Invalid requested scope"),
        json={"scopes": ["auth:clients:manage"], "mode": "application"},
    ),
    ("DELETE", "/api/v1/auth/clients/{client_id}/scopes/{mode}/{scope_key}"): _clients(
        "revoke_application_client_scope",
        CLIENT_NOT_FOUND,
        (
            ApplicationClientScopeGrantNotFoundError(INTERNAL),
            404,
            "application_client_scope_grant_not_found",
            "Application client scope grant not found",
        ),
    ),
    ("POST", "/api/v1/auth/users"): _users(
        "unknown_account_party",
        "account_party_not_a_person",
        "user_account_already_exists",
        "user_email_already_in_use",
        json={"party_id": ID, "email": "admin@example.org", "roles": ["admin"]},
    ),
    ("GET", "/api/v1/auth/users"): Route(Scope.AUTH_USERS_MANAGE),
    ("GET", "/api/v1/auth/users/{user_id}"): _users(NOT_FOUND),
    ("PATCH", "/api/v1/auth/users/{user_id}"): _users(
        NOT_FOUND, "user_email_already_in_use", STATE, json={"status": "disabled"}
    ),
    ("PUT", "/api/v1/auth/users/{user_id}/roles/{role}"): _users(NOT_FOUND),
    ("DELETE", "/api/v1/auth/users/{user_id}/roles/{role}"): _users(NOT_FOUND, "user_role_not_found"),
    ("POST", "/api/v1/auth/users/{user_id}/invitation"): _users(NOT_FOUND, STATE),
    ("POST", "/api/v1/auth/users/{user_id}/password-reset"): _users(NOT_FOUND, STATE),
    ("POST", "/api/v1/auth/users/{user_id}/discord-link-code"): _users(NOT_FOUND, STATE),
    ("DELETE", "/api/v1/auth/users/{user_id}/sessions"): _users(NOT_FOUND),
    ("GET", "/api/v1/auth/discord-links"): Route(Scope.AUTH_DISCORD_LINKS_READ),
    ("GET", "/api/v1/auth/discord-links/{discord_user_id}"): Route(
        Scope.AUTH_DISCORD_LINKS_READ, f"{DISCORD_LINKS}.get_discord_link", (LINK_NOT_FOUND,)
    ),
    ("PUT", "/api/v1/auth/discord-links/{discord_user_id}"): Route(
        Scope.AUTH_USERS_MANAGE,
        f"{DISCORD_LINKS}.link_discord_account",
        (
            (UnknownLinkPartyError(INTERNAL), 422, "unknown_link_party", "Unknown party"),
            (
                LinkPartyNotAPersonError(INTERNAL),
                422,
                "link_party_not_a_person",
                "A Discord link belongs to a person, not to a company",
            ),
            ALREADY_LINKED,
        ),
        json={"party_id": ID},
    ),
    ("DELETE", "/api/v1/auth/discord-links/{discord_user_id}"): Route(
        Scope.AUTH_USERS_MANAGE, f"{DISCORD_LINKS}.unlink_discord_account", (LINK_NOT_FOUND,)
    ),
    ("POST", "/api/v1/auth/discord-links/redeem"): Route(
        Scope.AUTH_USERS_EXCHANGE,
        "app.services.auth.discord_link_codes.redeem_discord_link_code",
        (
            (InvalidActionTokenError(INTERNAL), 422, "invalid_action_token", "Invalid or expired token"),
            ALREADY_LINKED,
        ),
        json={"token": "sf_ua_the-link-code", "discord_user_id": SNOWFLAKE},
        client_only=True,
    ),
    ("POST", "/api/v1/auth/password/redeem"): Route(
        Scope.AUTH_USERS_LOGIN,
        client_only=True,
        declared=frozenset({"invalid_action_token", "weak_password"}),
        json={"token": "sf_ua_the-reset-token", "new_password": "correct horse battery staple"},
    ),
    ("POST", "/api/v1/auth/revoke"): Route(
        Scope.AUTH_USERS_LOGIN, client_only=True, json={"refresh_token": "sf_rt_the-refresh-token"}
    ),
    # crm: reads need crm:read - the party reads admit a person restricted to their reach - and writes crm:write
    ("GET", "/api/v1/crm/parties"): Route(Scope.CRM_READ, reach=True),
    ("GET", "/api/v1/crm/parties/{party_id}"): _crm(
        "parties.load_party", PARTY_NOT_FOUND, scope=Scope.CRM_READ, reach=True
    ),
    ("DELETE", "/api/v1/crm/parties/{party_id}"): _crm(
        "parties.delete_party",
        PARTY_NOT_FOUND,
        # The class exposes its message: the service names the kinds of links for the client.
        (
            crm.PartyInUseError(f"{PARTY_IN_USE}: discord_account, sevdesk_contact"),
            409,
            "party_in_use",
            f"{PARTY_IN_USE}: discord_account, sevdesk_contact",
        ),
        (crm.PartyInUseError(), 409, "party_in_use", PARTY_IN_USE),
    ),
    ("POST", "/api/v1/crm/persons"): _crm(
        "persons.create_person",
        UNKNOWN_SUBJECTS,
        (crm.UnknownSubjectError(), 422, "unknown_subject", "Unknown subject"),
        json=PERSON,
    ),
    ("PATCH", "/api/v1/crm/persons/{party_id}"): _crm(
        "persons.update_person", PERSON_NOT_FOUND, json={"firstname": "Max"}
    ),
    ("PUT", "/api/v1/crm/persons/{party_id}/student"): _crm(
        "roles.put_student_role",
        PERSON_NOT_FOUND,
        UNKNOWN_SUBJECTS,
        json={"preferred_meeting_tool": "discord", "subject_ids": [1]},
    ),
    ("DELETE", "/api/v1/crm/persons/{party_id}/student"): _crm(
        "roles.remove_student_role", PERSON_NOT_FOUND, ROLE_NOT_FOUND
    ),
    ("PUT", "/api/v1/crm/persons/{party_id}/tutor"): _crm(
        "roles.put_tutor_role", PERSON_NOT_FOUND, UNKNOWN_SUBJECTS, json={"subject_ids": [1]}
    ),
    ("DELETE", "/api/v1/crm/persons/{party_id}/tutor"): _crm(
        "roles.remove_tutor_role", PERSON_NOT_FOUND, ROLE_NOT_FOUND
    ),
    ("POST", "/api/v1/crm/parties/{party_id}/contact-infos"): _crm(
        "contact_infos.add_contact_info",
        PARTY_NOT_FOUND,
        CONTACT_INFO_EXISTS,
        json={"type": "email", "value": "max.mustermann@example.com"},
    ),
    ("PATCH", "/api/v1/crm/parties/{party_id}/contact-infos/{contact_info_id}"): _crm(
        "contact_infos.update_contact_info",
        CONTACT_INFO_NOT_FOUND,
        CONTACT_INFO_EXISTS,
        (
            crm.InvalidContactValueError(INTERNAL),
            422,
            "invalid_contact_value",
            "Value is not valid for this contact info type",
        ),
        json={"value": "a@b.example"},
    ),
    ("DELETE", "/api/v1/crm/parties/{party_id}/contact-infos/{contact_info_id}"): _crm(
        "contact_infos.remove_contact_info", CONTACT_INFO_NOT_FOUND
    ),
    ("GET", "/api/v1/crm/parties/{party_id}/relations"): _crm(
        "relations.list_relations", PARTY_NOT_FOUND, scope=Scope.CRM_READ
    ),
    ("PUT", "/api/v1/crm/parties/{party_id}/relations/{type}/{to_party_id}"): _crm(
        "relations.put_relation",
        PARTY_NOT_FOUND,
        (crm.RelatedPartyNotFoundError(INTERNAL), 404, "related_party_not_found", "Related party not found"),
        (
            crm.InvalidPartyRelationError(f"{INVALID_RELATION}: pays_for must point to a person"),
            422,
            "invalid_party_relation",
            f"{INVALID_RELATION}: pays_for must point to a person",
        ),
        (crm.InvalidPartyRelationError(), 422, "invalid_party_relation", INVALID_RELATION),
    ),
    ("DELETE", "/api/v1/crm/parties/{party_id}/relations/{type}/{to_party_id}"): _crm(
        "relations.remove_relation",
        (crm.PartyRelationNotFoundError(INTERNAL), 404, "party_relation_not_found", "Party relation not found"),
    ),
    ("POST", "/api/v1/crm/companies"): Route(Scope.CRM_WRITE, json={"name": "Musterfirma GmbH"}),
    ("PATCH", "/api/v1/crm/companies/{party_id}"): _crm(
        "companies.update_company",
        (crm.CompanyNotFoundError(INTERNAL), 404, "company_not_found", "Company not found"),
        json={"name": "Musterfirma"},
    ),
    ("GET", "/api/v1/crm/subjects"): Route(Scope.CRM_READ),
    ("POST", "/api/v1/crm/subjects"): _crm("subjects.create_subject", SUBJECT_EXISTS, json=SUBJECT),
    ("PATCH", "/api/v1/crm/subjects/{subject_id}"): _crm(
        "subjects.update_subject", SUBJECT_NOT_FOUND, SUBJECT_EXISTS, json=SUBJECT
    ),
    ("DELETE", "/api/v1/crm/subjects/{subject_id}"): _crm(
        "subjects.delete_subject",
        SUBJECT_NOT_FOUND,
        (
            crm.SubjectInUseError(INTERNAL),
            409,
            "subject_in_use",
            "Subject is still assigned to students or tutors",
        ),
    ),
    # billing: reads need billing:read, writes billing:write, and neither stands in for the other (BIL-1)
    ("GET", "/api/v1/billing/lessons"): Route(Scope.BILLING_READ),
    ("POST", "/api/v1/billing/lessons"): _billing(
        "lessons.create_lesson", UNKNOWN_STUDENT, NOT_QUARTER_HOUR, LESSON_NOT_STARTED, LESSON_EXISTS, json=LESSON
    ),
    ("GET", "/api/v1/billing/lessons/{lesson_id}"): _billing(
        "lessons.get_lesson", LESSON_NOT_FOUND, scope=Scope.BILLING_READ
    ),
    ("PATCH", "/api/v1/billing/lessons/{lesson_id}"): _billing(
        "lessons.update_lesson",
        LESSON_NOT_FOUND,
        UNKNOWN_STUDENT,
        NOT_QUARTER_HOUR,
        (
            billing.LessonNotBillableError(INTERNAL),
            422,
            "lesson_not_billable",
            "Only a held or cancelled lesson can be billable",
        ),
        LESSON_NOT_STARTED,
        LESSON_EXISTS,
        LESSON_CHARGED,
        PREPAID_ACCOUNT_CLOSED,
        json={"status": "held"},
    ),
    ("PUT", "/api/v1/billing/lessons/{lesson_id}/cancellation"): _billing(
        "lessons.record_cancellation",
        LESSON_NOT_FOUND,
        LESSON_CHARGED,
        PREPAID_ACCOUNT_CLOSED,
        json={"kind": "no_show", "status": "cancelled"},
    ),
    ("POST", "/api/v1/billing/lessons/{lesson_id}/cancellation/preview"): _billing(
        "lessons.preview_cancellation", LESSON_NOT_FOUND, scope=Scope.BILLING_READ, json={"kind": "no_show"}
    ),
    ("POST", "/api/v1/billing/lessons/quote"): _billing(
        "lessons.quote_lesson",
        LESSON_NOT_FOUND,
        UNKNOWN_STUDENT,
        NOT_QUARTER_HOUR,
        LESSON_CHARGED,
        PREPAID_ACCOUNT_CLOSED,
        scope=Scope.BILLING_READ,
        json={key: LESSON[key] for key in ("student_id", "starts_at", "minutes")},
    ),
    ("GET", "/api/v1/billing/subjects"): Route(Scope.BILLING_READ),
    ("GET", "/api/v1/billing/subject-parts"): Route(Scope.BILLING_READ),
    ("PUT", "/api/v1/billing/subject-parts/{subject_id}"): _billing(
        "subject_parts.link_subject",
        SUBJECT_NOT_FOUND,
        (
            billing.SubjectPartChangedError(INTERNAL),
            409,
            "subject_part_changed",
            "The subject's sevDesk part was changed meanwhile",
        ),
        (
            billing.SevdeskPartUnknownError(INTERNAL),
            422,
            "sevdesk_part_unknown",
            "The sevDesk account has no such part",
        ),
        SEVDESK_UNAVAILABLE,
        SEVDESK_REFUSED,
        json={"part_id": "1", "expected_part_id": None},
    ),
    ("DELETE", "/api/v1/billing/subject-parts/{subject_id}"): _billing(
        "subject_parts.unlink_subject", SUBJECT_NOT_FOUND, SEVDESK_REFUSED
    ),
    ("GET", "/api/v1/billing/sevdesk-parts"): _billing(
        "subject_parts.list_sevdesk_parts", SEVDESK_UNAVAILABLE, SEVDESK_REFUSED, scope=Scope.BILLING_READ
    ),
    ("GET", "/api/v1/billing/students/{party_id}/rates"): _billing(
        "rates.list_rates", PARTY_NOT_FOUND, scope=Scope.BILLING_READ
    ),
    ("PUT", "/api/v1/billing/students/{party_id}/rates/{valid_from}"): _billing(
        "rates.put_rate", PARTY_NOT_FOUND, UNKNOWN_STUDENT, NOT_QUARTER_HOUR, json={"cents_per_hour": 3000}
    ),
    ("DELETE", "/api/v1/billing/students/{party_id}/rates/{valid_from}"): _billing(
        "rates.delete_rate",
        PARTY_NOT_FOUND,
        (billing.RateNotFoundError(INTERNAL), 404, "rate_not_found", "Rate not found"),
    ),
    ("GET", "/api/v1/billing/students/{party_id}/payer"): _billing(
        "payers.get_student_payer", PARTY_NOT_FOUND, scope=Scope.BILLING_READ
    ),
    ("POST", "/api/v1/billing/lessons/{lesson_id}/resolve-payer"): _billing(
        "lessons.resolve_lesson_payer", LESSON_NOT_FOUND, LESSON_CHARGED, PREPAID_ACCOUNT_CLOSED
    ),
    ("PUT", "/api/v1/billing/parties/{party_id}/sevdesk-contact"): _billing(
        "payers.link_sevdesk_contact",
        PARTY_NOT_FOUND,
        (
            billing.SevdeskContactAlreadyLinkedError(INTERNAL),
            409,
            "sevdesk_contact_already_linked",
            "The party or the sevDesk contact is already linked",
        ),
        json={"sevdesk_contact_id": "1234567"},
    ),
    ("DELETE", "/api/v1/billing/parties/{party_id}/sevdesk-contact"): _billing(
        "payers.unlink_sevdesk_contact", PARTY_NOT_FOUND
    ),
    ("PUT", "/api/v1/billing/parties/{party_id}/manual-billing"): _billing(
        "payers.put_manual_payer", PARTY_NOT_FOUND, PREPAID_ACCOUNT_ALREADY_OPEN, json={}
    ),
    ("DELETE", "/api/v1/billing/parties/{party_id}/manual-billing"): _billing(
        "payers.delete_manual_payer", PARTY_NOT_FOUND
    ),
    ("PUT", "/api/v1/billing/parties/{party_id}/deferral"): _billing(
        "payers.put_deferral",
        PARTY_NOT_FOUND,
        (
            billing.DeferralNotAfterTodayError(INTERNAL),
            422,
            "deferral_not_after_today",
            "A deferral must end on a day after today",
        ),
        json={"until": "2026-12-24"},
    ),
    ("DELETE", "/api/v1/billing/parties/{party_id}/deferral"): _billing("payers.delete_deferral", PARTY_NOT_FOUND),
    ("POST", "/api/v1/billing/calendar/import"): _billing(
        "calendar.import_calendar",
        (
            billing.CalendarUnavailableError(INTERNAL),
            502,
            "calendar_unavailable",
            "The lesson calendar could not be read",
        ),
        json={"first_day": "2026-11-02", "last_day": "2026-11-08"},
    ),
    ("GET", "/api/v1/billing/calendar/events"): Route(Scope.BILLING_READ),
    ("POST", "/api/v1/billing/calendar/events/{event_id}/assign"): _billing(
        "calendar.assign_event",
        EVENT_NOT_FOUND,
        UNKNOWN_STUDENT,
        (
            billing.CalendarEventNotAssignableError(INTERNAL),
            422,
            "calendar_event_not_assignable",
            "The calendar event cannot become a lesson: its start is not on a whole minute",
        ),
        (
            billing.CalendarEventAlreadyAssignedError(INTERNAL),
            409,
            "calendar_event_already_assigned",
            "The calendar event already has a lesson",
        ),
        LESSON_EXISTS,
        ALIAS_EXISTS,
        json={"student_id": ID, "subject": "Mathe", "minutes": 60},
    ),
    ("POST", "/api/v1/billing/calendar/events/{event_id}/dismiss"): _billing("calendar.dismiss_event", EVENT_NOT_FOUND),
    ("GET", "/api/v1/billing/calendar/aliases"): Route(Scope.BILLING_READ),
    ("GET", "/api/v1/billing/billable-lessons"): Route(Scope.BILLING_READ),
    ("GET", "/api/v1/billing/billable-payers"): Route(Scope.BILLING_READ),
    ("GET", "/api/v1/billing/billable-payers/summary"): Route(Scope.BILLING_READ),
    ("POST", "/api/v1/billing/invoices/preview"): _billing(
        "preview.preview_invoice",
        LESSON_NOT_FOUND,
        (billing.MixedPayersError(INTERNAL), 422, "mixed_payers", MIXED_PAYERS),
        SEVDESK_UNAVAILABLE,
        SEVDESK_REFUSED,
        scope=Scope.BILLING_READ,
        json={"lesson_ids": [ID]},
    ),
    ("POST", "/api/v1/billing/invoices"): _billing(
        "invoice_create.create_invoice",
        LESSON_NOT_FOUND,
        (billing.MixedPayersError(INTERNAL), 422, "mixed_payers", MIXED_PAYERS),
        (
            billing.InvoiceBlockedError(INTERNAL),
            422,
            "invoice_blocked",
            "The lessons cannot be invoiced: their preview reports a blocker",
        ),
        LESSON_CHARGED,
        (
            billing.PreviewOutdatedError(INTERNAL),
            409,
            "preview_outdated",
            "The invoice would differ from its preview: preview it again",
        ),
        SEVDESK_UNAVAILABLE,
        SEVDESK_REFUSED,
        json={"lesson_ids": [ID], "fingerprint": "0" * 64},
    ),
    ("GET", "/api/v1/billing/invoices"): Route(Scope.BILLING_READ),
    ("GET", "/api/v1/billing/invoices/summary"): Route(Scope.BILLING_READ),
    ("GET", "/api/v1/billing/invoices/{invoice_id}"): _billing(
        "invoices.get_invoice_detail",
        INVOICE_NOT_FOUND,
        scope=Scope.BILLING_READ,
    ),
    **{
        ("POST", f"/api/v1/billing/invoices/{{invoice_id}}/{action}"): _billing(
            f"invoice_actions.{stub}",
            INVOICE_NOT_FOUND,
            INVOICE_STATE,
            *extra,
            SEVDESK_UNAVAILABLE,
            SEVDESK_REFUSED,
        )
        for action, stub, extra in [
            ("reconcile", "reconcile_invoice", [RECONCILE_TOO_EARLY]),
            ("refresh", "refresh_invoice", []),
            ("discard", "discard_invoice", []),
        ]
    },
    **{
        ("POST", f"/api/v1/billing/invoices/{{invoice_id}}/{action}"): _billing(
            f"invoice_actions.{stub}",
            INVOICE_NOT_FOUND,
            INVOICE_STATE,
            PREPAID_ACCOUNT_CLOSED,
            SEVDESK_UNAVAILABLE,
            SEVDESK_REFUSED,
        )
        for action, stub in [
            ("mark-cancelled", "mark_invoice_cancelled"),
            ("accept-sevdesk-amount", "accept_sevdesk_amount"),
        ]
    },
    ("GET", "/api/v1/billing/sync-status"): Route(Scope.BILLING_READ),
    ("GET", "/api/v1/billing/prepaid-accounts"): Route(Scope.BILLING_READ),
    ("POST", "/api/v1/billing/prepaid-accounts"): _billing(
        "prepaid.open_prepaid_account",
        PARTY_NOT_FOUND,
        (billing.PayerBilledByHandError(INTERNAL), 409, "payer_billed_by_hand", "The payer is billed by hand"),
        PREPAID_ACCOUNT_ALREADY_OPEN,
        (
            billing.PrepaidAccountStartsBeforeLastCloseError(INTERNAL),
            409,
            "prepaid_account_starts_before_last_close",
            "A new credit account must start on or after the day the last one closed",
        ),
        json={"payer_id": ID, "opened_on": "2026-12-01"},
    ),
    ("GET", "/api/v1/billing/prepaid-accounts/{account_id}"): _billing(
        "prepaid.prepaid_account_read", PREPAID_ACCOUNT_NOT_FOUND, scope=Scope.BILLING_READ
    ),
    ("PATCH", "/api/v1/billing/prepaid-accounts/{account_id}"): _billing(
        "prepaid.update_prepaid_account", PREPAID_ACCOUNT_NOT_FOUND, json={"note": "Synthetic note"}
    ),
    ("POST", "/api/v1/billing/prepaid-accounts/{account_id}/settle"): _billing(
        "prepaid.settle_account", PREPAID_ACCOUNT_NOT_FOUND
    ),
    ("GET", "/api/v1/billing/prepaid-accounts/{account_id}/statement"): _billing(
        "statement.prepaid_statement", PREPAID_ACCOUNT_NOT_FOUND, scope=Scope.BILLING_READ
    ),
    ("POST", "/api/v1/billing/prepaid-accounts/{account_id}/entries"): _billing(
        "prepaid.add_adjustment",
        PREPAID_ACCOUNT_NOT_FOUND,
        PREPAID_ACCOUNT_CLOSED,
        json={"amount_cents": -500, "note": "Synthetic correction"},
    ),
    ("POST", "/api/v1/billing/prepaid-accounts/{account_id}/entries/{entry_id}/void"): _billing(
        "prepaid.void_adjustment",
        PREPAID_ACCOUNT_NOT_FOUND,
        (billing.PrepaidEntryNotFoundError(INTERNAL), 404, "prepaid_entry_not_found", "Credit entry not found"),
        (
            billing.PrepaidEntryNotVoidableError(INTERNAL),
            422,
            "prepaid_entry_not_voidable",
            "Only an adjustment can be voided here",
        ),
        (
            billing.PrepaidEntryAlreadyVoidedError(INTERNAL),
            409,
            "prepaid_entry_already_voided",
            "The credit entry is voided already",
        ),
        PREPAID_ACCOUNT_CLOSED,
        json={"reason": "Synthetic: entered twice"},
    ),
    ("POST", "/api/v1/billing/prepaid-accounts/{account_id}/close"): _billing(
        "prepaid.close_prepaid_account",
        PREPAID_ACCOUNT_NOT_FOUND,
        (
            billing.PrepaidAccountChargedAheadError(INTERNAL),
            409,
            "prepaid_account_charged_ahead",
            "A lesson after today is charged to the credit account",
        ),
        (
            billing.PrepaidAccountTopupOutstandingError(INTERNAL),
            409,
            "prepaid_account_topup_outstanding",
            "A top-up of the credit account is still outstanding",
        ),
        PREPAID_ACCOUNT_NOT_SETTLED,
    ),
    ("POST", "/api/v1/billing/prepaid-accounts/{account_id}/topups/preview"): _billing(
        "topups.preview_topup",
        PREPAID_ACCOUNT_NOT_FOUND,
        PREPAID_ACCOUNT_CLOSED,
        (billing.MixedPayersError(INTERNAL), 422, "mixed_payers", MIXED_PAYERS),
        TOPUP_AMOUNT_OUT_OF_RANGE,
        SEVDESK_UNAVAILABLE,
        SEVDESK_REFUSED,
        scope=Scope.BILLING_READ,
        json={},
    ),
    ("POST", "/api/v1/billing/prepaid-accounts/{account_id}/topups"): _billing(
        "topups.create_topup",
        PREPAID_ACCOUNT_NOT_FOUND,
        PREPAID_ACCOUNT_CLOSED,
        (billing.MixedPayersError(INTERNAL), 422, "mixed_payers", MIXED_PAYERS),
        TOPUP_AMOUNT_OUT_OF_RANGE,
        (
            billing.InvoiceBlockedError(INTERNAL),
            422,
            "invoice_blocked",
            "The lessons cannot be invoiced: their preview reports a blocker",
        ),
        (
            billing.PreviewOutdatedError(INTERNAL),
            409,
            "preview_outdated",
            "The invoice would differ from its preview: preview it again",
        ),
        SEVDESK_UNAVAILABLE,
        SEVDESK_REFUSED,
        json={"positions": [{"student_id": ID, "subject": "Mathe", "minutes": 60}], "fingerprint": "0" * 64},
    ),
    ("POST", "/api/v1/billing/calendar/aliases"): _billing(
        "calendar_aliases.create_alias",
        UNKNOWN_STUDENT,
        ALIAS_EXISTS,
        json={"name": "Student B", "student_id": ID},
    ),
    ("DELETE", "/api/v1/billing/calendar/aliases/{alias_id}"): _billing(
        "calendar_aliases.delete_alias",
        (billing.CalendarAliasNotFoundError(INTERNAL), 404, "calendar_alias_not_found", "Calendar alias not found"),
    ),
    # the payment-request lookup: its own scope, which no other billing scope stands in for (decision X)
    ("GET", "/api/v1/billing/payment-requests/{invoice_number}"): _billing(
        "payment_requests.look_up_payment_request",
        (billing.InvoiceNotPayableError(INTERNAL), 404, "invoice_not_payable", "No payable invoice has this number"),
        SEVDESK_UNAVAILABLE,
        SEVDESK_REFUSED,
        scope=Scope.BILLING_PAYMENT_READ,
        client_only=True,
    ),
    # calendar: every route needs calendar:manage, reads too
    ("GET", "/api/v1/calendar/mailboxes"): _mailboxes("list_mailboxes"),
    ("POST", "/api/v1/calendar/mailboxes"): _mailboxes(
        "create_mailbox",
        (
            MailboxAlreadyExistsError(INTERNAL),
            409,
            "mailbox_already_exists",
            "A mailbox with this address already exists",
        ),
        json={"address": "lessons.b@example.org"},
    ),
    ("PATCH", "/api/v1/calendar/mailboxes/{mailbox_id}"): _mailboxes(
        "update_mailbox", MAILBOX_NOT_FOUND, json={"active": False}
    ),
    ("POST", "/api/v1/calendar/mailboxes/{mailbox_id}/sync"): _mailboxes("request_sync", MAILBOX_NOT_FOUND),
}


SCOPE_BY_DOMAIN = {
    "/api/v1/crm/": (Scope.CRM_READ, Scope.CRM_WRITE),
    "/api/v1/billing/": (Scope.BILLING_READ, Scope.BILLING_WRITE),
    "/api/v1/calendar/": (Scope.CALENDAR_MANAGE, Scope.CALENDAR_MANAGE),
}
SCOPE_EXCEPTIONS: dict[tuple[str, str], Scope] = {
    ("GET", "/api/v1/billing/payment-requests/{invoice_number}"): Scope.BILLING_PAYMENT_READ,
    ("POST", "/api/v1/billing/lessons/{lesson_id}/cancellation/preview"): Scope.BILLING_READ,
    ("POST", "/api/v1/billing/invoices/preview"): Scope.BILLING_READ,
    ("POST", "/api/v1/billing/lessons/quote"): Scope.BILLING_READ,
    ("POST", "/api/v1/billing/prepaid-accounts/{account_id}/topups/preview"): Scope.BILLING_READ,
}
"""Routes of a domain that demand another scope than its rule, each on purpose: the payment-request lookup is knotum
Site's application grant, which neither `billing:read` nor `billing:write` stands in for (billing spec, decision X);
a preview or a quote is a `POST` that stores nothing, so it reads (SF2-5, SF5-4, SF5-5, SFP-2a)."""

HIDDEN = {("POST", "/graph/notifications"), ("POST", "/graph/lifecycle")}
"""Microsoft Graph's webhooks: out of `openapi.json` on purpose (CAL-13, `test_graph_notifications.py`)."""


def _app_routes() -> set[tuple[str, str]]:
    """Every route the app serves, read from the routes themselves: a route the document leaves out shows up too."""
    return {
        (method, path)
        for context in iter_route_contexts(app.routes)
        if isinstance(context.original_route, APIRoute) and (path := context.path)
        for method in context.methods or ()
    }


def _operations() -> dict[tuple[str, str], dict[str, Any]]:
    return {
        (method.upper(), path): operation
        for path, item in app.openapi()["paths"].items()
        for method, operation in item.items()
        if method in HTTP_METHODS
    }


@pytest.fixture(autouse=True)
def live_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """The caller's session is live: without a database the self-service guard cannot ask for it."""
    monkeypatch.setattr(auth_dependencies, "is_live_session", _answers(True))


@pytest.mark.parametrize("key", sorted(ROUTES.keys() | (_app_routes() - HIDDEN)), ids=" ".join)
async def test_a_route_admits_exactly_its_scope_and_answers_each_of_its_errors(key: tuple[str, str], monkeypatch):
    method, template = key
    assert key in _app_routes() - HIDDEN, "the table names a route the app does not have"
    assert key in _operations(), "a route the app serves is missing from openapi.json"
    assert key in ROUTES, "a new route needs its row: its scope and its errors"
    route = ROUTES[key]
    operation = _operations()[key]
    assert _documented_codes(operation) == {code for _, _, code, _ in route.errors} | route.declared
    if route.public:
        assert "security" not in operation
        return
    path = template.format(**PATH_VALUES)
    assert route.scope == _domain_scope(method, template, route.scope)
    assert _documented_scopes(operation) == _required_scopes(route)

    async with stubbed_client(raise_app_exceptions=False) as client:
        unauthenticated = await client.request(method, path)
        assert unauthenticated.status_code == 401
        assert unauthenticated.json()["code"] == "unauthorized"
        assert unauthenticated.headers["www-authenticate"] == _challenge(route)

        for headers in _lacking(route):
            response = await client.request(method, path, headers=headers)
            assert (response.status_code, response.json()) == (403, FORBIDDEN)

        if route.person_only:
            # The session has ended before the request, then while it runs: one answer.
            answers = []
            with monkeypatch.context() as patch:
                patch.setattr(auth_dependencies, "is_live_session", _answers(False))
                answers.append(await client.request(method, path, json=route.json, headers=_caller(route)))
            if route.stub is not None:
                monkeypatch.setattr(route.stub, _answers(SelfServiceDenial.SESSION_ENDED))
                answers.append(await client.request(method, path, json=route.json, headers=_caller(route)))
            for response in answers:
                assert (response.status_code, response.json()) == (
                    401,
                    {"detail": "Invalid authentication credentials", "code": "unauthorized"},
                )
                assert response.headers["www-authenticate"] == _challenge(route)

        if route.stub is not None:
            monkeypatch.setattr(route.stub, _raises(HTTPException(status_code=418)))
        for headers in _holding(route):
            response = await client.request(method, path, json=route.json, headers=headers)
            assert _passed_guard_and_validation(response.status_code), response.text

        if route.client_only:
            app.dependency_overrides[auth_dependencies.get_current_principal] = _person_with_every_scope
            response = await client.request(method, path, json=route.json)
            assert (response.status_code, response.json()) == (
                403,
                {"detail": "Application principal required", "code": "forbidden"},
            )
            del app.dependency_overrides[auth_dependencies.get_current_principal]

        if route.person_only:
            response = await client.request(method, path, json=route.json, headers=application_headers(*Scope))
            assert (response.status_code, response.json()) == (
                403,
                {"detail": "User principal required", "code": "forbidden"},
            )
            app.dependency_overrides[auth_dependencies.get_current_principal] = _vouched_person_with_every_scope
            response = await client.request(method, path, json=route.json)
            assert (response.status_code, response.json()) == (
                403,
                {"detail": "Password login required", "code": "forbidden"},
            )
            del app.dependency_overrides[auth_dependencies.get_current_principal]

        for error, status, code, detail in route.errors:
            assert route.stub is not None and route.scope is not None
            monkeypatch.setattr(route.stub, _raises(error))
            response = await client.request(method, path, json=route.json, headers=_caller(route))
            assert (response.status_code, response.json()) == (status, {"detail": detail, "code": code}), code
            assert INTERNAL not in response.text


# A body each request model refuses: the route reads its body through that model (BIL-2, BIL-8, BIL-13, BIL-30,
# BIL-42, BIL-48).
REFUSED_BODIES: dict[tuple[str, str], dict[str, Any]] = {
    ("PUT", "/api/v1/billing/students/{party_id}/rates/{valid_from}"): {"cents_per_hour": -4},
    ("POST", "/api/v1/billing/calendar/import"): {"first_day": "2026-11-08", "last_day": "2026-11-02"},
    ("POST", "/api/v1/billing/calendar/events/{event_id}/assign"): {
        "student_id": ID,
        "subject": "Mathe",
        "minutes": 50,
    },
    ("PUT", "/api/v1/billing/parties/{party_id}/sevdesk-contact"): {"sevdesk_contact_id": "04711"},
    ("PUT", "/api/v1/billing/parties/{party_id}/deferral"): {"until": "2026-12-24T10:00:00+01:00"},
    ("POST", "/api/v1/billing/invoices/preview"): {"lesson_ids": [ID, ID]},
    ("POST", "/api/v1/billing/prepaid-accounts"): {"payer_id": ID, "opened_on": "2026-12-01", "default_topup_cents": 0},
    ("PATCH", "/api/v1/billing/prepaid-accounts/{account_id}"): {"default_topup_cents": None},
    ("POST", "/api/v1/billing/prepaid-accounts/{account_id}/entries"): {"amount_cents": 0, "note": "Synthetic"},
    ("POST", "/api/v1/billing/prepaid-accounts/{account_id}/entries/{entry_id}/void"): {"reason": "  "},
    ("POST", "/api/v1/billing/prepaid-accounts/{account_id}/topups"): {
        "positions": [{"student_id": ID, "subject": "Mathe", "minutes": 60}] * 2,
        "fingerprint": "0" * 64,
    },
    ("POST", "/api/v1/billing/invoices"): {"lesson_ids": [ID], "fingerprint": "0" * 63},
    ("POST", "/api/v1/billing/lessons/quote"): {
        "student_id": ID,
        "starts_at": "2026-11-02T16:00:00+01:00",
        "minutes": 50,
    },
}


@pytest.mark.parametrize("key", REFUSED_BODIES, ids=" ".join)
async def test_a_body_the_request_model_refuses_is_a_422_before_the_service_runs(key: tuple[str, str], monkeypatch):
    method, template = key
    route = ROUTES[key]
    assert route.stub is not None and route.scope is not None
    calls: list[object] = []

    async def service(*args: object, **kwargs: object) -> None:
        calls.append(args)

    monkeypatch.setattr(route.stub, service)
    async with stubbed_client(raise_app_exceptions=False) as client:
        response = await client.request(
            method, template.format(**PATH_VALUES), json=REFUSED_BODIES[key], headers=application_headers(route.scope)
        )

    assert (response.status_code, response.json()["code"]) == (422, "validation_error")
    assert calls == []


@pytest.mark.parametrize("key", sorted(_operations()), ids=" ".join)
async def test_every_answer_of_a_route_returning_a_plaintext_secret_is_no_store_and_no_other_routes(
    key: tuple[str, str], monkeypatch
):
    """The routes are read from the response schemas in the document, so a new one cannot be left out: the answer
    without a token - or to an empty form - and each domain error of its row."""
    method, template = key
    route, path = ROUTES[key], template.format(**PATH_VALUES)
    async with stubbed_client(raise_app_exceptions=False) as client:
        answers = [await client.request(method, path)]
        for error, *_ in route.errors:
            assert route.stub is not None and route.scope is not None
            monkeypatch.setattr(route.stub, _raises(error))
            headers = _caller(route)
            answers.append(await client.request(method, path, json=route.json, headers=headers))

    expected = "no-store" if _carries_plaintext_secret(_operations()[key]["responses"]) else None
    assert [answer.headers.get("cache-control") for answer in answers] == [expected] * len(answers)


def _carries_plaintext_secret(node: Any, followed: frozenset[str] = frozenset()) -> bool:
    """Whether a part of the document marks a value as a plaintext secret, `format: password`, following each `$ref`
    into its schema once: read from the document, not from the code that sets the header."""
    if isinstance(node, list):
        return any(_carries_plaintext_secret(item, followed) for item in node)
    if not isinstance(node, dict):
        return False
    if isinstance(ref := node.get("$ref"), str) and ref not in followed:
        target = app.openapi()["components"]["schemas"][ref.rsplit("/", 1)[1]]
        node, followed = {**node, "$ref": target}, followed | {ref}
    return node.get("format") == "password" or any(_carries_plaintext_secret(v, followed) for v in node.values())


def _passed_guard_and_validation(status: int) -> bool:
    """Past the guard and the request model: the 418 of the stubbed service or session the route reached, or a 2xx
    from a route that answers without either. Never a 401/403, a 422 or a 5xx."""
    return 200 <= status < 300 or status == 418


def _domain_scope(method: str, template: str, scope: Scope | None) -> Scope | None:
    """The scope a domain's rule demands: reads its read scope, writes its write scope; calendar has one scope.
    A route outside these domains, or one of ``SCOPE_EXCEPTIONS``, keeps the scope of its row."""
    if (method, template) in SCOPE_EXCEPTIONS:
        return SCOPE_EXCEPTIONS[(method, template)]
    for prefix, (read, write) in SCOPE_BY_DOMAIN.items():
        if template.startswith(prefix):
            return read if method == "GET" else write
    return scope


def _documented_scopes(operation: dict[str, Any]) -> list[list[str]]:
    return [
        [str(scope) for scope in scopes] for requirement in operation["security"] for scopes in requirement.values()
    ]


def _required_scopes(route: Route) -> list[list[str]]:
    """The alternatives the document names: none for a token without scope, ``crm:read:own`` next to a reach scope."""
    if route.scope is None:
        return [[]]
    return [[route.scope], [Scope.CRM_READ_OWN]] if route.reach else [[route.scope]]


def _challenge(route: Route) -> str:
    if route.scope is None:
        return "Bearer"
    return f'Bearer scope="{Scope.CRM_READ_OWN if route.reach else route.scope}"'


def _lacking(route: Route) -> list[dict[str, str]]:
    """Tokens that hold every scope but the one the route demands: an application's and a person's - and for a
    login client's route the token the bot obtained for a Discord user, since no person's token passes there."""
    if route.scope is None:
        return []
    # A person restricted to their reach passes a reach-aware route; an application with `:own` does not.
    person_lacks = {route.scope, Scope.CRM_READ_OWN} if route.reach else {route.scope}
    lacking = [
        application_headers(*(set(Scope) - {route.scope})),
        person_headers(*(set(Scope) - CLIENT_ONLY_SCOPES - person_lacks)),
    ]
    if route.client_only:
        lacking.append(person_headers(*VOUCHED_SCOPES, login=DiscordLogin(), client_id="knotum-bot"))
    return lacking


def _holding(route: Route) -> list[dict[str, str]]:
    if route.scope is None:
        return [application_headers(Scope.CRM_READ), person_headers(Scope.ACCOUNT_SELF)]
    holding = [] if route.person_only else [application_headers(route.scope)]
    if not route.client_only:
        holding.append(person_headers(route.scope))
    if route.reach:
        holding.append(person_headers(Scope.ACCOUNT_SELF, Scope.CRM_READ_OWN))
    return holding


def _caller(route: Route) -> dict[str, str]:
    """A token holding exactly the route's scope, of the kind of caller the route admits."""
    assert route.scope is not None
    return person_headers(route.scope) if route.person_only else application_headers(route.scope)


async def _person_with_every_scope() -> Principal:
    """Built without a token: a signed person's token cannot carry the client-only scope the route demands."""
    return _every_scope(PasswordLogin(session_id=uuid4()))


async def _vouched_person_with_every_scope() -> Principal:
    """Built without a token: a signed token a client vouched for cannot carry `account:self`."""
    return _every_scope(DiscordLogin())


def _every_scope(login: Login) -> UserPrincipal:
    return UserPrincipal(
        principal_id=uuid4(),
        client_id="portal",
        scopes=frozenset(Scope),
        party_id=uuid4(),
        roles=frozenset({Role.ADMIN}),
        login=login,
    )


def _documented_codes(operation: dict[str, Any]) -> set[str]:
    """Every error example of an operation, minus the ones every guarded route derives."""
    return {
        code
        for response in operation["responses"].values()
        for code in response.get("content", {}).get("application/json", {}).get("examples", {})
    } - DERIVED_CODES


def _answers(value: object):
    async def _inner(*args: object, **kwargs: object) -> object:
        return value

    return _inner


def _raises(error: Exception):
    async def _inner(*args: object, **kwargs: object) -> None:
        raise error

    return _inner


# The closed catalogs: every error class of a domain lives in its errors module and is pinned on a route above.
CATALOGS = {
    "crm": ("app.services.crm", "app.api.v1.crm"),
    "billing": ("app.services.billing", "app.api.v1.billing"),
    "calendar": ("app.services.calendar", "app.api.v1.calendar"),
}
# The closed catalog of the billing spec: no class outside it may ever exist.
BILLING_SPEC_CATALOG = {
    "LessonNotFoundError", "RateNotFoundError", "CalendarEventNotFoundError", "CalendarAliasNotFoundError",
    "InvoiceNotFoundError", "PrepaidAccountNotFoundError", "PrepaidEntryNotFoundError",
    "LessonAlreadyExistsError", "LessonChargedError", "CalendarAliasAlreadyExistsError",
    "CalendarEventAlreadyAssignedError", "SevdeskContactAlreadyLinkedError", "PreviewOutdatedError",
    "InvoiceStateError", "PayerBilledByHandError", "InvoiceReconcileTooEarlyError",
    "PrepaidAccountAlreadyOpenError", "PrepaidAccountChargedAheadError", "PrepaidAccountClosedError",
    "PrepaidAccountNotSettledError", "PrepaidAccountTopupOutstandingError",
    "PrepaidAccountStartsBeforeLastCloseError", "PrepaidEntryAlreadyVoidedError",
    "UnknownStudentError", "RateNotQuarterHourError", "LessonNotBillableError", "LessonNotStartedError",
    "CalendarEventNotAssignableError", "DeferralNotAfterTodayError",
    "MixedPayersError", "InvoiceBlockedError", "PrepaidEntryNotVoidableError", "TopupAmountOutOfRangeError",
    "SevdeskUnavailableError", "SevdeskRefusedError", "CalendarUnavailableError", "InvoiceNotPayableError",
    "SubjectPartChangedError", "SevdeskPartUnknownError",
}  # fmt: skip


@pytest.mark.parametrize("domain", CATALOGS)
def test_every_error_of_a_domain_is_in_its_catalog_and_pinned_on_a_route(domain: str):
    packages = CATALOGS[domain]
    # Importing the app has imported every module of the domain, so a class defined outside errors.py shows up.
    defined = {error for error in _subclasses(DomainError) if error.__module__.startswith(packages)}
    pinned = {type(error) for route in ROUTES.values() for error, *_ in route.errors}

    assert defined
    assert {error.__module__ for error in defined} == {f"app.services.{domain}.errors"}
    assert defined <= pinned
    if domain == "billing":
        assert {error.__name__ for error in defined} <= BILLING_SPEC_CATALOG


def _subclasses(error_type: type[DomainError]) -> set[type[DomainError]]:
    found = set(error_type.__subclasses__())
    return found.union(*(_subclasses(subclass) for subclass in found))


async def test_a_login_clients_route_validates_the_token_once(monkeypatch):
    """One guard declaration: the scope and the principal type are checked on a single validation."""
    validate = auth_dependencies.validate_access_token
    validations: list[str] = []

    def counting(token: str, settings: object) -> Principal:
        validations.append(token)
        return validate(token, SETTINGS)

    monkeypatch.setattr(auth_dependencies, "validate_access_token", counting)
    monkeypatch.setattr(action_tokens_service, "redeem_action_token", _returns_none)
    async with stubbed_client() as client:
        response = await client.post(
            "/api/v1/auth/password/redeem",
            json={"token": "sf_ua_whatever", "new_password": "correct horse battery staple"},
            headers=application_headers(Scope.AUTH_USERS_LOGIN),
        )

    assert response.status_code == 204
    assert len(validations) == 1


async def _returns_none(*_args: object, **_kwargs: object) -> None:
    return None
