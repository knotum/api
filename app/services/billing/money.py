"""The one formula of a lesson's price (billing spec, "Pricing, charges and invoices"; decisions G and H).

Money is ``int`` cents (money rule 1). Rule G - minutes in quarter hours, a rate in cents per hour divisible by 4 -
makes every division here exact, so nothing is ever rounded (money rule 3): an input that breaks the rule is refused,
never rounded. No ``float`` and no true division appear in this module (architecture test).
"""

MINUTES_PER_QUARTER_HOUR = 15
QUARTER_HOURS_PER_HOUR = 4

QUARTER_HOUR_DIGITS = ("", ".25", ".5", ".75")
"""What a quantity's quarter hours add after its whole hours: the minimal exact form the sevDesk client sends
(``1``, ``1.5``, ``0.75``; ``f"{hours(minutes):f}"`` in ``app/integrations/sevdesk/invoices.py``). The proposal of
Decide 3 in the golden scenarios' PR (#450); two decimals would read ``(".00", ".25", ".50", ".75")``."""


def amount_cents(minutes: int, cents_per_hour: int) -> int:
    """A position's amount: ``minutes // 15 * (cents_per_hour // 4)``, exact under rule G (decision G)."""
    _require_quarter_hours(minutes)
    if cents_per_hour < 0 or cents_per_hour % QUARTER_HOURS_PER_HOUR:
        raise ValueError(f"{cents_per_hour} cents per hour are no quarter-hour rate (rule G)")
    return minutes // MINUTES_PER_QUARTER_HOUR * (cents_per_hour // QUARTER_HOURS_PER_HOUR)


def quantity(minutes: int) -> str:
    """A position's quantity, ``minutes / 60`` hours, as an exact decimal string (decision H): ``90`` is ``"1.5"``."""
    _require_quarter_hours(minutes)
    return hours_text(minutes // MINUTES_PER_QUARTER_HOUR)


def hours_text(quarter_hours: int) -> str:
    """Quarter hours as hours in an exact decimal string, with its sign: ``6`` is ``"1.5"``, ``-1`` is ``"-0.25"``,
    ``0`` is ``"0"``."""
    hours, quarters = divmod(abs(quarter_hours), QUARTER_HOURS_PER_HOUR)
    return f"{'-' if quarter_hours < 0 else ''}{hours}{QUARTER_HOUR_DIGITS[quarters]}"


def _require_quarter_hours(minutes: int) -> None:
    if minutes <= 0 or minutes % MINUTES_PER_QUARTER_HOUR:
        raise ValueError(f"{minutes} minutes are no positive number of quarter hours (rule G)")
