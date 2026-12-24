from enum import StrEnum
from typing import Annotated

from knotum_core.config import CoreSettings
from pydantic import AfterValidator, BeforeValidator
from pydantic_core import PydanticUseDefault


class IntegrationMode(StrEnum):
    """Whether an integration's writes leave the process."""

    DRY_RUN = "dry_run"
    """Reads go out, writes do not: a write returns the request it would have sent."""
    LIVE = "live"
    """Reads and writes go out."""
    FAKE = "fake"
    """sevDesk only: nothing goes out - the billing services get the in-process fake client instead of the real one
    (``app/integrations/sevdesk/fake.py``), with synthetic data; refused with a ``live`` account and by every other
    integration's settings, and the transport refuses to open in it."""


class IntegrationAccount(StrEnum):
    """Which account of the remote system the settings point at."""

    TRIAL = "trial"
    """A test account holding synthetic data only."""
    LIVE = "live"
    """The production account."""


def _default_if_empty(value: object) -> object:
    if value == "":
        raise PydanticUseDefault
    return value


EmptyIsDefault = BeforeValidator(_default_if_empty)
"""An empty variable (``SEVDESK__HOUR_UNIT_ID=``, as ``.env.example`` lists it) means unset: the default applies."""


def _not_fake(mode: IntegrationMode) -> IntegrationMode:
    if mode is IntegrationMode.FAKE:
        raise ValueError("fake is a mode of sevDesk only")
    return mode


type RealMode = Annotated[IntegrationMode, EmptyIsDefault, AfterValidator(_not_fake)]
"""The mode of an integration without a fake client: ``dry_run`` or ``live``."""


class IntegrationSettings(CoreSettings):
    """Base of every integration's settings; a subclass sets its ``env_prefix`` (``SEVDESK__``).

    Everything has a default, so the app starts without any integration configured: the default mode
    is ``dry_run`` and the default account ``trial``, whose identity check refuses a production account.
    """

    mode: Annotated[IntegrationMode, EmptyIsDefault] = IntegrationMode.DRY_RUN
    account: Annotated[IntegrationAccount, EmptyIsDefault] = IntegrationAccount.TRIAL
