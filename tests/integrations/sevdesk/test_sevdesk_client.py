"""The sevDesk client against a synthetic sevDesk: one request per endpoint, exact amounts, whole listings, no leaks."""

import traceback
from collections.abc import Awaitable, Callable
from decimal import Decimal

import httpx
import pytest
from knotum_core.logging.redaction import REDACTED

from app.core.logging import LogFormat, LoggingSettings, LogLevel, configure_logging
from app.integrations.errors import (
    IntegrationError,
    IntegrationRejectedError,
    IntegrationUnavailableError,
    UnexpectedResponseError,
)
from app.integrations.sevdesk import client as sevdesk_client
from app.integrations.sevdesk.client import SevdeskClient
from app.integrations.sevdesk.models import Account, Contact, Invoice, InvoicePosition, Part
from app.integrations.transport import Exchange, Reply
from tests.integrations.sevdesk.fake_sevdesk import (
    ACCOUNT_ID,
    TOKEN,
    TRIAL_COMPANY,
    FakeSevdesk,
    documented,
    objects,
    page,
    recorded,
)

PART = {"id": "31", "objectName": "Part", "name": "Maths", "price": "30", "taxRate": "0.0", "status": "100"}
INVOICE = {
    "id": "501",
    "objectName": "Invoice",
    "invoiceNumber": None,
    "status": "100",
    "contact": {"id": "21", "objectName": "Contact"},
    "invoiceDate": "2026-11-02T00:00:00+01:00",
    "taxRule": {"id": "11", "objectName": "TaxRule"},
    "smallSettlement": "1",
    "sumNet": "45.00",
    "sumGross": "45.10",
    "customerInternalNote": "knotum-api:run-0001",
    "sevClient": {"id": str(ACCOUNT_ID), "objectName": "SevClient"},
}
POSITION = {
    "id": "601",
    "invoice": {"id": "501", "objectName": "Invoice"},
    "part": {"id": "31", "objectName": "Part"},
    "unity": {"id": "12", "objectName": "Unity"},
    "quantity": "1.5",
    "price": "30",
    "taxRate": "0",
    "positionNumber": "0",
    "name": "Maths",
}


# --- one request per endpoint ---

LISTING = {"limit": "100", "offset": "0", "countAll": "true"}
USER = {"id": "11", "objectName": "SevUser", "sevClient": {"id": str(ACCOUNT_ID), "objectName": "SevClient"}}

type Call = Callable[[SevdeskClient], Awaitable[object]]


def _read(name: str, call: Call, path: str, answer: httpx.Response, params: dict[str, str], found: object):
    return pytest.param(call, path, answer, params, found, id=name)


READS = [
    _read(
        "account",
        lambda c: c.account(),
        "/SevClient",
        objects([{"id": str(ACCOUNT_ID), "objectName": "SevClient", "name": TRIAL_COMPANY}]),
        {},
        ACCOUNT_ID,
    ),
    _read(
        "bookkeeping version",
        lambda c: c.bookkeeping_version(),
        "/Tools/bookkeepingSystemVersion",
        objects({"version": "2.0"}),
        {},
        "2.0",
    ),
    _read("users", lambda c: c.users(), "/SevUser", objects([USER]), {}, [11]),
    _read("user", lambda c: c.get_user(11), "/SevUser/11", objects([USER]), {}, 11),
    _read("unit", lambda c: c.get_unity(12), "/Unity/12", objects([{"id": "12", "name": "Std."}]), {}, 12),
    _read("contact", lambda c: c.get_contact(21), "/Contact/21", objects([{"id": "21"}]), {}, 21),
    _read("parts", lambda c: c.parts(), "/Part", page([PART]), LISTING, [31]),
    _read(
        "invoice numbering",
        lambda c: c.invoice_sequence(),
        "/SevSequence/Factory/getByType",
        objects({"id": "5", "format": "RE-[%NUMBER%]", "nextSequence": "1001", "type": "RE"}),
        {"objectType": "Invoice", "type": "RE"},
        5,
    ),
    # A single object, not a list of one: sevDesk answers either way.
    _read("invoice", lambda c: c.get_invoice(501), "/Invoice/501", objects(INVOICE), {}, 501),
    # One page as long as sevDesk allows: `getPositions` answers no `total` (Q18).
    _read(
        "invoice positions",
        lambda c: c.invoice_positions(501),
        "/Invoice/501/getPositions",
        httpx.Response(200, json={"objects": [POSITION], "total": None}),
        {"limit": "1000"},
        [601],
    ),
    # Every status and type, the cancellation included (Q10, `deleted-read-187`).
    _read(
        "a contact's invoices",
        lambda c: c.contact_invoices(21),
        "/Invoice",
        page([INVOICE, {**INVOICE, "id": "502", "invoiceType": "SR", "origin": {"id": "501", "objectName": "x"}}]),
        {"contact[id]": "21", "contact[objectName]": "Contact", **LISTING},
        [501, 502],
    ),
    # A payment term is kept as sent: only a refresh parses it, so an older invoice's never breaks a listing.
    _read(
        "a contact's invoices, a payment term that is no number of days kept",
        lambda c: c.contact_invoices(21),
        "/Invoice",
        page([{**INVOICE, "timeToPay": "-1"}, {**INVOICE, "id": "502", "timeToPay": ""}]),
        {"contact[id]": "21", "contact[objectName]": "Contact", **LISTING},
        [501, 502],
    ),
    # The documented filter; whether sevDesk matches it exactly is open (Q19), so the caller compares the number.
    _read(
        "invoices by number, another number's kept",
        lambda c: c.invoices_by_number("RE-1000"),
        "/Invoice",
        page([{**INVOICE, "invoiceNumber": "RE-1000"}, {**INVOICE, "id": "502", "invoiceNumber": "RE-1001"}]),
        {**documented("invoice-by-number")["request"]["params"], "invoiceNumber": "RE-1000"},
        [501, 502],
    ),
]


def _ids(found: object) -> object:
    if isinstance(found, list):
        return [item.id for item in found]
    return getattr(found, "id", found)


@pytest.mark.parametrize(("call", "path", "answer", "params", "found"), READS)
async def test_each_read_sends_its_request(call: Call, path: str, answer, params, found, settings, fake_sevdesk):
    fake_sevdesk.on("GET", path, answer)

    async with SevdeskClient.connect(settings, transport=fake_sevdesk.transport) as client:
        result = await call(client)

    request = fake_sevdesk.requests[-1]
    assert (request.method, str(request.url.copy_with(query=None))) == ("GET", f"https://my.sevdesk.de/api/v1{path}")
    assert dict(request.url.params) == params
    assert (request.headers["authorization"], request.headers["accept"]) == (TOKEN, "application/json")
    assert request.headers["user-agent"] == "knotum-api"
    assert _ids(result) == found


# --- lenient parsing, strict types, exact amounts ---


def test_string_numbers_and_booleans_parse_into_strict_types():
    part = Part.model_validate(PART)
    contact = Contact.model_validate({"id": "21", "category": {"id": "3", "objectName": "Category"}})
    invoice = Invoice.model_validate(INVOICE)
    position = InvoicePosition.model_validate(POSITION)

    assert (part.id, part.price_cents, part.tax_rate, part.status) == (31, 3000, Decimal(0), 100)
    assert type(part.price_cents) is int
    assert Part.model_validate({**PART, "price": None}).price_cents is None
    assert contact.category is not None and (contact.id, contact.category.id) == (21, 3)
    assert (invoice.id, invoice.status, invoice.contact.id, invoice.small_settlement) == (501, 100, 21, True)
    assert (invoice.sum_net_cents, invoice.sum_gross_cents) == (4500, 4510)
    assert invoice.tax_rule is not None and invoice.tax_rule.id == 11
    assert (position.quantity, position.price_cents, position.position_number) == (Decimal("1.5"), 3000, 0)
    assert Invoice.model_validate({**INVOICE, "smallSettlement": "0"}).small_settlement is False


@pytest.mark.parametrize(
    ("euros", "cents"),
    [
        ("30", 3000),
        ("30.00", 3000),
        ("45.0000", 4500),
        ("29.99", 2999),
        ("0.25", 25),
        ("-1.50", -150),
        (30, 3000),
        (Decimal("30.10"), 3010),
        ("90071992547409.93", 9007199254740993),
        (Decimal("90071992547409.93"), 9007199254740993),
        ("9999999999999999999999999.99", 999999999999999999999999999),
    ],
)
def test_an_amount_parses_into_exact_int_cents(euros: object, cents: int):
    price = Part.model_validate({**PART, "price": euros}).price_cents

    assert price == cents and type(price) is int


def test_an_amount_read_from_a_response_body_stays_exact_above_2_to_the_53():
    body = Reply(200, b'{"id": 31, "name": "Maths", "price": 90071992547409.93}').json()

    assert Part.model_validate(body).price_cents == 9007199254740993 == 2**53 + 1


@pytest.mark.parametrize(
    ("amount", "message"),
    [
        ("30.005", "below a cent"),
        ("0.001", "below a cent"),
        (Decimal("0.001"), "below a cent"),
        ("1e-3", "below a cent"),
        (30.0, "must not pass through float"),
        (0.1 + 0.2, "must not pass through float"),
        (True, "decimal string or a number"),
        ([30], "decimal string or a number"),
        ("thirty", "exact decimal number"),
        ("sNaN", "exact decimal number"),
        ("1" * 40 + ".01", "exact decimal number"),
        ("NaN", "exact decimal number"),
        ("Infinity", "exact decimal number"),
    ],
)
def test_a_sub_cent_float_or_inexact_amount_is_refused(amount: object, message: str):
    with pytest.raises(ValueError, match=message):
        Part.model_validate({**PART, "price": amount})


WRONG_TYPES = {
    "a part without a name": (Part, PART, {"name": None}),
    "an invoice without a contact": (Invoice, INVOICE, {"contact": None}),
    "an invoice with a word as its status": (Invoice, INVOICE, {"status": "draft"}),
}


@pytest.mark.parametrize(("model", "valid", "bad"), WRONG_TYPES.values(), ids=WRONG_TYPES.keys())
def test_a_wrong_type_is_rejected(model: type[Part | Invoice], valid: dict[str, object], bad: dict[str, object]):
    with pytest.raises(ValueError):
        model.model_validate({**valid, **bad})


# --- reads: refused rather than guessed ---


async def test_an_unknown_id_reads_as_none(settings, fake_sevdesk: FakeSevdesk):
    fake_sevdesk.on("GET", "/Contact/22", objects([]))

    async with SevdeskClient.connect(settings, transport=fake_sevdesk.transport) as client:
        assert await client.get_contact(21) is None  # the fake answers 404
        assert await client.get_contact(22) is None


async def test_a_contact_listing_that_holds_another_contacts_invoice_is_refused(settings, fake_sevdesk: FakeSevdesk):
    """A reconcile's candidates are the frozen contact's alone: another contact's invoice is refused, not matched."""
    fake_sevdesk.on("GET", "/Invoice", page([{**INVOICE, "contact": {"id": "22", "objectName": "Contact"}}]))

    async with SevdeskClient.connect(settings, transport=fake_sevdesk.transport) as client:
        with pytest.raises(UnexpectedResponseError, match="an invoice of another contact"):
            await client.contact_invoices(21)


WRONG_OBJECTS = {
    "another object": objects([{"id": "22", "objectName": "Contact"}]),
    "two objects": objects([{"id": "21", "objectName": "Contact"}, {"id": "22", "objectName": "Contact"}]),
    "the object twice": objects([{"id": "21", "objectName": "Contact"}, {"id": "21", "objectName": "Contact"}]),
}


@pytest.mark.parametrize("answer", WRONG_OBJECTS.values(), ids=WRONG_OBJECTS.keys())
async def test_a_read_by_id_that_answers_another_or_several_objects_is_refused(answer, settings, fake_sevdesk):
    fake_sevdesk.on("GET", "/Contact/21", answer)

    async with SevdeskClient.connect(settings, transport=fake_sevdesk.transport) as client:
        with pytest.raises(UnexpectedResponseError, match=r"GET /Contact/\{id\}: the answer is not the object"):
            await client.get_contact(21)


async def test_an_unexpected_read_names_fields_but_no_values(settings, fake_sevdesk: FakeSevdesk):
    fake_sevdesk.on("GET", "/Part", page([{**PART, "status": "Synthetic Person"}]))

    async with SevdeskClient.connect(settings, transport=fake_sevdesk.transport) as client:
        with pytest.raises(UnexpectedResponseError, match=r"\['status'\]") as raised:
            await client.parts()

    assert "Synthetic Person" not in str(raised.value)


FAILED_READS = {
    "a 500 on a listing": (
        "/Part",
        httpx.Response(500, json={"error": {"message": "Synthetic failure"}}),
        IntegrationUnavailableError,
        (500, "Synthetic failure"),
    ),
    "a 401 on a read by id, no unknown id": (
        "/Contact/21",
        httpx.Response(401, json={"error": {"message": "Authentication required"}}),
        IntegrationRejectedError,
        (401, "Authentication required"),
    ),
    # S21: a wrong token answers its message without the `error` wrapper.
    "a 401 as recorded, its message bare": (
        "/Contact/21",
        httpx.Response(401, json=recorded("error-bodies-143")["response"]["body"]),
        IntegrationRejectedError,
        (401, "Authentication required"),
    ),
}


@pytest.mark.parametrize(("path", "answer", "error", "expected"), FAILED_READS.values(), ids=FAILED_READS.keys())
async def test_a_failed_read_keeps_its_status_and_the_remote_message(
    path: str, answer, error: type[IntegrationError], expected, settings, fake_sevdesk: FakeSevdesk
):
    fake_sevdesk.on("GET", path, answer)

    async with SevdeskClient.connect(settings, transport=fake_sevdesk.transport) as client:
        with pytest.raises(error) as raised:
            await (client.parts() if path == "/Part" else client.get_contact(21))

    assert (raised.value.status, raised.value.remote_message) == expected


@pytest.mark.parametrize("path", ["/Part", "/Contact/21"])
async def test_a_body_nested_too_deep_to_parse_is_unexpected(path: str, settings, fake_sevdesk: FakeSevdesk, too_deep):
    fake_sevdesk.on("GET", path, httpx.Response(200, content=too_deep, headers={"content-type": "application/json"}))

    async with SevdeskClient.connect(settings, transport=fake_sevdesk.transport) as client:
        with pytest.raises(UnexpectedResponseError, match="the response is not JSON"):
            await (client.parts() if path == "/Part" else client.get_contact(21))


def _part(part_id: int) -> dict[str, object]:
    return {"id": str(part_id), "objectName": "Part", "name": f"Part {part_id}"}


def _endless(request: httpx.Request) -> httpx.Response:
    offset = int(request.url.params["offset"])
    return page([_part(offset + 1), _part(offset + 2)], total=99)


def _shrinking(request: httpx.Request) -> httpx.Response:
    """A full page of a listing of three, then an empty one that counts two: the two listed match the last total."""
    if request.url.params["offset"] == "0":
        return page([_part(1), _part(2)], total=3)
    return page([], total=2)


BROKEN_LISTINGS = {
    "a page longer than the limit": (page([_part(1), _part(2), _part(3)], total=3), "a page longer than 2"),
    "an id twice in a page": (page([_part(1), _part(1)], total=4), "an object appears twice"),
    "an id again on the next page": (page([_part(1), _part(2)], total=4), "an object appears twice"),
    "fewer objects than the total": (page([_part(1)], total=2), "1 objects listed of 2"),
    "more objects than the total": (page([_part(1), _part(2)], total=1), "2 objects listed of 1"),
    "no total": (objects([_part(1)]), "GET /Part: listing without countAll total"),
    "a negative total": (page([], total=-1), r"unexpected response at \['total'\]"),
    "a total that shrinks after a full page": (_shrinking, "the total changed between pages"),
    "pages without end": (_endless, "more than 3 pages"),
}


@pytest.mark.parametrize(("answer", "message"), BROKEN_LISTINGS.values(), ids=BROKEN_LISTINGS.keys())
async def test_an_incomplete_or_inconsistent_listing_is_refused(
    answer, message: str, settings, fake_sevdesk, monkeypatch
):
    monkeypatch.setattr(sevdesk_client, "PAGE_LIMIT", 2)
    monkeypatch.setattr(sevdesk_client, "MAX_PAGES", 3)
    fake_sevdesk.on("GET", "/Part", answer)

    async with SevdeskClient.connect(settings, transport=fake_sevdesk.transport) as client:
        with pytest.raises(UnexpectedResponseError, match=message):
            await client.parts()

    assert len(fake_sevdesk.sent()) <= 1 + 3


@pytest.mark.parametrize(
    ("positions", "message"),
    [
        ([{**POSITION, "id": str(601 + number)} for number in range(3)], "as many positions as the limit"),
        ([POSITION, POSITION], "an object appears twice"),
        ([{**POSITION, "invoice": {"id": "502", "objectName": "Invoice"}}], "a position of another invoice"),
    ],
    ids=["as long as the limit", "a position twice", "another invoice's"],
)
async def test_a_positions_listing_that_may_be_cut_or_is_not_the_invoices_is_refused(
    positions: list[dict[str, object]], message: str, settings, fake_sevdesk: FakeSevdesk, monkeypatch
):
    """Q18: `getPositions` reports no `total`, so a page as long as the limit may be cut and is never read as whole."""
    monkeypatch.setattr(sevdesk_client, "POSITIONS_LIMIT", 3)
    fake_sevdesk.on("GET", "/Invoice/501/getPositions", objects(positions))

    async with SevdeskClient.connect(settings, transport=fake_sevdesk.transport) as client:
        with pytest.raises(UnexpectedResponseError, match=message):
            await client.invoice_positions(501)


async def test_a_listing_stops_once_its_total_is_read(settings, fake_sevdesk: FakeSevdesk, monkeypatch):
    monkeypatch.setattr(sevdesk_client, "PAGE_LIMIT", 2)
    pages = {"0": [_part(1), _part(2)], "2": [_part(3), _part(4)]}
    fake_sevdesk.on("GET", "/Part", lambda request: page(pages[request.url.params["offset"]], total=4))

    async with SevdeskClient.connect(settings, transport=fake_sevdesk.transport) as client:
        parts = await client.parts()

    assert [part.id for part in parts] == [1, 2, 3, 4]
    assert fake_sevdesk.sent() == ["GET /SevClient", "GET /Part", "GET /Part"]
    params = [dict(request.url.params) for request in fake_sevdesk.requests[1:]]
    assert params == [
        {"limit": "2", "offset": "0", "countAll": "true"},
        {"limit": "2", "offset": "2", "countAll": "true"},
    ]


# --- the token, ids and names stay inside ---


def test_an_account_hides_its_company_name_in_its_repr():
    account = Account.model_validate({"id": "4711", "objectName": "SevClient", "name": "Example Company TRIAL"})

    assert "Example" not in repr(account) and "Example" not in str(account)


async def test_an_observer_sees_the_token_redacted(settings, fake_sevdesk: FakeSevdesk):
    exchanges: list[Exchange] = []

    async with SevdeskClient.connect(settings, observer=exchanges.append, transport=fake_sevdesk.transport):
        pass

    assert [exchange.request_headers["authorization"] for exchange in exchanges] == [REDACTED]
    assert exchanges[0].request_headers["accept"] == "application/json"


@pytest.fixture
def restore_logging():
    yield
    configure_logging(LoggingSettings())


async def test_the_token_appears_in_no_repr_log_or_error(
    settings, fake_sevdesk: FakeSevdesk, restore_logging, capsys, caplog
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    fake_sevdesk.on("GET", "/Contact/21", httpx.Response(500, json={"error": {"message": "x"}}))
    fake_sevdesk.on("GET", "/Part", httpx.LocalProtocolError(f"Illegal header value b'{TOKEN} '"))
    errors: list[Exception] = []

    async with SevdeskClient.connect(settings, transport=fake_sevdesk.transport) as client:
        for call in (client.get_contact(21), client.parts()):
            try:
                await call
            except IntegrationUnavailableError as exc:
                errors.append(exc)
        texts = [repr(client), repr(settings), str(settings)]

    output = capsys.readouterr().out
    assert len(errors) == 2 and output.count("integration_request") == 3
    tracebacks = ["".join(traceback.format_exception(error)) for error in errors]
    for text in (*texts, output, caplog.text, *tracebacks, *map(repr, errors)):
        assert TOKEN not in text


async def test_no_id_appears_in_a_log_line_or_an_error_message(
    settings, fake_sevdesk: FakeSevdesk, restore_logging, capsys, caplog
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    # Longer than any run of digits in the output (a timestamp's fraction has six), so a match is a leak, not chance.
    contact = 73915864
    fake_sevdesk.on("GET", f"/Contact/{contact}", httpx.Response(500, json={"error": {"message": "x"}}))
    fake_sevdesk.on("GET", f"/SevUser/{contact}", objects([{"id": "1", "objectName": "SevUser"}]))
    fake_sevdesk.on("GET", f"/Unity/{contact}", objects([{"id": str(contact), "objectName": "Unity", "name": None}]))
    fake_sevdesk.on("GET", f"/Invoice/{contact}", httpx.Response(401, json={}))
    fake_sevdesk.on("GET", f"/Invoice/{contact}/getPositions", page([]))
    errors: list[Exception] = []

    async with SevdeskClient.connect(settings, transport=fake_sevdesk.transport) as client:
        for call in (
            client.get_contact(contact),
            client.get_user(contact),
            client.get_unity(contact),
            client.get_invoice(contact),
            client.invoice_positions(contact),
        ):
            try:
                await call
            except IntegrationError as exc:
                errors.append(exc)

    output = capsys.readouterr().out
    assert [type(error) for error in errors] == [
        IntegrationUnavailableError,
        UnexpectedResponseError,
        UnexpectedResponseError,
        IntegrationRejectedError,
    ]
    assert output.count("integration_request") == 6 and "/api/v1/Contact/{id}" in output
    tracebacks = ["".join(traceback.format_exception(error)) for error in errors]
    for text in (output, caplog.text, *tracebacks, *map(repr, errors)):
        assert str(contact) not in text
