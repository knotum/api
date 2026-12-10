"""Auth settings refuse a lifetime or a lockout bound of zero (AUTH-10, AUTH-14)."""

import pytest
from pydantic import ValidationError

from app.core.auth import AuthSettings


@pytest.mark.parametrize(
    "setting",
    [
        "invitation_expire_hours",
        "password_reset_expire_hours",
        "discord_link_code_expire_hours",
        "refresh_token_expire_days",
        "login_lockout_threshold",
        "login_lockout_max_minutes",
    ],
)
def test_a_lifetime_or_lockout_setting_must_be_positive(setting: str):
    """A lifetime of zero would issue tokens that are expired on arrival."""
    with pytest.raises(ValidationError):
        AuthSettings.model_validate({"secret_key": "test-signing-secret-with-at-least-32-bytes", setting: 0})
