"""The Berlin calendar the builders bill by: lessons are stored in UTC and billed in ``Europe/Berlin``, daylight saving
included (money rule 9).

Pure, for the pure builders: ``lessons.py`` keeps its own ``BILLING_TIME_ZONE`` for the lesson services until SF5-4,
which joins both and keeps this module as the one home.
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

BILLING_TIME_ZONE = ZoneInfo("Europe/Berlin")


def berlin_day(instant: datetime) -> date:
    """The Berlin day of an aware ``instant``."""
    return instant.astimezone(BILLING_TIME_ZONE).date()
