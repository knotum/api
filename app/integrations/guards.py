"""The guards that keep a test run and an agent session off real systems.

Under pytest nothing reaches the network and ``live`` mode is refused - unless the contract run is
active (``CONTRACT_RUN_ENV=1``) against a ``trial`` account. ``live`` on an ``httpx.MockTransport`` is allowed: it
reaches no network (ADR 0011, point 8). A process counts as under pytest when pytest is imported or set
``PYTEST_VERSION``, which a subprocess of a test inherits. In an agent session (``app.core.agent_session``) no request
reaches an account but a ``trial`` one, whatever started the process: Microsoft Graph and the alerts webhook use
``live`` accounts only, so an agent reaches neither.
"""

import os
import sys

from app.core.agent_session import AGENT_SESSION_VARIABLE, in_agent_session

from .config import IntegrationAccount
from .errors import IntegrationRefusedError

CONTRACT_RUN_ENV = "KNOTUM_API_CONTRACT_RUN"


def running_under_pytest() -> bool:
    """Whether this process runs tests or was started by one; no knotum API process outside tests does either."""
    return "pytest" in sys.modules or "PYTEST_VERSION" in os.environ


def contract_run_active() -> bool:
    """Whether this process is a contract run."""
    return os.environ.get(CONTRACT_RUN_ENV) == "1"


def ensure_live_allowed(account: IntegrationAccount, *, mock_transport: bool) -> None:
    """Refuse ``live`` mode under pytest, except on a mock transport or in the contract run against a ``trial`` account.

    ``mock_transport`` says whether the requests go to an ``httpx.MockTransport``, which reaches no network.
    """
    if mock_transport:
        return
    _ensure_contract_run_on_trial(account, "live mode")


def ensure_network_allowed(account: IntegrationAccount) -> None:
    """Refuse real network to an account but a ``trial`` one in an agent session, and any real network under pytest
    except in the contract run against a ``trial`` account."""
    if account is not IntegrationAccount.TRIAL and in_agent_session():
        raise IntegrationRefusedError(
            f"real network to a {account.value} account is refused in an agent session ({AGENT_SESSION_VARIABLE}=1)"
        )
    _ensure_contract_run_on_trial(account, "real network")


def _ensure_contract_run_on_trial(account: IntegrationAccount, what: str) -> None:
    if not running_under_pytest():
        return
    if not contract_run_active():
        raise IntegrationRefusedError(f"{what} is refused under pytest without {CONTRACT_RUN_ENV}=1")
    if account is not IntegrationAccount.TRIAL:
        raise IntegrationRefusedError(f"{what} under pytest is allowed for a trial account only")
