# knotum API

The central service of the knotum platform. The knotum API keeps the data the tutoring business runs on -
people, organisations and how they relate - and decides who may do what with it. knotum Bot and the web
portal (knotum Site) are frontends: they come to the knotum API for central data and decisions.

What the knotum API is for, where its borders are and what comes next is in the
[project sketch](docs/PROJECT.md). The knotum API no longer runs knotum Bot's Discord workflows - its state, the job
queue, the two-phase operations: the bot owns them
([ADR 0009](docs/decisions/0009-bot-owns-its-discord-workflows.md)), and the old code stays readable at tag
`v0.5.0`.

## Development

Needs `uv`, `just` and Docker. Python 3.15, FastAPI, async SQLAlchemy 2, Alembic, PostgreSQL. In prod that is
KnotumDB: Postgres 17 as a Dokploy database service on the VPS, reachable over the internal Docker network
`dokploy-network`; admin access only over the tailnet.

| Command        |                                                                                          |
| -------------- | ---------------------------------------------------------------------------------------- |
| `just dev`     | run the API on http://localhost:8000, API docs at `/docs`                                |
| `just check`   | lint, format check, typecheck, OpenAPI drift and tests without DB - keep green to commit |
| `just test`    | all tests; the DB tests get a throwaway Postgres via testcontainers                      |
| `just openapi` | regenerate `openapi.json` after an API change                                            |

Everything else is in the [`justfile`](justfile).

`just dev` needs a Postgres at `DB__URL`, migrated and with the auth state seeded:

```bash
docker run -d --name knotum-api-pg -p 5432:5432 \
  -e POSTGRES_USER=knotum_api -e POSTGRES_PASSWORD=knotum_api -e POSTGRES_DB=knotum_api \
  postgres:17
cp .env.example .env
uv run alembic upgrade head
just bootstrap-client operator --application "auth:users:login crm:write" \
  --delegated "account:self crm:read crm:write auth:users:manage auth:clients:manage auth:discord-links:read billing:read billing:write calendar:manage"
```

The last command prints the operator client's secret once;
[Operating without a portal](docs/specs/user-authentication.md#operating-without-a-portal) goes on to the first admin.

`GET /health` shows whether the database and the background workers are fine.

## Workers

Two workers run beside the API, from the same image with their own entrypoints. Each beats for `/health`, and
`GET /health` is unhealthy without a fresh beat of both - locally too, unless both run.

| Worker       | Compose service | Locally                    | Does                                                                       |
| ------------ | --------------- | -------------------------- | -------------------------------------------------------------------------- |
| housekeeping | `worker`        | `just worker-housekeeping` | every 30 s, deletes long-expired sessions and tokens and old finished jobs |
| jobs         | `jobs`          | `just worker-jobs`         | works the knotum API's job queue (`system.job`), one job at a time         |

The jobs worker (`python -m app.workers.jobs`) beats from a task of its own, so a long job never makes its beat
late. At its start it stores `calendar.ensure_mailbox` for every lesson mailbox, so a subscription that ran out
while it was down is created again. A job that fails for good is logged and, with `ALERTS__DISCORD_WEBHOOK_URL`
set, posted to the operations channel. The details are in [`ARCHITECTURE.md`](docs/ARCHITECTURE.md#jobs-worker).

### Calendar categories

The jobs worker gives the events of the lesson mailboxes their category by medium
([calendar-categories spec](docs/specs/calendar-categories.md)). Its settings, with what each accepts, are in
[`.env.example`](.env.example): the app's sign-in (`GRAPH__TENANT_ID`, `GRAPH__CLIENT_ID`, `GRAPH__CERTIFICATE_PEM`,
`GRAPH__PRIVATE_KEY_PEM`), `GRAPH__MODE` (`dry_run` by default: writes to Graph are only planned and logged),
`GRAPH__NOTIFICATION_BASE_URL`, `ALERTS__DISCORD_WEBHOOK_URL`, and `CALENDAR__CATEGORIES` and `CALENDAR__RULES`
only to change the defaults. Going live, in this order (the spec's _Timeline / phasing_):

1. Deploy the release with `GRAPH__MODE=dry_run` (the default) and `/graph/` reachable for Microsoft Graph. Without
   a mailbox and with `GRAPH__MAILBOX` and `GRAPH__CALENDAR_NAME` unset, no job reads or writes a calendar yet.
2. The maintainer's run of the spec's probe block (_Maintainer's run_): the group, the RBAC script, then the probes
   SP-3, SP-1 and SP-2. What the test rounds of December 2026 answered, and what is still open, is in the spec's
   [_Verified behavior_](docs/specs/calendar-categories.md#verified-behavior).
3. Set `GRAPH__TENANT_ID`, `GRAPH__CLIENT_ID`, `GRAPH__CERTIFICATE_PEM` and `GRAPH__PRIVATE_KEY_PEM`, then
   `GRAPH__NOTIFICATION_BASE_URL` and `ALERTS__DISCORD_WEBHOOK_URL`, keep `GRAPH__MODE=dry_run`, deploy.
4. Add the first mailbox (`POST /api/v1/calendar/mailboxes`, scope `calendar:manage`), a member of the group from
   step 2.
5. Read the preview in the jobs worker's log: `calendar_write_planned` names each write to the subscription and
   the category list, `calendar_tag_planned` each event's category, to be counted by category. A category once
   set is never corrected by a later run.
6. Set `GRAPH__MODE=live` and deploy again: the jobs worker reads its settings at its start, and its start jobs
   create the subscription and read the calendar anew. `live` also arms billing's one write to the calendar, `Abgesagt`
   on the appointment of a late cancellation or a no-show, as soon as the lesson calendar is named: if it is named
   already, go through the next section first.

### Naming the lesson calendar

`GRAPH__MAILBOX` and `GRAPH__CALENDAR_NAME` name the one calendar billing imports lessons from
([billing spec](docs/specs/billing.md#calendar-import)). The categories above work without them. In this order:

1. The deployed release is later than `v0.7.0`, which has neither the import job nor the `Abgesagt` write.
2. The maintainer runs the read-only probe `sp3` against the tutoring mailbox, a member of the group from step 2 of the
   previous section, with that mailbox and the exact calendar name in the env file
   ([_Maintainer's run_](docs/specs/calendar-categories.md#must-have-p0), step 4):
   `uv run scripts/graph/probe_notifications.py --env-file ~/.config/knotum/graph-spike.env sp3`. It should find the four
   categories, and the calendar with `isDefaultCalendar true, owner equals the mailbox true`. If it says `not found`,
   correct the name and run it again; if it says anything else about the calendar, stop: the spec's decision T would not
   hold. Copy the name from the calendar: the script accepts another upper or lower case spelling without saying so, the
   app does not.
3. Look once through the calendar, from 28 days back to 63 days ahead: no test appointment is left, no running series
   carries `Abgesagt` as a whole, no appointment marked `Telefon`, or with a phone number as location, is really an
   online lesson, and no appointment shown as tentative is really an agreed lesson
   ([why](docs/specs/billing.md#calendar-import)). `GET /api/v1/billing/lessons` should show `total` 0.
   Otherwise every lesson of these days must start exactly when its appointment does: beside a lesson entered by hand at
   another start the first import puts a second one, without a flag.
4. Set both settings, to the real calendar only, and deploy again, so that the API and the jobs worker start with
   them. The worker imports at once and then every 15 minutes. With `GRAPH__MODE=live` this also arms the `Abgesagt`
   write. A calendar that cannot be confirmed changes nothing; the worker then reports `CalendarImportFailing`.
5. Within 15 minutes after the first import look at its counts (`GET /api/v1/billing/sync-status`): the next import
   overwrites them. Later the jobs worker's log has them, one line `calendar_imported` per successful run. Then go
   through the flagged and unassigned appointments (`GET /api/v1/billing/calendar/events`, in pages of 50): settle them
   as [Before each billing run](docs/lesson-calendar.md#before-each-billing-run) says. The first import also brings the
   appointments of the last 28 days as planned or, with `Abgesagt`, cancelled lessons. Record a lesson that is or will
   be billed elsewhere as what it was, with `billable: false` in the same request, through the knotum API; but for
   families billed after the lesson record the month in parallel as usual and set its lessons to `billable: false` only
   after their draft is discarded ([Lessons billed elsewhere](docs/lesson-calendar.md#lessons-billed-elsewhere)).
6. From then on, do not point the settings at another calendar: the next import would remove the future lessons nobody
   touched and flag most of the others - the appointment of a lesson set to not held is only marked as vanished -,
   without a limit, and not everything comes back
   ([_What the test rounds showed_](docs/specs/billing.md#what-the-test-rounds-showed)). `GRAPH__MODE=dry_run` does not
   protect the database: the import writes lessons in both modes.
7. After the first real cancellation mark, look at that appointment once in the calendar, and run one message trace if it
   has a guest who accepted; the trace is due after the first mark on such an appointment, also if that is a later one.
   After the next import check that this appointment is not newly on the list of flagged ones ([billing
   spec](docs/specs/billing.md#abgesagt-in-the-calendar); tracked in [#361](https://github.com/knotum/api/issues/361)).

Day to day, [Working in the lesson calendar](docs/lesson-calendar.md) says how to change series, record cancellations
and handle flagged appointments.

## API

The first stable release, `v1.0.0`, keeps the existing `/api/v1` routes. Minor and patch releases preserve the contract.
Build against the generated [`openapi.json`](openapi.json) at the release tag you target, as knotum Site does.
Never edit it by hand. Every release publishes a matching Python client,
[`knotum-api-client`](https://pypi.org/project/knotum-api-client/).
See [API compatibility](docs/specs/release-flow.md#api-compatibility) for changes that require a major release.

## Releasing

Merging the release PR (`chore(main): release X.Y.Z`) is the release: tag, image, client and deploy follow,
and the deploy fails unless `GET /health` reports the new version. Never bump the version or tag by hand -
the conventional commits on `main` (`feat`, `fix`, `!`) drive both. See the [shared release contract](https://github.com/knotum/workflows/blob/main/docs/specs/release-flow.md)
and [API decisions](docs/specs/release-flow.md).

`compose.yml` names the version prod runs; the release PR moves it forward.

If a `Release` run fails after the release exists, fix the cause and use **Re-run failed jobs**, never
_Re-run all jobs_: that finds the release already made, skips everything and still turns green. To rebuild
only the image, dispatch `Build` for the tag; to deploy a release again, dispatch `Deploy` with its version.

### Rolling back

There is no automatic rollback. To go back to an earlier release:

1. Restore the earlier tag's whole `compose.yml` (`git show vX.Y.Z:compose.yml > compose.yml`) in a PR
   titled `chore(deploy): roll back to vX.Y.Z` (a `chore` makes no release) and merge it. Restoring only
   the `image:` lines is not enough: an older image may lack the module the current `worker` or `jobs` command
   names. A tag up to `v0.6.0` predates the Dokploy database service and has no `networks` entries: keep the
   current ones, or `migrate` cannot reach the database and the deploy fails. A tag from before the jobs worker
   has no `jobs` service: restore the whole older file, since a `jobs` service kept from the newer `compose.yml`
   would start a module the older image lacks. Whether Dokploy then stops a `jobs` container still running is not
   verified - check after the deploy.
2. Dispatch `Deploy` with that version. It stores the restored `compose.yml` in Dokploy before it deploys.

Rolling forward reverts the rollback PR first, restoring the current `compose.yml`; the next release PR then
only moves the tags forward. This rolls back the app, not the database: if a release in between shipped a
migration, the older image's `migrate` service does not know the database's revision and the deploy fails.
Fix forward instead, or first run `alembic downgrade <revision>` from the newer image - one to a
revision before `0022_calendar_mailbox` drops the lesson mailboxes, before `0021_system_job` the job queue too.

## Docs

- [`PROJECT.md`](docs/PROJECT.md) - what the knotum API is for, its borders and principles
- [`ARCHITECTURE.md`](docs/ARCHITECTURE.md) - how it is built today
- [`DATABASE_SCHEMA.md`](docs/DATABASE_SCHEMA.md) - the database
- [`lesson-calendar.md`](docs/lesson-calendar.md) - working rules for the person who runs the lesson calendar
- [`decisions/`](docs/decisions/) - why things were decided (ADRs)
- [`specs/`](docs/specs/) - work orders, one per arc
- [`AGENTS.md`](AGENTS.md) - commands, conventions and working rules for agents
