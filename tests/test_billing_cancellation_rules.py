"""The 24-hour suggestion of a cancellation (billing spec, M12; BIL-25): a pure rule, so it is tested without a
database. Its boundary is checked across both clock changes, from the times as the maintainer enters them."""

from datetime import datetime

import pytest

from app.core.db.models import CancellationKind
from app.services.billing.lessons import Notice, minutes_before, suggestion

SPRING_START = "2026-03-29T16:00:00+02:00"  # the clocks went forward at 2 a.m.
FALL_START = "2026-10-25T16:00:00+01:00"  # the clocks went back at 3 a.m.


@pytest.mark.parametrize(
    ("kind", "starts_at", "cancelled_at", "expected"),
    [
        (CancellationKind.FAMILY, SPRING_START, "2026-03-28T15:01:00+01:00", (1439, Notice.LATE, True)),
        (CancellationKind.FAMILY, SPRING_START, "2026-03-28T15:00:00+01:00", (1440, Notice.IN_TIME, False)),
        (CancellationKind.FAMILY, FALL_START, "2026-10-24T17:01:00+02:00", (1439, Notice.LATE, True)),
        (CancellationKind.FAMILY, FALL_START, "2026-10-24T17:00:00+02:00", (1440, Notice.IN_TIME, False)),
        (CancellationKind.FAMILY, FALL_START, "2026-10-25T16:20:00+01:00", (-20, Notice.LATE, True)),
        (CancellationKind.FAMILY, FALL_START, None, (None, None, None)),
        (CancellationKind.MAINTAINER, FALL_START, "2026-10-25T15:30:00+01:00", (30, Notice.LATE, False)),
        (CancellationKind.NO_SHOW, FALL_START, None, (None, None, True)),
    ],
    ids=[
        "late-spring",
        "in-time-spring",
        "late-fall",
        "in-time-fall",
        "after-the-start",
        "family-without-a-time",
        "maintainer-late",
        "no-show",
    ],
)
def test_the_suggestion_turns_at_1440_minutes_and_follows_the_kind(
    kind: CancellationKind, starts_at: str, cancelled_at: str | None, expected: tuple[object, ...]
):
    minutes = minutes_before(
        datetime.fromisoformat(starts_at), None if cancelled_at is None else datetime.fromisoformat(cancelled_at)
    )
    suggested = suggestion(kind, minutes)

    assert (minutes, suggested.notice, suggested.suggest_billable) == expected
