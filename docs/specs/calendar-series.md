# Spec: Calendar series (lesson series in Outlook, pauses, school dates and public holidays)

> Status: Draft, 2026-12-10 - no slice started; `GRAPH__MODE=live` with series waits for the maintainer's runs of
> CW-SP1 and CS-SP1, the acceptance of an ADR on event writes (the Exchange grant of [`billing.md`](billing.md)'s M27,
> decision Y; ADR 0012, accepted 2026-12-21, covers categories only) and, if CS-SP1 shows a loss, question 7's redesign of the series' writes ("Timeline") | Arc `scheduling`
> **Amended 2026-12-13, round 2** (approved by the maintainer in the session): open questions 1 to 6 are answered and
> move to Decided, and `billing.md`'s M27 (decision Y) is approved. Student dates (question 1) and series data
> (question 3) are kept with no retention pass, so P1-3 is dropped; adopting a hand-made series (question 6) moves
> into P0 as CS-18. CS-15 no longer waits for [`calendar-week.md`](calendar-week.md)'s OQ-3, answered the same day.
> The review of this round raised question 7 (where answers 3 and 5 meet if CS-SP1 shows a loss); it blocks no slice.
> **Amended 2026-12-13, round 3** (approved by the maintainer in the session): question 7 is decided and moves to
> Decided - the present design stays (Outlook series, ended by a range-end `PATCH`); if CS-SP1 shows a loss, the
> series' writes are redesigned from the ground up with the maintainer before `live` with series. Question 5's rule
> and CS-9b are no longer built in advance. No open question remains.
> Builds on the maintainer's [admin roadmap](https://github.com/knotum/site/blob/main/docs/admin/roadmap.md) (goal 3,
> the decisions of 2026-12-09: "Series: classic Outlook series; pauses remove single occurrences"), its mockups B2,
> B3, B4 and B1, [`calendar-week.md`](calendar-week.md) (the scheduling domain, its scopes and the Graph-write
> foundation), [`billing.md`](billing.md) (the lesson calendar, its import, lessons, cancellations, "Deletions
> show"), [`calendar-categories.md`](calendar-categories.md) (decision N),
> [ADR 0010](../decisions/0010-outbound-integrations.md), [ADR 0011](../decisions/0011-integration-jobs-and-graph-notifications.md)
> and [`api-conventions.md`](api-conventions.md).
> The screens are knotum Site's (its admin specs); this spec holds no UI.
> Written to be executed by coding agents: every requirement names its symbols, files and checkable criteria.
> **Moved 2026-12-16** (billing's SF5-4): `berlin_midnight` and `BILLING_TIME_ZONE` left
> `app/services/billing/lessons.py` for `app/services/billing/berlin.py`, their one home; the table below names it.

## Problem statement

Most lessons repeat weekly or fortnightly. The maintainer keeps them as Outlook series in the lesson calendar by
hand: a new time means ending one series and starting another, a holiday means deleting single occurrences one by
one, and an occurrence a family cancelled in time is deleted by hand. Billing's import turns each occurrence into a
lesson, so the calendar is what gets billed.

The knotum API knows none of it:

- **No series record.** Nothing stores which student has which times, since when, in which rhythm.
- **No series write.** `GraphClient` creates no recurring event and changes no recurrence; `calendar-week.md` adds
  single events only.
- **No pause.** Pausing all series for the Christmas holidays is dozens of clicks, and nothing stops a click from
  deleting the occurrence of a lesson that was already ticked or cancelled.
- **No view of hand changes.** An occurrence deleted or moved in Outlook shows nowhere but in billing's flags.
- **No school dates.** Tests, hand-ins, school holidays and public holidays live outside the system.

## Goals

1. **The Christmas holidays pause every series with one request, and Outlook shows the result** (the roadmap's
   "Done when").
2. **A series is a classic Outlook series per time**, written by the knotum API into the lesson calendar with the
   import's title, so billing's import makes each occurrence a lesson as today.
3. **A new time from a day ends a series and starts a new one;** a pause, a skip and "Serie beenden" remove
   occurrences, and taking one up again creates a single appointment.
4. **No write removes an occurrence whose lesson must stay** - ticked, charged, cancelled, corrected by hand or
   started - checked at the request and again when the write leaves.
5. **A hand change in Outlook wins and shows:** the knotum API never overwrites it, reports it once, and the
   maintainer can release the time it froze.
6. **School dates, days off and public holidays** come from the API, for B3 and the week's all-day row.

## Non-goals

- **The screens** (B2, B3, the "Alle pausieren ..." dialog, the series form): knotum Site's.
- **Writing school dates, days off or holidays to Outlook** (decision Q).
- **Deleting what is past.** No retention pass deletes series data or student dates (questions 1 and 3), and the
  knotum API never deletes or changes an Outlook entry of a past day (question 3, decision H; question 7).
- _Amended 2026-12-13: the non-goal "Adopting a series the maintainer made by hand" moved into P0 as CS-18
  (question 6)._
- **A medium on the series event** - Discord location or Teams meeting (decision V, P1-1).
- **Telling a family.** The series events have no attendee; the maintainer informs families as today.
- **Rewriting a title.** A student renamed in the CRM after the create keeps the old title in Outlook; its
  occurrences land on billing's unassigned list, where an alias assigns them (billing's aliases). The check reports
  a series whose title in Outlook the import's rules no longer give back for its student and subject (decision O).
- **Group lessons, daily or monthly rhythms,** a series in another calendar (the `calendar.mailbox` rows: P2 of
  `calendar-week.md`).
- **Importing school holidays from a dataset or a service** (P1-6).
- **Changing billing's import rules.** The import stays the only path from the calendar to a lesson; CS-1 adds a
  read-only helper to billing and nothing else.
- **Changing the categories arc.** Its tagging, rules and decision N stay; CS-9, the first slice that writes a
  series, adds one **Amended** line to `calendar-categories.md` that scopes its non-goal to the tagging (its
  acceptance criteria hold the text). This spec's PR does not edit `calendar-categories.md`.
- **Changing a principle of [`PROJECT.md`](../PROJECT.md).** The roadmap's "series change a principle" is the rule
  of `calendar-categories.md`'s non-goals and `billing.md`'s that the knotum API writes no lesson appointment;
  `PROJECT.md`'s principle 3 already counts a call a domain rule needs as no push, so no principle changes. This
  spec's PR does not edit `PROJECT.md`; naming the scheduling arc in its numbered roadmap is a later change of the
  sketch.

## Decided defaults

| Topic | Decision | Rationale |
|---|---|---|
| **A - Home** | The scheduling domain of `calendar-week.md` (its decision A): services in `app/services/scheduling/`, routes in `app/api/v1/scheduling/`, models in `app/core/db/models/scheduling/`, schema `scheduling`, scopes `scheduling:read` and `scheduling:write`. Billing, the calendar arc and the CRM import nothing of it. | One domain for the week, offers and series; its import rules already allow billing's lessons and the jobs queue. |
| **B - One calendar** | Every series write goes to billing's lesson calendar (`GRAPH__MAILBOX`, `GRAPH__CALENDAR_NAME`) through the lesson-calendar client of `calendar-week.md` (`_require_lesson_calendar`). | The import reads that calendar (decision B of `calendar-week.md`). |
| **C - A series and its times** | A **series** is one student's lessons in one subject (B2's row); a **time** is one weekday, a start (Berlin wall clock, whole minute), minutes, every 1 or 2 weeks and, for 2, week A or B. **Each time is one Outlook series** (weekly pattern, `interval` 1 or 2, one day of the week). One series runs per student and subject: a new one is refused (`series_already_exists`) while another of the student and subject has `ended_on` null or after the new one's `valid_from`; the service checks it under the student's lock (decision Z), and the partial index `uq_series_open` backs the null case. | The roadmap: one Outlook series per time; "fortnightly with two times is two series every two weeks, one week apart". One time per Outlook series makes "a new time ends a series and starts a new one" touch one Outlook series only. The title holds only subject and name, so two running series of one student and subject could not be told apart in the calendar; an index cannot compare with today, so the service checks the future end. |
| **D - Week A and B** | A series stores `week_a_monday`, a Monday; a week is A when the number of weeks between its Monday and `week_a_monday` is even. Default: the Monday of `valid_from`'s week. A fortnightly time's Outlook series starts on its first day in a week of its letter, and Graph counts its fortnight from that week. | B2's "Woche A · 14-täglich" / "Woche B" belong to one student's arrangement, agreed with a family from a date, not to calendar weeks; ISO week parity breaks in a 53-week year such as 2026. Reversible: one column. |
| **E - The series event** | `subject` = `lesson_title` (decision F), `start` and `end` of the first occurrence as Berlin wall clock with `RECURRENCE_TIME_ZONE`, `showAs` `busy`, `isReminderOn` false, `isOnlineMeeting` false, `attendees` `[]`, `categories` `[]`, no body, no location, `recurrence` {`pattern` {`type` `weekly`, `interval` 1 or 2, `daysOfWeek` [the day], `firstDayOfWeek` `monday`}, `range` {`type` `noEnd` or `endDate`, `startDate`, `endDate`, `recurrenceTimeZone`}}, `transactionId` and the key under `KEY_PROPERTY_ID` (decision H of `calendar-week.md`). A single appointment taken up again is decision E of `calendar-week.md` with `showAs` `busy`. | A lesson appointment as the maintainer makes it, less the medium (decision V). Wall clock with a zone keeps 17:00 at 17:00 across the clock changes; a UTC start would shift by an hour (decision W). No attendee: Outlook sends no family anything. |
| **F - Title** | `lesson_title(session, student_id, subject)` of `calendar-week.md` (CW-2): the series is refused (`series_title_not_unique`) when the import's rules would not give this student and subject back. Checked at the request and again before the create; a title refused at the create leaves the time `queued` with the finding `SeriesTitleNotUnique`. After the create, the check reads the title Outlook holds with the import's rules (decision O). | The import must make each occurrence this student's lesson; a name that became ambiguous since the request must not create an unassigned series, and a namesake added later must show. |
| **G - Writes run in one job per series** | A route stores the records (the series, its times, its occurrence rows) and `scheduling.sync_series` (dedupe key: the series id) in one transaction; the job brings Outlook in line with the records, in this order: resolve, ends, creates, occurrence deletes, resumes ("Sync"). A create follows ADR 0010 points 2-3 inside the job: the pending `outlook_event` row with its link committed before the call, sent once, its outcome stored, an `unknown` one resolved only by the key (`resolve_events`) and never sent again. Every other write reads first and stops when its effect is there (ADR 0011 point 4). A new time is held while a time of the series it collides with has an end not written (step 3). No series route writes to Graph; only the adoption routes read it (CS-18). _Amended 2026-12-13 (question 6): was "No series route calls Graph"._ | ADR 0011 point 1 lets the knotum API "do its own integration work in the background, as jobs", and point 4 keeps creates under ADR 0010 points 2-3, which this follows. One job per series orders the writes: a range end is written before the new time's create, and a create waits for an end that could not be written, so the import never sees two events at one start (`uq_lesson_student_start` would leave the new occurrence flagged). A pause over twenty series stays one quick request. |
| **H - Never into the past** | A time's Outlook series starts on its first day on or after `valid_from` and today whose start lies after now (`first_day` in `series_rules.py`); no write creates, ends or deletes an occurrence that has started. The job checks it again when it writes (steps 2 and 4). | A created past occurrence would become a lesson; a removed started one would flag a lesson that may have taken place (decision AF of `billing.md`). A job can run hours after its request (backoff up to `RETRY_CAP`, an outage, a mode switch). |
| **I - A new time from a day** | `PUT /series/{series_id}/times` takes the whole list of times and `from` (a Berlin day, today or later). Without `from` the API takes today, or tomorrow when an occurrence of a time that would end has started today; the `Series` answers the day used (`since`, or `ended_on` for an end). A time equal in every field to an open one stays as it is; every other open time ends: `valid_until` = `from` - 1 day, written as the Outlook range end - or, when it has no occurrence before `from`, its Outlook series is deleted. Every other listed time starts on `from`. The ending times' rows from `from` on: a `resumed` row, and a `resuming` one whose single appointment exists or may (its `outlook_event` `pending`, `unknown` or `created`), becomes `pending` - its single appointment goes; every other row is deleted with the change, since the range end removes those occurrences anyway. Refused when an occurrence of an ending time, or a single appointment taken up again, on or after `from` has a lesson that must stay (decision J, `series_occurrence_has_lesson`) or has started (`series_occurrence_started`). A time whose create `failed` counts as changed, so saving again is the person's retry. `POST /series/{series_id}/end` is the same with no times; it sets `ended_on` = `from`. | The roadmap: "A new time from a date ends the series and starts a new one". A range end cannot keep single occurrences, so a lesson that must stay refuses the change instead of being flagged. A single appointment taken up again is no occurrence, so the range end would leave it as a lesson of an ended time. B2 has no "from" field; the default is the day of the change, as B2's sample shows ("seit 08.12.2026 · vorher Mo + Fr" on 08.12.) - moved to tomorrow so a save after today's lesson is not refused. |
| **J - What may vanish** | Before it removes an occurrence or a single appointment taken up again, the knotum API asks billing (`vanish_effects`, CS-1) what the vanishing would do to a lesson of the student at that start: `none` (no lesson), `removes` (an untouched `planned` lesson that has not started goes with it), `marks` (a `not_held` lesson: marked `vanished`, nothing to decide), `flags` (any other lesson: it stays and is flagged). Only `none`, `removes` and `marks` are removed; `flags` is never removed. A lesson is at a start when its own start is that start or the last-seen start of the `billing.calendar_event` it is linked to is. Asked at the request, and again by the job right before each delete, range end and master delete. | The roadmap's "never an occurrence whose lesson is ticked, charged or cancelled", in billing's own words: `flags` covers ticked, charged, cancelled, corrected by hand (note, own rate, another time) and started lessons; a lesson moved by hand to another time is still found through its linked event. A lesson ticked between the job's check and its write is still kept and flagged by the import (`_vanished`), so that race costs no lesson; a job that runs late asks again. |
| **K - A pause with an end** | `POST /pauses` takes `first_day`, `last_day` (both included, Berlin days; `first_day` may lie in the past) and `series_ids`, or none for every open series. For each occurrence of their open times in the range that starts after now: without a row, a new row of the pause, `pending` (to delete) or `kept` with its reason (decision J); a row of another pause still open for the series stays with that pause; a `skip` or `calendar` row in `pending`, `deleting`, `deleted` or `moved` stays as it is, and no lift brings it back; a `kept` row of a skip or of a pause no longer open for the series is taken over (this pause, `pending` or `kept` afresh); a `resuming` or `resumed` row is taken over - `pending` while its single appointment exists or may, so it goes, else `deleted`. A pause is never edited: it is lifted, and a new one entered. `POST /pauses/{pause_id}/lift` lifts it for `series_ids`, or for every series it still pauses. For each lifted series, each row of the pause on an occurrence after now: covered by another pause still open for the series - it passes to the earliest such pause (`pause_id` updated); else `pending` - the row goes, nothing was deleted; `deleted` and still an occurrence of an open time - `resuming` (decision M); `kept` - stays. A `deleting` row refuses the lift (`pause_in_progress`). The pause is lifted once it pauses no series. | The roadmap: "a pause removes single occurrences", "for all series or for some"; "take up again creates a single appointment". B3's "Serien pausieren" is this request with the day off's range; B2's per-series pause with one id. B2's "Pause aufheben" lifts for the selected series only, also when another pause holds it (mockup B2: `pausedBy`, `-off`), while B3 and "Alle pausieren" act on the whole pause. An occurrence two open pauses cover comes back only when both are lifted, in either order, and a pause entered over a single appointment taken up again removes it. Only a delete in flight blocks a lift, so a pause tried in `dry_run` or lifted before its job ran writes nothing (decision P). A day off that has begun is still paused from today. |
| **L - A pause without an end** | B4's "Serie ab hier pausieren" is a pause over exactly one series with `last_day` null; a null `last_day` with no or several `series_ids` is a `422`. Each open time of the series ends as in decision I from `first_day`: at the day before it, or after the leading occurrences from `first_day` on that must stay or have started (a late-cancelled `Abgesagt` lesson); a `flags` occurrence after one that may vanish refuses (`series_occurrence_has_lesson`). B4's own lesson, cancelled in time, is `not_held`: `vanish_effects` answers `marks`, its occurrence goes with the range end and is marked `vanished`. Single appointments taken up again from `first_day` on go as in decision I. The ended times name the pause (`ended_by_pause_id`). Lifting takes `resume_from` (today or later, default today) and starts the same times again from that day. | A series without end cannot lose "every occurrence from here" one by one; ending its range is the finite form, and lifting is a new time from a day (decision I). B4 offers the toggle only in the in-time dialog ("rechtzeitig"), where a family's cancellation is `not_held` (`billing.md`, decision AC). One series only: a request with an empty "Bis" over every series would end every range, and its lift would drop every medium the maintainer added by hand (decision V). Question 2 confirmed this reading of "pauses remove single occurrences". |
| **M - Skip and take up again** | `skip` removes one occurrence that starts after now and may vanish (decision J). `resume` takes a skipped occurrence, or one deleted in the calendar, that starts after now up again as a single appointment at its time (decision E); refused while a lesson of the student stands at that start (`series_occurrence_has_lesson`) or a pause still open for the series covers it (`series_occurrence_paused`). Paused occurrences come back through the lift (decision K). A skip whose delete has not begun (`pending`) is undone by `resume`: the row goes and nothing is written. Skipping a taken-up occurrence deletes its single appointment; skipping one already removed (`pending`, `deleting`, `deleted`) answers it unchanged. | B2's "aussetzen" and "wieder aufnehmen", and its "pausiert" rows with no action; the roadmap: "Outlook cannot restore a removed occurrence". A lesson still standing would make the new appointment collide on `uq_lesson_student_start`. A mistaken click is undone before it reaches Outlook. |
| **N - Hand changes win** | The knotum API writes only what it left as it was. An occurrence found as an `exception` - moved, wherever to, or given a category such as billing's `Abgesagt` - is never deleted: its row becomes `kept` (`changed_in_calendar`). A master whose pattern, range, start or length differs from the record becomes `kept` (`outlook_event.state`, decision Y of `calendar-week.md`) and is never written again; one that is gone becomes `deleted`. A range end equal to the record's `valid_until` while an end is due is the knotum API's own write whose answer was lost, not a hand change. A range end reads the series' occurrences in `[today - 28 days, new end]` before and after its `PATCH`; one missing or changed afterwards is the finding `SeriesOccurrencesChanged`, never written back. Location and categories of a master are not compared. A time frozen so is released by the maintainer (decision AA). | Outlook stays the maintainer's tool. Whether a range change keeps exceptions and deleted occurrences is not documented (CS-SP1; a loss leads to question 7's redesign before `live` with series). _Amended 2026-12-13 (question 7): was "questions 5 and 7 decide what follows a loss"._ The before-and-after read is decision P of `calendar-categories.md`'s answer to the same doubt. A medium added by hand (decision V) is no hand change. |
| **O - The calendar check** | `scheduling.check_series` reads, every `CHECK_INTERVAL` (15 minutes), one `calendar_view` of the lesson calendar from now to billing's `IMPORT_DAYS_AFTER` (63) Berlin days ahead and each open time's master with its exceptions (`get_series_master`). An expected occurrence neither in the view (by `series_master_id` and `original_start`) nor among the master's exceptions is `deleted` with cause `calendar` ("im Kalender gelöscht"); one found as an exception at another start, wherever it went, is `moved`; a changed or gone master as decision N, in the order of step 2. It inserts and updates only `calendar` rows in `deleted` or `moved` and deletes them when the occurrence is back; it never touches a `skip` or `pause` row, a row in `resuming` or `resumed`, or one with `resumed_event_id`. For every open time with a master it runs billing's `propose` over `calendar_roster` on the title of the master's first occurrence in the view - the import's own reading, as CS-18 lists - and anything but a `LessonProposal` of the series' student and subject is `SeriesTitleNotUnique`; the title is read in memory only. It writes nothing to Graph. Findings once per change (decision AB): `SeriesChangedInCalendar`, `SeriesGone`, `SeriesTitleNotUnique`, and `SeriesCheckFailing` on the first failing run after a success; an occurrence never. In `live` it stores `scheduling.sync_series` for every open series with work left (a `queued` time, an end due, a `pending` or `resuming` row, an `unknown` event). | The roadmap: "Detecting occurrences deleted in the calendar". Stored, B2 and the iPad show the same without a Graph read per page. One view read serves every series, as the import's read does, and the master's exceptions find an occurrence moved out of the window. The import's window: what the check does not see, the import does not bill yet. The title Outlook holds, not one built from today's CRM name, is what the import reads: a namesake added later, a CRM rename or an adopted master's hand-made title all show. A deleted occurrence is the maintainer's own act, so it shows and does not alert. A single appointment taken up again is no instance, so the check must not read its occurrence as missing. A failing check alerts once, as billing's import does (`CalendarImportFailing`). The stored sync is the safety net for work left while the lesson calendar was unconfigured or a sync failed for good. |
| **P - Dry run** | `GRAPH__MODE` decides as for every Graph write. In `dry_run` the routes store their records as in `live`; the sync job logs `scheduling_write_planned` for each write it would send (the write, the series, time and occurrence day), changes no row - a row stays `pending`, a time `queued` - and stores its successor `DRY_RUN_RECHECK` (1 hour) later; the check stores no sync. The check only reads and runs in either mode. A pause lifted, or a skip undone, in `dry_run` leaves nothing behind (decisions K and M); a record left standing is written once the mode is `live`. | A series record is the wished-for state, and a `queued` time claims no event (billing's PD10). The maintainer can try the flows, read the planned writes and undo the trials before `live` ("Timeline"); nothing is ever created into the past (decision H), so a time queued for weeks starts at its next day once `live`. |
| **Q - School dates stay in the API** | Student dates, days off and public holidays are never written to Outlook; the week's all-day row reads them from the API (CS-15). | Cal.com counts every appointment of the lesson calendar as busy, so an all-day "Klassenarbeit" would close the whole day on the booking page; a timed or untitled one would show on billing's unassigned list. The roadmap's "How" names only series as calendar writes. |
| **R - Public holidays in code** | A pure table in `app/services/scheduling/holidays.py`: the nine nationwide holidays, the state holidays of `SCHEDULING__HOLIDAY_REGION` (state-wide ones only; "Public holidays") and two special days, Heiligabend and Silvester. Easter by the Gregorian computus. Unset region: nationwide only. | B2 and B3 need them; the rules are fixed by law and fit in a table, so no runtime dependency and no external service (both ask-first). "Heilige Drei Könige" in B3 implies a state; which is the maintainer's setting. B2's hints show "Heiligabend" and "Silvester". |
| **S - Days off** | Entered by hand: a name and a range (`scheduling.day_off`), for school holidays and periods such as exams. "Serien pausieren" is `POST /pauses` with the row's range, also once the day off has begun (decision K); a pause keeps no link to a day off. | B3's "+ Eintragen"; a pause is a domain action over a range, the day off only its source. "The site computes nothing", so the site sends the range as shown. |
| **T - "von dir"** | A student date answers `by_caller`: whether the person asking entered it (the stored principal). | B3 marks every row "von dir"; the only author today is the maintainer, and the column says whose entry it is when a second author comes (the student portal, goal 5). Reversible: a derived field. |
| **U - Why these are stored** | Series, times, occurrence rows, pauses, days off and student dates are domain data: the Mac and the iPad read the same, they outlive a session, the sync and the check jobs act on them, and the schedule (goal 2) and the student pages (goal 5) read them. | `AGENTS.md`: never a table for one frontend's workflow. |
| **V - No medium on the event** | The series event carries no location and no Teams meeting. The maintainer adds the Discord location or the Teams meeting to the master in Outlook once; the tagging of `calendar-categories.md` then sets its category on the master (its decision N writes a `seriesMaster` without a category). | The medium needs the student's meeting link, which the CRM does not hold; one hand edit per series, not per lesson. P1-1 brings it with `calendar-week.md`'s P1-6. |
| **W - Time zone** | `RECURRENCE_TIME_ZONE = "W. Europe Standard Time"` in `client.py` for `start`, `end` and `recurrenceTimeZone`. **Not verified** (CS-SP1): if the run shows occurrences off by an hour after a clock change, or a zone read back under another name, this decision is amended before `live`. | Graph documents Windows zone names for events; Berlin's rules are this zone's. |
| **X - States in the reads** | The API answers each upcoming occurrence's state, its hints and which of `skip` and `resume` it allows ("Reads"), and each series' rhythm, next occurrence and pause. | "The site computes nothing": states and allowed actions come from the API. |
| **Y - Exchange grant** | The grant of `billing.md`'s M27 (`calendar-week.md`'s decision V): `Application Calendars.ReadWrite` on the group scope; no new assignment, approved with M27 (ADR 0010 point 9 asks each feature for its own assignment; the new ADR M27 names is written by SF2-7 or CW-3, not here, as `Proposed`, for the maintainer to accept). The maintainer's run of CS-SP1 waits for no answer, as CW-SP1; `GRAPH__MODE=live` with series waits for that run and that ADR's acceptance; the code does not. _2026-12-21: SF2-7's [ADR 0012](../decisions/0012-lesson-mailbox-writes-use-the-group-grant.md) is accepted for an event's categories only; the ADR on event writes is CW-3's._ | The same role covers creating, changing and deleting events. |
| **Z - One series at a time** | Every write to a series - a route or a job storing an outcome - holds the series row `FOR UPDATE`; a pause over several series locks them in id order. Creating a series takes a transaction-scoped advisory lock on the student (`series_lock_key` in `series.py`) before decision C's check. No lock is held across a Graph call: a job sets a row `deleting` under the lock and commits before the delete, and stores an outcome only if the row still holds the state it read. | Two clicks or a click beside the job must not leave two rows for one occurrence or two running series; ordered locks keep a pause over all series from deadlocking with one over some. `deleting` tells a lift that the delete may already have left. |
| **AA - Release a frozen time** | `POST /series/{series_id}/times/{time_id}/release` lets go of a time whose master is `changed_in_calendar` or `gone`, once the maintainer has ended, replaced or deleted that Outlook series by hand: an open time ends the day before `from` (default today), its end counts as written (`calendar_until` = `valid_until`, `released_at` set), its `pending` rows become `kept` (`series_changed`), and nothing is written to Graph. The Outlook series stays as the maintainer left it. New times of the series then start after it (step 3). Any other time is `409 series_time_not_releasable`. | Decision N freezes such a time for good; without a way out its series could neither change nor end, and a new time beside it would put two events at one start. The record follows Outlook; the maintainer's hand change still wins. |
| **AB - Findings once per change** | A finding about a time is reported once: `series_time.reported_finding` holds the last label reported, a run reports a label only when it differs, and clears it when the condition ends. A finding about an occurrence row comes with the row's change, so once. One run returns one label - the first in the order of "Jobs" - and logs every finding (`scheduling_finding`). An `unknown` or ambiguous create holds only its own time and rows; the run goes on with the rest. | A handler returns one label per run (`app/workers/jobs.py`), and the check stores a sync every 15 minutes: without this, one ambiguous key or refused title would alert every 5 to 15 minutes and block the series' pause deletes. |

## Verified behavior

"Code" means read on `origin/main` on 2026-12-09; "Run" a recorded result in `billing.md`; "Docs" vendor
documentation as the existing scripts use it, not read again for this spec. Nothing here was run against Graph for
this spec.

| Question | Result |
|---|---|
| Does `calendarView` expand a series, and what identifies an occurrence? | Run (SP-CAL, Q16): yes; 70 days held 63 single instances, 48 occurrences, 14 exceptions. An occurrence moved in Outlook keeps `id`, `iCalUId` and `seriesMasterId` and becomes an `exception`. `originalStart` holds the planned start. Code: `calendar_view` already selects `seriesMasterId` and `originalStart` (`EVENT_FIELDS`). |
| What does the import do when an occurrence vanishes? | Code and `billing.md` "Deletions show" (SF4-5): only one that starts inside the read window can vanish; an untouched `planned` lesson that has not started goes with it, a `not_held` one is marked `vanished`, every other lesson stays and is flagged `vanished` and `changed`. `_untouched` counts a lesson moved by hand (`starts_at` other than its event's) as touched. |
| Does the import see a deleted occurrence as vanished? | Docs: a deleted occurrence is not returned by `calendarView` or `instances`. **Not verified (CS-SP1).** If it is, the table above applies; decision J keeps every `flags` case from being deleted. |
| Can `GraphClient` create a recurring event, change a range or read a master? | Code: no. `calendar-week.md` adds single-event writes and `event_instances` (CW-3, CW-4); `get_event(with_exceptions=True)` reads a master's `exceptionOccurrences` on the mailbox-row path only; `scripts/graph/probe_notifications.py` (`series_body`) creates a weekly series with a UTC start and a numbered range outside the app; its run (SP-2) has not happened. |
| Does a series created with a Windows zone keep its wall clock across a clock change; does `interval` 2 start in `startDate`'s week? | **Not verified (CS-SP1).** |
| Does a master read right after the create give back the pattern, range, zone, start and end as written (`SeriesMaster.matches`)? | **Not verified (CS-SP1).** If Graph normalises any of them, `matches` compares the normalised form, or every master would turn `kept` at the first check. |
| Are occurrence ids stable across reads, after a range-end `PATCH` and after a category `PATCH` of the master? | Stable across a move (Q16). The rest **not verified (CS-SP1)**: if a range change renames occurrences, billing would see every remaining occurrence vanish and come back. |
| Does `DELETE` on an occurrence's id through the calendar path remove only it; does a second answer `404`; does the master list it in `cancelledOccurrences`? | **Not verified (CS-SP1).** |
| Does a range-end `PATCH` keep past occurrences, exceptions (moved, with a category) and deleted occurrences? | **Not verified (CS-SP1).** Outlook's clients warn that changing a recurrence pattern drops exceptions; whether that holds for the range alone is the question. Decision N reports a loss; a loss leads to question 7's redesign of the series' writes before `live` with series. |
| Do the maintainer's hand-made masters read back in the form `SeriesMaster.matches` compares (zone name, range type, one day)? | **Not verified.** CS-18 lists only those that do; any other is ended by hand ("Going live"). |
| Does `instances` return an exception moved outside its window; does `$expand=exceptionOccurrences` with `originalStart` work on the calendar path? | **Not verified (CS-SP1).** Decisions N and O do not rely on the first: they read the master's exceptions. |
| Does the `KEY_PROPERTY_ID` filter find a series master once, also after an exception exists, and does `transactionId` stop a second recurring create? | **Not verified** (CW-SP1 for a single event, CS-SP1 for a master). |
| Does the tagging touch a series the knotum API creates? | Code (`classify`, `DEFAULT_CALENDAR_RULES`): the default rules need a Teams meeting, a phone location or a `discord.gg/` location; the event of decision E has none. Once the maintainer adds a Discord location, the master gets `Discord` (decision N there). |
| Are lesson appointments ever all-day? | Run (SP-CAL): none of 125. |
| Do the public holidays of "Public holidays" match each state's law? | **Not verified** against official lists; written from general knowledge - the rows `easter_sunday` and `whit_sunday` (BB, HE) in particular. CS-5's acceptance has the maintainer confirm the configured state's dates for 2027. Easter Sunday 2027 is 28 March, 2028 16 April (computus; the tests pin them). |

## What exists: reuse, change, rebuild

| Existing (file, symbol) | Verdict | Reason |
|---|---|---|
| `GraphClient` lesson-calendar methods of `calendar-week.md` - `create_event`, `EventDraft`, `CreatedEvent`, `delete_event`, `find_created_event`, `get_calendar_event`, `_require_lesson_calendar`, `CALENDAR_EVENT_TEMPLATE`, `KEY_PROPERTY_ID` (`app/integrations/graph/client.py`, `models.py`) | **change** (CS-2) | `EventDraft` gains `recurrence`; `create_event` sends a recurring draft as wall clock with `RECURRENCE_TIME_ZONE`. The rest is reused: deleting one occurrence is `delete_event` with its id. |
| `event_instances`, `LessonCalendarEvent` (CW-4) | **change** (CS-2) | `$select` gains `originalStart`, the model `original_start`: an occurrence is found by its planned start. Its `FIND_WINDOW` misses an exception moved farther, so a delete reads the master's exceptions first (step 4). |
| `GraphClient.calendar_view`, `CalendarEvent.series_master_id`, `original_start`, `EVENT_FIELDS` | **reuse** (CS-13, CS-18) | Already the lesson calendar's expanded read with both fields: the check reads one view for every series instead of instances per time, and the adoption finds hand-made masters in it. |
| `get_event(with_exceptions=True)`, `EventException`, `EXCEPTION_OCCURRENCES` (`client.py`, `models.py`) | **reuse**, unchanged, as the pattern of `get_series_master` | The `$expand` of a master's exceptions and the refusal of a paged expansion; `get_event` itself stays on the mailbox-row path of the tagging. |
| `_Deadline.run_write`, `_write`, `id_segment`, `GRAPH_ID`, `PlannedRequest` | **reuse** | Sent once, `OutcomeUnknownError` on a cut, the id check, `dry_run`. |
| `tests/integrations/graph/fake_graph.py` | **change** (CS-2) | Answers a recurring create, the master read with exceptions, the range `PATCH` and `instances` with `originalStart`. |
| `tests/fixtures/graph/g2-series-*.json`, `g5-*-clock-change.json` | **reuse**, unchanged | Recorded `calendarView` reads of real series (fixtures are never patched, `app/integrations/AGENTS.md`): the check's view tests (CS-13) and SER-1's clock-change expectations read them. |
| `scripts/graph/probe_notifications.py` (`series_body`, `_instances`), `probe_offers.py` (CW-SP1) | **reuse** as the shape of CS-SP1 | Sign-in, refusals, cleanup and safe output exist. |
| `scheduling.outlook_event`, `outlook_event_kind`, `outlook_event_state` (CW-5) | **change** (CS-4, CS-18) | The kind gains `series` and `resumed_occurrence`; states and checks unchanged. CS-18 also records an adopted master the knotum API did not create: `created`, its id, `starts_at` and `ends_at` of its first occurrence, its `show_as` and a `transaction_id` never sent; `DATABASE_SCHEMA.md`'s line for the table says so. |
| `create_events`, `resolve_events`, `remove_event`, `RECONCILE_DELAY`, `DRY_RUN_RECHECK` (`app/services/scheduling/outlook.py`, CW-7 to CW-9) | **reuse** | The create's four steps, the find by key, the read-first delete of a single appointment, and the write timing every scheduling job shares. `create_events` commits the caller's pending rows together with their links in one transaction (stated in `calendar-week.md`'s "Graph-write foundation"). An `unknown` or ambiguous answer of `resolve_events` holds only its own time (decision AB). |
| `lesson_title`, `calendar_roster` (`app/services/billing/calendar.py`, CW-2), `propose` (`calendar_rules.py`) | **reuse** | Decision F; the check (decision O) and CS-18 read the title Outlook holds with `propose` over `calendar_roster`. |
| `_untouched`, `_vanished` (`app/services/billing/calendar.py`, SF4-5) | **reuse**, unchanged, behind `vanish_effects` (CS-1) | Billing's rule of what a vanishing does; scheduling asks, never copies it. `vanish_effects` finds a lesson by its own start or its linked event's last-seen start, so a lesson moved by hand is `flags`, as `_untouched` treats it. |
| `billing.calendar_event` (`CalendarEvent.starts_at`, `Lesson.calendar_event_id`) | **reuse**, read only through `vanish_effects` | The last-seen start of a lesson's occurrence (decision J). |
| `import_calendar`, `_propose` | **reuse**, unchanged | Makes lessons of series occurrences and of single appointments taken up again; removes or flags as "Deletions show" says. |
| `IMPORT_DAYS_AFTER` (`app/services/billing/jobs.py`, SF4-4) | **reuse** | The check's window and step 2's horizon (decision O). |
| `berlin_midnight`, `BILLING_TIME_ZONE` (`app/services/billing/berlin.py`) | **reuse** | Berlin day boundaries for occurrences, pauses and the check. |
| `Lesson`, `uq_lesson_student_start`, `confirmed_at`, `billing.lesson_charge` | **reuse**, read only through `vanish_effects` | Decisions J and M. |
| `record_cancellation`, `mark_cancelled_category` (SF2-5, SF2-7) | **reuse**, unchanged | `Abgesagt` makes an occurrence an exception: decision N keeps it. B4's series pause is a second request after the cancellation (CS-12); an in-time cancellation is `not_held`, so its occurrence goes (decision L). |
| `require_named_student` (`app/services/billing/students.py`), `display_names` (`app/services/crm/names.py`, SF2-4) | **reuse** | The series' student; names in reads. |
| `get_student_payer`, `StudentPayer.manual_billing` (`app/services/billing/payers.py`) | **reuse** (CS-6) | The `manual_billing` marker of a series ("Reads"), as `calendar-week.md`'s markers read it. |
| `billing.prepaid_account`, `route_lesson` (SFP-1a of `billing.md`) | **reuse** once they exist (CS-6b) | The `prepaid` marker: the payer's account whose window holds the day - billing's own routing rule. |
| `UnknownStudentError`, re-exported by `app/services/scheduling/errors.py` (CW-5) | **reuse** | The series' and the student date's student. |
| `SubjectLabel`, `Minutes` (`app/api/v1/billing/schemas.py`) | **reuse**, the API package's allowed import (decision A of `calendar-week.md`) | A series' subject and minutes follow the lesson's rules. |
| `Scope.SCHEDULING_READ`, `SCHEDULING_WRITE` (CW-5), `tests/auth/test_scopes.py` | **change** (CS-6) | The scopes are reused; their descriptions name only the schedule, free slots and offers and widen to series, pauses and school dates, and the inventory test follows. |
| `enqueue`, `enqueue_many` (`app/services/jobs/queue.py`), `Handler`, `JobContext` | **reuse** | Two new kinds. A twin due later is pulled forward, which is why the check stores no sync in `dry_run` (decision P). |
| `HANDLERS`, `store_start_jobs` (`app/workers/jobs.py`) | **change** (CS-9, CS-13) | Register the kinds; the start stores the check when the lesson calendar is configured. |
| `report_finding`, `REPORT_LABEL` | **reuse** | Every finding of "Jobs" matches `REPORT_LABEL`; decision AB keeps each to one report per change. |
| `EXTERNAL_LINKS` (`app/services/crm/parties.py`), `LINKS` (`tests/db/crm/test_crm_party_delete_api.py`) | **change** (CS-4, CS-14) | Rows `series` and `student_date`. |
| `Settings` (`app/core/config.py`), `.env.example` | **change** (CS-5) | `SchedulingSettings` nested as `scheduling`. |
| `get_schemata`, `migrations/env.py` | **reuse** | The schema exists from CW-5. |
| `OPENAPI_TAGS`, the scheduling router (CW-6); `PAGED_ENDPOINTS` (`tests/api/test_openapi_contract.py`) | **reuse**; **change** (CS-5, CS-6, CS-11, CS-14) | New paged lists are pinned while `PAGED_ENDPOINTS` exists (the test-budget stack removes it). |
| `ROUTES` (`tests/api/test_route_contract.py`, the test-budget stack) | **change** (every route slice) | One row per new route (scope, error rows); the scheduling API package is already in the parametrize list of `test_the_endpoints_neither_catch_errors_nor_raise_http_exceptions_and_type_every_parameter_by_an_alias` (CW-6). Before that stack lands, the per-domain files it replaces take the same rows ("Test contract"). |
| `test_the_rule_modules_import_only_their_allowlist_and_read_no_clock` (`tests/test_architecture.py`) | **change** (CS-3, CS-5) | Its module list (CW-10 adds `schedule_rules.py`) gains `series_rules.py` and `holidays.py`. The boundary rows `scheduling-services` and `scheduling-api` of `test_each_layer_imports_nothing_of_app_but_what_its_boundary_allows` (CW-5) stay. |
| `tag_event`, `classify`, decision N and P (`app/services/calendar/`, `calendar-categories.md`) | **reuse**, untouched | Decision V. Each occurrence delete triggers a `tag_event` read that answers `404`, which that arc treats as ordinary load. |
| `calendar-categories.md` non-goal "Touching an occurrence or an exception of a series"; row CAL-1 in `docs/testing.md` | **change** (CS-9) | An **Amended** line in its status block scopes it to the tagging; CAL-1 takes the wording of `billing.md`'s SF2-7, written by whichever of SF2-7 and CS-9 lands first and checked by the other. CS-9's acceptance criteria hold both texts. Not edited by this spec's PR. |
| `billing.md` "Deletions show", the Configuration row `GRAPH__MODE` | **change** (this spec's PR, pointers) | One paragraph names `vanish_effects` (CS-1) and its caller; the rules of the table stay. The `GRAPH__MODE` row names the series writes (CS-2) beside `calendar-week.md`'s (CW-3). |
| `calendar-week.md` item table of "The schedule", "Graph-write foundation" | **reuse** | The "left out" row names `offer_slot` events only, so a series occurrence and a single appointment taken up again still show as lessons; `create_events` commits the caller's links with its pending rows. Both are stated in `calendar-week.md` itself; `event_instances` gains `originalStart` here (CS-2). |
| `docs/PROJECT.md` principle 3 and roadmap | **reuse**, unchanged | Principle 3 already counts a call a domain rule needs as no push, so no principle changes (non-goals). Naming the scheduling arc in the numbered roadmap is left to a later change of the sketch, outside this spec's PR. |
| `AGENTS.md` "Data and secrets", the sentence on `just worker-jobs` | **reuse** (CW-8, CW-9) | It names `scheduling.*` jobs and their writes to the lesson calendar already. |
| `PreferredMeetingTool` (`app/core/db/models/core/student.py`) | **reuse** in P1-1 only | The medium waits (decision V). |
| `PASSES` (`app/workers/housekeeping.py`) | **untouched** | No pass deletes series data or student dates (questions 1 and 3). _Amended 2026-12-13: was **reuse** in P1-3 for retention passes._ |
| `docs/testing.md` | **change** (CS-1) | The area "Scheduling: series and school dates". |
| `ARCHITECTURE.md`, `DATABASE_SCHEMA.md`, `app/integrations/AGENTS.md` | **change** (the slice that changes what they describe) | Standing criterion. |

## Series

### Records

```text
series        student, subject, week_a_monday, ended_on?
series_time   weekday (ISO 1-7), start_time, minutes, every_weeks (1 | 2), week (a | b, only for 2),
              valid_from, valid_until?, its master (an outlook_event of kind series), calendar_until?,
              ended_by_pause?, released_at?, reported_finding?, checked_at?
```

`calendar_until` is the range end the master holds as the knotum API last wrote it (null: no end); an end is due
while it differs from `valid_until`. The first occurrence's start is the master's `outlook_event.starts_at`; before
the master exists it is `first_day` (decision H).

A time's **calendar state**, answered on every read:

| `calendar_state` | When |
|---|---|
| `queued` | No master yet, and the time has an occurrence to write (also while held, step 3). |
| `none` | No master, and none to write: the time ended before its first day. |
| `writing` | Master `pending` or `unknown`, or `created` with an end due (also while held, step 2). |
| `in_calendar` | Master `created`, `calendar_until` equal to `valid_until`. |
| `failed` | Master `failed`. Saving the times again retries (decision I). |
| `changed_in_calendar` | Master `kept` (decision N), not released. |
| `gone` | Master `deleted` though the record still wants it, not released. |
| `removed` | Master `deleted` by the knotum API because the time ended before its first occurrence. |
| `released` | `released_at` set (decision AA). |

### Occurrences

The rule (`occurrences` in `app/services/scheduling/series_rules.py`): from the first day, every `every_weeks` weeks
on the time's weekday, up to `valid_until`; each start is the Berlin wall clock converted to UTC. A start in 02:00 to
02:59 is refused by the request model (the hour Berlin skips once a year). A time must end by 24:00.

`scheduling.series_occurrence` holds one row for each occurrence the knotum API acted on or found changed - never for
an occurrence as planned:

| `cause` | Set by |
|---|---|
| `skip` | `POST .../skip` |
| `pause` | `POST /pauses` (with `pause_id`; decision K moves it between pauses) |
| `calendar` | `scheduling.check_series` |

| `state` | Means |
|---|---|
| `pending` | A delete is due (the occurrence, or the row's single appointment) and has not begun; a lift or a resume may drop the row. |
| `deleting` | The job is deleting it (set and committed right before the read-first delete, decision Z). |
| `deleted` | Gone from Outlook: deleted by the knotum API, found gone, or deleted by hand (`calendar`). |
| `kept` | Not deleted, with `kept_reason`: `lesson` (decision J), `started`, `changed_in_calendar` (an exception), `series_changed` (master `kept`, gone or released). |
| `moved` | Found as an exception at another start (`calendar` only). |
| `resuming` | Taken up again; the single appointment is due. |
| `resumed` | Taken up again; `resumed_event_id` names the single appointment's `outlook_event`. |

A resume whose create `failed` returns the row to `deleted`; one `unknown` stays `resumed` until resolved. The check
owns `calendar` rows in `deleted` and `moved` only (decision O). When a time ends (decision I, L), its rows from
`from` on follow decision I: taken-up ones become `pending`, the rest go with the change.

### Sync

`scheduling.sync_series` (decision G), per series, connects the lesson-calendar client - a failing connect fails the
attempt - and works through, at most `MAX_WRITES_PER_RUN` (20) writes per run - with more left it stores its
successor due at once. A time's master is read at most once per run (`get_series_master`, with its exceptions).

1. **Resolve.** Each `pending` or `unknown` `outlook_event` of the series is found by its key (`resolve_events`).
   One still `unknown` afterwards - not found yet, or found twice (`SeriesEventAmbiguous`) - holds only what depends
   on it: a master its time's end and rows, a single appointment its row. The other steps go on for the rest, and
   the run stores its successor due `RECONCILE_DELAY` (5 minutes) later.
2. **Ends.** For each time with an end due, its master `created` and not released, read the master; first match
   wins:
   1. `None`: the master is `deleted` (`SeriesGone`).
   2. Pattern, start, length or range start other than the record's: `kept` (`SeriesChangedInCalendar`).
   3. Range end equal to `valid_until`: the knotum API's own write whose answer was lost - store `calendar_until`,
      no finding.
   4. Range end other than `calendar_until`: `kept` (`SeriesChangedInCalendar`).
   5. Otherwise `ending` (CS-3) runs again, with fresh `vanish_effects` and `now`, over the occurrences after
      `valid_until` up to the end the master holds and at most `IMPORT_DAYS_AFTER` days ahead (later ones have no
      lesson). The same end: write it. A later end day (leading occurrences that must stay or have started since
      the request): `valid_until` moves to it (`scheduling_end_moved`), and that end is written. A refusal (one that
      must stay after one that may go): nothing is written, `SeriesEndBlocked`; the next sync tries again.
   6. Writing: a master whose first occurrence still lies after now and whose time has no occurrence on or before
      `valid_until` is deleted (`delete_event`, then `deleted`); otherwise read the occurrences (decision N),
      `set_series_range`, store `calendar_until`, read again.
3. **Creates.** For each time without a master that has an occurrence to write. A time is held - it stays `queued`,
   `SeriesEndNotWritten` - while an ended, unreleased time of the series it `collides` with has an end due or its
   master `kept`, `pending` or `unknown`. Otherwise: `lesson_title` (decision F), then `first_day`, no earlier than
   the day after the `valid_until` of each ended time of the series it collides with; then one `outlook_event` of
   kind `series` with the time's link, committed `pending`, and `create_event` with the recurrence of decision E
   (range `endDate` when `valid_until` is set) - the four steps of `create_events`.
4. **Deletes.** For each `pending` row not held: `vanish_effects` again and the start after now, else `kept`
   (`lesson` or `started`). Then `deleting`, committed. A row with a single appointment (`resumed_event_id`):
   `remove_event` (read first; changed by hand: `kept`, `changed_in_calendar`), then `deleted`; one still `pending`
   or `unknown` waits for step 1. Otherwise the master must be `created` and not released (else `kept`,
   `series_changed`; `queued`, `pending` or `unknown` leaves the row `pending`). An exception among the master's
   with that `originalStart`, wherever it went: `kept`, `changed_in_calendar`, `SeriesOccurrenceChanged`. Else
   `event_instances` over `original_start` plus or minus `FIND_WINDOW` (7 days) finds it by `originalStart`: an
   `occurrence` at its planned start - `delete_event` with its id, then `deleted`; none - `deleted`.
5. **Resumes.** For each `resuming` row: `vanish_effects` again; a lesson at that start, or an exception among the
   master's with that `originalStart`, returns it to `deleted` with `SeriesResumeBlocked`. Otherwise one
   `outlook_event` of kind `resumed_occurrence` at the occurrence's start and the time's minutes, `showAs` `busy`,
   created as in step 3; the row becomes `resumed`.

Each write once per attempt; an unknown outcome of a read-first write fails the attempt, and the retry reads first
(CAL-7) - a `deleting` row is read again, never deleted blind. In `dry_run`, decision P.

## Pauses

| Pause | Stores | Lift |
|---|---|---|
| With `last_day` (decision K) | One `series_occurrence` row per occurrence in the range after now, by the rules of decision K: new, kept with another open pause, left as a skip or calendar row, or taken over. | For `series_ids` or every series still paused: rows covered by another open pause pass to the earliest; `pending` ones go; `deleted` ones of open times become `resuming`; `kept` ones stay. Refused while one is `deleting`. |
| Without (decision L), one series | Each open time of the series ends: `valid_until`, `ended_by_pause_id`. | `resume_from` (today or later, default today): a copy of each time the pause ended - same weekday, start, minutes, rhythm and week - from that day. |

`scheduling.pause_series` holds which series a pause covers and, per series, `lifted_at`; the pause's own `lifted_at`
is set when the last of them is lifted. A pause is **open for a series** while that series' `lifted_at` is null.
Both kinds store `scheduling.sync_series` for each series they touch. A series answers as `pause` the earliest pause
open for it whose `last_day` is today or later, or without end. A lift answers the pause; lifting it again for
series already lifted answers it unchanged. A pause names only series open when it was entered; one entered on a day
off covers no series created later. A time created or adopted while a pause open for its series lies ahead gets that
pause's rows (CS-11, CS-18).

## Reads

A series is `open` while `ended_on` is null or after today, else `ended`. A series with `ended_on` set refuses
`PUT /times` and an end from another day (`series_ended`); skip, resume and pause act on its occurrences before
`ended_on`. `GET /series` - `Page[SeriesSummary]`, open series by default, in the order of their first open time's
weekday and start, series without an open time last, newest first; filters `state` (`open`, `ended`), `student_id`,
and `lesson_id` (the open series whose time has an occurrence at that lesson's student and start - B4 shows "Serie ab
hier pausieren" only for one).

```text
SeriesSummary   id, student {id, name}, subject, state (open | ended), times[] {id, weekday, start_time, minutes,
                every_weeks, week?, calendar_state}, rhythm? {kind: weekly | fortnightly | alternating | mixed,
                per_week?}, next_starts_at?, pause? {id, first_day, last_day?}, calendar_state, markers[]
Series          SeriesSummary + week_a_monday, since, ended_on?, previous_times[] {weekday, start_time, minutes,
                every_weeks, week?}, times[] + {valid_from, valid_until?, checked_at?}, upcoming[], pauses[] {id,
                first_day, last_day?}
Occurrence      time_id, day, starts_at, ends_at, state, kept_reason?, in_progress, hints[] {kind: public_holiday |
                special_day | day_off, key?, name}, can_skip, can_resume
```

- `rhythm`: `weekly` when every time is weekly (`per_week` their number: B2's "2× pro Woche"), `fortnightly` when
  every time is fortnightly in one week, `alternating` when fortnightly times fall in both weeks ("14-täglich im
  Wechsel"), else `mixed`; over the open times, null without one (an ended series, or one created empty for CS-18).
- `since`: the latest `valid_from` of the open times; `previous_times`: the times that ended the day before it
  ("vorher Mo + Fr").
- `next_starts_at`: the first upcoming occurrence whose state is `planned`, `kept` or `resumed`.
- A series' `calendar_state`: the first of `failed`, `changed_in_calendar`, `gone`, `writing`, `queued` that one of
  its times has, else `none` without an open time, else `in_calendar`.
- `pauses[]`: the pauses open for the series.
- `markers[]` (B2's "BuT" and "Vorkasse" on the subject line), by the rule of `calendar-week.md`'s markers with the
  student's payer now (`get_student_payer`): `manual_billing` when that payer is billed by hand (CS-6); `prepaid`
  when that payer has a `billing.prepaid_account` whose window holds the Berlin day of `next_starts_at`, or today
  without one (CS-6b).
- `upcoming`: the next `UPCOMING_LIMIT` (6) occurrences of the open times from now, in start order, whatever their
  state:

| Row | `state` | `can_skip` | `can_resume` | B2 |
|---|---|---|---|---|
| none | `planned` | `vanish_effects` is not `flags` and the time is not `changed_in_calendar` | no | hint, "aussetzen" |
| `pause`, `pending`, `deleting` or `deleted` | `paused` | no | no | "pausiert" |
| `skip`, `pending` | `skipped` | no | yes: undoes the skip | "ausgesetzt", "wieder aufnehmen" |
| `skip`, `deleting` | `skipped` | no | no | "ausgesetzt" |
| `skip`, `deleted` | `skipped` (`paused` inside a pause open for the series) | no | no lesson at that start and no pause open for the series covers it | "ausgesetzt", "wieder aufnehmen" |
| `calendar`, `deleted` | `deleted_in_calendar` (`paused` inside a pause open for the series) | no | as for `skip`, `deleted` | "im Kalender gelöscht", "wieder aufnehmen" |
| `calendar`, `moved` | `moved_in_calendar` | no | no | - |
| `kept` | `kept`, with `kept_reason` | `kept_reason` `lesson` or `started` and `vanish_effects` now not `flags` | no | - |
| `resuming` or `resumed` | `resumed` | yes | no | "aussetzen" |

`in_progress` is true for `pending`, `deleting` and `resuming`. `hints`: the day's public holiday or special day and
every day off that covers it. Reads call no Graph; one query each for rows, lessons (`vanish_effects`, all pairs of
the page) and names per page, and `get_student_payer` once per student of the page (billing has no batch read of
payers; one is added only if a test shows the cost).

## School dates and public holidays

- **Student dates** (CS-14, question 1). `scheduling.student_date`: a student, a subject, a kind - `exam`
  ("Klassenarbeit"), `test`, `submission` ("Abgabe"), `other` -, a Berlin day and an optional topic of at most
  `TOPIC_MAX_LENGTH` (200) characters. No grade, no result, no time. `GET /student-dates` filters `when`
  (`upcoming`: today and later, soonest first; `past`: newest first) and `student_id`; an item answers `id`,
  `student` {`id`, `name`}, `subject`, `kind`, `day`, `topic?`, `by_caller` (decision T). The topic is never logged.
  Past dates are kept for the maintainer's look back: no pass deletes them, only the maintainer's own
  `DELETE /student-dates/{date_id}`, and the student's party cannot be deleted while one exists (`EXTERNAL_LINKS`, as
  billing's rows under its PD9).
- **Days off** (CS-5). `scheduling.day_off`: a name of 1 to 100 characters and a range. `GET /days-off` lists those
  whose `last_day` is today or later by default (`from` moves that day), soonest first.
- **Public holidays** (CS-5). `GET /public-holidays?from=&to=` (at most `MAX_HOLIDAY_DAYS`, 400) answers `region`
  and `days[]` {`day`, `key`, `name`, `kind`: `public_holiday` | `special_day`}. Names are the German official names,
  data like a subject label.

### Public holidays

`E` is Easter Sunday. State-wide holidays only; a holiday of some communities (Mariä Himmelfahrt in parts of
Bavaria, Fronleichnam in parts of Saxony and Thuringia, the Augsburger Friedensfest) is left out. Not verified
against official lists ("Verified behavior").

| `key` | `name` | Day | Where |
|---|---|---|---|
| `new_year` | Neujahr | 1 Jan | all |
| `epiphany` | Heilige Drei Könige | 6 Jan | BW, BY, ST |
| `womens_day` | Internationaler Frauentag | 8 Mar | BE, MV |
| `good_friday` | Karfreitag | E - 2 | all |
| `easter_sunday` | Ostersonntag | E | BB, HE |
| `easter_monday` | Ostermontag | E + 1 | all |
| `labour_day` | Tag der Arbeit | 1 May | all |
| `ascension` | Christi Himmelfahrt | E + 39 | all |
| `whit_sunday` | Pfingstsonntag | E + 49 | BB, HE |
| `whit_monday` | Pfingstmontag | E + 50 | all |
| `corpus_christi` | Fronleichnam | E + 60 | BW, BY, HE, NW, RP, SL |
| `assumption` | Mariä Himmelfahrt | 15 Aug | SL |
| `childrens_day` | Weltkindertag | 20 Sep | TH |
| `german_unity` | Tag der Deutschen Einheit | 3 Oct | all |
| `reformation_day` | Reformationstag | 31 Oct | BB, HB, HH, MV, NI, SN, ST, SH, TH |
| `all_saints` | Allerheiligen | 1 Nov | BW, BY, NW, RP, SL |
| `repentance_day` | Buß- und Bettag | the Wednesday before 23 Nov | SN |
| `christmas_day` | 1. Weihnachtstag | 25 Dec | all |
| `boxing_day` | 2. Weihnachtstag | 26 Dec | all |

Special days: `christmas_eve` (Heiligabend, 24 Dec) and `new_years_eve` (Silvester, 31 Dec), everywhere.

## Graph writes

For the lesson-calendar client only (`_require_lesson_calendar`); every path names the confirmed calendar's id
(SCH-6).

| Method | Request | Returns |
|---|---|---|
| `create_event(draft)` with `draft.recurrence` | `POST CALENDAR_EVENTS_TEMPLATE`, the body of decision E | `CreatedEvent` or `PlannedRequest` |
| `get_series_master(event_id)` | `GET CALENDAR_EVENT_TEMPLATE`, `$select=id,type,start,end,showAs,attendees,recurrence`, `$expand=exceptionOccurrences($select=id,originalStart,start)`; a paged expansion is refused, as `get_event` does | `SeriesMaster`, or `None` on `404` |
| `set_series_range(event_id, recurrence)` | `PATCH CALENDAR_EVENT_TEMPLATE`, body `{"recurrence": ...}` only - the whole pattern and range | `None`, or `PlannedRequest` |
| `delete_event(event_id)` (CW-3) | `DELETE` of a master, an occurrence or a single appointment | `None` once gone, or `PlannedRequest` |
| `event_instances(event_id, start, end)` (CW-4) | `$select` gains `originalStart` | `LessonCalendarEvent` list with `original_start` |
| `calendar_view(start, end)` (existing) | unchanged | `CalendarEvent` list with `series_master_id` and `original_start` |

`WeeklyRecurrence` (`app/integrations/graph/models.py`): `interval` (1 or 2), `day` (a weekday), `first_day`,
`last_day` (null: `noEnd`); it builds the JSON of decision E. `SeriesMaster` keeps `id`, `type`, `start`, `end`,
`show_as`, `has_attendees` (whether `attendees` is non-empty; no address is kept), the recurrence as read and
`exceptions` (`id`, `original_start`, `start`); `matches(expected)` is false for any other
pattern type, interval, day, zone or range - also a pattern Graph sends that the model does not know - and compares
the form CS-SP1 shows Graph to give back. No read model keeps a subject.

## Tables

Schema `scheduling`. Every table has `id UUID PRIMARY KEY` and `TimestampMixin`; who wrote a row is
`principal_type` and `principal_id` (a job writes `job` and its kind).

```sql
scheduling.outlook_event_kind gains 'series', 'resumed_occurrence'               -- CS-4
scheduling.series_week = ('a', 'b')
scheduling.occurrence_cause = ('skip', 'pause', 'calendar')
scheduling.occurrence_state = ('pending', 'deleting', 'deleted', 'kept', 'moved', 'resuming', 'resumed')
scheduling.kept_reason = ('lesson', 'started', 'changed_in_calendar', 'series_changed')
scheduling.student_date_kind = ('exam', 'test', 'submission', 'other')            -- CS-14

-- scheduling.series  (CS-4)
student_party_id UUID NOT NULL REFERENCES core.party(id) ON DELETE RESTRICT     -- EXTERNAL_LINKS kind 'series'
subject TEXT NOT NULL
week_a_monday DATE NOT NULL                       -- ck_series_week_a_monday: EXTRACT(ISODOW) = 1
ended_on DATE NULL                                -- the first day without the series
UNIQUE (student_party_id, subject) WHERE ended_on IS NULL                       -- uq_series_open (decision C)

-- scheduling.pause  (CS-4)
first_day DATE NOT NULL
last_day DATE NULL                                -- ck_pause_days: last_day >= first_day; NULL: no end (decision L)
lifted_at TIMESTAMPTZ NULL                        -- set when no series of it is still paused
resume_from DATE NULL                             -- ck_pause_resume: only with last_day NULL and lifted_at set

-- scheduling.pause_series  (CS-4)
pause_id UUID NOT NULL REFERENCES scheduling.pause(id) ON DELETE RESTRICT
series_id UUID NOT NULL REFERENCES scheduling.series(id) ON DELETE RESTRICT
lifted_at TIMESTAMPTZ NULL                        -- the pause lifted for this series (decision K)
PRIMARY KEY (pause_id, series_id)                 -- no id, no timestamps

-- scheduling.series_time  (CS-4)
series_id UUID NOT NULL REFERENCES scheduling.series(id) ON DELETE RESTRICT
weekday SMALLINT NOT NULL                         -- ck_series_time_weekday: 1 to 7, ISO
start_time TIME NOT NULL                          -- whole minute (ck_series_time_start)
minutes INTEGER NOT NULL                          -- ck_series_time_minutes: > 0, % 15 = 0, start_time + minutes <= 24:00
every_weeks SMALLINT NOT NULL                     -- ck_series_time_every_weeks: 1 or 2
week series_week NULL                             -- ck_series_time_week: (every_weeks = 2) = (week IS NOT NULL)
valid_from DATE NOT NULL
valid_until DATE NULL                             -- ck_series_time_valid: valid_until >= valid_from - 1
outlook_event_id UUID NULL UNIQUE REFERENCES scheduling.outlook_event(id) ON DELETE RESTRICT   -- the master
calendar_until DATE NULL
ended_by_pause_id UUID NULL REFERENCES scheduling.pause(id) ON DELETE RESTRICT
released_at TIMESTAMPTZ NULL                      -- ck_series_time_released: released_at IS NULL OR valid_until IS NOT NULL
reported_finding TEXT NULL                        -- ck_series_time_finding: one of the time labels of "Jobs" (decision AB)
checked_at TIMESTAMPTZ NULL
INDEX (series_id) WHERE valid_until IS NULL

-- scheduling.series_occurrence  (CS-4)
series_time_id UUID NOT NULL REFERENCES scheduling.series_time(id) ON DELETE RESTRICT
original_start TIMESTAMPTZ NOT NULL               -- the planned start, Graph's originalStart
cause occurrence_cause NOT NULL
pause_id UUID NULL REFERENCES scheduling.pause(id) ON DELETE RESTRICT  -- ck_occurrence_pause: (cause = 'pause') = (pause_id IS NOT NULL)
state occurrence_state NOT NULL
kept_reason kept_reason NULL                      -- ck_occurrence_kept: (state = 'kept') = (kept_reason IS NOT NULL)
resumed_event_id UUID NULL UNIQUE REFERENCES scheduling.outlook_event(id) ON DELETE RESTRICT
                                                  -- ck_occurrence_resumed: state = 'resumed' -> resumed_event_id IS NOT NULL
                                                  -- ck_occurrence_calendar: cause = 'calendar' -> state <> 'pending' AND state <> 'deleting'
UNIQUE (series_time_id, original_start)           -- uq_series_occurrence

-- scheduling.day_off  (CS-5)
name TEXT NOT NULL                                -- 1 to 100 characters; never logged
first_day DATE NOT NULL
last_day DATE NOT NULL                            -- ck_day_off_days: last_day >= first_day

-- scheduling.student_date  (CS-14)
student_party_id UUID NOT NULL REFERENCES core.party(id) ON DELETE RESTRICT     -- EXTERNAL_LINKS kind 'student_date'
subject TEXT NOT NULL
kind student_date_kind NOT NULL
day DATE NOT NULL
topic TEXT NULL                                   -- at most 200 characters; never logged
INDEX (day)
```

A `calendar` row taken up again and then skipped is `pending` with its single appointment; it keeps cause `calendar`
only while it is `deleted` or `moved` - a resume or a new pause sets the cause the action has (`skip` for a resume's
later skip, `pause` for a pause), so `ck_occurrence_calendar` holds.

No table holds a title, a Graph id outside `outlook_event.event_id`, or a calendar name.

Constants: `MAX_SERIES_TIMES` (7), `UPCOMING_LIMIT` (6) in `app/services/scheduling/series_rules.py`;
`MAX_WRITES_PER_RUN` (20) and `FIND_WINDOW` (7 days) in `app/services/scheduling/series_sync.py`; `RECONCILE_DELAY`
(5 minutes) and `DRY_RUN_RECHECK` (1 hour) are reused from `app/services/scheduling/outlook.py` (CW-7);
`CHECK_INTERVAL` (15 minutes) in `series_check.py`; `MAX_PAUSE_DAYS` (366) in `pauses.py`; `MAX_HOLIDAY_DAYS` (400),
`PUBLIC_HOLIDAYS`, `SPECIAL_DAYS` in `holidays.py`; `TOPIC_MAX_LENGTH` (200) in `student_dates.py`;
`RECURRENCE_TIME_ZONE` in `app/integrations/graph/client.py`.

## Route map

Under `/api/v1/scheduling`, tag `scheduling`. R is `scheduling:read`, W is `scheduling:write`. `{day}` is a Berlin
day, `YYYY-MM-DD`. A create answers `201` with a `Location` header, as `create_lesson` does.

| Method and path | Scope | Slice | Does |
|---|---|---|---|
| `GET /series` | R | CS-6 (`lesson_id`: CS-12) | `Page[SeriesSummary]` ("Reads"). |
| `POST /series` | W | CS-7 | `student_id`, `subject`, `valid_from` (default today), `week_a_monday?`, `times[]` (1 to `MAX_SERIES_TIMES`; from CS-18 also empty, for a series that only adopts); `201` with the `Series`, `Location` `/series/{id}`. |
| `GET /series/{series_id}` | R | CS-6 | The `Series`. |
| `PUT /series/{series_id}/times` | W | CS-8 | `from?`, `times[]`: decision I; `200` with the `Series`; an unchanged list without a `failed` time stores nothing. |
| `POST /series/{series_id}/end` | W | CS-8 | `from?`: decision I; ending again from the same day answers the series unchanged, from another day `series_ended`. |
| `POST /series/{series_id}/times/{time_id}/release` | W | CS-17 | `from?`: decision AA; `200` with the `Series`. |
| `GET /series/{series_id}/adoptable` | R | CS-18 | `Page[AdoptableMaster]`: the hand-made masters the series may adopt, read from Graph in the request (`502 calendar_unavailable` when that fails). |
| `POST /series/{series_id}/times/adopt` | W | CS-18 | One `AdoptableMaster`; `200` with the `Series`. |
| `POST /series/{series_id}/times/{time_id}/occurrences/{day}/skip` | W | CS-10 | Decision M; `200` with the `Occurrence`. |
| `POST /series/{series_id}/times/{time_id}/occurrences/{day}/resume` | W | CS-10 | Decision M; `200` with the `Occurrence`. |
| `GET /pauses` | R | CS-11 | `Page[Pause]`, newest first; filter `state` (`open` default: open for at least one series, `lifted`). |
| `POST /pauses` | W | CS-11 (no end: CS-12) | `series_ids?`, `first_day`, `last_day?` (null only with exactly one series id); `201` with the `Pause`, `Location` `/pauses/{id}`. |
| `GET /pauses/{pause_id}` | R | CS-11 | The `Pause`. |
| `POST /pauses/{pause_id}/lift` | W | CS-11 (`resume_from`: CS-12) | `series_ids?`, `resume_from?`; `200` with the `Pause`. |
| `GET /days-off` | R | CS-5 | `Page[DayOff]`. |
| `POST /days-off` | W | CS-5 | `name`, `first_day`, `last_day`; `201` with the `DayOff`, `Location` `/days-off/{id}`. |
| `DELETE /days-off/{day_off_id}` | W | CS-5 | `204`. |
| `GET /public-holidays` | R | CS-5 | "School dates and public holidays". |
| `GET /student-dates` | R | CS-14 | `Page[StudentDate]`. |
| `POST /student-dates` | W | CS-14 | `201` with the `StudentDate`, `Location` `/student-dates/{id}`. |
| `PATCH /student-dates/{date_id}` | W | CS-14 | `subject`, `kind`, `day`, `topic`. |
| `DELETE /student-dates/{date_id}` | W | CS-14 | `204`. |

A `Pause` shows `id`, `first_day`, `last_day?`, `lifted_at?`, `resume_from?`, `series[]` {`id`, `student` {`id`,
`name`}, `subject`, `lifted_at?`} and `occurrences` {`pending`, `deleting`, `deleted`, `kept`, `resuming`,
`resumed`} - counts of its rows. A time in a request: `weekday`, `start_time` (`HH:MM`), `minutes` (`Minutes`),
`every_weeks`, `week` (with 2; default `a`). The request model refuses two times of the list that can meet on one
day, a start in 02:00 to 02:59, a time past 24:00 and a `week_a_monday` that is no Monday. A day in the past
(`valid_from`, `from`, `resume_from`) is `day_in_past`; a pause's `first_day` may lie in the past (decision K), its
`last_day` may not.

## Error catalog

Closed, in `app/services/scheduling/errors.py` beside `calendar-week.md`'s. A slice that seems to need another stops
and reports.

| Category | Classes |
|---|---|
| `NotFoundError` (404) | `SeriesNotFoundError`, `SeriesTimeNotFoundError`, `SeriesOccurrenceNotFoundError` (the day is no occurrence of the time), `PauseNotFoundError`, `DayOffNotFoundError`, `StudentDateNotFoundError` (CS-14) |
| `ConflictError` (409) | `SeriesAlreadyExistsError`, `SeriesEndedError`, `SeriesOccurrenceHasLessonError`, `SeriesOccurrenceStartedError` (an occurrence or single appointment that has started, wherever a write would remove it), `SeriesOccurrenceNotRemovedError` (a resume of one that is not removed), `SeriesOccurrencePausedError` (a resume inside a pause open for the series), `SeriesOccurrenceChangedError` (a skip of a `moved` one, a `kept` one changed in the calendar or of a changed series, or of a time `changed_in_calendar`), `SeriesTimeNotReleasableError`, `PauseInProgressError` |
| `DomainValidationError` (422) | `SeriesTitleNotUniqueError`, `SeriesTimeCollidesError` (a time that can meet one of the student's other open series, or an adopted time that can meet an open time of its own), `UnknownSeriesError` (in `series_ids`), `UnknownAdoptableMasterError` (CS-18: no master of the lesson calendar the series may adopt equals the item; a body reference, as `UnknownSubjectError` in `app/services/crm/errors.py`), `DayInPastError` |

Reused: `UnknownStudentError` (422) and, for CS-18's Graph reads, `CalendarUnavailableError` (502), both re-exported
(CW-5). No message repeats a name, a subject, a title, a topic or a Graph id.

## Jobs

| Kind | `dedupe_key` | Stored by | Does |
|---|---|---|---|
| `scheduling.sync_series` | series id | every series, skip, resume, pause, lift, release and adoption write; the check in `live`; itself | "Sync". Findings, in the order one run returns them: `SeriesEventAmbiguous`, `SeriesGone`, `SeriesChangedInCalendar`, `SeriesEndBlocked`, `SeriesEndNotWritten`, `SeriesTitleNotUnique`, `SeriesOccurrencesChanged`, `SeriesOccurrenceChanged`, `SeriesResumeBlocked` - the first five and `SeriesTitleNotUnique` are time labels, kept once per change in `reported_finding` (decision AB). |
| `scheduling.check_series` | `lesson-calendar` | the worker's start (lesson calendar configured), itself `CHECK_INTERVAL` later | Decision O; reads Graph only, stores `calendar` rows and, in `live`, the syncs of series with work left. Findings: `SeriesCheckFailing` (first failing run after a success), `SeriesGone`, `SeriesChangedInCalendar`, `SeriesTitleNotUnique`, each once per change. A failing read records nothing, stores the successor and fails no job. |

Constants in `app/services/scheduling/jobs.py`; handlers in `HANDLERS`. A sync's payload holds the series id; the
check's holds whether its previous run failed (`previous_failed`), nothing else.

## Settings

| Setting | Slice | Meaning |
|---|---|---|
| `GRAPH__MODE`, `GRAPH__MAILBOX`, `GRAPH__CALENDAR_NAME` | existing | The lesson calendar and whether writes leave. Without the calendar settings no check is stored, and a sync job ends without writing. |
| `SCHEDULING__HOLIDAY_REGION` | CS-5 | One of `BW`, `BY`, `BE`, `BB`, `HB`, `HH`, `HE`, `MV`, `NI`, `NW`, `RP`, `SL`, `SN`, `ST`, `SH`, `TH`; unset: nationwide holidays only. Any other value stops the start. |

Optional, with its line in `.env.example`.

## Logs

A line names a series, a time, a pause, a day off or a student date by its id, an occurrence by its time's id and
its Berlin day, a job by its id and kind. No line, error, `repr`, `last_error`, alert or payload holds a title, a
name, a subject, a topic, a day off's name, a Graph id, a key or a calendar name. The preview of decision P is
`scheduling_write_planned` (the write, the series id, the time id, the day); a moved end is `scheduling_end_moved`
(the time id, both days); every finding is `scheduling_finding` (the label, the series id, the time id or the
occurrence's day).

## Success metrics

- The Christmas holidays pause every series with one request; Outlook shows no paused occurrence after the next sync,
  and the next import removes their untouched lessons.
- No lesson that was ticked, charged, cancelled or corrected by hand is ever flagged `vanished` by a series write.
- Every occurrence the maintainer deletes or moves by hand shows within `CHECK_INTERVAL` plus one job run.
- No series time stays `writing` longer than `RECONCILE_DELAY` plus one job run, unless a finding says why.
- Each finding alerts once per change.
- No title, name, topic or Graph id in a log line, `last_error` or alert.

## Requirements

### Must-have (P0)

Standing criteria, for every slice:

- [ ] `just check-all` is green.
- [ ] No test, CI job or agent session reaches Microsoft Graph; tests use `httpx.MockTransport` and synthetic data.
- [ ] Nothing "Logs" excludes appears in a log line, error, `repr`, `last_error` or job payload; one test per slice
      that logs.
- [ ] The boundary rows of `test_each_layer_imports_nothing_of_app_but_what_its_boundary_allows` in
      `tests/test_architecture.py` - billing's, the calendar arc's, the CRM's and `calendar-week.md`'s
      `scheduling-services` and `scheduling-api` - pass unchanged; the module list of
      `test_the_rule_modules_import_only_their_allowlist_and_read_no_clock` changes only by CS-3 and CS-5.
- [ ] Every foreign key into `core.party` has its `EXTERNAL_LINKS` row.
- [ ] A slice that adds a route adds its row to `ROUTES` of `tests/api/test_route_contract.py` ("Test contract").
- [ ] `openapi.json` is regenerated, never edited; after a change, `just test-clients` is green.
- [ ] The slice updates the docs it makes wrong - `ARCHITECTURE.md`, `DATABASE_SCHEMA.md`, `AGENTS.md`,
      `app/integrations/AGENTS.md`, `.env.example`, `docs/testing.md` - in the same PR.

**CS-1 - What a vanishing does, for scheduling.** _Billing code; runs in Claude Code only. Needs SF4-5 of
`billing.md` and the test-budget stack (`docs/testing.md`)._
- _Technique:_ `VanishEffect` (`none`, `removes`, `marks`, `flags`) and `vanish_effects(session, pairs, *, now) ->
  dict[tuple[UUID, datetime], VanishEffect]` in `app/services/billing/calendar.py`, `pairs` being
  `(student_party_id, start)`: one query for the lessons of those students whose `starts_at` is one of the starts or
  whose linked `billing.calendar_event.starts_at` is, with that `calendar_event`; `marks` for `not_held`, `removes`
  for a lesson `_untouched` by its occurrence that starts after `now`, `flags` for every other lesson, `none`
  without one. Reads only; takes no lock. The area "Scheduling: series and school dates" in `docs/testing.md`; the
  line in `billing.md`'s "Deletions show" is this spec's PR.
- _Tests that change:_ none.
- _Tests:_ SER-3 (billing half).
- _Acceptance criteria:_
  - [ ] One test per row of "Deletions show" plus: no lesson (`none`), a lesson added by hand (`flags`), a held,
        a charged and a cancelled lesson (`flags`).
  - [ ] A lesson moved by hand to another time is `flags` at its occurrence's start; a lesson at another start
        linked to an event at this start is found.
  - [ ] A start held by an unassigned occurrence without a lesson is `none`.
  - [ ] Pairs of several students cost one query.
  - [ ] Each answer equals what `import_calendar` then does with that occurrence gone (one DB test per effect).
  - [ ] Mutation probes: with the start check removed, the "started" test fails; without the linked-event match,
        the "moved by hand" test fails.

**CS-2 - Series in `GraphClient`.** _Needs CW-3 and CW-4._
- _Technique:_ `WeeklyRecurrence`, `SeriesMaster` (with `exceptions`) in `models.py`; `EventDraft.recurrence`;
  `create_event` sends a recurring draft as decision E; `get_series_master` (with the `$expand` of "Graph writes", in
  the pattern of `get_event`), `set_series_range`, `RECURRENCE_TIME_ZONE`; `event_instances` and
  `LessonCalendarEvent` gain `originalStart`; `fake_graph.py` answers them.
- _Tests that change:_ CW-4's `event_instances` tests gain `originalStart`; new tests in
  `tests/integrations/graph/test_graph_lesson_calendar_series.py`.
- _Tests:_ SCH-4 (client half), SCH-6, SER-4 (client half), SER-9 (client half), CAL-7, CAL-17.
- _Acceptance criteria:_
  - [ ] A recurring create sends exactly decision E's body - wall clock and zone, pattern, range `noEnd` or
        `endDate`, key; a single create is unchanged; in `dry_run` the planned request and nothing sent.
  - [ ] `set_series_range` sends `recurrence` alone; `get_series_master` reads a `404` as `None`, its exceptions
        with `original_start`, whether it has attendees without keeping an address, and refuses a paged expansion.
  - [ ] `SeriesMaster.matches` is false for another interval, day, zone, range start or end, and for a monthly
        pattern; a pattern type Graph adds later reads without an error.
  - [ ] Each method refuses a mailbox-row client before sending; a `5xx` or a cut write is `OutcomeUnknownError`,
        nothing sent twice.

**CS-SP1 - Graph probe: series writes.** _Script by agents, run by the maintainer._
- _Technique:_ `scripts/graph/probe_series.py` in the shape of `probe_offers.py` (CW-SP1): inline dependencies, the
  sign-in and env file of `record_calendar.py`, every write sent once, everything it created deleted - also on a
  failure or `Ctrl-C` -, output without address, title, id or token. Billing's calendar, far in the future, across a
  clock change, under its own title prefix. If CW-SP1 has not run yet, its steps may join `probe_offers.py` instead
  (one run, one cleanup).
- _Maintainer's run_ (under the grant of decision Y, as CW-SP1; the script can be written at once):
  `uv run scripts/graph/probe_series.py --env-file <env file>`, paste the output.
- _Tests:_ DP-9.
- _Acceptance criteria:_ the probe prints -
  - [ ] the create's status for a weekly series with `RECURRENCE_TIME_ZONE`, and the Berlin hour of each occurrence
        before and after the clock change; for `interval` 2, which weeks hold occurrences;
  - [ ] a master read right after the create, field by field against what was sent: pattern type, interval,
        `daysOfWeek`, `firstDayOfWeek`, range type and dates, `recurrenceTimeZone`, start and end as returned under
        `outlook.timezone=UTC`;
  - [ ] how many events the `KEY_PROPERTY_ID` filter finds, and whether occurrences carry the property; the count
        after a second create with the same `transactionId`; the filter again after an exception exists;
  - [ ] whether `instances` returns `originalStart`, and whether ids repeat across two reads;
  - [ ] the status of `DELETE` on one occurrence and of a second one, whether `instances` and `calendarView` then
        omit it, whether the master reads it in `cancelledOccurrences`;
  - [ ] after it moved one occurrence more than `FIND_WINDOW` away and gave another a category: whether
        `instances` over the planned start's window returns the moved one, and whether the master's
        `exceptionOccurrences` lists both with `originalStart`;
  - [ ] after a range-end `PATCH`: whether past occurrences, both exceptions and the deleted occurrence stay as they
        were, and whether occurrence ids changed;
  - [ ] the same after a `PATCH` of the master's categories;
  - [ ] the status of a single event at the deleted occurrence's time, of deleting the master and deleting it
        again; whether every id fits `GRAPH_ID`;
  - [ ] the results stand in "Verified behavior"; decisions E, G, I, J, L, N, O and W are confirmed or amended, and
        the results show whether a range-end `PATCH` loses an exception or brings a deleted occurrence back - then
        question 7's redesign comes before `live` with series - or not.

**CS-3 - Series rules.**
- _Technique:_ pure functions in `app/services/scheduling/series_rules.py` (no session, network or clock):
  `occurrences`, `first_day` (with a lower bound: the day after the end of the times it replaces), `week_of`,
  `collides`, `rhythm`, `ending` (decisions I and L and step 2 of "Sync": the end day, or the refusal, given the
  occurrences and taken-up single appointments from a day. One without a row or with a `kept`, `resuming` or
  `resumed` row counts by its `vanish_effects`, a `moved` one as `flags`, a started one as one that must stay; one
  already `pending`, `deleting` or `deleted` is no obstacle. With `keep_leading` - decision L and the job's step 2 -
  leading ones that must stay move the end after them; without it - decision I at the request - the first such one
  refuses with its reason, `series_occurrence_has_lesson` or `series_occurrence_started`. One that must stay after
  one that may go refuses either way), `occurrence_view` (the table of "Reads"); the module joins
  `test_the_rule_modules_import_only_their_allowlist_and_read_no_clock` in `tests/test_architecture.py`.
- _Tests that change:_ the module list of `test_the_rule_modules_import_only_their_allowlist_and_read_no_clock` in
  `tests/test_architecture.py` (gains `series_rules.py`).
- _Tests:_ SER-1, SER-11 (rules half), OPS-4.
- _Acceptance criteria:_
  - [ ] Occurrences keep their Berlin start in the weeks of both clock changes; a fortnightly time lands on its
        letter's weeks across 2026's week 53.
  - [ ] `first_day` never answers a start at or before `now`, nor one on or before its lower bound.
  - [ ] Two fortnightly times on one day collide only when their weeks meet; a weekly one collides with both letters.
  - [ ] `ending` with `keep_leading` keeps leading `flags` and started occurrences, without it refuses the first
        with its reason; it refuses one after a removable one either way and counts a taken-up appointment whose
        lesson must stay.
  - [ ] One test per row of the occurrence table and per `rhythm` kind.

**CS-4 - Series tables.** _Needs CW-5._
- _Technique:_ `Series`, `SeriesTime`, `SeriesOccurrence`, `Pause`, `PauseSeries` in
  `app/core/db/models/scheduling/` and one revision: the four enum types, the two new `outlook_event_kind` values
  (its downgrade deletes the rows of those kinds and recreates the type without them), every check of "Tables".
  `ExternalLink("series", Series.student_party_id, true())`.
- _Tests that change:_ `LINKS` in `tests/db/crm/test_crm_party_delete_api.py`.
- _Tests:_ MIG-1 to MIG-4, CRM-9, CRM-10.
- _Acceptance criteria:_
  - [ ] The database refuses a second never-ending series of one student and subject, a `week_a_monday` that is no
        Monday, minutes off the quarter hour or past midnight, a week on a weekly time, a pause row without its
        pause, a `kept` row without a reason, a `resumed` row without its appointment, a `calendar` row `pending` or
        `deleting`, a released time without `valid_until`, a finding outside the labels and two rows for one
        occurrence.
  - [ ] Deleting a student with a series is `409 party_in_use`.
  - [ ] The downgrade leaves offers and their `outlook_event` rows as they were.

**CS-5 - Public holidays and days off.** _Needs CW-6._
- _Technique:_ `app/services/scheduling/holidays.py` (pure: `easter`, `public_holidays(region, first, last)`,
  `PUBLIC_HOLIDAYS`, `SPECIAL_DAYS`; its row in `test_the_rule_modules_import_only_their_allowlist_and_read_no_clock`);
  `SchedulingSettings` (`SCHEDULING__HOLIDAY_REGION`, a `StrEnum` of the 16 codes) nested in `Settings`; `DayOff`
  with its revision; `days_off.py`; `app/api/v1/scheduling/dates.py` with `GET /public-holidays`, `GET`, `POST`,
  `DELETE /days-off`.
- _Tests that change:_ `PAGED_ENDPOINTS` in `tests/api/test_openapi_contract.py` (while it exists); the module list
  of `test_the_rule_modules_import_only_their_allowlist_and_read_no_clock` in `tests/test_architecture.py` (gains
  `holidays.py`); the routes' rows in `ROUTES` of `tests/api/test_route_contract.py` ("Test contract").
- _Tests:_ SER-10, SCH-1, MIG-1 to MIG-4, DP-4, OPS-4.
- _Acceptance criteria:_
  - [ ] Easter Sunday is right for 2026, 2027 and 2028; each row of "Public holidays" for 2027, one test per state
        group; unset region gives the nine nationwide days.
  - [ ] A region outside the 16 stops the start without repeating the value.
  - [ ] A range over `MAX_HOLIDAY_DAYS` or reversed is a `422`.
  - [ ] Days off list from today by default, soonest first; a create answers `201` with `Location`; an unknown id
        is `404 day_off_not_found`.
  - [ ] The maintainer confirmed the configured state's 2027 dates against the state's official list - the rows
        `easter_sunday` and `whit_sunday` (BB, HE) named - in the PR, not in the repository.

**CS-6 - Series reads.** _Needs CS-3, CS-4, CS-5, CS-1 and SF2-4 of `billing.md`._
- _Technique:_ `list_series`, `get_series` in `app/services/scheduling/series.py`; `app/api/v1/scheduling/series.py`
  and the schemas of "Reads"; names through `display_names`, `can_skip` and `can_resume` through `vanish_effects`
  (all pairs of a page at once), `markers[]` through `get_student_payer` (`manual_billing`).
  `Scope.SCHEDULING_READ` reads "Read the schedule, free slots, offers, series,
  pauses and school dates."; `Scope.SCHEDULING_WRITE` reads "Offer slots to a family, record the answer and withdraw
  an offer; plan series, pauses and school dates."
- _Tests that change:_ `PAGED_ENDPOINTS` (while it exists); `tests/auth/test_scopes.py` (the descriptions); the
  routes' rows in `ROUTES` of `tests/api/test_route_contract.py` ("Test contract").
- _Tests:_ SER-11, SCH-1, API-4, API-5.
- _Acceptance criteria:_
  - [ ] A synthetic series with a weekly and a fortnightly time, a pause, a skipped (pending and deleted), a
        calendar-deleted, a moved, a kept and a resumed occurrence answers each row of "Reads" with its hints
        (holiday, special day, day off).
  - [ ] `rhythm`, `since`, `ended_on`, `previous_times`, `next_starts_at`, `pause` and `calendar_state` follow
        "Reads"; a series ended from a future day is `open` until then.
  - [ ] The list orders by first weekday and start and filters `state` and `student_id`; a page costs a fixed number
        of statements plus `get_student_payer`'s for each student on it.
  - [ ] `markers[]` holds `manual_billing` for a student whose payer is billed by hand, and nothing for one whose
        payer is not.
  - [ ] No answer holds a Graph id or key.

**CS-6b - The `prepaid` marker on a series.** _Needs CS-6 and SFP-1a of `billing.md`._
- _Technique:_ the `prepaid` rule of "Reads" in `list_series` and `get_series`; the payer's accounts read through
  billing's service, as `calendar-week.md`'s CW-11b reads them - one query per page.
- _Tests that change:_ none.
- _Tests:_ SER-11.
- _Acceptance criteria:_
  - [ ] A series whose payer has an account covering its next occurrence's day carries `prepaid`; one outside the
        window, or without an account, does not; a series without an upcoming occurrence uses today.
  - [ ] The accounts of a page's payers cost one query.

**CS-7 - Create a series.** _Needs CS-6 and CW-2._
- _Technique:_ `create_series` and `series_lock_key` in `series.py` and `POST /series`: `require_named_student`,
  `lesson_title` (`series_title_not_unique`), decision C under the student's advisory lock (`series_already_exists`),
  `collides` against the student's other open series (`series_time_collides`), and `scheduling.sync_series` in the
  same transaction (its handler comes with CS-9; the worker defers the kind until then, decision G of
  `calendar-categories.md`).
- _Tests that change:_ the routes' rows in `ROUTES` of `tests/api/test_route_contract.py` ("Test contract").
- _Tests:_ SER-2, SER-14, SCH-1.
- _Acceptance criteria:_
  - [ ] A create stores the series, its times without a master and one sync job; answers `201` with `Location` and
        every time `queued`, in `live` and in `dry_run` alike.
  - [ ] Two students of one name, a former student and a subject holding ` mit ` are refused before any row.
  - [ ] A second open series of the student and subject is `409`, also while the first ends on a future day - from
        that day on a new one is stored; two concurrent creates leave one series; a time that meets another series
        of the student is `422`; `valid_from` before today is `day_in_past`.
  - [ ] Mutation probe: without the title check, the first refusal's test fails.

**CS-8 - New times and the end.** _Needs CS-7 and CS-1._
- _Technique:_ `replace_times`, `end_series` in `series.py` (decision I: the default `from`, `ending` of CS-3,
  `vanish_effects`, the taken-up rows), the two routes.
- _Tests that change:_ the routes' rows in `ROUTES` of `tests/api/test_route_contract.py` ("Test contract").
- _Tests:_ SER-5, SER-3, SER-14.
- _Acceptance criteria:_
  - [ ] Changing one of two times keeps the other untouched, ends the changed one the day before `from` and adds the
        new one from `from`; the same list again stores nothing.
  - [ ] Without `from`, a save after today's lesson of a time that ends uses tomorrow and answers it in `since`;
        `end` answers the day in `ended_on`.
  - [ ] A time with no occurrence before `from` is marked for deletion of its master.
  - [ ] A taken-up appointment from `from` on becomes `pending`; one with a ticked lesson refuses the change.
  - [ ] An occurrence from `from` on with a ticked, cancelled or noted lesson refuses the change with
        `409 series_occurrence_has_lesson`, one that has started with `409 series_occurrence_started`; neither
        stores anything.
  - [ ] A `failed` time saved unchanged gets a fresh create.
  - [ ] `end` sets `ended_on`; again from the same day answers unchanged, from another day `series_ended`; `PUT
        /times` on a series with `ended_on` set is `series_ended`.
  - [ ] Mutation probe: without the effect check, the refusal test fails.

**CS-9 - The sync job: masters.** _Needs CS-2, CS-8, CW-8 and CW-9._
- _Technique:_ `app/services/scheduling/series_sync.py`, steps 1 to 3 of "Sync", decisions P and AB; `SYNC_SERIES`
  and its handler in `HANDLERS`. As the first slice that writes a series to the lesson calendar, it adds the
  **Amended** line to `calendar-categories.md` that its acceptance criteria give.
- _Tests that change:_ none.
- _Tests:_ SER-4, SER-5, SER-9, SER-15, SCH-4, SER-13, CAL-7, JOB-8, JOB-13.
- _Acceptance criteria:_
  - [ ] A queued time is created once with its pending row and link committed before the call; a crash after the
        commit leads to a find, never a second create.
  - [ ] An ended time's range end is written before the new time's create in one run; a time that ended before its
        first occurrence loses its master; a new time on the same weekday and start starts after the old end.
  - [ ] A lesson ticked after the request between the end and the end Outlook holds: the end moves after it when it
        leads, else `SeriesEndBlocked` and nothing written; a master whose first occurrence started meanwhile gets a
        range end, not a delete.
  - [ ] A range `PATCH` with an unknown outcome, then a retry that reads the end equal to `valid_until`: stored, no
        finding, the master stays `created`.
  - [ ] A master changed by hand is `kept` with `SeriesChangedInCalendar` and never written again; a gone one is
        `deleted` with `SeriesGone`; an occurrence lost by the range end is `SeriesOccurrencesChanged`; a new time
        colliding with a `kept` master stays `queued` with `SeriesEndNotWritten`.
  - [ ] A title refused at the create leaves the time `queued` with `SeriesTitleNotUnique`, reported once over three
        runs; an ambiguous master holds only its own time.
  - [ ] An unknown outcome stores the successor `RECONCILE_DELAY` later; more than `MAX_WRITES_PER_RUN` writes leave
        a successor due at once; a second run writes nothing.
  - [ ] In `dry_run` the job logs `scheduling_write_planned`, changes no row and comes back `DRY_RUN_RECHECK` later.
  - [ ] Mutation probes: with steps 2 and 3 swapped, the ordering test fails; without the write-time `ending`, the
        "ticked after the request" test fails; with rules 3 and 4 of step 2 swapped, the unknown-outcome test fails.
  - [ ] `calendar-categories.md`'s status block gains, under its status line, with the merge date:
        `` > **Amended YYYY-MM-DD:** the non-goal "Touching an occurrence or an exception of a series" and decision N
        describe this arc's tagging; [`calendar-series.md`](calendar-series.md) creates series in the lesson
        calendar, ends their range and deletes occurrences of the series it created or adopted (its decisions G, J
        and N; CS-18). ``;
        and CAL-1 in `docs/testing.md` reads "The tagging never writes an event that has a category - not at once,
        not after a later change, not on the echo of our own write - and never an occurrence or an exception." (the
        text of `billing.md`'s SF2-7; whichever lands first writes it, the other checks it).

**CS-10 - Skip and take up again.** _Needs CS-9._
- _Technique:_ `skip_occurrence`, `resume_occurrence` in `app/services/scheduling/occurrences.py`, the two routes;
  steps 4 and 5 of "Sync" with `deleting`.
- _Tests that change:_ the routes' rows in `ROUTES` of `tests/api/test_route_contract.py` ("Test contract").
- _Tests:_ SER-6, SER-3, SER-4, SER-14.
- _Acceptance criteria:_
  - [ ] A skip stores a `pending` row; the job sets it `deleting`, deletes the occurrence once and marks it
        `deleted`; again, nothing; a skip of a removed one answers it unchanged.
  - [ ] A resume of a `pending` skip drops the row and writes nothing.
  - [ ] A skip of an occurrence with a lesson that must stay is `409 series_occurrence_has_lesson`; of a started one
        `series_occurrence_started`; a day that is no occurrence `404`.
  - [ ] A lesson ticked between the skip and the job keeps the occurrence: `kept`, `lesson`.
  - [ ] An occurrence moved by hand, also beyond `FIND_WINDOW`, is not deleted: `kept`, `SeriesOccurrenceChanged`;
        a resume of one with an exception at that `originalStart` is blocked.
  - [ ] A resume creates one busy single appointment at the occurrence's start and minutes; with a lesson at that
        start it is `409`; inside an open pause `series_occurrence_paused`; a skip of the resumed one deletes that
        appointment.
  - [ ] Two concurrent skips of one occurrence leave one row.
  - [ ] Mutation probe: without `vanish_effects` before the delete, the "ticked between the skip and the job" test
        fails.

**CS-11 - Pauses.** _Needs CS-10._
- _Technique:_ `create_pause`, `lift_pause`, `list_pauses` in `app/services/scheduling/pauses.py`,
  `app/api/v1/scheduling/pauses.py` (decision K); series locked in id order; `replace_times` and `create_series`
  give a new time the rows of pauses open for its series.
- _Tests that change:_ `PAGED_ENDPOINTS` (while it exists); the routes' rows in `ROUTES` of
  `tests/api/test_route_contract.py` ("Test contract").
- _Tests:_ SER-7, SER-3, SER-9, SER-14, SCH-1.
- _Acceptance criteria:_
  - [ ] A pause over all series from 21 December to 6 January stores one row per occurrence after now in the range,
        both days included: `pending` where it may vanish, `kept` (`lesson`) where not; the jobs delete the pending
        ones; entered on 23 December it is stored as asked and acts from now.
  - [ ] Two overlapping pauses: lifting the first, then the second, and the second, then the first, both bring the
        shared occurrences back once, as single appointments.
  - [ ] A pause over a taken-up occurrence deletes its single appointment; a skipped one inside it is not brought
        back by the lift.
  - [ ] A lift with one series id lifts only that series, also in a pause entered for all; the pause stays open for
        the rest and is lifted with the last.
  - [ ] A lift drops `pending` rows and writes nothing for them; while a row is `deleting` it is
        `409 pause_in_progress`; lifting again answers unchanged.
  - [ ] A pause entered and lifted in `dry_run`, then the mode set to `live`, writes nothing.
  - [ ] A time added during the pause gets the pause's rows.
  - [ ] An ended or unknown series in `series_ids` is refused (`series_ended`, `unknown_series`); a series ending on
        a future day is paused before it; a range over `MAX_PAUSE_DAYS` is a `422`; a create answers `201` with
        `Location`.
  - [ ] Mutation probes: with the last day excluded, the range test fails; without passing rows to the other open
        pause, the overlap test fails.

**CS-12 - A pause without end (B4).** _Needs CS-11._
- _Technique:_ decision L in `pauses.py`; `resume_from` on the lift; `lesson_id` on `GET /series`.
- _Tests that change:_ none.
- _Tests:_ SER-7, SER-5.
- _Acceptance criteria:_
  - [ ] A null `last_day` without exactly one series id is a `422`.
  - [ ] "From here" on an occurrence whose lesson was cancelled in time (`not_held`) ends the times before it; the
        occurrence goes and the import marks it `vanished`; on a series whose first occurrence from there was
        cancelled late (`Abgesagt`), the times end after it and it stays.
  - [ ] A lesson that must stay after a removable occurrence refuses with `409`; a taken-up appointment after the day
        goes.
  - [ ] A lift with `resume_from` adds the same times from that day; without, from today.
  - [ ] `lesson_id` finds the series of a lesson at one of its times' occurrences, and none for a lesson off them.
  - [ ] Mutation probe: with `ending`'s refusal removed, the "lesson after a removable occurrence" test fails.

**CS-13 - The calendar check.** _Needs CS-9 and SF4-4 of `billing.md`._
- _Technique:_ `app/services/scheduling/series_check.py`, decisions O and AB; `CHECK_SERIES` in `HANDLERS`;
  `store_start_jobs` stores it when the lesson calendar is configured; `checked_at`.
- _Tests that change:_ the start-job test of `tests/workers/test_jobs_cycle.py` gains the kind.
- _Tests:_ SER-8, SER-15, SER-13, JOB-8, JOB-11.
- _Acceptance criteria:_
  - [ ] Over the recorded series fixtures (`g2-series-*.json`) the view's occurrences group by master and
        `original_start`.
  - [ ] An occurrence deleted by hand becomes a `calendar` row `deleted`; one moved, also beyond the window,
        `moved`; brought back, the row goes.
  - [ ] A row taken up again (`resuming`, `resumed`) is never set back, though its occurrence is no instance.
  - [ ] A master changed or deleted by hand is `kept` or `deleted`, reported once over two runs; a range end equal
        to `valid_until` while an end is due is no change.
  - [ ] A namesake added after the create, and a CRM rename of the student, report `SeriesTitleNotUnique` once: the
        check reads the title the master holds, not one built from today's name.
  - [ ] Skip and pause rows are never touched; no write is sent in either mode.
  - [ ] A failing read stores the successor, records nothing, does not fail the job and reports
        `SeriesCheckFailing` on the first failing run only.
  - [ ] In `live` a series with a `queued` time or a `pending` row gets one `scheduling.sync_series`, one without
        work none; in `dry_run` none.
  - [ ] Mutation probe: without the guard on taken-up rows, the "taken up again" test fails.

**CS-17 - Release a time changed in the calendar.** _Needs CS-13._
- _Technique:_ `release_time` in `series.py` and its route (decision AA).
- _Tests that change:_ the routes' rows in `ROUTES` of `tests/api/test_route_contract.py` ("Test contract").
- _Tests:_ SER-15, SER-14.
- _Acceptance criteria:_
  - [ ] A `changed_in_calendar` or `gone` time is released: its end counts as written, its `pending` rows become
        `kept` (`series_changed`), its state is `released`, and no Graph write follows in any later run.
  - [ ] A held new time of the series is created after the release, from the day after the released end.
  - [ ] Any other time is `409 series_time_not_releasable`.

**CS-18 - Adopt a hand-made series.** _Needs CS-13 and CS-11. Formerly P1-2 and a non-goal; moved into P0 by
question 6._
- _Technique:_ `adoptable_masters` and `adopt_master` in `app/services/scheduling/adoption.py`, the two routes in
  `app/api/v1/scheduling/series.py`. `GET /series/{series_id}/adoptable` reads, in the request and storing nothing,
  one `calendar_view` of the check's window (decision O); it keeps the masters no `outlook_event` names whose first
  occurrence in the view billing's `propose` over `calendar_roster` reads as a `LessonProposal` of the series'
  student and subject (the import's own rules, aliases included, as `calendar-week.md`'s schedule reads a lesson),
  and reads only those with `get_series_master`, keeping the ones the knotum API's writes can hold: a whole-minute
  start, minutes `Minutes` allows, no attendee, and `SeriesMaster.matches` true for the `WeeklyRecurrence` of the
  time it would record (so the sync and the check never read it as changed, decision N). Any other master is not
  listed, nor are masters equal in every field of `AdoptableMaster`: a duplicate the maintainer resolves in Outlook.
  It answers each as `AdoptableMaster` {`weekday`, `start_time`, `minutes`, `every_weeks`, `week?` (decision D, from
  its first day), `first_day`, `last_day?`} - no title, no Graph id. A failing connect or read, or an unconfigured
  lesson calendar, is `502 calendar_unavailable`.
  `POST /series/{series_id}/times/adopt` takes one such item and reads again the same way - before any statement
  (decision Z) - then, under the series lock, checks that no `outlook_event` names the master and that it meets no
  open time of the series, and records the one listed master equal to it: a `series_time` with its pattern,
  `valid_from` its range start, `valid_until` and `calendar_until` its range end, and an `outlook_event` of kind
  `series`, `created`, with the master's id, `starts_at` and `ends_at` its first occurrence's, `show_as` its own and a
  `transaction_id` that is never sent. No Graph write, no title stored. `adopt_master` gives the adopted time the
  rows of pauses open for its series, as `create_series` and `replace_times` do (CS-11), and stores
  `scheduling.sync_series` in the same transaction (decision G). From then on the time is one of the knotum API's:
  the sync and the check treat its master as one they created (decisions N and O). `POST /series` accepts an empty
  `times[]`.
- _Tests that change:_ `PAGED_ENDPOINTS` (while it exists); the routes' rows in `ROUTES` of
  `tests/api/test_route_contract.py` ("Test contract").
- _Tests:_ SER-16, SER-13, SER-14, SCH-1, SCH-6.
- _Acceptance criteria:_
  - [ ] A synthetic hand-made master whose title the import's rules give back is listed without title or Graph id;
        one of another student or subject, and one an `outlook_event` already names, are not.
  - [ ] A master with several days, a `numbered` range, another recurrence zone, minutes `Minutes` refuses or an
        attendee is not listed, nor are two masters equal in every field of `AdoptableMaster`.
  - [ ] Adopting records the time with the master's pattern and range and a `created` master, sends no write and
        stores no title; read again unchanged, the adopted master causes no `SeriesChangedInCalendar`; a later end,
        skip or pause writes to that master as to a created one, and a hand change after the adoption is `kept`
        (decision N).
  - [ ] An adoption while a pause open for the series lies ahead stores that pause's rows and one sync; the job
        deletes those occurrences.
  - [ ] An adopted master whose title a student added later matches exactly reports `SeriesTitleNotUnique` once.
  - [ ] A master gone or changed between the list and the adoption is `422 unknown_adoptable_master`, one that
        meets an open time of the series `422 series_time_collides`, an ended series `409 series_ended`; two
        concurrent adoptions of one master record it once.
  - [ ] An unconfigured lesson calendar, or a failing connect or read, answers `502 calendar_unavailable` and stores
        nothing.
  - [ ] Mutation probe: without the title rule, the "another student" test fails.

**CS-14 - Student dates.** _Needs CW-6._
- _Technique:_ `StudentDate` and its revision (`student_date_kind`); `student_dates.py`; routes in `dates.py`;
  `ExternalLink("student_date", StudentDate.student_party_id, true())`; no retention pass (question 1).
- _Tests that change:_ `LINKS`, `PAGED_ENDPOINTS` (while it exists); the routes' rows in `ROUTES` of
  `tests/api/test_route_contract.py` ("Test contract").
- _Tests:_ SER-12, SER-13, SCH-1, MIG-1 to MIG-4, CRM-9, CRM-10.
- _Acceptance criteria:_
  - [ ] `upcoming` from today soonest first, `past` newest first, filtered by student.
  - [ ] A create answers `201` with `Location`; `by_caller` is true for the author's token, false for another
        person's.
  - [ ] A topic over 200 characters is a `422` that does not repeat it; no log line holds it.
  - [ ] Deleting a student with dates is `409 party_in_use`.

**CS-15 - The week shows series and school dates.** _Needs CW-11, CS-6, CS-5; the student-date part CS-14._
- _Technique:_ `read_schedule` adds the value `series` to a lesson item's `markers[]` when its occurrence belongs to
  a master of an open time or is a single appointment taken up again; `AllDayItem` gains `source` (`calendar`,
  `student_date`, `day_off`, `public_holiday`), `student?`, `kind?`, `subject?`, `topic?` (never logged), `name?`;
  the student dates, days off and holidays of the range join `all_day[]`.
- _Tests that change:_ CW-11's schedule tests that pin `all_day[]` and `markers`.
- _Tests:_ SCH-9, SCH-10, SER-11, SER-13.
- _Acceptance criteria:_
  - [ ] A week with a series occurrence, a resumed appointment, a student date with a topic, a day off and a holiday
        shows each once, on its Berlin day.
  - [ ] Only occurrences of the knotum API's series and its taken-up appointments carry `series`.

**CS-16 - Closing pass.**
- _Acceptance criteria:_
  - [ ] `ARCHITECTURE.md`'s "Scheduling" section covers series; every doc of the standing criteria matches the code.
  - [ ] This spec's status is `Implemented`, with the date - once CS-SP1 has run.

### Nice-to-have (P1)

- **P1-1 - Medium on the series event** with `calendar-week.md`'s P1-6: the student's preferred tool, a Discord
  location or a Teams meeting.
- _Amended 2026-12-13: P1-2 (adopting a hand-made series) moved into P0 as CS-18 (question 6); P1-3 (a retention
  pass for occurrence rows, lifted pauses and past days off) was dropped (question 3)._
- **P1-4 - The school year on a series:** the grade of B2's subject line, from the CRM once goal 5 stores it ("BuT"
  and "Vorkasse" are P0: CS-6 and CS-6b).
- **P1-5 - Default minutes** from a registration's `lesson.minutes` answer when "Serie planen" opens B2.
- **P1-6 - School holidays per state** from a dataset in the repository (an external source is ask-first).

### Future considerations (P2)

- Series in the default calendars of the `calendar.mailbox` rows.
- Daily, monthly and group series.
- A student date entered by a family or a student (goal 5).

## Test contract

The first slice (CS-1) adds the area "Scheduling: series and school dates" to `docs/testing.md`. Rows of
`calendar-week.md` reused: SCH-1 (scopes), SCH-4 (a create sent once, resolved only by its key), SCH-6 (the
confirmed calendar only).

| Id | Contract | Layer |
|---|---|---|
| SER-1 $ | A time's occurrences follow its rule: its weekday and Berlin start across both clock changes, every second week on its letter's weeks across a 53-week year, from its first day - never before now, never before the end of a time it replaces - to `valid_until`. | Unit |
| SER-2 $ | A series is stored only when its title gives this student and subject back under the import's rules, and is created only when it still does; one series runs per student and subject. | DB |
| SER-3 $ | An occurrence or a single appointment taken up again is removed only when billing answers `none`, `removes` or `marks` and it has not started - checked at the request and again by the job before each delete, range end and master delete; `vanish_effects` gives billing's "Deletions show" answer for every lesson state, also for a lesson moved by hand. | DB |
| SER-4 $ | Series writes read first: a range end, a master delete, an occurrence delete and a single-appointment delete write only to what the knotum API left as it was and stop when their effect is there; a master or occurrence changed by hand, wherever an exception moved, is kept and never written; the knotum API's own range end whose answer was lost is no hand change; a range end reports a lost occurrence; a sync run twice writes nothing the second time. | Integrations, DB |
| SER-5 $ | A new time from a day: an unchanged time is untouched; a changed or dropped one ends the day before, or loses its master when it had no occurrence before; a new one starts on its first day, after the end of the time it replaces; taken-up single appointments from that day go; refused when an occurrence or appointment from that day has a lesson that must stay or has started. The range end is written before the new create, a create waits while a colliding end is not written, and an end due later than its request is checked again. | DB |
| SER-6 $ | Skip removes one future occurrence that may vanish; a skip not yet begun is undone by resume without a write; resume creates one single appointment at its time and is refused while a lesson stands there or a pause covers it; skipping a resumed one deletes that appointment. | DB |
| SER-7 $ | A pause removes exactly its series' occurrences after now in its range, both days included, that may vanish, and keeps the rest with a reason; a pause over a taken-up appointment removes it; an occurrence two open pauses cover comes back only when both are lifted, in either order; a lift acts only on the series it names, drops pending rows, waits for deletes in flight; a pause without end covers one series, ends its times and its lift starts them again. | DB |
| SER-8 $ | The check records a missing occurrence as deleted in the calendar and a moved one, wherever it went, as moved; never touches skip, pause or taken-up rows; marks a changed or gone master so nothing writes it again, but not the knotum API's own range end; writes nothing to Graph; and in `live` stores a sync for every series with work left. | DB |
| SER-9 $ | In `dry_run` no series write leaves; records are stored; the sync job logs each planned write, changes no row and comes back; a pause lifted or a skip undone in `dry_run` writes nothing once `live`. | Integrations, DB |
| SER-10 | Public holidays: the nationwide ones and the configured state's, Easter-based ones right for 2026 to 2028; Heiligabend and Silvester as special days; an unknown region stops the start. | Unit |
| SER-11 | Reads: a series' rhythm, `since`, previous times, next occurrence, pause, calendar state and markers; each upcoming occurrence's state, hints and allowed actions by the table of "Reads". | Unit, DB |
| SER-12 $ | A student date stores only its student, subject, kind, day and topic; `by_caller` follows the stored principal. | DB |
| SER-13 $ | No log line, error, `repr`, `last_error` or payload holds what "Logs" excludes. | Each layer that logs |
| SER-14 $ | Writes to one series are serialised; a pause over several series locks them in id order; two concurrent skips of one occurrence leave one row; two concurrent creates of one student and subject leave one series. | DB |
| SER-15 $ | A finding is reported once per change, also when the check stores a sync every 15 minutes; an unknown or ambiguous create holds only its own time; a released time takes no further write and lets the series' new times start after it. | Workers, DB |
| SER-16 $ | An adoption records exactly the one hand-made master whose title the import's rules give back for the series' student and subject, writes nothing to Graph and stores no title, and gives the adopted time the rows of pauses open for its series; an adopted master is then written and checked like one the knotum API created. | Integrations, DB |

Route and boundary tests follow the test-budget stack: a row per new route in `ROUTES` of
`tests/api/test_route_contract.py` (scope, error rows, no boilerplate), a `pytest.param` row per new boundary in
`test_each_layer_imports_nothing_of_app_but_what_its_boundary_allows` of `tests/test_architecture.py`, and the API
package in the parametrize list of
`test_the_endpoints_neither_catch_errors_nor_raise_http_exceptions_and_type_every_parameter_by_an_alias`; no
per-domain architecture, auth or error-contract file is created. Until that stack lands, the same rows go into the
per-domain files it replaces. This spec adds no boundary: `scheduling-services` and `scheduling-api` come with
`calendar-week.md`'s CW-5 and the API package's entry with its CW-6; the pure modules `series_rules.py` and
`holidays.py` join `test_the_rule_modules_import_only_their_allowlist_and_read_no_clock` (CS-3, CS-5).

## Decided (formerly open questions)

Answered by the maintainer in the session on 2026-12-13 (rounds 2 and 3). Each keeps the id it had as an open
question.

- **1 - Student dates** (data protection; tests and hand-ins of minors). Approved 2026-12-13 with a change: store
  the student, subject, kind, day and an optional topic of at most 200 characters - no grade, no result; for
  planning lessons before a test; readable with `scheduling:read` only, never logged. They are not deleted after 90
  days and no housekeeping pass touches them: they are kept for the maintainer's look back at who had a test when;
  only the maintainer's own `DELETE /student-dates/{date_id}` removes one. The maintainer revises the privacy policy
  later as a whole; this spec waits for nothing there and changes no legal text, and it flags for that revision that
  minors' test dates are kept without an end (the policy's section on lesson organisation). Reason: B3, B1 and
  A1 need kind, subject, day and topic, the rest has no use. _Amended 2026-12-13: the proposal deleted a date 90
  Berlin days after its day by a housekeeping pass and had the maintainer check whether the privacy policy's section
  on lesson organisation covers it._
- **2 - A pause without end** (the roadmap's "pauses remove single occurrences"). Approved 2026-12-13, as
  proposed: B4's "Serie ab hier pausieren" ends the Outlook series' range and its lift starts the same times again
  (decision L). Reason: a series without end cannot lose "every occurrence from here" one by one, and B4 has no end
  date.
- **3 - Retention of series data** (data protection). Decided 2026-12-13: no retention pass. Occurrence rows, lifted
  pauses, days off and ended series with their times are kept: no pass deletes them by age; a day off goes only by
  the maintainer's `DELETE /days-off/{day_off_id}`, and only the drops of decisions I, K, M and O, on occurrences
  still ahead, remove an occurrence row. The knotum API never deletes or changes an Outlook entry of a past day; only
  the writes this spec describes - skips, pauses, ends - remove Outlook occurrences, and only ones that have not
  started (decision H). Where this meets question 5 if CS-SP1 shows a loss is question 7.
  Reason: what stands in the calendar stays there, and the maintainer needs the history. _Amended 2026-12-13: the
  proposal deleted occurrence rows and lifted pauses 90 Berlin days after their last day and days off 90 days after
  theirs (P1-3, now dropped)._
- **4 - Paused times open on the booking page** (families see it). A removed occurrence frees its time in Cal.com,
  so families can book a first meeting in a paused week. Approved 2026-12-13, as proposed: accept - deleting by hand
  does the same today; the maintainer blocks holidays in Cal.com where wanted. Reason: the roadmap asks for removed
  occurrences; this spec neither reads nor writes Cal.com, and the knotum API never changes or cancels a Cal.com
  booking (`calendar-week.md`). _Amended 2026-12-13: the reason said "Cal.com is read only here";
  `calendar-week.md` now creates Cal.com bookings and never changes one (its decision AB)._
- **5 - If a range-end `PATCH` loses exceptions or brings deleted occurrences back** (CS-SP1 decides whether this
  arises; money: a restored deletion within `IMPORT_DAYS_BEFORE` becomes a past `planned` lesson in "not confirmed
  yet"). Approved 2026-12-13, as proposed: then a time's end waits - shown as `writing` - until no exception and no
  deleted occurrence of it lies at or after today minus `IMPORT_DAYS_BEFORE` (28) days; the alternative named with
  it, deleting a restored occurrence again right after the `PATCH`, is not chosen. Reason: decisions I and L rest on
  this `PATCH`, and waiting changes no lesson. Moot if CS-SP1 shows no loss; if it shows one, decision N and step 2
  of "Sync" are amended with this rule, and CS-9b builds it before `live` with series. A loss that reaches before
  today minus 28 days is question 7. _Amended 2026-12-13 (question 7): this rule and CS-9b are no longer built in
  advance; if CS-SP1 shows a loss, question 7's redesign decides, and this rule is one of its inputs._
- **6 - Adopting the hand-made series before "Done when"** (P1-2). One request pauses every series only once every
  series is one of the knotum API's. Approved 2026-12-13, as proposed: P1-2 moves into P0 as a slice after CS-13
  (CS-18): the maintainer picks, for a series of the API, a master of the lesson calendar whose title the import's
  rules give back for that student and subject; the API records it as a time (pattern and range read, no Graph
  write, no title stored). Until it exists, "Going live" keeps ending each hand-made series in Outlook, and the
  release notes count the hand-made series still open (both moot: CS-18 ships in the release that goes live,
  "Timeline"). Reason: without adoption, every hand-made series is ended and
  created again - every future lesson removed and recreated (import noise, touched lessons flagged) and every medium
  added by hand dropped (decision V); with it, the roadmap's "Done when" holds from the first day. Reading the
  masters' titles live touches `calendar-week.md`'s OQ-3 (titles read live), approved the same day.
- **7 - A range-end loss before the last 28 days** (raised by the review of 2026-12-13; it arises only if CS-SP1 shows
  that a range-end `PATCH` drops exceptions or brings deleted occurrences back). Question 5's rule waits only on the
  last `IMPORT_DAYS_BEFORE` (28) days, and decision N's read covers `[today - 28 days, new end]`; a loss before that -
  on a master adopted by CS-18, years of `Abgesagt` exceptions and holidays deleted by hand - would change past Outlook
  entries unseen, which question 3 rules out. Three designs were weighed: A, the present one (Outlook series, ended by a
  range-end `PATCH`); B, the knotum API writes single appointments, a school year ahead, and no Outlook series; C, a
  hybrid - Outlook series bounded to the school year's end, a new series per school year, ended by deleting their
  remaining future occurrences one by one, never by a range change, so nothing past is touched by construction. The
  proposal was to hold an end while any exception or deleted occurrence lies before it and leave such a series to be
  ended by hand. Decided 2026-12-13: A stays. If CS-SP1 shows that a range-end `PATCH` drops exceptions or brings
  deleted occurrences back, the series' write design is reconsidered from the ground up with the maintainer before
  `GRAPH__MODE=live` with series; C is the first candidate then, B was considered; question 5's rule and this
  question's proposal are inputs to that redesign. Nothing is built in advance for a loss: question 5's rule and CS-9b
  are no longer planned. Reason: A is what the spec and the roadmap's "classic Outlook series" describe, CS-SP1 decides
  whether the loss exists at all, and building a fallback for a loss nobody has seen is work that a redesign would
  replace.

## Open questions

None: every question of this spec is answered ([Decided](#decided-formerly-open-questions)).

## Timeline / phasing

| Slice | Needs | Note |
|---|---|---|
| **CS-1** | SF4-5 of `billing.md`, the test-budget stack | Billing code, Claude Code only. |
| **CS-2**, **CS-SP1** | CW-3, CW-4 | The maintainer runs CS-SP1 before `live` with series, best before the stack reaches CS-9: a loss redesigns the series' writes (question 7). |
| **CS-3** | - | Pure; beside everything. |
| **CS-4**, **CS-5** | CW-5; CS-5 also CW-6 | |
| **CS-6** to **CS-12** | each the one before (CS-6 also CS-1, CS-3, CS-5, SF2-4; CS-7 also CW-2; CS-9 also CS-2, CW-8, CW-9) | One stack. |
| **CS-6b** | CS-6, SFP-1a of `billing.md` | SFP-1a runs stacked beside SF6 (`billing.md`, deviation 9); not in the series stack's order. |
| **CS-13**, **CS-17** | CS-9, SF4-4; CS-17 after CS-13 | |
| **CS-18** | CS-13, CS-11 | Question 6: in the release that goes live. |
| **CS-14** | CW-6 | |
| **CS-15** | CW-11, CS-6, CS-5; its student-date part CS-14 | |
| **CS-16** | all | |

- **Going live:** the release carries CS-1 to CS-13, CS-17 and CS-18 (CS-6b once SFP-1a is on `main`) with
  `GRAPH__MODE=dry_run`. CW-3's ADR on event writes is accepted. The maintainer runs CW-SP1 and CS-SP1;
  decisions E, G, I, J, L, N, O and W stand or are amended with their slices, and if CS-SP1 shows a loss, the series'
  writes are redesigned with the maintainer first (question 7); sets `SCHEDULING__HOLIDAY_REGION`; enters each series
  without the times its hand-made Outlook series hold; adopts each hand-made series CS-18 lists; for each one it does
  not list, adds its time to the API series from the day `live` is set (`PUT /series/{series_id}/times` with that
  `from`) and ends the hand-made series by hand the day before; reads the planned writes; lifts the trial pauses, undoes
  the trial skips and ends the trial series (decision P: a record left standing is written); then sets `live`. The mode
  is shared with offers, the categories arc and billing's `Abgesagt` job. _Amended 2026-12-13 (question 6): was "ends
  each hand-made series in Outlook the day before its API series starts"; now only one CS-18 does not list._ _Amended
  2026-12-13 (question 7): was "CS-9b is built if CS-SP1 shows a loss", CS-9b being question 5's rule in decision N,
  step 2 of "Sync" and `ending`; it is no longer planned._
- **Revisions:** the next free number in merge order, after `calendar-week.md`'s; a rebased slice moves its
  `down_revision`.
- **Shared files:** `app/integrations/graph/client.py`, `models.py` and `fake_graph.py` (with `calendar-week.md`),
  `app/workers/jobs.py` (`HANDLERS`, `store_start_jobs`, with billing's SF4-4), `app/core/config.py`, `.env.example`,
  `app/services/crm/parties.py` (`EXTERNAL_LINKS`), `app/services/scheduling/errors.py`, `app/core/auth/` (the scope
  descriptions, with `calendar-week.md`), `tests/test_architecture.py` and `tests/api/test_route_contract.py` (with
  `calendar-week.md` and `registration.md`), `docs/testing.md`; `openapi.json` is regenerated, never merged by hand.
  The later slice rebases.
- **knotum Site** builds B2 after the release that carries CS-11, B4's toggle after CS-12, B3 after CS-5 (its dates
  block after CS-14), the adoption after CS-18.

## Rules for implementing agents

- Never call Microsoft Graph: tests use `httpx.MockTransport`; the probes are the maintainer's.
- A slice that needs a point **pending approval** does not start.
- A requirement that seems to need another error class, scope, job kind, table, setting or runtime dependency: stop
  and report.
- CS-1 changes billing's code: it runs in Claude Code only, under `billing.md`'s rules; a contradiction between this
  spec and "Deletions show" stops the slice.
- Never remove an occurrence or a single appointment `vanish_effects` answers `flags` for, or one that has started -
  checked again when the write leaves.
- Never write to a master or an occurrence the maintainer changed by hand, to a released time, or to an event the
  knotum API did not create or adopt (CS-18).
- No route writes to Graph - only CS-18's adoption routes read it -; every series write runs in
  `scheduling.sync_series`.
- Never write a title, a name, a subject, a topic, a Graph id or a key into a log, an error or a payload; never store
  a title.
- Review level: `deep` for CS-1 to CS-5, CS-SP1's script, CS-6b, CS-7 to CS-15, CS-17 and CS-18;
  `evidence` for CS-6 and CS-16.
