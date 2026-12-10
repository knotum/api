"""A malformed billing setting stops the start (OPS-1, BIL-2): the default rate obeys rule G itself."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    """No ``BILLING__*`` variable, and a working directory without an env file: independent of the checkout."""
    monkeypatch.delenv("BILLING__DEFAULT_RATE_CENTS_PER_HOUR", raising=False)
    monkeypatch.delenv("billing__default_rate_cents_per_hour", raising=False)
    monkeypatch.chdir(tmp_path)
    return monkeypatch


def test_the_default_rate_is_30_euros_per_hour(clean_env):
    """Billing decision E: the rate a student without a rate of their own is billed at."""
    assert Settings(_env_file=None).billing.default_rate_cents_per_hour == 3000


@pytest.mark.parametrize(
    ("value", "starts"),
    [
        ("0", True),
        ("4", True),
        ("3600", True),
        ("3001", False),
        ("3002", False),
        ("-4", False),
        # Lax parsing would take `32.00` as 32 cents: a rate meant in euros would pass rule G.
        ("32.00", False),
        ("3e3", False),
        ("3000.0", False),
        ("+3000", False),
        (" 3000", False),
        ("3_000", False),
        ("３０００", False),
    ],
)
def test_a_default_rate_off_the_quarter_hour_or_not_in_digits_stops_the_start(clean_env, value: str, starts: bool):
    clean_env.setenv("BILLING__DEFAULT_RATE_CENTS_PER_HOUR", value)

    if starts:
        assert Settings(_env_file=None).billing.default_rate_cents_per_hour == int(value)
    else:
        with pytest.raises(ValidationError) as raised:
            Settings(_env_file=None)
        assert raised.value.errors()[0]["loc"][-1] == "default_rate_cents_per_hour"
