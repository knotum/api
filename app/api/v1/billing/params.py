"""Path and query vocabulary of the billing routes; endpoint signatures use these aliases only."""

import uuid
from datetime import date
from typing import Annotated

from fastapi import Depends, Path, Query
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.api.v1.common import PageParams
from app.api.v1.common.pagination import MAX_PAGE_LIMIT, MAX_SEARCH_LENGTH
from app.core.auth import Principal, Scope, require_scopes
from app.core.config import BillingSettings, get_settings
from app.core.db import Database
from app.core.db.dependencies import get_database
from app.core.db.models import InvoiceKind, LessonStatus
from app.services.billing.blocks import BlockState
from app.services.billing.calendar import CalendarReader, graph_calendar
from app.services.billing.invoices import InvoiceView
from app.services.billing.payment_requests import INVOICE_NUMBER_PATTERN
from app.services.billing.prepaid import Charging
from app.services.billing.sevdesk import SevdeskConnect, sevdesk_account_id, sevdesk_connect
from app.services.crm.inputs import require_storable_text

LessonId = Annotated[
    uuid.UUID,
    Path(description="ID of the lesson.", examples=["5c1e7a2b-3d4f-4a6b-8c9d-0e1f2a3b4c5d"]),
]

StudentId = Annotated[
    uuid.UUID,
    Path(description="ID of the student's party.", examples=["7d9f4f3e-1c2b-4a5d-9e8f-0a1b2c3d4e5f"]),
]

PartyId = Annotated[
    uuid.UUID,
    Path(description="ID of the party: a person or a company.", examples=["3b8e2c1d-4f5a-4b6c-9d7e-8f9a0b1c2d3e"]),
]

AliasId = Annotated[
    uuid.UUID,
    Path(description="ID of the calendar alias.", examples=["2a6c8e0f-5b7d-4c9e-8f1a-3b5d7f9e1c2a"]),
]

EventId = Annotated[
    uuid.UUID,
    Path(description="ID of the calendar occurrence.", examples=["4e8a0c2b-6d1f-4b3a-9c5e-7f9a1b3d5e7c"]),
]

SubjectId = Annotated[
    int,
    Path(ge=1, le=2**31 - 1, description="ID of the CRM subject.", examples=[1]),
]

InvoiceNumber = Annotated[
    str,
    Path(
        pattern=INVOICE_NUMBER_PATTERN,
        description="The invoice's number as sevDesk prints it: capitals, digits, `.`, `_` and `-`, at most 32 "
        "characters, starting with a capital or a digit.",
        examples=["RE-1000"],
    ),
]

InvoiceId = Annotated[
    uuid.UUID,
    Path(description="ID of the invoice.", examples=["6f0b2d4c-8e1a-4c3b-9d5f-1a3c5e7f9b2d"]),
]

ValidFrom = Annotated[
    date,
    Path(description="The day the rate takes effect; it holds until the next rate's day.", examples=["2026-09-01"]),
]

AccountId = Annotated[
    uuid.UUID,
    Path(description="ID of the credit account.", examples=["6f0b2d4e-8a1c-4e3f-9b5d-1c3e5a7b9d0f"]),
]

EntryId = Annotated[
    uuid.UUID,
    Path(
        description="ID of the credit entry, as the statement shows it.",
        examples=["0c6d1e7a-3b5f-4d2e-8a9c-7e1f3b5d9a2c"],
    ),
]

# Where a created lesson can be read: the target of the `Location` header of `POST /lessons`.
LESSON_LOCATION = "/api/v1/billing/lessons/{lesson_id}"
# Where an opened credit account can be read: the target of the `Location` header of `POST /prepaid-accounts`.
PREPAID_ACCOUNT_LOCATION = "/api/v1/billing/prepaid-accounts/{account_id}"
# Where a created invoice can be read: the target of the `Location` header of `POST /invoices`.
INVOICE_LOCATION = "/api/v1/billing/invoices/{invoice_id}"


class LessonListParams(PageParams):
    """Filters of `GET /lessons`. They never fail: a combination nothing matches is an empty page."""

    # The first and the last day of the calendar are refused: their Berlin midnight has no UTC datetime.
    from_: date | None = Field(
        None,
        alias="from",
        gt=date.min,
        lt=date.max,
        description="Only lessons starting on this day or later, as a day in `Europe/Berlin` (included).",
    )
    to: date | None = Field(
        None,
        gt=date.min,
        lt=date.max,
        description="Only lessons starting on this day or earlier, as a day in `Europe/Berlin` (included).",
    )
    student_id: uuid.UUID | None = Field(None, description="Only lessons of this student party.")
    status: LessonStatus | None = Field(None, description="Only lessons in this status.")
    payer_id: uuid.UUID | None = Field(None, description="Only lessons whose stored payer is this party.")
    billable: bool | None = Field(None, description="Only lessons that are billable (`true`) or are not (`false`).")
    ended: bool | None = Field(
        None,
        description="Only lessons that have ended (`true`: start plus minutes is the request's time or earlier) or "
        "have not (`false`).",
    )
    confirmed: bool | None = Field(
        None,
        description="Only lessons a person decided (`true`) or nobody did (`false`). `ended=true&confirmed=false` is "
        '"not confirmed yet".',
    )
    holdable: bool | None = Field(
        None,
        description="Only lessons that can be `held` at the request's time (`true`: the start is at most 30 minutes "
        "later, exactly 30 minutes included, or past) or not yet (`false`), whatever their status. "
        "`holdable=true&confirmed=false` lists the lessons that can be ticked and nobody decided.",
    )


type LessonListQuery = Annotated[LessonListParams, Query()]


class BillableLessonListParams(PageParams):
    """Filters of `GET /billable-lessons`. An id nothing matches is an empty page; more than 100 `lesson_id` are a
    `422`."""

    payer_id: uuid.UUID | None = Field(None, description="Only open lessons whose stored payer is this party.")
    lesson_id: list[uuid.UUID] | None = Field(
        None,
        min_length=1,
        max_length=MAX_PAGE_LIMIT,
        description="Only the open lessons among these, at most 100; repeat the parameter for each id. With `limit` "
        "set to their number, one call reads the rows of a block's `lesson_ids` - also of a block without a payer.",
    )


type BillableLessonListQuery = Annotated[BillableLessonListParams, Query()]


class PayerBlockListParams(PageParams):
    """Filters of `GET /billable-payers`."""

    state: BlockState | None = Field(None, description="Only blocks in this state: `ready`, `deferred` or `blocked`.")


type PayerBlockListQuery = Annotated[PayerBlockListParams, Query()]


class PrepaidAccountListParams(PageParams):
    """Filters of `GET /prepaid-accounts`. A payer without an account is an empty page."""

    payer_id: uuid.UUID | None = Field(
        None, description="Only the accounts of this payer's party, closed ones included."
    )
    low_credit: bool | None = Field(
        None,
        description="Only the accounts whose `low_credit` is this value - `true`: those to remind of a top-up. The "
        "filter selects the item's own flag.",
    )


type PrepaidAccountListQuery = Annotated[PrepaidAccountListParams, Query()]


class InvoiceListParams(PageParams):
    """Filters of `GET /invoices`. They never fail: a combination nothing matches is an empty page."""

    view: InvoiceView = Field(
        InvoiceView.ALL,
        description="Only the invoices of this view: `all`; `draft`; `open` (display states `open`, `partly_paid` and "
        "`overdue`); `overdue`; `paid`; `cancelled` (`cancelled` and `discarded`); `attention` - what waits for a "
        "person: `pending`, `unknown`, `needs_check`, and a `created` or `issued` invoice with `drift` or "
        "`sevdesk_missing` - an issued top-up with `sevdesk_amount_differs`. A `failed`, `cancelled` or `discarded` "
        "invoice is never in `attention`, whatever its flags.",
    )
    q: Annotated[str, AfterValidator(require_storable_text)] | None = Field(
        None,
        min_length=2,
        max_length=MAX_SEARCH_LENGTH,
        description="Search text, split on whitespace: an invoice matches when every word appears, ignoring case, in "
        "its sevDesk number, or when every word matches its payer as `GET /crm/parties?q=` matches a party - the "
        "first name, the last name, the company name or a contact value. Students are not searched.",
    )
    payer_id: uuid.UUID | None = Field(None, description="Only the invoices of this payer's party.")
    kind: InvoiceKind | None = Field(
        None, description="Only the invoices of this kind: `lessons`, or `topup` - a credit account's top-ups."
    )


type InvoiceListQuery = Annotated[InvoiceListParams, Query()]


class PrepaidStatementParams(BaseModel):
    """Options of `GET /prepaid-accounts/{account_id}/statement`."""

    model_config = ConfigDict(extra="forbid")

    include_voided: bool = Field(
        False, description="Also show the voided rows, each with the balance before it; they change no sum."
    )


type PrepaidStatementQuery = Annotated[PrepaidStatementParams, Query()]


# The database itself, for the one route whose service opens its sessions: the create commits its pending row before
# it calls sevDesk and stores the outcome after, which the request's one transaction cannot (billing spec, SF6-1).
# Every other billing route takes the request's `DBSession` (`tests/test_architecture.py`).
type BillingDatabase = Annotated[Database, Depends(get_database)]

# A billing write that stores who made it (`billing.payer_deferral`): the guard, and the principal it admits.
BillingWriter = Annotated[Principal, require_scopes(Scope.BILLING_WRITE)]


def get_calendar_reader() -> CalendarReader:
    """The one place the calendar import gets its reader: the Graph client built from the settings, per request.

    Building it reads nothing; settings that are missing or incomplete fail the read as `calendar_unavailable`. Tests
    override this dependency with a reader over a mocked transport.
    """
    return graph_calendar(get_settings().graph)


type CalendarSource = Annotated[CalendarReader, Depends(get_calendar_reader)]


def get_sevdesk() -> SevdeskConnect:
    """The one place the billing services get sevDesk: the client the settings choose (`sevdesk_connect`), per
    request - the fake one in `SEVDESK__MODE=fake`, the real one otherwise.

    Building it reads nothing; settings that are missing or incomplete fail the call as `sevdesk_refused`. Tests
    override this dependency with a client over a mocked transport.
    """
    return sevdesk_connect(get_settings().sevdesk)


type Sevdesk = Annotated[SevdeskConnect, Depends(get_sevdesk)]


def get_sevdesk_account_id() -> int | None:
    """The sevDesk account whose subject links count (PD4): the configured one, or the fake's in `SEVDESK__MODE=fake`;
    tests override this dependency beside `get_sevdesk`."""
    return sevdesk_account_id(get_settings().sevdesk)


type SevdeskAccountId = Annotated[int | None, Depends(get_sevdesk_account_id)]


def get_billing_settings() -> BillingSettings:
    """The billing settings (`BILLING__*`); tests override this dependency."""
    return get_settings().billing


type BillingConfig = Annotated[BillingSettings, Depends(get_billing_settings)]


def get_charging(principal: BillingWriter, settings: BillingConfig) -> Charging:
    """Who charges, and the default rate, for a write that may charge a lesson to a credit account."""
    return Charging(settings.default_rate_cents_per_hour, principal.principal_type, str(principal.principal_id))


# A billing write that may charge a lesson to a credit account (`settle_prepaid`): the guard, and what a charge stores.
type Charger = Annotated[Charging, Depends(get_charging)]
