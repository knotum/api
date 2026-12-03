import base64
import binascii
import re
from typing import Annotated
from uuid import UUID

from knotum_core.config import CoreSettings
from pydantic import AfterValidator, Field, SecretStr
from pydantic_settings import SettingsConfigDict

from app.integrations.config import EmptyIsDefault, IntegrationMode

MAILBOX_ADDRESS = re.compile(r"[^\s/?#@%]+@[^\s/?#@%]+")
"""An address that goes into a URL path unchanged: no whitespace, no path, query or fragment delimiter. The calendar
mailboxes' addresses take a narrower form (``require_mailbox_address`` in ``app/services/calendar/mailboxes.py``)."""


def _mailbox(value: str) -> str:
    if not MAILBOX_ADDRESS.fullmatch(value):
        raise ValueError("GRAPH__MAILBOX must be one e-mail address")
    return value


type Mailbox = Annotated[str, AfterValidator(_mailbox)]


def _pem(variable: str, label: str) -> AfterValidator:
    """A PEM text base64-encoded into one line, as the secret settings hold it; the value is never repeated."""
    marker = re.compile(rf"-----BEGIN [A-Z ]*{label}-----")

    def validate(value: SecretStr) -> SecretStr:
        try:
            text = base64.b64decode(value.get_secret_value(), validate=True).decode("ascii")
        except binascii.Error, UnicodeDecodeError:
            raise ValueError(f"{variable} must be a PEM text, base64-encoded into one line") from None
        if not marker.search(text):
            raise ValueError(f"{variable} must hold a PEM {label.lower()}")
        return value

    return AfterValidator(validate)


class GraphSettings(CoreSettings):
    """Microsoft Graph settings (``GRAPH__*``). All optional, so the app starts without them; a call without the
    app's credential is refused before anything is sent, and so is billing's calendar read without the mailbox or
    the calendar name. A lesson mailbox row needs neither: its address is data.

    There is no ``GRAPH__ACCOUNT``: Graph has no trial, so the client treats its tenant as a live account, which
    no test run - the contract run included - may reach.
    """

    mode: Annotated[IntegrationMode, EmptyIsDefault] = IntegrationMode.DRY_RUN
    """As for sevDesk: in ``dry_run`` the client's one write, an event's categories (``set_categories``), is
    planned and not sent; reads - the token request among them - go out in both."""
    tenant_id: Annotated[UUID | None, EmptyIsDefault] = Field(default=None, repr=False)
    """The Entra tenant of the app ``knotum-api``."""
    client_id: Annotated[UUID | None, EmptyIsDefault] = None
    """The application (client) id of the app ``knotum-api``."""
    certificate_pem: Annotated[SecretStr, _pem("GRAPH__CERTIFICATE_PEM", "CERTIFICATE")] | None = None
    """This location's certificate, registered with the app: its PEM text, base64-encoded into one line."""
    private_key_pem: Annotated[SecretStr, _pem("GRAPH__PRIVATE_KEY_PEM", "PRIVATE KEY")] | None = None
    """The certificate's unencrypted RSA key: its PEM text, base64-encoded into one line."""
    mailbox: Annotated[Mailbox | None, EmptyIsDefault] = Field(default=None, repr=False)
    """The address of the mailbox that holds billing's lesson calendar; a lesson mailbox row brings its own."""
    calendar_name: Annotated[str | None, EmptyIsDefault] = Field(default=None, repr=False)
    """The name of the lesson calendar in that mailbox."""

    # A malformed secret is still a secret: no validation error repeats an input.
    model_config = SettingsConfigDict(env_prefix="GRAPH__", hide_input_in_errors=True)
