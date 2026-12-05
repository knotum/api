"""The alert settings are optional, nested under ``ALERTS__``, accept a Discord webhook URL only and never show it."""

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.integrations.alerts.config import AlertSettings

VARIABLE = "ALERTS__DISCORD_WEBHOOK_URL"
WEBHOOK_ID = "424242424242424242"
TOKEN = "SyntheticAlertTokenForTestsOnly"
URL = f"https://discord.com/api/webhooks/{WEBHOOK_ID}/{TOKEN}"


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    """No ``ALERTS__*`` variable, and a working directory without an env file: independent of the checkout."""
    monkeypatch.delenv(VARIABLE, raising=False)
    monkeypatch.delenv(VARIABLE.lower(), raising=False)
    monkeypatch.chdir(tmp_path)
    return monkeypatch


@pytest.mark.parametrize("token", [TOKEN, "synthetic_Token-0123456789"])
def test_a_discord_webhook_url_is_read_under_its_prefix_and_shown_nowhere(clean_env, token: str):
    url = f"https://discord.com/api/webhooks/{WEBHOOK_ID}/{token}"
    clean_env.setenv(VARIABLE, url)

    settings = Settings(_env_file=None)

    assert settings.alerts.discord_webhook_url == SecretStr(url)
    for text in (repr(settings), str(settings), repr(settings.alerts), str(settings.alerts)):
        assert WEBHOOK_ID not in text and token not in text


@pytest.mark.parametrize("value", [None, ""], ids=["unset", "empty"])
def test_an_unset_or_empty_variable_means_no_alert(clean_env, value: str | None):
    if value is not None:
        clean_env.setenv(VARIABLE, value)

    for alerts in (AlertSettings(_env_file=None), Settings(_env_file=None).alerts):
        assert alerts.discord_webhook_url is None


@pytest.mark.parametrize(
    "url",
    [
        f"https://discordapp.com/api/webhooks/{WEBHOOK_ID}/{TOKEN}",
        f"https://canary.discord.com/api/webhooks/{WEBHOOK_ID}/{TOKEN}",
        f"https://evil.test/api/webhooks/{WEBHOOK_ID}/{TOKEN}",
        f"https://DISCORD.COM/api/webhooks/{WEBHOOK_ID}/{TOKEN}",
        f"http://discord.com/api/webhooks/{WEBHOOK_ID}/{TOKEN}",
        f"https://discord.com:443/api/webhooks/{WEBHOOK_ID}/{TOKEN}",
        f"https://{TOKEN}@discord.com/api/webhooks/{WEBHOOK_ID}/{TOKEN}",
        f"https://discord.com/api/webhooks/{WEBHOOK_ID}/{TOKEN}?wait=true",
        f"https://discord.com/api/webhooks/{WEBHOOK_ID}/{TOKEN}#{TOKEN}",
        f"https://discord.com/api/webhooks/{WEBHOOK_ID}/{TOKEN}/slack",
        f"https://discord.com/api/webhooks/{WEBHOOK_ID}/../{TOKEN}",
        f"https://discord.com/api/webhooks/{TOKEN}/{TOKEN}",
        f"https://discord.com/api/v10/webhooks/{WEBHOOK_ID}/{TOKEN}",
        f"https://discord.com/api/webhooks/{WEBHOOK_ID}/{TOKEN}\n",
        f" https://discord.com/api/webhooks/{WEBHOOK_ID}/{TOKEN}",
        f"discord.com/api/webhooks/{WEBHOOK_ID}/{TOKEN}",
        # Non-ASCII look-alikes: an Arabic-Indic digit in the id, a Cyrillic letter in the token (`\d`, `\w` take them).
        f"https://discord.com/api/webhooks/{WEBHOOK_ID}\u0664/{TOKEN}",
        f"https://discord.com/api/webhooks/{WEBHOOK_ID}/{TOKEN}\u0430",
    ],
)
def test_any_other_url_does_not_load_and_its_error_repeats_no_input(clean_env, url: str):
    clean_env.setenv(VARIABLE, url)

    for load in (lambda: AlertSettings(_env_file=None), lambda: Settings(_env_file=None)):
        with pytest.raises(ValueError, match=VARIABLE) as raised:
            load()
        # pydantic shortens an echoed input to its head and tail: a tail must not show either.
        for text in (str(raised.value), repr(raised.value)):
            assert "input_value" not in text
            assert TOKEN[-8:] not in text and WEBHOOK_ID[-6:] not in text
