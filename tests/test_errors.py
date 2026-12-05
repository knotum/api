"""A domain error's ``code`` is stable and unique: derived from its class name unless set, and a set one is not
inherited (API-3)."""

import pytest

from app.core.errors import ConflictError, DomainError, NotFoundError


class WidgetNotFoundError(NotFoundError):
    message = "Widget not found"


class HTTPGatewayTimeoutV2Error(DomainError):
    pass


class RenamedWidgetError(ConflictError):
    code = "widget_locked"


class ChildOfRenamedError(RenamedWidgetError):
    pass


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (WidgetNotFoundError, "widget_not_found"),
        (HTTPGatewayTimeoutV2Error, "http_gateway_timeout_v2"),
        (RenamedWidgetError, "widget_locked"),
        (ChildOfRenamedError, "child_of_renamed"),
    ],
    ids=["from-the-class-name", "acronyms-and-digits-together", "explicit-code-wins", "explicit-code-not-inherited"],
)
def test_the_code_comes_from_the_class_name_unless_the_class_sets_its_own(error: type[DomainError], code: str):
    assert error.code == code


def test_a_subclass_keeps_its_categorys_safe_message_unless_it_sets_its_own():
    assert ChildOfRenamedError.message == ConflictError.message
    assert WidgetNotFoundError.message == "Widget not found"
