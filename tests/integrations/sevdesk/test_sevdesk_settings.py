"""sevDesk settings are optional, nested under ``SEVDESK__`` and keep the token out of every representation."""

import pytest

from app.core.config import Settings
from app.integrations.config import IntegrationAccount, IntegrationMode
from app.integrations.errors import IntegrationRefusedError
from app.integrations.graph.config import GraphSettings
from app.integrations.sevdesk.client import ALLOWED_HOSTS, BASE_URL
from app.integrations.sevdesk.config import SevdeskSettings
from app.integrations.transport import IntegrationHttp

FIELDS = ("MODE", "ACCOUNT", "TOKEN", "EXPECTED_ACCOUNT_ID", "CONTACT_PERSON_ID", "HOUR_UNIT_ID")


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    """No ``SEVDESK__*`` variable, and a working directory without an env file: independent of the checkout."""
    for field in FIELDS:
        monkeypatch.delenv(f"SEVDESK__{field}", raising=False)
        monkeypatch.delenv(f"sevdesk__{field.lower()}", raising=False)
    monkeypatch.chdir(tmp_path)
    return monkeypatch


def test_nested_settings_read_no_env_file_when_the_app_settings_read_none(clean_env, tmp_path):
    (tmp_path / ".env").write_text("SEVDESK__ACCOUNT=live\nSEVDESK__TOKEN=synthetic-from-a-file\n")

    unread = Settings(_env_file=None).sevdesk
    read = Settings().sevdesk

    assert (unread.account, unread.token) == (IntegrationAccount.TRIAL, None)
    assert read.account is IntegrationAccount.LIVE and read.token is not None


def test_the_app_settings_load_without_any_sevdesk_variable(clean_env):
    sevdesk = Settings(_env_file=None).sevdesk

    assert (sevdesk.mode, sevdesk.account) == (IntegrationMode.DRY_RUN, IntegrationAccount.TRIAL)
    assert sevdesk.token is None and sevdesk.expected_account_id is None


@pytest.mark.parametrize(
    ("field", "value", "hidden"),
    [("HOUR_UNIT_ID", "0", None), ("PART_IDS", '{"Mathe": 58956695, " Mathe": 58956697}', "58956697")],
    ids=["hour unit", "a subject twice"],
)
def test_an_invalid_value_is_refused(clean_env, field: str, value: str, hidden: str | None):
    """A refusal repeats nothing of the input: ``hidden`` is a part of it the error must not name."""
    clean_env.setenv(f"SEVDESK__{field}", value)

    with pytest.raises(ValueError, match=f"SEVDESK__{field}|{field.lower()}") as raised:
        SevdeskSettings(_env_file=None)
    assert hidden is None or hidden not in str(raised.value)


def test_an_empty_variable_means_unset(clean_env):
    for field in FIELDS:
        if field != "TOKEN":
            clean_env.setenv(f"SEVDESK__{field}", "")

    for sevdesk in (SevdeskSettings(_env_file=None), Settings(_env_file=None).sevdesk):
        assert (sevdesk.mode, sevdesk.account) == (IntegrationMode.DRY_RUN, IntegrationAccount.TRIAL)
        assert (sevdesk.expected_account_id, sevdesk.contact_person_id, sevdesk.hour_unit_id) == (None, None, None)


@pytest.mark.parametrize("token", ["", "synthetic token", "synthetic-token\n", "synthetic-tökén", "synthetic\x7f"])
def test_an_empty_or_spaced_token_is_refused(clean_env, token: str):
    clean_env.setenv("SEVDESK__TOKEN", token)

    for load in (lambda: SevdeskSettings(_env_file=None), lambda: Settings(_env_file=None)):
        with pytest.raises(ValueError, match="SEVDESK__TOKEN") as raised:
            load()
        assert token.strip() == "" or token not in str(raised.value)


def _graph_in_fake_mode() -> object:
    return GraphSettings(_env_file=None, mode="fake")


def _http_in_fake_mode() -> object:
    return IntegrationHttp(
        name="sevdesk",
        base_url=BASE_URL,
        allowed_hosts=ALLOWED_HOSTS,
        mode=IntegrationMode.FAKE,
        account=IntegrationAccount.TRIAL,
    )


@pytest.mark.parametrize(
    "build",
    [
        lambda: SevdeskSettings(_env_file=None, mode="fake", account="live"),
        _graph_in_fake_mode,
        _http_in_fake_mode,
    ],
    ids=["sevdesk with the live account", "graph", "a real client"],
)
def test_the_fake_mode_is_refused_where_it_could_stand_in_for_a_real_account(clean_env, build):
    """BIL-48 (billing spec, "sevDesk in `dry_run` and without a token"): `fake` never meets the live account,
    belongs to sevDesk alone, and a real client refuses to open in it - so the fake is used only with it. The `graph`
    row is a configuration test: it catches, before production, a `GRAPH__MODE=fake` that would be refused only at
    the first Graph call instead of at startup."""
    with pytest.raises((ValueError, IntegrationRefusedError)):
        build()
