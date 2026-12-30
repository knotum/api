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
[`.env.example`](.env.example): `GRAPH__MODE` (`dry_run` by default: writes to Graph are only planned and logged),
`GRAPH__NOTIFICATION_BASE_URL`, `ALERTS__DISCORD_WEBHOOK_URL`, and `CALENDAR__CATEGORIES` and `CALENDAR__RULES`
only to change the defaults. Going live, in this order (the spec's _Timeline / phasing_):

1. Deploy the release with `GRAPH__MODE=dry_run` (the default) and `/graph/` reachable for Microsoft Graph. Without
   a mailbox no job reads or writes a calendar yet.
2. The maintainer's run of the spec's probe block (_Maintainer's run_): the group, the RBAC script, then the probes
   SP-3, SP-1 and SP-2. Their results confirm or amend decisions P, S, T and W first.
3. Set `GRAPH__NOTIFICATION_BASE_URL` and `ALERTS__DISCORD_WEBHOOK_URL`, keep `GRAPH__MODE=dry_run`, deploy.
4. Add the first mailbox (`POST /api/v1/calendar/mailboxes`, scope `calendar:manage`).
5. Read the preview in the jobs worker's log: `calendar_write_planned` names each write to the subscription and
   the category list, `calendar_tag_planned` each event's category, to be counted by category. A category once
   set is never corrected by a later run.
6. Set `GRAPH__MODE=live` and restart the jobs worker: it reads its settings at its start, and its start jobs
   create the subscription and read the calendar anew.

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
- [`decisions/`](docs/decisions/) - why things were decided (ADRs)
- [`specs/`](docs/specs/) - work orders, one per arc
- [`AGENTS.md`](AGENTS.md) - commands, conventions and working rules for agents
