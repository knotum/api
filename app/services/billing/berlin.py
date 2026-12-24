"""The Berlin calendar billing counts by: lessons are stored in UTC and billed in ``Europe/Berlin``, daylight saving
included (money rule 9).

The one home of the billing time zone, for the pure builders and the lesson services alike. Pure: no session, no
integration, no clock.
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

BILLING_TIME_ZONE = ZoneInfo("Europe/Berlin")


def berlin_day(instant: datetime) -> date:
    """The Berlin day of an aware ``instant``."""
    return instant.astimezone(BILLING_TIME_ZONE).date()


def berlin_midnight(day: date) -> datetime:
    """The instant ``day`` begins in Berlin. Midnight exists on every day: the clocks change at 2 and 3 a.m."""
    return datetime(day.year, day.month, day.day, tzinfo=BILLING_TIME_ZONE)
