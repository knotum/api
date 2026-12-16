import json
import re
from typing import Annotated, Self

from pydantic import AfterValidator, BeforeValidator, PositiveInt, SecretStr, StringConstraints, model_validator
from pydantic_core import PydanticUseDefault
from pydantic_settings import NoDecode, SettingsConfigDict

from app.integrations.config import EmptyIsDefault, IntegrationAccount, IntegrationMode, IntegrationSettings

type AccountObjectId = Annotated[PositiveInt | None, EmptyIsDefault]

_TOKEN = re.compile(r"[\x21-\x7e]+")
"""Printable ASCII without whitespace: what an HTTP header can carry unchanged."""


def _token(token: SecretStr) -> SecretStr:
    if not _TOKEN.fullmatch(token.get_secret_value()):
        raise ValueError(
            "SEVDESK__TOKEN must be printable ASCII without whitespace; leave the variable out to unset it"
        )
    return token


def _json_or_default(value: object) -> object:
    """A variable's JSON decoded, an empty one the default; the error repeats nothing of the input."""
    if value == "":
        raise PydanticUseDefault
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise ValueError("SEVDESK__PART_IDS must be a JSON object") from None
    return _distinct_labels(value)


def _distinct_labels(value: object) -> object:
    """Refuse a subject that appears twice once stripped (``"Mathe"`` and ``" Mathe"``): the label's stripping would
    keep one of the two parts silently. The error repeats nothing of the input."""
    if isinstance(value, dict):
        labels = [label.strip() for label in value if isinstance(label, str)]
        if len(labels) != len(set(labels)):
            raise ValueError("SEVDESK__PART_IDS names a subject twice")
    return value


type SubjectLabel = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
type PartIds = Annotated[dict[SubjectLabel, PositiveInt], NoDecode, BeforeValidator(_json_or_default)]


class SevdeskSettings(IntegrationSettings):
    """sevDesk settings (``SEVDESK__*``). All optional, so the app starts without them; a call without
    ``token`` or ``expected_account_id`` is refused - unless ``mode`` is ``fake``, which calls nothing.

    The ids belong to one sevDesk account and differ between the trial and the live account, so they are
    configuration, never literals in code. An empty id means unset; an empty token is refused, as it is a secret
    that failed to load.
    """

    token: Annotated[SecretStr, AfterValidator(_token)] | None = None
    """The API token, sent as the raw ``Authorization`` header."""
    expected_account_id: AccountObjectId = None
    """The ``SevClient`` id the token must belong to (identity check, fail closed)."""
    contact_person_id: AccountObjectId = None
    """The ``SevUser`` named as contact person on every invoice."""
    hour_unit_id: AccountObjectId = None
    """The ``Unity`` of an invoice position counted in hours."""
    part_ids: PartIds = {}
    """A lesson's subject label (``Mathe``) to its sevDesk ``Part``, as JSON: ``{"Mathe": 58956695}`` (billing spec,
    PD4). A subject without one blocks the preview (``subject_without_part``)."""

    # A malformed token is still a token: no validation error repeats an input.
    model_config = SettingsConfigDict(env_prefix="SEVDESK__", hide_input_in_errors=True)

    @model_validator(mode="after")
    def _no_fake_on_the_live_account(self) -> Self:
        """The fake mode is for synthetic data only: with the live account it would stand in for the real one
        (billing spec, "sevDesk in ``dry_run`` and without a token")."""
        if self.mode is IntegrationMode.FAKE and self.account is IntegrationAccount.LIVE:
            raise ValueError("SEVDESK__MODE=fake is refused with SEVDESK__ACCOUNT=live")
        return self
