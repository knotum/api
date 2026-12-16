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
    RateNotQuarterHourError,
    UnknownStudentError,
)

from .params import LESSON_LOCATION, LessonId, LessonListQuery
from .schemas import (
    CancellationPreview,
    CancellationPreviewRequest,
    CancellationRequest,
    LessonCreateRequest,
    LessonResponse,
    LessonUpdateRequest,
)

# There is no delete route (money rule 14): "remove" is the status `not_held`.
router = APIRouter(prefix="/lessons")


@router.get("", dependencies=[require_scopes(Scope.BILLING_READ)])
async def list_lessons(params: LessonListQuery, session: DBSession) -> Page[LessonResponse]:
    """List lessons by start. `from` and `to` are days in `Europe/Berlin`, both included."""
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
        now=datetime.now(UTC),
    )
    reads = await lessons_service.lesson_reads(session, lessons)
    return Page.of([LessonResponse.from_model(read) for read in reads], total=total, params=params)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_scopes(Scope.BILLING_WRITE)],
    responses=error_responses(UnknownStudentError, RateNotQuarterHourError, LessonAlreadyExistsError),
)
async def create_lesson(request: LessonCreateRequest, response: Response, session: DBSession) -> LessonResponse:
    """Add a lesson by hand. It starts `planned` - tick it with `PATCH` - or, with `status` `held`, ticked at once.
    The `Location` header points to it."""
    lesson = await lessons_service.create_lesson(session, decided=True, **request.model_dump())
    response.headers["Location"] = LESSON_LOCATION.format(lesson_id=lesson.id)
    return LessonResponse.from_model(await lessons_service.lesson_read(session, lesson))


@router.get(
    "/{lesson_id}",
    dependencies=[require_scopes(Scope.BILLING_READ)],
    responses=error_responses(LessonNotFoundError),
)
async def get_lesson(lesson_id: LessonId, session: DBSession) -> LessonResponse:
    """Read a lesson."""
    lesson = await lessons_service.get_lesson(session, lesson_id)
    return LessonResponse.from_model(await lessons_service.lesson_read(session, lesson))


@router.patch(
    "/{lesson_id}",
    dependencies=[require_scopes(Scope.BILLING_WRITE)],
    responses=error_responses(
        LessonNotFoundError,
        UnknownStudentError,
        RateNotQuarterHourError,
        LessonNotBillableError,
        LessonAlreadyExistsError,
        LessonChargedError,
    ),
)
async def update_lesson(lesson_id: LessonId, request: LessonUpdateRequest, session: DBSession) -> LessonResponse:
    """Change a lesson: tick it (`status: held`), switch `billable`, or correct its data.

    Only the fields that are sent change; an empty body changes nothing. A `status` other than `planned`, or a
    `billable`, confirms the lesson even when unchanged; `planned` takes the confirmation back. A lesson charged on an
    invoice cannot be changed until its invoice is discarded or cancelled.
    """
    lesson = await lessons_service.update_lesson(session, lesson_id, decided=True, **request.model_dump())
    return LessonResponse.from_model(await lessons_service.lesson_read(session, lesson))


@router.put(
    "/{lesson_id}/cancellation",
    dependencies=[require_scopes(Scope.BILLING_WRITE)],
    responses=error_responses(LessonNotFoundError, LessonChargedError),
)
async def record_cancellation(lesson_id: LessonId, request: CancellationRequest, session: DBSession) -> LessonResponse:
    """Record a cancellation: who cancelled, when, through which channel and the reason given, with the status and
    `billable`, in one write. It confirms the lesson. `billable` is what is sent - a late cancellation or a no-show is
    never billable by itself. Recording the same cancellation again changes nothing; setting the status through
    `PATCH` takes it back. A lesson charged on an invoice cannot be changed until its invoice is discarded or
    cancelled.

    A `cancelled` lesson whose appointment is in the lesson calendar gets the category `Abgesagt` there, shortly
    after and keeping its other categories; no other cancellation writes to the calendar. Taking the cancellation
    back leaves the category, which is removed in Outlook. Until then the calendar import flags a lesson set to
    `held`, or set to `planned` with a note, its own rate or another start or length than its appointment; one set
    back to `planned` as the import made it is not flagged."""
    lesson = await lessons_service.record_cancellation(session, lesson_id, **request.model_dump())
    return LessonResponse.from_model(await lessons_service.lesson_read(session, lesson))


@router.post(
    "/{lesson_id}/cancellation/preview",
    dependencies=[require_scopes(Scope.BILLING_READ)],
    responses=error_responses(LessonNotFoundError),
)
async def preview_cancellation(
    lesson_id: LessonId, request: CancellationPreviewRequest, session: DBSession
) -> CancellationPreview:
    """What a cancellation would show before it is saved: `minutes_before` and the 24-hour suggestion. Stores
    nothing."""
    minutes = await lessons_service.preview_cancellation(session, lesson_id, cancelled_at=request.cancelled_at)
    suggested = lessons_service.suggestion(request.kind, minutes)
    return CancellationPreview(
        minutes_before=minutes, notice=suggested.notice, suggest_billable=suggested.suggest_billable
    )
