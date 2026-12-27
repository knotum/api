# Working in the lesson calendar

For the person who runs the lesson calendar; the knotum API reads it every 15 minutes. The maintainer decided these
rules on 2026-12-26 and 2026-12-27; they are habits, the software does not enforce them. "Ticked" means recorded as
held; a lesson is "planned" until it is ticked, cancelled or set to not held.

## Routes

| To | Route |
|---|---|
| See the list: flagged appointments and those that wait for a lesson | `GET /api/v1/billing/calendar/events` |
| Read one lesson by the `lesson_id` the list gives: the list shows the appointment's times and length, not the lesson's | `GET /api/v1/billing/lessons/{lesson_id}` |
| See when the last successful import started, `succeeded_at` of `calendar_import` | `GET /api/v1/billing/sync-status` |
| Dismiss an appointment | `POST /api/v1/billing/calendar/events/{event_id}/dismiss` |
| Assign an appointment to its student | `POST /api/v1/billing/calendar/events/{event_id}/assign` |
| Tick or correct a lesson, set it to not held or back to planned | `PATCH /api/v1/billing/lessons/{lesson_id}` |
| Record a cancellation, and whether it is billed | `PUT /api/v1/billing/lessons/{lesson_id}/cancellation` |
| Add a lesson by hand | `POST /api/v1/billing/lessons` |
| Discard a draft, once it is deleted in sevDesk | `POST /api/v1/billing/invoices/{invoice_id}/discard` |
| List ended lessons nobody has decided on: neither ticked, cancelled by a person nor set to not held | `GET /api/v1/billing/lessons?ended=true&confirmed=false` |
| List cancelled lessons nobody has decided on; there is no filter for a series | `GET /api/v1/billing/lessons?status=cancelled&confirmed=false`, with `student_id` for one student |
| See all lessons of a student from a day on | `GET /api/v1/billing/lessons?student_id=...&from=...` |
| Find and remove a wrong alias | `GET /api/v1/billing/calendar/aliases`, `DELETE /api/v1/billing/calendar/aliases/{alias_id}` |

- The lists come in pages of 50 (`limit`: at most 100): compare `total` with what you see, ask on with `offset`, and
  begin again after you settled something.
- "After the next import" means: `succeeded_at` is later than your last change in the calendar.
- Always record a late cancellation or a no-show with its own route and with `billable`: left out, it is not billed.
- A lesson on an invoice cannot be changed until that invoice is discarded or cancelled.
- The portal cannot set a lesson back to planned yet ([knotum/site#467](https://github.com/knotum/site/issues/467)).
- Changing or deleting an appointment with guests by hand can send them a mail.

## Before each billing run

1. Look through the appointments back to the last billing run, at least of the last four weeks, that are marked
   `Telefon`, have a phone number as location or are shown as tentative; no list shows them. If one is really an agreed
   lesson and the student has no lesson for it, [correct it](#a-phone-lesson-that-moves-online); show a tentative one as
   busy. For a day 28 or more days back add the lesson by hand instead, at exactly the appointment's start.
2. Go through the list, as described below.
3. If you changed anything in the calendar, wait for the next import and go through the list again.
4. Go through the ended lessons nobody has decided on. First check, among all lessons of the student, [one lesson per
   day](#one-lesson-per-day) and [lessons billed elsewhere](#lessons-billed-elsewhere), then tick what took place,
   record a late cancellation or a no-show, and set to not held what was neither.
5. Bill. For a payer with prepaid credit the tick, or a billed cancellation, is the charge, so steps 1 to 3 come before
   step 4.

On the list:

- **An appointment with a lesson:** if the appointment now stands for another lesson than the recorded one, change
  nothing and see the last line of this page. Otherwise compare student, subject, day, time, length and status, decide
  whether the lesson or the calendar is right, and correct the wrong one, in the calendar only on that one day or by
  [changing the series](#changing-a-series) - also a title that names the wrong student or subject, or the entry comes
  back. If the appointment is gone, correct only the lesson. Dismiss last, after a change in the calendar only after the
  next import.
- **An ended lesson nobody has decided on:** tick or cancel it only in [step 4](#before-each-billing-run), then dismiss.
- **An appointment without a lesson:** if it is or was an agreed lesson, assign it to its student with the appointment's
  own subject and length; a wrong one may never be flagged. If the student has that lesson already or the request is
  refused, see the last line of this page. Dismiss it only if it never was one: it is never proposed again.
- **An `alias`** only for a full name that can mean one student only, now and later, written exactly as the list shows
  it (`title_name`). Removing an alias corrects no lesson: give every lesson it made the right student by hand, first
  the one you assigned when you stored the alias.

## One lesson per day

If one lesson stands twice on a day, for example from an old and a new series, keep one: the one that took place, will
take place, or was cancelled late or not attended - and if one is already ticked or recorded so, that one. On a day that
was cancelled in time, keep only a replacement. Set the rest to not held, delete their appointments (only that one day)
if they are still in the calendar, and dismiss their entries on the list, no other. Move an own rate, a note or a
corrected length to the one you keep; an own rate is the read's `own_rate_cents_per_hour`, sent as
`rate_cents_per_hour`. Two lessons that really are two both stay, also if one took place and the other was cancelled
late. Never tick two lessons for one day unless both took place. Why: nothing warns about two lessons of one student on
one day ([what the test rounds showed](specs/billing.md#what-the-test-rounds-showed)).

## Lessons billed elsewhere

A lesson that is or will be billed elsewhere - from before the lesson calendar was named, or from the running cycle of a
prepaid family - must not stay billable here. Record it as what it was, with `billable: false` in the same request:
`held`, or a late cancellation by its own route. For `held` use `PATCH`, as `POST` ignores it; the portal cannot yet
([knotum/site#468](https://github.com/knotum/site/issues/468)). Afterwards never change its status: a new tick bills it.

In the month in parallel tick and record as usual for families billed after the lesson: the draft is compared with the
invoice written by hand. When all are compared, before the next billing run, delete these drafts in sevDesk and discard
them here. Then, until `GET /api/v1/billing/lessons?billable=true` shows none of them, `PATCH` all lessons on invoices
written by hand to `billable: false` alone; for them the rule above holds. Any left is billed twice. Why: a tick bills
by default ([a lesson's life](specs/billing.md#a-lessons-life); [decisions U and Z](specs/billing.md#decided-defaults)).

## Changing a series

1. Note the coming days that were deleted, cancelled in time, moved or changed, and every correction made only in a
   lesson: student, subject, time, length. Once the series is ended you may not see them any more.
2. Settle the past lessons nobody has decided on as in [step 4](#before-each-billing-run), and record the coming late
   cancellations.
3. End the old series, then start the new one from a future day, with no lesson day left out or doubled. Never change
   all occurrences of a series, except to remove `Abgesagt`, and never drag a past appointment to a new date.
4. Make the noted changes again in the new series, with the title that is right for student and subject.
5. After the next import go through the student's lessons from 28 days back: [one lesson per day](#one-lesson-per-day),
   only a replacement on a day cancelled in time, none missing. If one is missing, look at the list first. Why: a series
   changed as a whole came back with doubled lessons and a deleted day, and an untouched coming lesson goes with its old
   series without a flag ([what the test rounds showed](specs/billing.md#what-the-test-rounds-showed)).

## A late cancellation or a no-show

- Once the lesson calendar is named and `GRAPH__MODE=live`, recording it sets `Abgesagt` on that one occurrence. Only if
  the mark does not appear, set it by hand on that one occurrence and check that the others stayed as they were. The
  mark alone bills nothing.
- Never move the appointment of such a lesson or use it for another one, and do not delete it before the cancellation is
  recorded. A replacement is an appointment of its own.
- `Abgesagt` never belongs on a series. If it landed on one, remove it from the series, record the real cancellations
  that are not recorded yet, and set the other cancelled lessons of that series nobody has decided on back to planned.
  Leave ticked lessons and recorded cancellations as they are. There is no deadline.
- To set a lost mark again, repeat the cancellation with the details and `billable` its read shows; details left out are
  cleared. If refused, set it by hand. Why: the import cancels an untouched planned lesson with the mark, without a flag
  ([what the test rounds showed](specs/billing.md#what-the-test-rounds-showed)).

## A phone lesson that moves online

Only for an appointment that is a lesson; a plain call stays as it is. Replace the phone number in the location and
remove `Telefon`, the location first or both in one go; the title reads `<subject> mit <name>`. For one occurrence of a
series use a calendar client that edits a single occurrence, and set `Discord` or `Teams` in place of `Telefon`. If a
whole phone series moves online, end it and start a new one ([changing a series](#changing-a-series)). After the next
import check that the lesson is there; if not, look at the list.

**The alert `ExceptionCategoryChanged`:** open the series that was changed last and check that the occurrences marked
`Abgesagt` still carry the mark; if one lost it, set it again as above. `ExceptionCategoryUnchecked` asks for the same
look: the check could not run. After a second false alert, open an issue of its own. Why: the first alert also comes
when no mark was lost ([series and their exceptions](specs/calendar-categories.md#series-and-their-exceptions)).

**Anything else:** tick nothing and dismiss nothing; look up what the import does in `billing.md` ([Calendar
import](specs/billing.md#calendar-import), [Deletions show](specs/billing.md#deletions-show), [What the test rounds
showed](specs/billing.md#what-the-test-rounds-showed)).
