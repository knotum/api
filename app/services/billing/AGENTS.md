# app/services/billing

The rules for the billing services; the repository's [`AGENTS.md`](../../../AGENTS.md) applies too, and so do the
billing spec's [Rules for implementing agents](../../../docs/specs/billing.md#rules-for-implementing-agents). The
services are described in [`docs/ARCHITECTURE.md`](../../../docs/ARCHITECTURE.md#billing).

- **`texts.py` is the one home of family-visible German text**, each constant verbatim from the spec's
  [Family-visible texts](../../../docs/specs/billing.md#family-visible-texts) (`test_texts_match_the_spec`).
- **`texts.py`, `money.py`, `berlin.py` and `builder.py` are pure**: plain data in and out, no session, no
  integration, no clock; `money.py` and `builder.py` hold no `float` (`tests/test_architecture.py`). A price comes
  only from `amount_cents` over `resolve_rate`.

## Money rules

Copied verbatim from the spec's [Money rules](../../../docs/specs/billing.md#money-rules); a change starts there.

They are absolute. A slice that cannot keep one stops and reports.

| # | Rule | Checked by |
|---|---|---|
| 1 | Money is `int` cents. No `float` near an amount; an amount from sevDesk goes through `Decimal` into cents once, and an amount to sevDesk leaves as an exact decimal string. | Architecture test (SF5-2); parsing tests (SF1-2). |
| 2 | The rate is frozen on each position at the preview. A later rate change touches no charge. | Fingerprint and charge tests (SF5-4, SF2-3). |
| 3 | Quarter-hour rule: cents per hour divisible by 4, minutes by 15. There is no rounding code. Needing to round means stop. | `ck_rate_quarter_hour_cents`, `ck_lesson_quarter_hour_minutes` (SF2-1); `ck_lesson_charge_quarter_hour_minutes`, `ck_lesson_charge_quarter_hour_cents` (SF5-3); the exactness test (SF5-2). |
| 4 | Issued is immutable. An issued invoice's charges and snapshot change only through `mark-cancelled`. | Route tests (SF6-2). |
| 5 | One active charge per lesson, on whatever path. A correction voids and rebooks; it never deletes a charge. | `uq_lesson_charge_active` (SF5-3, SFP-1b). |
| 6 | No stored balance. A balance is a sum of active entries minus active charges. | Statement test (SFP-1c). |
| 7 | Builders are pure: no session, no network, no clock. | Architecture test (SF5-2, SF4-2). |
| 8 | A pending row is committed before the call. A POST is never retried. `failed` needs proof; everything unproven is `unknown`, resolved only by a reconcile. | Create tests and their mutation probes (SF6-1). |
| 9 | Times are stored in UTC and billed in `Europe/Berlin`, daylight saving included. | Tests in the weeks of both clock changes (SF2-2, SF4-3, SF5-1). |
| 10 | After a create, the sum read back equals the local sum to the cent - or the invoice is flagged. | Read-back test (SF6-1). |
| 11 | Scenarios and golden fixtures change only in their own PR, never together with money logic. A recorded fixture is recorded again, never edited. | The independent review: the diff of a logic PR holds no scenario, golden or recorded file. |
| 12 | The reviewer runs the mutation probes in person: the session that reviews a money PR breaks each named rule again and sees the named test fail. | The review's conclusion in the PR. |
| 13 | A sevDesk read error never changes money, and no charge is voided on a click alone: sevDesk is read first. | Refresh, discard and cancel tests (SF6-2, SFP-2b). |
| 14 | A lesson with charge history is never hard-deleted. | No delete route (SF2-2); import tests (SF4-3); `ON DELETE RESTRICT` (SF5-3). |

A money PR is accepted when the signed-off scenarios pass exactly, its mutation probes are ticked, and the
independent review has no open finding.
