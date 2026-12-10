# Specs

A spec is the work order for one arc: why it exists, what is decided, and slices an agent can implement without
asking back. It is also the plan - progress shows in its checkboxes and its status block; the work on it runs
through issues ([workflow](../process/workflow.md)). The reference specs
are [`user-authentication.md`](user-authentication.md), [`crm-api.md`](crm-api.md),
[`api-conventions.md`](api-conventions.md) and [`release-flow.md`](release-flow.md).

## Shape

```text
# Spec: <Arc> (<what it covers, in a few words>)

> Status: Draft | Accepted | In progress - <slices done> | Implemented (<date>) | <domain arc>
> **Amended YYYY-MM-DD:** <what changed and why, one sentence>.
> Builds on <ADRs, specs>. Written to be executed by coding agents: every requirement names its symbols, files
> and checkable criteria.

## Problem statement
## Goals
## Non-goals
## Decided defaults          | Topic | Decision | Rationale |, one lettered row per decision (A, B, ...)
## Verified behavior         | Question | Result |, what was probed and how
## <Design sections>         target shape, route map, error catalog - what a slice's Technique points to
## Success metrics
## Requirements
### Must-have (P0)           standing criteria first, then P0-1, P0-2, ...
### Nice-to-have (P1)
### Future considerations (P2)
## Test contract             what the arc's tests guard, per layer: what a user relies on, and what costs money,
                             rights or data when wrong; the first slice adds it to docs/testing.md
## Decided (formerly open questions)
## Open questions
## Timeline / phasing        waves, stack order, shared files
## Rules for implementing agents
```

A slice:

```markdown
**P0-3 - <Name>.**
- _Technique:_ the symbols, files and steps - `resolve_token_scopes` in `scopes.py`, one Alembic revision.
- _Tests that change:_ the existing tests this slice may edit, by name; every other test stays as it is.
- _Tests:_ the contract rows this slice guards, or "none".
- _Plan:_ [task plan](../plans/<spec>-<phase>.md), only when a phase needs one.
- _Acceptance criteria:_
  - [ ] a statement a reviewer can check, with the command or the test that shows it.
```

## What makes a spec work for agents

- **Decisions are closed.** The decision table gives each choice its rationale, so an agent applies it instead of
  reopening it; *Non-goals* mark what is left out on purpose, not by oversight.
- **Facts are separated from assumptions.** *Verified behavior* records what was probed (framework behavior,
  GitHub, a live API) and how; anything not verified says so.
- **Every requirement names its symbols and files** and has criteria a reviewer can check, ticked in the PR that
  fulfils them.
- **A slice fits one review.** It lands as one PR and adds at most about 400 lines of code and tests, migrations
  included; docs and generated files (`openapi.json`, `uv.lock`) do not count, nor do deletions, pure moves and
  renames. Many files count against it even when each is small. The maintainer then reads it in one sitting. A
  larger requirement is split into several, one slice each.
- **Tests follow the contract.** A spec names what its tests guard before any slice writes one; a spec without a
  test contract is not ready, and a test outside it needs a reason in the PR. A spec written before the test budget
  takes its contract from [`docs/testing.md`](../testing.md).
- **Edits to tests are declared.** *Tests that change* lists the tests a slice may touch, so a changed assertion
  elsewhere is a finding, not a fix.
- **Standing criteria** hold for every slice (an import boundary, no secret in a log, `just check-all` green) and
  are ticked with the last one.
- **The order is explicit.** The timeline names waves, the stack order, the files two slices share and how to
  resolve them - `openapi.json` is regenerated, never merged by hand.
- **Closed catalogs stop the agent.** If a requirement seems to need a new error class, scope or decision, the
  rules say stop and report.
- **An unattended arc lands as a stack**, one PR per slice; only the slice that makes the change visible is `feat:`
  or `fix:`, the others `refactor:`, `test:` or `chore:`. A mechanical change (moves, renames, generated code) may
  land as one large PR with `Review: evidence`; money, auth and data protection never do.

## Rules

- A spec's *Rules for implementing agents* apply in addition to [`AGENTS.md`](../../AGENTS.md); if they contradict
  it, ask.
- Progress shows in the checkboxes and the status block: a slice PR ticks its own boxes, and a change of
  course gets an **Amended** line with its date. Moved code gets a status line saying what moved where.
- A spec's arc belongs to a Feature issue, and its PR says `Part of #<feature>`; once it is merged, each slice
  gets a Task issue that links the slice and copies nothing ([workflow](../process/workflow.md)). Existing
  `> Tracking:` lines stay as history.
- A task plan for a phase lives versioned in `docs/plans/`, linked from the slice as `_Plan:_`; it replaces tool
  defaults such as `docs/superpowers/`. Briefs and handoffs never become files ([`agent-work.md`](../agent-work.md)).
- A spec that is also the decision record says so in its status block; otherwise a lasting decision gets an ADR in
  [`docs/decisions/`](../decisions/).
