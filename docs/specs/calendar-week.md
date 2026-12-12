# Spec: Calendar week (the schedule of the lesson calendar, busy times, free slots and offered slots)

> Status: Draft, 2026-12-09 - no slice started; CW-11 and CW-11b wait for open question 3, the Cal.com slices
> CW-SP2, CW-12 and CW-13 for open questions 1 and 2, the maintainer's run of CW-SP1 for open question 6
> (`billing.md`'s M27), `GRAPH__MODE=live` with offers for open questions 6 and 9 | Arc `scheduling`
> Builds on the maintainer's [admin roadmap](https://github.com/knotum/site/blob/main/docs/admin/roadmap.md) (goal 2
> and the decisions of 2026-12-09), its mockups B1, B4 and A1, [ADR 0010](../decisions/0010-outbound-integrations.md),
> [ADR 0011](../decisions/0011-integration-jobs-and-graph-notifications.md), [`billing.md`](billing.md) (the lesson
> calendar, its import and the lessons), [`calendar-categories.md`](calendar-categories.md) (the Graph client, the
> job queue) and [`api-conventions.md`](api-conventions.md).
> The screens are knotum Site's (its admin specs); this spec holds no UI. [`calendar-series.md`](calendar-series.md)
> (goal 3) builds its series on the Graph-write foundation of this spec.
> Written to be executed by coding agents: every requirement names its symbols, files and checkable criteria.

## Problem statement

The maintainer plans the week in Outlook and Cal.com. To offer a family a slot, the maintainer looks for a free time
in Cal.com, creates a tentative appointment `<Fach> mit <Vorname Nachname>` in the lesson calendar by hand, writes
to the family, and later either turns the appointment into a busy one or deletes it. Nothing records who was
offered what.

The knotum API cannot help today:

- **It reads the lesson calendar only for the import.** `calendar_view` returns every occurrence, but the only
  route that uses it answers with counts (`POST /api/v1/billing/calendar/import`); no route returns a week.
- **It writes no appointment.** `GraphClient` writes categories, subscriptions and the category list - no event.
- **It drops `showAs`.** `EVENT_FIELDS` asks Graph for it, `CalendarEvent` does not keep it, so a tentative
  appointment titled `<Fach> mit <Name>` becomes a `planned` lesson at the next import.
- **It does not know Cal.com,** where every connected calendar's busy time and the free slots live.

## Goals

1. **A week is planned from the admin alone** (the roadmap's "Done when"): one read returns every appointment of
   the lesson calendar, every lesson with its billing state, every open offered slot, the all-day entries and the
   busy times of every connected calendar, per Berlin day.
2. **Free slots for a duration** come from the knotum API, never from a screen's own arithmetic.
3. **An offer is domain data:** which student and which family (the student's payer) were offered which
   alternative slots, in which state, for which cancelled lesson.
4. **An offered slot is a tentative Outlook appointment,** written by the knotum API; accepting makes it busy and so,
   through the existing import, a normal lesson; withdrawing deletes it.
5. **The import never makes a lesson of a tentative appointment.**
6. **A Graph write is never guessed:** each create has a stored trace and a find-again key; every other write reads
   first and changes only an event the knotum API left as it is - never one the maintainer changed by hand.
7. **No calendar content is stored or logged** beyond what billing already keeps.

## Non-goals

- **The screens,** their layout, the grid hours and the "+n" button: knotum Site's.
- **Series, pauses, school events** (B2, B3): [`calendar-series.md`](calendar-series.md). This spec leaves the
  `all_day` list and the `outlook_event` kinds open for it.
- **Sending anything to a family.** No e-mail, no invitation (the event has no attendees), no message text
  (open question 4).
- **Writing to Cal.com.** The knotum API only reads it; bookings stay knotum Site's. It sends Cal.com no family
  data - only a time range, a duration and its own key - and reads only times and the account; whether the privacy
  policy's Cal.com section in knotum Site ("Terminbuchung über Cal.com", about the website's bookings) needs a
  change is the maintainer's to judge with open question 1; legal texts change only on request (`AGENTS.md`).
- **Deleting a cancelled lesson's appointment.** An appointment cancelled in time stays the maintainer's to delete in
  Outlook (decision AD of `billing.md`); this spec deletes only the events of its own offers
  (`scheduling.outlook_event`), and `calendar-series.md` the occurrences of its own series.
- **An offer to a party that is not a student yet.** The import needs a student to make the lesson; a new family
  is offered a slot after registration (goal 4) made the student.
- **Expiry, reminders and a "declined" state** of an offer: the maintainer withdraws.
- **Creating a lesson from an accepted slot directly.** The import stays the only path from the calendar to a
  lesson.
- **The default calendars of the `calendar.mailbox` rows** in the week: P2.
- **Changing the categories arc:** the tagging, its rules, decision N and its non-goals stay as they are.

## Decided defaults

| Topic | Decision | Rationale |
|---|---|---|
| **A - Home** | A new domain: services in `app/services/scheduling/`, routes in `app/api/v1/scheduling/` under `/api/v1/scheduling` (tag `scheduling`), models in `app/core/db/models/scheduling/` (schema `scheduling`). The services import `app.core`, `app.integrations`, `app.services.crm`, `app.services.billing` and `app.services.jobs`. The API package imports `app.core`, `app.api.v1.common`, `app.services.scheduling`, itself and, as the one exception, `app.api.v1.billing.schemas` for `SubjectLabel`, `Minutes` and `StartsAt`; billing's errors it declares come re-exported from `app/services/scheduling/errors.py`, its calendar reader from a scheduling service. Billing, the calendar arc and the CRM import nothing of it. | Billing is money (deep review, Claude Code only) and offers are not; the calendar package may import no other domain (its `calendar-services` row in `tests/test_architecture.py`), and scheduling needs lessons and parties. The three types are the lesson's own rules, and moving them to `app.api.v1.common` would make it import the CRM's `require_storable_text`, which it does not today. |
| **B - One calendar** | The week reads, and every write goes to, billing's lesson calendar: `GRAPH__CALENDAR_NAME` in `GRAPH__MAILBOX`, through `GraphClient.connect(settings)` without `mailbox`. | The import reads that calendar and stays the only path to a lesson, so an offered slot must live there. Joining the `calendar.mailbox` rows waits for the billing import's own move to them (P2 of `calendar-categories.md`); another calendar's times arrive as anonymous busy through Cal.com meanwhile. |
| **C - An offer** | One student (a current student party), one subject, one duration in minutes, one to `MAX_OFFER_SLOTS` (5) alternative slots ("oder"), optionally the cancelled lesson it replaces (`replaces_lesson_id`), and the family: the student's payer when the offer is created (`get_student_payer`), stored as `payer_party_id`, null while the CRM's payer is ambiguous. Reads answer the student and the family with their CRM display names (`display_names`, SF2-4 of `billing.md`), read live and never stored. | The roadmap: "the knotum API records which family a slot was offered to"; B1's cards are headed by the student ("<student> · Mathe") or the family ("Familie <name> · Physik"), so both come from the API. Stored at creation, the record keeps whom it went to even if the CRM's payer changes later. A lesson belongs to a student, so the import needs one. |
| **D - Offer states** | `open` ("waiting for an answer"), `accepted` (one slot chosen), `withdrawn`. No expiry, no "declined": a refusal is a withdrawal. Accepting the chosen slot again or withdrawing a withdrawn offer answers the offer unchanged; every other answer to a closed offer is `offer_not_open`. | B1 has "Zusage eintragen" and "Zurückziehen" only. A repeated click must not fail. |
| **E - The offered event** | `subject` = `lesson_title` (decision F), `start` and `end` in UTC, `showAs` `tentative`, `isReminderOn` false, `isOnlineMeeting` false, `attendees` `[]`, `categories` `[]`, no body, no location, `transactionId` and the find-again key of decision H. No medium (Teams meeting, Discord location): the maintainer adds it after the accept, as today (P1-6). | What the maintainer creates by hand today, less the medium. No attendee means Outlook sends the family nothing. Without a location the tagging's default rules set no category (`classify` in `app/services/calendar/rules.py`), so the categories arc does not touch it; a title-only rule configured in `CALENDAR__RULES` could, which only colours it. A medium would need the student's preferred tool and a Teams meeting write, which goal 2 does not need. |
| **F - Title** | `<subject> mit <firstname> <lastname>` from the student's person, built by billing (`lesson_title` in `app/services/billing/calendar.py`), which also runs the import's own title and name rules on it: if they would not give this student and this subject back, the offer is refused (`offer_title_not_unique`) before anything is written. | The import matches the title to make the lesson after the accept; a title it would read as `ambiguous` would end on the unassigned list instead. The match tokens are billing's (`calendar_rules.py`). |
| **G - Creating events** | In the request, by ADR 0010 points 2-3: connect first (token, calendar identity), before any statement; then validate, commit the offer with its slots' `outlook_event` rows in state `pending` and the reconcile job, send one create per slot inside the open client, then store each outcome - `created` with Graph's id, `failed` on proof (Graph refused, or the write was never sent), else `unknown`. A create is never repeated. A failing connect answers `502 calendar_unavailable` and stores nothing. | A create cannot be read back without a key, so it gets a pending row and a reconcile, as a sevDesk draft does. Connecting before any statement keeps a token or identity failure from leaving rows, and keeps the student's `FOR KEY SHARE` lock (`require_named_student`) from being held across a Graph read of up to `READ_DEADLINE_SECONDS` - the order the import keeps ("read first - outside any lock and before any statement"). |
| **H - Finding an event again** | Each `outlook_event` row has a UUID, `transaction_id`. The create sends it twice: as Graph's `transactionId`, and as the value of a single-value extended property `KEY_PROPERTY_ID` (a string property under a GUID fixed once in `client.py`). The find is `GET` on the calendar's events with `$filter` on that property and `$select=id` - calendar-wide, no time window. One match: `created` with its id. None: `failed`. Two or more: the row stays `unknown` and the job ends with the finding `OfferedEventAmbiguous`. | Graph documents both: `transactionId` lets it drop a second create, and an extended property can be filtered on. Whether Graph returns `transactionId` on a read is open (`probe_notifications.py`'s run SP-2 has not happened), so the find does not rest on it. A calendar-wide filter also finds an event the maintainer moved, which a window read would miss and leave as an orphan tentative event. **Not verified** (CW-SP1): the code follows this decision in `dry_run`; if CW-SP1 shows the filter does not work, this decision is amended - and CW-4, CW-7 and CW-8 follow - before `GRAPH__MODE=live`. |
| **I - Accept and withdraw** | The route changes the offer in the database and stores `scheduling.settle_offer`; the job makes Outlook follow: the chosen slot's event `showAs` `busy`, every other slot's event deleted. Each write reads the event first. It writes only to an event the knotum API left as it is - `showAs` equal to the row's `show_as`, start and end equal to the row's as UTC instants - and stops when its effect is already there (the chosen event `busy` at the row's times; a `404`, "gone", for a delete). Any other event is the maintainer's: nothing is written, the row becomes `kept`, and the job ends with the finding `OfferedEventChanged`. A chosen event found gone is the finding `OfferedEventGone`. | ADR 0011 point 4: a write that reads first and finds its own effect may repeat, and the job is its trace; it does not license overwriting someone else's change. The maintainer turns or moves appointments by hand today; deleting one of those would let the import drop its lesson unseen (decision AF of `billing.md`). |
| **J - Dry run** | `GRAPH__MODE` decides for these writes as for every Graph write. In `dry_run`, `POST /offers` sends nothing, stores nothing and answers `200` with a `PlannedOffer`: the student, family, subject, minutes, the title it would write and the slots - no path, calendar id or `transactionId`. The settle job in `dry_run` logs `scheduling_write_planned` for each write it would send, changes no row, and stores its successor due `DRY_RUN_RECHECK` (1 hour) later, so an offer created in `live` and closed after a switch back to `dry_run` is settled once the mode is `live` again. The reconcile job only reads and runs in either mode. No setting of their own. | Billing's PD10: no row claims an event that does not exist, and no row claims a write that was never sent. Writes happen only on the maintainer's request, so the shared mode is enough; a planned Graph request names the mailbox and the calendar id, which no answer carries. |
| **K - The import skips tentative** | A new no-lesson reason `tentative`, checked right after `all_day` in `propose`: an occurrence whose `showAs` is `tentative` is no lesson whatever its title. Once `busy`, the next import proposes it like any occurrence. A tentative occurrence that has a lesson is flagged `changed`, as any "no lesson" answer is; the lesson stays. | The roadmap: "The import creates no lesson for them". All-day stays first, so an all-day occurrence keeps its answer. Other answers do change: a hand-made tentative appointment that the old import already made a `planned` lesson of is flagged `changed` at the next import, and a tentative phone call or first meeting now reads `tentative` instead of `phone` or `first_meeting` - both are no lesson either way. A vanished tentative occurrence without a lesson is deleted by `_vanished` as today. |
| **L - The schedule is read live** | `GET /scheduling/days` reads the lesson calendar (billing's `graph_calendar` reader, wrapped by `schedule_calendar` in `app/services/scheduling/schedule.py`), the lessons and offers from the database and the busy times from Cal.com on every request, and stores nothing. A source that fails is left out and named `unavailable` in `sources`; the read never answers `502` for it. Lessons and offers come from the database whatever Graph answers. | Titles hold names: kept nowhere, they need no retention rule. A week with Outlook down still shows the lessons. |
| **M - Lesson marks** | The API derives B1's legend per lesson ("Lesson marks") and returns the mark; a screen colours it. "Not confirmed yet" is billing's definition (decision AA of `billing.md`: ended and `confirmed_at` NULL), so the week and billing's list agree. | "The site computes nothing": states come from the API. One definition of "unconfirmed" for both screens. |
| **N - Busy** | Cal.com's busy times of every connected calendar **except the lesson calendar**, start and end only, split at Berlin midnight. The lesson calendar is left out at the source: the client reads busy times per connected calendar and skips the one whose external id is the confirmed Graph calendar's id. If CW-SP2 shows that busy times cannot be read or told apart per calendar, or that the external id is not Graph's, the fallback is by geometry: a busy interval lying wholly inside the union of the answer's timed items is dropped, every other one stays whole. Nothing else of a busy time is read into a model. | Private calendars stay anonymous by construction. The lesson calendar's appointments are already in the answer, but subtracting every shown item would cut a private appointment that overlaps a lesson down to its non-overlapping part and hide the double booking - against the roadmap's "every busy time shown correctly". The fallback hides only a private appointment wholly inside a lesson, a limit stated here. |
| **O - Free slots** | Cal.com's slots (`GET /v2/slots`) of the event type `CALCOM__EVENT_TYPE_SLUG` for the duration, in a range of at most `MAX_FREE_SLOT_DAYS` (14) Berlin days, default from tomorrow for 14 days. The duration is the request's `minutes`; without it, the minutes of the student's latest lesson before now; without one, `DEFAULT_SLOT_MINUTES` (60). The answer names the minutes and their source. A duration the event type refuses is `422 slot_duration_not_offered`; the maintainer can still offer a time typed by hand, since `POST /offers` does not ask Cal.com. Which lengths the event type offers is open question 8. | One source of availability: Cal.com already applies working hours, buffers, notice and every connected calendar - tentative appointments included (the maintainer's test) - so an offered slot is one a family could also book. Computing them would copy Cal.com's schedule into configuration. B1 shows the duration without a control; the series of goal 3 will give a better default. |
| **P - Scopes** | `scheduling:read` and `scheduling:write`, in the `admin` role, not in `VOUCHED_SCOPES`. `scheduling:read` shows a lesson's mark and status but no amount. | One permission system; a token the bot vouched for should not see names of families or write the calendar (billing's PD8 reasoning). |
| **Q - Reads for a range** | `GET /days` and `GET /free-slots` answer one object for a bounded range, not a `Page`; their query models forbid extra fields. `GET /offers` is a list and answers `Page[Offer]`. | API conventions' pages are for collections; a schedule is one answer. |
| **R - Cal.com client** | `app/integrations/calcom/`, reads only (no write method, no mode), host `api.cal.com`, an identity check before any other call, settings `CALCOM__*`. | ADR 0010 points 1, 6, 7 and 11. The knotum API never books; knotum Site does. |
| **S - The replaced lesson** | `replaces_lesson_id` names an existing `cancelled` or `not_held` lesson of the same student; otherwise `422 offer_lesson_mismatch` (an unknown id too). Subject and minutes default to that lesson's (decision W). The reference is `ON DELETE SET NULL`. | B4's "Ersatztermin anbieten" is this offer, and B1's "Nachholtermin" card shows it. The import may delete an untouched lesson whose appointment vanished; a reference from scheduling must never make the import fail. |
| **T - Why offers are stored** | `scheduling.offer` is domain data, not a screen's: the roadmap decision asks the knotum API to record it; the Mac and the iPad read the same open offers; it outlives every session; accept and withdraw act on it. | `AGENTS.md`: never a table for one frontend's workflow. |
| **U - Slot rules** | A slot starts on a whole minute, after now, lasts the offer's minutes (a multiple of 15, at most 1440); the slots of one offer do not overlap. Slots of different offers may overlap. | Billing's rule G and its whole-minute rule for lessons; the import refuses a start off the minute. Cal.com shows a tentative slot as busy, so overlaps are the maintainer's deliberate choice. |
| **V - Exchange grant** | No new role assignment: the writes use `Application Calendars.ReadWrite` on the group scope of ADR 0011 point 5; `GRAPH__MAILBOX` must be a member of the group. **Pending approval** (`billing.md` M27, open question 6) for the maintainer's run of CW-SP1 and for going `live`; the code does not wait. | The role cannot be narrowed to categories, and a second assignment of the same role adds nothing. |
| **W - Default subject and minutes** | `POST /offers` takes `subject` and `minutes` as optional. Without them they come from the replaced lesson; else from the student's latest lesson that started before now; `minutes` else `DEFAULT_SLOT_MINUTES`. A student without any lesson and no `subject` is `422 offer_subject_required`. `GET /free-slots` with `student_id` answers the same `subject` with its source (`replaced_lesson` is not a source there: `student` or none). | B1's "Schnell planen" has a student, a duration and chips but no subject control, and "the site computes nothing". The latest lesson is also decision O's default for the duration, so the two answers agree. |
| **X - Suggested slots** | `GET /free-slots` answers `suggested[]` besides the full `slots[]`: the earliest start of each Berlin day that has one, at most `MAX_SUGGESTED_SLOTS` (4), in start order. | B1 shows four chips on four days and B4 three on three days; the first starts in order would be one morning's neighbours. Picking them on a screen would be the screen computing a suggestion. P1-2 refines the choice. |
| **Y - Hand changes win** | An event the knotum API created and the maintainer changed (another `showAs`, another time) or deleted is never written again: its row becomes `kept` (or `deleted` when gone), and the week shows a `kept` event from Graph like any appointment. | Outlook stays the maintainer's tool; a job that undid a hand change would surprise and could cost a lesson (decision I). |

## Verified behavior

"Code" means read in this repository on 2026-12-09. "Docs" means vendor documentation as the existing scripts use
it, not read again for this spec. Nothing here was run against Graph or Cal.com for this spec.

| Question | Result |
|---|---|
| Does `calendarView` return `showAs`? | Code: `EVENT_FIELDS` selects it. Run (SP-CAL, `billing.md`): `showAs` was `busy` on all 125 lesson events. `CalendarEvent` drops it (`extra="ignore"`). |
| Can the client write an event today? | Code: no. `IntegrationHttp.write` takes `POST`, `PATCH` and `DELETE`; `GraphClient` writes categories, subscriptions and the category list only, each through `_require_mailbox_row`. |
| Does a tentative event become a lesson today? | Code: yes - `propose` in `calendar_rules.py` never looks at `showAs`. |
| What happens to a vanished occurrence without a lesson? | Code: `_vanished` in `app/services/billing/calendar.py` deletes its row. A withdrawn offer leaves nothing in billing. |
| Does an offered event get a category? | Code: the default rules need a Teams meeting, a phone number or a `discord.gg/` location (`classify`); the event of decision E has none. |
| Does Graph create a single event in a named calendar under the Exchange grants? | **Not verified (CW-SP1).** Docs: `POST /users/{id}/calendars/{id}/events`. |
| What does `transactionId` do, and can it be read back? | Docs: a client-chosen id that lets Graph avoid a second event when a create is sent again. `probe_notifications.py` reads it back with `$select=id,transactionId`; its run (SP-2) is open. **Not verified (CW-SP1).** Decision H does not rest on it. |
| Can an event carry a single-value extended property and be found by a `$filter` on it, also after it was moved? | Docs: yes (`singleValueExtendedProperties`, `$filter` with `Any`). **Not verified (CW-SP1).** |
| Does a `PATCH` of `showAs` alone, and a `DELETE`, work on that path; does a second `DELETE` answer `404`? | **Not verified (CW-SP1).** |
| Does `GRAPH__MAILBOX` hold `Application Calendars.ReadWrite`? | **Not verified (CW-SP1).** The single-mailbox setup of SP-CAL grants `Calendars.Read` only; ADR 0011 point 5's group setup grants `ReadWrite`, and whether the maintainer ran it is open in `calendar-categories.md`. |
| Does Cal.com count a tentative Outlook appointment as busy? | The maintainer's test (roadmap, 2026-12-09). Not repeated. |
| What does knotum Site call at Cal.com? | Code of knotum Site (`cal-client.ts`): `GET https://api.cal.com/v2/slots` (`cal-api-version: 2024-09-04`, `eventTypeSlug`, `username`, `start`, `end`, `timeZone=Europe/Berlin`, optional `duration`) and `POST /v2/bookings`, with one key `CAL_API_KEY` (`cal_live_...`). Durations 45, 60 and 90 on its online event type. |
| Which Cal.com reads give the identity, the connected calendars and their busy times; can busy times be read per calendar, and is an Outlook calendar's external id Graph's calendar id; do they carry titles; which durations do slots accept; what does a refused duration answer? | **Not verified (CW-SP2).** knotum Site uses none of them but `/v2/slots`. |
| Which lengths do lessons have? | Run (SP-CAL, `billing.md`): 15, 30, 45, 60 and 120 minutes, while knotum Site's online event type offers 45, 60 and 90 (`bookingEvents` in its `modules/booking/model/config.ts`), so 15, 30 and 120 are not offered there (open question 8). |
| Is the lesson calendar the mailbox's default calendar? | The maintainer: yes. **Open** (SP-3 of `calendar-categories.md`). Not needed here: decision B uses the named calendar. |

## What exists: reuse, change, rebuild

| Existing (file, symbol) | Verdict | Reason |
|---|---|---|
| `GraphClient.connect` without `mailbox`, `verify_calendar` (`app/integrations/graph/client.py`, `identity.py`) | **reuse** | Confirms billing's named calendar and sets its id; every write of this spec uses that client (decision B), and the new guard tells it from a mailbox-row client. |
| `GraphClient.calendar_view`, `EVENT_FIELDS` | **reuse** | Already selects `showAs`; the schedule reads through it. |
| Module and class docstrings of `client.py` | **change** (CW-3) | They say only a mailbox-row client reaches more than `calendar_view`; the lesson-calendar client gains event reads and writes. |
| `_require_mailbox_row`, `_event_segment`, `get_event`, `set_categories`, `EVENT_TEMPLATE` | **reuse**, unchanged | Mailbox-row only and mailbox-wide; the new calendar-scoped templates and `_require_lesson_calendar` sit beside them. |
| `_Deadline.run_write`, `_write`, `_written`, `id_segment`, `GRAPH_ID` | **reuse** | The write discipline (sent once, `OutcomeUnknownError` on a cut or an unreadable answer) and the id check of every new method; `_written` parses `create_event`'s answer into `CreatedEvent`. |
| `CalendarEvent` (`app/integrations/graph/models.py`) | **change** (CW-1) | Gains `show_as`; today the value is dropped. |
| `graph_event` (`tests/integrations/graph/fake_graph.py`) | **change** (CW-1, CW-3, CW-4) | Tentative test events are built with `graph_event(showAs=...)`, since Graph's fixtures are never patched (`app/integrations/AGENTS.md`); the fake gains answers for `POST`, `GET`, `PATCH` and `DELETE` on the calendar-scoped event paths and the extended-property filter. |
| `IntegrationHttp.write`, `WriteMethod`, `PlannedRequest` (`app/integrations/transport.py`) | **reuse** | `POST`, `PATCH`, `DELETE` and the `dry_run` plan exist. The Cal.com client also builds an `IntegrationHttp`; it has no write method, so its mode never matters. |
| `GraphSettings` (`GRAPH__MODE`, `GRAPH__MAILBOX`, `GRAPH__CALENDAR_NAME`) | **reuse** | No new Graph setting (decision J). The mode is shared: `live` also sends the categories arc's writes and billing's `Abgesagt` job (decision AD of `billing.md`). |
| `scripts/graph/probe_notifications.py` (`series_body`, `_series_lookup`), `record_calendar.py` | **reuse** as the shape of CW-SP1 | Already create with `transactionId`, find again, and sign in from an env file outside the repository. |
| `scripts/graph/exchange-rbac-calendar.ps1` `-Group` | **reuse** | Grants `Application Calendars.ReadWrite` on the group scope; using it for event writes is open question 6. |
| `propose`, `NoLessonReason`, `Occurrence` (`app/services/billing/calendar_rules.py`) | **change** (CW-1, CW-2) | `Occurrence.tentative` and the `tentative` reason (CW-1); `is_first_meeting` and `is_phone_call` extracted for the schedule (CW-2). The module stays pure (`tests/test_billing_calendar_rules.py`). |
| `parse_title`, `match_name`, `is_phone_number`, `PHONE_CATEGORY` | **reuse** | The title rules `lesson_title` and the schedule apply. |
| `_has_category` (`calendar_rules.py`) | **reuse** behind a public helper (CW-2) | The schedule's phone marker is "phone category or location", the check `propose` makes; `is_phone_call(occurrence)` wraps it, so `_has_category` stays private. |
| `ck_calendar_event_reason` (`app/core/db/models/billing/calendar_event.py`) | **change** (CW-1) | One revision adds `tentative`; `ck_calendar_event_title_name` is unaffected, since a tentative row keeps no `title_name`. |
| `NoLessonReason` in `openapi.json` (`components.schemas.NoLessonReason`, through `CalendarEventResponse.reason` in `app/api/v1/billing/schemas.py`) | **change** (CW-1) | A public enum gains `tentative`: `openapi.json` is regenerated and knotum Site's generated client sees the value. |
| `import_calendar`, `_occurrence`, `_roster` (`app/services/billing/calendar.py`) | **change** (CW-1, CW-2) | `_occurrence` maps `show_as` (CW-1); `_roster` becomes public `calendar_roster` and `lesson_title` is added (CW-2). |
| `_propose`, `_vanished`, `_check` | **reuse** | A busy occurrence is proposed anew; a vanished one without a lesson is deleted; a "no lesson" answer on one with a lesson is flagged. |
| `graph_calendar`, `CalendarReader` (`app/services/billing/calendar.py`) | **reuse** | The schedule's Graph source, wrapped by `schedule_calendar` in `app/services/scheduling/schedule.py`. |
| `get_calendar_reader` (`app/api/v1/billing/params.py`) | **reuse** as a pattern only | Billing's API dependency; scheduling's `get_schedule_reader` in `app/api/v1/scheduling/params.py` has the same shape and test override, without importing billing's API package. |
| `Lesson` (`app/core/db/models/billing/lesson.py`), `berlin_midnight` (`lessons.py`) | **reuse** | The schedule's lessons and Berlin days. |
| `Lesson.confirmed_at` (SF2-4 of `billing.md`) | **reuse** once it exists | The mark `to_confirm` is billing's "not confirmed yet" (decision AA there). |
| `display_names` (`app/services/crm/names.py`, SF2-4 of `billing.md`) | **reuse** once it exists | The student's and the family's names in offers and in the week, shown as the CRM shows them (decision AI of `billing.md`). |
| `require_named_student` (`app/services/billing/students.py`) | **reuse** | The offer's student check. It holds the party `FOR KEY SHARE` until the transaction ends, so `create_offer` calls it only after the Graph connect (decision G). |
| `get_student_payer` (`app/services/billing/payers.py`) | **reuse** | The offer's family (`payer_party_id`) and the `manual_billing` marker. |
| `billing.prepaid_account`, `route_lesson` (SFP-1a of `billing.md`) | **reuse** once they exist | The `prepaid` marker (CW-11b): the lesson's payer has an account whose window holds the lesson's Berlin day - billing's own routing rule. |
| `UnknownStudentError`, `CalendarUnavailableError` (`app/services/billing/errors.py`) | **reuse**, re-exported by `app/services/scheduling/errors.py` | Billing's catalog stays closed; the scheduling API package declares them without importing billing. |
| `SubjectLabel`, `Minutes`, `StartsAt` (`app/api/v1/billing/schemas.py`) | **reuse**, the one allowed import of billing's API package (decision A) | The offer's subject, minutes and slot starts follow the lesson's rules (decision U: UTC, whole minute). |
| `LessonResponse` | **reuse**, unchanged | The schedule has its own item; knotum Site's asks for lessons are `billing.md`'s. |
| `enqueue` (`app/services/jobs/queue.py`), `Handler`, `JobContext` (`handler.py`) | **reuse** | Two new kinds with `dedupe_key` = offer id. |
| `HANDLERS` (`app/workers/jobs.py`) | **change** (CW-8, CW-9) | Registers the two kinds. |
| `report_finding`, `REPORT_LABEL` (`app/workers/jobs.py`) | **reuse**, unchanged | `OfferedEventGone`, `OfferedEventChanged` and `OfferedEventAmbiguous` already match `REPORT_LABEL`. |
| `delete_finished_jobs` (`app/services/jobs/housekeeping.py`) | **reuse** | Finished jobs expire as today. |
| `Scope`, `VOUCHED_SCOPES` (`app/core/auth/scopes.py`), `ROLE_SCOPES` (`roles.py`) | **change** (CW-5) | Two scopes in the admin role. `VOUCHED_SCOPES` and its docstring stay: the docstring already excludes "every scope added later". |
| `OPENAPI_TAGS` (`app/api/v1/common/openapi.py`), `router.py`; `PAGED_ENDPOINTS`, `OPERATION_ID_PATTERN` and the area pins in `tests/api/test_openapi_contract.py` | **change** (CW-6) | The `scheduling` tag and router; the pins name the new area, and `OPERATION_ID_PATTERN` gains `scheduling`. `PAGED_ENDPOINTS` and the area pins exist only until the test-budget stack lands. |
| `ROUTES` (`tests/api/test_route_contract.py`), the API packages of `test_the_endpoints_neither_catch_errors_nor_raise_http_exceptions_and_type_every_parameter_by_an_alias` (`tests/test_architecture.py`) - both from the test-budget stack | **change** (CW-6, CW-7, CW-9, CW-11, CW-13) | One row per scheduling route (scope, error rows); the API package joins the list in CW-6. Before that stack lands, the per-domain files it replaces take the same rows ("Test contract"). |
| `Page`, `PageParams`, `require_scopes`, `error_responses`, `ApiModel`, `DBSession` | **reuse** | API conventions; a create answers `201` with a `Location` header, as `create_lesson` does. |
| `EXTERNAL_LINKS` (`app/services/crm/parties.py`), `LINKS` (`tests/db/crm/test_crm_party_delete_api.py`) | **change** (CW-5) | Rows for `offer.student_party_id` and `offer.payer_party_id`; the CRM imports only the model from `app.core`. |
| `get_schemata`, `migrations/env.py` | **reuse** | The new model package creates its schema. |
| `_APPLICATION_SCHEMAS` (`tests/db/test_migration_apply.py`), the `schema` parameters of `test_every_party_reference_of_billing_and_ext_has_its_external_link` (`tests/db/models/test_billing_models.py`), `test_the_models_define_the_six_schemas` (`tests/db/models/test_schemata.py`, while it exists) | **change** (CW-5) | Gain `scheduling`. |
| `Settings` (`app/core/config.py`), `CROSSINGS` (`tests/test_architecture.py`; before the test-budget stack, `CORE_TO_INTEGRATIONS` in `tests/integrations/test_integrations_architecture.py`) | **change** (CW-12) | `CalcomSettings` nested; `app.integrations.calcom.config` joins the crossing of `app/core/config.py`. |
| `calendar.mailbox`, `GraphClient.connect(mailbox=...)`, `tag_event`, `classify`, `CALENDAR__RULES` | **reuse**, untouched | P2; under the default rules an offered event gets no category (decision E). |
| `test_each_layer_imports_nothing_of_app_but_what_its_boundary_allows` (`tests/test_architecture.py`, the test-budget stack; before it, `tests/test_calendar_architecture.py` and `ALLOWED` in `tests/api/test_billing_architecture.py`) | **change** (CW-5) | Gains the rows `scheduling-services` and `scheduling-api` (decision A's API rule, with its one exception); the rows of billing, the calendar arc and the CRM stay, so they import no scheduling. |
| `test_the_rule_modules_import_only_their_allowlist_and_read_no_clock` (`tests/test_architecture.py`) | **change** (CW-10) | Gains `app/services/scheduling/schedule_rules.py`. |
| `docs/specs/billing.md` "Calendar import" | **change** (this spec's PR) | The `tentative` row of the import table and an **Amended** line in its status block; the Cancellations bullet already names offers only (`billing.md`'s own amendment). |
| `AGENTS.md` "Data and secrets", the sentence on `just worker-jobs` | **change** (CW-8, CW-9) | `scheduling.*` jobs call Microsoft Graph with the configured `GRAPH__*` settings (CW-8) and write the lesson calendar of `GRAPH__MAILBOX` (CW-9); `billing.md`'s SF4-4 names `billing.*`. |
| `docs/testing.md` | **change** (CW-1) | Not on `main` yet: the test-budget stack creates it, and CW-1 waits for it. Then the scheduling area and BIL-11. |
| `ARCHITECTURE.md`, `DATABASE_SCHEMA.md`, `AGENTS.md`, `app/integrations/AGENTS.md`, `.env.example` | **change** (the slice that changes what they describe) | Standing criterion. |

## Offers

### Life

| Offer state | Means | Its slots' events |
|---|---|---|
| `open` | Waiting for the family's answer. | Tentative; the week shows them as `offered`. |
| `accepted` | The family took one slot (`offer_slot.chosen`). | The chosen one becomes busy, the others are deleted (`scheduling.settle_offer`) - unless the maintainer changed one by hand (decision Y). |
| `withdrawn` | The maintainer took the offer back, or the family declined. | All deleted (`scheduling.settle_offer`) - unless the maintainer changed one by hand. |

Each slot has one `outlook_event` row, whose `state` records the Graph side:

| `outlook_event.state` | Means | Set by |
|---|---|---|
| `pending` | Row committed, create not answered yet. | `create_offer` |
| `created` | Graph answered with the event's id, or the find of decision H found it. | `create_offer`, a reconcile, a settle |
| `failed` | Proof that no event exists: refused, never sent, or not found by its key. | `create_offer`, a reconcile, a settle |
| `unknown` | The create may have arrived. | `create_offer` |
| `deleted` | Deleted by the knotum API, or found gone. | `scheduling.settle_offer` |
| `kept` | The maintainer changed it by hand; the knotum API writes it no more (decision Y). | `scheduling.settle_offer` |

`outlook_event.show_as` is what the knotum API last wrote and confirmed: `tentative` from the create, `busy` once the
settle job confirmed it.

### Flows

- **Create** (`POST /offers`, decision G). Connects first, before any statement; then validates the student
  (`require_named_student`, `UnknownStudentError` otherwise), the replaced lesson (decision S), subject and minutes
  (decision W), the title (`lesson_title`) and the slots (decision U), resolves the family (`get_student_payer`),
  commits, writes, records. Answers `201` with the offer and `Location: /api/v1/scheduling/offers/{offer_id}` - its
  slots' states included, so a `failed` or `unknown` slot shows at once - or, in `dry_run`, `200` with a
  `PlannedOffer` (decision J).
- **Reconcile** (`scheduling.reconcile_offer`, stored with the pending rows, due `RECONCILE_DELAY` (5 min) later):
  finds each `pending` or `unknown` slot by its key (decision H) and records `created` or `failed`. On an offer that
  is no longer `open` it then stores `scheduling.settle_offer`. Reads only.
- **Accept** (`POST /offers/{offer_id}/accept`, body `slot_id`). The offer is locked (`FOR UPDATE`); it must be
  `open` (`offer_not_open`), the slot must be its own (`unknown_offer_slot`), the chosen slot `created` and no slot
  `pending` (`offer_slot_not_ready`). Sets `accepted`, `closed_at` and `chosen`, stores `scheduling.settle_offer`,
  answers `200` with the offer.
- **Withdraw** (`POST /offers/{offer_id}/withdraw`). Same lock; `open` (`offer_not_open`), no slot `pending`
  (`offer_slot_not_ready`); sets `withdrawn` and `closed_at`, stores `scheduling.settle_offer`.
- **Settle** (`scheduling.settle_offer`, decisions I and Y), per slot of a closed offer: an `unknown` one is first
  found by its key; then each `created` one is read (`get_calendar_event`):

  | Read | Chosen slot | Any other slot |
  |---|---|---|
  | `404` | `deleted`, finding `OfferedEventGone` | `deleted` |
  | the row's times, `showAs` `tentative` | `PATCH` `showAs` `busy`, then `show_as = busy` | `DELETE`, then `deleted` |
  | the row's times, `showAs` `busy` | `show_as = busy`, no write: the effect is there | `kept`, finding `OfferedEventChanged` |
  | other times, or another `showAs` | `kept`, finding `OfferedEventChanged` | `kept`, finding `OfferedEventChanged` |

  Each write once per attempt; an unknown outcome fails the attempt, and the retry reads first. Each outcome is
  stored only if the slot's row still holds the state the run read. In `dry_run`, decision J.
- **The lesson** comes from the import (goal 1 runs it by itself; until then `POST /billing/calendar/import`). The
  week shows an accepted slot before that as a lesson without a `lesson` ("The schedule").

### Replacement slot (B4)

"Ersatztermin anbieten" in the cancellation dialog is `POST /offers` with `replaces_lesson_id`, after goal 1's
cancellation write; its chips are `suggested[]` of `GET /free-slots?minutes=<the lesson's minutes>`. The offer shows
the replaced lesson's start; decision M of `billing.md` stays: the replacement is a normal lesson. For a duration the
event type refuses, the free slots answer `422 slot_duration_not_offered`, the dialog shows no chips, and the
maintainer may still offer a time typed by hand (decision O).

## The schedule

`GET /scheduling/days?from=YYYY-MM-DD&to=YYYY-MM-DD`: Berlin days, both included, at most `MAX_SCHEDULE_DAYS` (14).
B1 asks for a Monday to Sunday, A1 (goal 6) for today and tomorrow.

```text
Schedule        from, to, sources {calendar: ok | unavailable, availability: ok | unavailable | not_configured}, days[]
ScheduleDay     date, items[] (timed, by start), all_day[]
ScheduleItem    kind, starts_at, ends_at, mark?, markers[], title?, name?, show_as?,
                student? {id, name}, family? {id, name}, subject?, lesson? {id, status, billable, minutes},
                offer? {id, slot_id}
AllDayItem      title?, first_day, last_day
```

An item belongs to the Berlin day it starts on; a busy time is split at Berlin midnight. Items are ordered by start,
then by kind in the order of the table below. No Graph id, `transactionId`, key or calendar name is answered.
`student` and `family` carry CRM display names (`display_names`); `family` is an offer's stored payer.

### Where an item comes from, first match wins

| Source | Condition | `kind` | Content |
|---|---|---|---|
| `billing.lesson` | starts in the range | `lesson` | student, subject, `lesson`, `mark`, markers; times from the lesson |
| `scheduling.offer_slot` | its offer is `open`, its event `pending`, `created` or `unknown` | `offered` | student, family, subject, `offer`, `show_as` `tentative` |
| `scheduling.offer_slot` | the chosen slot of an `accepted` offer, its event `created`, and no lesson points to a `billing.calendar_event` whose `external_id` is its `event_id` | `lesson` | student, subject, `offer`, `lesson` null, `mark` as for a `planned` lesson; times from the row |
| Graph occurrence | its id is the `external_id` of a `billing.calendar_event` a lesson points to (`Lesson.calendar_event_id`) | - | left out: its lesson shows it |
| Graph occurrence | its id is the `event_id` of an `outlook_event` of kind `offer_slot` that is not `kept` | - | left out: an open or accepted slot shows from its row, a withdrawn or unchosen one is being deleted |
| Graph occurrence | `isCancelled` | - | left out |
| Graph occurrence | all-day | `all_day[]` | `title` |
| Graph occurrence | `is_first_meeting` on its title | `first_meeting` | `title`, `name` (the name part `parse_title` reads), `show_as`, marker `phone` when `is_phone_call` |
| Graph occurrence | tentative, and `propose` on it as if busy gives a lesson | `offered` | student and subject from the rules, `title`, no `offer`: an offer made by hand |
| Graph occurrence | `propose` gives a lesson | `lesson` | student and subject from the rules, `lesson` null, `mark` by the table below with status `planned` or `cancelled` |
| Graph occurrence | any other answer | `appointment` | `title`, `show_as` |
| Cal.com busy time | after decision N | `busy` | times only |

`title` and a first meeting's `name` are read live and never stored (**pending approval**, open question 3).
`propose` runs with billing's roster (`calendar_roster`). An `unknown` slot whose event did arrive shows twice - once
from its row, once as an offer made by hand - until the reconcile finds it, at most `RECONCILE_DELAY` plus one job
run.

### Lesson marks

First match wins. "Ended" is `starts_at + minutes <= now`; "charged" is an active `billing.lesson_charge`
(`billing.md`, SF5-3); "unconfirmed" is `confirmed_at` NULL (`billing.md`, decision AA, SF2-4) - a lesson only Graph
knows yet is unconfirmed.

| # | Lesson | `mark` | B1 legend |
|---|---|---|---|
| 1 | charged | `billed` | Abgerechnet |
| 2 | ended, unconfirmed | `to_confirm` | Zu bestätigen |
| 3 | billable, ended | `to_bill` | Abzurechnen |
| 4 | `cancelled` | `cancelled` | Abgesagt |
| 5 | `not_held` | `not_held` | - |
| 6 | `held`, not billable | `goodwill` | - |
| 7 | anything else | `confirmed` | Bestätigt |

Row 2 matches billing's "not confirmed yet" (`ended=true&confirmed=false`): a past `planned` lesson, or a `cancelled`
one the import created from `Abgesagt`. A billable `cancelled` lesson that has not ended (B4's "Berechnen" before the
start) is `cancelled`, not `confirmed`.

Markers: `manual_billing` when the lesson's payer - the stored `payer_party_id`, else the student's payer now
(`get_student_payer`) - is billed by hand (B1 "BuT"); `phone` on a first meeting; `prepaid` (B1 "Vorkasse") when that
payer has a `billing.prepaid_account` whose window holds the lesson's Berlin day (CW-11b); `series` (B1 "Serie") with
`calendar-series.md`.

## Free slots

`GET /scheduling/free-slots?minutes=&student_id=&from=&to=` (decisions O, W and X) answers

```text
FreeSlots       minutes, minutes_source: request | student | default, subject?, subject_source: student | none,
                suggested[] {starts_at, ends_at}, slots[] {starts_at, ends_at}
```

`slots[]` is every start Cal.com offers in the range, in start order; `suggested[]` the earliest start of each Berlin
day, at most `MAX_SUGGESTED_SLOTS` (4). `subject` is the student's latest lesson's, only with `student_id`. An
unknown `student_id` is `422 unknown_student`; a duration Cal.com refuses `422 slot_duration_not_offered`. Which to
suggest beyond the earliest per day is P1-2.

## Graph-write foundation

What this spec adds for every appointment the knotum API writes, and what `calendar-series.md` extends.

**`GraphClient` (`app/integrations/graph/client.py`), for the lesson-calendar client only.** A new guard
`_require_lesson_calendar` refuses a mailbox-row client - the tagging's client keeps its own methods and
`_require_mailbox_row`, these are billing's calendar's. Every path names the confirmed calendar's id, so no write
reaches another calendar of the mailbox; an event id passes `id_segment`.

| Method | Request | Returns |
|---|---|---|
| `create_event(draft: EventDraft)` | `POST CALENDAR_EVENTS_TEMPLATE` (`/users/{mailbox}/calendars/{calendar_id}/events`), the body of decision E with `transactionId` and the key under `KEY_PROPERTY_ID` | `CreatedEvent` (`id`, `show_as`, `start`, `end`, parsed by `_written`) or `PlannedRequest` |
| `get_calendar_event(event_id)` | `GET CALENDAR_EVENT_TEMPLATE` (`.../events/{event_id}`), `$select=id,type,showAs,start,end` | `LessonCalendarEvent`, or `None` on `404` |
| `find_created_event(key)` | `GET CALENDAR_EVENTS_TEMPLATE`, `$filter` on `KEY_PROPERTY_ID` equal to the key, `$select=id` (decision H) | the ids found (none, one, or more) |
| `set_show_as(event_id, show_as)` | `PATCH CALENDAR_EVENT_TEMPLATE`, body `{"showAs": ...}` only | `None`, or `PlannedRequest` |
| `delete_event(event_id)` | `DELETE CALENDAR_EVENT_TEMPLATE` | `None` once gone (a `404` too), or `PlannedRequest` |
| `event_instances(event_id, start, end)` | `GET .../events/{event_id}/instances`, `$select=id,type,showAs,start,end` | a list, to the last page |

Every write goes through `_Deadline.run_write` and `_write`: sent once, a `429` raised with its `Retry-After`, a
write that may have arrived is `OutcomeUnknownError`. `EventDraft` (`subject` out of `repr`, `start`, `end`,
`show_as`, `key`) and the read models live in `app/integrations/graph/models.py`; `ShowAs` is a `StrEnum` of Graph's
six values, and a value outside them reads as `unknown`. Start and end are compared as UTC instants. `event_instances`
has no caller in this spec: `calendar-series.md` reads a series' occurrences with it.

**`scheduling.outlook_event` and `app/services/scheduling/outlook.py`.** One row per event the knotum API creates,
with its `kind`, `transaction_id` (the key), `event_id`, `state`, `show_as` and times; the service holds the steps
every caller shares: `create_events` (the caller's pending `outlook_event` rows committed together with whatever links
them - an `offer_slot`'s `outlook_event_id` here, a series time's or a resumed occurrence's link in
`calendar-series.md` - in one transaction before the first write, so no pending row exists without its link; one write
each, outcomes stored), `resolve_events` (find again by the key), `confirm_show_as` and `remove_event` (read first;
write only to an event as the knotum API left it, else `kept` - decisions I and Y). Offers call them with
`kind = 'offer_slot'`.

**What `calendar-series.md` extends:** `EventDraft` gains a recurrence, `outlook_event_kind` gains its kinds, and
deleting one occurrence is `delete_event` with the occurrence's id, found through `event_instances`. It brings its
own tables for what a series means.

## Cal.com client

`app/integrations/calcom/` (CW-12, **pending approval**): `config.py` with `CalcomSettings` nested in `Settings`,
`client.py` with `CalcomClient.connect(settings)`, `models.py`. It builds one `IntegrationHttp` with
`allowed_hosts=frozenset({"api.cal.com"})`, the key as a bearer credential and the `cal-api-version` each endpoint
needs. Its reads:

| Method | Reads | Keeps |
|---|---|---|
| identity check in `connect` | the authenticated user (CW-SP2 names the endpoint) | whether its username equals `CALCOM__USERNAME`; otherwise `IdentityCheckError`, before any other call |
| `busy_times(start, end, skip_external_id)` | the connected calendars, then the busy times of every one but `skip_external_id` (CW-SP2 names both endpoints and whether busy times can be read per calendar) | `BusyTime(start, end)` per item; a calendar's external id only to compare it, never logged; nothing else is read into a model |
| `slots(start, end, minutes)` | `GET /v2/slots` as knotum Site calls it, `eventTypeSlug` = `CALCOM__EVENT_TYPE_SLUG`, `duration` = `minutes` | the start instants, converted to UTC |

A read is bounded in time like Graph's - its own `READ_DEADLINE_SECONDS` and `MAX_ATTEMPTS` in
`app/integrations/calcom/client.py` - and only a throttled read is repeated. The scheduling service translates its
errors: `AvailabilityUnavailableError` (502) for free slots, `sources.availability = unavailable` in the schedule.
`skip_external_id` is the lesson calendar's Graph id from the schedule's own connect; when Graph is unavailable, or
CW-SP2 shows no per-calendar read, decision N's fallback by geometry applies.

## Tables

Schema `scheduling`. Every table has `id UUID PRIMARY KEY` and the timestamps of `TimestampMixin`. Who wrote a row is
stored in `principal_type` and `principal_id`, as in billing.

```sql
scheduling.offer_state = ('open', 'accepted', 'withdrawn')
scheduling.outlook_event_kind = ('offer_slot')               -- calendar-series.md adds its kinds
scheduling.outlook_event_state = ('pending', 'created', 'failed', 'unknown', 'deleted', 'kept')
scheduling.show_as = ('tentative', 'busy')

-- scheduling.outlook_event  (CW-5) - an event the knotum API created in the lesson calendar
kind outlook_event_kind NOT NULL
transaction_id UUID NOT NULL UNIQUE                          -- the key: Graph's transactionId and KEY_PROPERTY_ID
event_id TEXT NULL UNIQUE                                    -- Graph's id; never logged, never answered
state outlook_event_state NOT NULL DEFAULT 'pending'
show_as show_as NOT NULL
starts_at TIMESTAMPTZ NOT NULL
ends_at TIMESTAMPTZ NOT NULL                                 -- ck_outlook_event_times: ends_at > starts_at
-- ck_outlook_event_id: (state IN ('created', 'deleted', 'kept')) = (event_id IS NOT NULL)

-- scheduling.offer  (CW-5)
student_party_id UUID NOT NULL REFERENCES core.party(id) ON DELETE RESTRICT   -- EXTERNAL_LINKS kind 'offer'
payer_party_id UUID NULL REFERENCES core.party(id) ON DELETE RESTRICT     -- the family; EXTERNAL_LINKS kind 'offer_payer'
subject TEXT NOT NULL
minutes INTEGER NOT NULL CHECK (minutes > 0 AND minutes % 15 = 0 AND minutes <= 1440)  -- ck_offer_minutes
replaces_lesson_id UUID NULL REFERENCES billing.lesson(id) ON DELETE SET NULL
state offer_state NOT NULL DEFAULT 'open'
closed_at TIMESTAMPTZ NULL                                   -- ck_offer_closed: (state = 'open') = (closed_at IS NULL)
principal_type TEXT NOT NULL
principal_id TEXT NOT NULL
INDEX (state, created_at)

-- scheduling.offer_slot  (CW-5)
offer_id UUID NOT NULL REFERENCES scheduling.offer(id) ON DELETE RESTRICT
outlook_event_id UUID NOT NULL UNIQUE REFERENCES scheduling.outlook_event(id) ON DELETE RESTRICT
chosen BOOLEAN NOT NULL DEFAULT false
UNIQUE (offer_id) WHERE chosen                               -- uq_offer_slot_chosen
```

A slot's times are its `outlook_event`'s. No table holds a title, a name, a calendar name or a Cal.com value.

Constants: `MAX_OFFER_SLOTS` (5) in `app/services/scheduling/offers.py`; `RECONCILE_DELAY` (5 minutes) and
`DRY_RUN_RECHECK` (1 hour) in `app/services/scheduling/outlook.py` (CW-7, beside `create_events`), shared by every
scheduling job that writes; `MAX_SCHEDULE_DAYS` (14), `MAX_FREE_SLOT_DAYS` (14), `DEFAULT_SLOT_MINUTES` (60)
and `MAX_SUGGESTED_SLOTS` (4) in `app/services/scheduling/schedule.py`; `KEY_PROPERTY_ID` in
`app/integrations/graph/client.py`.

## Route map

Under `/api/v1/scheduling`, tag `scheduling`. R is `scheduling:read`, W is `scheduling:write`.

| Method and path | Scope | Slice | Does |
|---|---|---|---|
| `GET /days` | R | CW-11 (busy: CW-13) | The schedule of a range ("The schedule"). |
| `GET /free-slots` | R | CW-13 | Free slots for a duration ("Free slots"). |
| `GET /offers` | R | CW-6 | `Page[Offer]`, newest first; filters `state`, `student_id`. |
| `POST /offers` | W | CW-7 | Creates an offer and its tentative events: `201` with the offer and its `Location`, `200` with a `PlannedOffer` in `dry_run`. |
| `GET /offers/{offer_id}` | R | CW-6 | One offer. |
| `POST /offers/{offer_id}/accept` | W | CW-9 | Body `slot_id`; `200` with the offer. |
| `POST /offers/{offer_id}/withdraw` | W | CW-9 | `200` with the offer. |

An `Offer` shows `id`, `student` (`id`, `name`), `family` (`id`, `name`) or null, `subject`, `minutes`, `state`,
`replaces_lesson` (`id`, `starts_at`) or null, `created_at`, `closed_at` and `slots` (`id`, `starts_at`, `ends_at`,
`calendar_state`, `show_as`, `chosen`); names come from `display_names`. The request's `subject`, `minutes` and slot
starts take `SubjectLabel`, `Minutes` and `StartsAt` of `app/api/v1/billing/schemas.py` (decision A). A
`PlannedOffer` shows `student`, `family`, `subject`, `minutes`, `title` and `slots` (`starts_at`, `ends_at`).

## Error catalog

Closed. The classes live in `app/services/scheduling/errors.py`. A slice that seems to need another stops and
reports.

| Category | Classes |
|---|---|
| `NotFoundError` (404) | `OfferNotFoundError` |
| `ConflictError` (409) | `OfferNotOpenError`, `OfferSlotNotReadyError` |
| `DomainValidationError` (422) | `UnknownOfferSlotError`, `OfferTitleNotUniqueError`, `OfferLessonMismatchError`, `OfferSubjectRequiredError`, `OfferSlotInPastError`, `SlotDurationNotOfferedError` (CW-13) |
| `UpstreamError` (502) | `AvailabilityUnavailableError` (CW-13) |

Reused from billing, whose catalog stays closed, and re-exported by `app/services/scheduling/errors.py`:
`UnknownStudentError` (422) for the student of an offer or of the free slots, `CalendarUnavailableError` (502) for a
create whose connect fails. A `replaces_lesson_id` that names no lesson is `OfferLessonMismatchError`. Overlapping or too many slots are refused by the request model. No message
repeats a name, a title, an event id or a `transactionId`.

## Jobs

| Kind | `dedupe_key` | Stored by | Does |
|---|---|---|---|
| `scheduling.reconcile_offer` | offer id | `create_offer`, due `RECONCILE_DELAY` later | Resolves `pending` and `unknown` slots (reads only); on a closed offer stores `scheduling.settle_offer`. Finding: `OfferedEventAmbiguous`. |
| `scheduling.settle_offer` | offer id | accept, withdraw, `scheduling.reconcile_offer`, itself in `dry_run` | Decisions I, J and Y. Findings: `OfferedEventGone`, `OfferedEventChanged`, `OfferedEventAmbiguous`. |

Constants in `app/services/scheduling/jobs.py`; handlers registered in `HANDLERS` of `app/workers/jobs.py`. A
payload holds the offer id only.

## Settings

| Setting | Slice | Meaning |
|---|---|---|
| `GRAPH__MODE`, `GRAPH__MAILBOX`, `GRAPH__CALENDAR_NAME` | existing | Billing's: the lesson calendar and whether its writes leave. |
| `CALCOM__API_KEY` | CW-12 | The Cal.com key; a secret (`SecretStr`). Unset: the schedule's `availability` is `not_configured`, free slots answer `502 availability_unavailable`. |
| `CALCOM__USERNAME` | CW-12 | The Cal.com user the key must belong to (identity check). |
| `CALCOM__EVENT_TYPE_SLUG` | CW-12 | The event type whose slots are free slots. |

All optional (ADR 0010 point 11), each with its line in `.env.example`.

## Logs

A line names an offer and a slot by their ids and a job by its id and kind. No line, error, `repr`, `last_error`,
alert or job payload holds a title, a name, a location, an event id, a `transactionId` or key, a calendar name or
external id, the Cal.com key or username. No answer holds an event id, a `transactionId` or key or a calendar name; titles and names reach only the
answers this spec names. The preview of decision J is `scheduling_write_planned` (the write, the offer's id, the
slot's id).

## Success metrics

- A week in B1 is planned from the admin alone; no busy time of any connected calendar is missing.
- An accepted offer is a lesson after the next import, with no hand edit; a withdrawn one leaves nothing in Outlook
  and no row in billing.
- No `outlook_event` row stays `pending` or `unknown` longer than `RECONCILE_DELAY` plus one job run.
- No appointment the maintainer changed by hand is written by the knotum API.
- No title, name or event id in a log line, `last_error` or alert.

## Requirements

### Must-have (P0)

Standing criteria, for every slice:

- [ ] `just check-all` is green.
- [ ] No test, CI job or agent session reaches Microsoft Graph or Cal.com; tests use `httpx.MockTransport` and
      synthetic data.
- [ ] Nothing "Logs" excludes appears in a log line, error, `repr`, `last_error` or job payload; one test per slice
      that logs.
- [ ] `app/services/scheduling/` and `app/api/v1/scheduling/` import only what decision A names, and
      `app/services/billing/`, `app/services/calendar/` and `app/services/crm/` import nothing of them (the rows
      `scheduling-services` and `scheduling-api` in `tests/test_architecture.py` from CW-5; the rows of billing, the
      calendar arc and the CRM unchanged).
- [ ] Every foreign key into `core.party` has its `EXTERNAL_LINKS` row.
- [ ] `openapi.json` is regenerated, never edited; after a change, `just test-clients` is green.
- [ ] The slice updates the docs it makes wrong - `ARCHITECTURE.md`, `DATABASE_SCHEMA.md`, `AGENTS.md` (schemas, test
      folders and the `just worker-jobs` sentence), `app/integrations/AGENTS.md`, `.env.example`, `docs/testing.md` -
      in the same PR.

**CW-1 - The import skips tentative appointments.** _Billing code; runs in Claude Code only._
- _Technique:_ `ShowAs` and `CalendarEvent.show_as` in `app/integrations/graph/models.py` (a value outside Graph's
  six reads as `unknown`); `Occurrence.tentative`, `NoLessonReason.TENTATIVE` and its rule right after `all_day` in
  `propose`; `_occurrence` in `app/services/billing/calendar.py` maps `show_as`. One revision (the next free number
  in merge order) widens `ck_calendar_event_reason`; its downgrade sets `tentative` to `NULL`. `openapi.json`
  regenerated (`NoLessonReason` gains `tentative`) and `just test-clients` green. The "Test contract" area in
  `docs/testing.md` (which the test-budget stack creates; CW-1 waits for it) with BIL-11 changed; this spec's PR
  adds the row to `billing.md`'s import table. Tentative test events come from
  `graph_event(showAs=...)` in `tests/integrations/graph/fake_graph.py`; Graph's fixtures are not patched.
- _Tests that change:_ `test_the_first_matching_row_wins` in `tests/test_billing_calendar_rules.py` gains the
  tentative rows (the existing row tests keep their names); `tests/db/billing/test_billing_calendar_import.py` gains
  cases only.
- _Tests:_ BIL-11, SCH-2, MIG-1, MIG-2, MIG-4.
- _Acceptance criteria:_
  - [ ] A tentative occurrence titled like a lesson gets `reason = tentative` and no lesson; an all-day one keeps
        `all_day`.
  - [ ] The same occurrence read as `busy` at the next import gets its `planned` lesson.
  - [ ] A tentative occurrence that vanishes leaves no `calendar_event` row; one whose lesson exists - a hand-made
        tentative appointment the old import made a lesson of - is flagged `changed`, the lesson unchanged.
  - [ ] A `showAs` outside Graph's six values never fails the import.
  - [ ] The revision applies and reverses with a `tentative` row present.
  - [ ] Mutation probe: without the new rule in `propose`, the first criterion's test fails.

**CW-2 - Billing's title helpers for scheduling.** _Billing code; runs in Claude Code only._
- _Technique:_ `is_first_meeting(title) -> bool` and `is_phone_call(occurrence) -> bool` (the phone category or a
  phone number as location, over the private `_has_category`) in `calendar_rules.py`, extracted from `propose` with
  the same answers; `_roster` in `app/services/billing/calendar.py` becomes `calendar_roster`; `lesson_title(session,
  student_id, subject) -> str | None` there builds the title of decision F and returns `None` unless `parse_title`
  gives the subject back, the subject is no first meeting and `match_name` gives this student.
- _Tests that change:_ none.
- _Tests:_ BIL-11, SCH-3 (billing half).
- _Acceptance criteria:_
  - [ ] `propose` answers every existing rule test as before.
  - [ ] `lesson_title` returns the title for a unique student and `None` for two students of one name, a former
        student, a subject that holds ` mit ` and a subject that reads as a first meeting.
  - [ ] An alias for the name does not make `lesson_title` succeed for another student.

**CW-3 - Lesson-calendar event writes in `GraphClient`.**
- _Technique:_ `_require_lesson_calendar` and `CALENDAR_EVENT_TEMPLATE` - unless `billing.md`'s SF2-7 landed first,
  then reused -, `CALENDAR_EVENTS_TEMPLATE`, `KEY_PROPERTY_ID`, `EventDraft`, `CreatedEvent`, `create_event`,
  `set_show_as` and `delete_event` ("Graph-write foundation"); the module and class docstrings of `client.py` say
  which client reaches what; `_require_mailbox_row` and the mailbox-row methods stay as they are. `fake_graph.py`
  answers the new paths. If `billing.md`'s M27 is answered with its proposal and CW-3 lands before SF2-7, CW-3's PR
  carries the new ADR M27 names, as `Proposed` (open question 6).
- _Tests that change:_ SF2-7's test of what the lesson-calendar client reaches, if SF2-7 landed first, admits
  `create_event`, `set_show_as` and `delete_event`; new tests in
  `tests/integrations/graph/test_graph_lesson_calendar_writes.py`.
- _Tests:_ SCH-4 (client half), SCH-6, SCH-7 (client half), CAL-7.
- _Acceptance criteria:_
  - [ ] `create_event` sends exactly the body of decision E, `transactionId` and the key under `KEY_PROPERTY_ID`
        included; in `dry_run` it returns the planned request and sends nothing.
  - [ ] A `5xx`, a transport failure and a cut at the deadline are `OutcomeUnknownError`; a `4xx` is
        `IntegrationRejectedError`; a `429` carries its `Retry-After`; nothing is sent twice.
  - [ ] Each method refuses a mailbox-row client before sending; each path names the confirmed calendar's id; an id
        holding `/`, `?`, `#` or `..` is refused.
  - [ ] `set_show_as` sends `showAs` alone; `delete_event` reads a `404` as gone.

**CW-4 - Lesson-calendar event reads in `GraphClient`.**
- _Technique:_ `get_calendar_event`, `find_created_event`, `event_instances`, `LessonCalendarEvent`,
  `EVENT_INSTANCES_TEMPLATE` ("Graph-write foundation"); decision H. It does not wait for CW-SP1's run: if the run
  amends decision H, this slice's find follows before `GRAPH__MODE=live`.
- _Tests that change:_ none; new tests in `tests/integrations/graph/test_graph_lesson_calendar_reads.py`.
- _Tests:_ SCH-4 (find half), SCH-6, CAL-17.
- _Acceptance criteria:_
  - [ ] `get_calendar_event` asks only for its `$select` and reads a `404` as `None`.
  - [ ] `find_created_event` sends the `$filter` on `KEY_PROPERTY_ID` with the key asked for, on the confirmed
        calendar's path, and returns every id the answer holds - none, one or more; the key passes as a UUID only.
  - [ ] `event_instances` follows `@odata.nextLink` on the Graph host only and refuses more than `MAX_PAGES`.
  - [ ] No read model keeps a subject.

**CW-5 - The scheduling domain and its tables.**
- _Technique:_ the model package `app/core/db/models/scheduling/` (`SchedulingBase`, `OutlookEvent`, `Offer`,
  `OfferSlot`) and one revision; `Scope.SCHEDULING_READ` ("Read the schedule, free slots and offers.") and
  `Scope.SCHEDULING_WRITE` ("Offer slots to a family, record the answer and withdraw an offer.") in
  `ROLE_SCOPES[Role.ADMIN]`; `app/services/scheduling/` with `errors.py` and `jobs.py`;
  `ExternalLink("offer", Offer.student_party_id, true())` and `ExternalLink("offer_payer", Offer.payer_party_id,
  true())` in `EXTERNAL_LINKS`; `errors.py` re-exports `UnknownStudentError` and `CalendarUnavailableError`;
  the boundary rows `scheduling-services` and `scheduling-api` (decision A's API rule) in `tests/test_architecture.py`.
  CRM-9 and CRM-10 in `docs/testing.md` read "while a link outside the `core` and `auth` schemas holds it" and "Every
  column outside the `core` and `auth` schemas that references a party has its delete guard." - whichever of CW-5 and
  `registration.md`'s RG-1 lands first writes them, the other checks them.
- _Tests that change:_ `tests/auth/test_scopes.py` and `tests/auth/test_roles.py` (the inventories),
  `_APPLICATION_SCHEMAS` in `tests/db/test_migration_apply.py`, `LINKS` in `tests/db/crm/test_crm_party_delete_api.py`,
  the `schema` parameters of `test_every_party_reference_of_billing_and_ext_has_its_external_link` in
  `tests/db/models/test_billing_models.py` (gain `scheduling`); `test_the_models_define_the_six_schemas` in
  `tests/db/models/test_schemata.py` where it still exists (the test-budget stack removes it).
- _Tests:_ SCH-1 (scopes half), OPS-4, MIG-1 to MIG-4, MIG-6, CRM-9, CRM-10.
- _Acceptance criteria:_
  - [ ] The database refuses a second chosen slot of one offer, an open offer with `closed_at`, a `created` or
        `kept` event without an id, a `pending` one with an id and minutes off the quarter hour.
  - [ ] Deleting a student or a payer party with an offer is `409 party_in_use`; deleting a replaced lesson leaves the offer with
        `replaces_lesson_id` null.
  - [ ] The architecture test fails for an import of `app.api` or `app.workers` from `app/services/scheduling/`; for
        an import of `app.services.billing` or of `app.api.v1.billing` other than its `schemas` module from
        `app/api/v1/scheduling/`; and for an import of `app.services.scheduling` from billing, the calendar arc or the
        CRM.
  - [ ] The downgrade drops the schema's tables and its four enum types.

**CW-6 - Offer reads and the scheduling routes.** _Needs SF2-4 of `billing.md` (`display_names`)._
- _Technique:_ `get_offer`, `list_offers` in `app/services/scheduling/offers.py`, names through `display_names`; `app/api/v1/scheduling/`
  (`offers.py`, `schemas.py` with `Offer`, `params.py` with the `Page` filters) with its tag in `OPENAPI_TAGS` and its
  router in `router.py`; the routes' rows in `ROUTES` of `tests/api/test_route_contract.py`, and the API package in
  the parametrize list of
  `test_the_endpoints_neither_catch_errors_nor_raise_http_exceptions_and_type_every_parameter_by_an_alias`.
- _Tests that change:_ the area, tag, `OPERATION_ID_PATTERN` (gains `scheduling`) and `PAGED_ENDPOINTS` pins of
  `tests/api/test_openapi_contract.py` (`PAGED_ENDPOINTS` and the area pins while they exist); `ROUTES` and the
  parametrize list above ("Test contract").
- _Tests:_ SCH-1, API-4, API-5.
- _Acceptance criteria:_
  - [ ] `GET /offers` filters by `state` and `student_id`, newest first, in pages without gaps.
  - [ ] An `Offer` shows the fields of "Route map" - the student's and the family's names as the CRM shows them,
        `family` null without a stored payer - and no event id, `transactionId` or key.
  - [ ] An unknown offer is `404 offer_not_found`.
  - [ ] `just test-clients` is green.

**CW-7 - Create an offer.**
- _Technique:_ `create_offer` in `offers.py`; `create_events` in `app/services/scheduling/outlook.py`; `POST /offers`
  with its request model (slots refused by decision U and `MAX_OFFER_SLOTS`; `subject` and `minutes` optional,
  decision W), the `Location` header and `PlannedOffer`. The order and the mid-request commit of decision G; the
  family from `get_student_payer`; `scheduling.reconcile_offer` stored with the pending rows (its handler comes with CW-8;
  until then the worker defers the kind, decision G of `calendar-categories.md`); `RECONCILE_DELAY` and
  `DRY_RUN_RECHECK` in `outlook.py`.
- _Tests that change:_ the route's row in `ROUTES` ("Test contract").
- _Tests:_ SCH-3, SCH-4, SCH-7, SCH-14.
- _Acceptance criteria:_
  - [ ] A create with three slots stores one offer, three slots and three events, sends three creates and answers
        each slot's state; a refused second create leaves it `failed` and the others `created`.
  - [ ] The answer is `201` with `Location: /api/v1/scheduling/offers/{offer_id}`; the offer stores the student's
        payer as `payer_party_id`, null while the payer is ambiguous.
  - [ ] No statement runs before the Graph connect, and the pending `outlook_event` rows and their `offer_slot` rows
        are committed in one transaction before the first create is sent (a test transport that reads the database
        and the session's statements).
  - [ ] A failing token or identity check answers `502 calendar_unavailable` and stores nothing.
  - [ ] `dry_run` answers `200` with a `PlannedOffer` and stores nothing.
  - [ ] `replaces_lesson_id` of another student's lesson, of a `planned` or `held` one, or of no lesson is
        `offer_lesson_mismatch`; without `subject` and `minutes` the replaced lesson's are used, else the student's
        latest lesson's; a student without any lesson and no `subject` is `offer_subject_required`.
  - [ ] An unknown or former student is `unknown_student`.
  - [ ] A title `lesson_title` refuses is `offer_title_not_unique`, before any row or write.
  - [ ] A slot in the past is `offer_slot_in_past`; one off the whole minute, overlapping another of the same offer,
        or a sixth slot is a `422` of the request model.
  - [ ] Mutation probe: with the commit before the call removed, the second criterion's test fails.

**CW-8 - Reconcile.**
- _Technique:_ decision H as it stands after CW-SP1's run, if it has run; `resolve_events` in `outlook.py`; the
  handler `reconcile_offer` in `offers.py`, registered in `HANDLERS`. `AGENTS.md`'s sentence on `just worker-jobs`
  names `scheduling.*` jobs beside `calendar.*` (and `billing.*`, once `billing.md`'s SF4-4 named it): they call
  Microsoft Graph with the configured `GRAPH__*` settings.
- _Tests that change:_ none.
- _Tests:_ SCH-4, SCH-14, JOB-8.
- _Acceptance criteria:_
  - [ ] A `pending` and an `unknown` slot whose event exists - also moved to another day - become `created` with its
        id; one without becomes `failed`; two events with one key leave it `unknown` with the finding
        `OfferedEventAmbiguous`.
  - [ ] A failing read leaves both as they were and fails the attempt.
  - [ ] On a withdrawn offer a slot found `created` stores `scheduling.settle_offer`.
  - [ ] The job sends no write.
  - [ ] `AGENTS.md`'s sentence on `just worker-jobs` names `scheduling.*` jobs among those that call Microsoft Graph.

**CW-9 - Accept and withdraw.**
- _Technique:_ `accept_offer`, `withdraw_offer` and the handler `settle_offer` in `offers.py`; `confirm_show_as` and
  `remove_event` in `outlook.py`; the two routes. The same `AGENTS.md` sentence adds that a `scheduling.*` job
  writes the lesson calendar of `GRAPH__MAILBOX`.
- _Tests that change:_ the routes' rows in `ROUTES` ("Test contract").
- _Tests:_ SCH-5, SCH-8, SCH-14, CAL-7.
- _Acceptance criteria:_
  - [ ] Accept and withdraw follow "Flows", the repeated answer of decision D included; two concurrent accepts of
        one offer leave one chosen slot.
  - [ ] The settle job follows the table of "Flows": the chosen event `busy`, the others deleted; run again, it
        sends no write.
  - [ ] An alternative or a withdrawn slot the maintainer turned `busy` or moved is not deleted: its row is `kept`
        and the job ends with the finding `OfferedEventChanged`; a moved chosen event is not patched, the same.
  - [ ] A chosen event the maintainer deleted ends the job with the finding `OfferedEventGone`; a deleted
        alternative is no finding.
  - [ ] A write with an unknown outcome fails the attempt; the retry reads first.
  - [ ] In `dry_run` the job logs `scheduling_write_planned`, changes no row and stores its successor due
        `DRY_RUN_RECHECK` later; back in `live`, that successor writes.
  - [ ] `AGENTS.md`'s sentence on `just worker-jobs` says that a `scheduling.*` job writes the lesson calendar of
        `GRAPH__MAILBOX`.
  - [ ] Mutation probes: without the read before `delete_event`, the "run again" test fails; without the `showAs`
        and time check before `delete_event`, the "turned `busy` by hand" test fails.

**CW-10 - Schedule rules.**
- _Technique:_ pure functions in `app/services/scheduling/schedule_rules.py` (no session, no network, no clock):
  `lesson_mark` (given status, billable, ended, confirmed and charged), `classify_occurrence` (the item table, given
  billing's `propose` answers for the occurrence as it is and as if busy, `is_first_meeting` and `is_phone_call`),
  `subtract_busy` (decision N's fallback), `suggest_slots` (decision X), `split_at_midnight`.
- _Tests that change:_ the module list of `test_the_rule_modules_import_only_their_allowlist_and_read_no_clock` in
  `tests/test_architecture.py`.
- _Tests:_ SCH-9.
- _Acceptance criteria:_
  - [ ] One test per row of the item table and of "Lesson marks".
  - [ ] `subtract_busy` drops a busy interval wholly inside a lesson and keeps one that only partly overlaps a
        lesson whole; `suggest_slots` keeps the earliest start per Berlin day, at most four;
        `split_at_midnight` splits one across Berlin midnight in the weeks of both clock changes.
  - [ ] A tentative occurrence titled like a lesson is `offered` with its student and subject; a tentative one that
        is not is an `appointment` with `show_as` `tentative`.
  - [ ] An ended lesson with `confirmed_at` NULL - `planned`, or `cancelled` from `Abgesagt` - is `to_confirm`; a
        billable `cancelled` lesson that has not ended is `cancelled`.
  - [ ] The module imports no session, network or clock (its row in
        `test_the_rule_modules_import_only_their_allowlist_and_read_no_clock`).

**CW-11 - The schedule read.** _Pending approval: open question 3. Needs SF2-4 and SF5-3 of `billing.md`._
- _Technique:_ `read_schedule` in `app/services/scheduling/schedule.py`, given a `CalendarReader` from
  `schedule_calendar` (which wraps billing's `graph_calendar`; the dependency `get_schedule_reader` in
  `app/api/v1/scheduling/params.py` in the shape of `get_calendar_reader`), the `charged` lessons from
  `billing.lesson_charge`, `Lesson.confirmed_at` and `display_names`; `GET /days` with its query model (`from`, `to`, at most `MAX_SCHEDULE_DAYS`).
  `availability` is `not_configured` until CW-13.
- _Tests that change:_ the route's row in `ROUTES` ("Test contract").
- _Tests:_ SCH-9, SCH-10, SCH-14.
- _Acceptance criteria:_
  - [ ] A synthetic week holds every kind of the item table on the right Berlin day, in order.
  - [ ] A lesson's occurrence and an open slot's event appear once; an accepted offer's chosen slot before the
        import appears once, as a `lesson` without `lesson`, also while its event is still tentative; a `kept`
        event shows from Graph.
  - [ ] A failing Graph read answers `200` with lessons, open offers and accepted slots and `calendar: unavailable`.
  - [ ] A first meeting carries its `name`; the answer holds no Graph id, `transactionId` or key.
  - [ ] A range over 14 days, or `to` before `from`, is a `422`.

**CW-11b - The `prepaid` marker.** _Needs CW-11 and SFP-1a of `billing.md`; with CW-11, pending approval: open
question 3._
- _Technique:_ the marker rule beside `manual_billing` in `schedule_rules.py`; the payer's account windows read through
  `prepaid_windows(session, payer_party_ids)` of `billing.md`'s SFP-1a, as `route_lesson` reads them - the payer is the one of the `manual_billing` rule.
- _Tests that change:_ none.
- _Tests:_ SCH-9.
- _Acceptance criteria:_
  - [ ] A lesson whose payer has an account covering its day carries `prepaid`; one outside the window does not.

**CW-SP1 - Graph probe: offered-slot writes.** _Script by agents, run by the maintainer._
- _Technique:_ `scripts/graph/probe_offers.py` in the shape of `probe_notifications.py`: inline dependencies, the
  sign-in and env file of `record_calendar.py`, every write sent once, everything it created deleted - also on a
  failure or `Ctrl-C` -, output safe to paste (no address, title, id or token). It works on billing's calendar
  (`GRAPH__CALENDAR_NAME`), far in the future, under its own title prefix.
- _Maintainer's run_ (**pending approval:** open question 6 - step 1 uses the grant it asks about; the script can be
  written at once): (1) `Test-ServicePrincipalAuthorization` for `GRAPH__MAILBOX` shows
  `Application Calendars.ReadWrite` in scope - if not, `exchange-rbac-calendar.ps1 -Group` with `GRAPH__MAILBOX` as
  a member, then wait up to two hours; (2) `uv run scripts/graph/probe_offers.py --env-file <env file>`; (3) paste the
  output.
- _Tests:_ DP-9.
- _Acceptance criteria:_
  - [ ] The probe creates a tentative single event through the named calendar's path and prints the status.
  - [ ] It prints which of `id`, `showAs`, `transactionId`, `type` a read by id returns, and whether `calendarView`
        returns `transactionId`.
  - [ ] It creates the event with a key under `KEY_PROPERTY_ID` and prints how many events the `$filter` on that key
        finds - right after the create and after moving the event by a week.
  - [ ] It sends a second create with the same `transactionId` and prints how many events the window then holds.
  - [ ] It sets `showAs` `busy` alone and reads it back; it deletes the event and deletes it again, printing both
        statuses; it prints whether every id fits `GRAPH_ID`.
  - [ ] The results stand in "Verified behavior"; decisions G, H and I are confirmed or amended.

**CW-SP2 - Cal.com probe.** _Pending approval: open questions 1 and 2. Script by agents, run by the maintainer._
- _Technique:_ `scripts/calcom/probe_calcom.py`: inline dependencies; the key, username and event type slug from an
  env file outside every work tree (refused inside one, symlinks resolved); refuses CI and pytest; reads only;
  prints statuses, counts and key names - never a value.
- _Tests:_ DP-3, DP-9.
- _Acceptance criteria:_
  - [ ] It prints which endpoint names the authenticated user and whether the username matches.
  - [ ] It prints the number of connected calendars, the endpoint and parameters of their busy times, the keys a
        busy item carries and whether any carries a title-like key.
  - [ ] It prints whether busy times can be read, or told apart, per connected calendar, and whether each calendar's
        external id fits `GRAPH_ID` (never the id itself).
  - [ ] It prints, per duration 15, 30, 45, 60, 90 and 120, the number of slots for the next 14 days or the error status
        and code.
  - [ ] The results stand in "Verified behavior"; decisions N, O and R are confirmed or amended.

**CW-12 - Cal.com client.** _Pending approval: open questions 1 and 2. Needs CW-SP2._
- _Technique:_ "Cal.com client"; `CalcomSettings` nested in `Settings`; `.env.example`; `app/integrations/AGENTS.md`.
- _Tests that change:_ `CROSSINGS` in `tests/test_architecture.py` (before the test-budget stack lands,
  `CORE_TO_INTEGRATIONS` in `tests/integrations/test_integrations_architecture.py`).
- _Tests:_ SCH-11, SCH-12, DP-4, DP-8.
- _Acceptance criteria:_
  - [ ] A request to any host but `api.cal.com` is refused; the client has no write method.
  - [ ] Another username ends as `IdentityCheckError` before any other call.
  - [ ] `busy_times` reads no busy time of the calendar whose external id it is told to skip.
  - [ ] A busy item with a title, a calendar name and an address keeps start and end only; neither its `repr` nor a
        log line shows the rest.
  - [ ] A throttled read is repeated at most `MAX_ATTEMPTS`; any other error is not.
  - [ ] The key appears in no log line, error or `repr`.

**CW-13 - Busy times and free slots.** _Pending approval: open questions 1 and 2. Needs CW-11 and CW-12._
- _Technique:_ `read_schedule` gains an `AvailabilityReader`; `free_slots` in `app/services/scheduling/schedule.py`;
  `GET /free-slots` with its query model.
- _Tests that change:_ the tests of CW-11 that pin `availability: not_configured`; the route's row in `ROUTES`
  ("Test contract").
- _Tests:_ SCH-10, SCH-11, SCH-13.
- _Acceptance criteria:_
  - [ ] Busy times of another calendar appear as `busy`, the lesson calendar's own are left out at the source, and
        a private appointment that overlaps a lesson stays whole (decision N).
  - [ ] `GET /free-slots` answers `suggested[]` and `slots[]`; with `student_id` it answers the student's latest
        lesson's `subject` and the minutes' source; an unknown student is `unknown_student`.
  - [ ] A failing Cal.com read leaves the schedule `200` with `availability: unavailable`, and free slots
        `502 availability_unavailable`.
  - [ ] The duration follows decision O and is named in the answer; a duration Cal.com refuses is
        `slot_duration_not_offered`.

**CW-14 - Closing pass.**
- _Acceptance criteria:_
  - [ ] `ARCHITECTURE.md` has a "Scheduling" section; every doc named in the standing criteria matches the code.
  - [ ] This spec's status is `Implemented`, with the date - once CW-SP1 and CW-SP2 have run.

### Nice-to-have (P1)

- **P1-1 - Accept imports at once.** Once `billing.md`'s SF4-4 (the import as a job, `billing.import_calendar`) is on
  `main`, `scheduling.settle_offer` enqueues `IMPORT_CALENDAR` due now; the fixed dedupe key `lesson-calendar` pulls a
  waiting run forward. A slot beyond `IMPORT_DAYS_AFTER` is imported once the window reaches it.
- **P1-2 - Better suggested slots.** Prefer the hours of the student's series (`calendar-series.md`) over the
  earliest start per day (decision X).
- **P1-3** - _Moved to P0 (CW-11b)._
- **P1-4 - Retention of closed offers** (open question 7): a housekeeping pass deletes offers closed 90 Berlin
  days ago with their slots and events.
- **P1-5 - Medium on a lesson item** (A1 shows Discord or Teams), from the occurrence's category.
- **P1-6 - Medium on an offered event** (decision E): a Teams meeting or the Discord location from the student's
  preferred tool in the CRM, so the accepted lesson gets its link and its category without a hand edit.

### Future considerations (P2)

- The schedule joins the default calendars of the active `calendar.mailbox` rows, once the billing import reads
  them (P2 of `calendar-categories.md`).
- An offer to a party that is not a student yet.
- A message to the family (open question 4).

## Test contract

The first slice (CW-1) adds this area to `docs/testing.md` and changes BIL-11; each slice names its rows.

| Id | Contract | Layer |
|---|---|---|
| BIL-11 (changed) | The title rules, first match wins: all-day, **tentative**, phone, first meeting, no pattern, duration or off-minute, unmatched, ambiguous (never guessed), late cancellation (cancelled, not billable), else planned. An alias wins, for a current student only. | Unit |
| SCH-1 $ | Every scheduling read needs `scheduling:read`, every write `scheduling:write`; a Discord exchange never carries either. | Unit (API) |
| SCH-2 $ | A tentative occurrence never gets a lesson; once busy, the next import proposes its lesson; a vanished tentative occurrence leaves no row. | DB |
| SCH-3 $ | The offered title gives this student and subject back under the import's rules, or the offer is refused before any row or write. | DB |
| SCH-4 $ | A create is sent once, after the connect and its pending row committed, with its key; refused or unsent is `failed`, anything else unproven `unknown`; only a find by the key resolves `unknown`, and two matches leave it `unknown`. | Integrations, DB |
| SCH-5 $ | `showAs` and delete writes read first, write only to an event as the knotum API left it and stop when their effect is there; an event changed by hand is `kept`, never written; a gone event is no error; running a settle job twice writes nothing the second time. | DB |
| SCH-6 $ | Lesson-calendar writes reach only the confirmed calendar: a mailbox-row client is refused, every path names the calendar's id, an event id is one `GRAPH_ID` segment. | Integrations |
| SCH-7 $ | In `dry_run` no event is written and no offer stored; the create answers a `PlannedOffer` (student, family, subject, minutes, title, slots) and no request; a settle job changes no row and comes back. | Integrations, DB |
| SCH-8 $ | An offer's life: open, then accepted (one slot chosen) or withdrawn; a closed offer takes no other answer, also under concurrent requests; a pending slot blocks both. | DB |
| SCH-9 | Lesson marks (billing's "unconfirmed" included), the markers and the item table of "The schedule", first match wins. | Unit |
| SCH-10 | The schedule per Berlin day across both clock changes; a failing source leaves its items out and is named, never a 5xx; lessons and offers come without Graph. | DB |
| SCH-11 $ | Busy times carry start and end only; no Cal.com title, calendar name, external id or address reaches a model, an answer or a log; the lesson calendar's own busy times are left out, a double booking is never hidden by a partial cut. | Integrations, Unit |
| SCH-12 $ | The Cal.com client only reads and confirms its user before any other call, failing closed. | Integrations |
| SCH-13 | Free slots are Cal.com's starts for the duration; the duration comes from the request, else the student's latest lesson, else 60; the subject from the student's latest lesson; the suggestions are the earliest start per Berlin day, at most four. | Integrations, DB |
| SCH-14 $ | No log line, error, `repr`, `last_error` or payload holds what "Logs" excludes. | Each layer that logs |

OPS-4 covers the import boundaries of decision A; DP-9 the probe scripts.

Route and boundary tests follow the test-budget stack: a row per new route in `ROUTES` of
`tests/api/test_route_contract.py` (scope, error rows, no boilerplate), a `pytest.param` row per new boundary in
`test_each_layer_imports_nothing_of_app_but_what_its_boundary_allows` of `tests/test_architecture.py`, and the API
package in the parametrize list of
`test_the_endpoints_neither_catch_errors_nor_raise_http_exceptions_and_type_every_parameter_by_an_alias`; no
per-domain architecture, auth or error-contract file is created. Until that stack lands, the same rows go into the
per-domain files it replaces.

## Decided (formerly open questions)

None yet.

## Open questions

1. **Cal.com as an external service of the knotum API** (`AGENTS.md`: a new external service). Proposal: approve a
   read-only client - identity, connected calendars, busy times, slots - under ADR 0010 as it stands. Reason: the
   roadmap's deviation 7 asks for it, knotum Site already uses Cal.com, and no write goes there. The maintainer also
   judges whether the privacy policy's Cal.com section covers the knotum API's reads; this spec proposes no change,
   since no family data goes to Cal.com. _Blocking:_ CW-SP2, CW-12, CW-13.
2. **Its key.** Proposal: a key of its own for the same Cal.com user, `CALCOM__API_KEY`, only in the knotum API's
   production configuration; not knotum Site's `CAL_API_KEY`. Reason: either can be revoked without the other, and
   neither repository's agents or tooling ever hold the other's. Whether Cal.com issues a second key that reads
   busy times is CW-SP2's to show. _Blocking:_ CW-SP2, CW-12.
3. **Titles in the schedule** (data protection). Proposal: return the title of every lesson-calendar appointment
   that is no lesson - first meetings, phone calls, unassigned entries, all-day entries - and a first meeting's name
   part (`name`) live, to `scheduling:read` only, never stored, logged or cached; lessons show the CRM name; Cal.com busy times never carry a title. Reason:
   the lesson calendar holds lessons and first meetings only (decision N of `billing.md`), the maintainer reads
   them in Outlook today, and B1 shows a first meeting by name. _Blocking:_ CW-11.
4. **How an offer reaches the family** (families see it). Proposal: nothing in this arc - the maintainer writes to
   the family as today; the event carries no attendee, and the knotum API sends nothing. A copyable text or an
   e-mail would be family-visible text, its own approval. Reason: the roadmap "only automates what the maintainer
   does by hand today", and no mockup designs a message. _Not blocking._
5. **B1's dashed colours.** The mockup README calls dashed orange "waiting for an answer"; B1 draws dashed blue
   "Angeboten" for offers and dashed orange "Zu bestätigen" for past lessons nobody ticked. Proposal: blue is an
   open offer (its state "waiting for an answer"), orange is the mark `to_confirm`; knotum Site's README line is
   corrected. Reason: B1's data and A1's "Angeboten" pill agree on it. _Not blocking:_ the API names states, not
   colours.
6. **The Exchange grant** (ADR 0010 point 9) - asked once in `billing.md`'s M27. _Blocking:_ the maintainer's run
   of CW-SP1 (its step 1 grants this) and setting `GRAPH__MODE=live` with offers - not the code of any slice.
7. **Retention of closed offers** (data protection). Proposal: delete an offer with its slots and events 90 Berlin
   days after it closed, like billing's PD13. Reason: after that the lesson or nothing remains, and an offer names a
   student and a family. _Not blocking;_ P1-4 waits.
8. **The lengths Cal.com offers.** Lessons run 15, 30, 45, 60 and 120 minutes (SP-CAL); knotum Site's online event
   type offers 45, 60 and 90, so a 15-, 30- or 120-minute student gets no free slots in B1 or B4
   (`slot_duration_not_offered`). Proposal: `CALCOM__EVENT_TYPE_SLUG` names a hidden event type for the admin only,
   offering every lesson length with the public type's working hours and buffers; the public booking page stays as
   it is. Reason: changing the public event type would change what families can book (`AGENTS.md`: anything families
   see), a hidden type changes nothing they see, and CW-SP2 shows which lengths a type accepts. _Not blocking_ the
   code; until it is answered, free slots work only for the lengths the configured type offers.
9. **Open offers block the booking page.** Cal.com counts a tentative appointment as busy (the maintainer's test),
   so every open offer's slots are closed to families booking a first meeting on knotum Site until the offer is
   accepted or withdrawn, with no expiry (non-goal). Proposal: accept it - it is what the maintainer's hand-made
   tentative appointments do today, the roadmap describes it, and B1's card shows each offer's age ("vor 2 Tagen")
   so a stale one is seen. Reason: what families can book is family-visible (`AGENTS.md`), and the knotum API now
   creates these blocks itself. _Blocking:_ setting `GRAPH__MODE=live` with offers - not the code of any slice
   (in `dry_run` no event is written).

## Timeline / phasing

| Slice | Needs | Note |
|---|---|---|
| **CW-1**, **CW-2** | the test-budget stack (it creates `docs/testing.md`) | Billing code, one stack. |
| **CW-3**, **CW-4** | - | One stack, beside CW-1. Decision H is fixed in the spec, so CW-4 does not wait for CW-SP1's run; a run that amends H changes CW-4, CW-7 and CW-8 before `GRAPH__MODE=live`. |
| **CW-SP1** | the script: - ; the run: open question 6 | The maintainer runs it before `GRAPH__MODE=live` with offers. |
| **CW-5**, **CW-6** | CW-5: - ; CW-6: CW-5 and SF2-4 of `billing.md` | One stack with CW-7 to CW-9. |
| **CW-7**, **CW-8**, **CW-9** | CW-7: CW-2, CW-3, CW-6; CW-8: CW-4, CW-7; CW-9: CW-8 | |
| **CW-10** | CW-2 | Beside the stack. |
| **CW-11** | CW-6, CW-10, SF2-4 and SF5-3 of `billing.md`, open question 3 | |
| **CW-11b** | CW-11, SFP-1a of `billing.md` | SFP-1a runs stacked beside SF6 (`billing.md`, deviation 9). |
| **CW-SP2**, **CW-12**, **CW-13** | open questions 1 and 2; each the one before; CW-13 also CW-11 | Open question 8 changes no code. |
| **CW-14** | all | |

- **Going live:** the release carries CW-1 to CW-9 with `GRAPH__MODE=dry_run`; once open questions 6 and 9 are
  answered, the maintainer runs CW-SP1, decisions G, H and I stand or are amended (with their slices) first, the maintainer
  reads a `PlannedOffer`, then sets `live`. The mode is shared: `live` also sends the categories arc's writes and
  billing's `Abgesagt` job (decision AD of `billing.md`).
- **Scopes for the admin app:** no scheduling route is reachable from knotum Site's admin until its client's
  delegated grant gains `scheduling:read` and `scheduling:write` - a maintainer step
  (`just bootstrap-client` with the admin client's id and the widened delegated scopes) after the release that carries CW-5, before the Site builds
  the offer card.
- **Revisions:** the next free number in merge order, after goal 1's billing revisions; a rebased slice moves its
  `down_revision` (`tests/test_migrations.py` wants one head).
- **Shared files:** `openapi.json` is regenerated, never merged by hand. `app/integrations/graph/client.py` and
  `models.py` (with `calendar-series.md`), `tests/integrations/graph/fake_graph.py`, `app/core/config.py`,
  `.env.example`, `scopes.py`, `roles.py`, `app/workers/jobs.py` (`HANDLERS`) and `app/services/crm/parties.py`
  (`EXTERNAL_LINKS`) are touched by several slices; the later one rebases.
- **knotum Site** builds the offer card after the release that carries CW-9, the week after the one that carries
  CW-11, the free-slot chips after the one that carries CW-13.

## Rules for implementing agents

- Never call Microsoft Graph or Cal.com: tests use `httpx.MockTransport`; the probes are the maintainer's.
- A slice that needs a point **pending approval** does not start.
- A requirement that seems to need another error class, scope, job kind, table, setting or runtime dependency: stop
  and report.
- CW-1 and CW-2 change billing's code: they run in Claude Code only, under `billing.md`'s rules; a contradiction
  between this spec and `billing.md` in the import stops the slice.
- Never write a title, a name, an event id or a key into a log, an error or a payload; never store a title.
- Never write to an appointment the knotum API did not create, or one the maintainer changed (decision Y).
- Review level: `deep` for CW-1 to CW-9, CW-11, CW-11b, CW-12, CW-13 and both probe scripts; `evidence` for CW-10 and
  CW-14.
