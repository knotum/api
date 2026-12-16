"""The invoice's texts are the spec's (BIL-46), and an amount is what sevDesk computes from the wire (BIL-16)."""

import re
from decimal import Decimal
from pathlib import Path

from app.integrations.sevdesk.invoices import euros, hours
from app.services.billing import texts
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
    equals quantity times price as sevDesk receives them - the quantity the client sends, the price ``euros``."""
    durations, rates = range(15, 601, 15), range(0, 20_001, 4)

    assert [minutes for minutes in durations if quantity(minutes) != f"{hours(minutes):f}"] == []
    assert [
        (minutes, cents_per_hour)
        for minutes in durations
        for cents_per_hour in rates
        if Decimal(quantity(minutes)) * Decimal(euros(cents_per_hour)) * 100 != amount_cents(minutes, cents_per_hour)
    ] == []
