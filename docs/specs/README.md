# Specs

Use the [shared spec pattern](https://github.com/knotum/.github/blob/main/docs/spec-pattern.md) for scope,
decisions, acceptance criteria and progress. Follow [API rules](../../AGENTS.md) and
[the local test contract](../testing.md). A spec states whether it is the decision record. Otherwise put
lasting decisions in [ADRs](../decisions/).

## Shape

Use lettered **Decided defaults** with rationale, **Verified behavior** for probes, design sections for
interfaces and error catalogs, and success metrics. Group requirements into must-have (P0), nice-to-have
(P1) and future considerations (P2). Keep stable IDs such as `P0-3`. Preserve historical tracking references.

## What makes a spec work for agents

- Name the modules, symbols, routes and migrations involved. Flag closed catalogs where a new error, scope
  or decision requires a maintainer answer.
- Add a _Tests that change_ line listing existing tests the slice may edit. Treat an unexpected change to
  another assertion as a finding. Older specs inherit their test contract from the testing guide.
- A slice describes what to verify. Several slices can share an issue or PR, and one slice can span PRs.
  Keep dependencies, required checks and approval points explicit. Count migrations and tests when sizing
  a review. Exclude docs and generated files. Say which slices share files. Regenerate `openapi.json`
  instead of resolving conflicts by hand.

## Rules

Record moved code in the status block and update paths. A spec supplements the agent guide. Ask when
they contradict one another. See the [authentication](user-authentication.md), [CRM](crm-api.md),
[API conventions](api-conventions.md) and [release](release-flow.md) specs for examples.
