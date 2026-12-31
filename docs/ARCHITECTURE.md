# Architecture

This file describes the **living structure** of the knotum API - what exists *now* and how it fits
together. What the knotum API is *for*, its borders and principles, is in the [project sketch](PROJECT.md);
the *why* behind larger decisions lives in [`decisions/`](decisions/) (ADRs), forward-looking
design in [`specs/`](specs/).

## What is the knotum API?

The central service of the knotum platform: the **hub for central data, identity, permissions and domain
rules** ([project sketch](PROJECT.md), principle 1). Frontends - knotum Bot (the Discord bot) and the portal
(knotum Site) - reach it through one channel, the **REST API** (`/api/v1`, OAuth2-protected), and keep their
own state themselves. The knotum API **pushes nothing**: frontends pull what changed
([Change signals](#change-signals), [ADR 0009](decisions/0009-bot-owns-its-discord-workflows.md)). It never
touches the Discord API the bot works with; its one post to Discord is the operations alert of a failed job, to a
webhook ([ADR 0011](decisions/0011-integration-jobs-and-graph-notifications.md), point 7).

## Layers

```
HTTP -> app/api/system    liveness + health probes (dependencies, workers)
        app/api/v1        endpoints, request/response schemas, scope checks
        app/api/graph     Microsoft Graph's notifications (no token, not in openapi.json)
        app/services/auth identity: accounts, clients and grants, tokens, sessions, Discord links
        app/services/crm  system of record: parties, roles, contact infos, relations, subjects
        app/services/billing  lessons and their life cycle, students' rates, payers, the calendar import, charges
        app/services/system  health aggregation + worker heartbeats
        app/services/jobs  the knotum API's own job queue (system.job)
        app/services/calendar  the categories of the lesson calendars: the rules, the lesson mailboxes, their jobs
        app/integrations  the only way out to other systems (guarded HTTP transport)
        app/core          cross-cutting: auth, db, logging, config
                          `-> Postgres (schemas: core/ext/auth/system/billing/calendar)
```

- **`app/main.py`** - FastAPI entry point. Mounts the top-level `app.api` router (which aggregates
  the `system` and `v1` routers and, outside the schema, the `graph` router), registers request logging and the
  exception handlers, exposes `GET /` (welcome), and finishes with `register_no_store(app)` and
  `customize_openapi(app)`.
- **`app/api/graph/`** - the two routes Microsoft Graph calls, `POST /graph/notifications` and `POST /graph/lifecycle`
  (`notifications.py`), with their request vocabulary and bounds in `params.py` (see [Calendar](#calendar)).
- **`app/api/system/`** - `health.py`: `GET /health` (aggregate over all dependencies **and**
  workers; `200` healthy / `503` unhealthy / `500` on error), plus `/health/live`,
  `/health/dependencies[/{name}]`, and `/health/workers[/{name}]`.
- **`app/api/v1/`** - `router.py` with prefix `/api/v1` aggregates four areas, which share the
  vocabulary in `common/` (see [API conventions](#api-conventions)):
  - `auth/` - `token.py` (OAuth2 token endpoint, four grants), `revoke.py` (logout), `password.py`
    (redeem a one-time token), `users.py` (accounts), `discord_links.py` (Discord links, their feed, redeeming
    a link code), `clients.py` (client management), `me.py`, `params.py` (shared parameter aliases).
  - `crm/` - one module per resource: `parties.py` (list, detail, guarded delete), `persons.py` &
    `companies.py` (typed create and update), `roles.py`, `contact_infos.py`, `relations.py`,
    `subjects.py`. `params.py` holds the path and query vocabulary, `schemas.py` the read and write
    models with their `from_model` mappers (see [CRM](#crm)).
  - `billing/` - `lessons.py` (the lesson routes), `rates.py` (a student's rates), `payers.py` (payers, sevDesk contact
    links, manual billing, deferrals), `calendar.py` (the calendar import, its occurrences and the aliases),
    `invoices.py` (the open lessons, the preview, the create and the invoice reads), `blocks.py` (the payer blocks and
    their summary), `prepaid.py` (the credit accounts, their statement, entries, close and top-ups), `subjects.py` (the
    subject labels with a sevDesk part), `sync_status.py` (how current billing's copies are), `params.py`,
    `schemas.py` (see [Billing](#billing)).
  - `calendar/` - `mailboxes.py` (the lesson mailboxes), `params.py`, `schemas.py` (see [Calendar](#calendar)).
- **`app/services/auth/`** - the auth services, same shape as the CRM's: `clients.py`, `scopes.py` (grants
  per mode, `resolve_token_scopes`), `secrets.py` (client secrets), `tokens.py` (the four grants),
  `sessions.py`, `accounts.py`, `users.py`, `action_tokens.py` (invitations, resets and Discord link codes),
  `discord_links.py` (the one writer of `ext.discord_account`), `discord_link_codes.py` (redeeming a link code),
  `housekeeping.py` (deletes expired sessions and one-time tokens), `roles.py` (`derive_roles`), `bootstrap.py`,
  `audit.py`, `results.py`, `errors.py`. Imports only `app.core` and itself: never the API or another domain.
- **`app/services/crm/`** - the CRM services (function modules, `session` first, no commits, no `app.api` imports):
  `parties.py` (`PARTY_GRAPH`, `load_party`, `saved`, list, delete), `persons.py`, `companies.py`, `roles.py`,
  `contact_infos.py`, `relations.py`, `subjects.py`, `payers.py` (`resolve_payer`, its batch `resolve_payers` and
  `students_paid_by`, the same rule from the payer's side - reads for billing), `names.py` (`display_name`, the one
  naming rule, and `display_names`, billing's batch read; `words_match`, the word rule of `q` `list_parties` filters
  by, and `party_ids_matching`, the same rule as billing's read for the invoice search), `inputs.py` (enums, input dataclasses and
  `normalize_contact_value`, shared with the API), `errors.py` (the error catalog). Imports no other domain.
- **`app/services/billing/`** - the billing services, in the CRM's shape: `lessons.py` (with the lesson read and the
  quote), `rates.py`, `payers.py` (the payer of a lesson, the one writer of `ext.sevdesk_contact`, of
  `billing.manual_payer` and of `billing.payer_deferral`, and `route_lesson`, the one route rule), `students.py` (the
  student check), `locks.py` (`hold_party`, the party lock every write takes before a row names a party;
  `lock_payer_mode`), `calendar_rules.py` (what a calendar occurrence is; pure), `calendar.py` (the import),
  `calendar_aliases.py`, `jobs.py` (billing's job handlers: `billing.import_calendar`,
  `billing.mark_cancelled_category`, `billing.refresh_invoices`), `sync_state.py` (`record_sync`, the one writer of
  `billing.sync_state`, and `sync_status`), `charges.py` (what a lesson's charges allow: `active_charge`,
  `require_not_charged`, `with_charge_history`, `active_charges`, `void_invoice_charges`), `invoices.py` (`is_open`, the
  open lessons, the invoice reads: `InvoiceView` and `in_view`, the list, the summary and the detail with positions and
  history), `payment_state.py` (what a refresh stores of the
  payment and the display state: `payment_read`, `display_state_expression`, `open_cents_expression`), `preview.py`
  (the invoice preview and `lesson_findings`), `invoice_create.py` (the create of a draft), `topups.py` (a credit
  account's top-up: the preview, the proposal and the create), `invoice_actions.py` (reconcile, refresh, discard,
  mark-cancelled and a top-up's `accept_sevdesk_amount`), `blocks.py` (the payer blocks, their state and summary),
  `prepaid.py` (the credit accounts, `open_prepaid_account`, the charges on them: `settle_prepaid`, `settle_account`,
  the adjustments, a top-up's credit and the close),
  `statement.py` (a credit account's statement), `sevdesk.py` (sevDesk for
  billing), `texts.py` (every family-visible German text), `money.py`, `berlin.py` and `builder.py` (the planned
  invoice; pure), `errors.py` (the error catalog). Imports only `app.core`, `app.integrations`, the CRM services,
  `app/services/jobs/` and itself; `AGENTS.md` beside them holds the money rules.
- **`app/services/system/`** - health aggregation (`health_service.py`) and worker liveness
  (`heartbeat_service.py`), backing the `/health` tree.
- **`app/services/jobs/`** - the knotum API's own job queue in `system.job` (`queue.py`: `enqueue`, `enqueue_many`,
  `enqueue_kinds` - several kinds in one statement - `claim`, `succeed`, `fail`, `defer`; [calendar-categories spec](specs/calendar-categories.md),
  [ADR 0011](decisions/0011-integration-jobs-and-graph-notifications.md)), `handler.py` (`JobContext` and the
  `Handler` protocol) and `housekeeping.py` (`delete_finished_jobs`). Knows no domain: imports only `app.core`, and a
  kind is a string to it. The [jobs worker](#jobs-worker) works it.
- **`app/services/calendar/`** - the categories of the lesson calendars
  ([calendar-categories spec](specs/calendar-categories.md)): `rules.py` (`classify`: which category an event gets,
  or none; pure, in the manner of billing's `calendar_rules.py`). An occurrence, an exception and an event with any
  category get none whatever the rules say; otherwise the first rule whose title pattern and `teams`, `phone` and
  `location` conditions hold decides. A title or location pattern is a wildcard pattern (`matches`: `*` is any run of
  characters, the rest literal, the whole text compared casefolded), matched without a regular expression, so no
  pattern can backtrack and hold the jobs worker's loop. The categories and the rules are `CalendarSettings` (`CALENDAR__CATEGORIES`,
  `CALENDAR__RULES`, JSON, the spec's rules by default) in `app/core/config.py`, which holds the rule's one
  definition (`CalendarRule`) and its checks (`check_rules`); a configuration that breaks one does not load.
  `tagging.py` (`tag_event`, the handler of `calendar.tag_event`: see [Calendar](#calendar)), `sync.py` (`sync`, the
  handler of `calendar.sync`), `subscriptions.py` (`ensure_mailbox` and `renew_subscription`, the handlers of
  `calendar.ensure_mailbox` and `calendar.renew_subscription`, and `ensure_every_mailbox` for the jobs worker's start),
  `mailboxes.py` (the lesson mailboxes, in the CRM's shape), `notifications.py` (what Graph's notifications store),
  `jobs.py` (the arc's job kinds, their keys and the debounce) and `errors.py` (the closed catalog). Imports only `app.core`, `app.integrations`, `app/services/jobs/` and itself.
- **`app/core/`** - `auth/` (what validates a request: OAuth2 scheme, JWT, principals, scopes, roles, reach,
  guards; plus the secret, password and e-mail primitives),
  `db/` (async engine, sessions, models), `logging/` (structured logging via `knotum-core`), `errors.py`
  (HTTP-agnostic error taxonomy), `config.py` (settings).

## Integrations

`app/integrations/` is the only place the knotum API calls another system; its rules for agents are in
[`app/integrations/AGENTS.md`](../app/integrations/AGENTS.md). Services call it synchronously - in a request:
write a pending row, commit, call, record the outcome; or in a job's handler (the calendar's kinds, billing's
import and its `Abgesagt` write), which holds no
transaction across a call and repeats a write only after a read that would have found its effect
([ADR 0011](decisions/0011-integration-jobs-and-graph-notifications.md), point 4). The one other caller is the jobs
worker's reports (`post_alert`), which keep no row of their own: the job is their trace.

- **One guarded transport.** `IntegrationHttp` in `transport.py` is the only module in `app/` that reaches for the
  network. Every request passes `_GuardedTransport`, which refuses a URL outside the base URL and the host allowlist
  (https, default port, no userinfo), under pytest any real network unless the contract run targets a `trial`
  account, and in an agent session (`CLAUDECODE=1`) any request to an account but a `trial` one (`guards.py`). Tests use `httpx.MockTransport`; a socket guard in `tests/conftest.py` backs that up.
  No retry (`NETWORK_RETRIES`), no redirect followed.
- **Modes** (`IntegrationMode` in `config.py`): `dry_run`, the default, sends reads and returns a write as the
  `PlannedRequest` it would have sent; `live` sends both. Under pytest `live` on a real transport is refused except
  in the contract run (`KNOTUM_API_CONTRACT_RUN=1`) against a `trial` account (`IntegrationAccount`); on an
  `httpx.MockTransport`, which reaches no network, it is allowed
  ([ADR 0011](decisions/0011-integration-jobs-and-graph-notifications.md), point 8). `fake` is sevDesk's alone:
  every other integration's settings refuse it (`RealMode`), and `IntegrationHttp` refuses to open in it.
- **No retry.** A failed read is `IntegrationUnavailableError` and may be repeated by its caller; a write that may
  have reached the remote system is `OutcomeUnknownError` and is never repeated - the service reconciles it. A
  4xx is `IntegrationRejectedError`; an error carries the response's `Retry-After` for a caller that repeats a
  read. These errors (`errors.py`) are internal, no `DomainError`: the service decides what an API client sees.
- **Nothing leaks.** The credential is passed as `credentials`, redacted in every `Exchange`; errors never chain
  the httpx exception, which can carry the request and a header value. One `integration_request` log line per call
  names the integration, method, path template, status and duration - never a header, a query or a body; httpx's
  own request log is silenced. A log line or an error message names a path as its template (`path_template`:
  `/Contact/{id}`), never an object's id; a caller whose object segments could pass for route words passes its own
  `template` to `read`, `read_form` or `write`, and the guard's refusal names it too. A `PlannedRequest` keeps its
  URL and body out of `repr`. A `read` may carry headers of its own - a preference; a name that is no HTTP token,
  a credential's, `Authorization`, `Proxy-Authorization`, `Cookie` or `Host`, in any case, is refused unsent.
- **Layering.** `app/integrations/` imports only `app.core` and itself, and `app/core/` imports no integration
  (`tests/test_architecture.py`) - with one exception: `app/core/config.py` imports
  `app.integrations.sevdesk.config`, `app.integrations.graph.config` and `app.integrations.alerts.config`, so that
  `Settings` nests `SevdeskSettings`, `GraphSettings` and `AlertSettings`.
- **sevDesk** (`sevdesk/`): settings `SEVDESK__*` (`SevdeskSettings`, all optional, an empty id means unset, an empty
  token is refused; account-specific ids are configuration, but for the subjects' parts, ADR 0014). A `SevdeskClient` comes from `connect`, which first
  confirms the account (`verify_account` in `identity.py`): the `SevClient` the token belongs to must have
  `SEVDESK__EXPECTED_ACCOUNT_ID` and, for a `trial` account, a company name containing `TRIAL` - anything else, a failed
  read included, is an `IdentityCheckError`, and an unconfirmed client refuses every other call. A listing is read whole
  or refused (`countAll` total, the same on every page, no repeated id, at most `MAX_PAGES`); an invoice's positions, which report no total,
  come in one read of `POSITIONS_LIMIT`, refused once the page is as long (Q18). `contact_invoices` lists a contact's
  invoices of every status and type and refuses one of another contact; `get_invoice` answers `None` only for sevDesk's
  `404` (Q17). The client's one write is `saveInvoice`: no call sends, enshrines, cancels, books or deletes
  (architecture test). The models (`models.py`) parse
  sevDesk's string-typed numbers and booleans into strict types, hold amounts in whole cents and read no field the
  knotum API does not use; `invoices.py` builds the `saveInvoice` body of a draft under § 19 UStG (`taxRule` 11) with
  its delivery date or period, from integer cents and minutes sent as exact decimal strings - never a float; a position
  keeps the quarter-hour rule (minutes in steps of 15, cents per hour divisible by 4). `SEVDESK__MODE=fake` selects
  `FakeSevdeskClient` (`fake.py`): the reads the billing services make, answered in-process from a synthetic catalog -
  parts for the demo subjects, contacts for the demo payers - and a draft it saves, kept for the client's life, with no
  token, no identity check and nothing sent; `SevdeskSettings` refuses it with `SEVDESK__ACCOUNT=live`, and the fake
  refuses a live account itself.
- **Microsoft Graph** (`graph/`): the read of billing's lesson calendar, and the events, subscription, category
  list and delta of a lesson mailbox row. Settings `GRAPH__*` (`GraphSettings`, all optional; the certificate and its
  key are PEM texts base64-encoded into one line, as secrets; `GRAPH__NOTIFICATION_BASE_URL` loads only as an https
  origin without userinfo, path, query, fragment, empty label or trailing dot, port 1 to 65535, and is kept
  canonical: the host lower-cased, `:443` and a trailing `/` dropped). The app token
  (`credential.py`) is a client-credentials grant with a client assertion signed PS256 by `pyjwt[crypto]`, sent
  through the guarded transport as a read (`read_form`) and cached in memory until shortly before it expires. A
  `GraphClient` comes from `connect`, which confirms the calendar first (`verify_calendar` in `identity.py`): the
  calendar named `GRAPH__CALENDAR_NAME` among the mailbox's calendars must exist once and be owned by
  `GRAPH__MAILBOX` - the app has no directory permission to read the mailbox itself; anything else, a failed read
  included, is an `IdentityCheckError`. `calendar_view` reads `calendarView` in UTC with only the fields of
  fixture G1 (`EVENT_FIELDS`), following `@odata.nextLink` on the Graph host, and refuses a listing longer than
  `MAX_PAGES` instead of cutting it short; the client repeats a `429` as its `Retry-After` says, bounded
  (`MAX_ATTEMPTS`, `MAX_RETRY_AFTER_SECONDS`), and nothing else. One `connect` block - its token request, identity
  check, reads and writes - ends within `READ_DEADLINE_SECONDS` (120 s): no send starts and no wait is taken without
  time left, a read still running is cut and ends as `IntegrationUnavailableError` (inside the identity check, as
  `IdentityCheckError`), and a write cut at the deadline is an `OutcomeUnknownError`. Graph has no trial:
  the client treats its tenant as a `live` account, which no test run reaches. Log lines and errors name paths by
  their templates (`CALENDAR_VIEW_TEMPLATE`), never the mailbox or a calendar id.
  `connect(settings, mailbox=...)` is the client for a `calendar.mailbox` row: it reads neither `GRAPH__MAILBOX` nor
  `GRAPH__CALENDAR_NAME` and confirms that the mailbox's default calendar is owned by the row's address
  (`verify_default_calendar`; calendar-categories decision T), and only such a client reaches an event on the
  mailbox-wide path. Billing's client reaches one thing besides `calendar_view`: an event's categories, on a path that names
  its confirmed calendar, with ids from that calendar's `calendarView` (`CALENDAR_EVENT_TEMPLATE`, refused for any
  other client by `_require_lesson_calendar`) -
  `lesson_event_categories` reads only `categories` (with the `@odata.etag`), answers a `404` with `None` and refuses
  an answer without them; `set_lesson_event_categories` replaces the list with a `PATCH` of only the categories, sent
  once and planned in `dry_run`, and sends no `If-Match` until calendar-categories' SP-2 showed Graph honours it
  ([ADR 0012](decisions/0012-lesson-mailbox-writes-use-the-group-grant.md)).
  `get_event` reads one event with only `TAGGING_FIELDS` - for a series master its `exceptionOccurrences` too, with
  only `EXCEPTION_FIELDS`, refused if Graph pages them - and answers a `404` with `None`; `set_categories` replaces
  the category list with a `PATCH` of only the categories, planned in `dry_run`, never repeated: a `429` reaches the
  caller with its `Retry-After`, a write that may have arrived is an `OutcomeUnknownError`. An object id is sent
  only inside the alphabet `GRAPH_ID`, as one percent-encoded path segment (`id_segment`; `EVENT_TEMPLATE` in logs
  and errors); any other id is refused before anything is sent. Such a
  client also keeps the mailbox's subscription and category list and reads its delta (calendar-categories, P0-8):
  `list_subscriptions` reads the app's subscriptions to the last page and keeps id, resource, `notificationUrl` and
  expiry; `create_subscription` posts `created,updated` on `users/{mailbox}/events` with both URLs built from
  `GRAPH__NOTIFICATION_BASE_URL` (`notification_urls`; unset, nothing is sent) and a `clientState` taken as a
  `SecretStr` and never returned - a planned create shows it redacted; `renew_subscription` patches only the expiry
  and answers a `404` with `None`; `delete_subscription` counts a `404` as done. A subscription id goes
  through `id_segment` as an event id does (`SUBSCRIPTION_TEMPLATE`). `master_categories` reads the list's names
  and colours, `create_category` adds one. All four writes are planned in `dry_run` and never repeated.
  `calendar_delta` reads `calendarView/delta` - a new round for a window, or the next from a stored delta link - with
  `Prefer: odata.maxpagesize` (`DELTA_HEADERS`, a read's own headers), follows `@odata.nextLink` up to `MAX_PAGES`,
  skips `@removed` items, keeps each item as a `DeltaEvent` with the tagging's fields only and returns a
  `DeltaRound` with the `@odata.deltaLink`; a link - stored, followed or returned - must be printable ASCII of at
  most `MAX_DELTA_LINK_LENGTH` characters, https on exactly the Graph host and name a user's `calendarView/delta`,
  the user this mailbox wherever it is spelled as an address (`_delta_link`). A stored link that is not is
  `IntegrationRefusedError`, one Graph named is `UnexpectedResponseError`. A `410` or `syncStateNotFound` of a round
  continued from a stored link is `DeltaExpiredError`, the one error of the package outside `errors.py`; a new
  round lets Graph's error through. No log line, error or `repr` holds a `clientState`, a subscription id or a delta
  link; a `PlannedRequest` keeps its URL and body out of `repr`.
- **Alerts** (`alerts/`): the operations alert of the jobs worker
  ([ADR 0011](decisions/0011-integration-jobs-and-graph-notifications.md), point 7). Settings `ALERTS__*`
  (`AlertSettings`, optional): `ALERTS__DISCORD_WEBHOOK_URL`, a secret whose path carries the webhook's token, loads
  only as `https://discord.com/api/webhooks/<id>/<token>`; its validation message repeats no input
  (`ValidationError.errors()` would, and nothing in `app/` serialises it). `post_alert` posts one text, cut to
  Discord's 2000 characters, with `allowed_mentions` empty so it pings no one; it always sends (`live`, no `dry_run`:
  a planned report reports nothing), to the host `discord.com` only, and never repeats a post. Log lines and errors
  name the path as `WEBHOOK_PATH_TEMPLATE`, never the URL or a segment of it.
- **Tooling** for the maintainer, all calling sevDesk and none in CI: `just sevdesk-doctor trial|live`
  ([`app/cli/sevdesk_doctor.py`](../app/cli/sevdesk_doctor.py)) checks the configured ids read-only and, with
  `--discover` - the one read before the account is confirmed - prints the `sevClient` ids that `GET /SevClient`,
  `GET /SevUser` and `GET /ContactCustomFieldSetting` report and whether the company name carries the trial marker,
  and with `--invoice-number <number>` (repeatable) reads `GET /Invoice` with the `invoiceNumber` filter after the
  identity check and prints per number the count and, per invoice, the exact match, type and status (billing spec,
  Q19);
  `just contract-sevdesk` runs the `contract` tests against the trial, skipping them once the trial expired;
  `just sevdesk-spike` ([`scripts/sevdesk_spike.py`](../scripts/sevdesk_spike.py), not in the image) walks the
  trial step by step. The trial recipes load the trial's env file and refuse (`scripts/sevdesk_trial_env.sh`) a
  shell that has `SEVDESK__*` variables of its own, in any letter case, and an env file inside the repository or
  any other git work tree (symlinks resolved) or with whitespace in its path; `.gitignore` keeps out any `*.env`
  file. The spike's exchanges go through the `Recorder` (`recording.py`), which scrubs them into fixtures under
  `tests/fixtures/sevdesk/<run id>/` once the identity check passed.

## Housekeeping worker

A dedicated worker ([`app/workers/housekeeping.py`](../app/workers/housekeeping.py), the `worker`
service in `compose.yml`) runs every pass in `PASSES` every `HOUSEKEEPING_INTERVAL` (30 s), each in
its own transaction:

- **Expired sessions** and **expired one-time tokens** - `delete_expired_sessions` and
  `delete_expired_action_tokens` in
  [`app/services/auth/housekeeping.py`](../app/services/auth/housekeeping.py) delete rows whose
  `expires_at` lies more than `RETENTION_AFTER_EXPIRY` (30 days) in the past - live, revoked,
  rotated, used or invalidated alike. Each pass deletes one `SKIP LOCKED` batch of at most
  `DELETE_BATCH_LIMIT` rows per cycle, oldest first, and writes no audit row: the history stays in
  `auth_audit_log`.
- **Finished jobs** - `delete_finished_jobs` in
  [`app/services/jobs/housekeeping.py`](../app/services/jobs/housekeeping.py) deletes `succeeded` jobs
  `SUCCEEDED_RETENTION` (30 days) and `failed` jobs `FAILED_RETENTION` (90 days) after their `finished_at`, by the
  database's clock, in the same kind of batch; a `pending` or `running` job is never touched
  ([calendar-categories spec](specs/calendar-categories.md), decision H).

Every cycle logs exactly one `housekeeping_cycle` line (`sessions_deleted`, `action_tokens_deleted`,
`jobs_deleted`, `duration_ms`), then beats for `/health` under `WorkerName.HOUSEKEEPING`, which
`GET /health/workers` reads; a failing pass marks the beat `DEGRADED` and leaves the other passes
alone. Design details: [`bot-decoupling.md`](specs/bot-decoupling.md#housekeeping-worker).

## Jobs worker

A second worker ([`app/workers/jobs.py`](../app/workers/jobs.py), the `jobs` service in `compose.yml`,
`just worker-jobs` locally) works the knotum API's own job queue in `system.job`, one job at a time
([calendar-categories spec](specs/calendar-categories.md), decisions F and G;
[ADR 0011](decisions/0011-integration-jobs-and-graph-notifications.md)):

- **The loop.** `run_once` claims one due job, runs the handler of its kind from `HANDLERS` under
  `HANDLER_TIMEOUT` (8 min, below the 10 min `JOB_LEASE`) and records the outcome: `succeed`, or `fail` with the
  exception's class and integer `status` as `last_error` and its `retry_after` in whole seconds - the worker's own
  cut-off as `HandlerTimeout`, also when the handler swallows it. After a job it looks again at once; idle, every
  `POLL_INTERVAL` (5 s). Each queue call commits in its own transaction under `QUEUE_CALL_TIMEOUT` (30 s), apart from
  what the handler writes. `HANDLERS` holds `calendar.tag_event` (`tag_event`), `calendar.sync` (`sync`),
  `calendar.ensure_mailbox` (`ensure_mailbox`), `calendar.renew_subscription` (`renew_subscription`),
  `billing.import_calendar` (`import_calendar_job`), `billing.mark_cancelled_category` (`mark_cancelled_category`)
  and `billing.refresh_invoices` (`refresh_invoices_job`, see [Billing](#billing)); a kind without a handler waits. A
  handler never blocks the event loop, lets `CancelledError` propagate and is safe to repeat (the `Handler` protocol
  in `app/services/jobs/handler.py`, beside `HANDLER_TIMEOUT`, which a handler that stops in time counts on).
- **Start.** Once its beat task runs and before its first claim, the worker stores `calendar.ensure_mailbox` for
  every mailbox, active or not, in one transaction under `QUEUE_CALL_TIMEOUT` - one statement per `ENQUEUE_CHUNK`
  (1000) mailboxes (`store_start_jobs`, `ensure_every_mailbox`): a subscription that ran out while the worker was down
  is created again, and a slow database at the start never makes the first beat late. One pending job per mailbox
  (decision C), so a restart while those jobs wait stores nothing new. In the same transaction it stores
  `billing.import_calendar` while `GRAPH__MAILBOX` and `GRAPH__CALENDAR_NAME` are set (`store_import`), due at once: an
  import chain a database error ended starts again; and `billing.refresh_invoices` while `SEVDESK__TOKEN` is set outside
  `SEVDESK__MODE=fake` (`store_refresh`), due at the next `REFRESH_AT` - a pending one keeps an earlier time, so a
  restart reads nothing early. A failing call is logged as
  `jobs_start_jobs_failed` by its class, degrades no beat, and the loop starts all the same - the mailbox routes and
  the lifecycle notifications store the job too.
- **Unknown kind** (decision G): a job whose kind has no handler is deferred by `RETRY_CAP` (1 h), its attempt
  taken back, and logged as `job_kind_unknown`.
- **Failed for good.** A job that becomes `failed` - its last attempt failed, or a claim finished it after its
  lease - goes to `report_failed`, which logs `job_failed` and, with `ALERTS__DISCORD_WEBHOOK_URL` set, posts the
  job's kind, id, attempts and error label once through `post_alert`, within `ALERT_DEADLINE` (decision I). It
  never raises: a failing post is logged as `job_report_failed` by its class and changes nothing about the job or
  the beat.
- **Reported findings.** A handler that succeeds with a finding returns its label instead of `None` (decision P:
  `ExceptionCategoryChanged`, `ExceptionCategoryUnchecked`; the sync's `UnusableEventIds`; billing's import
  `CalendarImportFailing`). The worker records the
  success first, then `report_finding` logs `job_reported` and posts `knotum API job reported: <kind> <id> (<label>)`
  once, through the same guarded path and deadline as `report_failed` - also when another claim holds the job by then,
  since that run finds the effect and reports nothing. A label must fully match `REPORT_LABEL` (one ASCII word, a
  capital first, at most 64 letters); any other text is logged as `job_label_refused` - job id and kind, never the
  text - and not posted, and the job still succeeds. The worker stays the one place that posts an alert, and an alert
  carries a job's kind, id and a label, nothing of the calendar (ADR 0011, point 7). A report is at most once: a stop,
  a crash, a `HandlerTimeout` or a `succeed` that fails between the handler's write and the report leaves it
  unreported, and the job's next run finds the effect and reports nothing.
- **Health.** A task of its own beats under `WorkerName.JOBS` every `BEAT_INTERVAL` (15 s), fresh for
  `HEARTBEAT_FRESH_FOR` (45 s). It is independent of a handler that awaits, however long it runs, and relies on
  handlers never blocking the loop. Only a failing claim, `succeed`, `fail` or `defer` - a hanging one included -
  marks the beat `DEGRADED`; the next clean cycle clears it, and a failing handler never does. `/health` counts both
  workers: without a fresh `jobs` beat - locally, whenever `just worker-jobs` does not run - it is unhealthy. A beat
  task that ends on its own stops the worker (`jobs_beat_stopped`).
- **Watchdog.** The loop stamps its progress at the start of every cycle, after the claim, once the outcome of a job
  that is reported - failed, or succeeded with a label - is recorded, before its report, which `ALERT_DEADLINE`
  (20 s, below `STALL_MARGIN`) bounds in total, and after every job. When no stamp came for longer than
  `HANDLER_TIMEOUT` plus `STALL_MARGIN` (1 min) - a handler that ignores cancellation, say - the beat task logs `jobs_loop_stalled` and ends the process with `os._exit(1)`; compose starts it
  again and the job is claimed again after its lease. A stall never degrades the beat: that would take the API down
  with it.
- **Logs.** A line names a job by its id and kind; a handler's message, its traceback and the payload are never
  logged. While a handler runs, structlog's context variables carry the job's id (`job_id`) into its lines - bound in
  the handler's own task, so it never reaches the worker's lines.
- **Stop.** On SIGTERM or SIGINT the worker takes no new job, cancels the running handler and defers its job to be
  due at once, the attempt taken back; then the beat ends and the database is disposed.

## CRM

The CRM is the **system of record** for who exists and how people relate
([ADR 0007](decisions/0007-crm-system-of-record.md)): `core` holds the intended state; what is true in
Discord is the bot's to track ([ADR 0009](decisions/0009-bot-owns-its-discord-workflows.md)). The CRM
imports nothing but `app.core`, the shared API vocabulary and itself, and a CRM write is validated against
CRM rules only, never against Discord state. The full design is in the [CRM API spec](specs/crm-api.md).

- **Route form.** A polymorphic read side (`GET /parties`, `GET /parties/{party_id}`, whose
  `PartyDetail` is a discriminated union of `PersonDetail` and `CompanyDetail`) and a typed write
  side (`/persons`, `/companies`) over one ID space. Roles are idempotent singletons
  (`PUT` / `DELETE /persons/{party_id}/student|tutor`), contact infos owned children with their own
  ID, relations associations addressed by their natural key
  (`/parties/{party_id}/relations/{type}/{to_party_id}`). Every route has exactly one target party.
- **Aggregate root.** `Party` is the root: every write inside the aggregate ends with `saved(...)`, which moves
  `party.updated_at` - the one change signal consumers get ([Change signals](#change-signals)) - and a relation
  touches both parties. A request that changes nothing (an empty `PATCH`, a repeated `PUT`) is not a write. Taking a
  role away takes the `tutor_of` it anchored along (`remove_tutor_role` and `remove_student_role` in `roles.py`);
  every write of a `tutor_of` - its `PUT` and `DELETE` and a role removal - first locks both parties in ID order, so
  no `tutor_of` slips in beside a removal and no two of these writes deadlock - but for two rare races, documented
  in `_lock_pair` and `_lock_with_tutor_of`.
- **One loading path.** Async SQLAlchemy cannot lazy-load, so `PARTY_GRAPH` in `parties.py` names
  everything a representation may touch, `load_party` applies it with `populate_existing`, and every
  write returns through it. A `from_model` mapper touches only what `PARTY_GRAPH` loads.
- **Frontends pull.** The CRM knows none of its consumers. The bot, the portal and operator tools read it
  through its routes, learn what changed from `updated_at` ([Change signals](#change-signals)) and bring
  their own state in line; no CRM write waits for them or asks them first.
- **Uniqueness by constraint.** Subject titles (`uq_subject_title_lower`) and contact infos
  (`uq_contact_info`) are decided by the database: the change is made and flushed *inside* a
  SAVEPOINT and an `IntegrityError` becomes the domain error (`_unique_title`,
  `_unique_per_party`). `begin_nested()` flushes pending state first, so a change made before it
  would fail in the enclosing transaction.
- **Errors.** A missing thing named in the path is a 404, one referenced in the body a 422; what
  needs no database is checked by the request model. The catalog is closed at 15 classes in
  `app/services/crm/errors.py`, each pinned per route by `tests/api/test_route_contract.py`.
- **Personal data stays out of logs.** Validation and domain messages never repeat a name or a
  contact value, text Postgres cannot store is rejected by the request models
  (`require_storable_text`), and the engine runs with `hide_parameters=True`.
- **Deleting a party** is refused (`party_in_use`) while a row of `EXTERNAL_LINKS` names it: an active
  Discord link, another `ext` link, or a billing row: a lesson or a rate, a lesson it pays for, its mark as billed
  by hand, a calendar alias naming it, an invoice it receives or a charge naming it - a deactivated Discord link goes with the party. The `ext` foreign keys
  into `core.party` cascade, so the guard - taken under a row lock - is what keeps external systems from being
  orphaned; the billing ones are `RESTRICT`, and the guard answers 409 before the database refuses. The CRM reads
  these tables there and nowhere else.
- **Commit before the response.** The CRM routes use `DBSession`, whose `scope="function"` ends the
  request transaction before the response is sent: a failing commit is a 500, not a 201.

## Billing

Lessons are central data: the knotum API knows which lessons took place, for whom and how long. The full design is in the
[billing spec](specs/billing.md); the routes live under `/api/v1/billing` (tag `billing`), reads need `billing:read`,
writes `billing:write`, and the payment-request lookup `billing:payment:read` - an `application` grant of the
payment page's client, in no role and never vouched.

- **A lesson's life.** A lesson starts `planned`; the tick (`PATCH /billing/lessons/{lesson_id}`, `status: held`) makes
  it billable. Entering a status sets its default `billable` - only `held` is billable by itself, a `cancelled` one only
  after the maintainer switches it on - and a `billable` sent along wins; `billable` on a `planned` or `not_held` lesson
  is `lesson_not_billable` (`billable_after` in `lessons.py`), so `ck_lesson_billable_status` never answers. A `PATCH`
  locks the lesson first. A lesson is `held` only from `HELD_WINDOW` (30 minutes) before its start (decision AO): `POST`
  and `PATCH` pass the request's time as `now`, and `require_started` answers a write that would leave a later lesson
  `held` with `lesson_not_started` before anything is stored or charged; the cancellation route, the import,
  `assign_event` and `seed-demo` pass none. `is_holdable` is that one comparison: `holdable` on `GET /billing/lessons`
  filters by it and the quote answers it, both at the request's time, so no client knows the window.
- **Cancellations.** `PUT /billing/lessons/{lesson_id}/cancellation` records who cancelled, when and through which
  channel, and an optional closed `reason` only on a `cancelled` lesson, with the status and `billable` in one write
  (`record_cancellation` in `lessons.py`); `billable` is only what is sent. `CancellationRequest` checks the table of
  kinds, `ck_lesson_cancellation` and `ck_lesson_cancellation_reason` the same in the database. A `PATCH` that
  changes the status clears the details (`CANCELLATION_DETAILS`); `minutes_before` and the 24-hour suggestion
  (`suggestion`: `notice` against `LATE_NOTICE_MINUTES`, `suggest_billable`) are computed on read and by the
  preview, which stores nothing; no write reads the suggestion. A recorded `cancelled` lesson with an occurrence stores
  `billing.mark_cancelled_category` (`MARK_CANCELLED_CATEGORY`, one pending job per lesson) in the same transaction -
  billing's one write to the lesson calendar (decision AD). Its handler (`mark_cancelled_category` in `jobs.py`) reads
  the lesson in a session closed before Graph, stops if it is no longer `cancelled` or has no occurrence, reads the
  event's categories and stops if the event is gone or carries `Abgesagt` (`carries_category`), else sends the
  categories it read plus `Abgesagt` once; a repeat reads again, so it never writes twice; after the write it keeps a
  cancellation taken back meanwhile from being read as new (`abgesagt_written`); in `dry_run` it only logs the planned
  write by the lesson's id. Nothing removes the category.
- **No delete route.** "Remove" is `not_held`; a lesson keeps its history.
- **Times** are stored in UTC and filtered and billed by days in `Europe/Berlin`: `berlin.py` is the one home of
  `BILLING_TIME_ZONE`, `berlin_day` and `berlin_midnight`, pure, for the builders and the lesson services alike.
  `from` and `to` of `GET /billing/lessons` are Berlin days, both included.
- **Uniqueness by constraint.** One lesson per student and start (`uq_lesson_student_start`), translated to
  `lesson_already_exists` inside a SAVEPOINT (`_unique_start`), as the CRM does.
- **Rates.** A student's own rate holds from its day (`valid_from`) until the next one's
  (`/billing/students/{party_id}/rates`). `PUT` on a day is an upsert in one statement (`put_rate` in `rates.py`):
  the same amount and note write nothing, another amount replaces it. Rule G lives in `require_quarter_hour_rate`,
  for a student's rate and a lesson's own alike, so `rate_not_quarter_hour` answers before the database's CHECK.
  Listing and removing need only the party, so a former student's rates stay readable and removable; setting one
  needs the student role.
- **Payers.** Who pays is the CRM's answer (`resolve_payer` in `app/services/crm/payers.py`): the one party with
  `pays_for` to the student - a company included - or the student itself; several are ambiguous. A lesson stores
  that payer when it becomes billable (`_resolves_payer` in `lessons.py`, `lesson_payer` in `payers.py`), and again
  when a billable lesson changes its student or its Berlin day; it keeps it through every other edit, so a later
  change of `pays_for` leaves it as it was until `POST /billing/lessons/{lesson_id}/resolve-payer`. A lesson that is
  not billable has no payer, and neither has one ticked while its student had several - the tick is never refused.
  The resolved payer is held (`hold_party`) before the lesson names it; one deleted meanwhile took its `pays_for`
  along, and the CRM is asked again.
  `GET /billing/students/{party_id}/payer` answers the payer of today, whether it has a sevDesk contact and whether
  it is billed by hand.
- **sevDesk contacts and manual billing.** `PUT`/`DELETE /billing/parties/{party_id}/sevdesk-contact` and
  `.../manual-billing`, idempotent. `payers.py` is the one writer of `ext.sevdesk_contact` (architecture test): a
  contact id is stored as given, nothing is looked up in sevDesk, and one `INSERT ... ON CONFLICT DO NOTHING`
  decides a link, so a contact linked elsewhere is `sevdesk_contact_already_linked` also for racing requests. A
  contact id is accepted only in its canonical form (a positive integer without leading zeros), so one contact
  cannot be linked twice under two spellings. A payer with an open credit account cannot be marked as billed by hand
  (`prepaid_account_already_open`); the `DELETE` is never refused.
- **Party locks.** Every billing write holds each party it names - the student, the payer, the party of a link or
  a mark - with `hold_party` (`locks.py`, `FOR KEY SHARE`) before it writes, so a concurrent party delete either
  makes it wait and find no party (a domain error) or waits for it and answers `party_in_use`, never a 500. The
  lock blocks nothing else: neither another billing write nor any other CRM write on the party. The two writes that
  exclude each other, the manual mark and the opening of a credit account, take `lock_payer_mode` instead (`FOR NO KEY
  UPDATE`): they take turns with each other and with the CRM's writes on that party, and still with no `hold_party`.
- **Reading the CRM.** Whether a party is a student is read through the CRM's `load_party` (`require_student` in
  `students.py`): a party without the student role is `unknown_student`; a party in a path that does not exist is the
  CRM's `party_not_found`, one named in a body `unknown_student`.
- **Calendar rules.** `calendar_rules.py` decides what an occurrence of the lesson calendar is - a `planned` or
  `cancelled` lesson of one student, or no lesson with its reason - by the spec's table, first match wins
  (`propose`). It is pure: it takes plain data (`Occurrence`, `Roster`), imports only an allowlist of the standard
  library and reads no clock (architecture test in `tests/test_architecture.py`), and holds the match
  tokens (`mit`, `Kennenlern`, `Telefon`, `Abgesagt`). Durations are measured between instants, so a lesson across
  a clock change keeps its minutes; one longer than a day (`MAX_LESSON_DURATION`, the bound of the lesson routes) is
  `duration`. A location is a phone number when, stripped, it is an optional leading `+` followed only by digits,
  spaces and `/ ( ) -`, with 5 to 15 digits (`is_phone_number`); letters - a room, an address, Teams - never make
  one. A name matches through an alias first - only one that names a student of the roster - then exactly, then as
  the one student whose name tokens contain all of its at least two tokens (`match_name`), after `normalize_name`;
  several candidates are ambiguous, and a name that normalises to nothing matches nobody. It logs nothing and keeps
  titles out of `repr`.
- **Calendar aliases.** `GET`/`POST /billing/calendar/aliases`, `DELETE .../{alias_id}` (`calendar_aliases.py`):
  `POST` takes the name as written and stores it normalised, so every spelling that normalises alike is
  `calendar_alias_already_exists` - one `INSERT ... ON CONFLICT DO NOTHING` decides, racing requests included. A
  name with nothing left once normalised is a `422`; the student is held `FOR KEY SHARE` first
  (`require_named_student`).
- **Calendar import.** `POST /billing/calendar/import` (`import_calendar` in `calendar.py`) reads a range of at most
  92 Berlin days (`MAX_IMPORT_DAYS`, checked by `CalendarImportRequest`) through the Graph client and answers with
  counts only. The read comes first, outside any lock and before any statement: every integration error of it is
  logged by its class and status and becomes `calendar_unavailable` (`502`), with no row written - the endpoint names
  no integration error (architecture test). Then a transaction-level advisory lock serializes the import with assign
  and dismiss, so overlapping imports wait for each other. Each occurrence is upserted by Graph's `id` into
  `billing.calendar_event`, a snapshot of start, end, cancellation and subject; one without a lesson gets
  `propose`'s result - a lesson linked by `lesson.calendar_event_id`, or its reason; a tentative appointment (Graph's
  `showAs`, `ShowAs` in `app/integrations/graph/models.py`) is no lesson until an import reads it busy. When in doubt
  the import flags `changed` and changes nothing: an occurrence with a lesson is judged by `propose` again at every
  import, and only while it still gives this student and this subject does an untouched lesson - `planned`, no note, no
  own rate, no charge history (a voided charge included), at the start and length of its occurrence as last seen,
  which was not cancelled -
  follow a change; an untouched lesson that has not
  started goes with its vanished occurrence, whatever the title said (decision AF). Any other difference is flagged, a
  vanishing once (`vanished`): an untouched lesson that started stays, unconfirmed, and shows its calendar state; a
  `not_held` lesson's occurrence is only marked `vanished`, not `changed`; a lesson that outlived its appointment is not
  removed. Vanished occurrences are handled first, and a create or a follow whose start another lesson still holds is
  tried again after the rest (`_LessonWrite`), so one import can free a start and take it; what stays blocked is flagged.
  A dismiss or an assignment acknowledges a "no lesson" answer of the rules and a change already seen, until
  start, end, cancellation, subject, the no-lesson reason (`reason`, kept for an occurrence with a lesson too) or
  presence changes again. A title naming another student or subject - by the rules' answer, or by its name where the
  rules stop before it (`_named`; the subject only of a lesson title, not of a phone call, an all-day entry, a tentative
  appointment or a first meeting) - is never acknowledged: flagged at every import until the lesson, the title or an
  alias settles it, then cleared by a dismiss. A name that matches nobody or several cannot be compared, as no name is
  kept. A difference in the
  cancellation alone, toward a lesson that is already `cancelled`, is no difference (`_agrees`: billing's `Abgesagt`
  write does not flag its own lesson); a `planned` or `held` lesson whose occurrence is cancelled - a
  cancellation taken back - never follows it and is flagged at every import unless dismissed after it (`update_lesson` clears `dismissed`
  and stores the occurrence as cancelled when it takes a cancellation back, so an earlier assignment or dismiss does not
  silence it and an `Abgesagt` no import has seen is no new cancellation; without the category the calendar agrees). An
  occurrence that could not get its lesson - its student has one at that start - stays flagged and is not proposed
  again; a student who lost the role is `unmatched`. A title with a NUL character is read as no title. The roster is
  read through the CRM's `list_parties`. `GET /billing/calendar/events` lists the occurrences that wait or are flagged,
  each with the appointment's length as a lesson's minutes (`appointment_minutes` over the rules' `lesson_minutes`,
  `null` for an all-day entry) and its lesson's student's name, read once per page through `display_names`;
  `.../{event_id}/assign` creates the lesson (optionally storing an alias) and `.../{event_id}/dismiss` takes an
  occurrence off the list. PD13: `title_name` is kept only for the reasons that wait for an assignment
  (`ck_calendar_event_title_name`) and is cleared on assign and dismiss; occurrences without a lesson are deleted 90
  Berlin days after their start, with the next import. No log line holds a title or a name.
- **The import as a job.** `billing.import_calendar` (`import_calendar_job` in `jobs.py`, decision AE) imports 28
  Berlin days back to 63 ahead (`IMPORT_DAYS_BEFORE`, `IMPORT_DAYS_AFTER`) on its own session and, in the
  transaction of its result, stores its successor `IMPORT_INTERVAL` (15 min) later under the fixed key
  `lesson-calendar`: one pending import at a time. A calendar that cannot be read is no failed job: the failure's
  code goes into `billing.sync_state` in a session of its own, the successor is stored, and an outage's first failing
  run returns the finding `CalendarImportFailing` (at most once: a crash before the post loses it). A
  database error raises and the queue retries it; the worker's next start stores the import again. Without
  `GRAPH__MAILBOX` and `GRAPH__CALENDAR_NAME` the start stores none and a stored one ends without a successor.
- **The scheduled refresh.** `billing.refresh_invoices` (`refresh_invoices_job` in `jobs.py`, decision AH, ADR 0013)
  reads sevDesk once a day: due at `REFRESH_AT` (09:00 Berlin wall time), it connects once - the identity check - and
  refreshes up to `REFRESH_BATCH` (50) invoices through `refresh_invoice`, each in a transaction of its own: those
  `created`, or `issued` and not `paid`, with no attempt since the last `REFRESH_AT`, never tried first, then by
  `refresh_attempted_at`. A `404` flags `sevdesk_missing`, any other failure of one invoice - a read that fails or cannot be stored - stores
  only the attempt, and the run goes on;
  it never reconciles, discards, marks cancelled or voids (PD7). Like the route's refresh it posts an issued top-up's
  credit once (M23), as the application named `billing.refresh_invoices`. It stops taking invoices `REFRESH_TIME_LEFT` (3 min)
  before `HANDLER_TIMEOUT` and, in its last transaction, records the run (`RefreshCounts`) in `billing.sync_state` and
  stores its successor under the fixed key `invoice-refresh`: at once while due invoices are left, else at the next
  `REFRESH_AT`, across a change of daylight saving time too - the queue keeps no schedule. Only a failed identity
  check, or a run in which every invoice it tried failed, fails the run (`sevdesk_refused` or
  `sevdesk_unavailable` in `sync_state`), and an outage's first failing run returns the finding
  `InvoiceRefreshFailing`. Without `SEVDESK__TOKEN`, or in `SEVDESK__MODE=fake`, the start stores none and a stored
  one ends without a successor.
- **Charges and open lessons.** A charge (`billing.lesson_charge`) is the frozen price of one lesson on an invoice
  position (`billing.invoice`, decision O) - minutes, rate, amount, description and part name as sent - or on a credit
  account (`prepaid_account_id`, SFP-1b); `ck_lesson_charge_target` holds exactly one of the two. "Billed" is derived
  and never stored: a lesson is billed while it has an active charge (`voided_at` NULL), and `uq_lesson_charge_active`
  allows one at most, on whatever path. A correction voids and books anew, a voided charge frees the lesson, and no
  charge is ever deleted. `lesson_charge.lesson_id` is `RESTRICT`, so a lesson with charge history stays, and the import
  treats such a lesson as touched (`with_charge_history`). A lesson with an active charge on an invoice cannot be
  edited: `update_lesson` (behind `PATCH /billing/lessons/{lesson_id}` and the cancellation route) and
  `resolve_lesson_payer` (both in `lessons.py`) check it after locking the lesson `FOR UPDATE` (`require_not_charged`)
  and answer `lesson_charged`. A charge's insert takes `FOR KEY SHARE` on its lesson, so none appears between the check
  and the write. `GET /billing/billable-lessons` (`list_billable_lessons` in `invoices.py`) pages the open lessons by
  start: billable, ended and without an active charge (`is_open`), filtered by the stored `payer_id` and by a repeatable
  `lesson_id` (at most `MAX_PAGE_LIMIT` ids, a block's rows - one without a payer too). Each comes as its lesson read:
  `route_lesson` in `payers.py` answers `prepaid` when the window of the stored payer's open credit account holds the
  lesson's Berlin day (decision S), else `manual` when the stored payer is billed by hand (PD5), else `invoice`; the
  marks it reads come from `route_marks` beside it (`manual_payers`, `prepaid_windows`).
- **Prices on the reads.** Every `LessonResponse` - the lesson routes, the calendar assignment and the open lessons - is
  built by `lesson_reads` in `lessons.py` at a fixed number of statements per page: occurrences, the names of the
  students and stored payers (`display_names`), the students' rates (`student_rates` in `rates.py`), the payers' route
  marks (`route_marks`: the manual marks and the open accounts' windows) and the active charges with their frozen price
  (`active_charges`). A lesson with an active charge shows the charge's rate, source and amount (decisions F and O,
  money rule 2); every other lesson is priced by `builder.price` - `amount_cents` over `resolve_rate`, the function
  `build_invoice` prices a position with - at the request's time and `BILLING__DEFAULT_RATE_CENTS_PER_HOUR` (decision
  AL). The read carries `rate_cents_per_hour` with its `rate_source` and `amount_cents`, the lesson's own rate apart as
  `own_rate_cents_per_hour` - what the writes' `rate_cents_per_hour` sets -, the route - the path the lesson takes while
  it has no active charge; a charged lesson's `invoice_id` or `prepaid_account_id` says where it was billed - and the
  active charge's `invoice_id` or `prepaid_account_id`. `POST /billing/lessons/quote` (`quote_lesson`, `billing:read`)
  prices a lesson not yet added the same way, with the payer the CRM resolves now, its route and whether it could be
  ticked now (`holdable`) - with `lesson_id`, what `update_lesson` would leave that lesson at, by the write's own rules
  (`_reprices`, `price_after_edit` in `prepaid.py`); the cancellation preview takes the lesson read's amount. None of
  them stores anything or calls sevDesk. `GET /billing/subjects` pages the labels of `linked_parts`, which
  the preview checks `subject_without_part` against.
- **Subjects and their parts.** `subject_parts.py` is the one writer of `billing.subject_part`, the link of a CRM
  subject to its sevDesk part in one sevDesk account ([ADR 0014](decisions/0014-subject-parts-are-data.md)).
  `linked_parts` is the one place a label gets a part: by a linked subject's exact title, in one account. `GET
  /billing/subject-parts` lists every CRM subject, linked or not; `PUT` and `DELETE .../{subject_id}` hold the subject's
  row (`FOR NO KEY UPDATE`), so two writes of one link run one after the other. The `PUT` reads the account's parts
  first (`sevdesk_part_unknown`) and compares the link with the one the caller saw (`subject_part_changed`). `GET
  /billing/sevdesk-parts` reads the account's parts and stores nothing.
- **Sync status.** `billing.sync_state` holds per source - `calendar_import`, `invoice_refresh` - the last success,
  the last run, the failing run's code (`SyncFailure`) and the last success's counts (decision AJ); `record_sync` is its
  one writer, called by the import job and the refresh job for every configured run and by `POST
  /billing/calendar/import` for a success (a failing
  route run rolls back and records nothing); a run that started before the recorded success changes nothing.
  `GET /billing/sync-status` answers both sources, one that never ran with `null` times; no message, id or name.
- **The planned invoice.** `build_invoice` in `builder.py` plans one payer's selection from plain data and a moment the
  caller passes (`as_of`), with Berlin days from `berlin.py`: one position per lesson, priced by `price` -
  `resolve_rate` (the lesson's own rate, the student's valid on the lesson's Berlin day, the default) and `amount_cents`
  in `money.py` -, its description from `texts.py` with the Berlin start and end, the child's first name only when the
  invoice holds several children; the delivery days and the invoice date are Berlin days. It reads no session, no
  integration and no clock; the golden scenarios of `tests/billing/scenarios/` pin its output.
- **sevDesk for billing.** `get_sevdesk` in `app/api/v1/billing/params.py` is the one place the billing services get
  sevDesk, through `sevdesk_connect` in `sevdesk.py`: the fake client in `SEVDESK__MODE=fake`, else the real one,
  which refuses without a token - so a missing token selects nothing - and confirms the account on every connect.
  `sevdesk_account_id` answers the account whose subject links count: `SEVDESK__EXPECTED_ACCOUNT_ID`, or
  `FAKE_ACCOUNT_ID` in the fake mode; the creates take the account their client confirmed. `translated` is the one
  mapping of "Errors from an integration": a refusal (`IntegrationRefusedError`, the identity check's included) is
  `sevdesk_refused`, every other integration error of a read `sevdesk_unavailable` (`502`, `UpstreamError`); the log
  line holds the error's class and status only. No endpoint names an integration error (architecture test).
- **Invoice preview.** `POST /billing/invoices/preview` (`preview_invoice` in `preview.py`, `billing:read`) takes the
  ids of one payer's lessons (1 to 100, each once) and stores nothing. Lessons of two stored payers are `mixed_payers`,
  an unknown id `lesson_not_found`. It reports every blocker of the closed list at once (`PreviewBlocker`:
  `lesson_not_open`, `lesson_not_ended`, `payer_ambiguous` - the CRM resolves several payers now -, `payer_missing`,
  `no_sevdesk_contact`, `manual_payer`, `prepaid_payer`, `subject_without_part`), each with its lessons, and the warning
  `payer_changed` (`PreviewWarning`: a stored payer the CRM no longer resolves), which blocks nothing. It shares its
  rules with the billable-lessons list: `active_charge` and `lesson_end`, the predicates of `is_open`, split into
  `lesson_not_open` and `lesson_not_ended`, and `route_lesson` for `manual_payer` and `prepaid_payer`. Only without a
  blocker does it read sevDesk - the parts, for their names (PD4); a configured part sevDesk does not list is
  `sevdesk_unavailable` - and plan the invoice with `build_invoice` at the request's time; its `fingerprint` (SHA-256
  over the canonical JSON of `FINGERPRINT_VERSION`, the payer, its sevDesk contact id and the whole `PlannedInvoice`) is
  what the create will compare (PD2). A blocked preview has no invoice and no fingerprint.
- **Invoice create.** `POST /billing/invoices` (`create_invoice` in `invoice_create.py`, `billing:write`) is the one
  billing endpoint that takes the `Database` (`BillingDatabase` in `params.py`, architecture test) instead of the
  request's session, as ADR 0010 asks. Before anything is stored it refuses (`sevdesk_refused`) a client that could not
  send the draft - no `SEVDESK__HOUR_UNIT_ID` or `SEVDESK__CONTACT_PERSON_ID` - and the fake client on a database that
  is not local (`local_host_class`), whose drafts exist only in memory. Then a first session locks the lessons (`FOR
  UPDATE`, in id order) - one with an active charge is `lesson_charged` -, repeats the preview on one sevDesk client - a
  blocker is `invoice_blocked`, a fingerprint that differs `preview_outdated` - and commits a `pending` invoice with one
  charge per position. Then `saveInvoice` leaves once, never repeated; the draft's request (`invoice_draft`) sets no
  `customerInternalNote` (decision R) and names each position by its part's name (PD4). A second session stores the
  outcome only on a row still `pending` - a saved draft that a row resolved meanwhile does not hold is logged as an
  error (`invoice_create_draft_unbound`): `failed`, its charges voided, for a `4xx` or a refusal before sending,
  `created` with the read-back for a `2xx`, else `unknown` with the charges kept. The read-back sets `drift` unless
  sevDesk holds as many positions as were sent and its `sumGross`, its `sumNet`, the gross sum of its positions and the
  local total agree to the cent; a read-back that fails sets it too. In `dry_run` the create answers `200` with the
  `PlannedDraft` - the planned invoice and the request - and stores and sends nothing (PD10); a `201` carries the invoice's `Location`. `GET
  /billing/invoices`, `GET /billing/invoices/summary` and `GET /billing/invoices/{invoice_id}` (`invoices.py`,
  `billing:read`) read the stored invoices, newest invoice date first, then by creation and id. Every invoice response
  selects `display_state_expression` and `open_cents_expression` (`payment_state.py`) with the Berlin day as a bound
  parameter, so the display state is derived in one SQL `case` and never stored; the list's `view` filter (`in_view`),
  the summary's counts per view and its open sum select the same expression in one statement, so a view, its count and
  its sum cannot drift apart. `q` matches the sevDesk number or the payer through the CRM's `party_ids_matching`; the
  payer's and the students' names come from `display_names` in one statement, and `lesson_count` is a correlated count,
  so a page costs a fixed number of statements. The detail adds the charges as positions - voided ones included - and a
  history derived from stored columns only.
- **Invoice actions.** `POST /billing/invoices/{invoice_id}/reconcile`, `.../refresh`, `.../discard`,
  `.../mark-cancelled` and `.../accept-sevdesk-amount` (`invoice_actions.py`, `billing:write`) take the request's
  session: each locks the invoice row
  `FOR UPDATE` - so two actions, and the create's outcome, run one after the other - reads sevDesk under the lock and
  decides in the request's transaction; `accept-sevdesk-amount` alone reads sevDesk first and locks after its read,
  then reads the row again. None locks a lesson. A read that fails or is incomplete is
  `sevdesk_unavailable` and changes nothing; an action that does not fit the state is `invoice_state` (`409`). Reconcile
  (`pending` or `unknown`) reads the invoices of the contact frozen on the invoice whole: candidates are `RE` invoices of any
  status no invoice row names, created by sevDesk at most `CANDIDATE_LEAD` (five minutes) before the row; one whose
  `sumGross`, `sumNet` and positions (quantity, price, description) equal the charges binds it `created`, none at all
  makes it `failed` and voids its charges, anything else leaves it and answers the candidates (`Reconciled`). A `pending` row younger than
  `RECONCILE_GRACE` - the transport's timeout for each of the create's `CREATE_CALLS` sevDesk calls, plus one minute -
  and an `unknown` row younger than `UNKNOWN_RECONCILE_GRACE` (15 minutes) are `invoice_reconcile_too_early`, both from
  the row's insert on the database clock. Refresh (`created` or `issued`) stores status, number and `sumGross` and the
  payment state (`payment_read`: `paidAmount`, `sumGross`, `payDate`, `due_on` as `invoiceDate` plus `timeToPay` Berlin days,
  plus 14 while it reads `null`, and `sendDate`; an issued invoice's read without date, gross sum or paid amount is
  `sevdesk_unavailable` and stores nothing, a draft's stores no payment state), turns a draft with status 200 or more
  `issued`, sets `drift` when `sumGross`, `sumNet` or the positions differ and answers the differences
  (`InvoiceDifference`); it never touches a charge, and a `404` stores only `sevdesk_missing`, which the next successful read clears; both move
  `refresh_attempted_at`, a failed route read rolls back with the request. Discard (`created`) voids only after sevDesk's `404`;
  mark-cancelled (`issued`) only when the frozen contact's whole list holds exactly one `SR` whose `origin` is the
  invoice and whose `sumGross` negates the original's - the one action that changes an issued invoice's charges (money
  rule 4), and a top-up's credit, which it voids (`void_topup_credit`; on a closed account `prepaid_account_closed`).
- **Payer blocks and deferrals.** `GET /billing/billable-payers` (`list_payer_blocks` in `blocks.py`) groups the open
  lessons (`is_open`) into one block per stored payer and route, ordered by the block's oldest lesson; a lesson without
  a stored payer forms a block under its student. A block's amounts are its lessons' reads (`lesson_reads`, so
  `builder.price`), its blockers and warnings the preview's that need no sevDesk read (`lesson_findings` in
  `preview.py`, which the preview calls too), with `linked_parts` for `subject_without_part`; the students' payers
  now come from the CRM's batch `resolve_payers`. `next_lesson_on` is the Berlin day of the earliest `planned` lesson
  not started of the block's students, `until_next_lesson` that day, at the earliest tomorrow, and `null` without a
  payer. The state follows decision AN, in this order: a route other than `invoice` is `blocked`, deferred or not; an
  active deferral (`is_active`: up to the Berlin day before `until`) makes the block `deferred`, its blockers still
  listed; a blocker makes it `blocked`; else it is `ready`. A `prepaid` block's `prepaid_account_id` is the open account
  whose window routed its lessons, carried on their reads (`routed_account_id` in `LessonRead`), `null` on the other
  routes. Every block is built before a page is cut - the filter `state` needs them all - at a fixed number of
  statements. `GET /billing/billable-payers/summary` (`block_summary`) sums the blocks by state and counts the lessons
  not confirmed yet (`lesson_filters` in `lessons.py`, as `GET /lessons` has them). `PUT`/`DELETE
  /billing/parties/{party_id}/deferral` (`put_deferral`, `delete_deferral` in `payers.py`) set, move or release a
  payer's deferral: `until` after the Berlin day of the request, else `deferral_not_after_today`; one upsert that writes
  nothing for the same day; the `DELETE` is idempotent. The row keeps the party from being deleted (`payer_deferral` in
  `EXTERNAL_LINKS`). The preview and the create never read it.
- **Credit accounts.** `billing.prepaid_account` holds a payer's credit account (decision S), `billing.prepaid_entry`
  its credits - a `topup` naming its invoice or an `adjustment` with its note (PD12); no column stores a balance.
  `POST /billing/prepaid-accounts` (`open_prepaid_account` in `prepaid.py`) opens one at balance 0 (decision U): it
  takes the insert's table lock first, as the backfill locks the table before a party, locks the payer
  (`lock_payer_mode`), refuses one billed by hand (`payer_billed_by_hand`), locks the payer's accounts
  `FOR UPDATE` and refuses an `opened_on` before the last `closed_on`
  (`prepaid_account_starts_before_last_close`); `uq_prepaid_account_payer_open` decides a second open account
  (`prepaid_account_already_open`, translated from the index in a SAVEPOINT). `GET` lists them newest `opened_on`
  first (filters `payer_id` and `low_credit`) and reads one, `PATCH` changes the default top-up and the note; each read carries the
  balance (`balance_cents`: the active entries minus the active charges, summed in SQL) and the students
  `students_paid_by` answers for the payer, at a fixed number of statements per page. `prepaid_windows` in `payers.py`
  is what `route_lesson` reads: an open account's window from `opened_on` on; a closed account routes nothing. The
  account keeps the party from being deleted (`prepaid_account` in `EXTERNAL_LINKS`).
- **Charging at the tick.** Every public write of `lessons.py` - `create_lesson`, `update_lesson`,
  `record_cancellation`, `resolve_lesson_payer` - ends with `settle_prepaid` in `prepaid.py`, pinned by the `WRITES`
  registry of `tests/db/billing/test_billing_write_services.py`; each takes a `Charging` (the default rate and the
  principal stored on the charge; `Charger` in the routes' `params.py`, the application named `billing.import_calendar`
  for the calendar import). A billable lesson that `route_lesson` routes to `prepaid` is charged to the account whose
  window routed it, at the rate `resolve_rate` gives - never refused for lack of credit. A correction voids and books
  anew: the minutes alone or another account keep the frozen rate, a new student, Berlin day or own rate (`_reprices`)
  prices afresh, and a lesson no longer due a charge has it voided; a charge on an invoice is never touched. A charge on
  a closed account is frozen like an invoice's: a write that would void, rebook or re-rate it is
  `prepaid_account_closed`, since an account closes only at balance 0 (decision S). Every account a write would charge,
  or whose charge it would void or rebook, is read `FOR KEY SHARE` and checked again before anything is written
  (`hold_accounts`), so a write racing a close (`close_prepaid_account`, `FOR UPDATE`) either commits before the close
  reads the balance or finds the account closed - a tick then charges nothing, a correction is refused; the insert is
  `ON CONFLICT DO NOTHING` on `uq_lesson_charge_active`. `POST /billing/prepaid-accounts` and `POST
  /billing/prepaid-accounts/{account_id}/settle` (`settle_account`) charge the lessons in the window that have none -
  billable, the account's payer, from `opened_on` on, locked `FOR UPDATE` in id order - and answer them as
  `charged_lesson_ids`; a closed account charges nothing. A lesson charged to an account is not open: no list, block,
  preview or create takes it.
- **Statement, adjustments and close.** `GET /billing/prepaid-accounts/{account_id}/statement` (`prepaid_statement` in
  `statement.py`) reads an account's entries and charges in one SQL statement - a `UNION ALL` ordered by day (an entry's
  `effective_on`, a charge's lesson's Berlin day), credits first, then `created_at` and `id`, with the running balance
  as a window sum that counts no voided row - and cuts them into sections at each active top-up, with the carry-over,
  the lessons per child and the remainder. The sections are cut from every row and the voided ones dropped after unless
  `include_voided`, so both views have the same sections: voided rows alone before the first top-up lead its section.
  The golden statements in `tests/billing/scenarios/statements/` pin it. `POST .../entries` (`add_adjustment`) posts an
  adjustment with its note, `POST .../entries/{entry_id}/void` (`void_adjustment`) voids one - only an adjustment: a
  top-up's credit or a lesson's charge is `prepaid_entry_not_voidable`; both hold the account `FOR KEY SHARE` like a
  tick and refuse a closed account (`prepaid_account_closed`). `POST .../close` (`close_prepaid_account`) takes the
  account `FOR UPDATE`, reads its last charged lesson, its top-ups and its balance in statements of their own after it -
  a subquery in the locking statement would read the snapshot from before the wait -, refuses a lesson charged after
  today (`prepaid_account_charged_ahead`), then a top-up in state `pending`, `created` or `unknown`, or issued
  with a credit that waits for `accept-sevdesk-amount` (`credit_waits_expression` in `payment_state.py`;
  `prepaid_account_topup_outstanding`), then any balance but 0 (`prepaid_account_not_settled`), and sets `closed_on` to
  the Berlin day - the next one if a lesson of today is charged - or to `opened_on`, if that is later; it locks no
  lesson and settles nothing, so it cannot deadlock with a tick. `ck_prepaid_account_window` holds `closed_on` on or
  after `opened_on`. `just billing-backfill` opens credit accounts from its columns `prepaid_opened_on` and
  `default_topup_cents`, with no opening balance (decision U); the lessons an opening charges it reports as a count
  (`prepaid_charges`, `count_unsettled` in a dry run).
- **Top-ups.** A top-up is an invoice of kind `topup` naming its credit account (`invoice.kind`,
  `invoice.prepaid_account_id`, `ck_invoice_topup_account`); it bills no lesson, so its positions are frozen in
  `billing.topup_position`, one per child and subject. `POST /billing/prepaid-accounts/{account_id}/topups/preview`
  (`preview_topup` in `topups.py`, `billing:read`) plans it with `build_topup` in `builder.py` - the subject's part, the
  minutes as hours, the child's rate on the draft's Berlin day (`rate_on`), no date, the texts of its own from
  `texts.py` (`TOPUP_HEAD_TEXT`, `topup_foot_text`) - and fingerprints it with the account; without `positions` it
  proposes the rows of the newest top-up that sevDesk may hold (not `failed` or `discarded`) and is no remainder top-up
  (every position in whole hours) at today's rates (`last_topup`). It refuses a closed account
  (`prepaid_account_closed`), a child outside `students_paid_by` (`mixed_payers`), and quarter hours outside a remainder
  top-up or a total below 1 cent (`topup_amount_out_of_range`), and reports `no_sevdesk_contact` and
  `subject_without_part` as blockers before it reads sevDesk. `POST .../topups` (`create_topup`) is the create's path
  (`invoice_create.py`: `refuse_unsendable`, `save_draft`, `store_outcome`): it holds the account `FOR NO KEY UPDATE`
  (`_hold_for_topup`: top-up creates of one account run one after the other, while ticks and adjustments run beside them
  and a close waits) and each child (`hold_party`), repeats the preview, commits the `pending` invoice with its
  positions, sends `saveInvoice` once and stores the outcome; it changes no balance. The fingerprint covers the
  account's top-ups - their number, in every state, and the newest -, so one preview creates one top-up: a second create
  with it is `preview_outdated` before any call. Reconcile and refresh compare a top-up's sevDesk positions with its
  `topup_position` rows (`_sent_positions` in `invoice_actions.py`); the list carries `kind`, `prepaid_account_id` and
  `topup_minutes` and filters by `kind`, the detail answers the rows as positions. A position keeps its child from being
  deleted (`topup_position` in `EXTERNAL_LINKS`).
- **Credit at issue.** A refresh - the route's or the job's - of an issued top-up whose read shows it issued too (a
  top-up reset to a draft or cancelled in sevDesk posts nothing: `creditable` in `payment_state.py`) posts its credit
  in the same transaction (`post_topup_credit` in `prepaid.py`): one `topup` entry with sevDesk's gross sum and its
  invoice date (`PaymentRead.invoice_on`), `ON CONFLICT DO NOTHING` on `uq_prepaid_entry_invoice_active`,
  so a second refresh posts nothing; only the refresh that turns the top-up `issued` posts, a later sum waits for
  `accept-sevdesk-amount`; the account is held `FOR KEY SHARE`, and a closed account or a sum of 0 or below
  posts nothing and warns. An issued top-up's refresh sets no
  `drift` (`_store_read`): `sevdesk_amount_differs` (`amount_differs_expression` in `payment_state.py`: an issued top-up
  whose active credit is not `sevdesk_gross_cents`, none included) takes its place in the item and in `attention`. `POST
  /billing/invoices/{invoice_id}/accept-sevdesk-amount` (`accept_sevdesk_amount`) reads sevDesk first without a row
  lock, then locks the invoice, refuses a read that another one stored meanwhile contradicts
  (`invoice_state`), stores the read as a refresh does and rebooks with the gross sum read
  (`rebook_topup_credit`: void and post in one transaction; the same sum changes nothing; a closed account is
  `prepaid_account_closed`, a sum of 0 or below `invoice_state`). An item's `unpaid_over_14_days`
  (`unpaid_too_long_expression`) flags a top-up still owed more than 14 days after its invoice date - its active
  credit's `effective_on`, sevDesk's, else the draft's; the statement's top-up row carries it and its invoice's display
  state as the payment badge. The account read's `topup_pending` and `low_credit` (`topup_pending` and `low_credit` in
  `prepaid.py`: open, no top-up pending, the balance at most the account's rate) are SQL expressions the item and the
  filter `low_credit` both select.
- **Credit in hours.** The account's rate (`account_rate_cents` in `prepaid.py`: the highest rate valid today among
  `paid_students`, the CRM's one rule of `students_paid_by`, or the default rate) is one SQL expression that
  `low_credit` compares with and the read selects beside the balance. `hours_left` (`hours_left` in `prepaid.py`) is the
  balance at that rate in whole quarter hours rounded down, as an exact decimal string (`hours_text` in `money.py`, the
  form of a position's `quantity`), `null` on a negative balance and at a rate of 0; nothing stores it. An invoice
  item's `hours_total` (`InvoiceRead.hours_total` in `invoices.py`) is a top-up's `topup_minutes` as such a string.
- **Payment-request lookup.** `GET /billing/payment-requests/{invoice_number}` (`look_up_payment_request` in
  `payment_requests.py`) answers knotum Site's `/zahlung` with four fields: the number, `open` or `paid`, the open
  amount in cents and whether PayPal is `allowed`. A number off `INVOICE_NUMBER_PATTERN` is a `422` and reaches no
  sevDesk. After the identity check it reads `GET /Invoice` with the `invoiceNumber` filter (`invoices_by_number`)
  and, for an answer, the invoice's contact; it writes nothing and opens no database session. Only a listed invoice
  carrying exactly the number counts (`payment_state`), drafts set aside first - only several others are ambiguous
  (`502`): an `RE` at 200 or 750 is `open` with `sumGross` minus
  `paidAmount` through `Money`, one at 1000 with a paid amount `paid`; none, a draft, another type and a cancelled
  original are `invoice_not_payable`; anything else is `sevdesk_unavailable`, a refusal `sevdesk_refused`. `paypal`
  is `blocked` exactly for a customer number in `BILLING__PAYPAL_BLOCKED_CUSTOMER_NUMBERS` (`paypal_permission`),
  which stays out of `repr` and every log line, as do names, contact ids and customer numbers. With
  `SEVDESK__MODE=fake` the lookup gets the fake client too, which lists no invoice: every number is
  `invoice_not_payable`.
- **Demo data.** `just seed-demo` ([`app/cli/seed_demo.py`](../app/cli/seed_demo.py)) writes a synthetic family with two
  siblings at different rates, a student who pays for themselves, and lessons in every status, through the CRM and
  billing services; it links both payers to contacts and the subjects to parts of the fake sevDesk client, so a local API with
  `SEVDESK__MODE=fake` previews their invoices against the fake, and defers the self-paying student's block until the
  first day of the next Berlin month. The lessons fall in the current Berlin month and the one before: a second run in
  the same month changes no row, a run in a later month adds that month's lessons. It checks the configured database URL
  before it connects (`local_host_class` in [`app/core/db/local_host.py`](../app/core/db/local_host.py)): only
  `postgresql+asyncpg` without query parameters, and only `localhost` or a loopback address pass. In an agent session
  (`CLAUDECODE=1`, `app/core/agent_session.py`) `Database.from_url` and the online migrations apply the same check to
  every connection.
- **Subject links.** `just billing-link-subjects <file> [--apply]`
  ([`app/cli/link_subjects.py`](../app/cli/link_subjects.py)) is the maintainer's step from the value of the former
  `SEVDESK__PART_IDS` to `billing.subject_part`: it reads the parts of the confirmed account, refuses the whole file on
  one problem and only adds. It refuses an agent session.
- **Backfill.** `just billing-backfill <file> [--apply]`
  ([`app/cli/billing_backfill.py`](../app/cli/billing_backfill.py)) is the maintainer's data step: it applies a mapping
  CSV - `student_party_id`, `payer_party_id`, `sevdesk_contact_id`, `manual_billing`, `rate_cents_per_hour`,
  `rate_valid_from`; the module docstring holds the format - through `put_relation`, `link_sevdesk_contact`,
  `put_manual_payer` and `put_rate`. Parties are named by id, never by name; a contact id passes the API's
  `SevdeskContactId`, so it is canonical. It has no host guard - it is meant for production - so the safety is
  elsewhere: the file must lie outside every git work tree, symlinks resolved, and is refused before it is read or
  anything connects (`check_path`); every row is checked against the file and the database before the first write
  (`plan_mapping`), and every problem is reported by line and reason code; without `--apply` the check reads one
  snapshot (`REPEATABLE READ`) in a transaction that is rolled back; with it, the whole file is checked and written in
  one `SERIALIZABLE` transaction or nothing (`Database.session(isolation_level=...)`). An API write committed between
  check and write that collides with what the apply writes - a party row both `saved` or the run locks for a mark, a key
  its insert meets, a payer deleted under its foreign key - fails the run ("run it again"), caught by the snapshot's
  write conflicts; one that collides with nothing ends as if it had come right after the run, and nothing is
  overwritten. `SERIALIZABLE` adds the protection against a second backfill at the same time, and a table lock on
  `billing.manual_payer` and `billing.prepaid_account`, in that order and taken before the snapshot, makes a mark set or
  an account opened meanwhile wait, since the snapshot would not show it, and the run wait for one under way
  (`put_manual_payer` and `open_prepaid_account` lock their table before the payer, so neither deadlocks with it). It
  only adds - a row that contradicts the database is a problem, never an update - so a second run changes no row. The
  output holds counts, line numbers and reason codes, never an id, a cell, the path or the database URL - a failure
  prints its error code or class, never its message; before it connects, it prints the smallest and the largest rate of
  the file in euros per hour (`Mapping.lines`). The payer already stored on a lesson (PD1) is not touched.
- **Errors.** The catalog is closed (the spec's "Error catalog"); its classes live in `app/services/billing/errors.py`
  and are pinned per route by `tests/api/test_route_contract.py`.

## Calendar

The lesson mailboxes are data: one is added and switched off without a deploy. The design is in the
[calendar-categories spec](specs/calendar-categories.md); the routes live under `/api/v1/calendar/mailboxes` (tag
`calendar`), and every one - reads too - needs `calendar:manage`, which the admin role holds and the Discord exchange
never hands out (decision K). A person's token carries it only when the login client holds it as a `delegated` grant
and after a new password login - a refresh stays capped by the session's scope; its `auth.permission_scope` row is
created by `seed_default_scopes`, which the client grant route and `just bootstrap-client` call.

- **Mailboxes.** `GET` lists them by address, ignoring case; `POST` adds one, active; `PATCH .../{mailbox_id}` sets
  `active` and `rules` under a row lock; there is no delete route (`mailboxes.py`). An address is one e-mail address in
  ASCII dot-atom form (`require_mailbox_address`; narrower than `MAILBOX_ADDRESS` of the Graph settings, whose client
  quotes it into the request path), stored as given, stripped, and unique ignoring case (`uq_mailbox_address_lower`; in
  ASCII, `lower()` is casefolding whatever the database's ctype): one `INSERT ... ON CONFLICT DO NOTHING` decides, so
  another spelling is `mailbox_already_exists`, racing requests included. A mailbox's `rules` replace `CALENDAR__RULES`
  for it; they are `CalendarRule`s checked against the configured categories (`require_known_categories`,
  `check_rules`), so rules the settings would refuse are a `422`, and they are stored as JSONB without their omitted
  conditions. `null` clears them, an absent `rules` leaves them, and `[]` sets nothing for the mailbox. A `Mailbox`
  never shows `client_state_digest`, `subscription_id` or `delta_link`.
- **Jobs.** The arc's kinds and their `dedupe_key`s are in `jobs.py`. Every write of a mailbox stores
  `calendar.ensure_mailbox` for it in its transaction - one pending job per mailbox, so quick writes fold into one - and
  a request that changes nothing is no write and stores none. `POST .../{mailbox_id}/sync` (`202`, no body) stores
  `calendar.sync` for a mailbox active at the time of the request and nothing for an inactive one. Every kind has its
  handler in the jobs worker's `HANDLERS`, and the worker stores `calendar.ensure_mailbox` for every mailbox at its
  start.
- **Tagging.** `tag_event` (`tagging.py`) works a `calendar.tag_event` job; every doubt ends without a write and the
  job succeeds, since a wrong category is never corrected by a later run (goal 2). It reads the mailbox row in a
  session of its own, closed before the first Graph call; a row that is gone or inactive stops it. A mailbox's stored
  `rules` replace the global ones and are validated again on every run (`CalendarRule`, `check_rules` against the
  categories configured now): rules that no longer pass fail every attempt before any Graph request, and after
  `DEFAULT_MAX_ATTEMPTS` the job is `failed` and reported. A payload of another shape than `event_job` builds fails
  its attempt before any database or Graph call. Then it connects to
  the mailbox (decision T) and reads the event (`get_event`): one that is gone, an occurrence or an exception, one
  with any category and one no rule matches are left alone (`classify`, decision N). A single instance gets the
  rule's category as its only one (`set_categories`). A series master is read again with its exceptions and decided
  on that read - still a master, still without a category, the same rule result - written, and read once more: an
  exception whose categories differ from before, or that vanished, is the finding `ExceptionCategoryChanged`, which
  the worker reports while the job succeeds; nothing is written back (decision P). A read after the write that fails
  with an `IntegrationError` - an unreadable or paged exception list included - is the finding
  `ExceptionCategoryUnchecked` (logged as `calendar_exception_check_failed` with the error's class): raised, it would
  be lost, since the retry reads a tagged master and compares nothing. In `dry_run` the reads go out,
  the write is planned and logged as `calendar_tag_planned` with the mailbox's id, the category and the event's
  type - the preview, counted by category (decision V); a write is logged as `calendar_event_tagged` with the same
  fields. Integration errors propagate for the worker's retry: a `429` waits out its `Retry-After`, and the retry of
  an `OutcomeUnknownError` reads first and finds its own category (ADR 0011, point 4). No line names an event id, a
  title, a location, an address or an exception's categories.
- **Sync.** `sync` (`sync.py`) works a `calendar.sync` job: it reads the mailbox's `calendarView/delta` and stores one
  `calendar.tag_event` job per candidate; it writes nothing to Graph and decides nothing - every candidate is read
  again and decided by `tag_event`. It reads the mailbox row as `tag_event` does - in a session of its own, closed
  before the first Graph call; gone or inactive ends the job, stored `rules` are validated again (`validated_rules`
  in `mailboxes.py`, which both handlers call).
  A round continues from the stored `delta_link`; one without a link, or that began more than `SYNC_WINDOW_MAX_AGE`
  (30 days) ago (`window_expired`: the stored `delta_window_start` lies `SYNC_WINDOW_BEFORE` before the round's
  beginning), is a new round from `SYNC_WINDOW_BEFORE` (7 days) back to `SYNC_WINDOW_AFTER` (365 days) ahead
  (`jobs.py`, decision Q). A continued round that Graph no longer knows (`DeltaExpiredError`), whose stored link the
  client refuses, or that Graph answers with a `400` starts one new round in the same run, in a `connect` block of
  its own - never a second; any other failure propagates. A candidate is the master of every occurrence and
  exception that names one, and every single instance or series master the item does not rule out: only categories
  that are known and not empty, or rule inputs that are all known and match no rule (`classify`), rule an item out;
  a field Graph did not say keeps it a candidate. An id the tagging cannot send (`GRAPH_ID`) is counted and dropped,
  the rest of the round is stored, and the job succeeds with the label `UnusableEventIds`, which the worker reports
  once; an occurrence or exception that names no master is counted and dropped. Once the whole round was read, one
  transaction locks the row, checks again that it is active, and stores the jobs - debounced as a notification's
  (decision D), so a sync never makes a pending job due earlier, and one pending job per event (decision C). The
  delta state - `delta_link` with its `delta_window_start`, and `synced_at` - is written as one pair, and only if the
  row still holds the pair the run loaded: a run overtaken by another, or whose state was cleared meanwhile, stores
  its jobs but no state. A round that fails anywhere stores nothing and keeps the previous link; errors propagate
  for the worker's retry. In `dry_run` the jobs are stored - their runs log the preview - but no delta state
  (decision V), so the first `live` run after a preview is a new round where no `live` run stored a link before. One
  line per run, `calendar_synced`, names the mailbox by its id, whether and why a new round began, the counts of
  items, candidates, unusable ids and occurrences without a master, and what became of the delta state; no line
  names an event id, a title, a location, an address or any part of a delta link.
- **Subscriptions.** `ensure_mailbox` and `renew_subscription` (`subscriptions.py`) bring Graph in line with a
  mailbox row. Each reads the row in a session of its own, closed before the first Graph call; no transaction is open
  during a Graph call, and every write locks the row and checks again what it rests on - still active or inactive, the
  same subscription and digest. A row that changed meanwhile gets nothing of the run and the job succeeds; if it is
  active, the same transaction stores `calendar.ensure_mailbox`, since another run of these jobs - a passed lease, a
  second worker - stores none, and so a run that lost a race is followed by one that reads the final state.
  - _Active, the subscription first._ Only with `GRAPH__NOTIFICATION_BASE_URL` set (unset: logged, and no subscription
    request at all - but `renew_subscription` keeps renewing a subscription the row already names, whose
    notifications the routes still accept), `ensure_mailbox` lists the app's subscriptions (decision S). The one the
    row names - found by its id - is its own if its `notificationUrl` is exactly this deployment's
    (`_this_deployment`) and is renewed to `SUBSCRIPTION_LIFETIME` (6 days) from now; under another URL - a base URL
    that changed - it is deleted and replaced. Every other one on the mailbox's resource (`users/{address}/events`,
    `_on_resource`, compared casefolded) with this deployment's URL is deleted; one with another URL is left and
    counted in `calendar_subscriptions_left`. A missing own subscription, or one the renewal finds gone, is created
    (decision L): a fresh `clientState` (`secrets.token_urlsafe(48)`, held only as a `SecretStr`) has its digest
    committed, and the row's subscription cleared, before the create is sent; Graph's id and expiry are stored after,
    so a notification in between is dropped as an unknown subscription and the sync finds what it named. A create
    whose outcome is unknown fails the attempt, and the retry finds that subscription as this deployment's one the row
    does not name, deletes it and creates anew.
  - _Active, then the jobs and the categories._ With Graph's answer the next `calendar.renew_subscription` is stored,
    due `RENEW_AHEAD` (3 days) before the expiry Graph answered - for an expiry nearer than that, once half of what
    is left has passed (`_renewal_delay`); an earlier pending one keeps its time (decision C) - and `calendar.sync` when a subscription was created, no sync ran yet or the round is
    older than `SYNC_WINDOW_MAX_AGE` (`window_expired`). The category list comes last: each configured category - the
    `manual` one too - whose name the list lacks, compared casefolded, is created with its colour, and none is changed
    (decision U); a list that cannot be written fails the attempt after the subscription and the sync are stored.
  - _Inactive._ It deletes the row's subscription and every one of this deployment on its resource (a `404` is done),
    then clears the digest, the subscription and the delta state. It reaches Graph only while the row names a
    subscription, or holds a digest with the base URL set - the trace of a create with an unknown outcome - so a
    cleared mailbox costs no request. A mailbox the app can no longer reach - Graph refuses its identity read with a
    client error other than `408` and `429`, as when it left the Exchange scope - is logged as
    `calendar_mailbox_unreachable` and cleared all the same: its subscription ends unrenewed within
    `SUBSCRIPTION_LIFETIME`, and the routes drop its notifications. A throttled or failing read, a transport failure
    and the deadline propagate for the retry.
  - _Renewal._ `renew_subscription` sends nothing within an hour of a create or a renewal (`RENEW_GUARD`) and only
    stores the next renewal; otherwise it renews to `SUBSCRIPTION_LIFETIME` from now and stores the expiry and the
    next renewal. A row without a subscription, or a renewal answered `404`, stores `calendar.ensure_mailbox` and
    clears nothing; a mailbox that is gone or inactive ends the job. A renewal that fails for good ends the chain: the
    subscription is renewed again only by the next worker start, the next `calendar.ensure_mailbox` or a
    `reauthorizationRequired` notification.
  - _`dry_run`._ The reads go out and every write is planned and logged as `calendar_write_planned` (which write, the
    mailbox's id, a category's name): no row changes and no renewal is stored, but `calendar.sync` is, by its rule
    (decision V) - and since `dry_run` stores no delta state, every `ensure` (every worker start, every mailbox write)
    stores a sync, a full delta round.
  - _Logs._ A line names the mailbox by its id and counts - never an address, a subscription id, a `clientState`, a
    digest or a URL.
- **Notifications.** `POST /graph/notifications` and `POST /graph/lifecycle` (`app/api/graph/`) are the one inbound
  webhook (ADR 0011, point 2): outside `/api/v1` and `openapi.json`, without a token, so anyone can call them. The path
  of a request:
  1. The body is bounded while it is read (`MAX_BODY_BYTES`, 1 MiB, FastAPI's `max_body_size`): a larger
     `Content-Length` or a longer stream is a `413` before a row is read; more than `MAX_NOTIFICATIONS` (1000) is a
     `422`.
  2. A `validationToken` in the query is Graph's validation of a new subscription: it is answered `200`, `text/plain`,
     `X-Content-Type-Options: nosniff`, with the decoded token, and reads no row; a token above 4096 characters or with
     a control character is a `422`.
  3. `accept_notifications` and `accept_lifecycle` (`app/services/calendar/notifications.py`) read only
     `subscriptionId`, `clientState` and the event id or the `lifecycleEvent` of each notification. One query reads
     every subscription a request names; a notification counts only if its subscription names an active mailbox whose
     `client_state_digest` equals the SHA-256 digest of its `clientState` (`hmac.compare_digest`, decision L). The
     mailbox comes from that row, never from `resource`. A notification that is malformed, unattributed or of an
     unknown lifecycle event is dropped alone and counted by reason in one log line (`graph_notifications_dropped`).
  4. One statement stores all jobs of the request: a change becomes `calendar.tag_event` for its mailbox and event,
     due `TAG_DELAY` (10 s) after the last notification and at most `TAG_MAX_DELAY` (60 s) after the first (decision
     D); `reauthorizationRequired` becomes `calendar.renew_subscription`, `subscriptionRemoved`
     `calendar.ensure_mailbox` and `calendar.sync`, `missed` `calendar.sync`, each due at once: a pending job of its
     kind that waits for a later time - the renewal `calendar.ensure_mailbox` leaves days ahead - is pulled forward,
     one that waits out a backoff keeps its time (decision C). The rows go in in kind and key order, so overlapping
     requests wait for each other instead of deadlocking.
  5. The answer is `202` whatever was dropped, so no caller learns which subscription exists; a failing write is a
     `500`, which Graph retries.
- **Errors and logs.** The catalog is closed at `mailbox_not_found` and `mailbox_already_exists`
  (`app/services/calendar/errors.py`, pinned per route by `tests/api/test_route_contract.py`). An address
  is a tutor's personal data: no answer to a refused request, error message, `repr` or log line holds it, and an
  error names a mailbox by its id. No answer or log line of the Graph routes holds a `clientState`, an event id or a
  subscription id either.

## Database

One Postgres DB, six schemas by domain - details in
[`DATABASE_SCHEMA.md`](DATABASE_SCHEMA.md). In prod it is KnotumDB: Postgres 17 as a Dokploy database service on the
VPS, reachable over the internal Docker network `dokploy-network`, which every service in
[`compose.yml`](../compose.yml) joins; admin access only over the tailnet.

| Schema | Contents |
|---|---|
| `core` | Central business domain: party/person/company, students, tutors, subjects |
| `ext`  | Links from external system ids (Discord, sevDesk, Clockodo, Microsoft) to a `core.party` |
| `auth` | OAuth2 clients, secrets, scope grants, user accounts, roles, sessions, one-time tokens, audit |
| `system` | Runtime/operational state: background-worker liveness heartbeats, the job queue |
| `billing` | Lessons, students' rates, payers billed by hand, calendar aliases and occurrences, invoices and their lessons' charges ([billing spec](specs/billing.md)) |
| `calendar` | The lesson mailboxes whose events get their category ([calendar-categories spec](specs/calendar-categories.md)) |

- **Async SQLAlchemy 2** over `asyncpg`; models under `app/core/db/models/<schema>/`, one
  `*Base` class per schema with `{"schema": ...}`.
- **Migrations** via Alembic (`migrations/`). Behind a transaction pooler the app uses the pooled
  connection, migrations the direct one (`DB__MIGRATION_URL`) - see
  [ADR 0002](decisions/0002-pooled-vs-migration-url.md); KnotumDB has no pooler, so both use `DB__URL`. Schema/baseline
  convention: [ADR 0005](decisions/0005-multi-schema-db.md), amended by
  [ADR 0009](decisions/0009-bot-owns-its-discord-workflows.md): a schema only history knows (`bot`) is created
  and dropped by revisions, not by `migrations/env.py`.

## Auth

The knotum API is its own identity provider ([ADR 0008](decisions/0008-user-authentication-and-reach.md),
[spec](specs/user-authentication.md)). What validates a request is in `app/core/auth/`, the services are in
`app/services/auth/`, the data is in the `auth` schema.
Every grant at `POST /api/v1/auth/token` authenticates the client (`client_id` + Argon2-hashed secret):

| Grant | For | Result |
|---|---|---|
| `client_credentials` | the client itself | access token from its `application` grants |
| `password` | a person, through a login client | access + refresh token; opens a `user_session` |
| `refresh_token` | the same person, same client | new access token; the refresh token rotates |
| `urn:knotum:params:oauth:grant-type:discord-user` | a person a client vouches for | access token only, no session |

The password and refresh grants need `auth:users:login` in `application` mode, the Discord-user exchange
`auth:users:exchange` - and no client holds both (`grant_client_scopes`). Their services (`issue_user_token`,
`refresh_user_token`, `exchange_discord_user` in `app/services/auth/tokens.py`) *return* a `TokenDenial`
instead of raising, so the failed-login counter, a revoked session and the audit entry commit; `create_token`
turns it into the OAuth2 error. `POST /auth/revoke` logs out. The exchange follows an active Discord link to
the party, its account and `active`; every break is the same `invalid_grant`, and the login lock is neither
read nor written.

- **Tokens:** a stateless JWT for an `ApplicationPrincipal` or a `UserPrincipal` (`principal.py`), claims
  declared once in `tokens.py`; a person's token names the client (`azp`), the party and how it was obtained:
  `UserPrincipal.login` is a `PasswordLogin` (`amr: ["pwd"]`, its session as `sid`) or a `DiscordLogin`
  (`amr: ["discord"]`, no `sid`).
- **Scopes** are computed at issuance (`resolve_token_scopes`): a grant is `application` (for the client)
  or `delegated` (the ceiling for people); a person gets `delegated ∩ role scopes` (on refresh also
  `∩` the session's scope, on the exchange also `∩ VOUCHED_SCOPES`). Purposes live on `Scope`;
  `CLIENT_ONLY_SCOPES` are application-only. A token obtained without a password carries only `VOUCHED_SCOPES`
  (`crm:read`, `crm:read:own`, `crm:write`), checked at issuance and at validation: `account:self`, every
  `auth:*` and every `billing:*` scope and `calendar:manage` need a password login.
- **Roles** (`roles.py`) only produce scopes: `BASE_USER_SCOPES` for everyone, `ROLE_SCOPES` per role;
  `admin` is stored, the others are derived from the CRM.
- **Reach:** `x:own` limits `x` to the caller's reach (`reach.py`); `require_access(...)` hands a route
  an `Access`, `require_scopes(...)` demands the unqualified scope.
- **Sessions** (`app/services/auth/sessions.py`): the opaque refresh token is stored as a digest, rotates on every
  refresh and expires after `refresh_token_expire_days`; a rotated-out token ends the session unless it
  arrives within `REFRESH_REUSE_GRACE`. Wrong passwords lock the login per account
  (`login_lockout_threshold`, `login_lockout_max_minutes`). Argon2 runs off the event loop.
- **Self-service** (`app/services/auth/self_service.py`, `/api/v1/auth/me/...`, `account:self`): a person changes
  their password and lists or ends their own sessions. `require_password_login` admits only a person's token from a
  password login (`require_user` refuses an application token) whose session is still live - the one exception to the
  stateless access token (`app/core/auth/live_sessions.py`, else a `401`), asked again before a write with the
  account's and then the session's row locked - and hands the route a `PasswordCaller` with its session. A wrong
  current password counts toward the login lock and is *returned* as `invalid_current_password`; a change ends every
  other session (`password_change`) and the unused invitations and resets, never the caller's session. Another
  person's session is a `404` like an unknown one.
- **Discord links** (`app/services/auth/discord_links.py`, `/api/v1/auth/discord-links`): which Discord account
  speaks for which person party. The one writer of `ext.discord_account`; admins write (or the person, with a
  one-time link code), the bot reads the feed.
  A person links their own Discord account with a one-time link code: an admin issues it
  (`POST /api/v1/auth/users/{user_id}/discord-link-code`), the bot redeems it for the Discord user who typed it
  (`POST /api/v1/auth/discord-links/redeem`, `auth:users:exchange`, `discord_link_codes.py`). The request log
  redacts the Discord user ID in these paths (`REDACTED_PATH_SEGMENTS` in `app/core/logging/middleware.py`).
- **Never** in a log or an audit row: a password, a refresh or action token, an e-mail address. A Discord user ID
  appears in audit rows only - never in the request log, a token or an error.

`just bootstrap-client` and `just bootstrap-admin` ([`app/cli/bootstrap.py`](../app/cli/bootstrap.py)) seed the
first clients - knotum Bot's too, once the bot needs one - and the first admin.

## API contract

The committed **`openapi.json` is the contract**; consumers generate their clients from it.
`just openapi` regenerates it, `just openapi-check` (in CI) prevents drift. Never edit it by hand -
see [ADR 0001](decisions/0001-openapi-as-contract.md).

## API conventions

All `/api/v1` domains share one vocabulary (`app/api/v1/common/`), so an endpoint states only what
is special about it and both runtime behavior and the OpenAPI docs derive from the same
declaration. The full rules, with the *why*, are in the
[API conventions spec](specs/api-conventions.md) and
[ADR 0006](decisions/0006-error-envelope.md).

- **Operation IDs** are `{tag}_{function_name}` (`operation_id` in `openapi.py`); every route needs
  exactly one domain tag, set on its domain router.
- **Scope guards** are declared, never implemented per route: `dependencies=[require_scopes(...)]`
  on the decorator, or a parameter typed `Annotated[Principal, require_scopes(...)]` when the
  principal is needed. `customize_openapi` derives the `401`/`403` docs from the declaration.
- **Errors**: every non-2xx body is `ErrorResponse{detail, code, errors?}`. Services raise
  subclasses of the taxonomy in `app/core/errors.py` (`NotFoundError`, `ConflictError`,
  `DomainValidationError`, `UpstreamError` - another system failed, `502`); `STATUS_BY_ERROR` in
  `errors.py` maps them, the global handlers render them, and `responses=error_responses(...)`
  documents them - endpoints contain no `try/except` for mapped errors. Errors the API layer owns itself (OAuth2 codes, a local status mapping) are
  `ApiError` declarations. An endpoint whose transaction must commit although the request failed
  *returns* the error (`ApiError.response()`) instead of raising it - the token endpoint does, to
  keep its `TOKEN_DENIED` audit entry.
- **Lists** take a `PageParams` subclass (`limit`, `offset`, filters; unknown parameters are a
  `422`) and return `Page[Item]` - never a bare array.
- **Schemas** derive from `ApiModel`: a docstring under a field becomes its OpenAPI description.
- **Plaintext secrets** in a response are typed `PlaintextSecret` (`no_store.py`): every response of such a route
  says `Cache-Control: no-store`, and `customize_openapi` declares the header on each of them.

## Release and deploy

The API follows the [shared release contract](https://github.com/knotum/workflows/blob/main/docs/specs/release-flow.md).
Release-please maintains a release PR.
Shipping it creates the tag and GitHub release, and the `Release` workflow builds the image, publishes
the Python client and calls `deploy.yml`, which hands over to the platform's shared deploy workflow
([`knotum/workflows`](https://github.com/knotum/workflows), the same
for every repo). Its script triggers `compose.deploy` over the Dokploy API, waits for the deployment to
finish and then requires `GET /health` to answer `ok` with the released `version` - a failed migration or
a stale container is a red workflow. Dokploy runs the compose it stores, so the deploy first stores the
repo's [`compose.yml`](../compose.yml) of the released commit there (`compose.update`); its `image:` tags the
release commit pins to `vX.Y.Z`: `main` records what prod runs. There is no automatic rollback - an app
rollback would not roll back an Alembic migration; the manual procedure is in the
[README](../README.md#rolling-back).

## Change signals

The knotum API pushes nothing ([ADR 0009](decisions/0009-bot-owns-its-discord-workflows.md)): a frontend asks what
changed and brings its own state in line. The feeds are the party list (`GET /api/v1/crm/parties`, ordered by name)
and the Discord link feed (`GET /api/v1/auth/discord-links`, which returns unlinked rows too, ordered by Discord
user ID); every item of both carries `updated_at`. Every `updated_since` parameter is the shared `UpdatedSince` of
`app/api/v1/common/changes.py`, which points here.

1. **Signals, not events.** An item means "look again" and carries current state. Bring the whole current state of
   what it names in line; never apply it as a delta. Reconcilers are idempotent.
2. **`updated_at` is the start of the writing transaction.** A change can appear behind newer stamps, and an item's
   stamp can move backwards; compare two stamps of one item only for equality.
3. **`updated_since` is inclusive.**
4. **One cursor per feed:** the newest `updated_at` seen. Ask from `cursor - overlap` and keep `updated_since` fixed
   while paging. An empty page leaves the cursor alone; an error (5xx, timeout) never advances it. Without a cursor,
   start with a full comparison.
5. **Overlap:** at least the longest writing transaction plus one poll pass, 5 minutes by default. The knotum API keeps
   writing transactions short; a change delayed longer is repaired by the next full comparison. A data migration
   that writes parties is announced, so consumers run a full comparison afterwards.
6. **Filter only by what never changes** - `type=person`, never `role`, `subject_id` or `q`: a party that stops
   matching a filter drops out silently.
7. **Pages are not a snapshot.** Stop at a page shorter than `limit`, never by `total`. A full first page: page to
   the end, then run a full comparison.
8. **Full comparison** at start, after a full first page and periodically (default every 30 minutes): first the link
   feed without `updated_since`; then `GET /crm/parties?type=person`, handling every item whose (`id`, `updated_at`)
   differs from the stored one like a feed item; then `GET /crm/parties/{id}` for every stored party that did not
   appear - `404` means deleted, `200` means skipped (bring it in line). A 404 is conclusive only with the
   unrestricted application `crm:read`.
9. **Relations.** For each changed person read `GET /crm/parties/{id}/relations?type=tutor_of`, paged to a short
   page, and re-evaluate every pair touching that person.
10. **Deletions.** A deleted party is never reported; every party related to it is moved. A party with an active
    Discord link cannot be deleted. The full comparison catches the rest.
11. **Not in any feed:** subject titles (compare `GET /crm/subjects` in full if shown), account state and the admin
    role - the exchange and `GET /auth/me` decide those per command. Disabling an account off-boards nobody from
    Discord; removing the role, the `TUTOR_OF` or the link does.
12. **Nothing flows back.** The sync only reads. CRM changes from commands go through the CRM routes with the
    person's token.

Consumer defaults (knotum Bot's configuration): poll every 60 s, overlap 5 minutes, full comparison every 30 minutes,
skip an item whose (`id`, `updated_at`) equals the stored one.

### The party feed

A party's `updated_at` is the stamp of its whole aggregate ([CRM](#crm)): a CRM write ends with `saved(...)` for
every party it changed, and a request that changes nothing is no write. A list item's `updated_at`
(`PartyListItem`, also the `party` of a relation) is the detail's. A `tutor_of` stands on both roles: taking the
tutor role away removes the person's outgoing `tutor_of`, taking the student role away the incoming ones, and the
parties on their other side move too - so every `tutor_of` a consumer reads is a valid pair. `WRITES` in
`tests/db/crm/test_crm_write_services.py` pins the CRM rows of the table below, a related bystander included.

### What moves what

| Write | Route | Moves `updated_at` of |
|---|---|---|
| Create | `POST /crm/persons`, `/companies` | the new party |
| Names | `PATCH /crm/persons/{id}`, `/companies/{id}` | the party, whenever a field is sent (an empty body: nothing) |
| Give or change a role | `PUT /crm/persons/{id}/student`, `/tutor` | the person, on a real change |
| Take a role away | `DELETE /crm/persons/{id}/student`, `/tutor` | the person and every other side of the `TUTOR_OF` it removed |
| Contact infos | `POST` / `PATCH` / `DELETE /crm/parties/{id}/contact-infos...` | the party |
| Relate / unrelate | `PUT` / `DELETE /crm/parties/{id}/relations/{type}/{to}` | both parties (a repeated `PUT`: nothing) |
| Delete a party | `DELETE /crm/parties/{id}` | every party related to it |
| Subjects | `/crm/subjects...` | no party |
| Discord links | `/auth/discord-links...` | the link row only (the link feed) |
| Accounts, admin role, disabling | `/auth/users...` | nothing |

## Roadmap

The roadmap lives in the [project sketch](PROJECT.md#roadmap). The capability arcs this section used to list -
guardian, ops plane, eventing, integration sync - rested on the bot's job and operation substrate, which
[ADR 0009](decisions/0009-bot-owns-its-discord-workflows.md) retires: frontends pull, the knotum API pushes nothing.

## Where do I find...?

| Question | Location |
|---|---|
| How is the DB structured? | [`DATABASE_SCHEMA.md`](DATABASE_SCHEMA.md) |
| Why was X decided this way? | [`decisions/`](decisions/) |
| What is planned / design sketches? | [`specs/`](specs/) |
| Which commands exist? | [`../justfile`](../justfile), [`../AGENTS.md`](../AGENTS.md) |
| What does the API look like? | [`../openapi.json`](../openapi.json) |
| How do people get into the system? | [`specs/crm-api.md`](specs/crm-api.md), [CRM](#crm) |
