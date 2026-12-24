"""The invoice list for the screens on Postgres (billing spec, "The invoice list", SF6-4; BIL-32): the views by display
state and flag, the summary's counts and open sum, the newest-first order, a page at a fixed number of statements, and
the detail's positions and history; a top-up's `sevdesk_amount_differs` in `attention`, its payment badge and its
14-day flag (SFP-2b). The invoices are written directly, in every state the views tell apart; every name is synthetic.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import (
    Invoice,
    InvoiceKind,
    InvoiceState,
    LessonCharge,
    LessonStatus,
    PrepaidAccount,
    PrepaidEntry,
    PrepaidEntryKind,
    RateSource,
)
from app.services.billing import lessons
from app.services.billing.berlin import berlin_day
from app.services.billing.invoices import InvoiceView, invoice_summary, list_invoices
from app.services.billing.statement import prepaid_statement
from app.services.crm import persons
from tests.db.billing.charge_support import CHARGING

pytestmark = pytest.mark.db

NOW = datetime(2026, 12, 17, 12, tzinfo=UTC)
TODAY = date(2026, 12, 17)


def _issued(status: int, gross: int, paid: int, due: date, **fields: Any) -> dict[str, Any]:
    return {
        "state": InvoiceState.ISSUED,
        "sevdesk_status": status,
        "sevdesk_gross_cents": gross,
        "sevdesk_paid_cents": paid,
        "due_on": due,
        **fields,
    }


def _topup(*credits: tuple[int, bool], **fields: Any) -> dict[str, Any]:
    """A top-up with its credit entries: each an amount and whether it was voided."""
    return {"kind": InvoiceKind.TOPUP, "credits": credits, **fields}


PAID_TOPUP = _issued(1000, 6000, 6000, TODAY - timedelta(days=30))
CASES: dict[str, dict[str, Any]] = {
    "pending": {"state": InvoiceState.PENDING},
    "unknown": {"state": InvoiceState.UNKNOWN},
    "failed with drift": {"state": InvoiceState.FAILED, "drift": True},
    "draft": {"state": InvoiceState.CREATED},
    "draft with drift": {"state": InvoiceState.CREATED, "drift": True},
    "draft missing in sevDesk": {"state": InvoiceState.CREATED, "sevdesk_missing": True},
    "open on its due day": _issued(200, 6000, 0, TODAY),
    "partly paid": _issued(750, 6000, 2000, TODAY + timedelta(days=7)),
    "overdue": _issued(200, 3000, 0, TODAY - timedelta(days=1)),
    "overdue and partly paid": _issued(750, 6000, 1000, TODAY - timedelta(days=1)),
    "issued, not read yet": {"state": InvoiceState.ISSUED, "sevdesk_status": 200},
    "all of it paid, status 750": _issued(750, 3000, 3000, TODAY - timedelta(days=1)),
    "overpaid": _issued(200, 3000, 5000, TODAY + timedelta(days=7)),
    "overpaid, status 750, past its due day": _issued(750, 3000, 3001, TODAY - timedelta(days=1)),
    "overpaid, status 1000": _issued(1000, 3000, 5000, TODAY - timedelta(days=30)),
    "issued, back to status 100": _issued(100, 3000, 0, TODAY - timedelta(days=30)),
    "issued, status 50": _issued(50, 3000, 0, TODAY - timedelta(days=30)),
    "paid": _issued(1000, 3000, 3000, TODAY - timedelta(days=30)),
    "paid with drift": _issued(1000, 3000, 3000, TODAY - timedelta(days=30), drift=True),
    "needs check": _issued(1000, 3000, 0, TODAY - timedelta(days=30)),
    "open and missing in sevDesk": _issued(200, 3000, 0, TODAY, sevdesk_missing=True),
    "cancelled with drift": {"state": InvoiceState.CANCELLED, "drift": True},
    "discarded with drift": {"state": InvoiceState.DISCARDED, "drift": True},
    "discarded and missing in sevDesk": {"state": InvoiceState.DISCARDED, "sevdesk_missing": True},
    "top-up credited as read": _topup((6000, False), **PAID_TOPUP),
    "top-up whose sum differs": _topup((5000, False), **PAID_TOPUP),
    "top-up accepted": _topup((5000, True), (6000, False), **PAID_TOPUP),
    "top-up without its credit": _topup(**PAID_TOPUP),
    "top-up draft with drift": _topup(state=InvoiceState.CREATED, drift=True),
}
TOPUPS_PAID = {"top-up credited as read", "top-up whose sum differs", "top-up accepted", "top-up without its credit"}
VIEWS = {
    InvoiceView.ALL: set(CASES),
    InvoiceView.DRAFT: {"draft", "draft with drift", "draft missing in sevDesk", "top-up draft with drift"},
    InvoiceView.OPEN: {
        "open on its due day",
        "partly paid",
        "overdue",
        "overdue and partly paid",
        "issued, not read yet",
        "all of it paid, status 750",
        "open and missing in sevDesk",
    },
    InvoiceView.OVERDUE: {"overdue", "overdue and partly paid"},
    InvoiceView.PAID: {"paid", "paid with drift", "overpaid, status 1000", *TOPUPS_PAID},
    InvoiceView.CANCELLED: {"cancelled with drift", "discarded with drift", "discarded and missing in sevDesk"},
    InvoiceView.ATTENTION: {
        "pending",
        "unknown",
        "draft with drift",
        "draft missing in sevDesk",
        "paid with drift",
        "needs check",
        "overpaid",
        "overpaid, status 750, past its due day",
        "issued, back to status 100",
        "issued, status 50",
        "open and missing in sevDesk",
        "top-up whose sum differs",
        "top-up without its credit",
        "top-up draft with drift",
    },
}


async def _payer(session: AsyncSession, firstname: str = "Paula", lastname: str = "Payer") -> uuid.UUID:
    return (await persons.create_person(session, firstname=firstname, lastname=lastname)).id


async def _invoice(session: AsyncSession, payer: uuid.UUID, **fields: Any) -> Invoice:
    invoice = Invoice(**{
        "id": uuid.uuid4(),
        "payer_party_id": payer,
        "state": InvoiceState.CREATED,
        "sevdesk_contact_id": "1",
        "invoice_date": date(2026, 12, 1),
        "delivery_from": date(2026, 11, 3),
        "head_text": "Synthetic head",
        "foot_text": "Synthetic foot",
        "total_cents": 6000,
        "principal_type": "application",
        "principal_id": "operator",
        **fields,
    })
    session.add(invoice)
    await session.flush()
    return invoice


async def _account(session: AsyncSession, payer: uuid.UUID) -> uuid.UUID:
    account = PrepaidAccount(payer_party_id=payer, opened_on=date(2026, 1, 1))
    session.add(account)
    await session.flush()
    return account.id


async def _credited(session: AsyncSession, account: uuid.UUID, payer: uuid.UUID, **fields: Any) -> Invoice:
    """The invoice of the fields; a top-up on the account, with its credit entries - dated ``credited_on``, sevDesk's
    invoice date, else the draft's."""
    credits = fields.pop("credits", ())
    credited_on = fields.pop("credited_on", None)
    if fields.get("kind") is InvoiceKind.TOPUP:
        fields["prepaid_account_id"] = account
    invoice = await _invoice(session, payer, **fields)
    session.add_all(
        PrepaidEntry(
            prepaid_account_id=account,
            kind=PrepaidEntryKind.TOPUP,
            amount_cents=amount,
            effective_on=credited_on or invoice.invoice_date,
            invoice_id=invoice.id,
            voided_at=NOW if voided else None,
            principal_type="application",
            principal_id="operator",
        )
        for amount, voided in credits
    )
    await session.flush()
    return invoice


@pytest.fixture
async def invoices(session: AsyncSession) -> dict[uuid.UUID, str]:
    """One invoice per case, by id."""
    payer = await _payer(session)
    account = await _account(session, payer)
    return {(await _credited(session, account, payer, **fields)).id: name for name, fields in CASES.items()}


@pytest.mark.parametrize("view", list(InvoiceView))
async def test_each_view_holds_exactly_its_display_states_and_flags_and_the_summary_counts_its_total(
    session: AsyncSession, invoices: dict[uuid.UUID, str], view: InvoiceView
):
    """`attention` holds no final invoice - `failed`, `cancelled`, `discarded` - whatever its flags, and a `created` or
    `issued` one with `drift` or `sevdesk_missing`; an issued top-up whose credit is not sevDesk's sum, or that has
    none, but no accepted one (SFP-2b)."""
    reads, total = await list_invoices(session, limit=50, offset=0, now=NOW, view=view)
    summary = await invoice_summary(session, now=NOW)

    assert {invoices[read.invoice.id] for read in reads} == VIEWS[view]
    assert summary.counts[view] == total == len(VIEWS[view])


async def test_the_open_sum_is_the_open_views_open_amounts_with_a_part_payment_counted_by_its_rest(
    session: AsyncSession, invoices: dict[uuid.UUID, str]
):
    """An overpaid invoice lowers nothing, and one paid in full or not read yet adds nothing."""
    reads, _ = await list_invoices(session, limit=50, offset=0, now=NOW, view=InvoiceView.OPEN)

    summary = await invoice_summary(session, now=NOW)

    assert summary.open_cents == sum(read.open_cents or 0 for read in reads) == 6000 + 4000 + 3000 + 5000 + 3000


async def test_a_page_is_newest_first_with_a_stable_tie_break_and_costs_a_fixed_number_of_statements(
    session: AsyncSession, statements: list[str]
):
    """Of one day, the invoice stored last comes first though its id is the smallest; the others share one
    `created_at` and are stored in ascending id order, so only the id orders them. `q` finds the payer by the CRM's
    rule, or the number by every word; `payer_id` keeps one payer's invoices."""
    payer, other = await _payer(session), await _payer(session, "Otto", "Other")
    ids = sorted(uuid.uuid4() for _ in range(8))
    for n, invoice_id in enumerate(ids):
        created = datetime(2026, 12, 9, 11 if n < 2 else 10, tzinfo=UTC)
        await _invoice(session, payer, id=invoice_id, invoice_date=date(2026, 12, 1 + n % 2), created_at=created)
    await _invoice(session, other, invoice_date=date(2026, 12, 9), sevdesk_number="RE-1042")
    newest_first = [ids[1], *reversed(ids[3::2]), ids[0], *reversed(ids[2::2])]
    session.expunge_all()

    pages: dict[int, list[uuid.UUID]] = {}
    counts = set()
    for limit in (1, 4, 8):
        pages[limit] = []
        for offset in range(0, 8, limit):
            statements.clear()
            reads, _ = await list_invoices(session, limit=limit, offset=offset, now=NOW, q="paula PAYER")
            counts.add(len([statement for statement in statements if statement.startswith("SELECT")]))
            pages[limit] += [read.invoice.id for read in reads]
            session.expunge_all()
    searches: list[dict[str, Any]] = [{"q": "1042"}, {"q": "1042 9999"}, {"payer_id": other}]
    found = [
        [read.payer_name for read in (await list_invoices(session, limit=50, offset=0, now=NOW, **filters))[0]]
        for filters in searches
    ]

    assert pages == {1: newest_first, 4: newest_first, 8: newest_first}
    assert len(counts) == 1, counts
    assert found == [["Otto Other"], [], ["Otto Other"]]


SENT = datetime(2026, 12, 2, 9, tzinfo=UTC)
VOIDED = datetime(2026, 12, 10, 13, tzinfo=UTC)
DUE = berlin_day(datetime.now(UTC)) - timedelta(days=1)


@pytest.mark.parametrize(
    ("fields", "history"),
    [
        ({"state": InvoiceState.CREATED}, []),
        (
            _issued(750, 6000, 2000, DUE, sevdesk_sent_at=SENT),
            [("sent", SENT, None, None), ("partly_paid", None, None, 2000), ("overdue", None, DUE, None)],
        ),
        (
            _issued(1000, 6000, 6000, DUE, sevdesk_sent_at=SENT, sevdesk_pay_date=date(2026, 12, 12)),
            [("sent", SENT, None, None), ("paid", None, date(2026, 12, 12), 6000)],
        ),
        ({"state": InvoiceState.CANCELLED}, [("cancelled", VOIDED, None, None)]),
    ],
    ids=["a draft", "sent, partly paid and overdue", "paid", "cancelled"],
)
async def test_the_detail_names_each_positions_student_counts_voided_charges_and_holds_only_stored_columns_history(
    client: AsyncClient,
    session: AsyncSession,
    student: uuid.UUID,
    fields: dict[str, Any],
    history: list[tuple[str, datetime | None, date | None, int | None]],
):
    """A cancelled invoice's charges are voided and still counted; its history's time is theirs."""
    invoice = await _invoice(session, await _payer(session), **fields)
    voided = VOIDED if invoice.state is InvoiceState.CANCELLED else None
    for days in (9, 2):
        lesson = await lessons.create_lesson(
            session,
            student_id=student,
            subject="Mathe",
            starts_at=NOW - timedelta(days=days),
            minutes=60,
            status=LessonStatus.HELD,
            charging=CHARGING,
        )
        session.add(
            LessonCharge(
                lesson_id=lesson.id,
                invoice_id=invoice.id,
                student_party_id=student,
                minutes=60,
                rate_cents_per_hour=3000,
                rate_source=RateSource.DEFAULT,
                amount_cents=3000,
                description="Synthetic position",
                part_name="Mathe-Online",
                principal_type="application",
                principal_id="operator",
                voided_at=voided,
                void_reason=None if voided is None else "cancelled",
            )
        )
    await session.flush()

    body = (await client.get(f"/invoices/{invoice.id}")).json()

    assert (body["payer_name"], body["lesson_count"]) == ("Paula Payer", 2)
    assert [(p["student_name"], p["subject"], p["voided_at"] is not None) for p in body["positions"]] == [
        ("Student B", "Mathe", voided is not None)
    ] * 2
    assert [
        (
            entry["event"],
            entry["at"] and datetime.fromisoformat(entry["at"]),
            entry["on"] and date.fromisoformat(entry["on"]),
            entry["paid_cents"],
        )
        for entry in body["history"]
    ] == [("created", datetime.fromisoformat(body["created_at"]), None, None), *history]


@pytest.mark.parametrize(
    ("fields", "badge", "flagged", "credited_on"),
    [
        (
            _issued(200, 6000, 0, TODAY + timedelta(days=1), invoice_date=TODAY - timedelta(days=14)),
            "open",
            False,
            None,
        ),
        (
            _issued(200, 6000, 0, TODAY - timedelta(days=1), invoice_date=TODAY - timedelta(days=15)),
            "overdue",
            True,
            None,
        ),
        (
            _issued(750, 6000, 2000, TODAY + timedelta(days=1), invoice_date=TODAY - timedelta(days=20)),
            "partly_paid",
            True,
            None,
        ),
        (
            _issued(1000, 6000, 6000, TODAY - timedelta(days=16), invoice_date=TODAY - timedelta(days=30)),
            "paid",
            False,
            None,
        ),
        (
            _issued(200, 6000, 0, TODAY + timedelta(days=1), invoice_date=TODAY - timedelta(days=20)),
            "open",
            False,
            TODAY - timedelta(days=10),
        ),
    ],
    ids=["owed for 14 days", "owed for 15 days", "partly paid for 20 days", "paid", "issued later in sevDesk"],
)
async def test_a_topup_shows_its_payment_badge_and_is_flagged_when_owed_more_than_14_days(
    session: AsyncSession, fields: dict[str, Any], badge: str, flagged: bool, credited_on: date | None
):
    """Credit accounts: status 750 and 1000 show as a badge on the statement's top-up; a top-up still owed more than 14
    days after its invoice date - sevDesk's, the day its credit counts from - is flagged on the invoice and on the
    statement alike."""
    payer = await _payer(session)
    account = await _account(session, payer)
    invoice = await _credited(session, account, payer, credited_on=credited_on, **_topup((6000, False), **fields))

    [read], _ = await list_invoices(session, limit=50, offset=0, now=NOW, payer_id=payer)
    statement = await prepaid_statement(session, account, now=NOW)

    assert (read.invoice.id, read.display_state, read.unpaid_over_14_days) == (invoice.id, badge, flagged)
    topup = statement.sections[0].topup
    assert topup is not None
    assert (topup.invoice_display_state, topup.unpaid_over_14_days) == (badge, flagged)
