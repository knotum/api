# Testing

The test contract: which layer guards what, and what no test guards. `AGENTS.md` holds the rules an agent must not
break (_Test budget_); this file holds the contract they point to, and [`specs/test-budget.md`](specs/test-budget.md)
their reason.

## Principle

A test guards a row of this contract: something a user relies on, or something that costs money, rights or data
when it is wrong. It does not guard an implementation detail, a constant, the wording of a description or the shape
`openapi.json` already shows. The maintainer reads test titles, not test code: a title states the behaviour, and the
row it guards is found from the title alone.

Each behaviour is guarded on the cheapest layer that can see it, and on one layer only. A request model's refusal
is a unit test; a refusal that needs a row in the database is a DB test; an API test over a real database exists
only where the wiring itself is the risk (a commit, a lock, a status code from the database).

## Layers

| Layer | Where (`just`) | Guards | Does not guard |
|---|---|---|---|
| Unit | `tests/*.py`, `tests/auth/`, `tests/api/`, `tests/billing/scenarios/` (`just check`) | pure rules (scopes, tokens, reach, calendar and billing title rules, money formats), request and settings validation, the error envelope and `openapi.json` sweeps; `tests/api/` drives the app with its services stubbed | anything that needs a row, a transaction or a lock |
| DB | `tests/db/`, `@pytest.mark.db` (`just check-all`) | services and routes against Postgres: constraints, transactions, locks and races, what a write stores and audits, reach | a refusal the request model already makes |
| Integrations | `tests/integrations/`, `httpx.MockTransport` | our handling of sevDesk's and Microsoft Graph's responses and errors: the request we send, the outcome we report, what we never log | the other system's behaviour - that is the contract layer |
| Contract | `tests/contract/`, `@pytest.mark.contract` (`just contract-sevdesk`, the maintainer's go) | that the sevDesk trial still answers as the client expects | anything a mock can show |
| Workers | `tests/workers/` | the worker loops: retry, watchdog, beat, alerts, restart | the queue's SQL - that is the DB layer |
| Scripts | `tests/scripts/` | the refusals and safety defaults of the maintainer-run tools | how faithfully a tool reads a live system; the maintainer sees that when running it |

The harness is no budget item: the `conftest.py` guards and `tests/network_guard.py` keep every test off the
internet and every DB test off `DB__URL` (DP-1).

## Contracts per area

Row ids are what a spec slice's `_Tests:_` line and a PR name. `$` marks a row that costs money, rights or data
when it is wrong; a change to it or its tests gets a mutation probe.

### Billing

From [`billing.md`](specs/billing.md) and [ADR 0010](decisions/0010-outbound-integrations.md).

| Id | Contract | Layer |
|---|---|---|
| BIL-1 $ | Every billing read needs `billing:read`, every write `billing:write`, the payment-request lookup `billing:payment:read` alone; none stands in for another. | Unit (API) |
| BIL-2 $ | Rule G: a rate is whole cents divisible by 4 and a lesson's minutes are divisible by 15, refused at the input and by the database; a default rate written as euros (`"32.00"`) stops the start. | Unit, DB |
| BIL-3 $ | A lesson's life: a tick makes it held and billable; only a held or cancelled lesson is billable, a cancelled one only when the maintainer says so; leaving held or cancelled clears billable. | DB |
| BIL-4 $ | One lesson per student and start, also under concurrent writes; a start set by hand is on a whole minute; the list filters by Berlin day. | DB |
| BIL-5 $ | No route deletes a lesson. | Unit |
| BIL-6 $ | A party with billing rows (lesson, payer, rate, manual mark, alias, invoice, charge, deferral, credit account) cannot be deleted: `409 party_in_use`, never a cascade and never a 500. | DB |
| BIL-7 $ | A student's rate applies from its day on; setting it again changes nothing; a former student's rates stay. | DB |
| BIL-8 $ | A lesson's payer is frozen when it becomes billable and resolved afresh only on billable again, a new student or day, or `resolve-payer`; several payers store none. A sevDesk contact is linked one-to-one, and only `payers.py` writes the link. | DB |
| BIL-9 $ | Importing a range twice changes nothing; an untouched planned lesson follows its appointment (moved, resized, cancelled, vanished before it starts). | DB |
| BIL-10 $ | The import never changes a ticked, charged or hand-corrected lesson; an appointment entered anew at the start of a deleted one gets its lesson, and lessons moved onto each other's starts follow, except in a closed cycle - a swap -, which is flagged; it flags `changed` until the maintainer settles it (a `not_held` lesson's vanishing: BIL-28). | DB |
| BIL-11 | The title rules, first match wins: all-day, tentative, phone, first meeting, no pattern, duration or off-minute, unmatched, ambiguous (never guessed), late cancellation (cancelled, not billable), else planned. An alias wins, for a current student only. | Unit |
| BIL-12 $ | A calendar name is kept only while its occurrence waits; an occurrence without a lesson goes 90 Berlin days after its start, never because a read failed. | DB |
| BIL-13 $ | A failed or cut calendar read answers `502 calendar_unavailable` and changes no row; a partial listing never reaches the import. | DB |
| BIL-14 $ | sevDesk outcomes are proven, never guessed: `dry_run` sends no write; a write is sent once; a 4xx is rejected; a transit error, a 5xx or an unreadable 2xx is unknown; a read that is incomplete or names another object is an error. | Integrations |
| BIL-15 $ | No sevDesk call leaves before the identity check passes; a wrong account, a missing trial marker, token or expected id fails closed; the account defaults to `trial`, the mode to `dry_run`, and no env file is read where the app reads none. | Integrations |
| BIL-16 $ | Money on the wire is exact: int cents become decimal strings, no float; a read amount parses to whole cents, a sub-cent or float amount is refused. The draft carries what sevDesk requires (section 19, tax rate and discount 0). | Unit (integrations) |
| BIL-17 $ | No token, sevDesk id or name appears in a log line, `repr`, error or command output. | Integrations, DB |
| BIL-18 $ | The sevDesk tooling reaches only the trial: the trial recipes refuse CI and `SEVDESK__*` variables in the shell; the doctor is read-only; the spike deletes only its own draft; `seed-demo` writes synthetic data only. Where a data step may read and write is DP-3. | Unit (scripts), DB |
| BIL-19 $ | The backfill is a dry run unless `--apply`; one bad row refuses the whole file; `--apply` checks and writes in one `SERIALIZABLE` transaction, a dry run reads one `REPEATABLE READ` snapshot; it prints counts, the rate span and a refused row's line and reason, never a name. | Unit, DB |
| BIL-20 $ | Drafts only: the sevDesk client's one write is `saveInvoice`; nothing sends, enshrines, cancels or books. | Unit |
| BIL-21 $ | A lesson is stored in UTC and counted by its Berlin day, across both clock changes. | DB |
| BIL-22 $ | A person's decision stamps `confirmed_at`, `planned` clears it, the import never sets it; "not confirmed yet" lists exactly the ended lessons nobody decided. | DB |
| BIL-23 | A lesson read carries its stored payer, its planned time, its calendar state and the names the CRM shows, at a fixed number of statements per page. | DB |
| BIL-24 $ | A cancellation's kind, status, time and channel agree, in the request and in the database; recording one never makes a lesson billable unless sent; a status set through `PATCH` clears it; `minutes_before` is exact. | Unit, DB |
| BIL-25 $ | The 24-hour suggestion has its boundary at 1440 minutes (1440 is in time), suggests billable for a no-show, nothing for a family cancellation without a time, and is never stored and never sets `billable`; the preview shows what the read shows. | Unit, DB |
| BIL-26 $ | `Abgesagt` is stored only for a recorded `cancelled` lesson with an occurrence; the job reads first, only adds, keeps the other categories, writes at most once, only on the confirmed calendar's path, writes nothing in `dry_run`; the import does not flag its own lesson for it, and flags a cancellation taken back, never reversing it, until it agrees or is dismissed after the take-back. | Integrations, DB |
| BIL-27 | The import and the refresh run by themselves: one successor per run, a failure recorded and reported once per outage, never the end of the chain; one invoice's failure never stops the others; the sync status holds no message, id or name. | DB, workers |
| BIL-28 $ | A vanished appointment never takes a started lesson with it; a `not_held` lesson's vanishing needs no decision; a flagged vanishing clears only by a dismiss; a lesson that outlived its appointment is not removed. | DB |
| BIL-29 $ | Amounts on lesson reads, lists and the quote equal the preview's to the cent, and a lesson with an active charge shows the price its charge froze; none of them stores anything or calls sevDesk. | DB |
| BIL-30 $ | Every open lesson is in one block; the sums and the summary agree with the lessons, and the ready numbers hold no blocked block; a deferral groups, never blocks a create, and ends on its day; a block without a payer is never deferred, and a `PUT` with `until_next_lesson` on the Berlin day it was read is never refused; a deferred party cannot be deleted; the blocks at a fixed number of statements per page. | DB |
| BIL-31 $ | A refresh stores the payment state sevDesk reported, through `Money`: `due_on` is the Berlin invoice day plus `timeToPay`, plus 14 days while it reads `null`; the display state follows its table on SP-SD's recorded invoices, overdue only after the due day, and an overpaid invoice is `needs_check` without an open amount; a failed or unparsable read stores nothing, and the database refuses a payment state stored in part or a paid amount below 0. | Integrations, DB |
| BIL-32 | Each view of the invoice list returns exactly its display states and flags, newest first with a stable tie-break, and `attention` a `created` or `issued` invoice with `drift` or `sevdesk_missing` but no final invoice - `failed`, `cancelled`, `discarded` - whatever its flags, and an issued top-up through `sevdesk_amount_differs` - its credit not sevDesk's sum, or none - but no accepted top-up (SFP-2b); a top-up's payment badge and its flag `unpaid_over_14_days` - counted from sevDesk's invoice date - agree on the item and the statement (SFP-2b); the summary's counts equal the views' totals, and its open sum is the `open` view's `open_cents`, a part payment's rest included and an overpayment never subtracted; a page costs a fixed number of statements; the detail counts a cancelled invoice's voided charges, names each position's student and holds a history of stored columns only; a reconcile that leaves an invoice undecided answers its candidates; an item carries its `kind`, a top-up its account and `topup_minutes`, and the filter `kind` returns exactly that kind (SFP-2a). | DB |
| BIL-33 $ | The scheduled refresh never reconciles, discards, marks cancelled or voids - a `404` only flags `sevdesk_missing`, a failed read stores only its attempt; it reads the due invoices never tried first, then by the oldest attempt, nothing a person must decide; it posts a top-up's credit only as any refresh does (M23, from SFP-2b). | DB |
| BIL-41 | `hours_left` is the balance divided by the highest rate valid today among the account's children, rounded down to whole quarter hours, and `null` on a negative balance (`0` at balance 0) and at a rate of 0; a top-up's `hours_total` is its positions' minutes in hours; nothing stores hours. | Unit, DB |
| BIL-42 $ | One payer has one open credit account, and a new one starts on or after the last close; an account's balance on its read equals its own active entries minus its own active charges, also beside an account that cancels it out; its `students` are exactly the students for whom `resolve_payer` answers its payer; the read costs a fixed number of statements per page; an account `PATCH` changes only what is sent; a payer is billed by hand or has an open account, never both, also when the two writes race (`payer_billed_by_hand`, `prepaid_account_already_open`); a lesson whose Berlin day lies in the window of its payer's open account routes to `prepaid` - outside it, or after a close, to the invoice - and is never in an invoice preview (`prepaid_payer`), by the same Berlin day; every lesson write ends with `settle_prepaid` (the `WRITES` registry): a tick on a prepaid lesson creates one charge on the account at the child's rate, never refused for lack of credit, two ticks at once one, a tick racing a close lands before it or routes to the invoice, and a void racing it lands before it or is refused - an adjustment and a void of one too; the balance equals a recomputation over the active entries and charges, and no column stores it; a close succeeds at balance 0 only (`prepaid_account_not_settled`), with no lesson after today charged (`prepaid_account_charged_ahead`) and with no top-up `pending`, `created` or `unknown`, nor one whose credit waits for `accept-sevdesk-amount` (`prepaid_account_topup_outstanding`), reads all three after its lock, so a top-up create racing it lands before it and refuses it or finds the account closed, ends the window today or after a lesson of today, and afterwards the payer's lessons - inside the closed window too - go to the invoice; an adjustment is posted with its note and voided once, only an adjustment (`prepaid_entry_not_voidable`), and neither on a closed account (`prepaid_account_closed`); `just billing-backfill` opens a payer's credit account from its file, additively, and counts the charges the opening books; a charge on a closed account is frozen - a correction that would void, rebook or re-rate it is `prepaid_account_closed`; a correction voids and books anew - the minutes alone at the frozen rate, a new day, student or own rate afresh, a removed tick without a successor -, and a quote with `lesson_id` equals what the `PATCH` stores; opening an account and `settle` charge the lessons in its window that have none, once. `low_credit` is one hour or less at the highest rate valid today among the account's `students` - the default rate without one - never while a top-up is pending (`topup_pending`) and never on a closed account, and its filter returns exactly the flagged accounts (SFP-2b). | DB |
| BIL-43 $ | A top-up's credit is posted once, at issue: a refresh - the route's or the scheduled one's (M23) - that sees status >= 200 posts one `topup` entry with sevDesk's gross sum and invoice date, a second posts nothing, and a read that shows the top-up a draft again or cancelled (1000 with nothing paid), a sum that follows a first issued read of 0, a sum that is no euro amount, a `404`, a `401` or a `5xx` post none; a credit racing a close lands before it or finds the account closed; a closed account takes none and the top-up shows `sevdesk_amount_differs`; an issued top-up's refresh never sets `drift`. Only `accept-sevdesk-amount` rebooks, after its own read of sevDesk and only with the sum that read shows; the same sum, a read that fails, a cancelled top-up, a read that another one stored meanwhile contradicts and a closed account change nothing; two calls at once leave one active credit, and one that waits for a `mark-cancelled` posts nothing. `mark-cancelled` voids a top-up's credit; on a closed account both are `prepaid_account_closed`. | Integrations, DB |
| BIL-45 $ | A cancellation's reason is `emergency`, `school`, `other` or none - never free text - and only on a `cancelled` lesson with a kind, in the request and in the database; a `PUT` without it and a status set through `PATCH` clear it; nothing computes with it. | Unit, DB |
| BIL-46 $ | Every golden scenario (`tests/billing/scenarios/`) loads and validates against its schema, and together they cover every case SF5-1 names; from SF5-2 the builders plan each scenario's invoice exactly - positions, descriptions, quantities, prices, amounts, texts, dates and total - and from SF6-1 the `saveInvoice` request equals its planned request; the golden credit statements (`statements/`) cover every case SFP-1c names, and from SFP-1c the statement equals each exactly - order, sections, carry-over, lessons per child, remainders and balance -, by default and with its voided rows, with the same sections in both views; the golden top-ups (`topups/`) cover every case SFP-2a names, and from SFP-2a the top-up preview plans each exactly - positions, their order, descriptions, quantities, rates, amounts, total, texts, date and the `saveInvoice` request -, the proposal included. | Unit, DB |
| BIL-47 $ | A lesson has at most one active charge (`uq_lesson_charge_active`), and a voided charge frees it (money rule 5). A lesson is open while it is billable, has ended and has no active charge; `GET /billable-lessons` lists every open lesson once, with its route (`invoice`, `manual` for a payer billed by hand, or `prepaid` in the window of its payer's open credit account); a lesson with an active charge on an invoice cannot be edited (`lesson_charged`); the import never changes or deletes a lesson with a charge, a voided one included; a rate change touches no charge. | DB |
| BIL-48 $ | The invoice preview changes no row and reads sevDesk only for a selection without a blocker; the same state gives the same fingerprint, and a changed rate, duration, payer, sevDesk contact or part name another (money rule 2); every blocker of the closed list is reported at once with its lessons, `payer_changed` warns and blocks nothing, lessons of two payers are `mixed_payers`; a failed sevDesk read is `502 sevdesk_unavailable`, a refusal - no token, another account - `502 sevdesk_refused`, and neither stores anything; `SEVDESK__MODE=fake` answers from the fake client and sends nothing, and is refused with `SEVDESK__ACCOUNT=live`; the fake mode previews, creates and reads back in-process and sends nothing, and creates only on a local database (_proposed in SF6-1's PR_). | DB, Unit (integrations) |
| BIL-49 | An item of the calendar list carries the appointment's length as a lesson's minutes - `null` for an all-day entry and a length no lesson can have - and its lesson's student's name, `null` without a lesson, at a fixed number of statements per page. | DB |
| BIL-50 $ | Creating a draft commits its pending row and charges before `saveInvoice` leaves, sends it once and never again, and stores its outcome only on a row still `pending`: `failed` - charges voided - only for a `4xx` or a refusal before sending, `unknown` - charges kept - for anything else; two creates of one lesson charge it once, the other is `lesson_charged` before any call; a blocker or an outdated fingerprint - also one a change committed while the create waits for its lessons makes - stores and sends nothing, and so does a create that could not send its draft (no hour unit, no contact person), which is `sevdesk_refused`; the sum read back equals the local total to the cent and the number of positions the one submitted, else `drift`; `dry_run` answers the planned draft and stores and sends nothing; only the creates take the `Database`; a top-up's create commits its pending row and its `topup_position` rows before `saveInvoice` leaves and changes no balance, and one preview creates one top-up - a second create with its fingerprint, after it or at once, is `preview_outdated` before any call (SFP-2a). | DB, Unit |
| BIL-51 $ | An action on a stored invoice voids only on proof read from sevDesk, and a read that fails or is incomplete changes nothing: reconcile reads the frozen contact's whole list, binds exactly one draft whose sum and positions - quantity, price, description - equal the charges - a top-up's `topup_position` rows -, fails the invoice only when the list holds no candidate, and refuses a `pending` row while its create's sevDesk calls may still run and an `unknown` row for 15 minutes from its insert; refresh never changes a charge and sets `drift` exactly when the sum or the positions - a top-up's rows - differ, naming which; discard voids a draft only after sevDesk's `404`; mark-cancelled voids an issued invoice only on one `SR` that names it and negates its sum exactly; no other action changes an issued invoice's charges or snapshot. | DB |
| BIL-52 $ | A top-up's preview refuses quarter hours unless its total pays the account's minus exactly, a total below 1 cent (`topup_amount_out_of_range`), a child the account's payer does not pay for now - another payer's, one with a second payer, a person without the student role (`mixed_payers`) - and a closed account (`prepaid_account_closed`), all before sevDesk is read; it reports a payer without a sevDesk contact and a subject without a part as blockers, with no invoice and no sevDesk read; without positions it proposes the composition of the last top-up that sevDesk may hold - not a failed one - and that is in whole hours, no remainder top-up, at today's rates, and none without one. | DB |
| BIL-53 $ | A person's write leaves a lesson `held` only from 30 minutes before its start - exactly 30 minutes included - on create, tick and move alike; one that starts later is `lesson_not_started` and stores and charges nothing; a cancellation is never refused for its time; the list's filter `holdable` and the quote's `holdable` answer the same rule on the API's clock, its boundary included. | DB |

The money rules of the slices not yet built (SF5 and later: an issued invoice is immutable, no stored balance) get their rows with the slice that builds them, before its first test.

### Auth and rights

From [`user-authentication.md`](specs/user-authentication.md), [ADR 0008](decisions/0008-user-authentication-and-reach.md)
and [`bot-decoupling.md`](specs/bot-decoupling.md).

| Id | Contract | Layer |
|---|---|---|
| AUTH-1 $ | A request is authenticated only by a valid, unexpired knotum API token for its audience whose claims agree (`sub`, `amr`/`sid`, known roles, no client-only scope, a Discord token with vouched scopes only); anything else is a 401 with `WWW-Authenticate`. | Unit |
| AUTH-2 $ | Every guarded route answers 401 without a token and 403 without its scope; the login-client routes (redeem, revoke, link-code redeem) answer 403 to a person's token; the self-service routes (`/me/password`, `/me/sessions`) answer 403 to an application's token, whatever it holds, and to a person's token without `pwd`, and 401 to one whose session has ended. | Unit (API) |
| AUTH-3 $ | Safe by default: a `:own` token passes only routes made reach-aware on purpose; `require_scopes` refuses a `:own` scope and `require_access` a scope without one, at import. | Unit |
| AUTH-4 $ | A restricted person sees exactly their reach - their own party, and the targets of `PARENT_OF` and `PAYS_FOR`, never of `TUTOR_OF`; a party out of reach is a 404 like a missing one. | DB |
| AUTH-5 $ | Only an enabled client with a live secret gets a token; `client_credentials` draws on `application` grants only. | DB |
| AUTH-6 $ | A person's scopes are delegated grants ∩ role scopes (∩ the session's on refresh, ∩ `VOUCHED_SCOPES` on an exchange); a request only narrows, more or nothing is `invalid_scope`; a login client's own `application` grants never enter. | Unit |
| AUTH-7 $ | The client-only scopes (`login`, `exchange`, `billing:payment:read`) are grantable in `application` mode only, are in no role and never reach a person's token; no client holds both `login` and `exchange`, also under concurrent grants. | DB |
| AUTH-8 $ | `admin` is stored, `student`, `tutor` and `guardian` derive from the CRM and add no scopes; a removed role or a disabled account takes effect at the next refresh; `/me` answers from the token alone. | Unit, DB |
| AUTH-9 $ | A password login of an active account opens a session; every failure is one identical `invalid_grant`, verified against a dummy hash and before the account row is locked; every spelling of an address is one address. | DB |
| AUTH-10 $ | Lockout from the 5th failure, doubling to 15 minutes, persisted on denial; concurrent failures all count; the lock leaves existing sessions, refresh and revoke alone. | DB |
| AUTH-11 $ | Refresh rotates, for the issuing client only; a rotated-out token fails within 10 s and revokes the session after; a disabled account's refresh revokes it; an old token is never answered with the current one. | Unit, DB |
| AUTH-12 $ | `/revoke` ends only this client's session; revoking sessions, disabling an account and redeeming a reset end every live session, an invitation none. | DB |
| AUTH-13 $ | Only `auth:users:manage` creates an account: for an existing person party, one per party, a unique lowercase address, no token in the answer; deleting the party takes account, roles, sessions and tokens and keeps the audit. | DB |
| AUTH-14 $ | One-time tokens (invitation, reset, link code) are answered once and stored as a digest; a new one invalidates the earlier unused ones of its purpose; single use, also under races; every refusal is one `invalid_action_token`; purposes never cross. | DB |
| AUTH-15 $ | A password is 8 to 128 characters and nothing else; a redeem keeps the account's status and clears its counter and lock. | Unit |
| AUTH-16 $ | The Discord exchange: only an `auth:users:exchange` client, authenticated before any lookup; an active link to a party with an active account, every break the same `invalid_grant`; no session, no refresh token; vouched scopes only - no `account:*`, `auth:*`, billing or `calendar:manage`. | Unit, DB |
| AUTH-17 $ | Only `auth:users:manage`, or the person's own code through the bot, writes a Discord link, to a person party; an id linked elsewhere is a 409 and never moves; an unlink keeps an inactive row the feed shows; only an active link blocks a party delete. | DB |
| AUTH-18 $ | A Discord id is an exact decimal string up to 2^63-1; a number, sign, space, exponent or overflow is refused, never rounded and never a 500. | Unit |
| AUTH-19 $ | No password, refresh or action token, link code, client secret or address appears in a log, an audit detail or an error body; Discord ids appear in audit rows only. | DB |
| AUTH-20 $ | Every change to clients, grants, accounts, roles, sessions and links is audited with its actor, a no-op records nothing, and a denial that writes state is committed. | DB |
| AUTH-21 $ | Break-glass: `bootstrap-admin` ensures an enabled admin for an existing person party and prints an invitation or reset that replaces earlier ones; `bootstrap-client` grants in both modes, prints a new secret once and refuses a client-only scope as delegated without a partial write. | DB |
| AUTH-22 $ | Housekeeping deletes sessions and one-time tokens 30 days after `expires_at`, in a bounded batch that skips locked rows; a failing pass degrades the beat and leaves the other passes alone. | DB, workers |
| AUTH-23 $ | Refresh tokens and client secrets are stored only as digests or hashes, never in plain text. | DB |
| AUTH-24 $ | A person changes their own password only with the current one; a wrong one counts toward the login lock and commits, and while locked the right one is refused too; one of more than 128 characters is refused uncounted; refusing the current password costs one verification, right or wrong; a change ends every other session and the unused invitations and resets, never the caller's session. A person lists and ends only the live sessions of their own account; another's is a 404 like an unknown one. A session that has ended or expired loses all of this at once, even while its access token is valid or its request runs. | Unit (API), DB |
| AUTH-25 $ | Every answer of a route whose response schema carries a plaintext secret - the success, an OAuth2 denial, an error, the catch-all 500 excepted (it carries no secret) - says `Cache-Control: no-store`; this rule adds it to no other route; a response's `token`/`secret` string is typed `PlaintextSecret`. | Unit (API), DB |

### Data-protection guards

From `AGENTS.md` (_Data and secrets_) and the specs' security rules.

| Id | Contract | Layer |
|---|---|---|
| DP-1 $ | Outside the contract run no test reaches the internet, the tailnet or a cloud metadata address, and the contract run runs the contract tests only. | Unit |
| DP-2 $ | Committed fixtures hold no token, real address, IBAN, phone number or trial marker. | Unit |
| DP-3 $ | A data step refuses before it reads or connects: `seed-demo` only on a local host; the backfill file, the recorder's output and the trial env file only outside every work tree, symlinks resolved. | Unit |
| DP-4 $ | Secrets are never echoed: no database URL or password in a settings error or `repr`, no settings error in command output, a script prints an unexpected error by its type only, a bearer token is never sent to another host. | Unit |
| DP-5 $ | The request log holds no Discord id, no invoice number and no session id, also on a redirect or an unmatched path; uvicorn's raw access log stays off. | Unit |
| DP-6 $ | A recorded Graph fixture is pseudonymised: names, locations, categories and ids replaced, dates shifted, only allowlisted fields kept. | Scripts |
| DP-7 $ | Data that may carry names stays out of side channels: a refused setting repeats no input, a job's payload holds ids only. | Unit |
| DP-8 $ | Only `app/integrations/transport.py` reaches the network, and only the Graph token request sends a form as a read, so `dry_run` and unknown outcomes cannot be bypassed. | Unit |
| DP-9 $ | A probe against a live mailbox runs only by hand: it refuses CI and pytest without a mock transport, sends each write once, deletes what it created and names what it left behind, also after an interrupt. | Scripts |
| DP-10 $ | An agent session (`CLAUDECODE=1`) is refused a live system at the code's entry points - a net for accidents, not a boundary, since the marker is an environment variable: `Database.from_url` and the online migrations refuse a host but `localhost` or a loopback address before an engine exists, no request reaches an integration account but a `trial` one (Graph and the alerts webhook included), and `sevdesk-doctor live` refuses to start. The DB tests stop before a `TEST_DB__URL` that is not local, for everyone. | Unit |

### Migrations

From [ADR 0002](decisions/0002-pooled-vs-migration-url.md), [ADR 0005](decisions/0005-multi-schema-db.md) and
`AGENTS.md` (_Conventions_, Migrations).

| Id | Contract | Layer |
|---|---|---|
| MIG-1 $ | The chain has one head and applies from an empty database to head. | Unit, DB |
| MIG-2 $ | The schema at head equals the models, including what `alembic check` cannot see: check expressions, server defaults, `ON DELETE` and enum labels. | DB |
| MIG-3 $ | The database refuses what the domain rules forbid (rule G, billable status, `RESTRICT` on a party, one pending job per key, one mailbox per address, one active charge per lesson on either path and a charge on exactly one path, `RESTRICT` on a lesson with charges, one open credit account per payer, a credit account's window in order, a top-up's invoice and an adjustment's note, an invoice's payment state stored whole and never paid below 0, a credit account named exactly by a top-up, a top-up position's rule G and `RESTRICT` on its child and its invoice, a sync state's source and failure code). | DB |
| MIG-4 $ | A downgrade restores the previous schema and keeps its data; one that would delete a charge or a payment state read from sevDesk refuses and changes nothing; the downgrade to base leaves no relation and no enum type. | DB |
| MIG-5 $ | A failing upgrade changes nothing; a data-carrying revision moves exactly its rows and audits the grants it removes. | DB |
| MIG-6 | `migrations/env.py` creates the schema of every model package; a retired schema is created and dropped by its revisions only. | DB |

### Calendar sync and categories

From [`calendar-categories.md`](specs/calendar-categories.md) and
[ADR 0011](decisions/0011-integration-jobs-and-graph-notifications.md).

| Id | Contract | Layer |
|---|---|---|
| CAL-1 $ | The tagging never writes an event that has a category - not at once, not after a later change, not on the echo of our own write - and never an occurrence or an exception. | Unit, DB |
| CAL-2 $ | No tagging rule sets a category marked manual (`Abgesagt`): the settings refuse it, a mailbox's stored rules are checked again on every run, and the handler refuses it. | Unit, DB |
| CAL-3 | The first matching rule decides: Teams, then Telefon, then Discord on a `* mit *` title; no medium, no category; a mailbox's own rules replace the global ones. | Unit |
| CAL-4 | Matching works on the whole stripped title or location, ignores case and never backtracks; a phone location follows billing's definition. | Unit |
| CAL-5 $ | Unknown is never "none": an event read without its categories, Teams fields or location is refused; a delta item without them stays a candidate. | Integrations, DB |
| CAL-6 $ | A series master is written once; its exceptions are read before and after, and a changed or vanished one is reported, never written back. | DB |
| CAL-7 $ | A write to Graph is never repeated: a 429 carries its `Retry-After`, a write that may have arrived is an unknown outcome, and the retry reads first. | Integrations, DB |
| CAL-8 $ | In `dry_run` nothing is written to Graph or stored as delta state; the next `live` run starts a new round. | Integrations, DB |
| CAL-9 $ | Every client for a mailbox first confirms that its default calendar belongs to that address, and fails closed. | Integrations |
| CAL-10 $ | Only `calendar:manage` reaches the mailbox routes; a Discord exchange never carries it. | Unit (API) |
| CAL-11 $ | Mailbox routes: an address is unique across spellings and races; bad input is a 422 that stores nothing; a real change stores one `ensure_mailbox` job, a no-op none; an answer never shows the digest, the subscription id or the delta link. | DB |
| CAL-12 $ | A notification acts only for a known subscription with a matching `clientState` digest and an active mailbox, which comes from the subscription, never the resource; anything else stores nothing and answers 202, never a 500. | DB |
| CAL-13 | The Graph routes echo a validation token; an oversized body or batch is refused before any database read; a failing insert answers 5xx; they are not in `openapi.json`. | Unit (API) |
| CAL-14 | A burst of notifications costs one pending tag job per event (debounced, bounded, one more while it runs); a sync never pulls a debounced job forward. | DB |
| CAL-15 $ | One subscription per active mailbox; a leftover is deleted only on an exact URL match; renewal ahead of expiry; an inactive mailbox is unsubscribed; a run whose row changed meanwhile writes nothing; missing categories are created, existing ones never changed. | DB |
| CAL-16 | Delta sync continues from the stored link and starts a new round on age or a refused link, at most once per run; a failing round keeps the old link; an inactive mailbox is not read. | DB |
| CAL-17 $ | Nothing from Graph redirects a request: next and delta links go only to this mailbox's delta on Graph; an id is one percent-encoded path segment of Graph's alphabet. | Integrations |
| CAL-18 $ | No log line, error, `repr`, `last_error`, alert or answer holds a title, location, address, event or subscription id, `clientState` or delta link. | Each layer that logs |

### Scheduling

From [`calendar-week.md`](specs/calendar-week.md). A row joins this table with the slice that builds it, from the
spec's "Test contract".

| Id | Contract | Layer |
|---|---|---|
| SCH-2 $ | A tentative occurrence never gets a lesson; once busy, the next import proposes its lesson; a vanished tentative occurrence leaves no row. | DB |

### Jobs

From [`calendar-categories.md`](specs/calendar-categories.md) (decisions B to I) and
[ADR 0011](decisions/0011-integration-jobs-and-graph-notifications.md).

| Id | Contract | Layer |
|---|---|---|
| JOB-1 | Two claims never take the same job; a claim takes the job due first. | DB |
| JOB-2 | One pending job per kind and key; a further call pulls an unattempted twin forward but never cuts a backoff short; overlapping calls wait instead of deadlocking. | DB |
| JOB-3 | Debounce: each call moves the due time, never past `max_delay` after the first. | DB |
| JOB-4 | Retry doubles from 1 minute to the 1 hour cap; a longer `Retry-After` wins up to the cap; after the last attempt the job is `failed`. | Unit, DB |
| JOB-5 | A job that fails or is deferred beside a pending twin is deleted, and the twin takes the greater attempts and due time. | DB |
| JOB-6 | A running job is claimed again only after its lease, as an attempt; without an attempt left the claim fails it; a stale holder changes nothing. | DB |
| JOB-7 | A job of an unknown kind is no attempt; it waits `RETRY_CAP`. | Workers |
| JOB-8 $ | A handler that raises, times out or cancels itself is a failed attempt; `last_error` holds the class and status, never the message or the payload. | Workers |
| JOB-9 | `/health` is unhealthy without a fresh ok beat of each worker; only a failing queue call degrades the beat, a failing handler never. | Workers, unit |
| JOB-10 | A loop without progress past the handler timeout ends the process; an idle worker or a long handler within its timeout does not. | Workers |
| JOB-11 | A stop makes the running job due at once without an attempt; jobs stored while stopped are worked; the start stores `ensure_mailbox` for every mailbox once. | Workers, DB |
| JOB-12 $ | A job that becomes `failed` is posted once with kind, id, attempts and error label; a failing post is logged by its class, never repeated, and changes neither the job nor the beat. | Workers |
| JOB-13 | A handler's finding is posted once, after its success is stored. | Workers |
| JOB-14 $ | The alert goes only to a `discord.com` webhook; its URL is a secret and never logged. | Integrations |
| JOB-15 | Housekeeping deletes `succeeded` jobs after 30 days and `failed` ones after 90, nothing else, in a bounded batch. | DB |

### CRM

From [`crm-api.md`](specs/crm-api.md) and [ADR 0007](decisions/0007-crm-system-of-record.md).

| Id | Contract | Layer |
|---|---|---|
| CRM-1 $ | Creating a party with its contact infos and roles is one atomic call; a refused part writes nothing. | DB |
| CRM-2 | Every party write answers with the detail `GET /parties/{id}` returns; an unknown id is a 404 (`party_not_found`, `person_not_found`, `company_not_found`). | DB |
| CRM-3 | An update changes only the fields sent; an empty update or an unchanged PUT is no write. | DB |
| CRM-4 $ | Contact values are stored normalised - addresses lowercased, phone numbers in E.164 (region DE) - in the same form on every path; normalising twice changes nothing; an invalid value is refused without repeating it. | Unit, DB |
| CRM-5 $ | A party holds each contact once (two spellings of one number are one); subject titles are unique ignoring case; a conflict is a 409 that leaves the transaction usable. | DB |
| CRM-6 | A role PUT creates or replaces and is idempotent; an unknown subject is a 422 that writes nothing; removing a missing role is `role_not_found`. | DB |
| CRM-7 $ | Relations follow the rule table and never point at their own party; a PUT is idempotent; removing a role removes the `TUTOR_OF` it anchored. | DB |
| CRM-8 $ | The payer: no `PAYS_FOR` means the student pays; exactly one names that party; several are ambiguous and none is picked. | DB |
| CRM-9 $ | A party is not deleted while an ext or billing link holds it (`409 party_in_use`, the row locked before the check); otherwise its roles, contacts and relations go with it. A subject a role still references is not deleted either (`409`). | DB |
| CRM-10 $ | Every ext or billing column that references a party has its delete guard. | Unit |
| CRM-11 $ | Every write moves `updated_at` of exactly the parties it touches, both sides of a relation. | DB |
| CRM-12 | List and search: every word of `q` matches a name or contact value; a fixed, case-insensitive order; pages without gaps or repeats; `total` counts the filtered set; a page costs a fixed number of statements. | DB |
| CRM-13 | The `updated_since` feed returns every party with `updated_at` at or after the time given. | DB |
| CRM-14 $ | A `crm:read:own` reader sees only their reach; every other CRM route answers 403. | DB, unit (API) |
| CRM-15 $ | Concurrent writes on one person or relation pair wait for each other, never a 500 or a deadlock. | DB |
| CRM-16 $ | Text Postgres cannot store (NUL, a lone surrogate, oversize) is a 422, never a 500 that logs the value. | Unit (API) |

### Messaging

Planned contract for the [WhatsApp inbox](specs/whatsapp-inbox.md). These rows describe future coverage.
Use synthetic observations only. The first demonstration has no live receiver, provider calls or model calls.

| Id | Contract | Layer |
|---|---|---|
| MSG-1 | The latest eligible direction by original time determines reply status. An acknowledgement reopens a thread. A tied incoming event stays open. Viewing the chat or receiving a status does nothing. | Unit |
| MSG-2 $ | Imported history alone creates no open work. A live duplicate counts once in either delivery order. Concurrent retries and restart preserve the same messages and launch cutoff. | Unit for eligibility, DB for uniqueness and restart |
| MSG-3 $ | Only a unique person matches automatically. Unknown or shared numbers remain separate. An authorized manual link survives replay, refuses a competing choice and never edits the CRM. | DB |
| MSG-4 $ | Group authorized sources before status, filtering, counting and paging. A reply to a linked second number can answer the first. A different parent stays separate. Recompute after assignment. | DB |
| MSG-5 $ | A password session needs the approved read grants. Assignment also needs its own grant. Application and vouched access fail. Reads have no external effect. Check the proposed cache extension alongside AUTH-25. | Unit (API) for declarations, DB for access |
| MSG-6 $ | Customer, prospect and unassigned deadlines follow the approved lifecycle and original times. Before deletion, recheck changed facts. Restore and replay cannot recover expired content. | Unit for clocks, DB for races and recovery |
| MSG-7 $ | Verified inbound work belongs to the expected account. A success response follows durable acceptance. Jobs tolerate repeats, suppress revoked content and report gaps without exposing message content. | Unit for parsing, DB for atomicity, Workers for recovery |

### API conventions and operations

From [`api-conventions.md`](specs/api-conventions.md), [ADR 0006](decisions/0006-error-envelope.md),
[`ARCHITECTURE.md`](ARCHITECTURE.md) and `AGENTS.md` (_Conventions_).

| Id | Contract | Layer |
|---|---|---|
| API-1 | Every non-2xx body is the envelope `{detail, code, errors?}` - domain errors, validation, unknown routes and methods, and the 500. | Unit (API) |
| API-2 $ | Clients never see internals: an instance message only where its class exposes it; a 500 is generic and carries the request id. | Unit (API) |
| API-3 | A domain error's category sets its status; an error outside every category is a 500, never a guess; its `code` is unique and stable. | Unit |
| API-4 | Lists take `limit` 1 to 100 and `offset` within the integer range, refuse unknown parameters and answer a page that echoes its window, never a bare array. | Unit |
| API-5 | `openapi.json` documents what a route answers (401 and 403 where a token or scope is needed, its domain errors with their examples) and holds for generated clients: unique `{tag}_{function}` ids, no dangling references, no integer JavaScript would round, Discord ids as strings. | Unit |
| API-6 $ | A failing commit is a 500, never a 2xx; a request opens one database session, and a refused request writes nothing but what its denial must keep. | Unit (API), DB |
| API-7 $ | A database error never repeats its bound parameters in a log. | DB |
| OPS-1 $ | A malformed setting stops the start, naming the field and repeating no value; an empty `CALENDAR__CATEGORIES` or `CALENDAR__RULES` means the default. | Unit |
| OPS-2 | Every request gets a request id the response echoes; a 403 logs the principal and the missing scopes; a 500 logs its traceback under the same id. | Unit |
| OPS-3 | `/health` answers 503 when the database or a worker is unhealthy, and names the version while degraded. | Unit (API) |
| OPS-4 $ | The import boundaries hold: the CRM imports only `app.core`, the shared API vocabulary and itself; each other domain imports what `ARCHITECTURE.md` names; the rule modules are pure; one writer per external link table. | Unit |
| OPS-5 | The image runs on the Python `.python-version` names (`test_python_version`). | Unit |

## Mutation run

`just mutate` mutates the billing and auth code (`[tool.mutmut]` in `pyproject.toml`: `app/services/billing/`,
`app/api/v1/billing/`, `app/integrations/sevdesk/`, `app/services/auth/`, `app/core/auth/`, `app/api/v1/auth/`) and runs
the suite against every mutant, the DB tests included; it prints a score per directory: killed and timed-out mutants
over all mutants. A PR that removes or rewrites tests of these rows states the scores before and after; they may not
fall, except for a mutant the PR shows to be equivalent. The baseline is in
[`specs/test-budget.md`](specs/test-budget.md).

## Out of scope

- **Configuration for its own sake** (`AGENTS.md`, _Test budget_): workflows, the Dockerfile, release config, the
  lockfile, compose services, recipe wiring, token values, export lists, constants, defaults and the example env
  files - except the refusals and safety defaults of DP-3, BIL-15 and BIL-18. A broken config fails the build, CI or
  the deploy's `/health` gate by itself. A config test stays only when
  it catches a failure nothing else shows before production, and its docstring names it (`test_python_version`).
- **Copy and shape:** descriptions, examples and route lists in `openapi.json` - `just openapi-check` shows every
  change to them in the diff. That every declared error has its example is API-5.
- **Framework and library behaviour:** argparse, pydantic's enum and type validation, SQLAlchemy relationships,
  FastAPI's own 422.
- **Tests of a test helper** ("the check catches every import form"): breaking the code under the check, once, in
  the PR that changes the check, shows it works.
- **The same behaviour on two layers,** and equivalence checks for a finished one-off change (a rename, a retired
  command).
- **Query plans and timings** that depend on the planner or the machine.

## Rules

1. A test's title states the behaviour; reading it tells the row. A table's rows may name their case in `ids`.
2. A fixed bug gets one regression test, on the cheapest layer that can see it, under the row it broke.
3. A change of behaviour within a row may update tests; changing a row changes its spec first, then this file.
4. A new area or module adds its rows here in its first slice, from its spec, before any test.
5. The harness (`conftest.py`, `tests/network_guard.py`, the DB fixtures) is no budget item and stays; DP-1 names
   what it guards.
