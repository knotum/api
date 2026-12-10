"""A malformed billing setting stops the start (OPS-1, BIL-2): the default rate obeys rule G itself, and the
PayPal-blocked customer numbers are a comma-separated list or nothing, never echoed (DP-4, DP-7)."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    """No ``BILLING__*`` variable, and a working directory without an env file: independent of the checkout."""
    for name in ("BILLING__DEFAULT_RATE_CENTS_PER_HOUR", "BILLING__PAYPAL_BLOCKED_CUSTOMER_NUMBERS"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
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


@pytest.mark.parametrize(
    ("value", "numbers"),
    [
        ("", set()),
        ("1000", {"1000"}),
        ("1000,KD-7,0042", {"1000", "KD-7", "0042"}),
        (" 1000 , 1001 ,", {"1000", "1001"}),
        ("KD_7.1", {"KD_7.1"}),
        ("1000,1000", {"1000"}),
    ],
)
def test_the_paypal_blocked_customer_numbers_are_read_as_a_comma_separated_list(clean_env, value: str, numbers):
    clean_env.setenv("BILLING__PAYPAL_BLOCKED_CUSTOMER_NUMBERS", value)

    assert Settings(_env_file=None).billing.paypal_blocked_customer_numbers == numbers


@pytest.mark.parametrize(
    "value",
    ['["1000","1001"]', "[1000, 1001]", "1000 1001", "1000,10 01", '"1000"', "'1000'", "1000;1001", "1000,KD/7"],
)
def test_a_blocked_customer_list_written_otherwise_stops_the_start(clean_env, value: str):
    """Fail closed: a list written otherwise - JSON, spaces inside an item, quotes - would block nobody silently."""
    clean_env.setenv("BILLING__PAYPAL_BLOCKED_CUSTOMER_NUMBERS", value)

    with pytest.raises(ValidationError) as raised:
        Settings(_env_file=None)
    assert raised.value.errors()[0]["loc"][-1] == "paypal_blocked_customer_numbers"


def test_a_blocked_customer_number_appears_in_no_settings_error_or_repr(clean_env):
    clean_env.setenv("BILLING__PAYPAL_BLOCKED_CUSTOMER_NUMBERS", 'KD-73915,"KD-62817"')
    with pytest.raises(ValidationError) as refused:
        Settings(_env_file=None)
    clean_env.setenv("BILLING__PAYPAL_BLOCKED_CUSTOMER_NUMBERS", "KD-73915")

    shown = str(refused.value) + repr(Settings(_env_file=None))
    assert "73915" not in shown and "62817" not in shown
