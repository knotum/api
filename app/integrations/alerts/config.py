import re
from typing import Annotated

from knotum_core.config import CoreSettings
from pydantic import AfterValidator, SecretStr
from pydantic_settings import SettingsConfigDict

from app.integrations.config import EmptyIsDefault

DISCORD_HOST = "discord.com"
WEBHOOK_BASE_URL = f"https://{DISCORD_HOST}/api/webhooks"
_WEBHOOK_URL = re.compile(rf"{re.escape(WEBHOOK_BASE_URL)}/[0-9]+/[A-Za-z0-9_-]+")
"""A webhook URL as Discord shows it, ``/<id>/<token>`` after the base URL: no port, userinfo, query or fragment."""


def _webhook_url(value: SecretStr) -> SecretStr:
    """The URL's path carries the webhook's token: the value is never repeated."""
    if not _WEBHOOK_URL.fullmatch(value.get_secret_value()):
        raise ValueError(f"ALERTS__DISCORD_WEBHOOK_URL must be a Discord webhook URL, {WEBHOOK_BASE_URL}/<id>/<token>")
    return value


type WebhookUrl = Annotated[SecretStr, AfterValidator(_webhook_url)]


class AlertSettings(CoreSettings):
    """Alert settings (``ALERTS__*``). Optional, so the app starts without them; unset, a failed job is only logged."""

    discord_webhook_url: Annotated[WebhookUrl | None, EmptyIsDefault] = None
    """The webhook of the operations channel; a secret, as its path carries the token. An empty value means unset."""

    # A malformed URL may still hold the token: no validation error repeats an input.
    model_config = SettingsConfigDict(env_prefix="ALERTS__", hide_input_in_errors=True)
