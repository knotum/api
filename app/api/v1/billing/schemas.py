"""Read and write models of the billing API.

Read models are built by explicit ``from_model`` mappers. Update models use Pydantic's ``MISSING``
sentinel, as the CRM's do: an unset field is absent from ``model_dump()``, so the service sees its default.
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal, Self

from pydantic import MISSING, AfterValidator, AwareDatetime, Field, StringConstraints, model_validator

from app.api.v1.common import ApiModel
from app.api.v1.common.pagination import MAX_PAGE_LIMIT
from app.core.db.models import (
    CalendarAlias,
    CancellationChannel,
    CancellationKind,
    CancellationReason,
    InvoiceKind,
    InvoiceState,
    Lesson,
    LessonStatus,
    ManualPayer,
    PayerDeferral,
    PrepaidEntry,
    PrepaidEntryKind,
    Rate,
    RateSource,
    SevdeskContact,
    SyncFailure,
    SyncSource,
)
from app.services.billing.blocks import BlockState, BlockStudent, BlockSummary, PayerBlock
from app.services.billing.builder import (
    Part,
    PlannedInvoice,
    PlannedPosition,
    PlannedTopup,
    PlannedTopupPosition,
    TopupRequest,
)
from app.services.billing.calendar import ImportCounts, ListedEvent
from app.services.billing.calendar_rules import NoLessonReason, is_on_the_minute, normalize_name
from app.services.billing.invoice_actions import Candidate, InvoiceDifference, Reconciled
from app.services.billing.invoice_create import PlannedDraft
from app.services.billing.invoices import (
    HistoryEntry,
    InvoiceDetail,
    InvoiceEvent,
    InvoicePosition,
    InvoiceRead,
    InvoiceSummary,
)
from app.services.billing.jobs import RefreshCounts
from app.services.billing.lessons import CalendarState, LessonRead, Notice, Quote, minutes_before, suggestion
from app.services.billing.payers import LessonRoute, StudentPayer
from app.services.billing.payment_requests import PaymentRequestState, PaymentState, PayPalPermission
from app.services.billing.payment_state import DisplayState
from app.services.billing.prepaid import AccountStudent, PrepaidAccountRead
from app.services.billing.preview import Finding, InvoicePreview, PreviewBlocker, PreviewWarning
from app.services.billing.statement import ChildLessons, Statement, StatementRow, StatementRowKind, StatementSection
from app.services.billing.subject_parts import SubjectLink
from app.services.billing.sync_state import SyncStatus
from app.services.billing.topups import PlannedTopupDraft, TopupBlocker, TopupPreview
from app.services.crm.inputs import require_storable_text

# A lesson longer than a day is a typo. Rule G (minutes divisible by 15) is request validation: the catalog has no
# class for it.
MAX_LESSON_MINUTES = 24 * 60
# A Postgres INTEGER; a larger value could not be bound. Rule G for a rate (divisible by 4) is the service's, so a
# lesson's own rate answers `rate_not_quarter_hour` like a student's rate does.
MAX_CENTS_PER_HOUR = 2**31 - 1
# A credit entry's amount is an INTEGER column.
MAX_ENTRY_CENTS = 2**31 - 1
# A top-up position's minutes are an INTEGER column: the largest whole number of hours it holds.
MAX_TOPUP_MINUTES = (2**31 - 1) // 60 * 60
# One import reads at most this many days (billing spec, "Calendar import"): a quarter covers any
# catch-up, a longer range is most likely a typo, and it keeps one Graph read within its page and time limits.
MAX_IMPORT_DAYS = 92


# The instants a Python datetime can hold in UTC: one outside could neither be stored in UTC nor read back.
_FIRST_INSTANT = datetime.min.replace(tzinfo=UTC)
_LAST_INSTANT = datetime.max.replace(tzinfo=UTC)


def _in_utc(value: datetime) -> datetime:
    """Return the instant in UTC, as it is stored."""
    if not _FIRST_INSTANT <= value <= _LAST_INSTANT:
        raise ValueError("Value is out of range")
    return value.astimezone(UTC)


def _whole_minute(value: datetime) -> datetime:
    """A start on the minute: one with seconds would escape `uq_lesson_student_start` - `16:00:30` beside `16:00`."""
    if not is_on_the_minute(value):
        raise ValueError("Value must be a whole minute, without seconds or a fraction of a second")
    return value


def _names_something(value: str) -> str:
    """A calendar name must keep something once normalised; the error repeats no part of it."""
    if not normalize_name(value):
        raise ValueError("Value must hold more than hyphens, underscores and spaces")
    return value


# Plain assignments inline the constraints at the field; a PEP 695 alias would become its own schema.
def _not_zero(cents: int) -> int:
    if cents == 0:
        raise ValueError("an adjustment is not 0")
    return cents


SubjectLabel = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
    AfterValidator(require_storable_text),
    Field(examples=["Mathe"]),
]
Note = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
    AfterValidator(require_storable_text),
]
StartsAt = Annotated[
    AwareDatetime,
    AfterValidator(_in_utc),
    AfterValidator(_whole_minute),
    Field(examples=["2026-11-02T16:00:00+01:00"]),
]
CancelledAt = Annotated[
    AwareDatetime,
    AfterValidator(_in_utc),
    AfterValidator(_whole_minute),
    Field(examples=["2026-11-01T18:30:00+01:00"]),
]
Minutes = Annotated[int, Field(gt=0, le=MAX_LESSON_MINUTES, multiple_of=15, examples=[60])]
# Strict: lax parsing would take a rate written as euros (`"32.00"`) as 32 cents, and `true` as 1.
CentsPerHour = Annotated[int, Field(strict=True, ge=0, le=MAX_CENTS_PER_HOUR, examples=[3000])]
# The bounds of `ck_prepaid_account_default_topup_cents`: 1 cent to 5000 EUR.
TopupCents = Annotated[int, Field(strict=True, ge=1, le=500000, examples=[10000])]
AdjustmentCents = Annotated[
    int,
    Field(strict=True, ge=-MAX_ENTRY_CENTS, le=MAX_ENTRY_CENTS, examples=[-1500]),
    AfterValidator(_not_zero),
]
CalendarName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(require_storable_text),
    AfterValidator(_names_something),
    Field(examples=["Erika Mustermann"]),
]
# A sevDesk id is a positive integer sent as a string; it is stored as given and checked against nothing. Only its
# canonical form passes - no leading zero - so one contact cannot be linked to two parties as "4711" and "04711".
SevdeskContactId = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[1-9][0-9]*$"),
    Field(examples=["1234567"]),
]


class LessonCancellation(ApiModel):
    """A recorded cancellation: who cancelled, when and how it reached the maintainer."""

    kind: CancellationKind
    """`family`, `maintainer` or `no_show`."""
    cancelled_at: datetime | None
    """When the cancellation reached the maintainer, in UTC; `null` for a `no_show` and for a family's cancellation
    recorded without a time."""
    channel: CancellationChannel | None
    """How it came: `whatsapp`, `phone` or `email`; `null` when not recorded."""
    reason: CancellationReason | None
    """The reason given for a cancelled lesson: `emergency`, `school` or `other`; `null` when none was given."""
    minutes_before: int | None
    """Whole minutes from `cancelled_at` to the start, negative when the cancellation came after it; `null` without a
    time."""
    notice: Notice | None
    """`late` below 1440 minutes before the start, `in_time` from 1440 on; `null` without a time."""
    suggest_billable: bool | None
    """The 24-hour suggestion, never stored and never applied: `true` for a late family cancellation and a no-show,
    `false` for one in time and the maintainer's; `null` for a family's cancellation without a time. `billable` is
    what the maintainer sends."""

    @classmethod
    def from_model(cls, lesson: Lesson) -> Self | None:
        if lesson.cancellation_kind is None:
            return None
        minutes = minutes_before(lesson.starts_at, lesson.cancelled_at)
        suggested = suggestion(lesson.cancellation_kind, minutes)
        return cls(
            kind=lesson.cancellation_kind,
            cancelled_at=lesson.cancelled_at,
            channel=lesson.cancellation_channel,
            reason=lesson.cancellation_reason,
            minutes_before=minutes,
            notice=suggested.notice,
            suggest_billable=suggested.suggest_billable,
        )


class LessonResponse(ApiModel):
    """One appointment of one student."""

    id: uuid.UUID
    """ID of the lesson."""
    student_id: uuid.UUID
    """ID of the student's party."""
    student_name: str
    """The student's display name, as the CRM shows it."""
    subject: str
    """The subject as a label (`Mathe`), as the calendar title names it."""
    starts_at: datetime
    """When the lesson starts, in UTC. Lessons are billed by its day in `Europe/Berlin`."""
    minutes: int
    """The billed duration, a multiple of 15."""
    ends_at: datetime
    """When the lesson ends: `starts_at` plus `minutes`, in UTC."""
    status: LessonStatus
    """`planned` until the maintainer confirms it: `held` (the tick), `cancelled` (late or not attended) or
    `not_held` (costs nothing)."""
    billable: bool
    """Whether the lesson is billed: set by the tick, switched off on a `held` lesson as goodwill or on for a
    `cancelled` one; never on a `planned` or `not_held` lesson."""
    cancellation: LessonCancellation | None
    """The recorded cancellation (`PUT /lessons/{lesson_id}/cancellation`); `null` when none is recorded. A status set
    through `PATCH` clears it."""
    payer_id: uuid.UUID | None
    """ID of the payer stored when the lesson became billable; `null` on a lesson that is not billable - every
    `planned` one included - and on a billable one whose student had several payers."""
    payer_name: str | None
    """The stored payer's display name, as the CRM shows it; `null` without a stored payer."""
    confirmed_at: datetime | None
    """When a person first decided the lesson's outcome; `null` while nobody did, or after the lesson returned to
    `planned`. An ended lesson without it is "not confirmed yet"."""
    calendar_state: CalendarState
    """`none` for a lesson added by hand; else its appointment: `in_calendar`, `changed` (the maintainer has to look)
    or `vanished` (gone from the calendar while the lesson stays)."""
    planned_starts_at: datetime | None
    """The appointment's start as the import last saw it, in UTC; `null` for a lesson added by hand."""
    planned_minutes: int | None
    """The appointment's length in whole minutes as the import last saw it; `null` for a lesson added by hand."""
    rate_cents_per_hour: int
    """The rate the lesson is priced at, in cents per hour - a price to show, never to send back as the
    `rate_cents_per_hour` of a write, which sets an own rate (see `own_rate_cents_per_hour`). With an active charge,
    the rate frozen on it; else its own rate, its student's rate valid on its Berlin day, or the default, as the
    invoice preview resolves it now."""
    rate_source: RateSource
    """Where the rate comes from: `lesson` (its own rate), `student` (the student's rate valid on the lesson's Berlin
    day) or `default`."""
    amount_cents: int
    """What the lesson costs at that rate, in cents: `minutes // 15 * (rate_cents_per_hour // 4)`. With an active
    charge, the amount frozen on it; else the amount the invoice preview would freeze now. Shown on every lesson,
    billable or not."""
    own_rate_cents_per_hour: int | None
    """The lesson's own rate in cents per hour, or `null` when it has none and takes the student's rate or the default.
    This is what `rate_cents_per_hour` of `POST /lessons` and `PATCH /lessons/{lesson_id}` sets: seed an own-rate
    input from it."""
    route: LessonRoute
    """The path the lesson takes while it has no active charge, by its stored payer and its day in `Europe/Berlin`:
    `prepaid` (the payer's open credit account was opened on or before that day: the lesson is settled to the account,
    not invoiced), else `manual` (the payer is billed by hand, so it never reaches a draft), else `invoice` (on an
    invoice the knotum API creates in sevDesk; also a lesson without a stored payer). It does not say where a charged
    lesson was billed: `invoice_id` or `prepaid_account_id` does."""
    invoice_id: uuid.UUID | None
    """ID of the invoice the lesson's active charge is on; `null` while it has no active charge."""
    prepaid_account_id: uuid.UUID | None
    """ID of the credit account the lesson's active charge is settled to; `null` without one. A charge is on an
    invoice or on a credit account, never both: at most one of `invoice_id` and `prepaid_account_id` is set. A
    `prepaid` lesson without one waits for `POST /prepaid-accounts/{account_id}/settle`, with its block's
    `prepaid_account_id`."""
    note: str | None
    """Free-text note."""
    created_at: datetime
    """When the lesson was recorded."""
    updated_at: datetime
    """When the lesson last changed."""

    @classmethod
    def from_model(cls, read: LessonRead) -> Self:
        lesson, occurrence = read.lesson, read.occurrence
        return cls(
            id=lesson.id,
            student_id=lesson.student_party_id,
            student_name=read.student_name,
            subject=lesson.subject,
            starts_at=lesson.starts_at,
            minutes=lesson.minutes,
            ends_at=lesson.starts_at + timedelta(minutes=lesson.minutes),
            status=lesson.status,
            billable=lesson.billable,
            cancellation=LessonCancellation.from_model(lesson),
            payer_id=lesson.payer_party_id,
            payer_name=read.payer_name,
            confirmed_at=lesson.confirmed_at,
            calendar_state=read.calendar_state,
            planned_starts_at=occurrence.starts_at if occurrence is not None else None,
            planned_minutes=(
                (occurrence.ends_at - occurrence.starts_at) // timedelta(minutes=1) if occurrence is not None else None
            ),
            rate_cents_per_hour=read.price.rate.cents_per_hour,
            rate_source=RateSource(read.price.rate.source.value),
            amount_cents=read.price.amount_cents,
            own_rate_cents_per_hour=lesson.rate_cents_per_hour,
            route=read.route,
            invoice_id=read.invoice_id,
            prepaid_account_id=read.prepaid_account_id,
            note=lesson.note,
            created_at=lesson.created_at,
            updated_at=lesson.updated_at,
        )


class LessonCreateRequest(ApiModel):
    """Body of `POST /lessons`: a lesson added by hand. It starts `planned` and not billable, or - with `status`
    `held` - ticked at once: billable, with its payer stored, and confirmed."""

    student_id: uuid.UUID
    """ID of a party holding the student role."""
    status: Literal[LessonStatus.PLANNED, LessonStatus.HELD] = LessonStatus.PLANNED
    """`planned` (the default), or `held` to add and tick the lesson in one call."""
    subject: SubjectLabel
    """The subject as a label (`Mathe`). Surrounding whitespace is stripped."""
    starts_at: StartsAt
    """When the lesson starts, with its UTC offset (`Z` or `+01:00`), on a whole minute."""
    minutes: Minutes
    """The duration, a multiple of 15."""
    rate_cents_per_hour: CentsPerHour | None = None
    """The lesson's own rate in cents per hour: 0 or more, divisible by 4. Omit it for the student's rate or the
    default. A read's `rate_cents_per_hour` is the resolved price and is never sent here; a read's
    `own_rate_cents_per_hour` is this value."""
    note: Note | None = None
    """Free-text note."""


class LessonUpdateRequest(ApiModel):
    """Body of `PATCH /lessons/{lesson_id}`: only the fields that are sent change; an empty body changes nothing.

    Changing `status` sets the default `billable` of the new status: `held` (the tick) makes the lesson billable,
    every other status does not. A `billable` sent along wins; `true` is `lesson_not_billable` for a `planned` or
    `not_held` lesson. A `status` other than `planned`, or a `billable`, confirms the lesson even when it is the value
    the lesson already has - `{"billable": false}` keeps an ended lesson free and confirms it; `planned` takes the
    confirmation back. A `status` sent with a new value takes a recorded cancellation back; a `billable` sent alone
    keeps it.
    """

    status: LessonStatus | MISSING = MISSING
    """The new status; `held` is the tick."""
    billable: bool | MISSING = MISSING
    """Whether the lesson is billed: `false` on a `held` lesson is goodwill, `true` on a `cancelled` one bills it."""
    student_id: uuid.UUID | MISSING = MISSING
    """ID of another party holding the student role."""
    subject: SubjectLabel | MISSING = MISSING
    """The subject as a label. Surrounding whitespace is stripped."""
    starts_at: StartsAt | MISSING = MISSING
    """When the lesson starts, with its UTC offset, on a whole minute."""
    minutes: Minutes | MISSING = MISSING
    """The duration, a multiple of 15 - corrected when a lesson ran differently."""
    rate_cents_per_hour: CentsPerHour | None | MISSING = MISSING
    """The lesson's own rate in cents per hour, divisible by 4; `null` falls back to the student's rate or the
    default. A read's `rate_cents_per_hour` is the resolved price and must not be sent back here - it would freeze the
    price as an own rate; seed this field from the read's `own_rate_cents_per_hour`."""
    note: Note | None | MISSING = MISSING
    """Free-text note; `null` clears it."""


def _check_cancellation_time(kind: CancellationKind, cancelled_at: datetime | None) -> None:
    if kind is CancellationKind.MAINTAINER and cancelled_at is None:
        raise ValueError("A cancellation by the maintainer needs cancelled_at")
    if kind is CancellationKind.NO_SHOW and cancelled_at is not None:
        raise ValueError("A no-show has no cancelled_at")


# The statuses each kind of cancellation may have (the table of the billing spec's "Cancellations").
_CANCELLATION_STATUSES = {
    CancellationKind.FAMILY: {LessonStatus.CANCELLED, LessonStatus.NOT_HELD},
    CancellationKind.MAINTAINER: {LessonStatus.NOT_HELD},
    CancellationKind.NO_SHOW: {LessonStatus.CANCELLED},
}


class CancellationRequest(ApiModel):
    """Body of `PUT /lessons/{lesson_id}/cancellation`: kind, time, channel, reason, status and `billable` in one
    write.

    | `kind` | `status` | `cancelled_at` | `channel` | `billable` | `reason` |
    |---|---|---|---|---|---|
    | `family` | `cancelled` or `not_held` | optional | optional | as sent; only `cancelled` | only `cancelled` |
    | `maintainer` | `not_held` | required | optional | `false` | none |
    | `no_show` | `cancelled` | none | none | as sent | optional |

    A family's late cancellation is `cancelled`, one in time `not_held`.

    A combination off the table is a `422`. Recording the same cancellation again changes nothing; one sent without
    `reason` clears a stored reason.
    """

    kind: CancellationKind
    """Who cancelled: `family`, `maintainer` or `no_show`."""
    status: Literal[LessonStatus.CANCELLED, LessonStatus.NOT_HELD]
    """`cancelled` for a late family cancellation or a no-show, `not_held` for one in time or the maintainer's."""
    cancelled_at: CancelledAt | None = None
    """When the cancellation reached the maintainer, with its UTC offset, on a whole minute. Required for
    `maintainer`, optional for `family` (omit it when the time was not recorded), never for `no_show`."""
    channel: CancellationChannel | None = None
    """How it came: `whatsapp`, `phone` or `email`; never for `no_show`."""
    reason: CancellationReason | None = None
    """The reason given for a cancelled lesson: `emergency`, `school` or `other`; only with status `cancelled`.
    Recorded for the maintainer's overview; it changes neither `billable` nor the status."""
    billable: bool = False
    """Whether the lesson is billed; only with status `cancelled`. A late cancellation or a no-show is never
    billable by itself: what is sent is what is stored."""

    @model_validator(mode="after")
    def _fits_the_table(self) -> Self:
        if self.status not in _CANCELLATION_STATUSES[self.kind]:
            raise ValueError(f"A cancellation of kind {self.kind} cannot have status {self.status}")
        _check_cancellation_time(self.kind, self.cancelled_at)
        if self.kind is CancellationKind.NO_SHOW and self.channel is not None:
            raise ValueError("A no-show has no channel")
        if self.billable and self.status is not LessonStatus.CANCELLED:
            raise ValueError("Only a cancelled lesson can be billable")
        if self.reason is not None and self.status is not LessonStatus.CANCELLED:
            raise ValueError("Only a cancelled lesson can have a reason")
        return self


class CancellationPreviewRequest(ApiModel):
    """Body of `POST /lessons/{lesson_id}/cancellation/preview`: the cancellation not yet saved."""

    kind: CancellationKind
    """Who cancelled: `family`, `maintainer` or `no_show`."""
    cancelled_at: CancelledAt | None = None
    """When the cancellation reached the maintainer, on a whole minute: required for `maintainer`, never for
    `no_show`."""

    @model_validator(mode="after")
    def _fits_the_table(self) -> Self:
        _check_cancellation_time(self.kind, self.cancelled_at)
        return self


class CancellationPreview(ApiModel):
    """What a cancellation would show before it is saved. Nothing is stored."""

    amount_cents: int
    """What the lesson costs if it is billed, in cents: its `amount_cents` as a lesson read shows it now."""

    minutes_before: int | None
    """Whole minutes from `cancelled_at` to the start, negative after it; `null` without a time."""
    notice: Notice | None
    """`late` below 1440 minutes before the start, `in_time` from 1440 on; `null` without a time."""
    suggest_billable: bool | None
    """The 24-hour suggestion, never stored: `true` for a late family cancellation and a no-show, `false` for one in
    time and the maintainer's; `null` for a family's cancellation without a time."""


class LessonQuoteRequest(ApiModel):
    """Body of `POST /lessons/quote`: a lesson not yet added, or - with `lesson_id` - an edit not yet saved."""

    student_id: uuid.UUID
    """ID of a party holding the student role."""
    starts_at: StartsAt
    """When the lesson would start, with its UTC offset (`Z` or `+01:00`), on a whole minute: its Berlin day picks
    the student's rate and the route."""
    minutes: Minutes
    """The duration, a multiple of 15."""
    rate_cents_per_hour: CentsPerHour | None | MISSING = MISSING
    """The lesson's own rate in cents per hour: 0 or more, divisible by 4. Omit it, or send `null`, for the student's
    rate or the default. With `lesson_id` it is read as by `PATCH /lessons/{lesson_id}`: omitted it keeps the lesson's
    own rate, `null` clears it. Never send a read's resolved `rate_cents_per_hour`."""
    lesson_id: uuid.UUID | None = None
    """The lesson an edit would change: the quote is then what `PATCH /lessons/{lesson_id}` with these values would
    leave it at."""


class LessonQuote(ApiModel):
    """What a lesson would have, were it added or edited now. Nothing is stored; the amount is never sent back - an own
    rate is the only override."""

    rate_cents_per_hour: int
    """The rate in cents per hour: the own rate, else the student's rate valid on the Berlin day of `starts_at`, else
    the default. A lesson charged to a credit account keeps the rate frozen on its charge while its student, Berlin day
    and own rate stay."""
    rate_source: RateSource
    """Where the rate comes from: `lesson` (the own rate), `student` or `default`."""
    amount_cents: int
    """The amount in cents: `minutes // 15 * (rate_cents_per_hour // 4)`, as the invoice preview would freeze it."""
    payer_id: uuid.UUID | None
    """ID of the student's payer as the CRM resolves it now: the one party that pays for the student, else the
    student; `null` when several parties do. A billable lesson whose student and Berlin day stay keeps its stored
    payer."""
    payer_name: str | None
    """The payer's display name, as the CRM shows it; `null` without a payer."""
    route: LessonRoute
    """The path the lesson would take, not being charged: `prepaid` when the payer's open credit account was opened on
    or before the lesson's day in `Europe/Berlin`, else `manual` when the payer is billed by hand, else `invoice`."""
    holdable: bool
    """Whether a lesson with the sent `starts_at` can be `held` at the request's time: it starts at most 30 minutes
    later, exactly 30 minutes included, or has started. While `false`, a write that would leave it `held` is
    `lesson_not_started`."""

    @classmethod
    def from_model(cls, quote: Quote) -> Self:
        return cls(
            rate_cents_per_hour=quote.price.rate.cents_per_hour,
            rate_source=RateSource(quote.price.rate.source.value),
            amount_cents=quote.price.amount_cents,
            payer_id=quote.payer_id,
            payer_name=quote.payer_name,
            route=quote.route,
            holdable=quote.holdable,
        )


SevdeskPartId = Annotated[
    str,
    StringConstraints(strip_whitespace=True, pattern=r"^[1-9][0-9]{0,17}$"),
    Field(examples=["1234567"]),
]


class SubjectPartRequest(ApiModel):
    """The sevDesk part to bill a subject as."""

    part_id: SevdeskPartId
    """ID of the part in sevDesk, as `GET /sevdesk-parts` lists it."""
    expected_part_id: SevdeskPartId | None
    """The `part_id` the caller read for the subject, `null` for none: another link by now is a conflict."""


class SubjectPartResponse(ApiModel):
    """A CRM subject and the sevDesk part it is billed as."""

    subject_id: int
    """ID of the subject in the CRM."""
    title: str
    """The subject's title: the label its lessons carry (`Mathe`)."""
    part_id: str | None
    """ID of the part in the configured sevDesk account; `null` while the subject is not linked."""

    @classmethod
    def from_model(cls, link: SubjectLink) -> Self:
        return cls(
            subject_id=link.subject_id,
            title=link.title,
            part_id=str(link.part_id) if link.part_id is not None else None,
        )


class SevdeskPartResponse(ApiModel):
    """A part of the configured sevDesk account."""

    id: str
    """ID of the part in sevDesk."""
    name: str
    """The part's name in sevDesk, which an invoice position shows."""

    @classmethod
    def from_model(cls, part: Part) -> Self:
        return cls(id=str(part.id), name=part.name)


class BillableSubject(ApiModel):
    """A subject label a lesson can bill: one that has a sevDesk part."""

    label: str
    """The label, as a lesson's `subject` takes it (`Mathe`)."""


class RateResponse(ApiModel):
    """A student's own rate from a day on; it holds until the day of the next one."""

    student_id: uuid.UUID
    """ID of the student's party."""
    valid_from: date
    """The day the rate takes effect."""
    cents_per_hour: int
    """The rate in cents per hour, divisible by 4. 45 and 90 minutes are priced linearly."""
    note: str | None
    """Free-text note."""
    created_at: datetime
    """When the rate was first set."""
    updated_at: datetime
    """When amount or note last changed."""

    @classmethod
    def from_model(cls, rate: Rate) -> Self:
        return cls(
            student_id=rate.student_party_id,
            valid_from=rate.valid_from,
            cents_per_hour=rate.cents_per_hour,
            note=rate.note,
            created_at=rate.created_at,
            updated_at=rate.updated_at,
        )


class RatePutRequest(ApiModel):
    """Body of `PUT /students/{party_id}/rates/{valid_from}`: the whole rate of that day.

    It replaces amount and note of a rate already set for the day; the same values again change nothing.
    """

    cents_per_hour: CentsPerHour
    """The rate in cents per hour: 0 or more, divisible by 4."""
    note: Note | None = None
    """Free-text note; leaving it out clears it."""


class StudentPayerResponse(ApiModel):
    """Who pays for a student's lessons: what a lesson that becomes billable now stores (PD1)."""

    student_id: uuid.UUID
    """ID of the student's party."""
    payer_id: uuid.UUID | None
    """The party that pays: the one party with a `pays_for` relation to the student - a person or a company - or the
    student itself when none has. `null` when several have."""
    ambiguous: bool
    """Whether several parties pay for the student: a lesson that becomes billable then stores no payer, and the
    CRM's `pays_for` relations are corrected first."""
    sevdesk_contact_linked: bool
    """Whether the payer has a sevDesk contact; without one there is no invoice draft. `false` while ambiguous."""
    manual_billing: bool
    """Whether the payer is billed by hand: their lessons never reach a draft. `false` while ambiguous."""

    @classmethod
    def from_model(cls, payer: StudentPayer) -> Self:
        return cls(
            student_id=payer.resolution.student_id,
            payer_id=payer.resolution.payer_id,
            ambiguous=payer.resolution.ambiguous,
            sevdesk_contact_linked=payer.sevdesk_contact_linked,
            manual_billing=payer.manual_billing,
        )


class LessonPayerResponse(ApiModel):
    """The payer stored on a lesson."""

    lesson_id: uuid.UUID
    """ID of the lesson."""
    student_id: uuid.UUID
    """ID of the student's party."""
    billable: bool
    """Whether the lesson is billable; only a billable lesson stores a payer."""
    payer_id: uuid.UUID | None
    """The payer stored on the lesson. `null` when the lesson is not billable, or when several parties pay for the
    student: such a lesson is not billed until it has a payer."""

    @classmethod
    def from_model(cls, lesson: Lesson) -> Self:
        return cls(
            lesson_id=lesson.id,
            student_id=lesson.student_party_id,
            billable=lesson.billable,
            payer_id=lesson.payer_party_id,
        )


class SevdeskContactPutRequest(ApiModel):
    """Body of `PUT /parties/{party_id}/sevdesk-contact`: the contact the party's invoices go to."""

    sevdesk_contact_id: SevdeskContactId
    """ID of the contact in sevDesk: a positive integer without leading zeros. It is stored as given; nothing is
    looked up in sevDesk."""


class SevdeskContactResponse(ApiModel):
    """The link between a party and its sevDesk contact."""

    party_id: uuid.UUID
    """ID of the party."""
    sevdesk_contact_id: str
    """ID of the contact in sevDesk."""
    created_at: datetime
    """When the link was made."""

    @classmethod
    def from_model(cls, contact: SevdeskContact) -> Self:
        return cls(party_id=contact.party_id, sevdesk_contact_id=contact.sevdesk_id, created_at=contact.created_at)


class ManualBillingPutRequest(ApiModel):
    """Body of `PUT /parties/{party_id}/manual-billing`: the whole mark. The same note again changes nothing."""

    note: Note | None = None
    """Free-text note, such as why the payer is billed by hand; leaving it out clears it."""


class ManualBillingResponse(ApiModel):
    """A payer billed by hand: their lessons show as "bill manually" and never reach a draft."""

    party_id: uuid.UUID
    """ID of the party."""
    note: str | None
    """Free-text note."""
    created_at: datetime
    """When the party was marked."""
    updated_at: datetime
    """When the note last changed."""

    @classmethod
    def from_model(cls, payer: ManualPayer) -> Self:
        return cls(party_id=payer.party_id, note=payer.note, created_at=payer.created_at, updated_at=payer.updated_at)


class DeferralPutRequest(ApiModel):
    """Body of `PUT /parties/{party_id}/deferral`: the day the payer's block is ready again. The same day again
    changes nothing."""

    until: date
    """A day in `Europe/Berlin` after today: the block shows as `deferred` until the day before and is `ready` again
    on this day by itself. To defer "until the next lesson", send the block's `until_next_lesson`."""


class DeferralResponse(ApiModel):
    """A payer's block held back until a day. From `until` on the deferral no longer holds the block; it stays until
    it is deleted or replaced."""

    party_id: uuid.UUID
    """ID of the payer's party."""
    until: date
    """The day in `Europe/Berlin` the block is ready again."""
    created_at: datetime
    """When the party was first deferred."""
    updated_at: datetime
    """When `until` last changed."""

    @classmethod
    def from_model(cls, deferral: PayerDeferral) -> Self:
        return cls(
            party_id=deferral.payer_party_id,
            until=deferral.until,
            created_at=deferral.created_at,
            updated_at=deferral.updated_at,
        )


class CalendarAliasCreateRequest(ApiModel):
    """Body of `POST /calendar/aliases`: a name as written in the lesson calendar, and the student it means."""

    name: CalendarName
    """The name after ` mit ` in a calendar title. It is stored normalised - case, umlauts, hyphens and spaces do not
    count - and matches every spelling that normalises alike."""
    student_id: uuid.UUID
    """ID of a party holding the student role."""


class CalendarAliasResponse(ApiModel):
    """A calendar name mapped to a student: the import assigns an occurrence with this name to the student."""

    id: uuid.UUID
    """ID of the alias."""
    name_normalized: str
    """The name as the import compares it: case-folded, `ä ö ü ß` as `ae oe ue ss`, hyphens and underscores as
    spaces, single spaces."""
    student_id: uuid.UUID
    """ID of the student's party."""
    created_at: datetime
    """When the alias was stored."""

    @classmethod
    def from_model(cls, alias: CalendarAlias) -> Self:
        return cls(
            id=alias.id,
            name_normalized=alias.name_normalized,
            student_id=alias.student_party_id,
            created_at=alias.created_at,
        )


# The first and the last day of the calendar are refused: their Berlin midnight has no UTC datetime.
ImportDay = Annotated[date, Field(gt=date.min, lt=date.max, examples=["2026-11-02"])]


class CalendarImportRequest(ApiModel):
    """Body of `POST /calendar/import`: a range of days in `Europe/Berlin`, both included, at most 92 days."""

    first_day: ImportDay
    """The first day whose occurrences are imported."""
    last_day: ImportDay
    """The last day whose occurrences are imported; not before `first_day`."""

    @model_validator(mode="after")
    def _a_range(self) -> Self:
        if self.last_day < self.first_day:
            raise ValueError("last_day must not be before first_day")
        if (self.last_day - self.first_day).days >= MAX_IMPORT_DAYS:
            raise ValueError(f"A range holds at most {MAX_IMPORT_DAYS} days")
        return self


class CalendarImportResponse(ApiModel):
    """What an import did, in counts only."""

    occurrences: int
    """Occurrences read from the calendar and stored as seen."""
    lessons_created: int
    """Lessons the import proposed: `planned`, or `cancelled` for a late cancellation."""
    lessons_updated: int
    """`planned` lessons that followed their appointment: moved, resized or cancelled."""
    lessons_removed: int
    """Untouched `planned` lessons whose appointment vanished from the range before they started."""
    changed: int
    """Occurrences of the range flagged `changed` (see `GET /calendar/events`): listed until dismissed - except one
    whose title names another student or subject, which is flagged again at every import until it is settled."""
    unassigned: int
    """Occurrences of the range that wait for an assignment."""
    deleted: int
    """Occurrences deleted: gone from the calendar without a lesson, or 90 days past their start without one."""

    @classmethod
    def from_model(cls, counts: ImportCounts) -> Self:
        return cls(
            occurrences=counts.occurrences,
            lessons_created=counts.lessons_created,
            lessons_updated=counts.lessons_updated,
            lessons_removed=counts.lessons_removed,
            changed=counts.changed,
            unassigned=counts.unassigned,
            deleted=counts.deleted,
        )


class CalendarEventResponse(ApiModel):
    """An occurrence of the lesson calendar that waits for an assignment, or differs from its lesson."""

    id: uuid.UUID
    """ID of the occurrence."""
    starts_at: datetime
    """When the appointment starts, in UTC, as last seen."""
    ends_at: datetime
    """When the appointment ends, in UTC, as last seen."""
    title_subject: str | None
    """The text before ` mit ` in the title, if it has one."""
    title_name: str | None
    """The name after ` mit `, as written, while the occurrence waits for an assignment; `null` otherwise."""
    cancelled: bool
    """Cancelled in the calendar or by the late-cancellation category; also `true` from taking its lesson's
    cancellation back until the next import reads the calendar."""
    reason: NoLessonReason | None
    """Why the rules give no lesson, as last seen - for an occurrence with a lesson too (an assigned one keeps the
    reason it waited for); `null` while the rules give a lesson, or when its student has a lesson at that start
    already."""
    changed: bool
    """The maintainer has to look: the title names another student or subject than the lesson's (flagged at every
    import until the lesson, the title or an alias settles it; a dismiss then clears it); the rules give no lesson;
    the appointment of a lesson the import does not change moved, was resized, cancelled or vanished; a lesson could
    not follow; or the occurrence could not get its lesson. The vanishing of a `not_held` lesson's
    appointment sets only `vanished`; a flag from before stays. Dismissing acknowledges all but another student or
    subject, until the occurrence changes again."""
    vanished: bool
    """Gone from the calendar while its lesson stays."""
    lesson_id: uuid.UUID | None
    """ID of the occurrence's lesson, if it has one."""
    student_name: str | None
    """The display name of the lesson's student - first and last name, as the CRM shows it - for an occurrence with a
    lesson; `null` without one. Never the name from the title: that is `title_name`."""
    minutes: int | None
    """The appointment's length as last seen, in minutes, as the import measures a lesson's: a multiple of 15 from
    15 to 1440. `null` for an all-day entry, and for a length no lesson can have - not a multiple of 15, not
    positive, longer than 1440 minutes, or a start or end off the whole minute (the reason `duration` for a lesson
    title). It is the appointment's, not the lesson's: a lesson may have been corrected since."""
    last_seen_at: datetime
    """When an import last read the occurrence: before the last import of its day, it vanished from the calendar."""

    @classmethod
    def from_model(cls, listed: ListedEvent) -> Self:
        event = listed.event
        return cls(
            id=event.id,
            starts_at=event.starts_at,
            ends_at=event.ends_at,
            title_subject=event.title_subject,
            title_name=event.title_name,
            cancelled=event.cancelled,
            reason=NoLessonReason(event.reason) if event.reason is not None else None,
            changed=event.changed,
            vanished=event.vanished,
            lesson_id=listed.lesson_id,
            student_name=listed.student_name,
            minutes=listed.minutes,
            last_seen_at=event.last_seen_at,
        )


class CalendarEventAssignRequest(ApiModel):
    """Body of `POST /calendar/events/{event_id}/assign`: the lesson an occurrence without one stands for."""

    student_id: uuid.UUID
    """ID of a party holding the student role."""
    subject: SubjectLabel
    """The subject as a label (`Mathe`). Surrounding whitespace is stripped."""
    minutes: Minutes
    """The duration to bill, a multiple of 15: the appointment's, or a correction of it."""
    alias: CalendarName | None = None
    """A calendar name to store as the student's alias, so the import matches it from now on; usually `title_name`."""


class PaymentRequest(ApiModel):
    """The payment state of one invoice - nothing about the person it is for: no name, contact or customer number."""

    invoice_number: str
    """The invoice's number, as asked."""
    state: PaymentState
    """`open` - sent or partly paid - or `paid`."""
    open_amount_cents: int = Field(ge=0)
    """What is left to pay, in cents: the gross sum minus what is paid; `0` once `paid`. A partly paid invoice whose
    payments already reach its gross sum can still be `open` with `0` until sevDesk marks it paid: treat `0` as
    paid."""
    paypal: PayPalPermission
    """Whether the invoice may be paid by PayPal: `blocked` for the customers who may only pay by transfer."""

    @classmethod
    def from_model(cls, answer: PaymentRequestState) -> Self:
        return cls(
            invoice_number=answer.invoice_number,
            state=answer.state,
            open_amount_cents=answer.open_amount_cents,
            paypal=answer.paypal,
        )


class SyncSourceStatus(ApiModel):
    """How current one of billing's copies is: times and a failure's code - no message, id or name; each source adds
    its counts."""

    succeeded_at: AwareDatetime | None
    """The last run that read everything; `null` before the first."""
    attempted_at: AwareDatetime | None
    """The last run, whatever its outcome; `null` for a source that never ran."""
    failure: SyncFailure | None
    """Why the last run failed, as a stable code: the calendar import's `calendar_unavailable`; the invoice refresh's
    `sevdesk_unavailable`, or `sevdesk_refused` when the configuration or the account could not be confirmed.
    `null` after a success."""


class CalendarImportStatus(SyncSourceStatus):
    """The calendar import's state: the job's every run, and a successful `POST /calendar/import`."""

    source: Literal[SyncSource.CALENDAR_IMPORT]
    """The copy: `calendar_import`, billing's import of the lesson calendar."""
    counts: CalendarImportResponse | None
    """What the last successful run did; `null` before the first."""


class InvoiceRefreshCountsResponse(ApiModel):
    """What a run of the scheduled refresh did, in counts only."""

    refreshed: int
    """Invoices read and stored."""
    missing: int
    """Invoices sevDesk answered `404` for: flagged `sevdesk_missing`, nothing voided."""
    failed: int
    """Invoices whose read failed or could not be stored: nothing stored for them."""

    @classmethod
    def from_model(cls, counts: RefreshCounts) -> Self:
        return cls(refreshed=counts.refreshed, missing=counts.missing, failed=counts.failed)


class InvoiceRefreshStatus(SyncSourceStatus):
    """The scheduled invoice refresh's state: once a day at 09:00 Berlin, at most 50 invoices a run, the rest in the
    runs that follow at once. A run fails only when sevDesk's account cannot be confirmed or every read it tried
    failed. `null` times until it first runs; `POST /invoices/{invoice_id}/refresh` changes nothing here."""

    source: Literal[SyncSource.INVOICE_REFRESH]
    """The copy: `invoice_refresh`, billing's read of the invoices' state in sevDesk."""
    counts: InvoiceRefreshCountsResponse | None
    """What the last successful run did; `null` before the first."""


class SyncStatusResponse(ApiModel):
    """How current billing's copy of the lesson calendar and of sevDesk is, one entry per source."""

    calendar_import: CalendarImportStatus
    """The lesson calendar: billing's import of the appointments."""
    invoice_refresh: InvoiceRefreshStatus
    """sevDesk: billing's read of the invoices' payment state."""

    @classmethod
    def from_model(cls, statuses: list[SyncStatus]) -> Self:
        by_source = {status.source: status for status in statuses}
        calendar, invoices = by_source[SyncSource.CALENDAR_IMPORT], by_source[SyncSource.INVOICE_REFRESH]
        return cls(
            calendar_import=CalendarImportStatus(
                source=SyncSource.CALENDAR_IMPORT,
                succeeded_at=calendar.succeeded_at,
                attempted_at=calendar.attempted_at,
                failure=calendar.failure,
                counts=None
                if calendar.counts is None
                else CalendarImportResponse.from_model(ImportCounts(**calendar.counts)),
            ),
            invoice_refresh=InvoiceRefreshStatus(
                source=SyncSource.INVOICE_REFRESH,
                succeeded_at=invoices.succeeded_at,
                attempted_at=invoices.attempted_at,
                failure=invoices.failure,
                counts=None
                if invoices.counts is None
                else InvoiceRefreshCountsResponse.from_model(RefreshCounts(**invoices.counts)),
            ),
        )


def _distinct(ids: list[uuid.UUID]) -> list[uuid.UUID]:
    if len(set(ids)) != len(ids):
        raise ValueError("Value must name each lesson once")
    return ids


class InvoicePreviewRequest(ApiModel):
    """Body of `POST /invoices/preview`: the lessons of one payer for one invoice - a block's `lesson_ids`, or some
    of them."""

    lesson_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_PAGE_LIMIT), AfterValidator(_distinct)]
    """IDs of the lessons, each once, at most 100."""


class PreviewBlockerItem(ApiModel):
    """A blocker of the closed list, with the lessons it concerns."""

    code: PreviewBlocker
    """`lesson_not_open` (not billable, or charged already), `lesson_not_ended`, `payer_ambiguous` (the student has
    several payers in the CRM), `payer_missing` (billable without a stored payer: `resolve-payer`),
    `no_sevdesk_contact`, `manual_payer` (billed by hand), `prepaid_payer` (a credit account's lesson, settled to it) or
    `subject_without_part` (no sevDesk part for the subject)."""
    lesson_ids: list[uuid.UUID]
    """IDs of the lessons of the selection it concerns, by start."""

    @classmethod
    def from_model(cls, finding: Finding[PreviewBlocker]) -> Self:
        return cls(code=finding.code, lesson_ids=list(finding.lesson_ids))


class PreviewWarningItem(ApiModel):
    """A warning of the closed list, with the lessons it concerns; it blocks nothing."""

    code: PreviewWarning
    """`payer_changed`: the payer stored on the lesson is not the one the CRM resolves now. Creating keeps the stored
    payer; `POST /lessons/{lesson_id}/resolve-payer` takes the CRM's, and a new preview shows it."""
    lesson_ids: list[uuid.UUID]
    """IDs of the lessons of the selection it concerns, by start."""

    @classmethod
    def from_model(cls, finding: Finding[PreviewWarning]) -> Self:
        return cls(code=finding.code, lesson_ids=list(finding.lesson_ids))


class PlannedPositionResponse(ApiModel):
    """One lesson's position as it would be sent, its rate frozen."""

    lesson_id: uuid.UUID
    """ID of the lesson."""
    student_id: uuid.UUID
    """ID of the lesson's student."""
    part_name: str
    """The position's name: the sevDesk part's name for the subject, as sevDesk holds it now."""
    description: str
    """The position's text: the lesson's Berlin day and time, with the child's first name when the invoice holds
    several children."""
    minutes: int
    """The billed duration."""
    quantity: str
    """Hours as an exact decimal string (`1`, `0.75`, `1.5`): `minutes` / 60."""
    rate_cents_per_hour: int
    """The rate frozen on the position, in cents per hour."""
    rate_source: RateSource
    """Where the rate comes from: `lesson` (its own rate), `student` (the student's rate valid on the lesson's Berlin
    day) or `default`."""
    amount_cents: int
    """The position's amount in cents: `minutes // 15 * (rate_cents_per_hour // 4)`."""

    @classmethod
    def from_model(cls, position: PlannedPosition) -> Self:
        return cls(
            lesson_id=position.lesson_id,
            student_id=position.student_id,
            part_name=position.part_name,
            description=position.description,
            minutes=position.minutes,
            quantity=position.quantity,
            rate_cents_per_hour=position.rate_cents_per_hour,
            rate_source=RateSource(position.rate_source.value),
            amount_cents=position.amount_cents,
        )


class PlannedInvoiceResponse(ApiModel):
    """The invoice a create would send, texts as sevDesk receives them: sevDesk fills its `[%...%]` placeholders
    when it renders."""

    invoice_date: date
    """The Berlin day of the preview: a create on another day plans another invoice."""
    delivery_from: date
    """The first lesson's Berlin day."""
    delivery_until: date | None
    """The last lesson's Berlin day; `null` when every lesson falls on `delivery_from`."""
    header: str
    """The document title."""
    head_text: str
    """The text above the positions: the salutation and the thanks, as HTML."""
    foot_text: str
    """The text below the positions: the payment request with due date and invoice number, as HTML."""
    tax_text: str
    """The section 19 line sevDesk requires with tax rule 11."""
    time_to_pay_days: int
    """The payment term in days."""
    positions: list[PlannedPositionResponse]
    """One per lesson, by start."""
    total_cents: int
    """The sum of the positions' amounts, in cents."""

    @classmethod
    def from_model(cls, invoice: PlannedInvoice) -> Self:
        return cls(
            invoice_date=invoice.invoice_date,
            delivery_from=invoice.delivery_from,
            delivery_until=invoice.delivery_until,
            header=invoice.header,
            head_text=invoice.head_text,
            foot_text=invoice.foot_text,
            tax_text=invoice.tax_text,
            time_to_pay_days=invoice.time_to_pay_days,
            positions=[PlannedPositionResponse.from_model(position) for position in invoice.positions],
            total_cents=invoice.total_cents,
        )


class InvoicePreviewResponse(ApiModel):
    """What the selection would make: the planned invoice and its fingerprint, or every blocker at once."""

    lesson_ids: list[uuid.UUID]
    """IDs of the selection, by start: what a create sends with the fingerprint."""
    payer_id: uuid.UUID | None
    """ID of the lessons' stored payer, the invoice's recipient; `null` when no lesson has one."""
    payer_name: str | None
    """The payer's display name, as the CRM shows it; `null` without a payer."""
    blockers: list[PreviewBlockerItem]
    """Every blocker, in the order of the closed list; empty when the invoice can be created."""
    warnings: list[PreviewWarningItem]
    """Every warning; a warning blocks nothing."""
    invoice: PlannedInvoiceResponse | None
    """The planned invoice; `null` while a blocker is reported."""
    fingerprint: str | None
    """What the create compares to refuse an outdated preview: it changes with the payer, its sevDesk contact, any
    rate, duration, part name, text or date of the invoice. `null` while a blocker is reported."""

    @classmethod
    def from_model(cls, preview: InvoicePreview) -> Self:
        return cls(
            lesson_ids=list(preview.lesson_ids),
            payer_id=preview.payer_id,
            payer_name=preview.payer_name,
            blockers=[PreviewBlockerItem.from_model(finding) for finding in preview.blockers],
            warnings=[PreviewWarningItem.from_model(finding) for finding in preview.warnings],
            invoice=PlannedInvoiceResponse.from_model(preview.invoice) if preview.invoice is not None else None,
            fingerprint=preview.fingerprint,
        )


class InvoiceCreateRequest(InvoicePreviewRequest):
    """Body of `POST /invoices`: the selection of a preview without a blocker and that preview's fingerprint."""

    fingerprint: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    """The `fingerprint` of the preview of these lessons: a create whose selection would make another invoice now is
    `preview_outdated`."""


class InvoiceResponse(ApiModel):
    """An invoice of one payer as the knotum API stored it, with what sevDesk last reported."""

    id: uuid.UUID
    """ID of the invoice."""
    state: InvoiceState
    """`pending` (stored, the sevDesk call has no outcome yet), `created` (the draft exists in sevDesk), `failed`
    (sevDesk rejected it or it was never sent: its lessons are open again), `unknown` (the draft may exist: its
    lessons stay charged until a reconcile decides), `issued`, `cancelled` or `discarded`."""
    payer_id: uuid.UUID
    """ID of the payer, the invoice's recipient."""
    payer_name: str
    """The payer's name as the CRM shows it: first and last name of a person, or the company's name."""
    sevdesk_invoice_id: str | None
    """sevDesk's id of the invoice, for the link into sevDesk; `null` until the draft is known to exist."""
    sevdesk_number: str | None
    """sevDesk's invoice number; `null` until sevDesk assigns one, final once the invoice is issued."""
    kind: InvoiceKind
    """What the invoice bills: `lessons`, or `topup` - credit for a credit account, with no lesson."""
    prepaid_account_id: uuid.UUID | None
    """ID of the credit account a top-up adds credit to - its statement's section shows the top-up's use; `null` for
    `lessons`."""
    invoice_date: date
    """The invoice's date, a Berlin day."""
    delivery_from: date
    """The first lesson's Berlin day; a top-up's is the day of its draft."""
    delivery_until: date | None
    """The last lesson's Berlin day; `null` when every lesson falls on `delivery_from`, and for a top-up."""
    lesson_count: int
    """The invoice's lessons: its charges, voided ones included - a cancelled invoice still counts its lessons; 0 for a
    top-up."""
    topup_minutes: int | None
    """A top-up's positions' minutes summed - the credit bought, in minutes; `null` for `lessons`."""
    hours_total: str | None
    """A top-up's hours from its positions as the knotum API sent them, as an exact decimal string (`2`, `1.25`):
    `topup_minutes` / 60; `null` for `lessons`. A sum accepted from sevDesk (`accept-sevdesk-amount`) changes the
    credit, not these hours. The credit left in hours is the account's `hours_left`."""
    total_cents: int
    """The sum of the invoice's positions as the knotum API sent them, in cents."""
    sevdesk_total_cents: int | None
    """The gross sum sevDesk last reported (`sumGross`), in cents; `null` until read."""
    drift: bool
    """sevDesk's positions or a sum, gross or net, differ from what was sent, or could not be read back to prove them
    equal: the maintainer checks the draft in sevDesk. Never on an issued top-up: `sevdesk_amount_differs` takes its
    place."""
    sevdesk_amount_differs: bool
    """An issued top-up whose credit differs from the gross sum sevDesk last reported, or that has no credit:
    `accept-sevdesk-amount` books the sum sevDesk shows, except on a closed account. A top-up has none when sevDesk
    reported it with a sum of 0 or cancelled at first - a cancelled one is settled with `mark-cancelled` -, or when its
    account closed before the issue. `false` for any other invoice."""
    unpaid_over_14_days: bool
    """A top-up still owed - display state `open`, `partly_paid` or `overdue` - more than 14 days after its invoice
    date. `false` for any other invoice."""
    sevdesk_missing: bool
    """sevDesk's last read answered that it does not know the invoice: a draft deleted there waits for `discard`, an
    issued one for the maintainer. Nothing is voided by it; the next successful refresh clears it."""
    display_state: DisplayState
    """What the invoice shows, derived on every read: `pending`, `unknown`, `failed`, `cancelled` and `discarded` as
    its state; `draft` for `created`; once `issued`, from what sevDesk last reported - `paid` (status 1000, something
    paid), `overdue` (status 200 or 750, `due_on` before today in Berlin, something open; it wins over partly paid),
    `partly_paid` (status 750), `open` (status 200), and `needs_check` for anything else: more paid than the gross
    sum on status 200 or 750, or status 1000 with nothing paid (a cancellation not yet marked). `drift` stays a flag of
    its own."""
    paid_cents: int | None
    """What sevDesk last reported paid (`paidAmount`), in cents, a part payment included; `null` until a refresh read
    it."""
    open_cents: int | None
    """What is left to pay (`sumGross` minus `paidAmount`), in cents, while the display state is `open`,
    `partly_paid` or `overdue`; 0 when `paid`; `null` otherwise."""
    due_on: date | None
    """The day the invoice is due, as of the last refresh: sevDesk's invoice date plus its payment term (`timeToPay`),
    or plus 14 days while sevDesk reports none; `null` until a refresh read it."""
    created_at: AwareDatetime
    """When the invoice was stored."""

    @classmethod
    def from_model(cls, read: InvoiceRead) -> Self:
        invoice = read.invoice
        return cls(
            id=invoice.id,
            state=invoice.state,
            payer_id=invoice.payer_party_id,
            payer_name=read.payer_name,
            sevdesk_invoice_id=invoice.sevdesk_invoice_id,
            sevdesk_number=invoice.sevdesk_number,
            kind=invoice.kind,
            prepaid_account_id=invoice.prepaid_account_id,
            invoice_date=invoice.invoice_date,
            delivery_from=invoice.delivery_from,
            delivery_until=invoice.delivery_until,
            lesson_count=read.lesson_count,
            topup_minutes=read.topup_minutes,
            hours_total=read.hours_total,
            total_cents=invoice.total_cents,
            sevdesk_total_cents=invoice.sevdesk_total_cents,
            drift=invoice.drift,
            sevdesk_amount_differs=read.sevdesk_amount_differs,
            unpaid_over_14_days=read.unpaid_over_14_days,
            sevdesk_missing=invoice.sevdesk_missing,
            display_state=read.display_state,
            paid_cents=invoice.sevdesk_paid_cents,
            open_cents=read.open_cents,
            due_on=invoice.due_on,
            created_at=invoice.created_at,
        )


class InvoicePositionResponse(ApiModel):
    """A lesson of the invoice as its charge froze it at the create; a voided charge stays, with `voided_at`. On a
    top-up: a child's and subject's position as sent, with no lesson."""

    lesson_id: uuid.UUID | None
    """ID of the lesson; `null` on a top-up."""
    student_id: uuid.UUID
    """ID of the lesson's student when it was charged; on a top-up, the child the credit is bought for."""
    student_name: str
    """The student's name as the CRM shows it."""
    starts_at: AwareDatetime | None
    """When the lesson starts now: a charge stores no start. While the charge counts, the lesson cannot be edited;
    once it is voided - the invoice cancelled, discarded or failed - the lesson may move, and this shows the new start
    while `description` keeps the text that was sent. `null` on a top-up."""
    minutes: int
    """The lesson's minutes as charged; on a top-up, the minutes bought (whole hours, quarter hours in a remainder
    top-up)."""
    subject: str
    """The lesson's subject label (`Mathe`) now: a charge stores no subject, so after a void it may differ from what
    was sent, as `starts_at` may. On a top-up, the label as requested."""
    part_name: str
    """The position's name as sent: the sevDesk part's name."""
    description: str
    """The position's description as sent: the lesson's day and time; on a top-up, the prepayment's text."""
    amount_cents: int
    """The position's amount as frozen, in cents."""
    voided_at: AwareDatetime | None
    """When the charge stopped counting - the invoice failed, was discarded or cancelled; `null` while it counts, and
    always on a top-up, whose positions are never voided."""

    @classmethod
    def from_model(cls, position: InvoicePosition) -> Self:
        return cls(
            lesson_id=position.lesson_id,
            student_id=position.student_id,
            student_name=position.student_name,
            starts_at=position.starts_at,
            minutes=position.minutes,
            subject=position.subject,
            part_name=position.part_name,
            description=position.description,
            amount_cents=position.amount_cents,
            voided_at=position.voided_at,
        )


class InvoiceHistoryEntryResponse(ApiModel):
    """What happened to the invoice, as far as its stored columns say; no event log is kept."""

    event: InvoiceEvent
    """`created` (stored, `at`), `sent` (sevDesk's send time, `at`), `partly_paid` (`paid_cents`; sevDesk reports no
    day for a part payment), `paid` (sevDesk's payment day, `on`, and `paid_cents`), `overdue` (due on `on` and not
    paid since), `cancelled` or `discarded` (when its charges were voided, `at`)."""
    at: AwareDatetime | None
    """The instant of `created`, `sent`, `cancelled` and `discarded`; `null` for the others."""
    on: date | None
    """The Berlin day of `paid` (`null` when sevDesk reports none) and the due day of `overdue`; `null` for the
    others."""
    paid_cents: int | None
    """What sevDesk reports paid, in cents, on `partly_paid` and `paid`; `null` for the others."""

    @classmethod
    def from_model(cls, entry: HistoryEntry) -> Self:
        return cls(event=entry.event, at=entry.at, on=entry.on, paid_cents=entry.paid_cents)


class InvoiceDetailResponse(InvoiceResponse):
    """An invoice with its positions and its history."""

    positions: list[InvoicePositionResponse]
    """Every charge of the invoice by the lesson's start, voided ones included; a top-up's positions in the order they
    were sent."""
    history: list[InvoiceHistoryEntryResponse]
    """What its stored columns say, in this order: created, sent, partly paid, paid, overdue, cancelled or
    discarded."""

    @classmethod
    def from_detail(cls, detail: InvoiceDetail) -> Self:
        return cls(
            **InvoiceResponse.from_model(detail.read).model_dump(),
            positions=[InvoicePositionResponse.from_model(position) for position in detail.positions],
            history=[InvoiceHistoryEntryResponse.from_model(entry) for entry in detail.history],
        )


class InvoiceViewCounts(ApiModel):
    """The number of invoices in each view of `GET /invoices`: each equals that view's `total`."""

    all: int
    """Every invoice."""
    draft: int
    """The drafts (`created`)."""
    open: int
    """The display states `open`, `partly_paid` and `overdue`."""
    overdue: int
    """The display state `overdue`."""
    paid: int
    """The display state `paid`."""
    cancelled: int
    """The display states `cancelled` and `discarded`."""
    attention: int
    """What waits for a person: `pending`, `unknown`, `needs_check`, and a `created` or `issued` invoice with
    `drift` or `sevdesk_missing`."""


class InvoiceSummaryResponse(ApiModel):
    """The invoice list at a glance."""

    counts: InvoiceViewCounts
    """The number of invoices in each view."""
    open_cents: int
    """The sum of `open_cents` over the view `open` - the display states `open`, `partly_paid` and `overdue` - so a
    part payment counts by what is left to pay; in cents. An overpaid invoice is `needs_check`, in the view `attention`,
    and never lowers the sum."""
    refresh_succeeded_at: AwareDatetime | None
    """When the scheduled invoice refresh last succeeded (`GET /sync-status`'s `invoice_refresh`): how old the payment
    states are, at most. It runs once a day at 09:00 Berlin; `null` before the first run."""
    sending_enabled: bool
    """Whether the knotum API sends invoices (`BILLING__SEND_INVOICES`): `false` while it only creates drafts, so the
    admin labels its button "create", not "create and send"."""

    @classmethod
    def from_model(cls, summary: InvoiceSummary) -> Self:
        return cls(
            counts=InvoiceViewCounts(**{view.value: count for view, count in summary.counts.items()}),
            open_cents=summary.open_cents,
            refresh_succeeded_at=summary.refresh_succeeded_at,
            sending_enabled=summary.sending_enabled,
        )


class ReconcileCandidateResponse(ApiModel):
    """A sevDesk draft a reconcile considered, as sevDesk lists it."""

    sevdesk_invoice_id: str
    """sevDesk's id of the draft, for the link into sevDesk."""
    sevdesk_number: str | None
    """sevDesk's invoice number; `null` when it has none."""
    sevdesk_total_cents: int | None
    """Its gross sum (`sumGross`), in cents; `null` when sevDesk reports none."""
    sevdesk_created_at: AwareDatetime | None
    """When sevDesk created it; `null` when sevDesk reports no time."""

    @classmethod
    def from_model(cls, candidate: Candidate) -> Self:
        return cls(
            sevdesk_invoice_id=candidate.sevdesk_invoice_id,
            sevdesk_number=candidate.sevdesk_number,
            sevdesk_total_cents=candidate.sevdesk_total_cents,
            sevdesk_created_at=candidate.sevdesk_created_at,
        )


class InvoiceReconcileResponse(ApiModel):
    """An invoice as a reconcile left it, and the drafts it could not decide between."""

    invoice: InvoiceResponse
    """The invoice as stored after the reconcile: `created` with its draft, `failed`, or as it was."""
    candidates: list[ReconcileCandidateResponse]
    """While the invoice stays `pending` or `unknown`: every draft that may be its own - several that match, or ones
    that differ - for the maintainer to compare in sevDesk. Empty once it is `created` or `failed`."""

    @classmethod
    def from_model(cls, read: InvoiceRead, reconciled: Reconciled) -> Self:
        return cls(
            invoice=InvoiceResponse.from_model(read),
            candidates=[ReconcileCandidateResponse.from_model(candidate) for candidate in reconciled.candidates],
        )


class InvoiceRefreshResponse(ApiModel):
    """An invoice as a refresh read it from sevDesk, and what differs from what the knotum API sent."""

    invoice: InvoiceResponse
    """The invoice as stored after the refresh: `issued` once sevDesk reports it so, with the payment state sevDesk
    reports, `drift` set exactly when `differences` is not empty - or, when sevDesk does not know it, flagged
    `sevdesk_missing` with everything else as the last read left it."""
    differences: list[InvoiceDifference]
    """What differs: `sum` - sevDesk's `sumGross` or `sumNet` is not `total_cents`, or its positions' gross sums do not
    add up to it; `sumNet` alone differs when the tax was changed and the gross sum kept - and `positions` - the
    positions differ from the lessons charged in number, quantity, price or description. Empty when the draft is as it
    was sent."""

    @classmethod
    def from_model(cls, read: InvoiceRead, differences: Sequence[InvoiceDifference]) -> Self:
        return cls(invoice=InvoiceResponse.from_model(read), differences=list(differences))


class PlannedRequestResponse(ApiModel):
    """A request to sevDesk that was planned and not sent."""

    method: str
    """The HTTP method: `POST`."""
    url: str
    """The URL it would have gone to: sevDesk's `saveInvoice`."""
    body: dict[str, object]
    """The JSON body it would have carried: the invoice with its positions, as sevDesk receives it."""


class PlannedDraftResponse(ApiModel):
    """What a create in `dry_run` answers: the draft it would have created, with nothing stored and nothing sent."""

    lesson_ids: list[uuid.UUID]
    """IDs of the selection, by start."""
    payer_id: uuid.UUID
    """ID of the payer, the invoice's recipient."""
    invoice: PlannedInvoiceResponse
    """The planned invoice."""
    fingerprint: str
    """The fingerprint the create compared."""
    request: PlannedRequestResponse
    """The `saveInvoice` request it would have sent."""

    @classmethod
    def from_model(cls, draft: PlannedDraft) -> Self:
        body = draft.request.body
        assert isinstance(body, dict)
        return cls(
            lesson_ids=list(draft.lesson_ids),
            payer_id=draft.payer_id,
            invoice=PlannedInvoiceResponse.from_model(draft.invoice),
            fingerprint=draft.fingerprint,
            request=PlannedRequestResponse(method=draft.request.method, url=draft.request.url, body=body),
        )


def _distinct_pairs(positions: list[TopupPositionRequest]) -> list[TopupPositionRequest]:
    if len({(position.student_id, position.subject) for position in positions}) != len(positions):
        raise ValueError("Value must name each child and subject once")
    return positions


class TopupPositionRequest(ApiModel):
    """A top-up's position: a child of the credit account, a subject and the minutes bought."""

    student_id: uuid.UUID
    """ID of the child: one of the account read's `students`."""
    subject: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    """A subject's label, as `GET /subjects` lists it (`Mathe`)."""
    minutes: Annotated[int, Field(gt=0, multiple_of=15, le=MAX_TOPUP_MINUTES)]
    """The minutes bought: whole hours (a multiple of 60; 60 is "1 x"); quarter hours only in a remainder top-up,
    whose total equals the account's minus exactly."""

    @classmethod
    def from_model(cls, position: TopupRequest) -> Self:
        return cls(student_id=position.student_id, subject=position.subject, minutes=position.minutes)

    def as_request(self) -> TopupRequest:
        return TopupRequest(self.student_id, self.subject, self.minutes)


type TopupPositions = Annotated[
    list[TopupPositionRequest], Field(min_length=1, max_length=MAX_PAGE_LIMIT), AfterValidator(_distinct_pairs)
]


class TopupPreviewRequest(ApiModel):
    """Body of `POST /prepaid-accounts/{account_id}/topups/preview`: the positions, or none for the proposal."""

    positions: TopupPositions | None = None
    """One per child and subject, at most 100; leave it out for the proposal: the positions of the last top-up in
    whole hours, at today's rates."""


class TopupCreateRequest(ApiModel):
    """Body of `POST /prepaid-accounts/{account_id}/topups`: a preview's positions and its fingerprint."""

    positions: TopupPositions
    """The positions of the preview, one per child and subject."""
    fingerprint: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    """The `fingerprint` of the preview of these positions: a top-up that would differ now is `preview_outdated`."""


class PlannedTopupPositionResponse(ApiModel):
    """One child's and subject's position of a planned top-up, its rate frozen; it carries no date."""

    student_id: uuid.UUID
    """ID of the child."""
    subject: str
    """The subject's label as requested."""
    part_name: str
    """The position's name: the sevDesk part's name for the subject, as sevDesk holds it now."""
    description: str
    """The position's text: the prepayment, with the child's first name when the top-up holds several children."""
    minutes: int
    """The minutes bought."""
    quantity: str
    """Hours as an exact decimal string (`3`, `1.25`): `minutes` / 60."""
    rate_cents_per_hour: int
    """The child's rate on the draft's Berlin day, frozen on the position, in cents per hour."""
    rate_source: RateSource
    """Where the rate comes from: `student` (the child's rate valid on the draft's Berlin day) or `default`."""
    amount_cents: int
    """The position's amount in cents: `minutes // 15 * (rate_cents_per_hour // 4)`."""

    @classmethod
    def from_model(cls, position: PlannedTopupPosition) -> Self:
        return cls(
            student_id=position.student_id,
            subject=position.subject,
            part_name=position.part_name,
            description=position.description,
            minutes=position.minutes,
            quantity=position.quantity,
            rate_cents_per_hour=position.rate_cents_per_hour,
            rate_source=RateSource(position.rate_source.value),
            amount_cents=position.amount_cents,
        )


class PlannedTopupResponse(ApiModel):
    """The top-up invoice a create would send, texts as sevDesk receives them."""

    invoice_date: date
    """The Berlin day of the preview: a create on another day plans another top-up."""
    delivery_from: date
    """The day of the draft, as `invoice_date`."""
    delivery_until: None
    """Always `null`: a top-up has no delivery range."""
    header: str
    """The document title."""
    head_text: str
    """The text above the positions, as HTML."""
    foot_text: str
    """The text below the positions: the payment request with due date and invoice number, as HTML."""
    tax_text: str
    """The section 19 line sevDesk requires with tax rule 11."""
    time_to_pay_days: int
    """The payment term in days."""
    positions: list[PlannedTopupPositionResponse]
    """One per child and subject: by the child's first name, then the subject."""
    total_cents: int
    """The sum of the positions' amounts, in cents."""

    @classmethod
    def from_model(cls, invoice: PlannedTopup) -> Self:
        return cls(
            invoice_date=invoice.invoice_date,
            delivery_from=invoice.delivery_from,
            delivery_until=invoice.delivery_until,
            header=invoice.header,
            head_text=invoice.head_text,
            foot_text=invoice.foot_text,
            tax_text=invoice.tax_text,
            time_to_pay_days=invoice.time_to_pay_days,
            positions=[PlannedTopupPositionResponse.from_model(position) for position in invoice.positions],
            total_cents=invoice.total_cents,
        )


class TopupPreviewPosition(TopupPositionRequest):
    """A position of the preview as the create takes it back, with the child's name."""

    student_name: str
    """The child's name as the CRM shows it."""


class TopupPreviewResponse(ApiModel):
    """What a top-up would make: its positions, its sum beside the account's default top-up, and the planned invoice
    with its fingerprint - or its blockers."""

    account_id: uuid.UUID
    """ID of the credit account."""
    payer_id: uuid.UUID
    """ID of the account's payer, the invoice's recipient."""
    payer_name: str
    """The payer's display name, as the CRM shows it."""
    proposed: bool
    """`true` when the request named no positions: `positions` is the proposal - the children, subjects and
    minutes of the last top-up in whole hours, priced at today's rates; none without such a top-up."""
    positions: list[TopupPreviewPosition]
    """What a create sends back with the fingerprint: one per child and subject, by the child's first name, then the
    subject. Empty for a proposal without a last top-up."""
    total_cents: int
    """The positions priced at today's rates, in cents; 0 without positions."""
    default_topup_cents: int
    """The account's default top-up, shown beside the sum; it is never applied."""
    blockers: list[TopupBlocker]
    """Every blocker, in this order: `no_sevdesk_contact` (the payer has no sevDesk contact), `subject_without_part`
    (no sevDesk part for a position's subject). Empty when the top-up can be created."""
    invoice: PlannedTopupResponse | None
    """The planned top-up; `null` without positions or while a blocker is reported."""
    fingerprint: str | None
    """What the create compares to refuse an outdated preview: it changes with the payer, its sevDesk contact, any
    rate, minutes, part name, text or the day, and with any top-up of the account stored since - so one preview
    creates one top-up. `null` without an invoice."""

    @classmethod
    def from_model(cls, preview: TopupPreview) -> Self:
        return cls(
            account_id=preview.account_id,
            payer_id=preview.payer_id,
            payer_name=preview.payer_name,
            proposed=preview.proposed,
            positions=[
                TopupPreviewPosition(
                    student_id=position.student_id,
                    subject=position.subject,
                    minutes=position.minutes,
                    student_name=preview.student_names[position.student_id],
                )
                for position in preview.positions
            ],
            total_cents=preview.total_cents,
            default_topup_cents=preview.default_topup_cents,
            blockers=list(preview.blockers),
            invoice=PlannedTopupResponse.from_model(preview.invoice) if preview.invoice is not None else None,
            fingerprint=preview.fingerprint,
        )


class PlannedTopupDraftResponse(ApiModel):
    """What a top-up's create in `dry_run` answers: the draft it would have created, nothing stored or sent."""

    account_id: uuid.UUID
    """ID of the credit account."""
    payer_id: uuid.UUID
    """ID of the payer, the invoice's recipient."""
    invoice: PlannedTopupResponse
    """The planned top-up."""
    fingerprint: str
    """The fingerprint the create compared."""
    request: PlannedRequestResponse
    """The `saveInvoice` request it would have sent."""

    @classmethod
    def from_model(cls, draft: PlannedTopupDraft) -> Self:
        body = draft.request.body
        assert isinstance(body, dict)
        return cls(
            account_id=draft.account_id,
            payer_id=draft.payer_id,
            invoice=PlannedTopupResponse.from_model(draft.invoice),
            fingerprint=draft.fingerprint,
            request=PlannedRequestResponse(method=draft.request.method, url=draft.request.url, body=body),
        )


class PayerBlockStudent(ApiModel):
    """A student of a block."""

    id: uuid.UUID
    """ID of the student's party."""
    name: str
    """The student's display name, as the CRM shows it."""

    @classmethod
    def from_model(cls, student: BlockStudent) -> Self:
        return cls(id=student.id, name=student.name)


class PayerBlockResponse(ApiModel):
    """One payer's open lessons on one route - one invoice - or the open lessons of one student without a stored
    payer."""

    payer_id: uuid.UUID | None
    """ID of the lessons' stored payer; `null` for a block of lessons without one, which is `blocked` with
    `payer_missing` until `resolve-payer` stores their payer, and then joins that payer's block."""
    payer_name: str | None
    """The payer's display name, as the CRM shows it; `null` without a payer."""
    route: LessonRoute
    """How the lessons are billed: `invoice`, `manual` when the payer is billed by hand, or `prepaid` when they lie in
    the window of the payer's open credit account."""
    students: list[PayerBlockStudent]
    """The students of the block's lessons, by name."""
    lesson_ids: list[uuid.UUID]
    """IDs of the open lessons, by start: what `GET /billable-lessons?lesson_id=...` reads and
    `POST /invoices/preview` previews. A block may hold more than the 100 lessons these take at once: read it in
    parts, and bill one of the route `invoice` in parts too, each an invoice of its own."""
    lesson_count: int
    """The number of `lesson_ids`."""
    total_cents: int
    """The sum of the lessons' `amount_cents`, as `GET /billable-lessons` prices them."""
    next_lesson_on: date | None
    """The day in `Europe/Berlin` of the next `planned` lesson of any of the block's students that has not started;
    `null` without one."""
    until_next_lesson: date | None
    """The `until` to send to defer the block "until the next lesson": `next_lesson_on`, at the earliest tomorrow -
    a `PUT` with it on the day it was read is never refused. `null` without a next lesson or without a payer."""
    deferred_until: date | None
    """The `until` of the payer's deferral while it is active - also on a `manual` block, which stays `blocked`;
    `null` without one, and from its day on."""
    prepaid_account_id: uuid.UUID | None
    """ID of the open credit account a `prepaid` block is settled to; `null` on every other route."""
    state: BlockState
    """`blocked` on route `manual` or `prepaid`, deferred or not; on route `invoice`: `deferred` while the payer's
    deferral is active (its blockers are still listed), else `blocked` with a blocker, else `ready`."""
    blockers: list[PreviewBlockerItem]
    """The blockers of the invoice preview that need no sevDesk read, with their lessons: `payer_ambiguous`,
    `payer_missing`, `no_sevdesk_contact`, `manual_payer`, `prepaid_payer` or `subject_without_part`."""
    warnings: list[PreviewWarningItem]
    """The preview's warnings, with their lessons: `payer_changed`."""

    @classmethod
    def from_model(cls, block: PayerBlock) -> Self:
        return cls(
            payer_id=block.payer_id,
            payer_name=block.payer_name,
            route=block.route,
            students=[PayerBlockStudent.from_model(student) for student in block.students],
            lesson_ids=list(block.lesson_ids),
            lesson_count=block.lesson_count,
            total_cents=block.total_cents,
            next_lesson_on=block.next_lesson_on,
            until_next_lesson=block.until_next_lesson,
            deferred_until=block.deferred_until,
            prepaid_account_id=block.prepaid_account_id,
            state=block.state,
            blockers=[PreviewBlockerItem.from_model(finding) for finding in block.blockers],
            warnings=[PreviewWarningItem.from_model(finding) for finding in block.warnings],
        )


class PayerBlockSummaryResponse(ApiModel):
    """The numbers above the blocks. Every count counts blocks - one block is one invoice - except
    `unconfirmed_count`, which counts lessons."""

    ready_count: int
    """The `ready` blocks: what "Create all" creates."""
    ready_total_cents: int
    """The sum of the `ready` blocks' `total_cents`."""
    deferred_count: int
    """The `deferred` blocks."""
    deferred_total_cents: int
    """The sum of the `deferred` blocks' `total_cents`."""
    blocked_count: int
    """The `blocked` blocks."""
    unconfirmed_count: int
    """The lessons not confirmed yet: ended, and nobody decided their outcome (`ended=true&confirmed=false`)."""

    @classmethod
    def from_model(cls, summary: BlockSummary) -> Self:
        return cls(
            ready_count=summary.ready_count,
            ready_total_cents=summary.ready_total_cents,
            deferred_count=summary.deferred_count,
            deferred_total_cents=summary.deferred_total_cents,
            blocked_count=summary.blocked_count,
            unconfirmed_count=summary.unconfirmed_count,
        )


class PrepaidAccountCreateRequest(ApiModel):
    """Body of `POST /prepaid-accounts`: a credit account for a payer, from a day on. It starts at balance 0 - nothing
    is carried over from before."""

    payer_id: uuid.UUID
    """ID of the payer's party: a person or a company. Its account covers every student it pays for."""
    opened_on: date
    """The first day in `Europe/Berlin` whose lessons are settled to the account: on or after the day the payer's last
    account closed."""
    default_topup_cents: TopupCents | None = None
    """The family's usual top-up in cents, 1 to 500000; leaving it out takes 10000 (100 EUR)."""
    note: Note | None = None
    """Free-text note."""


class PrepaidAccountUpdateRequest(ApiModel):
    """Body of `PATCH /prepaid-accounts/{account_id}`: only the fields that are sent change; an empty body changes
    nothing. The window does not change here."""

    default_topup_cents: TopupCents | MISSING = MISSING
    """The family's usual top-up in cents, 1 to 500000."""
    note: Note | None | MISSING = MISSING
    """Free-text note; `null` clears it."""


class PrepaidAccountStudent(ApiModel):
    """A student whose lessons the account's payer pays for."""

    id: uuid.UUID
    """ID of the student's party."""
    name: str
    """The student's display name, as the CRM shows it."""

    @classmethod
    def from_model(cls, student: AccountStudent) -> Self:
        return cls(id=student.id, name=student.name)


class PrepaidAccountResponse(ApiModel):
    """A payer's credit account: credit is money, not hours. Its window is `[opened_on, closed_on)`; while it is open,
    a ticked lesson of the payer on or after `opened_on` is charged to it, not invoiced."""

    id: uuid.UUID
    """ID of the credit account."""
    payer_id: uuid.UUID
    """ID of the payer's party."""
    payer_name: str
    """The payer's display name, as the CRM shows it."""
    opened_on: date
    """The first day in `Europe/Berlin` of the window."""
    closed_on: date | None
    """The first day in `Europe/Berlin` after the window; `null` while the account is open."""
    default_topup_cents: int
    """The family's usual top-up in cents."""
    note: str | None
    """Free-text note."""
    balance_cents: int
    """The balance in cents, computed at the request and never stored: the account's credits that count (top-ups and
    adjustments not voided) minus its lessons' active charges. It may be negative: a tick is never refused for lack of
    credit."""
    students: list[PrepaidAccountStudent]
    """Every student whose payer the CRM resolves to the account's payer now, by name, then id: the children a
    top-up of the account accepts. A student with a second payer is not listed."""
    topup_pending: bool
    """A top-up of the account carries no credit yet: one in state `pending`, `created` or `unknown`. Its credit is
    posted by the refresh that first reads it issued with a sum; one that waits for `accept-sevdesk-amount` instead is
    not counted here."""
    low_credit: bool
    """The hint to remind the family of a top-up: the balance is one hour or less at the highest rate valid today in
    `Europe/Berlin` among `students` (the default rate for a student without one, and without students). Never while a
    top-up is pending, never on a closed account. No threshold is stored."""
    hours_left: str | None
    """The balance in hours at the rate `low_credit` uses, as an exact decimal string (`2`, `0.75`, `0`): whole
    quarter hours rounded down, so it never shows more than the balance pays. `null` when the balance is negative - the
    debt is `balance_cents`, in euros - or when that rate is 0. Computed at the request, never stored; `balance_cents`
    stays the account's money. A closed account shows `0` (`null` at a rate of 0): it closed at balance 0.
    `low_credit` compares the balance, not these hours, so `1` can come with `low_credit` false."""

    @classmethod
    def from_model(cls, read: PrepaidAccountRead) -> Self:
        account = read.account
        return cls(
            id=account.id,
            payer_id=account.payer_party_id,
            payer_name=read.payer_name,
            opened_on=account.opened_on,
            closed_on=account.closed_on,
            default_topup_cents=account.default_topup_cents,
            note=account.note,
            balance_cents=read.balance_cents,
            students=[PrepaidAccountStudent.from_model(student) for student in read.students],
            topup_pending=read.topup_pending,
            low_credit=read.low_credit,
            hours_left=read.hours_left,
        )


class PrepaidSettlementResponse(PrepaidAccountResponse):
    """A credit account after a write that charges lessons to it - opening it, or settling it - with the lessons that
    write charged."""

    charged_lesson_ids: list[uuid.UUID]
    """IDs of the lessons this request charged to the account, by start: lessons in its window that were ticked and
    had no active charge. Empty when there were none; a second request charges none."""

    @classmethod
    def from_settlement(cls, read: PrepaidAccountRead, charged_lesson_ids: Sequence[uuid.UUID]) -> Self:
        return cls(**dict(PrepaidAccountResponse.from_model(read)), charged_lesson_ids=list(charged_lesson_ids))


class PrepaidAdjustmentRequest(ApiModel):
    """Body of `POST /prepaid-accounts/{account_id}/entries`: an adjustment, the one way to correct a balance by hand.
    A top-up invoice written by hand in sevDesk is entered as an adjustment that names it in the note."""

    amount_cents: AdjustmentCents
    """The correction in cents, with its sign: positive credits the account, negative debits it; never 0."""
    note: Note
    """Why the balance is corrected; mandatory."""
    effective_on: date | None = None
    """The day in `Europe/Berlin` the adjustment counts from, which places it in the statement; leaving it out takes
    today."""


class PrepaidEntryVoidRequest(ApiModel):
    """Body of `POST /prepaid-accounts/{account_id}/entries/{entry_id}/void`."""

    reason: Note
    """Why the adjustment is voided; stored on it and shown with the voided rows of the statement."""


class PrepaidEntryResponse(ApiModel):
    """A credit entry of an account: a top-up's credit or an adjustment. It is never deleted; a void stops it
    counting and the row stays."""

    id: uuid.UUID
    """ID of the credit entry."""
    account_id: uuid.UUID
    """ID of its credit account."""
    kind: PrepaidEntryKind
    """`topup`: the credit of a top-up invoice; `adjustment`: a correction by hand with its note."""
    amount_cents: int
    """The credit in cents: above 0 for a top-up, either sign for an adjustment."""
    effective_on: date
    """The day in `Europe/Berlin` the entry counts from."""
    invoice_id: uuid.UUID | None
    """The top-up invoice; `null` for an adjustment."""
    note: str | None
    """An adjustment's note."""
    created_at: datetime
    """When the entry was posted."""
    voided_at: datetime | None
    """When the entry stopped counting; `null` while it counts."""
    void_reason: str | None
    """Why it was voided."""

    @classmethod
    def from_model(cls, entry: PrepaidEntry) -> Self:
        return cls(
            id=entry.id,
            account_id=entry.prepaid_account_id,
            kind=entry.kind,
            amount_cents=entry.amount_cents,
            effective_on=entry.effective_on,
            invoice_id=entry.invoice_id,
            note=entry.note,
            created_at=entry.created_at,
            voided_at=entry.voided_at,
            void_reason=entry.void_reason,
        )


class PrepaidStatementRow(ApiModel):
    """One row of a statement: a credit entry or a lesson's charge, with the balance after it."""

    kind: StatementRowKind
    """`topup`, `adjustment` or `lesson`."""
    id: uuid.UUID
    """ID of the credit entry, or of the lesson's charge. An adjustment's is the `entry_id` its void takes."""
    day: date
    """The day in `Europe/Berlin` that places the row: an entry's `effective_on`, a lesson's day. A voided lesson
    row takes its lesson's current day, start and subject: a charge stores none; it counts nothing."""
    amount_cents: int
    """Signed: a credit entry's amount as posted, a lesson's charge negated."""
    balance_cents: int
    """The running balance after the row. A voided row counts nothing: its balance is the one before it."""
    created_at: datetime
    """When the row was posted; it orders the rows of one day after their kind."""
    voided_at: datetime | None
    """When the row stopped counting; `null` while it counts. Voided rows show only with `include_voided`."""
    void_reason: str | None
    """Why it was voided."""
    note: str | None
    """An adjustment's note."""
    invoice_id: uuid.UUID | None
    """A top-up's invoice."""
    invoice_number: str | None
    """A top-up's sevDesk invoice number, once sevDesk gave it one."""
    invoice_display_state: DisplayState | None
    """A top-up's payment badge: its invoice's `display_state` today in `Europe/Berlin` - `paid` (sevDesk's status
    1000) and `partly_paid` (750) among them; `null` for an adjustment and a lesson."""
    unpaid_over_14_days: bool
    """A top-up still owed more than 14 days after its invoice date; `false` for any other row."""
    lesson_id: uuid.UUID | None
    """A lesson row's lesson."""
    student_id: uuid.UUID | None
    """A lesson row's student, as charged."""
    student_name: str | None
    """The student's display name, as the CRM shows it."""
    subject: str | None
    """A lesson row's subject label."""
    starts_at: datetime | None
    """When the lesson starts."""
    minutes: int | None
    """The minutes charged."""
    rate_cents_per_hour: int | None
    """The rate charged, frozen at the charge."""

    @classmethod
    def from_model(cls, row: StatementRow) -> Self:
        return cls(
            kind=row.kind,
            id=row.id,
            day=row.day,
            amount_cents=row.amount_cents,
            balance_cents=row.balance_cents,
            created_at=row.created_at,
            voided_at=row.voided_at,
            void_reason=row.void_reason,
            note=row.note,
            invoice_id=row.invoice_id,
            invoice_number=row.invoice_number,
            invoice_display_state=row.invoice_display_state,
            unpaid_over_14_days=row.unpaid_over_14_days,
            lesson_id=row.lesson_id,
            student_id=row.student_id,
            student_name=row.student_name,
            subject=row.subject,
            starts_at=row.starts_at,
            minutes=row.minutes,
            rate_cents_per_hour=row.rate_cents_per_hour,
        )


class PrepaidStatementChild(ApiModel):
    """One child's lessons in a section: the active charges only."""

    student_id: uuid.UUID
    """ID of the student's party."""
    student_name: str
    """The student's display name, as the CRM shows it."""
    lesson_count: int
    """How many lessons were charged."""
    minutes: int
    """Their minutes."""
    amount_cents: int
    """What they cost, in cents (positive)."""

    @classmethod
    def from_model(cls, child: ChildLessons) -> Self:
        return cls(
            student_id=child.student_id,
            student_name=child.student_name,
            lesson_count=child.lesson_count,
            minutes=child.minutes,
            amount_cents=child.amount_cents,
        )


class PrepaidStatementSection(ApiModel):
    """A section of a statement: started by a top-up, or the rows before the first one."""

    carry_over_cents: int
    """The balance before the section: the remainder of the one before, negative included; 0 for the first."""
    topup: PrepaidStatementRow | None
    """The top-up that starts the section; `null` for the rows before the first top-up when one of them is active. A
    voided top-up starts no section."""
    rows: list[PrepaidStatementRow]
    """The section's other rows: by day, credits before lessons on the same day, then by when they were posted. The
    first section's may begin with voided rows that come before its top-up."""
    children: list[PrepaidStatementChild]
    """The lessons per child in this section, by name: the same with and without voided rows."""
    remainder_cents: int
    """The balance after the section's last row: the next section's carry-over."""

    @classmethod
    def from_model(cls, section: StatementSection) -> Self:
        return cls(
            carry_over_cents=section.carry_over_cents,
            topup=None if section.topup is None else PrepaidStatementRow.from_model(section.topup),
            rows=[PrepaidStatementRow.from_model(row) for row in section.rows],
            children=[PrepaidStatementChild.from_model(child) for child in section.children],
            remainder_cents=section.remainder_cents,
        )


class PrepaidStatementResponse(ApiModel):
    """A credit account's statement: its rows with a running balance, in sections started by each top-up. Computed at
    the request; nothing of it is stored."""

    account_id: uuid.UUID
    """ID of the credit account."""
    balance_cents: int
    """The balance after the last row: the account's balance, as its read shows it."""
    sections: list[PrepaidStatementSection]
    """Oldest first; empty for an account without rows."""

    @classmethod
    def from_model(cls, statement: Statement) -> Self:
        return cls(
            account_id=statement.account.id,
            balance_cents=statement.balance_cents,
            sections=[PrepaidStatementSection.from_model(section) for section in statement.sections],
        )
