"""The doctor only reads, prints ids and configuration names, and never a person's data."""

import sys

import httpx
import pytest

from app.cli import sevdesk_doctor
from app.cli.sevdesk_doctor import main, run
from app.integrations.config import IntegrationAccount, IntegrationMode
from app.integrations.guards import CONTRACT_RUN_ENV
from app.integrations.sevdesk.config import SevdeskSettings
from tests.integrations.sevdesk.fake_sevdesk import ACCOUNT_ID, TRIAL_COMPANY, FakeSevdesk, objects

PERSONAL = ("Synthia", "Examplova", "synthia@mail.example.com", TRIAL_COMPANY)


async def _doctor(account, settings, fake: FakeSevdesk, *, discover: bool = False) -> tuple[int, list[str]]:
    lines: list[str] = []
    code = await run(account, discover_accounts=discover, settings=settings, transport=fake.transport, out=lines.append)
    return code, lines


@pytest.fixture
def configured(fake_sevdesk: FakeSevdesk) -> FakeSevdesk:
    user = {
        "id": "11",
        "objectName": "SevUser",
        "firstName": "Synthia",
        "lastName": "Examplova",
        "email": "synthia@mail.example.com",
        "sevClient": {"id": str(ACCOUNT_ID), "objectName": "SevClient"},
    }
    fake_sevdesk.on("GET", "/Tools/bookkeepingSystemVersion", objects({"version": "2.0"}))
    fake_sevdesk.on("GET", "/SevUser/11", objects([user]))
    fake_sevdesk.on("GET", "/SevUser", objects([user]))
    fake_sevdesk.on("GET", "/Unity/12", objects([{"id": "12", "objectName": "Unity", "name": "Std."}]))
    setting = {"id": "13", "objectName": "ContactCustomFieldSetting", "name": "Zahlungsart"}
    fake_sevdesk.on("GET", "/ContactCustomFieldSetting/13", objects([setting]))
    fake_sevdesk.on("GET", "/ContactCustomFieldSetting", objects([setting]))
    return fake_sevdesk


async def test_a_complete_configuration_passes_without_printing_personal_data(settings, configured, capsys):
    code, lines = await _doctor(IntegrationAccount.TRIAL, settings, configured)

    output = capsys.readouterr().out + "\n".join(lines)
    assert code == 0
    assert lines == [
        f"ok   account: {ACCOUNT_ID} (trial)",
        "ok   bookkeeping system: 2.0",
        "ok   contact person (SevUser): 11",
        "ok   hour unit (Unity): 12 (Std.)",
        "ok   payment method (ContactCustomFieldSetting): 13 (Zahlungsart)",
    ]
    assert not any(value in output for value in PERSONAL)
    assert configured.sent("GET") == configured.sent()


async def test_it_runs_in_dry_run_whatever_the_configured_mode(settings, configured, monkeypatch):
    monkeypatch.delenv(CONTRACT_RUN_ENV, raising=False)
    live = settings.model_copy(update={"mode": IntegrationMode.LIVE})

    assert (await _doctor(IntegrationAccount.TRIAL, live, configured))[0] == 0


FAILED_CHECKS = {
    "a missing id": ({"hour_unit_id": 99}, None, "FAIL hour unit (Unity): 99 does not exist"),
    "an unset id": (
        {"contact_person_id": None},
        None,
        "FAIL contact person (SevUser): SEVDESK__CONTACT_PERSON_ID is not set",
    ),
    "bookkeeping system 1.0": ({}, "1.0", "FAIL bookkeeping system: 1.0"),
}


@pytest.mark.parametrize(("change", "version", "failure"), FAILED_CHECKS.values(), ids=FAILED_CHECKS.keys())
async def test_a_failed_check_fails_the_run(settings, configured, change, version: str | None, failure: str):
    if version is not None:
        configured.on("GET", "/Tools/bookkeepingSystemVersion", objects({"version": version}))

    code, lines = await _doctor(IntegrationAccount.TRIAL, settings.model_copy(update=change), configured)

    assert code == 1
    assert failure in lines


async def test_a_failed_identity_check_stops_after_the_identity_read(settings, configured):
    configured.on("GET", "/SevClient", objects([{"id": "4712", "name": TRIAL_COMPANY}]))

    code, lines = await _doctor(IntegrationAccount.TRIAL, settings, configured)

    assert code == 1
    assert lines == [f"FAIL account: the token belongs to sevDesk account 4712, not to {ACCOUNT_ID}"]
    assert configured.sent() == ["GET /SevClient"]


async def test_an_account_other_than_the_requested_one_is_refused_before_any_call(settings, configured):
    code, lines = await _doctor(IntegrationAccount.LIVE, settings, configured)

    assert code == 1
    assert lines == ["SEVDESK__ACCOUNT is trial, not live: refusing"]
    assert configured.requests == []


DISCOVERED = {
    "a trial": (
        objects([{"id": str(ACCOUNT_ID), "name": TRIAL_COMPANY}]),
        f"id={ACCOUNT_ID} TRIAL marker: yes",
        {"id": "4713", "objectName": "SevClient"},
        "sevClient ids 4713",
    ),
    "no trial": (
        objects([{"id": "4712", "name": "Example Tutoring Company"}]),
        "id=4712 TRIAL marker: no",
        None,
        "sevClient ids none",
    ),
}


@pytest.mark.parametrize(("answer", "expected", "owner", "owners"), DISCOVERED.values(), ids=DISCOVERED.keys())
async def test_discover_sends_its_three_reads_and_prints_ids_and_the_marker_only(
    answer, expected: str, owner: dict[str, str] | None, owners: str, settings: SevdeskSettings, configured, capsys
):
    configured.on("GET", "/SevClient", answer)
    setting = {"id": "13", "objectName": "ContactCustomFieldSetting", "name": "Zahlungsart", "sevClient": owner}
    configured.on("GET", "/ContactCustomFieldSetting", objects([setting]))
    unchecked = settings.model_copy(update={"expected_account_id": None})

    code, lines = await _doctor(IntegrationAccount.TRIAL, unchecked, configured, discover=True)

    output = capsys.readouterr().out + "\n".join(lines)
    assert code == 0
    assert lines == [
        f"ok   GET /SevClient: {expected}",
        f"ok   GET /SevUser: sevClient ids {ACCOUNT_ID}",
        f"ok   GET /ContactCustomFieldSetting: {owners}",
    ]
    assert "Example" not in output and "Zahlungsart" not in output
    assert not any(value in output for value in PERSONAL)
    assert configured.sent() == ["GET /SevClient", "GET /SevUser", "GET /ContactCustomFieldSetting"]


@pytest.mark.parametrize("failing", ["/SevClient", "/SevUser", "/ContactCustomFieldSetting"])
async def test_a_failed_discover_read_fails_the_run_and_stops(failing: str, settings, configured):
    configured.on("GET", failing, httpx.Response(401, json={"error": {"message": "Synthetic"}}))
    unchecked = settings.model_copy(update={"expected_account_id": None})

    code, lines = await _doctor(IntegrationAccount.TRIAL, unchecked, configured, discover=True)

    assert code == 1
    assert len(lines) == 1 and lines[0].startswith(f"FAIL discover: sevdesk GET /api/v1{failing} was rejected")
    reads = ["GET /SevClient", "GET /SevUser", "GET /ContactCustomFieldSetting"]
    assert configured.sent() == reads[: reads.index(f"GET {failing}") + 1]


@pytest.mark.parametrize(
    ("environment", "account", "code"),
    [
        pytest.param({"CI": "true"}, "trial", "sevdesk-doctor never runs in CI", id="ci"),
        pytest.param(
            {"CLAUDECODE": "1"}, "live", "sevdesk-doctor live never runs in an agent session", id="agent-live"
        ),
        pytest.param({"CLAUDECODE": "1"}, "trial", 0, id="agent-trial"),
        pytest.param({}, "live", 0, id="maintainer-live"),
    ],
)
def test_main_refuses_ci_and_an_agent_on_the_live_account(monkeypatch, environment, account, code):
    """``code`` is what the process exits with: a refusal's message, or the run's status."""
    for name in ("CI", "CLAUDECODE"):
        if name in environment:
            monkeypatch.setenv(name, environment[name])
        else:
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys, "argv", ["sevdesk_doctor", "--account", account])

    async def checked(*args, **kwargs) -> int:
        return 0

    monkeypatch.setattr(sevdesk_doctor, "run", checked)
    monkeypatch.setattr(sevdesk_doctor, "configure_logging", lambda settings: None)

    with pytest.raises(SystemExit) as exited:
        main()
    assert exited.value.code == code
