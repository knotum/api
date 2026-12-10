"""The password policy and the dummy hash a failed login is verified against (AUTH-9, AUTH-15)."""

import pytest

from app.core.auth.passwords import dummy_password_hash, meets_password_policy
from app.core.auth.secrets import verify_secret


@pytest.mark.parametrize(
    ("password", "accepted"),
    [
        ("", False),
        ("a" * 7, False),
        ("a" * 8, True),
        ("a" * 128, True),
        ("a" * 129, False),
        # No composition rules and no list of forbidden passwords.
        ("12345678", True),
        ("        ", True),
        ("passwort", True),
        # A lone surrogate is valid JSON but no UTF-8: it could not be hashed.
        ("a long password \ud800", False),
    ],
)
def test_a_password_is_8_to_128_characters_of_text_and_nothing_else(password: str, accepted: bool):
    assert meets_password_policy(password) is accepted


def test_the_dummy_hash_is_a_real_hash_computed_once():
    assert dummy_password_hash() is dummy_password_hash()
    assert dummy_password_hash().startswith("$argon2")
    assert not verify_secret("", dummy_password_hash())
