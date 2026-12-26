# Spec: WhatsApp inbox

> Draft · 2026-12-26 · A00 in review · [API feature #501](https://github.com/knotum/api/issues/501) · [Site feature #464](https://github.com/knotum/site/issues/464)
> This document records product decisions D1–D17. It proposes an interface for [the portal](https://github.com/knotum/site/pull/465).
> The [synthetic cases](whatsapp-inbox-cases.json) are part of this proposal. No runtime, provider, credentials or account are connected by this change.

## Problem and scope

An administrator answers a parent from a phone, sometimes on a different number. A single queue should show who still needs a reply, how long they have been waiting and whether the record has gaps. A call or an in-person answer can finish the work locally. Opening the portal changes nothing in WhatsApp.

After billing, the calendar and inbox proceed in parallel. Each can ship independently. The [project boundary](../PROJECT.md) puts shared state in the API. Site owns presentation, selection and local reading position. Both P0 and P1 cover one active business connection with multiple peer numbers. Refuse a second active connection. Keep its identifier in every storage and authorization boundary.

P0 delivers the API and portal through Q00 with synthetic observations. It requires no provider account, second number, purchase, device test or live data. After Q00, select a provider, validate the transport with an approved test number, build the integration and exercise it end to end before considering the business line. Keep the existing business app and number usable. Accept known gaps with explicit warnings. There is no second synchronization channel. Exclude sending, remote read receipts, typing, address-book imports, group chats, media downloads, email forwarding, classification and assistant access from both phases.

## Verified behavior

Source review on 2026-12-26. No device or provider trial.

- [ADR 0009](../decisions/0009-bot-owns-its-discord-workflows.md) separates shared data and frontend workflows. [ADR 0011](../decisions/0011-integration-jobs-and-graph-notifications.md) covers Graph signals. Receiving message content requires a new [ADR](../decisions/).
- [ContactInfo](../../app/core/db/models/core/contact_info.py) is unique per party, type and value. The [schema](../DATABASE_SCHEMA.md) lacks global phone ownership and a reliable end of tutoring. The [CRM normalizer](../../app/services/crm/inputs.py) can interpret international digits without a leading plus as a German national number.
- [Password scope checks](../../app/core/auth/dependencies.py) can require multiple grants. The [route test][routes] needs a representation for their conjunction. The [existing cache policy](../../app/api/v1/common/no_store.py) focuses on plaintext secrets.
- [Onboarding](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/onboarding-business-app-users), [user identifiers](https://developers.facebook.com/documentation/business-messaging/whatsapp/business-scoped-user-ids) and [app echoes](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/smb_message_echoes) describe limitations. A quiet receiver cannot establish completeness. V00 checks the published envelope before schema commitments. V00b tests the selected provider later.

## Decided defaults

| ID | Choice and reason |
| --- | --- |
| A · D1 | Later, suggest a follow-up when the administrator promises to return to a question. Confirmation alone creates the reminder. |
| B · D2 | The first inbox lists open and retained conversations. Allow source assignment and local **Erledigt**. All replies stay in the app. |
| C · D3 | Populate the CRM for billing before connecting the business number. Request all available individual history. Ordinary imports provide context and do not create a backlog. |
| D · D4 | Every eligible incoming message opens a turn, including thanks. A later confirmed human reply, a qualifying targeted reaction or an explicit local resolution can end it. |
| E · D5 | Allow undo of a local completion from **Alle** without a time limit. Recompute from the facts so a correction cannot undo an actual reply or change a commitment. |
| F · D6 | Match one exact person automatically. Leave ambiguous sources separate. Related students provide context and never identify the sender. |
| G · D7 | Pick an existing CRM person for an unassigned source. No person creation or contact edit. Keep the old history on number removal and require a fresh assignment for later activity on that number. |
| H · D8 | Keep customer history through the last relevant engagement, then six calendar months. A sibling still in tutoring keeps the relationship active. |
| I · D9 | A prospect without tutoring expires 90 days after the last message. Conversion to a customer applies D8. |
| J · D10 | Flag unassigned chats on day 75 and delete automatically on day 90 if still unassigned. Allow at least 15 days for review on first import. |
| K · D11 | One timeline and status per person across linked numbers. A reply to a second number can answer the first. Different parents stay separate. |
| L · D12 | After separate authorization, permit proactive read-only review of all retained conversations, including answered, unassigned and history-only chats. |
| M · D13 | Include open items and follow-ups in the daily briefing and support on-demand questions. Later alerts and suggested wording require separate work. |
| N · D14 | Keep pending suggestions in a separate section, including on answered or locally resolved chats. Dismissal survives replay. |
| O · D15 | Messaging supplies one section of a wider personal morning briefing. Scheduling and other sources belong to the assistant. |
| P · D16 | Keep each interruption visible until an administrator explicitly marks the ended gap as checked. Preserve the interval because review cannot prove delivery. |
| Q · D17 | Finish the offline inbox before provider selection and a controlled device test. Unconfirmed app signals cannot close work, so the schema can proceed without a trial. |

## Storage and identity

Store the portfolio, business account, receiving number, immutable UTC launch instant and initial import identity on the connection. In a new `messaging` package, keep a peer under its scoped provider identity. The phone is optional. Only the adapter may translate an explicitly international phone field into E.164 with a leading plus. A04 accepts only a canonical phone starting with a plus that round-trips through `normalize_contact_value`. Never parse a user ID as a phone.

Use a distinct internal source ID per ownership interval. Store peer, effective start and exclusive end, nullable person, link origin, version and manual actor/time. Preserve a consistent connection on every reference. Disallow overlapping intervals for one peer. A stable opaque group ID identifies a person within the connection or a single unassigned interval. Adding older sources cannot change an existing person's group ID. Retain the source ID for lookup after regrouping.

Count distinct matching parties before filtering by type. Only one party, a person, qualifies. Missing, invalid, shared and company-only matches remain separate. Recheck unresolved sources when CRM changes, before a new automatic match and before expiry. Reconcile from the messaging side. Persist a versioned decision so a read does not rewrite history. A manual selection wins over automated matching and replay. Use `parent_of` only for related student labels.

When the CRM removes or transfers a number, close the previous interval at the verified change instant. Earlier messages, including late arrivals, keep their original link. At or after that instant create a separate unassigned interval that requires review, even on an apparent unique match. A known new number can independently join the same person. A changed provider identity on a reused number, contradictory facts or an uncertain change time require review. Keep unresolved observations isolated. Do not lose messages or move old history by matching today's CRM. V01 must establish a trustworthy record of changes before live use.

[Contact edits](../../app/services/crm/contact_infos.py) overwrite or delete the current value. Inject effective times in P0. Recheck automatic and manual intervals on intake, reconcile unresolved sources on a schedule even without new traffic and recheck before expiry. Treat the interval between a last confirmed link and a detected change as uncertain unless dated evidence narrows it. Snapshots can miss a transfer and return between checks. Require a reliable change source in L01 before automatic live linking. Never use detection time as a fabricated change instant.

Store opaque message ID, source, connection, external message ID, original instant, direction, kind, text or placeholder, provenance and time evidence. Enforce uniqueness by connection and external message ID. Index source, time and ID. Union observations on replay. Keep provider IDs private. Persist controls separately, including references to originals that have not arrived yet.

A02 also stores resolutions with covered input IDs, accepted revision, actor and time, any reversal with its actor and time, per-source first review instant, connection sync progress and versioned gap intervals with acknowledgement actor and time. Enforce same-connection references and preserve these facts across restarts. Store no chat content in a gap record. W02 adds provider staging separately.

## Status and coverage

**Ordering.** Use original event time, never intake order. Store time provenance. Prefer a verified original timestamp, then a confirmed live observation over a device timestamp from ordinary history. Never use a retry time. If competing evidence could change the ordering and cannot be resolved, keep the question open for review and warn. A known difference between device and webhook clocks alone does not imply a second message. Tie-break by ID for display only. For opposite directions at the same second the incoming question stays open.

**Eligibility.** A message must be at or after launch and observed live or explicitly verified as recovery within a recorded gap. Keep history-only observations as context until that proof arrives. A later live twin counts once, in either order. Flag a gap when delivery is interrupted. Accept recovery only from the approved channel with verified account, original time and identity inside that interval. Never assume a reconnect fills a gap or reclassify the whole import. Recovery of one message proves only its own delivery. No historical replay triggers an alert.

| Event | Timeline and effect on work |
| --- | --- |
| Eligible incoming human message | Open even for a standalone emoji, sticker, voice note or “Danke”. Use a timed placeholder for unsupported content with a known sender and direction. |
| Confirmed manual outgoing message | Answer strictly earlier inputs across that group. Text, voice, image, video, document, sticker, GIF and standalone emoji all count when confirmed. |
| Own reaction | A confirmed 👍 including skin tones, ❤️ or ✅ can answer through its exact incoming target only if it is the latest eligible input at reaction time. Ignore presentation selectors. A reaction to an older target cannot close a newer question. Re-evaluate on replacement, removal or late arrival. |
| Incoming reaction or any other own reaction | No effect on status. Never interpret a standalone message as a reaction. |
| Edit or revocation | Edit content in place without moving time. On revocation suppress content and previews, remove the event from status calculation and recompute. Keep a timed revoked placeholder. Replay cannot restore its content. |
| Greeting, away reply, receipt, read, typing, call, system event or view | No effect. A number-change signal triggers identity review only. Ambiguous automatic replies cannot prove a human answer. |
| Unsupported signal with unclear direction, including a bare 131060 | Warn to check the app. Clear the signal on a correlated definitive event. Never invent an inbound message or an answer. |
| Local **Erledigt** | Record the actor and the specific inputs of the reviewed turn without a WhatsApp event. Leave reminders and suggestions alone. |
| Undo **Erledigt** | Reverse only the identified active resolution for the reviewed group. Recompute the wait from the uncovered inputs. Leave actual replies, other resolutions and follow-ups intact. |

Compute membership first. A group never uses the identity of another parent of the same child. A later qualifying reply covers earlier inputs. A qualifying reaction covers inputs through its target, never unseen tied siblings. A local resolution covers all open inputs in that group through the selected latest uncovered incoming ID in exactly the accepted revision. Capture the covered IDs together, including tied inputs from that snapshot. Never extend coverage to a different revision, even for an older event arriving late. A stale selection cannot cover a racing input. Preserve coverage for those IDs on replay, never transfer it to unrelated inputs after regrouping. New eligible input reopens the group. Recompute from remaining facts after controls or correction.

If any inputs remain uncovered, return `open` and the earliest uncovered time as `waiting_since`. Otherwise return `resolved` when local resolution is still needed to cover the last turn, `answered` for a confirmed reply or an outgoing-only group, and `history_only` for context alone. A retained revoked placeholder alone is `history_only`. Drop groups without any retained item. Store commitments independently.

**Attention.** Return row warnings for unresolved identity, timing, reply or coverage evidence. A post-launch inbound seen only in history inside an unchecked gap gets `history_incomplete` even on an answered row. Show it separately under **In WhatsApp prüfen** when outside the open queue. A verified delivery clears that message's warning and recalculates status. Acknowledging a gap retires its review prompts without promoting history. Preserve provenance and unrelated warnings.

**Gap review.** Each interruption has its own ID and version. Keep its warning until explicit acknowledgement, even after reconnect, recovery or the passage of time. Only an ended interval can be checked. Increment the version on change, including acknowledgement. Changed bounds or a newly discovered unverified incoming message inside a checked interval require fresh review. Advance the version, clear the current acknowledgement and retain the prior review record. Identical replay changes nothing. Keep reviewed intervals visible with their check time. Acknowledgement cannot change messages, answer a question, hide a current failure or assert complete coverage.

## HTTP contract

Proposed routes under `/api/v1/messaging`, using [API conventions](api-conventions.md). Require a `PasswordCaller` through `require_password_login_scopes`. Read means both `messaging:read` and full `crm:read` on a live password session. All entries on the single configured connection are available to a reader. There is no per-chat ACL. Each write also needs the indicated grant. Completion, reversal and manual gap review share the resolution grant.

| Operation | Access | Input and result |
| --- | --- | --- |
| `GET /conversations` | Read | `Page[Entry]`. Omit filters for all retained groups, ordered by latest activity descending. `status=open` is the sole supported status filter and orders oldest wait first. `needs_check=true` alone selects non-open groups with actionable `history_incomplete`, `identity_conflict`, `uncertain_time` or `unconfirmed_reply` warnings, latest activity first. `review_due=true` alone selects unassigned groups due for review but before expiry, regardless of status, earliest due first. `source_id` alone looks up the current group by interval, returning zero or one entry. Reject combined filters and unsupported values with 422. |
| `GET /conversations/{id}/messages` | Read | `Page[Message]` for the current group, newest original time first. |
| `GET /sync-status` | Read | `Sync` with local evidence only. A read never contacts a provider. |
| `PUT /sources/{source_id}/person` | Read + `messaging:assign` | Exactly `person_id` and `expected_version`. Link one unassigned interval to an existing person. Return the resulting `Entry`. |
| `PUT /conversations/{id}/resolution` | Read + `messaging:resolve` | Exactly `through_message_id` and `expected_revision` from the reviewed open entry. Return the resulting `Entry`. |
| `PUT /conversations/{id}/resolutions/{resolution_id}/reversal` | Read + `messaging:resolve` | Exactly `expected_revision` from the resolved entry. Reverse its current undoable resolution and return the resulting `Entry`. |
| `PUT /gaps/{gap_id}/acknowledgement` | Read + `messaging:resolve` | Exactly `expected_version` of the ended gap. Record the check once and return the current `Sync`. |

Use `ApiModel` and one [PageParams](../../app/api/v1/common/pagination.py) subclass per list. Return `items`, `total`, `limit` (default 50, range 1–100) and `offset` (default 0). Break sort ties by opaque ID in the primary direction. Select groups before status, filtering, counting and paging. In one snapshot produce items, total and a required opaque `X-Inbox-Revision` response header on both lists. Bind the revision to the authorized view, independent of offset. Treat the open and needs-check lists as two sections of one view with a shared revision. Compare both before displaying either, including empty results. Keep their pages and offsets separate. Other filters have independent revisions. Invalidate on relevant activity, membership, content, status, warnings, rights and time-based visibility changes. On a missing header fail closed for pagination. On change discard the page and restart at zero, even if total and first row match.

All fields below are required. `?` means nullable. IDs are opaque UUIDs, versions are opaque strings, times are timezone-aware UTC instants and labels are plain text. Never expose provider IDs, tokens, raw errors or wire payloads. Treat all text as untrusted.

| Shape | Fields |
| --- | --- |
| Source | `source_id`, `label` (permitted number or fallback), `link_kind` = unassigned / automatic / manual, `version` |
| Entry | `id`, `person_id?`, `label`, `sources: Source[]`, `related_students: {id,label}[]`, `excerpt?`, `last_activity_at`, `status` = open / answered / resolved / history_only, `waiting_since?`, `review_due_at?`, `expires_at?`, `warnings: Warning[]`, `undoable_resolution_id?`, `latest_incoming_id?`, `revision` |
| Message | `id` (stable internal), `source_id`, `source_label`, `occurred_at`, `direction` = in / out, `kind` = text / voice / image / video / document / sticker / gif / other / revoked, `text?`, `origin` = live / history / recovered |
| Sync | `state` = not_connected / connected / partial / disconnected / failed, `attempted_at?`, `succeeded_at?`, `failure?` = unavailable / refused / processing_failed, `last_accepted_at?`, `last_processed_at?`, `history_state` = not_requested / pending / complete / declined / incomplete / failed, `coverage_since?`, `gaps: Gap[]`, `warnings: Warning[]`, `review_due_count` (nonnegative integer) |
| Gap | `id`, `start`, `end?`, `version`, `acknowledged_at?` |
| Warning | Stable code from device_gap / history_incomplete / identity_conflict / uncertain_time / unconfirmed_reply / processing_delay / lifecycle_unknown. Never include contact details. |

An unassigned entry has one source and null person. Only an open entry has a wait start and an actionable latest incoming ID. Target the latest uncovered input. Only a resolved entry exposes the latest effective local resolution ID. A review date is independent of work status. Expose the earliest applicable expiry instant among the group's sources as `expires_at`, or null when none is known. Use the most recent visible message time for activity. Break equal open-input times by internal ID for the resolution target, without changing the open-on-tie rule. For merged provenance prefer live, then recovered, then history. Reuse the time and failure conventions of [SyncSourceStatus](../../app/api/v1/billing/schemas.py) with messaging-specific codes. Missing setup means `not_connected`. A known disconnect takes precedence over stale success. Otherwise a failed check takes precedence over `partial`. Use `partial` for an active or unchecked gap, processing backlog or unresolved delivery signal. Otherwise use `connected` after a successful check. Until a first successful check, report `partial` for a configured, non-failing connection. A declined import alone changes only `history_state`. Preserve gaps even after a successful check. Never claim completeness.

Lock affected records and recheck grants, membership, target and versions atomically. Use [party search](../../app/api/v1/crm/parties.py) and a permitted distinguishing detail for similar names. Same-person assignment retry returns the saved result if the link is unchanged. A competing choice cannot replace it. A resolution requires the reviewed revision and the latest open incoming ID. Change the entry revision on edits to open inputs, membership, resolution identity or state. Bind reversal to the current resolution ID and entry revision, and gap checks to the exact ended interval and version. Return success for an identical retry of an unchanged accepted result. A new input or regrouping invalidates a previous completion or reversal command, including a retry. Return 409 on a stale action. After a conflict or uncertain result, reload sync for a gap check. For a conversation action, read by the original source without a status filter. Require a fresh explicit action. Do not retry writes blindly. Never log search queries, raw identifiers, chat contents or credentials.

Use `Cache-Control: no-store` on successes and errors. Keep the existing error envelope and authentication challenges. Use 401 `unauthorized` for missing, invalid or expired credentials, 403 `forbidden`, 422 `validation_error`. Proposed additions for the closed catalog are 404 `messaging_target_not_found` for absent or inaccessible detail/write targets including deleted or non-person assignment targets, 409 `messaging_assignment_conflict` for a stale source or competing owner, and 409 `messaging_revision_conflict` for a stale completion, reversal or gap check (including a still active gap). Schema, catalog, grants and cache changes require their own review before implementation.

## Retention and review

Use Europe/Berlin calendar arithmetic from the original message time, including messages in either direction. Preserve the local clock time for day offsets. For a nonexistent time advance by the daylight-saving gap and for a repeated time use the later occurrence. Convert to UTC and count an exact boundary as due. A customer deadline is the end of the last relevant engagement plus six calendar months, clamped to month end. Reactivation cancels it. A prospect expires 90 days after the last message. For an unassigned interval, set `review_due_at = last_message_at + 75 days` and expire automatically on day 90 if still unassigned. Show due items even when answered or resolved.

For unassigned chats from the initial import, use the later of the ordinary deadline and `first_import_at + 15 days`. Persist that one-time anchor when the chat first becomes available for review. Already overdue chats appear immediately. Neither a replay, reconnect, late import timestamp, read nor resolution grants another grace period. A genuinely newer message changes the activity baseline. Recalculate on assignment, correction or change of customer status. Use the known customer or prospect policy after assignment, preserving the original 15-day minimum for that initially unassigned source only. Never restart it or extend it to other sources in the same group. A confirmed erasure follows L03 separately. Data with unknown or stale lifecycle facts goes to the separate L01 exception queue before any automatic deletion. It is not part of the unassigned review count. Never infer a relationship end from silence or a role.

These are product targets for deletion in knotum only. They differ from [the current privacy text](https://github.com/knotum/site/blob/dacffe677b7025ede43ebe2fde4fa33e3ace8c55/packages/documents/content/datenschutz.md#L420-L428). V02 must reconcile that text, purpose, processors, deletion requests and retention before admitting real data. P0 computes deadlines without deleting anything.

## P0 · Offline inbox

### Acceptance map

The [versioned input and expected snapshots](whatsapp-inbox-cases.json) define each F case individually. Keep the original F01–F16 and the extension scenarios F17–F34. Consume a pinned snapshot, without cross-repository runtime requests. Compare the same synthetic IDs and intermediate outcomes in the portal stub. Keep expectations independent of the reducer. In these fixtures an event source can denote the same peer across ownership intervals.

| Requirement | Evidence |
| --- | --- |
| P0-1 · Determine status | A01, F01–F06, F11–F15, F17–F21 and F26–F29, F31–F33. Original time wins. Check ties in either order. |
| P0-2 · Store and link | A02–A04, F05, F08–F10, F14, F22, F34. Concurrent delivery, late CRM registration and replay converge. |
| P0-3 · Guard and expose | A05, A07–A09, F27–F29. Test each missing grant, expiry, no-store, conflict and rollback. |
| P0-4 · Present | S00–S06 in Site. Desktop and landscape tablet first. Smaller widths stay usable. A dedicated mobile app is separate. |
| P0-5 · Verify | A10 and Q00. Compare synthetic API and stub evidence and separate maintainer walkthrough. |
| P0-6 · Customers | A06. Siblings, month end, daylight saving, missing facts, reactivation. |
| P0-7 · Prospects | A06. New activity, conversion, days 89 and 90. |
| P0-8 · Unassigned | A06, F25 and F30. Day 75, countdown, first import and idempotent replay. |
| P0-9 · Group across numbers | A05, A09, S05, S06, F07–F10, F16–F19, F22–F24. Separate parents, regrouping and consistent pages. |

### Planned test contract

Move each guarantee into [the test contract](../testing.md) with its first implementation slice, before adding tests. These are future obligations.

| ID | Guarantee | Layer |
| --- | --- | --- |
| API-MSG-1 | Reply order, manual resolution and reversal, reactions, controls and waiting time | Unit |
| API-MSG-2 | Eligibility, original time, replay, connection identity and restart | Unit and DB |
| API-MSG-3 | Unique match, historical ownership, assignment, resolution and conflicts | Unit and DB |
| API-MSG-4 | Grouped lists, source lookup, revisions, deadlines, gap review, row warnings and history | DB |
| API-MSG-5 | Conjunctive grants, password session, cache and errors | Unit (API) and DB |
| API-MSG-6 | Lifecycle policy, queued work, safe purge and restore | Unit, DB and Workers |
| API-MSG-7 | Transport evidence, binding, durable intake, disconnects, coverage and recovery | Adapter, DB and Workers |

**A00 · Record the contract** (P0-1, after the API Feature)

- _Technique_ — Map decisions to the planned test contract above and agree on the Site boundary.
- _Check_ — Review the access matrix against Site. _Tests that change_ — none, documentation only.
- [x] Every requirement has a test layer and all link targets resolve.

**A01 · Reduce eligible messages** (P0-1, after A00)

- _Technique_ — Create pure rules in `app/services/messaging/` with an injected cutoff, versioned source map and local resolution coverage. Validate the fixture schema and keep it covered by CI even on a change to that JSON alone. Narrow the documentation exclusion in [CI](../../.github/workflows/ci.yml) when wiring the tests.
- _Check_ — None visible. _Tests that change_ — none. Add API-MSG-1, API-MSG-2 unit tables for message order, controls, F17–F21, F26–F29 and F31–F33. Check the CI path filter for the fixture.
- [ ] Replacing original time with delivery order breaks F02. Both tie orders stay open.

**A02 · Store sources and messages** (P0-2, after A00, V00 desk review and schema approval)

- _Technique_ — Add models, [exports](../../app/core/db/models/__init__.py), one Alembic revision from the current head and the schema reference. Protect person deletion with [EXTERNAL_LINKS](../../app/services/crm/parties.py). Include review anchors, resolutions, reversals, gaps and sync state from the storage section in that migration.
- _Check_ — None visible. _Tests that change_ — [migration chain][mig] including `_APPLICATION_SCHEMAS`, [CRM deletion][delete], [party reference inventory](../../tests/db/models/test_billing_models.py) for the messaging schema and new API-MSG-2 and API-MSG-3 DB cases.
- [ ] Upgrade, downgrade and re-upgrade pass. Reject cross-connection references. A linked party returns `party_in_use`. Restart with a resolution and its covered inputs, actor, revision and time intact.

**A03 · Accept a normalized observation** (P0-2, after A01, A02)

- _Technique_ — Upsert inside the caller’s session. Keep the original sender, cutoff and time evidence, including a stable peer with no phone. Record pending controls without exposing content.
- _Check_ — None visible. _Tests that change_ — none. Add API-MSG-2 DB coverage for F02, F03, F05 and F12–F15.
- [ ] Two concurrent deliveries and a restart leave one message retaining all applicable observations.

**A04 · Resolve and assign senders** (P0-2, after A03)

- _Technique_ — Implement D6 and D7 with source locking, ownership intervals and exact lookups. Reconcile from messaging without CRM writes. Inject dated CRM changes and exercise a reconciliation pass independent of new messages.
- _Check_ — None visible. _Tests that change_ — none. Add API-MSG-3 unit and DB cases alongside CRM-4 and CRM-5.
- [ ] Only a unique person links automatically. A manual selection wins on replay. F22 and F34 keep old messages separate from later activity. A later CRM addition can match without new traffic. A shared, missing or noncanonical phone never links silently.

**A05 · Query the grouped inbox** (P0-3, P0-9, after A04 and A06)

- _Technique_ — Project status and membership from authorized sources in the database. Fetch CRM context in batches. Version all pages and provide direct source lookup. Return deadlines and row warnings. Include rows from F29 outside the open queue and prevent disappearance between the two section reads.
- _Check_ — None visible. _Tests that change_ — none. Add API-MSG-4 DB cases for F07–F10 and F16, F23 and F24 across page boundaries, plus F25, F29 and F30. Change a row from uncertain to open between section reads.
- [ ] A reply from another source outside the requested page still changes the correct group. An import between pages forces a restart even if the group ID and first row stay the same.

**A06 · Calculate retention without deletion** (P0-6, P0-7, P0-8, after A01)

- _Technique_ — Inject synthetic lifecycle facts and a clock. Distinguish keep, review and due. Treat missing or stale linked facts as a review exception.
- _Check_ — None visible. _Tests that change_ — none. Add API-MSG-6 unit cases for siblings, month ends, daylight saving, days 75, 89 and 90, F25 and F30. Assert the exact `expires_at` boundary after assignment.
- [ ] Reactivation cancels expiry. A new message resets the D9/D10 timer. A receipt or import time cannot extend it.

**A07 · Guard access and caching** (P0-3, after A00 and catalog approval)

- _Technique_ — Extend `Scope`, administrator [role grants](../../app/core/auth/roles.py), [scope seeding](../../app/services/auth/scopes.py) and the dedicated portal client ceiling. Keep messaging out of `VOUCHED_SCOPES`. Require an approved server profile for the optional grants and validate effective access via `/auth/me` at login and refresh. Preserve billing-only login. Extend the cache policy in a distinct step alongside AUTH-25, preserving coverage on existing routes.
- _Check_ — None visible. _Tests that change_ — [role scopes](../../tests/auth/test_roles.py), [route contract][routes] and API-MSG-5 cases. Model the required scopes together in OpenAPI and test each missing grant. Separate password-session coverage from self-service stubs.
- [ ] Partial grants, applications, vouched users and expired sessions cannot exceed their rights. Existing routes keep their guarantees.

**A08 · Expose the three reads** (P0-3, after A05, A06, A07)

- _Technique_ — Register `app/api/v1/messaging/` with the [router](../../app/api/v1/router.py) and [OPENAPI_TAGS](../../app/api/v1/common/openapi.py). An empty database returns `not_connected`. Use synthetic sync facts in tests and the isolated A10 demonstration only.
- _Check_ — None visible. _Tests that change_ — [routes][routes], [layer checks][layers] and [operation IDs](../../tests/api/test_openapi_contract.py) including `OPERATION_ID_PATTERN`. Cover combined grants, envelopes, cache headers and pagination under API-MSG-4 and API-MSG-5.
- [ ] The generated contract covers list, timeline and sync. No receipt or external request occurs. Unavailable targets reveal no details. Failed sync is distinct from an empty queue. Check F28 across a clock advance and reconnect.

**A09 · Assign, resolve, reverse and review gaps** (P0-3, P0-9, after A08)

- _Technique_ — Use the shared [DBSession](../../app/core/db/dependencies.py) to bind assignment to A04 and resolution to A01. Persist reversals and gap acknowledgements. Lock and recheck before all four writes. Keep person creation and phone edits out.
- _Check_ — None visible. _Tests that change_ — [routes][routes] plus API-MSG-3 through API-MSG-5 database checks for denial, conflict, retry and rollback.
- [ ] A different winner causes 409. Identical retries are safe. F08 yields one answered group, F18 rejects stale resolution and F23 recovers a lost response. F27 restores the original wait. F28 checks exactly one ended gap. Test a new historical question arriving after review and a duplicate arriving after the next review.

**A10 · Exercise the offline contract** (P0-5, after A09)

- _Technique_ — Run the synthetic walkthrough in the local test harness against disposable PostgreSQL. Extend [the demo seed](../../app/cli/seed_demo.py) for a maintainer-only local walkthrough with synthetic conversations, an overdue review and an ended gap. Preserve the local guard and verify idempotence in tests. No seed route.
- _Check_ — Compare the walkthrough and scope-loss results with Site. _Tests that change_ — [demo seed](../../tests/db/billing/test_seed_demo.py). Add API-MSG-1 through API-MSG-6 integration coverage only where lower layers leave gaps.
- [ ] The generated client and API agree on seven operations and the revision header. F01 and F02 finish identically. No send, model call or receipt occurs.

**P0-4 and P0-5 · Site and independent review.** Site tests its German list, detail, assignment, resolution, reversal and gap review with a synthetic stub of the released contract. Q00 follows A10 and Site S06. Compare API evidence and Site results for F01–F34 at the assigned layers. The maintainer alone runs a direct portal walkthrough against a disposable local API with synthetic setup via `just seed-demo`. Check denied access, stale sync and no WhatsApp side effects before considering P0 complete.

## P1 · Gated delivery and retention

P1 is required only for real traffic. No provider has been chosen. V00 checks documentation before A02. V01 can run alongside offline work. Select a provider only after Q00. Keep real intake and destructive work disabled throughout development.

**V00 · Review published Coexistence capabilities** (P1-1, independent)

- _Technique_ — Review published requirements for eligibility, ongoing cost, existing number and app continuity, linked-device changes, Windows and Wear OS gaps, full individual history, origin proof, retries and terms. Inventory voice and media echoes, reaction targets, away replies, edits, revocations and identifier fields.
- _Check_ — Review evidence without onboarding. _Tests that change_ — none. Record evidence and unknowns for API-MSG-7.
- [ ] Record supported, unknown and unavailable capabilities. Model unconfirmed events conservatively. Carry open questions into V00b. No selection, purchase, trial or registration is required for A02.

**V01 · Identify lifecycle authority** (P0-6 to P0-8, P1-1, independent)

- _Technique_ — Name the owner and source for prospect, active and ended states. Resolve import age, clock semantics, reactivation and unknowns. Identify authoritative effective times for CRM changes and a reconciliation trigger. Specify the owner of the exception queue.
- _Check_ — Inspect the state table. _Tests that change_ — none. Record API-MSG-6 examples.
- [ ] An approved transition table handles the final sibling, month-end and late assignment. Cover non-tutoring contacts and number changes with effective dates. Neither role nor silence proves an end.

**V00b · Select a provider and verify device signals** (P1-1, after Q00 and V00)

- _Technique_ — Compare candidates against V00, including cost, continued app use and a verifiable delivery path. Obtain separate approval for a provider, any charges and the trial. The maintainer alone connects a separate approved number with synthetic contacts to an isolated receiver independent of W01. Use no customer data or business line.
- _Check_ — Record only aggregate observations. _Tests that change_ — none. For inbound and manual outbound text, voice, media, stickers, targeted reactions, automatic replies, edits, revocations and history, record observed, missing or indistinguishable. Check original times, identifiers and matching targets.
- [ ] Reject loss of the app, unverifiable origin or missing basic inbound and manual text delivery. Document unsupported signals and approved limitations. If an event cannot prove a human reply, leave the question open for local resolution. Disconnect the trial when finished. No live integration is authorized by this test.

**V02 · Decide whether to admit message content** (P1-1, after V00b and V01)

- _Technique_ — Propose a new ADR covering origin, account binding, allowed content, processor review, retention, replay, recovery and shutdown. Specify the exact evidence for verified recovery in a recorded interval. In its absence, imported observations stay context only.
- _Check_ — Reconcile the privacy text and retention targets before enabling intake. Review the ADR before W01. _Tests that change_ — none. Document API-MSG-7 conditions.
- [ ] The decision states when to decline intake. An unverified callback or unresolved history path blocks activation.

**L01 · Reconcile lifecycle and identity facts** (P1-1, after V02, A04, A06 and approved source)

- _Technique_ — Feed verified facts into the pure policy. Wire the V01 change source and scheduled A04 reconciliation. Provide a restricted, actionable exception queue for linked sources with missing or stale lifecycle facts, with an owner, evidence and a recheck before release. Report dry-run counts separately. Scope any new CRM workflow separately.
- _Check_ — None visible. _Tests that change_ — none. Add API-MSG-6 database checks.
- [ ] Shared contacts, inactive arrangements, stale evidence and overdue imports produce explainable outcomes without deleting data. A linked contact without a tutoring status stays in the exception queue until verified, even if the contact has a role.

**L02 · Enforce expiry safely** (P1-1, after L01, A09 and approved retention policy)

- _Technique_ — Mask expired reads. Register a disabled, bounded pass in [PASSES](../../app/workers/housekeeping.py). Lock and recheck facts, activity and assignment. Defer purge when accepted work may affect the deadline. Clear text, previews, links, staging and controls. Retain only approved, bounded, non-reversible replay guards. Never log external IDs.
- _Check_ — None visible. _Tests that change_ — [housekeeping cycle](../../tests/workers/test_housekeeping_cycle.py) and API-MSG-6 race, retry and restore cases.
- [ ] A change before expiry prevents a stale purge. Deleted text cannot reappear after replay or restore. CRM people and other accounts survive.

**L03 · Correct identity and handle erasure** (P1-1, after A09, L01 and approved procedure)

- _Technique_ — Provide a restricted correction and unlink procedure with expected version, actor, time and minimal audit evidence. Keep it outside the seven portal operations. Re-evaluate both groups, open work, local resolutions and deadlines. Cover explicit erasure, replay suppression and remaining CRM deletion blockers.
- _Check_ — Review the recovery instructions. _Tests that change_ — [CRM deletion][delete] and API-MSG-3 and API-MSG-6 conflict and recovery tests.
- [ ] A wrong assignment can be corrected without crossing intervals. Two competing corrections have one winner. A deleted link alone cannot reappear through automatic matching.

**W01 · Translate the approved envelope** (P1-2, after V00b, V02, A03 and accepted ADR)

- _Technique_ — Isolate wire parsing. Handle all entries, app echoes, history chunks, status and connection events, optional identity fields, international phone format, controls and declined history.
- _Check_ — None visible. _Tests that change_ — none. Add synthetic API-MSG-7 adapter cases.
- [ ] Mixed batches keep valid siblings. Unsupported forms yield safe diagnostics. Groups and address-book sync create no contacts.

**W02 · Stage accepted work** (P1-2, after W01, A02)

- _Technique_ — Add staging and import progress in a separate migration. Record pending activity for the expiry check. Bound retention of staging content, including abandoned or terminal failures. Store minimal observations and [enqueue](../../app/services/jobs/queue.py) opaque local IDs in one transaction.
- _Check_ — None visible. _Tests that change_ — [migration chain][mig] and new API-MSG-7 database cases.
- [ ] Failed commits leave no job. Retries converge after a lost response. No message content enters the job payload.

**W03 · Apply queued observations** (P1-2, after W02, A04)

- _Technique_ — Register an idempotent handler in [HANDLERS](../../app/workers/jobs.py). Apply A03 and A04, update progress, suppress revoked content and erase processed staging data.
- _Check_ — None visible. _Tests that change_ — none. Add API-MSG-2 and API-MSG-7 worker and DB cases alongside JOB-2 and JOB-8.
- [ ] A late original cannot undo revocation. Duplicates after job completion stay harmless. Incomplete imports and terminal failures remain visible.

**W04 · Verify deliveries before acceptance** (P1-2, after W03, A08 and approved origin proof)

- _Technique_ — Mount a disabled receiver through the [API router](../../app/api/__init__.py) outside public OpenAPI. Bound the raw body. Verify POST origin independently of setup, bind the destination and commit before success.
- _Check_ — None visible. _Tests that change_ — [routes][routes] hidden inventory and [layers][layers]. Exercise API-MSG-7 with synthetic requests.
- [ ] Disabled, unauthenticated and wrong-account requests persist no content. Failed commits yield no success. Logs contain no messages, contact data or credentials.

**W04b · Manage the connection** (P1-2, after W04 and the approved ADR)

- _Technique_ — Assign ownership of onboarding, credential lifecycle and the one-time history request to the partner or the approved integration under [ADR 0010](../decisions/0010-outbound-integrations.md). Record the provider deadline, request reference and declined or partial result. Handle account updates, including `PARTNER_REMOVED`, disconnect and recovery. No address-book import.
- _Check_ — Rehearse the documented onboarding window with a fake clock and synthetic account events. _Tests that change_ — none. Add API-MSG-7 cases.
- [ ] Missing the initial 24-hour window raises a warning. A disconnect opens a gap immediately. Reconnect preserves cutoff, import anchors and exclusions. No second feed is added.

**W05 · Expose real sync state** (P1-2, after W04b, L02, L03)

- _Technique_ — Separate provider intake, worker progress and history coverage in the sync read. Document disable, retry, backup restore and replay suppression.
- _Check_ — Rehearse restore with synthetic data before pilot review. _Tests that change_ — none unless the agreed route contract changes. Add API-MSG-6 and API-MSG-7 recovery checks.
- [ ] An empty inbox with failed sync warns. An idle account alone signals no failure. Recovery preserves original times and exclusions. Pause a worker across day 90 after durable intake, then retry. New activity prevents stale purge. An old import and a terminal failure cannot retain content indefinitely.

**P1-3 · Pilot boundary.** After Q00 and W05, Q01 independently checks the ADR, lifecycle authority, import readiness, verified transport, restore rehearsal, permissions and an authorized correction or unlink procedure. Recompute both affected groups and deadlines on correction.
M01 requires a separate maintainer decision. Exercise the completed integration end to end on a separate approved number with synthetic contacts. Compare actual portal results to V00b, including app replies, reaction coverage, automatic messages, review of gaps, history and recovery. Record aggregate evidence and accepted limitations. Stop on unexplained divergence. Neither trial grants permission to connect the business number.

Before connecting the existing business number, populate the billing CRM, obtain separate approval, keep the phone app usable and plan for relinking supported devices. Request the entire available individual history within the documented window. A connected number may receive unrelated traffic immediately. Stop if the CRM, purge process, privacy review, history plan or disable procedure is not ready.

## P2 · Future considerations

- D1, D14. Propose a follow-up when the administrator promises to return to a question. Use the original local day. Confirmation creates a reminder. A dismissed suggestion cannot reappear on replay.
- D5. Keep later classification optional and manually correctable. Preserve P0 resolutions and deterministic state on failure.
- A separate future decision may allow a human to compose from **Alle** or start **Neue Nachricht** for an existing CRM person without an open request. Require explicit recipient and number selection, independent sending permission and a new outbound contract. No assistant send authority follows.
- D7. Adding a number requires an explicit CRM write decision and atomic conflict handling. Creating a person is a separate workflow.
- D12, D13, D14, D15. After explicit approval and processor review, give the personal assistant its own revocable read-only route and scope. It may proactively inspect the full retained inbox for promises, tasks and useful context. Include open items, waiting times, due identity reviews, confirmed reminders, pending suggestions, coverage and last successful check in the daily briefing. Treat message text as untrusted data. No sending, assignment, resolution, CRM edits or tool actions from chat instructions. Personal planning and proposed wording stay outside messaging.

## Order and review

After billing, coordinate the calendar and inbox as parallel tracks. A01 and A07 can proceed independently after A00 and catalog review where required. Protect calendar and inbox edits to auth, route inventories and generated contracts with a single owner per shared file. A02 also needs V00 and schema approval. Serialize migrations, model exports, scope and error catalogs, route and architecture tests, and generated output. Regenerate the contract with `just openapi` and check `just test-clients` on API changes.
Follow the [repository guide](../../AGENTS.md). Split oversized slices before implementation, including migrations and tests in the review budget. Use disposable databases. Review changes to rights and sensitive data independently. Treat unexpected assertion changes as findings.

[mig]: ../../tests/db/test_migration_apply.py
[delete]: ../../tests/db/crm/test_crm_party_delete_api.py
[routes]: ../../tests/api/test_route_contract.py
[layers]: ../../tests/test_architecture.py
