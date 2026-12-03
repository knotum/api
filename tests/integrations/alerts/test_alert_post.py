"""The alert post: always sent, to ``discord.com`` only, pinging no one, and the URL in no log line, error or repr."""

import json
import traceback

import httpx
import pytest
from pydantic import SecretStr

from app.core.logging import LogFormat, LoggingSettings, LogLevel, configure_logging
from app.integrations.alerts.client import MAX_CONTENT_LENGTH, WEBHOOK_PATH_TEMPLATE, post_alert
from app.integrations.alerts.config import AlertSettings
from app.integrations.errors import (
    IntegrationError,
    IntegrationRefusedError,
    IntegrationRejectedError,
    OutcomeUnknownError,
)
from app.integrations.guards import CONTRACT_RUN_ENV
from app.integrations.transport import path_template

WEBHOOK_ID = "424242424242424242"
TOKEN = "SyntheticAlertTokenForTestsOnly"
"""Letters only, so it passes for a route word: ``path_template`` would let it through, the template must not."""
PATH = f"/api/webhooks/{WEBHOOK_ID}/{TOKEN}"
SETTINGS = AlertSettings(_env_file=None, discord_webhook_url=SecretStr(f"https://discord.com{PATH}"))


class Recorded:
    """A MockTransport handler that answers with fixed responses in turn, or raises, and remembers every request."""

    def __init__(self, *answers: httpx.Response | Exception) -> None:
        self.requests: list[httpx.Request] = []
        self._answers = list(answers) or [httpx.Response(204)]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self._answers.pop(0) if len(self._answers) > 1 else self._answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


@pytest.fixture
def restore_logging():
    yield
    configure_logging(LoggingSettings())


async def test_the_post_goes_to_the_webhook_on_discord_com_and_mentions_no_one():
    handler = Recorded()

    await post_alert(SETTINGS, "Synthetic alert @everyone", transport=handler.transport)

    (request,) = handler.requests
    assert (request.method, request.url.scheme, request.url.host, request.url.path) == (
        "POST",
        "https",
        "discord.com",
        PATH,
    )
    assert request.url.query == b""
    assert json.loads(request.content) == {"content": "Synthetic alert @everyone", "allowed_mentions": {"parse": []}}
    assert "authorization" not in request.headers
    assert request.headers["user-agent"] == "knotum-api"


async def test_without_the_setting_nothing_is_sent():
    handler = Recorded()

    await post_alert(AlertSettings(_env_file=None, discord_webhook_url=None), "Synthetic", transport=handler.transport)

    assert handler.requests == []


async def test_a_long_text_is_cut_to_discords_limit():
    handler = Recorded()

    await post_alert(SETTINGS, "x" * (MAX_CONTENT_LENGTH + 500), transport=handler.transport)

    content = json.loads(handler.requests[0].content)["content"]
    assert len(content) == MAX_CONTENT_LENGTH == 2000 and content.endswith("…")


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(400, json={"message": "Synthetic"}), IntegrationRejectedError),
        (httpx.Response(429, json={"retry_after": 1}), IntegrationRejectedError),
        (httpx.Response(500), OutcomeUnknownError),
        (httpx.Response(302, headers={"Location": "https://discord.com/elsewhere"}), OutcomeUnknownError),
        (httpx.ReadTimeout("timed out"), OutcomeUnknownError),
    ],
)
async def test_a_failing_post_raises_and_is_never_repeated(answer, error: type[IntegrationError]):
    handler = Recorded(answer)

    with pytest.raises(error):
        await post_alert(SETTINGS, "Synthetic", transport=handler.transport)

    assert len(handler.requests) == 1


@pytest.mark.parametrize("contract", [False, True])
async def test_under_pytest_the_post_on_a_real_transport_is_refused(monkeypatch, contract: bool):
    """The alert's account is ``live``: even the contract run reaches no real webhook."""
    if contract:
        monkeypatch.setenv(CONTRACT_RUN_ENV, "1")

    with pytest.raises(IntegrationRefusedError, match="live mode") as raised:
        await post_alert(SETTINGS, "Synthetic")

    for text in (str(raised.value), repr(raised.value)):
        assert TOKEN not in text and WEBHOOK_ID not in text


async def test_the_url_appears_in_no_log_line_error_or_repr(restore_logging, capsys, caplog):
    assert TOKEN in path_template(PATH), "the token must pass for a route word, or this test proves nothing"
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    errors: list[IntegrationError] = []
    answers = [
        httpx.Response(204),
        httpx.Response(400, json={"message": "Synthetic"}),
        httpx.Response(500),
        httpx.Response(307, headers={"Location": f"https://discord.com{PATH}/elsewhere"}),
        httpx.ReadTimeout("timed out"),
        httpx.ConnectError(f"refused: discord.com{PATH}"),
        httpx.LocalProtocolError(f"Illegal target {PATH}"),
    ]

    for answer in answers:
        try:
            await post_alert(SETTINGS, "Synthetic", transport=Recorded(answer).transport)
        except IntegrationError as exc:
            errors.append(exc)

    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert len(errors) == 6
    assert output.count("integration_request") == 7
    assert output.count(WEBHOOK_PATH_TEMPLATE) == 7
    assert all(WEBHOOK_PATH_TEMPLATE in str(error) for error in errors)
    texts = [output, caplog.text, repr(SETTINGS), str(SETTINGS)]
    for error in errors:
        texts += [str(error), repr(error), "".join(traceback.format_exception(error))]
    for text in texts:
        assert TOKEN not in text and WEBHOOK_ID not in text
