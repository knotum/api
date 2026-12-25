# Spec: WhatsApp inbox

> Status: Draft, 2026-12-26. A00 in review. No implementation or connected account.
> [API feature #501](https://github.com/knotum/api/issues/501) · [Site feature #464](https://github.com/knotum/site/issues/464)
> This spec records product choices D1–D15. It proposes the API contract. Lasting integration decisions belong in a new [ADR](../decisions/).

## Problem and scope

An administrator answers a parent in the business phone app. The inbox should show this reply after delivery, even if the parent changed numbers. Opening the portal must leave the conversation alone.
P0 proves this with synthetic observations on one business connection. P1 covers a separately reviewed inbound integration. The API owns shared state and rules. Site owns presentation, navigation and local read position. Consumers pull data.
Exclude sends, read receipts, typing indicators, address-book imports, group chats, media downloads, forwarding by email and automated analysis from P0 and P1.

## Verified behavior

Source review on 2026-12-26. No provider, device or database probe.

- The [project sketch](../PROJECT.md) and [ADR 0009](../decisions/0009-bot-owns-its-discord-workflows.md) separate shared data from frontend workflows. [ADR 0011](../decisions/0011-integration-jobs-and-graph-notifications.md) accepts Graph signals only. It does not cover incoming message content.
- [ContactInfo](../../app/core/db/models/core/contact_info.py) enforces uniqueness per party, type and value. The [schema](../DATABASE_SCHEMA.md) provides neither a global phone owner nor a reliable tutoring end date.
- [PageParams](../../app/api/v1/common/pagination.py) uses limit and offset. [require_password_login_scopes](../../app/core/auth/dependencies.py) can require both a live password session and named scopes. The existing [no-store policy](../../app/api/v1/common/no_store.py) detects responses carrying plaintext secrets.

## Decided defaults

| Decision | Behavior and reason |
| --- | --- |
| A · D2 | The first inbox reads chats and can assign an existing person. Replies stay on the phone so viewing a request cannot answer it. |
| B · D3 | Keep available individual history as context. Only new activity from launch affects the open list, avoiding a backlog of old questions. |
| C · D4, D11 | One entry and reply status per identified person. Any incoming message, even thanks, opens it. A later confirmed reply to any linked number answers it. This rule needs no content inference. |
| D · D6, D7 | Match a unique person by exact phone. Otherwise allow a manual choice. Keep children as context so a shared family relationship never identifies the writer. |
| E · D8 | Keep history during the customer relationship, then six calendar months from its verified end. The last relevant arrangement matters when siblings finish separately. |
| F · D9, D10 | An inquiry without tutoring expires 90 days after the last message. An unassigned chat gets a separate review flag on day 75 and expires on day 90 if still unresolved. This leaves time to recognize a new number. |
| G · D1, D5, D12–D15 | Later work keeps commitments, optional classification and delegated assistant reads separate from the reply rule. An answered question can leave a promise outstanding. |

## Proposed design

**Storage.** Add a `messaging` model package. A connection identifies the portfolio, business account and receiving number. Its UTC `live_from` survives restart. Each source represents a peer within that connection. A peer alias is unique by connection, kind and value. Prefer a scoped provider identity. A phone may be absent. Reject ambiguous alias joins. One current link per source stores the person, automatic or manual origin, change time and manual actor. A message stores internal ID, source, connection, external message ID, original instant, direction, kind, text or placeholder, and independent history and live flags. Enforce connection consistency and uniqueness on connection plus external message ID. Index source, time and ID. Union flags on replay. Flag contradictory identity, direction or time.

**Resolution.** Apply [normalize_contact_value](../../app/services/crm/inputs.py) to the external peer number. Count distinct matching parties before filtering display data. Only one party of type person qualifies. Missing, invalid, shared or company-only matches remain separate. Manual selection survives replay. Show authorized children via `parent_of`. Never infer a payer or merge different parents. Link changes recompute the affected groups from original times. Preserve message provenance.

**State.** Group authorized sources within each connection by linked person, falling back to the individual source. A message counts when observed live and its original time is at or after launch. An imported twin of a live message still counts once. Let I and O be the latest eligible incoming and confirmed outgoing times. Return `open` when I exists and either O is absent or I ≥ O. Ties remain open for review. Otherwise return `answered` if O exists, else `history_only`. Omit empty sources. Receipts and views create no message. Unsupported media contributes one timed placeholder. Use the same grouping before filtering, counting and paging. Read the total and items from a consistent snapshot.

### HTTP and access matrix

Proposed routes under `/api/v1/messaging`, using [API conventions](api-conventions.md). Require a `PasswordCaller` through `require_password_login_scopes`. Read means both proposed `messaging:read` and full `crm:read`. Assignment also requires proposed `messaging:assign`.
Add approved grants to [ROLE_SCOPES](../../app/core/auth/roles.py) for the administrator and the portal's delegated ceiling. Keep them out of [VOUCHED_SCOPES](../../app/core/auth/scopes.py). No application-only principal, role branch or assistant access.

| Route | Access | Contract |
| --- | --- | --- |
| `GET /conversations` | Read | Optional `status=open`. Return grouped entries by latest activity and ID descending. Omit the filter for all retained chats. |
| `GET /conversations/{id}/messages` | Read | Resolve current membership from an authorized source anchor. Return messages by original time and internal ID descending. |
| `GET /sync` | Read | Last accepted and processed times, history progress and safe warning codes. A failed sync must be distinguishable from no activity. |
| `PUT /conversations/{id}/sender` | Read and assign | Use the unassigned source ID. Accept only `person_id`. Return the current grouped entry, source and person references. |

Use `ApiModel`, one `PageParams` subclass per list and `Page[T]` with `items`, `total`, `limit` (1–100, default 50) and `offset` (default 0). Refresh after regrouping. An anchor can be the earliest source by creation time then UUID.
Entries need an opaque `id`, safe label, `person_id` or `assignment_source_id`, authorized `related_students`, excerpt, last activity, status and `review_due_at`. Each message needs a stable opaque `id` for deduplication, source, permitted number or label, original time, direction, content type, visible text and provenance. Keep provider IDs internal. Use [party search](../../app/api/v1/crm/parties.py) for the picker. Assignment writes no contact info. Lock the source, recheck the person and access, and return the current result on a same-person retry.
Use the normal error envelope. Missing credentials give 401, insufficient rights 403 and invalid inputs 422. Propose a common 404 for absent or inaccessible targets and 409 for a competing assignment. Review new codes and the extension of `Cache-Control: no-store` to messaging responses and errors before implementation.

## P0 · Offline inbox

Use the [test contract](../testing.md). Use Europe/Berlin for display. Each event retains its original timestamp even when received late. Exercise delivery permutations with synthetic data. No integration account is needed.

| Case | Expected result |
| --- | --- |
| F01–F02 | Two questions at 09:00 and 09:01, a reply at 09:05, another question at 09:07. Two views, a retry and late arrival of the reply leave four messages and one open entry. |
| F03, F13 | Import yesterday's question, receive today's question, import an old reply, receive the current reply, replay history. Open counts are 0, 1, 1, 0, 0. Importing history last gives the same final timeline. |
| F04, F11 | Every acknowledgement reopens a chat. Receipts, views, typing and duplicate deliveries leave status alone. |
| F05, F06, F12, F14, F15 | Either overlap order produces one eligible message for the shared ID. Pre-launch events remain context. Launch itself counts. Opposite directions at the same second stay open in either order. |
| F07–F10, F16 | Two linked numbers give counts 1, 0, 1 after question, reply and new question. Late linking recalculates past replies. A different parent cannot close the chat. Each unassigned source remains visible. |

**A00 · Record the contract** (P0-1, after the API Feature)

- _Technique_ — Map decisions to [testing](../testing.md) and agree on the Site boundary.
- _Check_ — Review the access matrix against Site. _Tests that change_ — none, documentation only.
- [x] Every requirement has a test layer and all link targets resolve.

**A01 · Reduce eligible messages** (P0-1, after A00)

- _Technique_ — Create pure rules in `app/services/messaging/` with an injected cutoff and an explicit source map.
- _Check_ — None visible. _Tests that change_ — none. Add MSG-1, MSG-2 unit tables for F01–F16.
- [ ] Replacing original time with delivery order breaks F02. Both tie orders stay open.

**A02 · Store sources and messages** (P0-2, after A00 and schema approval)

- _Technique_ — Add models, [exports](../../app/core/db/models/__init__.py), one Alembic revision from the current head and the schema reference. Protect person deletion with [EXTERNAL_LINKS](../../app/services/crm/parties.py).
- _Check_ — None visible. _Tests that change_ — [migration chain][mig] including `_APPLICATION_SCHEMAS`, [CRM deletion][delete] and new MSG-2 and MSG-3 DB cases.
- [ ] Upgrade, downgrade and re-upgrade pass. Reject cross-connection references. A linked party returns `party_in_use`.

**A03 · Accept a normalized observation** (P0-2, after A01, A02)

- _Technique_ — Upsert inside the caller’s session. Keep the original sender and cutoff, including a stable peer with no phone.
- _Check_ — None visible. _Tests that change_ — none. Add MSG-2 DB coverage for F02, F03, F05 and F12–F15.
- [ ] Two concurrent deliveries and a restart leave one message with both flags when applicable.

**A04 · Resolve and assign senders** (P0-2, after A03)

- _Technique_ — Implement D6 and D7 with source locking and exact lookups. Keep the CRM independent of messaging.
- _Check_ — None visible. _Tests that change_ — none. Add MSG-3 unit and DB cases alongside CRM-4 and CRM-5.
- [ ] Only a unique person links automatically. A manual selection wins on replay. A parent has two related children and one entry.

**A05 · Query the grouped inbox** (P0-3, P0-9, after A04)

- _Technique_ — Project status and membership from authorized sources in the database. Fetch CRM context in batches.
- _Check_ — None visible. _Tests that change_ — none. Add MSG-4 DB cases for F07–F10 and F16 across page boundaries.
- [ ] A reply from another source outside the requested page still changes the correct group. Totals and detail agree.

**A06 · Calculate retention without deletion** (P0-6, P0-7, P0-8, after A01)

- _Technique_ — Inject synthetic lifecycle facts and a clock. Distinguish keep, review and due. Treat missing or stale linked facts as a review exception.
- _Check_ — None visible. _Tests that change_ — none. Add MSG-6 unit cases for siblings, month ends, daylight saving and days 75, 89 and 90.
- [ ] Reactivation cancels expiry. A new message resets the D9/D10 timer. A receipt or import time cannot extend it.

**A07 · Guard access and caching** (P0-3, after A00 and catalog approval)

- _Technique_ — Extend `Scope`, role grants and [scope seeding](../../app/services/auth/scopes.py). Extend the cache policy in a distinct step alongside AUTH-25, preserving coverage on existing routes.
- _Check_ — None visible. _Tests that change_ — [role scopes](../../tests/auth/test_roles.py), [route contract][routes] and MSG-5 cases. Separate password-session coverage from self-service stubs.
- [ ] Partial grants, applications, vouched users and expired sessions cannot exceed their rights. Existing routes keep their guarantees.

**A08 · Expose the three reads** (P0-3, after A05, A06, A07)

- _Technique_ — Register `app/api/v1/messaging/` with the [router](../../app/api/v1/router.py) and [OPENAPI_TAGS](../../app/api/v1/common/openapi.py). Supply synthetic sync facts in tests only.
- _Check_ — None visible. _Tests that change_ — [routes][routes] and [layer checks][layers]. Cover combined grants, envelopes, cache headers and pagination under MSG-4 and MSG-5.
- [ ] The generated contract covers list, timeline and sync. No receipt or external request occurs. Hidden sources reveal nothing.

**A09 · Assign a source** (P0-3, P0-9, after A08)

- _Technique_ — Bind the PUT to A04 using the shared [DBSession](../../app/core/db/dependencies.py). Keep person creation and phone writes out.
- _Check_ — None visible. _Tests that change_ — [routes][routes] plus MSG-3 and MSG-5 database checks for denial, conflict, retry and rollback.
- [ ] A different winner causes 409. Repeating the same choice succeeds. F08 returns one answered entry.

**A10 · Exercise the offline contract** (P0-5, after A09)

- _Technique_ — Run the synthetic walkthrough in the local test harness against disposable PostgreSQL. Do not expose a seed route.
- _Check_ — Compare the walkthrough and scope-loss results with Site. _Tests that change_ — none. Add MSG-1 through MSG-6 integration coverage only where lower layers leave gaps.
- [ ] The generated client and API agree on four operations. F01 and F02 finish identically. No send, model call or receipt occurs.

**P0-4 and P0-5 · Site and independent review.** Site tests its German list, detail and assignment against synthetic data, then the released contract. Q00 follows A10 and Site S06. Compare F01, F07, F08 and F10 on desktop and tablet. Check denied access, stale sync and no WhatsApp side effects before considering P0 complete.

## P1 · Gated delivery and retention

P1 is optional for the offline demonstration. It is required for real traffic. No provider has been chosen. V00 and V01 may run in parallel with P0. Keep live intake and destructive work disabled throughout development.

**V00 · Qualify Coexistence delivery** (P1-1, independent)

- _Technique_ — Assess current partner documentation for inbound messages, confirmed app echoes, history, device support, origin proof, retries and processing terms.
- _Check_ — Review evidence without onboarding. _Tests that change_ — none. Record evidence and unknowns for MSG-7.
- [ ] The maintainer can distinguish verified capabilities, unsupported cases and claims needing a controlled pilot.

**V01 · Identify lifecycle authority** (P0-6 to P0-8, P1-1, independent)

- _Technique_ — Name the owner and source for prospect, active and ended states. Resolve import age, clock semantics, reactivation and unknowns.
- _Check_ — Inspect the state table. _Tests that change_ — none. Record MSG-6 examples.
- [ ] An approved transition table handles the final sibling, month-end and late assignment. Neither role nor silence proves an end.

**V02 · Decide whether to admit message content** (P1-1, after A00, V00, V01)

- _Technique_ — Propose a new ADR covering origin, account binding, allowed content, processor review, retention, replay, recovery and shutdown.
- _Check_ — Review the ADR before W01. _Tests that change_ — none. Document MSG-7 conditions.
- [ ] The decision states when to decline intake. An unverified callback or unresolved history path blocks activation.

**L01 · Read lifecycle facts** (P1-1, after V02, A04, A06 and approved source)

- _Technique_ — Feed verified facts into the pure policy. Report dry-run counts and exceptions. Scope any new CRM workflow separately.
- _Check_ — None visible. _Tests that change_ — none. Add MSG-6 database checks.
- [ ] Shared contacts, inactive arrangements, stale evidence and overdue imports produce explainable outcomes without deleting data.

**L02 · Enforce expiry safely** (P1-1, after L01, A09 and approved retention policy)

- _Technique_ — Mask expired reads. Register a disabled, bounded pass in [PASSES](../../app/workers/housekeeping.py). Lock and recheck facts, activity and assignment. Clear dependent content and retain only approved replay guards.
- _Check_ — None visible. _Tests that change_ — [housekeeping cycle](../../tests/workers/test_housekeeping_cycle.py) and MSG-6 race, retry and restore cases.
- [ ] A change before expiry prevents a stale purge. Deleted text cannot reappear after replay or restore. CRM people and other accounts survive.

**W01 · Translate the approved envelope** (P1-2, after V02, A03 and accepted ADR)

- _Technique_ — Isolate wire parsing. Handle all entries, app echoes, history chunks, status events, optional identity fields, controls and declined history.
- _Check_ — None visible. _Tests that change_ — none. Add synthetic MSG-7 adapter cases.
- [ ] Mixed batches keep valid siblings. Unsupported forms yield safe diagnostics. Groups and address-book sync create no contacts.

**W02 · Stage accepted work** (P1-2, after W01, A02)

- _Technique_ — Add staging and import progress in a separate migration. Store minimal observations and [enqueue](../../app/services/jobs/queue.py) opaque local IDs in one transaction.
- _Check_ — None visible. _Tests that change_ — [migration chain][mig] and new MSG-7 database cases.
- [ ] Failed commits leave no job. Retries converge after a lost response. No message content enters the job payload.

**W03 · Apply queued observations** (P1-2, after W02, A04)

- _Technique_ — Register an idempotent handler in [HANDLERS](../../app/workers/jobs.py). Apply A03 and A04, update progress, suppress revoked content and erase processed staging data.
- _Check_ — None visible. _Tests that change_ — none. Add MSG-2 and MSG-7 worker and DB cases alongside JOB-2 and JOB-8.
- [ ] A late original cannot undo revocation. Duplicates after job completion stay harmless. Incomplete imports and terminal failures remain visible.

**W04 · Verify deliveries before acceptance** (P1-2, after W03, A08 and approved origin proof)

- _Technique_ — Mount a disabled receiver through the [API router](../../app/api/__init__.py) outside public OpenAPI. Bound the raw body. Verify POST origin independently of setup, bind the destination and commit before success.
- _Check_ — None visible. _Tests that change_ — [routes][routes] hidden inventory and [layers][layers]. Exercise MSG-7 with synthetic requests.
- [ ] Disabled, unauthenticated and wrong-account requests persist no content. Failed commits yield no success. Logs contain no messages, contact data or credentials.

**W05 · Expose real sync state** (P1-2, after W04, L02)

- _Technique_ — Separate provider intake, worker progress and history coverage in the sync read. Document disable, retry, backup restore and replay suppression.
- _Check_ — Rehearse restore with synthetic data before pilot review. _Tests that change_ — none unless the agreed route contract changes. Add MSG-6 and MSG-7 recovery checks.
- [ ] An empty inbox with failed sync warns. An idle account alone signals no failure. Recovery preserves original times and exclusions.

**P1-3 · Pilot boundary.** After Q00 and W05, Q01 independently checks the ADR, lifecycle authority, import readiness, verified transport, restore rehearsal, permissions and an authorized correction or unlink procedure. Recompute both affected groups and deadlines on correction.
M01 requires a separate maintainer decision. A connected number can receive unrelated traffic immediately. Only the maintainer checks app replies on actual devices, import coverage and failure recovery. Record aggregate evidence only. Stop on unexplained divergence.

## P2 · Future considerations

- D1, D14. Propose a follow-up when the administrator promises to return to a question. Use the original local day. Confirmation creates a reminder. A dismissed suggestion cannot reappear on replay.
- D5. Keep later classification and a per-turn manual override distinct from the deterministic reply status. Fall back to the latter on failure.
- D7. Adding a number requires an explicit CRM write decision and atomic conflict handling. Creating a person is a separate workflow.
- D12, D13, D14, D15. A separately authorized, revocable read path may expose retained conversations, including answered chats, and separately permitted follow-ups. A personal assistant would pull open items, confirmed reminders and pending suggestions into one daily overview. Scheduling, personal plans, later alerts and proposed wording stay outside this domain. No assistant write access.

## Order and review

A01, A02 and A07 can proceed independently after A00 and their stated decisions. Serialize migrations, model exports, scope and error catalogs, route and architecture tests, and generated output. Regenerate the contract with `just openapi` and check `just test-clients` on API changes.
Follow the [repository guide](../../AGENTS.md). Split oversized slices before implementation, including migrations and tests in the review budget. Use disposable databases. Review changes to rights and sensitive data independently. Treat unexpected assertion changes as findings.

[mig]: ../../tests/db/test_migration_apply.py
[delete]: ../../tests/db/crm/test_crm_party_delete_api.py
[routes]: ../../tests/api/test_route_contract.py
[layers]: ../../tests/test_architecture.py
