# Working in the lesson calendar

Five rules for the person who runs the lesson calendar. The knotum API reads this calendar every 15 minutes and keeps
the lessons in step with it, so some changes in the calendar do more than they seem to. The maintainer decided the five
rules on 2026-12-26, after the test rounds of December 2026; this page adds the checks that make them safe to follow
literally. They are habits, not checks of the software: the knotum API does not enforce them.

"Ticked" means that a lesson is recorded as held. A lesson is "planned" until someone ticks it, cancels it or sets it to
not held. "Flagged appointments" are appointments that differ from their lesson; they stand on one list with those that
still wait for a lesson, and that list is "the list" below.

## How

| To | Route |
|---|---|
| See the list: flagged appointments and those without a lesson | `GET /api/v1/billing/calendar/events` |
| See when the last successful import started, `succeeded_at` of `calendar_import` | `GET /api/v1/billing/sync-status` |
| Dismiss an appointment | `POST /api/v1/billing/calendar/events/{event_id}/dismiss` |
| Assign an appointment to its student | `POST /api/v1/billing/calendar/events/{event_id}/assign` |
| Tick or correct a lesson, set it to not held or back to planned | `PATCH /api/v1/billing/lessons/{lesson_id}` |
| Record a cancellation, and whether it is billed | `PUT /api/v1/billing/lessons/{lesson_id}/cancellation` |
| Add a lesson by hand | `POST /api/v1/billing/lessons` |
| List ended lessons nobody has decided on: neither ticked, cancelled by a person nor set to not held | `GET /api/v1/billing/lessons?ended=true&confirmed=false` |
| List cancelled lessons nobody has decided on; there is no filter for a series | `GET /api/v1/billing/lessons?status=cancelled&confirmed=false`, with `student_id` for one student |

- "After the next import" means: `succeeded_at` is later than your last change in the calendar.
- Never tick a lesson that was already billed elsewhere, before the lesson calendar was named
  ([README](../README.md#naming-the-lesson-calendar), step 5), and record no billed cancellation for it.
- The portal cannot set a lesson back to planned yet ([knotum/site#467](https://github.com/knotum/site/issues/467));
  until then that goes through the knotum API.
- Always record a late cancellation or a no-show with its own route. Changing only the status to cancelled leaves the
  lesson unbilled. Send `billable` every time, also when you record the same cancellation again: left out, it means not
  billed.
- To move an own rate to another lesson, send the value the lesson's read calls `own_rate_cents_per_hour` as
  `rate_cents_per_hour`. The read's `rate_cents_per_hour` is the resulting price, not the own rate.
- A lesson on an invoice cannot be changed until the invoice is discarded or cancelled.

## 1. Changing a series

- First settle the past lessons that are still planned: tick them, record a late cancellation, or set them to not held;
  flagged ones by rule 3. Leave past lessons that are already cancelled as they are; whether one without a recorded
  cancellation is billed is decided by rule 2.
- Then end the old series and start a new one from a future day, with no lesson day left out between the two.
- Never change all occurrences of a series - the one exception is removing `Abgesagt` by rule 2 -, and never drag a past
  appointment to a new date.
- In the new series, delete the holidays and the days that were cancelled in time again.
- After the next import, look for a second lesson, or a lesson on a day that had none: on the past days, on the
  cancelled days, and on the days of coming lessons that have an own rate, a note, a recorded cancellation, or a time or
  length corrected by hand.
- If there is a lesson too many, never tick both. Keep the one that is ticked or really was cancelled; if neither is,
  the one whose appointment is still in the calendar. If the other one lies ahead, delete its appointment more than 15
  minutes before it starts, and the next import removes the lesson. If its appointment is already gone, or it has
  started, set it to not held.
- On a coming day with a recorded cancellation, keep the old lesson with its cancellation, delete the new appointment
  more than 15 minutes before it starts, then dismiss the old one.
- If a coming lesson has an own rate, a note or a length corrected by hand, move them to the new lesson, set the old one
  to not held, then dismiss the old appointment. If the new appointment starts at exactly the old time, it gets no
  lesson: keep the old lesson, and once the old appointment is gone from the calendar, dismiss both. From then on that
  lesson no longer follows the calendar: correct it by hand.

**Why:** in a test round a series changed to a new time - as far as the maintainer remembers with "all occurrences" -
came back with new appointments. The import then made new lessons, some in the past, beside the old ones; deleted days
came back, and nothing warns about two lessons of one student on one day ([what the test rounds
showed](specs/billing.md#what-the-test-rounds-showed)). A past lesson nobody ticked still follows its appointment to a
new date, while a ticked one is never changed ([calendar import](specs/billing.md#calendar-import)). A cancelled lesson
set to not held is no longer billed, and its recorded cancellation is gone ([a lesson's
life](specs/billing.md#a-lessons-life)). A lesson with an own rate, a note, a recorded cancellation, or a time or length
corrected by hand stays when its appointment goes, and so does one that has started; no route deletes a lesson
([deletions show](specs/billing.md#deletions-show)). The rounds did not cover a series that was ended and replaced by a
new one, so the look afterwards is part of the rule.

## 2. `Abgesagt` belongs on one occurrence, never on a series

- Mark only the one occurrence that was cancelled late or not attended, and check that the others stayed as they were.
  In one case a mark set by hand in a calendar client was probably followed by an update mail to the guest; that is not
  proven. The app's own writes sent none in the cases tested.
- The mark alone bills nothing. Record the late cancellation or the no-show before the billing run, and decide there
  whether it is billed. Once the lesson calendar is named and `GRAPH__MODE=live`, recording it also sets the mark on
  that one occurrence.
- Never move or rename an appointment whose lesson was cancelled late or not attended. Enter the replacement as an
  appointment of its own.
- If the whole series was marked: remove `Abgesagt` from the series and set the lessons this cancelled back to planned
  at once, both before the next import. They are the cancelled lessons of this series that nobody has decided on (no
  recorded cancellation, not billed), except those you marked by hand yourself for a real cancellation. If an import
  came in between, they are flagged: set them back all the same, then dismiss them by rule 3.
- Leave ticked lessons and lessons that really were cancelled or not attended as they are. If the mark of a real one
  went with the category, set it again on that one occurrence. These lessons may stand on the list afterwards; dismiss
  them by rule 3.

**Why:** the import cancels the lesson of every marked occurrence that nobody had touched, without a flag and without
billing it; a ticked lesson, or one with a note or an own rate, stays as it is and is only flagged. Removing the
category later does not bring the lessons back, and a lesson left cancelled no longer follows its appointment ([what the
test rounds showed](specs/billing.md#what-the-test-rounds-showed)). Setting a real cancellation or a ticked lesson back
to planned would drop it from billing ([a lesson's life](specs/billing.md#a-lessons-life)). In Outlook, marking one
occurrence once put the category on the whole series; after it was removed from a series, two changed occurrences no
longer showed it either ([series and their exceptions](specs/calendar-categories.md#series-and-their-exceptions)). What
is known about mail is in [mail to invited guests](specs/calendar-categories.md#mail-to-invited-guests).

## 3. Flagged appointments

- Before each billing run, go through the list and through the ended lessons nobody has decided on (see [How](#how)):
  the list shows neither a lesson that was not ticked nor one the import cancelled.
- For an appointment with a lesson, compare student, subject, day, time, length and status with the calendar and decide
  which of the two is right. Correct the wrong one, and dismiss last: if you changed the calendar, only after the next
  import, and compare once more right before.
  - If you took a cancellation back, remove `Abgesagt` from the appointment and leave the lesson.
  - If a late cancellation lost its mark, set the mark again (rule 2) and leave the lesson.
  - If both are right, because the appointment was moved to a new date or given to another student after the lesson was
    held, cancelled late or not attended: leave the lesson, enter the new lesson as an appointment of its own, delete
    the old one, and dismiss it after the next import.
  - Never move a past appointment to another day (rule 1). If only its place in the calendar is wrong, leave it and
    dismiss it.
  - If the appointment is gone, decide what happened: tick the lesson, record a cancellation, or set it to not held.
    Leave a lesson that is already ticked or has a recorded cancellation as it is, if that is what happened. If a new
    lesson took its place, go by rule 1.
- An appointment on the list without a lesson: if it was or will be a lesson, assign it to its student, or correct its
  title, its times or the student's name. After a correction, check that the next import made the lesson; if not, assign
  it.
  - If you changed anything in the calendar, wait for the next import before you assign or dismiss here.
  - For a series, do not correct the series (rule 1). If the name can only mean this student, assign with an `alias`:
    from then on the import gives every appointment with that name to this student, in other series too. If it can mean
    two students, or the length or the title is the reason, assign each occurrence without an alias.
  - If two appointments of this student stand in the calendar at that start, delete the surplus one first. If the one on
    the list stays, assign it after the next import; if the student's lesson is still there then, dismiss the
    appointment instead.
  - If the student has a lesson at that start that was set to not held: if it takes place after all, set that one back
    to planned or tick it instead of assigning. If the day stays cancelled, delete the appointment.
  - Dismiss the appointment only if it is no lesson, or if the student already has the lesson it stands for - at exactly
    that start, or added by hand at a corrected time - and that lesson does not belong to another appointment that is
    still in the calendar. The import never proposes a dismissed appointment again.
- For a payer with prepaid credit, do this before ticking.
- Go by the list, not by the number of changes an import reports.

**Why:** either side can be the wrong one, or neither. An alias belongs to the name, not to the series, and wins over
the students' names, so a wrong one bills the wrong family without a flag. The knotum API never removes `Abgesagt`, so a
lesson that did take place can stand beside a marked appointment; and a recorded late cancellation set back to planned
is no longer billed ([`Abgesagt` in the calendar](specs/billing.md#abgesagt-in-the-calendar), [a lesson's
life](specs/billing.md#a-lessons-life)). One flag can stand for several differences, and for an appointment with a
lesson, a dismiss only takes it off the list; it changes nothing in the lesson ([what the test rounds
showed](specs/billing.md#what-the-test-rounds-showed)). An appointment that was flagged because its student had a lesson
at that start already is not proposed again either ([calendar import](specs/billing.md#calendar-import)): if it is
dismissed and the other appointment goes later, that lesson goes too, and nothing shows it. A prepaid lesson is charged
at the tick, so no invoice check follows that could catch a wrong one ([credit
accounts](specs/billing.md#credit-accounts)). The number counts what is flagged in the days the import read, new or old.

## 4. A phone appointment that moves online

This rule is for an appointment that is a lesson. A plain call stays as it is: without `Telefon` and the number, a call
whose title names a student becomes a planned lesson.

- Replace the phone number in the location and remove `Telefon`. Do both in one go, or the location first. Check that
  the title reads as a lesson's title does, `<subject> mit <name>`: the lesson takes its subject from it.
- For one occurrence of a series, use a calendar client that edits a single occurrence, and set `Discord` or `Teams` in
  place of `Telefon` rather than leaving the occurrence without a category. This was not tested for a phone series, so
  the check after the next import matters.
- If a whole phone series moves online, do not edit it: end it and start a new one from a future day (rule 1).
- After the next import, check that the lesson is there; an appointment more than 63 days ahead gets its lesson later.
  If it is missing, look at the list first and assign it there (rule 3). Then check whether `Telefon` or the number is
  back, or the appointment is shown as tentative.
- Add the lesson by hand only once the appointment is over; if the correction comes later than 28 days after it, the
  automatic import no longer reads the appointment, so always add it by hand. Give it exactly the appointment's start,
  and leave the appointment unchanged after that.
- Before each billing run, look through last month's appointments that are marked `Telefon`, have a phone number as
  location or are still shown as tentative. If one is really an agreed lesson and its lesson was not added by hand,
  correct it as above; show a tentative one as busy.

**Why:** an appointment marked `Telefon`, with a phone number as location or shown as tentative gives no lesson, and no
list shows it ([what the test rounds showed](specs/billing.md#what-the-test-rounds-showed)). The app never removes a
category, and while the location is still a phone number it sets `Telefon` again on a single appointment or a whole
series without a category, never on one occurrence ([rules](specs/calendar-categories.md#rules)). An occurrence without
a category of its own can show the category of its series ([series and their
exceptions](specs/calendar-categories.md#series-and-their-exceptions)). The automatic import reaches 28 days back ([the
import as a job](specs/billing.md#the-import-as-a-job)), so a phone series edited as a whole would also make planned
lessons of the calls of those days. A lesson added by hand is not linked to its appointment: it does not follow the
calendar, and only a second lesson at exactly the same start is refused.

## 5. The alert `ExceptionCategoryChanged`

- Open the series that was changed last and check that the occurrences marked `Abgesagt` still carry the mark. If they
  do, ignore the alert. If one whose lesson really was cancelled or not attended has lost it, set it again on that one
  occurrence; what rule 2 says about mail holds here too.
- Do the same for the alert `ExceptionCategoryUnchecked`: it means that the check could not run.
- After a second false alert, propose narrowing it in an issue of its own.

**Why:** the alert also comes when nothing was lost. An occurrence that was changed by itself and has no category of its
own took over the category the app gave its series, and the alert cannot tell that from a lost mark. It can also come
when `Abgesagt` is taken off a whole series: if no other category is left, the app gives the series its category anew.
Neither alert names an appointment ([series and their
exceptions](specs/calendar-categories.md#series-and-their-exceptions)).
