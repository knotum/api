# Spec: Calendar categories (events get their category by medium, driven by Graph notifications)

> Status: In progress - P0-1 to P0-12 implemented and live since 2026-12-24; the maintainer's test rounds of December
> 2026 confirmed decisions P, S and W as far as they reached; parts of SP-1 to SP-3 are open, decision T's check on the
> tutoring mailbox among them | Arc `calendar`
> Tests moved on 2026-12-05 ([`test-budget.md`](test-budget.md), B2): the architecture tests of every domain live in
> `tests/test_architecture.py`, one table row per boundary; the slices below name the files they had then.
> Tests moved on 2026-12-07 ([`test-budget.md`](test-budget.md), B6): the status, scope and error tests of every route
> live in `tests/api/test_route_contract.py`, one row per route, and the token grants in
> `tests/api/test_auth_token_grants.py`; the slices below name the files they had then.
> **Amended 2026-12-16:** billing sets `Abgesagt` on the appointment of a lesson whose late cancellation or no-show the
> maintainer records - a single event or an occurrence of a series - through its own job on the lesson calendar
> ([`billing.md`](billing.md), decision AD, SF2-7). Goal 3, the non-goals "Setting `Abgesagt`" and "Touching an
> occurrence or an exception of a series", and CAL-1 and CAL-2 hold for this arc's tagging, not for billing's job;
> decision N leaves an event with a category alone, so the write's echo changes nothing.
> **Amended 2026-12-26:** the maintainer's test rounds of 2026-12-23 and 2026-12-24 stand in "Verified behavior", with
> what they did not show. For the stage with the test mailbox the maintainer let them stand for SP-2 and SP-3 on
> 2026-12-24. The sentence in "Rules" on what the default rules change for billing is corrected; no decision changed.
> How to work in the calendar is in [`lesson-calendar.md`](../lesson-calendar.md).
> **Amended 2026-12-27:** the maintainer closed open question 4 with a working rule, without code.
> Builds on the [project sketch](../PROJECT.md),
> [ADR 0011](../decisions/0011-integration-jobs-and-graph-notifications.md),
> [ADR 0010](../decisions/0010-outbound-integrations.md), [`api-conventions.md`](api-conventions.md) and the calendar
> client of [`billing.md`](billing.md) (SF4-1).
> Written to be executed by coding agents: every requirement names its symbols, files and checkable criteria.

## Problem statement

The lesson calendar is the default Outlook calendar of a lesson mailbox. Its events carry a category by medium -
`Discord`, `Teams`, `Telefon` - and `Abgesagt` for a late cancellation. The maintainer sets all four by hand. Most
events come from a booking tool, some are made by hand; both follow the title convention `<subject> mit <name>`.

Three of the four categories follow from the event itself, so setting them is work a rule can do. The knotum API already
reads this calendar through Microsoft Graph for billing, but only when a person asks, with read access to one
mailbox, and [ADR 0010](../decisions/0010-outbound-integrations.md) allows neither background work nor a webhook.
[ADR 0011](../decisions/0011-integration-jobs-and-graph-notifications.md) changes that; this spec builds on it.

## Goals

1. **A new or changed event gets its category within about a minute,** without a person, a cron job or a calendar
   poll: Microsoft Graph tells the knotum API that an event changed.
2. **A category set by anyone is never changed** - not at once and not after a later change of the event.
3. **`Abgesagt` stays the maintainer's.** No rule sets it, and marking one occurrence of a series keeps working.
4. **Any number of lesson mailboxes,** added and switched off without a deploy.
5. **Nothing is lost on a restart** of the API or the worker, and a job that fails for good is reported.
6. **Moving many events at once is ordinary load:** a burst of notifications costs one job and one read per event.
7. **The queue can carry later kinds** by adding a kind and its handler; each brings its own decision on its writes
   (ADR 0011, point 4).

## Non-goals

- **Setting `Abgesagt`,** or reading a cancellation out of an event.
- **Touching an occurrence or an exception of a series.** Only a single event and a series master are written.
- **Changing or removing a category,** one in the mailbox's category list included.
- **Notifications with resource data,** and with them a decryption certificate.
- **A second Entra app,** or any Entra application permission (ADR 0010, point 9).
- **A user interface.** The portal may call the mailbox routes later; that is knotum Site's work.
- **Changing the billing import.** It keeps reading `GRAPH__MAILBOX` and `GRAPH__CALENDAR_NAME`.
- **A generic scheduler:** no recurring schedules, no priorities, no route into the queue. A handler may store its
  successor with a due time; nothing else repeats.

## Decided defaults

| Topic | Decision | Rationale |
|---|---|---|
| **A - Trigger** | Graph change notifications (`created`, `updated`) on `users/{mailbox}/events`, without resource data. A notification only names an event; the job reads it. | The maintainer's requirement; ADR 0011, point 2. |
| **B - Queue** | `system.job` in Postgres, claimed with `FOR UPDATE SKIP LOCKED`; status `pending`, `running`, `succeeded`, `failed`. A claim commits `running`, the attempt and a lease of `JOB_LEASE` (10 min). A `running` job whose lease passed is claimed again - or, with no attempt left, finished as `failed` by that claim. `succeed` and `fail` match the job's id and the claimed `attempts`. | Survives restarts without a broker. Counting the attempt at the claim bounds a job that kills its worker; the match keeps a stale holder from overwriting a newer claim. The lease lies above `READ_DEADLINE_SECONDS`. |
| **C - One pending job per thing** | A job may carry a `dedupe_key`; among `pending` jobs a kind and a key are unique, and `enqueue` is one `INSERT ... ON CONFLICT`. A call that asks for an earlier time pulls a pending job that has not been attempted forward to it; one that waits out a backoff keeps its time. A job that fails while a pending job of its kind and key exists is deleted instead of returned to `pending`; that twin takes the greater `attempts`, `max_attempts` and `available_at`. | Graph sends several notifications for one change, and many when events are moved around. A retry must not collide with the job that already replaces it. |
| **D - Debounce** | A `calendar.tag_event` job is due `TAG_DELAY` (10 s) after the last notification for its event, at most `TAG_MAX_DELAY` (60 s) after the first: the conflict moves `available_at`. | A burst for one event folds into one job that reads the event once it is quiet - a booking tool may create an event and add its meeting a moment later. |
| **E - Retry** | A failed attempt makes the job due again after `RETRY_BASE` (1 min) doubled per attempt, at most `RETRY_CAP` (1 h); a `Retry-After` longer than that wins, up to the cap. After `DEFAULT_MAX_ATTEMPTS` (8) the job is `failed`. | About two hours in total: the time Exchange may take to apply a new grant. |
| **F - Worker** | A second worker process, `python -m app.workers.jobs`, the compose service `jobs`. It works one job at a time: after a job it looks for the next due one at once, while idle every `POLL_INTERVAL` (5 s). It beats for `/health` as `WorkerName.JOBS` from its own task, whatever job runs; only a failing claim, `succeed`, `fail` or `defer` degrades the beat - a failing handler never does - and a loop that makes no progress for longer than a handler may run ends the process. | One job at a time stays far below Outlook's four concurrent requests per mailbox. `/health` gates the deploy and the API container: a calendar that cannot be reached must not take the API down. |
| **G - Unknown kind** | A job whose kind has no handler is not an attempt: it is made due again after `RETRY_CAP` and logged. | During a deploy the old worker can meet a kind the new API stored; wave 1 stores kinds whose handlers come with wave 2. |
| **H - Housekeeping** | The housekeeping worker deletes `succeeded` jobs 30 days and `failed` jobs 90 days after `finished_at`, as one more pass of `PASSES`. | The existing place for expiring rows; a failed job stays longer as evidence. |
| **I - Failure report** | When a job becomes `failed`, the worker posts its kind, id, attempts and error label - the error class and, where there is one, the HTTP status, as `last_error` holds it - to `ALERTS__DISCORD_WEBHOOK_URL`. Without the setting it only logs. The post has no dry run and is never repeated. | ADR 0011, point 7. A failing alert must not fail or loop the job. The `failed` job is the report's trace, and the URL's token its identity: the post keeps no pending row and has no identity read. |
| **J - Mailboxes are data** | `calendar.mailbox` holds an address, `active`, an optional rule override and the mailbox's subscription and delta state. Routes under `/api/v1/calendar/mailboxes` write it and store the job that brings Graph in line. Only a mailbox that exists for lessons is added; an address is ASCII, so comparing it lower-cased is comparing it casefolded. | Adding a mailbox needs no deploy and no restart. A person's own mailbox holds what the knotum API has no business reading. |
| **K - Scope** | A new scope `calendar:manage`, in the admin role, not in `VOUCHED_SCOPES`. Like the other `:manage` scopes it can be granted to a machine client in `application` mode. | Who may add a mailbox decides whose calendar the knotum API writes. |
| **L - `clientState`** | A random value per subscription (`secrets.token_urlsafe(48)`). The mailbox stores its SHA-256 digest before the subscription is created; a notification's value is digested and compared with `hmac.compare_digest`. | Graph returns it in every notification and never in a listing. A copy of the database must not be able to forge a notification. |
| **M - Rules are configuration** | `CALENDAR__CATEGORIES` and `CALENDAR__RULES` (JSON) hold the categories with their colours and the ordered rules, each a title pattern with the conditions `teams`, `phone` and `location`; a mailbox's `rules` replace the global rules for it. The defaults are the maintainer's rules, in the settings class. A `title` is a wildcard pattern matched against the whole stripped title, ignoring case - `*` is any run of characters, every other character is literal - with 1 to 200 characters, at most 8 `*` and not blank. A `location` is such a pattern for the whole stripped location within the same bounds, except that it may be empty: `""` matches only an event without a location. | Patterns and categories change without a code change; the app still works unconfigured. A regular expression can backtrack for seconds on a short title and hold the jobs worker's loop, so its beat goes stale and `/health` fails; a wildcard pattern is matched without backtracking. |
| **N - What stays code** | An event with any category is left alone; only `singleInstance` and `seriesMaster` are written; a rule may not name a category marked `manual`. | These are the promises of goals 2 and 3, not preferences. |
| **O - Teams** | An event is a Teams meeting when `isOnlineMeeting` is true or `onlineMeetingProvider` is `teamsForBusiness`. | The maintainer's rule; SP-CAL found both set on every Teams lesson. |
| **P - Series** | The category goes on the series master. Before and after that write the job reads the master with `$expand=exceptionOccurrences`; a category that changed on an exception, or an exception that vanished, is reported through the failure report as `ExceptionCategoryChanged`, and a read after the write that fails as `ExceptionCategoryUnchecked`; the job succeeds either way, and nothing is written back. | Whether a master update keeps an exception's category is not documented (SP-2). _Confirmed by the test rounds: an exception with a category of its own kept it; one without, changed before the series got its category, took the series' category over, and that raised `ExceptionCategoryChanged` although nothing was lost. The maintainer decided on 2026-12-26 that the alert stays as it is ([Verified behavior](#series-and-their-exceptions))._ |
| **Q - Delta** | `GET /users/{mailbox}/calendarView/delta` from 7 days back to 365 days ahead. The `@odata.deltaLink` is stored; a round that began more than `SYNC_WINDOW_MAX_AGE` (30 days) ago - its stored window start lies more than 37 days back -, a `410` or `syncStateNotFound`, a `400` on a continued round, or a stored link the client refuses starts a new round, at most one in a run. An item marked `@removed` is skipped. | The window is fixed in the token. A new round also is the backfill: no extra code for it, none against it. |
| **R - Delta content** | The delta returns whole events; `$select` is not supported. The client reads the fields of `get_event` from each item and drops the rest in memory: nothing else is logged, recorded or stored. | Data protection: the knotum API needs no body, attendee or organizer. |
| **S - Subscription** | One per active mailbox, for `SUBSCRIPTION_LIFETIME` (6 days), renewed by a job due `RENEW_AHEAD` (3 days) before the expiry Graph answered; an expiry nearer than that is renewed once half of what is left has passed. `ensure` lists the app's subscriptions and deletes every one on the mailbox's resource whose `notificationUrl` is exactly this deployment's and that the mailbox does not name; one with another URL is logged as a warning and left. A subscription the mailbox names under another URL - the base URL changed - is replaced. Whenever `ensure` creates a subscription, it stores `calendar.sync`. | Graph's maximum is 10,080 minutes, and lifecycle notifications do not replace renewing. Another deployment of the same app keeps its subscription. What changed while no subscription existed is found by the sync. _Confirmed by the test rounds: two subscriptions with different URLs exist side by side, and a listing, percent-decoded by the probe, spells the resource as the code compares it. Not shown yet: the six days and the scheduled renewal._ |
| **T - Default calendar** | The lesson calendar is the mailbox's default calendar (the maintainer, 2026-11-28; SP-3 confirms it). Every client for a mailbox row first confirms that the default calendar's owner is the mailbox's address. | v1.0 documents the subscription and the delta only for the mailbox. The check is ADR 0010's identity check for a mailbox that is data. _The owner check passed for both mailboxes in production (2026-12-24); for the tutoring mailbox that is inferred from its nine writes, which need it. That the lesson calendar is the tutoring mailbox's default calendar still waits for `sp3` there._ |
| **U - Category list** | `ensure` creates each configured category the mailbox's list lacks (compared casefolded), with its colour, and changes no existing one. | A new mailbox needs no setup by hand. |
| **V - Dry run** | With `GRAPH__MODE=dry_run` reads go out and writes are planned: no subscription is created, a `calendar.tag_event` job logs the category it would set, and `calendar.sync` stores no delta state. The preview is those log lines, counted by category. | A preview of the first round before it writes; a wrong category is never corrected by a later run (goal 2). The first `live` round must find everything again. |
| **W - If subscriptions are refused** | If SP-1 shows that Graph refuses a subscription under the Exchange grants, this spec is amended: a due job reads the delta instead. | ADR 0011, point 6. _Not needed: Graph creates the subscription (test rounds, 2026-12-24)._ |
| **X - Routes for Graph** | `POST /graph/notifications` and `POST /graph/lifecycle`, outside `/api/v1`, without a token, not in `openapi.json`. A body above 1 MiB or with more than 1000 notifications is refused before the database is touched: a `413` for the body, a `422` for the batch. Graph retries such a refusal for up to 4 hours and then drops its notifications. | Graph cannot present a knotum API token, and no generated client calls them. Anyone can call them. |

## Verified behavior

"Docs" means Microsoft Learn, read on 2026-11-28. "Open" is settled by a probe (SP-1 to SP-3), the scheduled renewal by
a look at the subscription after it. "Dry run" is the maintainer's local run of the jobs worker on 2026-12-04:
`GRAPH__MODE=dry_run`, no `GRAPH__NOTIFICATION_BASE_URL`, one lesson mailbox with the default rules, two delta rounds of
628 items and 25 candidates each, no failed request. Per round it planned 10 category writes and sent none. It planned
no category for a series master, so it sent no `$expand=exceptionOccurrences`, and it exercised no subscription and no
notification. It replaces no probe.

"Rounds" are the maintainer's test rounds of 2026-12-23 and 2026-12-24: invented appointments in a test mailbox, then
production on `v0.7.0` with `GRAPH__MODE=live`, first with the test mailbox and from the evening of 2026-12-24 with the
tutoring mailbox. These answers come from the maintainer's test rounds, and no records were kept. "Seen" was observed
in a round, "reported" is what the maintainer reported, "code" is read in the code, "inferred" is a conclusion and no
observation.

| Question | Result |
|---|---|
| How long does an event subscription live? | Docs ([subscription](https://learn.microsoft.com/en-us/graph/api/resources/subscription?view=graph-rest-1.0)): at most 10,080 minutes without resource data. A renewal after it expired answers `404`: create a new one ([update](https://learn.microsoft.com/en-us/graph/api/subscription-update?view=graph-rest-1.0)). |
| Do lifecycle notifications replace renewing? | Docs ([lifecycle events](https://learn.microsoft.com/en-us/graph/change-notifications-lifecycle-events)): no - "Authorization challenges don't replace the need to renew a subscription before it expires." All three events are sent for Outlook events. `lifecycleNotificationUrl` can only be set when the subscription is created. |
| What does Graph expect from the endpoint? | Docs ([webhooks](https://learn.microsoft.com/en-us/graph/change-notifications-delivery-webhooks)): the validation request is a `POST` with `validationToken` in the query, answered within 10 seconds with `200`, `text/plain` and the decoded token. A notification wants a `2xx` within 3 seconds; any other answer, or none within 3 seconds, is retried for up to 4 hours. An endpoint where more than 10 % of the answers take longer than 3 seconds is delayed; above 15 % past 10 seconds its notifications are dropped. |
| What does a notification carry? | Docs ([changeNotification](https://learn.microsoft.com/en-us/graph/api/resources/changenotification?view=graph-rest-1.0)): `subscriptionId`, `clientState`, `changeType` or `lifecycleEvent`, and `resourceData.id`; several notifications of several subscriptions may share one request. `clientState` is at most 128 characters. |
| May one resource have two subscriptions? | Docs ([create](https://learn.microsoft.com/en-us/graph/api/subscription-post-subscriptions?view=graph-rest-1.0)): "Duplicate subscriptions aren't allowed", a `409`. Rounds (reported, `sp1` on the test mailbox, 2026-12-24): with another `notificationUrl` the second create answered `201` too, with an id of its own. The listing showed both with the resource `users/{mailbox}/events`, the spelling `_on_resource` in `subscriptions.py` compares with; the probe decodes percent-encoding before it prints (`spell_resource`), so an address the listing encodes would have looked the same, and `_on_resource` would not match it. It showed the change types `created,updated` and no `clientState` (decision L). |
| Which permission does a subscription need? | Docs (create): a read permission on the resource (`Calendars.Read`); "subscriptions don't support write access permissions when only read access permissions are needed". |
| Does an Exchange "RBAC for Applications" grant alone authorise a subscription? | Rounds (2026-12-24): yes. Under the grants the app holds - Exchange grants only, by the maintainer's statement - `sp1` created its subscriptions on the test mailbox (`201`) and deleted them again (reported). In production the app created its own for both mailboxes. Test mailbox (reported, from the log lines): sign-in `200`, `POST /subscriptions` `201`, `calendar_mailbox_ensured` with `subscription=created`, no category created, no foreign and no orphaned subscription. Tutoring mailbox (inferred): the status query showed its subscription's expiry; the log lines of its creation were not kept. **Open (SP-1):** the refusal for a mailbox outside the group - `--outside` did not run. |
| Do real notifications arrive? | Rounds (2026-12-24): yes, for both mailboxes. Test mailbox (reported, from the log lines): three `calendar.tag_event` jobs ran with no sync before them; two were the echo of the app's own write and ended without a write. Tutoring mailbox (inferred): an appointment added after the first live round carried `Discord` soon after; the log excerpt of that round held its nine writes only. |
| Is a subscription renewed? | Rounds (reported, 2026-12-24): at a worker's start, yes. Two seconds after a deploy Graph refused the renewal of the test mailbox's subscription (`400`); the second attempt a minute later succeeded (`subscription=renewed`, `attempts=2`). The first create that morning took two attempts as well. Assumed, not shown: Graph validates the endpoint on a renewal too, and the API was not reachable from outside yet. No alert came, since a job is reported only after its eighth attempt (decision E). Code: `ensure_mailbox` renews only a subscription listed with exactly this deployment's URL (`_this_deployment`), so that listing returned the URL unchanged. **Open:** the six-day lifetime and the scheduled renewal, due around 2026-12-27 before the expiry on 2026-12-30. |
| Which roles does the rest need? | Docs ([application RBAC](https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac)): `Application Calendars.ReadWrite` to update an event, `Application MailboxSettings.ReadWrite` for the category list. A scope by `MemberOfGroup` counts direct members of a mail-enabled security group only. A change takes 30 minutes to 2 hours to apply. |
| Does a category on the master overwrite the category of an exception? | Not documented. Rounds (seen): no. An exception without a category of its own shows the series' category afterwards ([below](#series-and-their-exceptions)). |
| Does an event update honour `If-Match`? | **Open (SP-2):** not run; nothing waits for it. If it does, `set_categories` sends the event's `@odata.etag`, and a `412` is a retry that reads first. |
| What does `calendarView/delta` return? | Docs ([event: delta](https://learn.microsoft.com/en-us/graph/api/event-delta?view=graph-rest-1.0)): single instances, occurrences and exceptions with all their properties, and removed items as `@removed`; `$select` is not supported; the tokens encode the window. An expired token is a 40x such as `syncStateNotFound`, or a `410` ([delta query](https://learn.microsoft.com/en-us/graph/delta-query-overview)). |
| Is the lesson calendar the default calendar? | The maintainer: yes, always. **Open (SP-3)** as a check: `sp3` did not run on the tutoring mailbox. It is a step before the lesson calendar is named ([README](../../README.md#naming-the-lesson-calendar)). |
| Which colours do the existing categories have? | Rounds (reported, 2026-12-24): in the test mailbox the four categories were created with the right colours; in production none had to be created in either mailbox, for the tutoring mailbox by the `dry_run` preview just before the live round. **Open (SP-3):** the colours of the categories the tutoring mailbox had already. The defaults follow the maintainer's description. Dry run: the category list answers under the grants the app holds today and has all four names - `calendar.ensure_mailbox` planned no category; it shows no colour. |
| Where does a meeting link in an event's location arrive? | Dry run: in the location's display name, which `get_event` reads - `Discord` was planned for single instances, and of the default rules only the one on `*discord.gg/*` gives it. |
| Which characters does an event id hold? | Dry run: every id a round would have sent fits `GRAPH_ID` (`unusable_ids=0`, 25 candidates). SP-2 prints the same for the ids it sees. |
| What do many notifications cost? | Docs ([throttling](https://learn.microsoft.com/en-us/graph/throttling-limits)): 10,000 requests per 10 minutes and four concurrent requests per app and mailbox. |

### Series and their exceptions

What the rounds showed for SP-2, on the test mailbox:

- **An exception keeps a category of its own** when its series gets one (seen, two cases). In the first the app had
  written `Abgesagt` on one occurrence, then the series got `Discord`; the occurrence still showed only `Abgesagt`. In
  the second `Abgesagt` was set in a calendar client on one occurrence of a series without a category, then the series
  got its first `Discord`; the mark stayed, and no alert came.
- **An exception without a category of its own shows the series' category afterwards** (seen, two occurrences of one
  series, read through Graph), although nothing was written to it. Both were changed occurrences already when the series
  got its category.
- **That takeover raises the alert** (seen): the warning `calendar_exception_category_changed` and the report
  `ExceptionCategoryChanged`, although no category was lost. The log names neither the occurrence nor a count. Code
  (`_tag_master` in `tagging.py`): the job compares each exception's categories before and after its write to the
  series; a category taken over, one lost and an exception that vanished give the same label. `dry_run` does not
  announce it, since the comparison runs only after a real write. Inferred from the code and this one observation: in
  `live` the alert comes for every write to a series that has an exception without a category of its own - as long as
  Graph always shows the series' category on such an exception, as it did here. The maintainer decided on 2026-12-26 to
  leave the alert as decision P words it.
- **A mark set in a calendar client on "this occurrence only"** reached Graph on that occurrence alone, as an exception
  (seen, two series). In the series that was tagged already the occurrence showed `Abgesagt` and `Discord`.
- **In Outlook, marking one occurrence put `Abgesagt` on the whole series** (reported; which client and which clicks was
  not noted).
- **After `Abgesagt` was removed from a series in Outlook,** two changed occurrences that had shown it showed it no
  longer, and both had themselves been modified between the two calendar extracts (seen). The maintainer opened "only
  the one" of them (reported). Not certain is which one, and so whether Outlook wrote an occurrence that was not opened
  by itself; not shown is whether the two carried a mark of their own or only showed the series'.

Not covered: `If-Match`; a mark set in Outlook that stays on one occurrence; a marked occurrence that is also moved; an
occurrence moved or otherwise changed after its series was tagged, without a category being set on it; the takeover with
`Telefon`, and whether a `Telefon` removed from one occurrence of a phone series stays away; anything later than about
three minutes after the write; a series whose category is removed and set again by the app.

### Mail to invited guests

The rounds found no mail caused by the app's own category writes (reported). An Exchange message trace asked for
everything the test mailbox sent from 2026-12-23 22:00 to 2026-12-24 12:00. It was run once, at most 28 minutes after
the app's last write of the local rounds (10:29), and its last entry is from 10:21. It held eight deliveries at five
points in time. Up to then the app had written to an appointment 16 times, and no mail stands at any of those times.
That covers a category on a single appointment and on a series, and `Abgesagt` on a single appointment and on one
occurrence of a series, with a guest inside the tenant and one outside.

For the first live round on the tutoring mailbox - nine writes: six single appointments `Discord`, three `Teams` - the
trace showed no mail either, also when it was repeated a good 30 minutes after the writes; whether those appointments
had guests was not noted.
Code: the write sends the category list only (`set_categories` and `set_lesson_event_categories` in `client.py`), and
the client drops the attendees a delta item brings (`DeltaEvent`).

**A mark set by hand may send one** (reported, one case). One of the eight deliveries was an update to the
guest, 17 seconds after the invitation to the series, for exactly the occurrence that was marked `Abgesagt` by hand in a
calendar client in the same minutes; which came first was not noted. No worker of the app ran in those minutes, so the
app did not cause it. The probable cause is the mark set by hand; that is not proven. Not ruled out: the guest was added
only after the mark, so that the mail belongs to the invitation, or the client sent only the category and Exchange
mailed for another reason.

Both traces list only what the mailbox itself sent: a mail from another organizer or from a booking tool would not show
there. For the booking tool that is CW-SP3 of [`calendar-week.md`](calendar-week.md).

Not covered: the last minutes before the trace of the test mailbox, and production's two writes to that mailbox later
the same morning (two single appointments got `Discord` shortly before 12:00); guests who accepted or declined, a series
with several changed occurrences, appointments organised by someone else or created by a booking tool, and `Telefon` on
an appointment with guests.

## Rules

A rule has a `title` (a wildcard pattern that must match the whole title, stripped and ignoring case: `*` stands for
any run of characters, also none, and every other character is literal), the optional conditions `teams`, `phone`
and `location`, and a `category`. The first rule that matches decides; no match leaves the event alone. An omitted
condition does not constrain. `teams` asks whether the event is a Teams meeting (decision O). `phone` asks whether
the event's location is a phone number, by billing's definition (`is_phone_number` in `calendar_rules.py`):
stripped, an optional leading `+`, then only digits, spaces and `/ ( ) -`, with 5 to 15 digits. `location` is a
pattern like `title`, matched against the whole location (`location.displayName`), stripped and ignoring case; `""`
matches only an empty location. Its bounds are the title's, except that it may be empty.

```json
{
  "categories": [
    {"name": "Discord", "color": "preset4"},
    {"name": "Teams", "color": "preset8"},
    {"name": "Telefon", "color": "preset7"},
    {"name": "Abgesagt", "color": "preset12", "manual": true}
  ],
  "rules": [
    {"title": "* mit *", "teams": true, "category": "Teams"},
    {"title": "* mit *", "phone": true, "category": "Telefon"},
    {"title": "* mit *", "location": "*discord.gg/*", "category": "Discord"}
  ]
}
```

What a `calendar.tag_event` job does, in this order:

| The event | Result |
|---|---|
| Is gone (`404`) | Nothing. |
| Is an `occurrence` or an `exception` | Nothing. |
| Has at least one category | Nothing. |
| Matches no rule | Nothing. |
| Matches a rule | Its category is set, as the event's only one. |

- **The default rules read the medium, not the subject.** Each needs a title of the convention (`* mit *`); then:

  | An event titled `<subject> mit <name>` | Result |
  |---|---|
  | A Teams meeting | `Teams` |
  | A phone number as location | `Telefon` |
  | A Teams meeting with a phone number as location | `Teams` |
  | A location that contains `discord.gg/` | `Discord` |
  | An empty location | No category |
  | Any other location | No category |

  A first meeting (`Kennenlernen mit <name>`) gets what a lesson gets. An event that shows none of the three media
  keeps no category: the maintainer sets one by hand or none. The order is the configuration's; a test pins the
  default.
- **A phone number as location** makes such a title `Telefon`, unless it is a Teams meeting. The definition is
  written a second time in the pure `rules.py` - the calendar domain imports no other - and a test ties the two
  together.
- **Billing reads the same categories.** The import of [`billing.md`](billing.md) treats `Telefon` - and a phone
  number as location - as "no lesson" before it looks at the title (`propose` in `calendar_rules.py`); it reads
  neither `Teams` nor `Discord`. The default rules set `Telefon` only where the location is a phone number, so for a
  single event they change nothing billing records while the location stays one. When the location later becomes a
  link, the category stays (decision N) and no lesson appears (seen in the test rounds). The lesson comes once a person
  removes the category; that follows from `propose` ([how](../lesson-calendar.md#a-phone-lesson-that-moves-online)).
  For a series see open question 4. A Teams meeting with a phone number as location gets `Teams` here and stays "no
  lesson" in billing, which reads the location as a phone call whatever the category - as it did before these rules. A
  rule that set `Telefon` on a lesson would take that lesson out of billing: the comment on `CALENDAR__RULES` in
  `.env.example` says so.
- **The job's own write comes back** as an `updated` notification. Its job reads an event with a category and
  stops.

## Design

```
POST /graph/notifications --> calendar.tag_event(mailbox, event) --> read event, apply rules, set category
POST /graph/lifecycle     --> calendar.renew_subscription | calendar.ensure_mailbox | calendar.sync
worker start, mailbox routes --> calendar.ensure_mailbox --> subscription, renewal job, sync, categories
calendar.sync             --> read the delta, store one calendar.tag_event per candidate, keep the deltaLink
```

| Kind | `dedupe_key` | Stored by | Does |
|---|---|---|---|
| `calendar.tag_event` | mailbox id and event id | the notification route, `calendar.sync` | The table in "Rules". |
| `calendar.ensure_mailbox` | mailbox id | the worker at its start for every mailbox, the mailbox routes, `subscriptionRemoved`, a renewal answered `404` or finding no subscription, a run of these two kinds that finds its row changed | Active: subscription created or renewed (only with `GRAPH__NOTIFICATION_BASE_URL`), the renewal job, and `calendar.sync` if it created the subscription, none ran yet or the window is old; then the category list. Inactive: subscription deleted, its state and the delta state cleared. |
| `calendar.renew_subscription` | mailbox id | `calendar.ensure_mailbox` and `calendar.renew_subscription` (due later), `reauthorizationRequired` | Renews the subscription and stores the next renewal job; a `404`, or a row that names no subscription, stores `calendar.ensure_mailbox` instead. Sends nothing while `subscription_expires_at` lies more than `SUBSCRIPTION_LIFETIME` minus one hour ahead, and only stores the next renewal. |
| `calendar.sync` | mailbox id | `calendar.ensure_mailbox`, `missed`, `subscriptionRemoved`, `POST .../sync` | Reads the delta. A single instance or series master the item does not rule out (categories known and not empty, or every rule input known and no rule matching), and the master of every occurrence and exception that names one, become `calendar.tag_event` jobs, debounced as a notification's. |

**Layers.** `app/services/jobs/` knows no domain: it imports only `app.core`, and a kind is a string to it.
`app/services/calendar/` imports `app.core`, `app.integrations` and `app/services/jobs/`, no other domain; its kinds
are constants of `app/services/calendar/jobs.py`. `app/workers/jobs.py` holds `HANDLERS`, the map from a kind to
its handler, as `PASSES` does in `housekeeping.py`.

**Tables.**

| Table | Columns |
|---|---|
| `system.job` | `id`, `kind`, `payload` (JSONB), `status`, `attempts`, `max_attempts`, `available_at`, `locked_until`, `dedupe_key`, `last_error`, `finished_at`, `created_at`, `updated_at` |
| `calendar.mailbox` | `id`, `address` (unique, casefolded), `active`, `rules` (JSONB), `client_state_digest`, `subscription_id` (unique), `subscription_expires_at`, `delta_link`, `delta_window_start`, `synced_at`, `created_at`, `updated_at` |

**Routes.**

| Route | Guard | Answers |
|---|---|---|
| `POST /graph/notifications`, `POST /graph/lifecycle` | `clientState` | `200` with the token for a validation request; `202` once the jobs are stored |
| `GET /api/v1/calendar/mailboxes` | `calendar:manage` | `Page[Mailbox]` |
| `POST /api/v1/calendar/mailboxes` | `calendar:manage` | `201`; `mailbox_already_exists` (`409`) |
| `PATCH /api/v1/calendar/mailboxes/{mailbox_id}` | `calendar:manage` | `active` and `rules`; `mailbox_not_found` (`404`) |
| `POST /api/v1/calendar/mailboxes/{mailbox_id}/sync` | `calendar:manage` | `202`; `mailbox_not_found` (`404`) |

The error catalog of the arc is closed at `mailbox_not_found` and `mailbox_already_exists`. A `Mailbox` shows `id`,
`address`, `active`, `rules`, `subscription_expires_at`, `synced_at`, `created_at` and `updated_at` - never
`client_state_digest`, `subscription_id` or `delta_link`.

**Settings.**

| Setting | Meaning |
|---|---|
| `GRAPH__MODE` | Billing's setting: `dry_run`, the default, plans every write of decision V and logs it; `live` sends. |
| `GRAPH__NOTIFICATION_BASE_URL` | The public https origin of this knotum API, without a path; the two notification URLs are built from it. Unset: no subscription is created; one that exists is still renewed. |
| `CALENDAR__CATEGORIES`, `CALENDAR__RULES` | The JSON above; both have defaults. |
| `ALERTS__DISCORD_WEBHOOK_URL` | A secret; only a `discord.com` webhook URL is accepted. Unset: a failed job is only logged. |

**Logs.** A line names a job by its id and kind and a mailbox by its id. No line, error, `repr` or `last_error`
holds a title, a location, an attendee, an address, an event id, a `clientState`, a delta link or the alert URL;
`last_error` is an error class and a status. The preview of decision V is two events: `calendar_tag_planned` (the
mailbox's id, the category, the event's type) and `calendar_write_planned` (which write, the mailbox's id, a
category's name).

## Success metrics

- A booked lesson shows its category in Outlook within a minute.
- Moving twenty events in a row stores at most one pending job per event and ends without a failed job.
- A week without a deploy ends with a subscription that is still alive.
- No category set by hand is ever replaced: no report of it, and the tests of N hold.

## Requirements

### Must-have (P0)

Standing criteria, for every slice:

- [ ] `just check-all` is green.
- [ ] No test, script run by an agent or CI job reaches Microsoft Graph or Discord; fixtures are synthetic.
- [ ] No log line, error message, `repr` or `last_error` holds what "Logs" excludes; one test per slice that logs.
- [ ] `app/services/jobs/` imports only `app.core`; `app/services/calendar/` imports no other domain (an
      architecture test, added with P0-1 and P0-5).
- [ ] The slice updates the docs it makes wrong - `ARCHITECTURE.md`, `DATABASE_SCHEMA.md`, `AGENTS.md`,
      `app/integrations/AGENTS.md`, `.env.example` - in the same PR.

**P0-1 - Job queue.**
- _Technique:_ `Job` and `JobStatus` in `app/core/db/models/system/job.py`; revision `0021_system_job` with the
  partial indexes `ix_job_claimable` on `available_at` (`status = 'pending'`) and `ix_job_lease` on `locked_until`
  (`status = 'running'`) and the partial unique index `uq_job_pending_dedupe` on (`kind`, `dedupe_key`). `enqueue` and
  `enqueue_many` (with `delay` and, for a debounced kind, `max_delay`), `claim`, `succeed`, `fail` and `defer` in
  `app/services/jobs/queue.py`; `claim` takes one due `pending` job or one `running` job whose `locked_until` passed,
  in one statement.
- _Tests that change:_ none.
- _Acceptance criteria:_
  - [x] Two concurrent claims never return the same job (`tests/db/jobs/`).
  - [x] Fifty `enqueue` calls with one key store one job; a call while that job is `running` stores one more.
  - [x] Decision D: each further call moves the due time, never past `max_delay` after the first.
  - [x] `fail` follows decision E: the delays, the cap, a longer `Retry-After`, and `failed` after the last attempt.
  - [x] Decision C: a job that fails beside a pending twin is deleted, and the twin has the greater `attempts`.
  - [x] Decision B: a `running` job is claimed again only after its lease, that claim counts as an attempt, a job
        without an attempt left is finished as `failed`, and `succeed` by a stale holder changes nothing.
  - [x] A debounced or failed job never becomes due earlier through a further call or through a twin it merges
        into.
  - [x] The downgrade drops the table and `system.job_status`.

**P0-2 - Jobs worker.**
- _Technique:_ `app/workers/jobs.py`: `HANDLERS`, `run_once`, `run_forever`, a beat task of its own,
  `WorkerName.JOBS`. The compose service `jobs`, the recipe `just worker-jobs` - in `AGENTS.md` beside
  `just worker-housekeeping`, among the recipes that need the maintainer's confirmation - and the pass
  `jobs_deleted` (`delete_finished_jobs` in `app/services/jobs/housekeeping.py`) in `PASSES`. `just openapi`:
  `WorkerName` is part of the contract.
- _Tests that change:_ `tests/workers/test_worker_wiring.py` (the `jobs` service),
  `tests/workers/test_housekeeping_cycle.py` (the third counter), `tests/api/test_health.py` (the second worker).
- _Acceptance criteria:_
  - [x] A handler that raises leaves its job `pending` with the next due time and `/health` ok.
  - [x] A handler that runs longer than the beat stays fresh leaves `/health` ok.
  - [x] Decision G: a job of an unknown kind keeps its `attempts` and is due again after `RETRY_CAP`.
  - [x] A job stored while the worker is stopped is worked after its start.
  - [x] `/health` is unhealthy without a fresh beat of `jobs`.
  - [x] A loop without progress for longer than a handler may run ends the process; an idle worker and a long
        handler within its timeout do not.
  - [x] A `CancelledError` a handler raises itself is a failed attempt, not a stop.
  - [x] The pass deletes by decision H and nothing else.
  - [x] `just test-clients` is green.

**P0-3 - Failure report.**
- _Technique:_ `app/integrations/alerts/` with `AlertSettings` (`ALERTS__*`, the URL a `SecretStr`) nested in
  `Settings`, and `post_alert`, which always sends (`IntegrationMode.LIVE`); `IntegrationHttp.write` takes a
  `template`; `ensure_live_allowed` allows `live` on an `httpx.MockTransport` under pytest (ADR 0011, point 8). The
  worker calls `post_alert` when a job becomes `failed`.
- _Tests that change:_ the tests of `ensure_live_allowed` in `tests/integrations/test_integration_transport.py`, the
  two refusals of `live` in `tests/integrations/graph/test_graph_token.py`, and `CORE_TO_INTEGRATIONS` in
  `tests/integrations/test_integrations_architecture.py`.
- _Acceptance criteria:_
  - [x] The post goes to `discord.com` only; a URL on another host does not load, and its error repeats no input.
  - [x] No log line, error or `repr` holds the URL or a segment of its path; the log line names a template.
  - [x] A failing post is logged and changes nothing about the job.
  - [x] Under pytest, `live` on a real transport is refused as before.

**P0-4 - Rules.**
- _Technique:_ `app/services/calendar/rules.py`, pure like `calendar_rules.py`: `classify(event, rules)` and
  `matches(pattern, text)`, the wildcard matcher for a title and a location (no regular expression, no
  backtracking). `CalendarSettings` (`CALENDAR__*`) in `app/core/config.py` validates the JSON of "Rules".
- _Tests that change:_ none.
- _Acceptance criteria:_
  - [x] One test per row of both tables in "Rules", on synthetic titles; a first meeting gets what a lesson gets.
  - [x] Decision O: either sign of a Teams meeting is enough.
  - [x] The `phone` condition agrees with billing's `is_phone_number` on a shared list of locations, and a Teams
        meeting comes before a phone number.
  - [x] A `location` pattern matches the whole stripped location ignoring case, and `""` only an empty one.
  - [x] A configuration whose rule names a `manual` or an unknown category, whose `title` holds more than 8 `*`, is
        blank or is too long, or whose `location` holds more than 8 `*`, is blank but not empty or is too long, does
        not load.
  - [x] The module imports no session, no network and no clock (an architecture test).

**P0-5 - Mailboxes.**
- _Technique:_ the model package `app/core/db/models/calendar/` with `Mailbox`; revision `0022_calendar_mailbox`;
  `app/services/calendar/mailboxes.py`, `errors.py` and `jobs.py` (the kinds); `app/api/v1/calendar/` with its
  entry in `OPENAPI_TAGS`; `Scope.CALENDAR_MANAGE` in `ROLE_SCOPES[Role.ADMIN]`; `just openapi`. Every write stores
  `calendar.ensure_mailbox` in its transaction.
- _Tests that change:_ `tests/auth/test_scopes.py` and `tests/auth/test_roles.py` (the inventories),
  `tests/db/models/test_schemata.py`, `_APPLICATION_SCHEMAS` in `tests/db/test_migration_apply.py`, and the area,
  tag and `PAGED_ENDPOINTS` pins of `tests/api/test_openapi_contract.py`.
- _Acceptance criteria:_
  - [x] Two spellings of one address are `mailbox_already_exists`, racing requests included.
  - [x] A `rules` value that `CalendarSettings` would refuse is a `422`.
  - [x] A token from the Discord exchange never carries `calendar:manage`.
  - [x] Each route is pinned to its errors (`tests/api/test_route_contract.py`).
  - [x] `just test-clients` is green.

**P0-6 - Notification routes.**
- _Technique:_ `app/api/graph/notifications.py`, mounted by `app/api/__init__.py` with `include_in_schema=False`
  and a tag (`operation_id` needs one); `accept_notifications` and `accept_lifecycle` in
  `app/services/calendar/notifications.py` read every named subscription in one query and store all jobs of one
  request in one statement.
- _Tests that change:_ none.
- _Acceptance criteria:_
  - [x] A validation request is answered with `200`, `text/plain`, `X-Content-Type-Options: nosniff` and the
        decoded token; a token above 4096 characters or with a control character is refused.
  - [x] A notification with an unknown `subscriptionId`, a wrong `clientState` or an inactive mailbox stores
        nothing and is answered `202`.
  - [x] Fifty notifications for one event, in one request or in fifty, store one job; one that arrives while that
        job runs stores exactly one more.
  - [x] Decision X: a body or a batch above the bound is refused and reads no row.
  - [x] Each lifecycle event stores the jobs of the table in "Design".
  - [x] A failing insert answers `5xx`.
  - [x] `openapi.json` does not change.

**SP-1, SP-2, SP-3 - Probes.** _Scripts by agents, run by the maintainer, after P0-6 is deployed._
- _Technique:_ `scripts/graph/probe_notifications.py` in the shape of `record_calendar.py` (inline dependencies,
  its own env file, output safe to paste). `exchange-rbac-calendar.ps1` gains `-Group`: the scope
  `knotum-lesson-mailboxes` with the filter `MemberOfGroup -eq '<distinguished name>'` and one role assignment
  per role of ADR 0011, point 5. The maintainer creates the mail-enabled security group.
  `probe_notifications.py` signs in through `record_calendar.py` (same env file) and sends every write once. It
  deletes what it knows it created, also on a failure or `Ctrl-C`; a create with an unknown outcome is looked up
  (the series by its `transactionId`) or named, and every leftover gets a hint. Its output holds no address,
  token, `clientState`, id or mailbox title - only the probe's own category names and, in a cleanup hint, its own
  title prefix. A deleted test series lands in the mailbox's Deleted Items, which is fine.
- _Status:_ both scripts exist. On 2026-12-24 the maintainer ran `sp1` on the test mailbox, without `--outside`; for
  SP-2 and SP-3 the test rounds stand for the stage with the test mailbox (the maintainer, 2026-12-24). The same
  rounds answer `billing.md`'s Q29 and Q30 (its SP-CAL2). "Verified behavior" holds the results. Open, each the
  maintainer's: `sp3` on the tutoring mailbox, before the lesson calendar is named; `sp1 --outside`, with notification
  URLs that differ from production's, since production holds a live subscription; the RBAC script's verdict and its
  `-Remove -Group` run; a look at the subscription after its scheduled renewal; `If-Match` and whether Graph honours the
  nested `$select` (step 6), which block nothing.
- _Maintainer's run,_ in this order; steps 1 and 2 in one Exchange Online PowerShell session (the scripts'
  headers say more):
  1. `Connect-ExchangeOnline -UserPrincipalName <admin-upn>`, then
     `New-DistributionGroup -Name 'knotum lesson mailboxes' -Alias knotum-lesson-mailboxes -Type Security`,
     optionally `Set-DistributionGroup -Identity knotum-lesson-mailboxes -HiddenFromAddressListsEnabled $true`,
     and `Add-DistributionGroupMember -Identity knotum-lesson-mailboxes -Member <lesson mailbox>`.
  2. `./scripts/graph/exchange-rbac-calendar.ps1 -AppId <app-id> -ServicePrincipalObjectId <sp-object-id>
     -Group knotum-lesson-mailboxes -MemberMailbox <lesson mailbox> -OutOfScopeMailbox <other mailbox>`,
     first with `-WhatIf`; it ends with a verdict.
  3. Wait 30 minutes to 2 hours: Graph sees a new grant only after the permission cache resets.
  4. Check that `GRAPH__MAILBOX` in the env file is the `-MemberMailbox` of step 2, then
     `uv run scripts/graph/probe_notifications.py --env-file ~/.config/knotum/graph-spike.env sp3`.
  5. `... sp1 --notification-url 'https://<host>/graph/notifications?probe=first'
     --lifecycle-url https://<host>/graph/lifecycle --outside <other mailbox>` - the `--outside` mailbox lies outside
     both scopes, the group's and the single-mailbox setup's. The query makes the URL differ from production's: with the
     same URL as its live subscription Graph probably refuses the first create as a duplicate, and the script then ends
     before the `--outside` part (`probe_subscriptions`). The second URL is built from the first and adds `probe=second`
     (`second_url`). _Amended 2026-12-26: the query is new._
  6. `... sp2` (it waits about 30 seconds between two readings). It also prints which keys the master and its
     exceptions carry when read with `$expand=exceptionOccurrences($select=id,categories)` (whether Graph honours
     a nested `$select`), and whether every event id it saw fits `[A-Za-z0-9+/=_-]{1,512}` - characters only,
     never an id.
  7. Paste back the verdict of step 2 and the output of steps 4 to 6. They name no address or id; an Exchange
     error text in step 2 may hold the group's distinguished name - trim it first. A `cleanup: FAILED` or
     `cleanup: interrupted` line names what to delete by hand.
- _Acceptance criteria:_
  - [ ] The script reuses or creates each object as it does today, checks all three roles with
        `Test-ServicePrincipalAuthorization` for a member and for an outsider, and `-Remove -Group` takes away
        exactly what `-Group` created. The single-mailbox setup stays until the maintainer removes it.
        _Open: no verdict of the script and no `-Remove -Group` is recorded._
  - [ ] SP-1: the probe creates a subscription for the lesson mailbox, prints `created` or the error code, the
        answer to a second create with another URL and how the listing spells `resource`, and deletes what it
        created; for a mailbox outside the scope it expects a refusal. _Open: only the refusal; the rest ran on
        2026-12-24._
  - [ ] SP-2: on a synthetic test series it gives one occurrence the category `Abgesagt`, then the master
        `Discord`, and prints whether the exception kept its category, whether `$expand=exceptionOccurrences`
        answered and whether a stale `If-Match` was refused; it removes the series. _Open: the stale `If-Match`; the
        rounds answered the rest without the script._
  - [ ] SP-3: it prints the four category names with their colour presets, and whether the calendar named
        `GRAPH__CALENDAR_NAME` is the default calendar. _Open: the run on the tutoring mailbox._
  - [ ] The results stand in "Verified behavior", and decisions P, S, T and W are confirmed or amended. _Open: decision
        T, until `sp3` ran on the tutoring mailbox; P, S and W are confirmed as far as the rounds reached._

**P0-7 - Calendar client: events.**
- _Technique:_ `GraphClient.connect(settings, *, mailbox=None)`: without `mailbox` it confirms the named calendar
  as today, so billing is untouched; with it, it confirms decision T (`verify_default_calendar`).
  `IntegrationHttp.write` takes `PATCH`; `get_event` (with `$select` and, for a master, `$expand`) and
  `set_categories` in `app/integrations/graph/`.
- _Tests that change:_ none; a constructor that must change in `tests/integrations/graph/` or
  `tests/db/billing/calendar_support.py` is named in the PR.
- _Acceptance criteria:_
  - [x] `get_event` asks only for `id`, `type`, `subject`, `categories`, `isOnlineMeeting`, `onlineMeetingProvider`,
        `location` and `seriesMasterId`; a `404` is "gone", not an error.
  - [x] A default calendar owned by another address ends as `IdentityCheckError` before any other call.
  - [x] In `dry_run`, `set_categories` returns the planned request and sends nothing.
  - [x] A `429` on a write is raised with its `Retry-After` and not repeated by the client.
  - [x] An event id is percent-encoded as one path segment in every request path; an id holding `/`, `?`, `#` or
        `..` reaches no other resource.

**P0-8 - Calendar client: subscriptions, categories, delta.**
- _Technique:_ `GraphSettings.notification_base_url`; `list_subscriptions`, `create_subscription`,
  `renew_subscription`, `delete_subscription`, `master_categories`, `create_category` and `calendar_delta` (follows
  `@odata.nextLink`, returns the `@odata.deltaLink`, bounded by `MAX_PAGES`). `IntegrationHttp.read` takes a read's
  own `headers` (the delta's page size); `DeltaExpiredError` in `client.py`.
- _Tests that change:_ the `GRAPH__` inventory in `tests/integrations/graph/test_graph_settings.py`.
- _Acceptance criteria:_
  - [x] Decision R: `calendar_delta` returns only the fields `get_event` asks for, whatever the response holds, and
        skips an item marked `@removed`.
  - [x] A `410` and a `syncStateNotFound` are one error the caller can tell from every other.
  - [x] A delta that never ends is refused after `MAX_PAGES`.
  - [x] A base URL with a path, or without https, does not load.

**P0-9 - `calendar.tag_event`.**
- _Technique:_ `tag_event` in `app/services/calendar/tagging.py`, registered in `HANDLERS`. A handler may return
  a label instead of `None` - `ExceptionCategoryChanged`, or `ExceptionCategoryUnchecked` when the read after a
  master's write fails; the worker records the success, then posts the label once through the failure report's
  guarded path (`report_finding` and `REPORT_LABEL` in `app/workers/jobs.py`).
- _Tests that change:_ none.
- _Acceptance criteria:_
  - [x] An event with a category, an occurrence, an exception and a vanished event cause no write.
  - [x] The job for the echo of its own write causes no write.
  - [x] Decision P: a master is written, and an exception whose category differs afterwards is reported.
  - [x] A write whose outcome is unknown is retried, and the retry reads first.
  - [x] In `dry_run` the job logs the category and succeeds.
  - [x] A mailbox's stored `rules` are validated again on every run (`CalendarRule`, `check_rules` against the
        current categories); rules that no longer pass fail the job.
  - [x] Mutation probe: without the check of N, the test of the first criterion fails.

**P0-10 - `calendar.ensure_mailbox` and `calendar.renew_subscription`.**
- _Technique:_ `app/services/calendar/subscriptions.py`; the worker stores `calendar.ensure_mailbox` for every
  mailbox at its start.
- _Tests that change:_ none.
- _Acceptance criteria:_
  - [x] Two runs for one mailbox leave one subscription; decision S decides what is deleted and what is left.
  - [x] Creating a subscription stores `calendar.sync`; renewing one does not.
  - [x] A missing category is created, an existing one is neither changed nor created again.
  - [x] A renewal answered `404` stores `calendar.ensure_mailbox`.
  - [x] An inactive mailbox ends without a subscription and without delta state.
  - [x] In `dry_run` no subscription is created and the job succeeds.

**P0-11 - `calendar.sync`.**
- _Technique:_ `sync` in `app/services/calendar/sync.py`; a round that named ids the tagging cannot send ends with
  the label `UnusableEventIds`.
- _Tests that change:_ none.
- _Acceptance criteria:_
  - [x] A first round stores one job per matching single instance without a category and one per series.
  - [x] A second round starts from the stored `delta_link`; decision Q's three reasons start a new one.
  - [x] A failing round keeps the previous `delta_link`.
  - [x] Decision V: after a round in `dry_run`, the next round in `live` is a new round.
  - [x] A `calendar.sync` job for a mailbox that is inactive when it runs reads nothing and writes no delta state.

**P0-12 - Closing pass.**
- _Acceptance criteria:_
  - [x] `README.md` describes the two workers, and every doc named in the standing criteria matches the code.
  - [ ] This spec's status is `Implemented`, with the date - once the probes SP-1 to SP-3 have run.
        _Open: what SP-1 to SP-3 name as open._

### Nice-to-have (P1)

- **P1-1 - Wake the worker with `LISTEN`/`NOTIFY`** instead of the poll.

### Future considerations (P2)

- The billing import reads the mailboxes of `calendar.mailbox` instead of `GRAPH__MAILBOX`.
- Further kinds, each with its own decision: a sevDesk sync, timesheet PDFs.

## Decided (formerly open questions)

Decided by the maintainer on 2026-11-28:

- **A phone number as location** makes a lesson title `Telefon`; the `phone` condition is part of the rules from
  the start. _Amended on 2026-12-04: a Teams meeting comes first._
- **The delta stays,** although it returns whole events that the client drops (decision R); `calendarView` with
  `$select` was the alternative.
- **The first-meeting rule matches only a title that starts with `Kennenlernen mit`.** Such an event is a phone
  appointment in practice. _Replaced on 2026-12-04: a first meeting is treated like a lesson, see below._

Decided by the maintainer on 2026-12-04:

- **The rules read the medium only.** A rule gains the condition `location`, and the defaults become `Teams` for a
  Teams meeting, then `Telefon` for a phone number as location, then `Discord` for a location that contains
  `discord.gg/` - each on a title of the convention. A first meeting is treated like a lesson; its own rule is
  gone. An event that shows none of the three media keeps no category; a rule that sets no category is not built.
  The rules stay configuration (decision M), and decision N is unchanged.
- **`calendar:manage` is granted like the other `:manage` scopes** (decision K): a person holds it through the admin
  role and a `delegated` grant, a machine client through an `application` grant.
- **An earlier call pulls a pending job forward** (decision C): a call that asks for an earlier time makes a pending
  job that has not been attempted due then, so a `reauthorizationRequired` renews at once instead of after the
  renewal job three days ahead. A job deferred for an unknown kind can be pulled forward too; the worker defers it
  again.
- **A category a person removes is set again** at the event's next notification or sync: the rules cannot tell
  "removed" from "never set", and goal 2 promises only that a category an event has is kept. A removal that should
  last needs another category on the event.
- **The sync's 30-day window counts from the round's beginning** (decision Q): `delta_window_start` lies 7 days
  before it, so a round whose stored window start is more than 37 days back starts a new one.
- **The texts of decisions C, F, I, P, Q and S follow the code,** which had outgrown them in review; no behaviour
  changed.

Decided by the maintainer on 2026-11-30:

- **Decision S compares the exact URL and logs.** A leftover subscription is this deployment's only if its
  `notificationUrl` is exactly the one built from `GRAPH__NOTIFICATION_BASE_URL` - a prefix would also match a
  look-alike host; a subscription with another URL is logged as a warning, not reported as an alert, which would
  repeat at every worker start.
- **An unset `GRAPH__NOTIFICATION_BASE_URL` creates no subscription and keeps renewing one that exists:** a variable
  missing after a deploy must not end the tagging.

## Open questions

1. SP-1: does Graph create a subscription under the Exchange grants alone? Otherwise decision W. _Answered 2026-12-24:
   yes, under the grants the app holds, which by the maintainer's statement are Exchange grants only; decision W is not
   needed._
2. SP-2: does an exception keep its category? Otherwise decision P is reopened before `GRAPH__MODE=live`. _Answered by
   the test rounds: a category of its own stays, so decision P stands; two exceptions without one, changed before the
   series got its category, took it over ([Series and their exceptions](#series-and-their-exceptions))._
3. SP-3: the colour presets of the existing categories, and the default calendar. _Open for the tutoring mailbox._
4. The phone rule on a series master: the category goes on the master (decision P), while billing reads each
   occurrence's own location. If SP-2 shows that an exception takes the master's category, an exception moved off the
   phone would read as `Telefon` in billing. Decided with SP-2's answer. _Closed by the maintainer on 2026-12-27 with a
   working rule, without code: [A phone lesson that moves
   online](../lesson-calendar.md#a-phone-lesson-that-moves-online). Seen in the test rounds, with `Discord`: two changed
   occurrences without a category of their own showed the master's once it was set, and an exception with a category of
   its own kept that one. Inferred: an occurrence moved online in a phone series most likely reads as `Telefon`, and
   then gives no lesson (`propose`) until a person changes that. Not shown: an occurrence changed after its series was
   tagged, the same with `Telefon`, and whether a `Telefon` removed from one occurrence stays away._

## Timeline / phasing

- **Wave 1:** P0-1 to P0-6, then the probe scripts - one stack, in this order. `compose.yml`,
  `app/core/config.py`, `.env.example` and `openapi.json` are shared: each slice rebases, `openapi.json` is
  regenerated.
- **Probes:** the maintainer releases the arc with `GRAPH__MODE=dry_run` - wave 2 was built before the probes ran,
  and both waves ship together -, makes `/graph/` reachable for Microsoft Graph, creates the group, runs the RBAC
  script and the three probes.
- **Wave 2:** P0-7 to P0-12, one stack.
- **Going live:** the maintainer sets `GRAPH__TENANT_ID`, `GRAPH__CLIENT_ID`, `GRAPH__CERTIFICATE_PEM` and
  `GRAPH__PRIVATE_KEY_PEM`, then `GRAPH__NOTIFICATION_BASE_URL` and `ALERTS__DISCORD_WEBHOOK_URL`, adds the first
  mailbox with `GRAPH__MODE=dry_run`, reads the preview, then sets `live`.

## Rules for implementing agents

- Never call Microsoft Graph or Discord: tests use `httpx.MockTransport`, and the probes are the maintainer's.
- A requirement that seems to need another error class, scope, job kind or setting: stop and report.
- A slice that changes `app/services/billing/` or what the billing import does: stop and report.
- Review level: `deep` for P0-1, P0-3, P0-5, P0-6, P0-7, P0-9, P0-10, P0-11 and the RBAC script; `evidence` for
  the others.
