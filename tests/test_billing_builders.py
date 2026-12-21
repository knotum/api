"""The invoice's texts are the spec's and the builders plan only what an invoice may hold (BIL-46); an amount is what
sevDesk computes from the wire (BIL-16) and nothing is rounded (BIL-2)."""

import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from app.integrations.sevdesk.invoices import euros, hours
from app.services.billing import texts
from app.services.billing.berlin import BILLING_TIME_ZONE
from app.services.billing.builder import BillableLesson, Part, build_invoice
from app.services.billing.money import amount_cents, quantity

SPEC = Path(__file__).resolve().parents[1] / "docs/specs/billing.md"


def test_texts_match_the_spec():
    """Each constant of ``texts.py`` is its named block of "Family-visible texts" verbatim, the weekdays its ``<Wt>``
    line; one foot text, no link and no payment method (decision K)."""
    section = SPEC.read_text().split("\n## Family-visible texts\n")[1].split("\n## ")[0]
    paragraphs = section.split("\n\n")
    blocks = {
        name[1]: block.split("\n", 1)[1].removesuffix("\n```")
        for before, block in zip(paragraphs, paragraphs[1:], strict=False)
        if block.startswith("```") and (name := re.search(r"`([A-Z][A-Z_]+)`", before))
    }
    (weekdays,) = re.findall(r"^- `<Wt>`: (.*)$", section, re.MULTILINE)
    constants = {name: value for name, value in vars(texts).items() if name.isupper() and isinstance(value, str)}

    assert constants == {name: blocks.get(name) for name in constants}
    assert texts.WEEKDAYS == tuple(re.findall(r"`(\w\w)`", weekdays))
    assert [name for name in constants if "FOOT" in name] == ["FOOT_TEXT"]
    assert [
        name
        for name, value in constants.items()
        if re.search(r"https?:|href|www\.|paypal|giro|iban|transfer|payment|link", f"{name} {value}", re.IGNORECASE)
    ] == []


def test_an_amount_is_its_quantity_times_its_price_to_the_cent():
    """For every duration from 15 to 600 minutes and every rate divisible by 4 up to 200 EUR an hour, the amount
    equals quantity times price as sevDesk receives them - the client's ``hours`` and ``euros`` - and the builders'
    quantity is the one the client sends."""
    durations, rates = range(15, 601, 15), range(0, 20_001, 4)

    assert [minutes for minutes in durations if quantity(minutes) != f"{hours(minutes):f}"] == []
    assert [
        (minutes, cents_per_hour)
        for minutes in durations
        for cents_per_hour in rates
        if hours(minutes) * Decimal(euros(cents_per_hour)) * 100 != amount_cents(minutes, cents_per_hour)
    ] == []


@pytest.mark.parametrize(
    "refused",
    [lambda: amount_cents(50, 3000), lambda: amount_cents(60, 3002), lambda: quantity(50), lambda: quantity(0)],
    ids=["50-minutes", "rate-3002", "quantity-50-minutes", "quantity-0-minutes"],
)
def test_an_amount_off_rule_g_is_refused_never_rounded(refused: Callable[[], object]):
    """BIL-2, money rule 3: off the quarter hour the formula would floor, so it refuses."""
    with pytest.raises(ValueError):
        refused()


START = datetime(2026, 10, 25, 0, 30, tzinfo=UTC)
"""02:30 CEST, the hour before Berlin's clocks go back."""


@pytest.mark.parametrize(
    "build",
    [
        lambda: _build(_lesson(START), as_of=START + timedelta(minutes=59)),
        lambda: _build(_lesson(START), parts={}),
        lambda: _lesson(START.astimezone(BILLING_TIME_ZONE)),
    ],
    ids=["not-ended", "subject-without-part", "start-not-in-utc"],
)
def test_the_builder_refuses_a_lesson_it_cannot_bill(build: Callable[[], object]):
    """Decision L and PD4, behind the preview's blockers; a start in Berlin time would end on the wall clock, an hour
    off across a clock change (money rule 9)."""
    with pytest.raises(ValueError):
        build()


def test_lessons_of_two_children_at_one_start_stand_in_the_order_of_the_first_names():
    """Decided 2026-12-21 (billing spec, "Position"); no golden scenario has equal starts. The ids sort otherwise."""
    c, b = uuid.UUID(int=1), uuid.UUID(int=2)
    plan = build_invoice(
        [BillableLesson(uuid.uuid4(), student, "Mathe", START, 60) for student in (c, b)],
        rates=[],
        default_cents_per_hour=3000,
        first_names={c: "Student C", b: "Student B"},
        parts={"Mathe": Part(31, "Mathe-Online")},
        as_of=START + timedelta(hours=2),
    )

    assert [position.student_id for position in plan.positions] == [b, c]


def _lesson(starts_at: datetime) -> BillableLesson:
    return BillableLesson(uuid.uuid4(), uuid.uuid4(), "Mathe", starts_at, 60)


def _build(lesson: BillableLesson, *, as_of: datetime = START + timedelta(hours=2), parts: dict | None = None):
    return build_invoice(
        [lesson],
        rates=[],
        default_cents_per_hour=3000,
        first_names={},
        parts={"Mathe": Part(31, "Mathe-Online")} if parts is None else parts,
        as_of=as_of,
    )
