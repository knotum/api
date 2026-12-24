"""Every German text a family sees on an invoice of the knotum API - and the only place one lives.

Each constant is its named block of the billing spec's "Family-visible texts", verbatim (``test_texts_match_the_spec``);
a change starts in the spec, with the maintainer's approval in the session. A text holds no person's name, no payment
method and no link: the invoice layout prints the GiroCode and the PayPal link (decision K), and sevDesk fills the
contact person and the invoice number when it renders (decision R).
"""

POSITION_DESCRIPTION = "<Wt>, <TT>.<MM>.<JJJJ> → <HH:MM>–<HH:MM>"
"""A lesson's position."""
POSITION_DESCRIPTION_WITH_NAME = "<Vorname> / <Wt>, <TT>.<MM>.<JJJJ> → <HH:MM>–<HH:MM>"
"""A lesson's position on an invoice that holds lessons of several children."""
TOPUP_POSITION_DESCRIPTION = "Vorauszahlung für kommende Unterrichtsstunden"
"""A top-up's position, for one child (M4)."""
TOPUP_POSITION_DESCRIPTION_WITH_NAME = "<Vorname> / Vorauszahlung für kommende Unterrichtsstunden"
"""A top-up's position on a top-up for several children (M4)."""
WEEKDAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")
"""``<Wt>``, Monday first, as ``date.weekday()`` counts."""

DOCUMENT_TITLE = "Rechnung Nr. [%DOKUMENTENNUMMER%]"
"""sevDesk's ``header``."""
TAX_TEXT = "Umsatzsteuer nicht erhoben gemäß §19UStG."
"""sevDesk's ``taxText``: required, though sevDesk prints its own line for tax rule 11."""
HEAD_TEXT = (
    "{Vollanrede},<br>\n"
    "vielen Dank für Ihr Vertrauen. Hier ist die Abrechnung der Nachhilfestunden im oben genannten Zeitraum:"
)
FOOT_TEXT = (
    "Bitte überweisen Sie den Betrag <strong>bis zum {Zahlungsziel}</strong> mit dem Verwendungszweck"
    " {Rechnungsnummer}.<br>\n"
    "Bei Fragen erreichen Sie mich jederzeit per E-Mail oder WhatsApp.<br>\n"
    "Mit freundlichen Grüßen<br>\n"
    "{Kontaktperson}"
)
"""The one foot text, for every invoice (decision K); a top-up's has one more line (``topup_foot_text``)."""
TOPUP_HEAD_TEXT = (
    "{Vollanrede},<br>\n"
    "vielen Dank für Ihr Vertrauen. Hier ist die Rechnung über Ihre Vorauszahlung für die kommenden Nachhilfestunden:"
)
"""A top-up's head text, instead of ``HEAD_TEXT`` (M3)."""
TOPUP_CREDIT_SENTENCE = (
    "Der Rechnungsbetrag wird Ihrem Guthaben gutgeschrieben und mit den kommenden Unterrichtsstunden verrechnet.<br>"
)
"""The line a top-up's foot text has more (M2)."""

_SEVDESK_PLACEHOLDERS = {
    "{Vollanrede}": "[%VOLLEANREDE%]",
    "{Zahlungsziel}": "[%ZAHLUNGSZIEL%]",
    "{Rechnungsnummer}": "[%RECHNUNGSNUMMER%]",
    "{Kontaktperson}": "[%KONTAKTPERSON%]",
}
"""What the spec's ``{...}`` stand for: sevDesk's placeholders, which it resolves when it renders (Q2)."""


def topup_foot_text() -> str:
    """``FOOT_TEXT`` with ``TOPUP_CREDIT_SENTENCE`` immediately before "Bei Fragen ..." (M2)."""
    at = FOOT_TEXT.index("Bei Fragen")
    return f"{FOOT_TEXT[:at]}{TOPUP_CREDIT_SENTENCE}\n{FOOT_TEXT[at:]}"


def for_sevdesk(text: str) -> str:
    """``text`` as sevDesk receives it: each ``{...}`` of the spec replaced by sevDesk's placeholder."""
    for written, placeholder in _SEVDESK_PLACEHOLDERS.items():
        text = text.replace(written, placeholder)
    return text
