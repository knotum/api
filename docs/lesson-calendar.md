# Working in the lesson calendar

Five rules for the person who runs the lesson calendar. The knotum API reads this calendar every 15 minutes and keeps
the lessons in step with it, so some changes in the calendar do more than they seem to. The maintainer decided the rules
on 2026-12-26, after the test rounds of December 2026. They are habits, not checks: the knotum API does not enforce them.

"Ticked" means that a lesson is recorded as held. A lesson is "planned" until someone ticks it, cancels it or sets it to
not held. "Flagged appointments" are appointments that differ from their lesson; they stand on one list with those that
still wait for a lesson (`GET /api/v1/billing/calendar/events`).

## 1. Changing a series

- First tick the past lessons, or set them to not held.
- Then end the old series and start a new one from a future day.
- Never change all occurrences of a series, and never drag a past appointment to a new date.
- In the new series, delete the holidays and the days that were cancelled in time again.
- Afterwards look at the past days and at the cancelled days for a second lesson.

**Why:** in a test round, changing all occurrences gave every appointment a new identity. The import then made new
lessons, some in the past, beside the old ones; deleted days came back, and nothing warns about two lessons of one student on one day
([what the test rounds showed](specs/billing.md#what-the-test-rounds-showed)). A past lesson nobody ticked still follows
its appointment to a new date, while a ticked one is never changed ([calendar import](specs/billing.md#calendar-import)).

## 2. `Abgesagt` belongs on one occurrence, never on a series

- Mark only the one occurrence that was cancelled late, and check that the others stayed as they were.
- If the whole series was marked: remove the category from the series and set its lessons back to planned at once, both
  before the next import.

**Why:** the import turns the lesson of every marked occurrence into a cancelled one, without a flag if nobody had
touched it. Removing the category later
does not bring the lessons back, and a lesson left cancelled no longer follows its appointment
([what the test rounds showed](specs/billing.md#what-the-test-rounds-showed)). In Outlook, marking one occurrence once put
the category on the whole series
([series and their exceptions](specs/calendar-categories.md#series-and-their-exceptions)).

## 3. Flagged appointments

- Go through the list before each billing run.
- Compare day, time, length and status with the calendar, correct the lesson, and dismiss last.
- For a payer with prepaid credit, do this before ticking.
- Go by the list, not by the number of changes an import reports.

**Why:** one flag can stand for several differences, and a dismiss only takes the appointment off the list; it changes
nothing in the lesson ([deletions show](specs/billing.md#deletions-show),
[what the test rounds showed](specs/billing.md#what-the-test-rounds-showed)). A prepaid lesson is charged at the tick, so
no invoice check follows that could catch a wrong one ([credit accounts](specs/billing.md#credit-accounts)). The number
counts what is flagged in the days the import read, new or old.

## 4. A phone appointment that moves online

- Replace the phone number in the location and remove `Telefon`. Do both in one go, or the location first.
- For one occurrence of a series, use a calendar client that edits a single occurrence.
- Before each billing run, look through last month's appointments that are marked `Telefon` or have a phone number as
  location.
- If the correction comes later than 28 days after the appointment, add the lesson by hand.

**Why:** an appointment marked `Telefon`, or with a phone number as location, gives no lesson, and no list shows it
([what the test rounds showed](specs/billing.md#what-the-test-rounds-showed)). The app never removes a category, and it
sets `Telefon` again on an appointment without a category while the location is still a phone number
([rules](specs/calendar-categories.md#rules)). The import reaches only 28 days back
([the import as a job](specs/billing.md#the-import-as-a-job)).

## 5. The alert `ExceptionCategoryChanged`

- Open the series that was changed last and check that the occurrences marked `Abgesagt` still carry the mark. If they
  do, ignore the alert.
- After a second false alert, propose narrowing it in an issue of its own.

**Why:** the alert also comes when nothing was lost. An occurrence that was changed by itself and has no category of its
own takes over the category the app gives its series, and the alert cannot tell that from a lost mark. It also comes when
`Abgesagt` is taken off a whole series, because the app then gives the series its category anew. The alert names no
appointment ([series and their exceptions](specs/calendar-categories.md#series-and-their-exceptions)).
