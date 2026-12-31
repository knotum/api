"""Domain errors of the billing services: the closed catalog of the billing spec ("Error catalog").

Each class derives from a category of the taxonomy in ``app/core/errors.py``, which decides its HTTP status, and
gets its ``code`` from the class name. A slice adds the catalog classes it raises first; none is added beyond the
catalog. No message repeats a name, a calendar title or a sevDesk id.
"""

from app.core.errors import ConflictError, DomainValidationError, NotFoundError, UpstreamError


class LessonNotFoundError(NotFoundError):
    """No lesson exists for the requested lesson_id."""

    message = "Lesson not found"


class LessonAlreadyExistsError(ConflictError):
    """The student already has a lesson starting at this instant (``uq_lesson_student_start``)."""

    message = "The student already has a lesson at this start"


class LessonChargedError(ConflictError):
    """The lesson has an active charge on an invoice, so it cannot be edited: the invoice is discarded or cancelled
    first, which voids the charge (billing spec, "A lesson's life"). A create naming a lesson with any active charge -
    on an invoice, charged before it or by another create meanwhile, or on a credit account - answers it as well,
    before anything is stored or sent. A charge on a closed credit account is ``PrepaidAccountClosedError``."""

    message = "The lesson has an active charge"


class PrepaidAccountClosedError(ConflictError):
    """The write would change what a closed credit account holds: an edit of a lesson charged on it that would void,
    rebook or re-rate the charge, an adjustment or the void of one, a top-up - at its preview already -, and a rebook
    or a void of a top-up's credit. An account closes at balance 0 and stays there (billing spec, "Credit accounts",
    decision S). Nothing was changed."""

    message = "The credit account is closed"


class RateNotFoundError(NotFoundError):
    """The student has no rate taking effect on the requested day."""

    message = "Rate not found"


class CalendarAliasNotFoundError(NotFoundError):
    """No calendar alias exists for the requested alias_id."""

    message = "Calendar alias not found"


class CalendarAliasAlreadyExistsError(ConflictError):
    """An alias for the same normalised calendar name exists: one name maps to one student. It is removed before
    another one is stored."""

    message = "An alias for this calendar name already exists"


class CalendarEventNotFoundError(NotFoundError):
    """No calendar occurrence exists for the requested event_id."""

    message = "Calendar event not found"


class CalendarEventAlreadyAssignedError(ConflictError):
    """The calendar occurrence has a lesson already: it was assigned, or the import matched it."""

    message = "The calendar event already has a lesson"


class SubjectPartChangedError(ConflictError):
    """The subject's sevDesk part is not the one the request expected: it was linked, changed or unlinked meanwhile.
    Nothing was changed (billing spec, "Subjects and their parts")."""

    message = "The subject's sevDesk part was changed meanwhile"


class SevdeskPartUnknownError(DomainValidationError):
    """The confirmed sevDesk account lists no such part, so no subject is linked to it."""

    message = "The sevDesk account has no such part"


class SevdeskContactAlreadyLinkedError(ConflictError):
    """The sevDesk contact is linked to another party, or the party to another contact: a party has at most one
    contact and a contact one party (``ext.sevdesk_contact``). A link is removed before another one is made."""

    message = "The party or the sevDesk contact is already linked"


class UnknownStudentError(DomainValidationError):
    """A party named as a student holds no student role. A body reference that names no party at all is one too
    (422, not 404); a party in a path that does not exist is the CRM's ``PartyNotFoundError``."""

    message = "Unknown student"


class RateNotQuarterHourError(DomainValidationError):
    """A rate breaks rule G: cents per hour must be 0 or more and divisible by 4, so every quarter hour is a whole
    cent (billing spec, decision G and PD3)."""

    message = "A rate must be at least 0 cents per hour and divisible by 4"


class LessonNotBillableError(DomainValidationError):
    """``billable`` was set on a lesson that is ``planned`` or ``not_held``; only ``held`` and ``cancelled`` can be
    billable."""

    message = "Only a held or cancelled lesson can be billable"


class LessonNotStartedError(DomainValidationError):
    """A person's write would leave a lesson ``held`` while it starts more than 30 minutes (``HELD_WINDOW``) after the
    request: ``POST /lessons`` with ``held``, a tick, a ``held`` lesson moved ahead, or another change of a ``held``
    lesson that starts that late (billing spec, decision AO). Nothing was stored or charged. A cancellation is never
    refused for its time."""

    message = "A lesson can be held only from 30 minutes before its start"


class CalendarEventNotAssignableError(DomainValidationError):
    """The calendar occurrence cannot become a lesson by assignment: its start is not on a whole minute, and a lesson
    there would stand beside one at the whole minute (``uq_lesson_student_start``). Nothing rounds a time; such a
    lesson is added by hand."""

    message = "The calendar event cannot become a lesson: its start is not on a whole minute"


class InvoiceNotPayableError(NotFoundError):
    """No invoice with this number can be paid: there is none, or it is a draft, a cancellation or another document
    than an invoice (a dunning letter), or a cancelled original. The answer never says which (billing spec,
    "Payment-request lookup")."""

    message = "No payable invoice has this number"


class SevdeskUnavailableError(UpstreamError):
    """sevDesk could not be read: a read failed or was rejected - its own throttle (429) included - or answered
    something the knotum API does not accept. Nothing was changed. The instance message names the integration error's
    class or the case, never a name, a customer number or a sevDesk id."""

    message = "sevDesk could not be read"


class SevdeskRefusedError(UpstreamError):
    """The knotum API refused to use sevDesk: the configuration was refused - no token, mode or allowlist - or the
    account could not be confirmed by the identity check, whose read may have failed. Nothing but the identity read
    was sent."""

    message = "The knotum API refused to use sevDesk: the configuration or the account could not be confirmed"


class CalendarUnavailableError(UpstreamError):
    """The lesson calendar could not be read - refused, unconfirmed, failed or not configured; nothing was imported.
    The instance message names the integration error's class, never a name, a title or a mailbox."""

    message = "The lesson calendar could not be read"


class MixedPayersError(DomainValidationError):
    """The lessons named for one invoice have more than one stored payer (billing spec, decision C): an invoice is
    one payer's. A top-up's child for whom the CRM does not resolve the account's payer now - another payer's, one with
    a second payer, a person without the student role - answers it too (SFP-2a). The message names no party."""

    message = "The lessons or positions do not all belong to the payer billed"


class DeferralNotAfterTodayError(DomainValidationError):
    """A deferral's ``until`` is not after the Berlin day of the request (billing spec, decision AB): a block is held
    back until a day to come. A block's ``until_next_lesson`` is at the earliest tomorrow, so a ``PUT`` with it on the
    day it was read is never refused."""

    message = "A deferral must end on a day after today"


class PrepaidAccountNotFoundError(NotFoundError):
    """No credit account exists for the requested account_id."""

    message = "Credit account not found"


class PrepaidAccountAlreadyOpenError(ConflictError):
    """The payer has an open credit account already: one payer has one open account at a time
    (``uq_prepaid_account_payer_open``), and none is marked as billed by hand while it has one (billing spec, "Credit
    accounts")."""

    message = "The payer already has an open credit account"


class PayerBilledByHandError(ConflictError):
    """A credit account would open for a payer marked as billed by hand (PD5): a payer is one or the other (billing
    spec, "Credit accounts"). Clearing the mark first is always possible."""

    message = "The payer is billed by hand"


class PrepaidAccountStartsBeforeLastCloseError(ConflictError):
    """A new credit account would open before the day the payer's last account closed: a new account starts on or
    after the last ``closed_on``, so no two windows overlap (billing spec, "Credit accounts")."""

    message = "A new credit account must start on or after the day the last one closed"


class PrepaidAccountNotSettledError(ConflictError):
    """A credit account closes only at balance 0 (decision S): a close whose balance, read under the account's
    ``FOR UPDATE``, is not 0 answers it. Its message never names the balance."""

    message = "A credit account closes only at balance 0"


class PrepaidAccountChargedAheadError(ConflictError):
    """The credit account cannot close while an active charge on it lies on a lesson day after today in
    ``Europe/Berlin``: once the account is closed, the charge is frozen (``PrepaidAccountClosedError``) and the lesson
    could no longer be unticked."""

    message = "A lesson after today is charged to the credit account"


class PrepaidAccountTopupOutstandingError(ConflictError):
    """The credit account cannot close while a top-up of it is ``pending``, ``created`` or ``unknown`` - sevDesk may
    still issue it - or issued with a credit that waits for ``accept-sevdesk-amount``: a closed account takes no credit.
    Any other issued, cancelled, failed or discarded top-up never blocks (billing spec, "Credit accounts")."""

    message = "A top-up of the credit account is still outstanding"


class PrepaidEntryNotFoundError(NotFoundError):
    """No credit entry exists for the requested entry_id on the requested account."""

    message = "Credit entry not found"


class PrepaidEntryAlreadyVoidedError(ConflictError):
    """The adjustment is voided already: a void happens once, and the row stays (PD12)."""

    message = "The credit entry is voided already"


class PrepaidEntryNotVoidableError(DomainValidationError):
    """Only an adjustment is voided through the entry routes: a top-up's credit follows its invoice
    (``mark-cancelled``), a lesson's charge follows its lesson (billing spec, "Credit accounts")."""

    message = "Only an adjustment can be voided here"


class TopupAmountOutOfRangeError(DomainValidationError):
    """A top-up whose total is below 1 cent - there is no upper bound (M28) beyond what the columns hold - or whose
    positions leave the whole hour outside a remainder top-up, whose total equals the account's minus exactly (M6).
    Nothing was stored or sent. The message names no sum."""

    message = "The top-up's amount is out of range: at least 1 cent, whole hours unless it pays the minus exactly"


class InvoiceNotFoundError(NotFoundError):
    """No invoice exists for the requested invoice_id."""

    message = "Invoice not found"


class InvoiceBlockedError(DomainValidationError):
    """A create whose preview reports a blocker - a lesson that is not billable or has not ended, a payer missing,
    ambiguous, unlinked, billed by hand or settled to a credit account, a subject without a sevDesk part. Nothing was
    stored or sent; the preview lists the blockers. A lesson with an active charge is ``LessonChargedError``."""

    message = "The lessons cannot be invoiced: their preview reports a blocker"


class PreviewOutdatedError(ConflictError):
    """The fingerprint of a create is not the one its selection has now (billing spec, PD2): a rate, a duration, the
    payer, its sevDesk contact, a part's name or the day changed since the preview. Nothing was stored or sent; a new
    preview shows what a create would make."""

    message = "The invoice would differ from its preview: preview it again"


class InvoiceStateError(ConflictError):
    """The action does not fit the invoice's state, in the knotum API or in sevDesk (billing spec, "Invoice states"):
    a reconcile of an invoice that is not ``pending`` or ``unknown``; a refresh of one without a sevDesk draft; a
    discard of anything but a draft, or of a draft that still exists; ``mark-cancelled`` of anything but an issued
    invoice, or without the one cancellation in sevDesk that negates it exactly. Nothing was changed. The message names
    no sevDesk id or sum."""

    message = "The invoice's state does not allow this action"


class InvoiceReconcileTooEarlyError(ConflictError):
    """A reconcile of a ``pending`` invoice whose create may still be running, or of an ``unknown`` one whose draft
    sevDesk may still be saving (billing spec, "Invoice states"). sevDesk was not read and nothing was changed; the
    same reconcile is allowed later."""

    message = "The invoice cannot be reconciled yet: sevDesk may still be saving its draft"
