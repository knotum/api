# Spec: Test budget (a written test contract, and fewer tests that guard it)

> Status: Implemented (2026-12-08); accepted 2026-12-05 | Arc `test-budget`
> Decisions E-01 to E-08 are the maintainer's (2026-12-05) and closed. knotum Site runs the same arc in parallel:
> the wording E-01 adds to `AGENTS.md` is shared and stays identical in both repositories, except for the table
> idiom (`pytest.mark.parametrize` here, `test.each` there).
> **Amended 2026-12-05:** since #303 pull requests use the organization's template (`knotum/.github`), which
> already carries `Tests: +N / −M` and a collapsed _Deleted tests_ block: E-05 changes no file here, and what this
> spec puts under _For the maintainer_ goes into the chat handoff (`AGENTS.md`, _Briefs and handoffs_).
> **Amended 2026-12-12:** the guard hook and its test are gone, so E-08 leaves nothing to copy; deny and ask rules
> in `.claude/settings.json` and code checks under `CLAUDECODE=1` replace them.
> **Amended 2026-12-18.** The rules below record the original rollout. The current [test budget](../../AGENTS.md#test-budget)
> requires added and deleted test titles, with reasons for deletions, under _Testing_. The `Tests: +N / −M` count
> from E-05 is no longer required. A [handoff](https://github.com/knotum/.github/blob/main/docs/agent-work.md#handoff)
> is needed only when unfinished work changes hands and the next contributor lacks context.
> Builds on [`AGENTS.md`](../../AGENTS.md) (_How we work_, _Definition of done_), the [spec guide](README.md) and
> the [agent work guide](https://github.com/knotum/.github/blob/main/docs/agent-work.md).
> Written to be executed by coding agents: every requirement names its symbols, files and checkable criteria.
>
> **Result (C1, 2026-12-08):** before is A2's branch, after is B6's, measured on the same machine; the times
> alternate A2 and B6 twice, because single runs of the same tree differ by up to 90 s there.
>
> | Measure | Before (A2) | After (B6) | Change |
> |---|---|---|---|
> | Test files | 183 | 160 | −13 % |
> | Test lines | 45,216 | 37,517 | −17 % |
> | Cases (without the contract tests) | 4,831 | 3,234 | −33 % |
> | `just check` (two runs each) | 99 s and 94 s | 80 s and 71 s | −22 % |
> | `just check-all` (two runs each) | 580 s and 566 s | 552 s and 464 s | −11 % |
> | Score `app/api/v1/auth` | 79.7 % | 81.8 % | +2.1 pt |
> | Score `app/api/v1/billing` | 88.2 % | 88.2 % | ±0.0 pt |
> | Score `app/core/auth` | 79.4 % | 88.8 % | +9.4 pt |
> | Score `app/integrations/sevdesk` | 89.7 % | 90.4 % | +0.7 pt |
> | Score `app/services/auth` | 86.0 % | 86.0 % | ±0.0 pt |
> | Score `app/services/billing` | 90.2 % | 90.1 % | −0.1 pt |
> | Mutation score, all six | 86.8 % | 87.8 % | +1.0 pt |
>
> B5-4 to B5-7 ran no mutation of their own (the maintainer's call): B6's incremental run covers them. Every
> scope directory is at least as high as in the baseline except `app/services/billing`, one mutant lower: an
> ordering by random `uuid4` ids that runs catch by chance (B2). B5-2's run found two kills its fold had lost
> (`create_client_secret` dropping `expires_at`); B5-2 restores them. `validate_access_token` accepting a token
> without `exp`, `iat` or `jti` (see the baseline) is caught now, by B6's route contract. The maintainer kept every
> E-07 deletion of #307, #310, #311, #312, #313 and #318 (2026-12-09); a follow-up test PR after the merge makes the
> ordering tests deterministic and adds the gaps that predate the arc.

## Problem statement

Agent-written tests have outgrown the code: 183 test files, about 45,200 lines and about 2,000 test functions
(4,831 collected cases), against about 22,600 lines in `app/` and `scripts/`. The DB tests alone hold 23,000 lines,
the integration tests 7,600, the API tests 6,400 and the script tests 2,100.

The maintainer reads test titles, not test code. Most tests therefore add maintenance, not confidence: a change in
behavior breaks dozens of near-identical cases, and nobody can say which of them guards something a user relies
on. There is no test contract that says what the tests are for.

## Goals

1. **A written test contract.** `docs/testing.md` says, per area, what a user relies on and what costs money,
   rights or data when wrong; every test guards a row of it.
2. **Fewer, readable tests** whose titles tell the contract, with no loss in what they catch - above all in money,
   auth and data protection.
3. **A measured safety net.** A mutation run over the billing and auth code shows that pruning lost nothing.
4. **A budget that holds.** The rules in `AGENTS.md` and the PR template keep new tests inside the contract.

## Non-goals

- **Production code.** A pruning slice changes tests and fixtures only.
- **A coverage target.** Line coverage is no contract; the mutation score of the money and auth code is the measure.
- **`.claude/hooks/`** (E-08): knotum Site rewrites `guard.test.mjs` in its arc, and this repository copies it after
  that merge.
- **Mutation runs in CI or in `just check`** (E-06).
- **knotum Site's suites.** Its arc is its own; only the shared wording is kept identical.

## Decided defaults

The maintainer's decisions (2026-12-05), closed:

| Topic | Decision | Rationale |
|---|---|---|
| **E-01 - Budget rules** | `AGENTS.md` loses "tests" from _Decide yourself_ and gains the section _Test budget_ after _How we work_, verbatim as in [Test budget rules](#test-budget-rules). Amended 2026-12-09: a deleted failing test is named in the chat handoff, since #303 removed _For the maintainer_ from the PR. | The rules an agent would break before looking them up belong in `AGENTS.md`; knotum Site carries the same words. |
| **E-02 - Review** | _Definition of done_ adds: "A review asks for a new test only where a contract row is unguarded, and lists tests in the diff that guard no contract as deletion candidates." | Reviews were a source of new tests; they now also prune. |
| **E-03 - `docs/testing.md`** | A new file in the shape of knotum Site's: principle, layers, _Contracts per area_ (billing, auth and rights, data-protection guards, migrations, calendar sync and categories, jobs, CRM; each derived from its spec), _Out of scope_ (with the configuration rule), rules. Linked from _Where to look_ ("write a test"). | One place that tells what a test is for; the contract rows are what a slice's `_Tests:_` line names. |
| **E-04 - Spec guide** | `docs/specs/README.md` gains `## Test contract` in the shape, a `_Tests:_` line in the slice template, the rule "Tests follow the contract", a slice size that counts tests, and the rule "An unattended arc lands as a stack". | A spec names what its tests guard before a slice writes one. |
| **E-05 - PR template** | A `Tests: +N / −M cases` line with the added titles and a collapsed block for the deleted ones. | The maintainer reads titles; the counts make growth visible in every PR. |
| **E-06 - Safety net** | mutmut as a dev dependency with a `just mutate` recipe, scoped to the billing and auth code under `app/`, DB tests included, its runtime recorded; not part of `just check`. A pruning slice may not lower these scores, except for mutants it shows to be equivalent. | Deleting tests is safe only when something measures what they caught. |
| **E-07 - Kept regardless** | `test_fixture_scan`, `test_local_database_guard` (`test_seed_demo_guard` until 2026-12-12), `network_guard` and the conftest guards (data protection), `test_python_version` (its docstring names a runtime-only failure), the sevDesk contract tests, every refusal of the sevDesk trial recipes, and every billing and auth test unless it duplicates another. | These guard what no other check shows before production. |
| **E-08 - Agent guard** | `.claude/hooks/` is not touched. | knotum Site rewrites `guard.test.mjs` in this arc; this repository copies it after that merge. |

Defaults the implementing agent set within these decisions, reversible:

| Topic | Decision | Rationale |
|---|---|---|
| **A - Row ids** | Every contract row in `docs/testing.md` has an id: an area prefix and a number (`BIL-3`, `AUTH-7`). A slice's `_Tests:_` line and a PR name rows by id. | "No contract row, no test" is only checkable when a row can be named. |
| **B - Mutation scope** | `just mutate` mutates `app/services/billing/`, `app/api/v1/billing/`, `app/integrations/sevdesk/`, `app/services/auth/`, `app/core/auth/` and `app/api/v1/auth/`, with every test but the contract tests and the checks that read the source mutmut rewrites (the architecture and purity checks). Models, migrations and the CLI stay out. | The sevDesk client builds the invoice drafts, so it is billing code. Declarative models yield mostly equivalent mutants. |
| **C - One database per mutant** | Under `just mutate` every test process gets its own database, created and dropped by the DB conftest when mutmut's `MUTANT_UNDER_TEST` is set; the recipe starts one throwaway Postgres for the whole run. | mutmut runs mutants in parallel; the DB tests commit in their concurrency cases and recreate the tables once per process, so a shared database would make results depend on scheduling. |
| **D - What is counted** | Cases are counted as pytest collects them without the contract tests, so a parametrize row is one case. Test lines count every `*.py` under `tests/`. A mutation score is killed and timed-out mutants over all mutants, `no tests` included, so a test whose deletion leaves code uncovered lowers it. | The same commands before and after every slice; a deleted last test must show in the score. |

## Verified behavior

| Question | Result |
|---|---|
| Does mutmut run on Python 3.15 with this suite? | mutmut 3.9.0 installs and runs on Python 3.15. Its pytest runner forks one process per mutant from a server that has collected the tests, and sets `MUTANT_UNDER_TEST` in that process (read in `mutmut/workers/isolation.py` and `mutmut/mutation/trampoline.py`). A probe over `app/services/billing/rates.py` with `tests/db/billing/test_billing_rates_api.py` and a database per process ran 97 mutants: 86 killed, 11 survived. |

## Test budget rules

The section E-01 adds to `AGENTS.md`, verbatim:

```markdown
## Test budget

- A test guards a contract in `docs/testing.md`. A new app, module or domain adds its contract there in its
  first slice, from its spec: what a user relies on, and what costs money, rights or data when wrong (auth and
  roles, money, personal data, writes). No contract row, no test.
- Within a contract, a new test needs a bug it would catch; a fixed bug gets one regression test, on the
  cheapest layer that can see it.
- Configuration is not tested for its own sake (workflows, Dockerfile, release config, lockfile, token values,
  export lists, constants, copy, agent tooling): a broken config fails the build or CI by itself. A config test
  stays only when it catches a failure nothing else shows before production, and its docstring names it.
- Scratch checks while working are fine; commit only tests that guard a contract.
- Prefer a row in an existing table (`pytest.mark.parametrize`) over a new test; a new test file needs its
  reason in the PR. No expected value computed by the code under test; no mock of the unit under test.
- A PR adds fewer test lines than code lines; more needs one sentence of reason in the PR.
- A failing test that guards no contract is deleted, not repaired; name it in the chat handoff.
- The PR body states `Tests: +N / −M cases` and lists the title of every added test; deleted titles go into a
  collapsed `<details>` block.
```

## Measurement

Every B slice states, before and after, in _How it was checked_:

| Measure | Command |
|---|---|
| Test files and lines | `find tests -name '*.py' \| wc -l`; `find tests -name '*.py' -print0 \| xargs -0 cat \| wc -l` |
| Cases | `uv run pytest --collect-only -m "not contract" -q -q` (the per-file counts, summed) |
| Suite times | `just check` and `just check-all`, wall clock (`/usr/bin/time -p`) on an otherwise idle machine |
| Mutation scores | `just mutate`: the score per scope directory (default D), and the mutants whose status changed |

### Baseline

Recorded by A2 on its own branch (`main` plus A2) at the arc's start (2026-12-05 to 2026-12-07), on one machine
and in one series with the measures of every B slice, so that before and after compare.

| Measure | Value |
|---|---|
| Test files and lines | 183 files, 45,216 lines (`app/` and `scripts/`: 22,630 lines) |
| Cases | 4,831 collected without the contract tests |
| `just check` | 79.5 s wall clock, 3,366 tests (idle machine) |
| `just check-all` | 485 s wall clock, 4,831 tests (idle machine) |
| `just mutate` | 4,895 mutants in 280 min (idle machine) |

| Scope directory | Killed | Timeout | Survived | No tests | Score |
|---|---|---|---|---|---|
| `app/api/v1/auth` | 188 | 0 | 43 | 5 | 79.7 % |
| `app/api/v1/billing` | 120 | 0 | 16 | 0 | 88.2 % |
| `app/core/auth` | 319 | 0 | 78 | 5 | 79.4 % |
| `app/integrations/sevdesk` | 672 | 0 | 77 | 0 | 89.7 % |
| `app/services/auth` | 1,829 | 7 | 300 | 0 | 86.0 % |
| `app/services/billing` | 1,106 | 9 | 121 | 0 | 90.2 % |
| All | 4,234 | 16 | 635 | 10 | 86.8 % |

A first run beside other test suites had counted 89.2 % (44 timeouts, 4,324 killed): under load, mutants time out
and tests fail that pass on an idle machine. A sample of the idle run's survivors, rerun one by one, survives
again - among them `validate_access_token` accepting a token without `exp`, `iat` or `jti`, which no test sends.
The idle run above is the baseline. Two mutants of `app/services/billing` that change an ordering by random `uuid4`
ids are caught by chance from run to run; a slice names them, not counts them as a loss.

## Success metrics

- No mutation score of `just mutate` is lower after the arc than in A2's baseline, except for mutants a slice
  showed to be equivalent.
- The suite is markedly smaller in lines and cases; the before/after table in C1 shows by how much.
- `just check` and `just check-all` are faster than in A2's baseline.

## Requirements

### Must-have (P0)

Standing criteria, for every slice:

- [x] `just check` is green; `just check-all` for A2, B5 and B6.
- [x] A pruning slice (B, C) changes nothing under `app/`, `scripts/`, `migrations/` or `.claude/hooks/`
      (B2 only rewrote the test path that `app/integrations/transport.py`'s docstring and
      `app/integrations/AGENTS.md` name, by `AGENTS.md`'s rule on moved code).
- [x] A B slice states the measures of [Measurement](#measurement) before and after, and its `Tests:` line.
- [x] Every test the slice keeps or adds guards a row of `docs/testing.md`; the debatable deletions are listed for
      the maintainer.
- [x] Nothing in E-07 is deleted unless it duplicates another test, and then only with the maintainer's answer.

Review levels: `deep` for B1, B3, B4, B5-2, B5-3, B5-7 and B6 (money, auth, migrations or data protection);
`evidence` for the others.

**A1 - Rules.**
- _Technique:_ E-01 to E-05: `AGENTS.md` (_Decide yourself_, the section _Test budget_, _Definition of done_, a row
  in _Where to look_), `docs/testing.md`, `docs/specs/README.md`; E-05 is the organization's template (see the status block).
- _Tests that change:_ none.
- _Tests:_ none.
- _Acceptance criteria:_
  - [x] `AGENTS.md`'s _Test budget_ equals [Test budget rules](#test-budget-rules) character for character.
  - [x] `docs/testing.md` has a row id for every contract row and a source (spec, ADR or `AGENTS.md` rule) per area.
  - [x] The spec guide holds the five changes of E-04; the template has the `Tests:` line and the `<details>` block.

**A2 - Baseline.**
- _Technique:_ E-06: mutmut in the `dev` dependency group, `[tool.mutmut]` in `pyproject.toml` with the scope of
  default B, `just mutate` (default C) and `mutants/` in `.gitignore`; the per-process database in
  `tests/db/conftest.py`.
- _Tests that change:_ `tests/db/conftest.py` (default C).
- _Tests:_ none.
- _Acceptance criteria:_
  - [x] `just mutate` runs from a clean checkout and prints the scores per scope directory.
  - [x] The [baseline](#baseline) holds the times of `just check` and `just check-all`, the counts and the scores,
        with the mutation run's runtime.

**B1 - Root config and logging tests.**
- _Technique:_ delete `tests/test_release_config.py` and `tests/test_triage_workflow.py`; reduce
  `tests/test_db_settings.py`, `tests/test_billing_settings.py` and `tests/test_calendar_settings.py` to "a malformed
  value stops the start"; prune `tests/test_logging.py` and `tests/test_errors.py`; E-07 stays.
- _Tests that change:_ the seven files named.
- _Tests:_ OPS-1, OPS-2, OPS-5, DP-4, DP-5, DP-7, BIL-2, CAL-2, API-3.
- _Acceptance criteria:_
  - [x] The kept settings tests are one table per settings class; scores not lower.

**B2 - Architecture tests.**
- _Technique:_ one test per import boundary (`tests/test_*_architecture.py`, `tests/api/test_*_architecture.py`,
  `tests/integrations/test_integrations_architecture.py`); the tests of the checker itself go. import-linter may
  replace them if that needs less code (reason in the PR; a dev dependency).
- _Tests that change:_ the architecture tests named; the purity checks in `tests/test_billing_calendar_rules.py` and
  `tests/test_calendar_category_rules.py`.
- _Tests:_ OPS-4, DP-8, BIL-5, BIL-8, BIL-20.
- _Acceptance criteria:_
  - [x] Each boundary named in `AGENTS.md` and `docs/ARCHITECTURE.md` has exactly one test, and breaking it fails
        that test (shown once, in the PR).

**B3 - Script tests.**
- _Technique:_ `tests/scripts/`: the maintainer-run Graph probes and recorders keep only the tests of their refusals
  and safety defaults.
- _Tests that change:_ `tests/scripts/`.
- _Tests:_ DP-3, DP-4, DP-6, DP-9.
- _Acceptance criteria:_
  - [x] Every refusal and safety default of `scripts/graph/` keeps a test.

**B4 - Integration tests.**
- _Technique:_ `tests/integrations/` but its architecture test: per external endpoint one test that pins the
  request we send; responses, error mapping, retries and pagination as tables; the rest goes.
- _Tests that change:_ `tests/integrations/`.
- _Tests:_ BIL-13 to BIL-18, CAL-5, CAL-7 to CAL-9, CAL-17, CAL-18, JOB-14, DP-1.
- _Acceptance criteria:_
  - [x] One request-pinning test per endpoint the clients call; the score of `app/integrations/sevdesk/` not lower.

**B5-1 to B5-7 - DB tests,** one slice per folder, with the root unit tests of the same area.
- _Technique:_ merge cases into parametrized tables, remove behavior already asserted on another layer (API vs
  service), move pure checks to the unit layer, share fixtures. The slices:
  - B5-1 `tests/db/crm/` and `tests/db/models/` - CRM-1 to CRM-16, API-6, API-7.
  - B5-2 `tests/db/auth/` and `tests/db/test_auth_service.py` - AUTH-4 to AUTH-23.
  - B5-3 `tests/db/billing/`, `tests/test_billing_calendar_rules.py`, `tests/test_billing_backfill_file.py` -
    BIL-1 to BIL-21.
  - B5-4 `tests/db/jobs/`, `tests/db/test_worker_heartbeat_service.py`, `tests/workers/` - JOB-1 to JOB-15,
    AUTH-22.
  - B5-5 `tests/db/calendar/`, `tests/test_calendar_category_rules.py`, `tests/test_calendar_mailbox_inputs.py` -
    CAL-1 to CAL-18.
  - B5-6 the rest of `tests/db/` - API-6, API-7, OPS-3.
  - B5-7 `tests/db/test_migration_apply.py` and `tests/test_migrations.py` - MIG-1 to MIG-6.
- _Tests that change:_ the slice's files and their fixtures.
- _Tests:_ the rows named per slice.
- _Acceptance criteria:_
  - [x] `just check-all` is green; the scores not lower.

**B6 - API and auth unit tests.**
- _Technique:_ `tests/api/` and `tests/auth/` as in B5; one test per endpoint keeps its status codes and
  permissions.
- _Tests that change:_ `tests/api/` but its architecture tests, `tests/auth/`.
- _Tests:_ API-1 to API-6, AUTH-1 to AUTH-3, AUTH-6, AUTH-18, BIL-1, CAL-10, CAL-13, CRM-14, CRM-16, OPS-3.
- _Acceptance criteria:_
  - [x] Every route keeps a test for its status codes and its scopes; `just check-all` green; scores not lower.

**C1 - Status.**
- _Technique:_ this spec's status block gets the before/after table; the spec is marked Implemented.
- _Tests that change:_ none.
- _Tests:_ none.
- _Acceptance criteria:_
  - [x] The table holds test files, test lines, cases, `just check` and `just check-all` time and the scores.

## Test contract

This arc adds no behavior, so it adds no contract rows of its own. Its guard is the measurement: the mutation
scores of `just mutate` may not fall, and the counts show the budget. A1 writes the rows every other area's tests
guard.

## Timeline / phasing

One stack, in this order: the spec, A1, A2, B1, B2, B3, B4, B5-1 to B5-7, B6, C1. Planned phases run on their own:
no slice waits for a merge. Shared files: this spec and `docs/testing.md` (every slice may tick boxes or correct a
row), `tests/db/conftest.py` (A2 and the B5 slices), the architecture tests in `tests/api/` (B2 takes them, B6
leaves them). Each slice rebases and keeps the other's lines.

## Rules for implementing agents

- A pruning slice changes tests and fixtures only, never production code. A test that looks like it found a real
  bug: stop that deletion and name it under _For the maintainer_.
- Every B slice states the mutation scores and suite times before and after; `just check-all` is required for B5
  and B6.
- Pruning PRs are `test:` or `chore:` (no release), at the review level named above.
- Ask (one numbered message, each with a proposal) only for a deletion that would lower a mutation score or touches
  E-07. Everything else: decide, with the reason under _For the maintainer_.
- A test that fails after pruning because it guards no contract is deleted, not repaired, and named under _For the
  maintainer_.
