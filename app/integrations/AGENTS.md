# app/integrations

The rules for the only package that calls other systems; the repository's [`AGENTS.md`](../../AGENTS.md) applies
too. The layer is described in [`docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md#integrations).

- **One way out.** Every request goes through `IntegrationHttp` in `transport.py`, the only module in `app/` that
  imports `httpx` (`tests/integrations/test_integrations_architecture.py`). A client brings its base URL and host
  allowlist and never builds its own HTTP client.
- **`dry_run` is the default.** In `dry_run` reads go out and writes do not: `write` returns the `PlannedRequest`.
  Under pytest real network is refused, and so is `live` on any transport but an `httpx.MockTransport` (ADR 0011,
  point 8) - except in the contract run (`KNOTUM_API_CONTRACT_RUN=1`, set only by `just contract-sevdesk`) against a
  `trial` account. Tests use `httpx.MockTransport` and synthetic data. The operations alert (`alerts/`) alone has
  no `dry_run`: a planned report reports nothing (ADR 0011, point 7).
- **Never retry a write.** A write that may have reached the remote system is an `OutcomeUnknownError`; the calling
  service records it for a later reconcile - for a job's write that reads first and finds its own effect, the job is
  that record and its retry the reconcile (ADR 0011, point 4). Calls run synchronously from services, from a job's
  handler (`calendar.tag_event` in `app/services/calendar/tagging.py`, `calendar.sync` in `sync.py` beside it) and
  from the jobs worker's reports (`post_alert`), so a client that repeats a read bounds it in attempts and in total
  time (Graph: `MAX_ATTEMPTS`, `READ_DEADLINE_SECONDS`).
- **Errors stay internal.** Integration errors (`errors.py`) are no `DomainError`; the calling service decides what
  an API client sees. No message, log line or `repr` carries a credential, a header, a query, a body or an id:
  a path is named by its template (`path_template`), or by the caller's `template` where an object segment could
  pass for a route word (a mailbox, a webhook token).
- **Imports.** This package imports only `app.core` and itself; `app/core/` imports nothing from it but the
  settings `app/core/config.py` nests (`tests/integrations/test_integrations_architecture.py`).
- **Ids are configuration.** Account-specific ids (contact person, units, custom fields) come from settings, never
  from literals in code.
- **Fixtures only through the recorder.** `Recorder` in `recording.py` writes them under
  `tests/fixtures/<integration>/<run id>/`, scrubbed, and never overwrites one; `tests/test_fixture_scan.py`
  checks them. Never hand-edit a recorded fixture. Graph's are the exception: synthetic, built from the
  maintainer's redacted SP-CAL summary (`tests/fixtures/graph/README.md`), and rebuilt from a new summary, never
  patched.
- **Live calls need the maintainer's go.** `just sevdesk-doctor`, `just contract-sevdesk` (`@pytest.mark.contract`,
  skipped in every other run) and `just sevdesk-spike` (`scripts/sevdesk_spike.py`) reach sevDesk; an agent runs
  the trial recipes only after the maintainer's go in the session, and `just sevdesk-doctor live` never. No test,
  CI job or agent session reaches Microsoft Graph - only the maintainer's runs of `scripts/graph/` and the deployed
  the knotum API do: `GraphClient` treats the tenant as a `live` account, and on a real transport no test run, the
  contract run included, may use `live`. No test, CI job or agent session reaches Discord either: `post_alert`
  always sends, so tests run it on an `httpx.MockTransport` only. `read_form` (a POST sent as a read) is the Graph
  token request's alone (`tests/integrations/test_integrations_read_form.py`).
