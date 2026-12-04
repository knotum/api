"""The post to the operations channel's Discord webhook (ADR 0011, point 7; calendar-categories spec, decision I).

It always sends: a report that is only planned reports nothing, so there is no ``dry_run`` and no ``PlannedRequest``.
The webhook URL is a secret - its path carries the token - so a log line and an error name the path by
``WEBHOOK_PATH_TEMPLATE`` only. A post is never repeated; a failing one is the caller's to log.
"""

from app.integrations.config import IntegrationAccount, IntegrationMode
from app.integrations.transport import InnerTransport, IntegrationHttp

from .config import DISCORD_HOST, WEBHOOK_BASE_URL, AlertSettings

WEBHOOK_PATH_TEMPLATE = "/api/webhooks/{id}/{token}"
USER_AGENT = "knotum-api"
"""As the sevDesk and Graph clients send it."""
MAX_CONTENT_LENGTH = 2000
"""Discord's limit for a message's ``content``."""
TIMEOUT_SECONDS = 10.0
"""Shorter than the transport's default: the post runs inside the jobs worker's loop."""


def content(text: str) -> str:
    """``text`` within ``MAX_CONTENT_LENGTH``, cut with an ellipsis if longer."""
    return text if len(text) <= MAX_CONTENT_LENGTH else f"{text[: MAX_CONTENT_LENGTH - 1]}…"


async def post_alert(settings: AlertSettings, text: str, *, transport: InnerTransport | None = None) -> None:
    """Post ``text`` to ``ALERTS__DISCORD_WEBHOOK_URL``, mentioning no one; without the setting send nothing.

    Raises what the transport raises - ``IntegrationRejectedError`` for a ``4xx``, ``OutcomeUnknownError`` for a
    post that may have reached Discord. ``transport`` is for tests (``httpx.MockTransport``).
    """
    url = settings.discord_webhook_url
    if url is None:
        return
    http = IntegrationHttp(
        name="alerts",
        base_url=WEBHOOK_BASE_URL,
        allowed_hosts=frozenset({DISCORD_HOST}),
        headers={"User-Agent": USER_AGENT},
        mode=IntegrationMode.LIVE,
        account=IntegrationAccount.LIVE,
        transport=transport,
        timeout=TIMEOUT_SECONDS,
    )
    body = {"content": content(text), "allowed_mentions": {"parse": []}}
    async with http:
        await http.write("POST", url.get_secret_value(), json=body, template=WEBHOOK_PATH_TEMPLATE)
