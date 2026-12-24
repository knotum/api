from datetime import UTC, datetime

from fastapi import APIRouter, Response, status

from app.api.v1.common import DBSession, Page, error_responses
from app.core.auth import Scope, require_scopes
from app.services.billing import lessons as lessons_service
from app.services.billing.errors import (
    LessonAlreadyExistsError,
    LessonChargedError,
    LessonNotBillableError,
    LessonNotFoundError,
    LessonNotStartedError,
    PrepaidAccountClosedError,
    RateNotQuarterHourError,
    UnknownStudentError,
)

from .params import LESSON_LOCATION, BillingConfig, Charger, LessonId, LessonListQuery
from .schemas import (
    CancellationPreview,
    CancellationPreviewRequest,
    CancellationRequest,
    LessonCreateRequest,
    LessonQuote,
    LessonQuoteRequest,
    LessonResponse,
    LessonUpdateRequest,
)

# There is no delete route (money rule 14): "remove" is the status `not_held`.
router = APIRouter(prefix="/lessons")


@router.get("", dependencies=[require_scopes(Scope.BILLING_READ)])
async def list_lessons(params: LessonListQuery, session: DBSession, settings: BillingConfig) -> Page[LessonResponse]:
    """List lessons by start, each priced at the time of the request. `from` and `to` are days in `Europe/Berlin`,
    both included."""
    lessons, total = await lessons_service.list_lessons(
        session,
        limit=params.limit,
        offset=params.offset,
        from_day=params.from_,
        to_day=params.to,
        student_id=params.student_id,
        status=params.status,
        payer_id=params.payer_id,
        billable=params.billable,
        ended=params.ended,
        confirmed=params.confirmed,
        holdable=params.holdable,
        now=datetime.now(UTC),
    )
    reads = await lessons_service.lesson_reads(
        session, lessons, default_cents_per_hour=settings.default_rate_cents_per_hour
    )
    return Page.of([LessonResponse.from_model(read) for read in reads], total=total, params=params)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses=error_responses(
        UnknownStudentError, RateNotQuarterHourError, LessonNotStartedError, LessonAlreadyExistsError
    ),
)
async def create_lesson(
    request: LessonCreateRequest, response: Response, session: DBSession, settings: BillingConfig, charging: Charger
) -> LessonResponse:
    """Add a lesson by hand. It starts `planned` - tick it with `PATCH` - or, with `status` `held`, ticked at once:
    a ticked lesson that routes to `prepaid` is charged to its payer's credit account. A lesson can be `held` only
    from 30 minutes before its start: one that starts later is `lesson_not_started`. The `Location` header points to
    it."""
    lesson = await lessons_service.create_lesson(
        session, decided=True, now=datetime.now(UTC), charging=charging, **request.model_dump()
    )
    response.headers["Location"] = LESSON_LOCATION.format(lesson_id=lesson.id)
    return LessonResponse.from_model(
        await lessons_service.lesson_read(session, lesson, default_cents_per_hour=settings.default_rate_cents_per_hour)
    )


@router.get(
    "/{lesson_id}",
    dependencies=[require_scopes(Scope.BILLING_READ)],
    responses=error_responses(LessonNotFoundError),
)
async def get_lesson(lesson_id: LessonId, session: DBSession, settings: BillingConfig) -> LessonResponse:
    """Read a lesson, with the price, the route and the active charge it has at the time of the request."""
    lesson = await lessons_service.get_lesson(session, lesson_id)
    return LessonResponse.from_model(
        await lessons_service.lesson_read(session, lesson, default_cents_per_hour=settings.default_rate_cents_per_hour)
    )


@router.patch(
    "/{lesson_id}",
    responses=error_responses(
        LessonNotFoundError,
        UnknownStudentError,
        RateNotQuarterHourError,
        LessonNotBillableError,
        LessonNotStartedError,
        LessonAlreadyExistsError,
        LessonChargedError,
        PrepaidAccountClosedError,
    ),
)
async def update_lesson(
    lesson_id: LessonId, request: LessonUpdateRequest, session: DBSession, settings: BillingConfig, charging: Charger
) -> LessonResponse:
    """Change a lesson: tick it (`status: held`), switch `billable`, or correct its data.

    Only the fields that are sent change; an empty body changes nothing. A `status` other than `planned`, or a
    `billable`, confirms the lesson even when unchanged; `planned` takes the confirmation back. A lesson charged on an
    invoice cannot be changed until its invoice is discarded or cancelled.

    A lesson can be `held` only from 30 minutes before its start: a change that leaves it `held` with a later start -
    the tick, a move ahead, any other change of such a lesson - is `lesson_not_started`. Setting `planned`,
    `cancelled` or `not_held`, and the cancellation route, are never refused for the time.

    A billable lesson that routes to `prepaid` is charged to its payer's credit account, never refused for lack of
    credit, and its charge follows a correction: new minutes keep the charge's rate, a new student, day or own rate
    takes the rate valid now, and a lesson no longer billable or routed elsewhere has its charge voided. A charge on a
    closed credit account is frozen: a change that would void, rebook or re-rate it is `prepaid_account_closed`.
    """
    lesson = await lessons_service.update_lesson(
        session, lesson_id, decided=True, now=datetime.now(UTC), charging=charging, **request.model_dump()
    )
    return LessonResponse.from_model(
        await lessons_service.lesson_read(session, lesson, default_cents_per_hour=settings.default_rate_cents_per_hour)
    )


@router.put(
    "/{lesson_id}/cancellation",
    responses=error_responses(LessonNotFoundError, LessonChargedError, PrepaidAccountClosedError),
)
async def record_cancellation(
    lesson_id: LessonId, request: CancellationRequest, session: DBSession, settings: BillingConfig, charging: Charger
) -> LessonResponse:
    """Record a cancellation: who cancelled, when, through which channel and the reason given, with the status and
    `billable`, in one write. It confirms the lesson. `billable` is what is sent - a late cancellation or a no-show is
    never billable by itself, and a billable one that routes to `prepaid` is charged to the credit account like any
    lesson. Recording the same cancellation again changes nothing; setting the status through `PATCH` takes it back.
    A lesson charged on an invoice cannot be changed until its invoice is discarded or cancelled, and a change that
    would void, rebook or re-rate a charge on a closed credit account is `prepaid_account_closed`.

    A `cancelled` lesson whose appointment is in the lesson calendar gets the category `Abgesagt` there, shortly
    after and keeping its other categories; no other cancellation writes to the calendar. Taking the cancellation
    back leaves the category, which is removed in Outlook. Until then the calendar import flags the lesson,
    set to `held` or to `planned`, and never cancels it again; dismissing the event acknowledges it."""
    lesson = await lessons_service.record_cancellation(session, lesson_id, charging=charging, **request.model_dump())
    return LessonResponse.from_model(
        await lessons_service.lesson_read(session, lesson, default_cents_per_hour=settings.default_rate_cents_per_hour)
    )


@router.post(
    "/{lesson_id}/cancellation/preview",
    dependencies=[require_scopes(Scope.BILLING_READ)],
    responses=error_responses(LessonNotFoundError),
)
async def preview_cancellation(
    lesson_id: LessonId, request: CancellationPreviewRequest, session: DBSession, settings: BillingConfig
) -> CancellationPreview:
    """What a cancellation would show before it is saved: the lesson's amount, `minutes_before` and the 24-hour
    suggestion. Stores nothing."""
    minutes, price = await lessons_service.preview_cancellation(
        session,
        lesson_id,
        cancelled_at=request.cancelled_at,
        default_cents_per_hour=settings.default_rate_cents_per_hour,
    )
    suggested = lessons_service.suggestion(request.kind, minutes)
    return CancellationPreview(
        amount_cents=price.amount_cents,
        minutes_before=minutes,
        notice=suggested.notice,
        suggest_billable=suggested.suggest_billable,
    )


# A quote stores nothing, so it reads (`billing:read`), though a `POST`: its body is a lesson or an edit not yet saved.
@router.post(
    "/quote",
    dependencies=[require_scopes(Scope.BILLING_READ)],
    responses=error_responses(
        LessonNotFoundError,
        UnknownStudentError,
        RateNotQuarterHourError,
        LessonChargedError,
        PrepaidAccountClosedError,
    ),
)
async def quote_lesson(request: LessonQuoteRequest, session: DBSession, settings: BillingConfig) -> LessonQuote:
    """What a lesson would have, were it added now: its rate with its source, its amount, the payer as the CRM
    resolves it now, its route - through the rules of the lesson reads and the invoice preview - and whether it could
    be `held` now. Stores nothing and calls no sevDesk. The amount is shown, never sent back: an own rate is the only
    override.

    With `lesson_id` it answers what `PATCH /lessons/{lesson_id}` with the same values would leave that lesson at: a
    lesson charged to a credit account keeps the charge's rate for new minutes and takes the rate valid now for a new
    student, day or own rate. A change the `PATCH` would refuse is refused alike: `lesson_charged` for a lesson charged
    on an invoice, `prepaid_account_closed` for one charged on a closed credit account; without a change such a lesson
    answers the price frozen on its charge. Two refusals are the `PATCH`'s alone, and the quote answers a price: a start
    at which the student already has a lesson (`lesson_already_exists`), and a `held` lesson that starts more than 30
    minutes ahead (`lesson_not_started`), which `holdable` `false` shows."""
    quote = await lessons_service.quote_lesson(
        session,
        default_cents_per_hour=settings.default_rate_cents_per_hour,
        now=datetime.now(UTC),
        **request.model_dump(),
    )
    return LessonQuote.from_model(quote)
