# Spec: Billing (lessons, rates, invoice drafts in sevDesk, prepaid credit)

> Status: Accepted, 2026-11 - SF0, SF1-1 to SF1-4, SF2-1 to SF2-3, SF2-4, SF2-5, SF2-5b, SF2-6, SF2-7 (its write leaves in `live` once the lesson calendar is named; SP-CAL2 is replaced, 2026-12-26, and its look at the first real mark is open), SF3-1, SF3-2, SF4-1 to SF4-5, SF5-3 done (SF5-3 ticked the charge boxes of SF2-3 and SF2-5); SF4-6 (minutes and the student's name on the calendar occurrences) built, in review; SF-PAY built and checked against the real account (Q19, 2026-12-15); SP-CAL done (Q9 and Q16 answered). SF5-1 (the golden scenarios), SF5-2 (texts, `money.py`, `builder.py`) and SF5-4 (the preview, the fake sevDesk mode, `SEVDESK__PART_IDS`) and SF5-5 (prices on the lesson reads, the open lessons and the quote; `GET /subjects`) and SF5-6 (payer blocks and deferrals; `billing.payer_deferral`, revision `0029_billing_payer_deferral`), SFP-1a (credit accounts; `billing.prepaid_account` and `billing.prepaid_entry`, revision `0030_billing_prepaid`; the route `prepaid`), SF6-1 (the create of a draft, `GET /invoices` and `GET /invoices/{invoice_id}`; `invoice_create.py`), SF6-2 (reconcile, refresh, discard and mark-cancelled; `invoice_actions.py`, `InvoiceStateError`, no migration) and SFP-1b (charging at the tick: `settle_prepaid` and `settle_account` in `prepaid.py`, `lesson_charge.prepaid_account_id` and `ck_lesson_charge_target`, revision `0031_billing_prepaid_charge`; `POST /prepaid-accounts/{account_id}/settle`) and SF6-3 (the payment state: `payment_state.py`, the invoice columns of revision `0032_billing_invoice_payment`, `display_state`, `paid_cents`, `open_cents` and `due_on` on every invoice response) and SF6-4 (the invoice list: `view`, `q` and `payer_id` on `GET /invoices`, `GET /invoices/summary`, the detail's positions and history, reconcile's candidates; `words_match` and `party_ids_matching` in `app/services/crm/names.py`; no migration) and SFP-1c (the statement in `statement.py`, adjustments and their void, the close in `prepaid.py`; `ck_prepaid_account_window`, revision `0033_billing_prepaid_close`; `just billing-backfill` opens credit accounts) and SF6-5 (the scheduled refresh: `billing.refresh_invoices`, `refresh_invoices_job` in `jobs.py`, the invoice columns `sevdesk_missing` and `refresh_attempted_at` of revision `0034_billing_invoice_refresh`, `sevdesk_missing` in `attention`, ADR 0013 accepted; the refresh route's `404` now flags instead of answering `invoice_state`; `HANDLER_TIMEOUT` moved to `app/services/jobs/handler.py`) and SFP-2a (top-up invoices: `topups.py`, `build_topup` and `rate_on` in `builder.py`, `invoice.kind` and `invoice.prepaid_account_id` and `billing.topup_position` of revision `0035_billing_topup`, the routes `POST /prepaid-accounts/{account_id}/topups/preview` and `.../topups`, `kind`, `prepaid_account_id` and `topup_minutes` on every invoice response and the list's filter `kind`; `refuse_unsendable`, `save_draft` and `store_outcome` in `invoice_create.py` and `read_parts` and `first_names` in `preview.py` are shared with the top-up's create and preview, and `prepaid.py`'s `_hold` is `hold_accounts`) and SFP-2b (credit at issue: `post_topup_credit`, `rebook_topup_credit` and `void_topup_credit` in `prepaid.py`, `accept_sevdesk_amount` in `invoice_actions.py` and the route `POST /invoices/{invoice_id}/accept-sevdesk-amount`, `sevdesk_amount_differs` and `unpaid_over_14_days` on every invoice response, `topup_pending`, `low_credit` and the filter `low_credit` on the account read, the statement's payment badge; `paid_students` in `app/services/crm/payers.py` is the one rule of `students_paid_by`; no migration) and SFP-2c (credit in hours: `hours_left` on the account read, from `account_rate_cents` - the one rate `low_credit` compares with - and `hours_left` in `prepaid.py`, `hours_total` on every invoice response, `hours_text` in `money.py`; no migration) and SF2-8 (held only from 30 minutes before the start: `HELD_WINDOW`, `require_started` and `LessonNotStartedError` in the lesson services, `holdable` as a filter of `GET /lessons` and on the quote; no migration) and SF5-7 (a subject's sevDesk part as data: `subject_parts.py`, `billing.subject_part` of revision `0036_billing_subject_part`, the routes `subject-parts` and `sevdesk-parts`, `just billing-link-subjects`; `SEVDESK__PART_IDS` is gone) built, in review: the answers on order, delivery day and quantity are in (2026-12-21), the maintainer's sign-off of the scenarios is open; the golden top-ups await #472's sign-off. With SF5-4 `berlin.py` is the one home of `BILLING_TIME_ZONE`, `berlin_day` and `berlin_midnight` (moved from `lessons.py`); with SF5-5 `LessonRoute` and `route_lesson` live in `payers.py` (moved from `invoices.py`), and `builder.price` is the one price of a position, a lesson read and a quote; with SF5-6 `lesson_findings` in `preview.py` is the one rule of the blockers and warnings that need no sevDesk read, for the preview and the payer blocks, and `resolve_payers` in `app/services/crm/payers.py` the batch form of `resolve_payer` over one rule; with SFP-1a `route_lesson` reads `RouteMarks` (`route_marks`: the manual marks and `prepaid_windows`) and the lesson's Berlin day, `students_paid_by` beside `resolve_payer` is the same rule from the payer's side, and only an open account's window routes to `prepaid` (a closed one routes nothing, as [Credit accounts](#credit-accounts) has it for lessons inside a closed window); `violated_constraint` moved to `app/core/db/integrity.py` (from `lessons.py` and `app/services/auth/users.py`), shared by the services that translate a unique violation; the Route bullet of [Pricing, charges and invoices](#pricing-charges-and-invoices) names `route_lesson(payer_id, day, marks)`, the signature SFP-1a built (it said `(lesson, payer, accounts)`); with SFP-1b `PrepaidWindow` and `prepaid_windows` live in `payers.py` beside `manual_payers` (moved from `prepaid.py`, which now reads the route rule), `resolve_lesson_payer` in `lessons.py` (moved from `payers.py`: it is a lesson write, so it ends with `settle_prepaid`) and `as_billable` in `rates.py` (moved from `lessons.py`), and `settle_prepaid` takes the writes' `Charging` - the default rate and the principal a charge stores - and `reprice` (it said `settle_prepaid(session, lesson)`). SP-SD done (2026-11-11, run
> `run202611112124164167`): every question is answered and the spec is frozen; a change needs the maintainer's
> approval.
> **Amended 2026-11-25** (approved by the maintainer in the session): every invoice uses one sevDesk layout that
> prints the GiroCode and the PayPal link itself, so the knotum API reads no payment method and sets no link (decision K,
> SF1-4 removes the reads; the spike's S15 texts follow the new blocks). Head text, foot text and position
> description follow the maintainer's templates of 2026-11-18, with one foot text for everyone
> ([Family-visible texts](#family-visible-texts)). A new slice, SF-PAY, answers knotum Site's `/zahlung` with an
> invoice's payment state under the new scope `billing:payment:read`
> ([Payment-request lookup](#payment-request-lookup)), for `RE` invoices only, built on SP-SD's fixtures and checked
> against the real account by the maintainer's read-only doctor run (Q19) before its release.
> Tests moved on 2026-12-05 ([`test-budget.md`](test-budget.md), B2): the architecture tests of every domain live in
> `tests/test_architecture.py`, one table row per boundary; the slices below name the files they had then.
> Tests moved on 2026-12-07 ([`test-budget.md`](test-budget.md), B6): the status, scope and error tests of every route
> live in `tests/api/test_route_contract.py`, one row per route, and the token grants in
> `tests/api/test_auth_token_grants.py`; the slices below name the files they had then.
> **Amended 2026-12-09:** point 2 of knotum Site's [admin
> roadmap](https://github.com/knotum/site/blob/main/docs/admin/roadmap.md) (sending) supersedes the frozen decision B,
> as the maintainer's deliberate change: during the trial phase "create invoice" makes drafts as before; once the
> maintainer turns `BILLING__SEND_INVOICES` on, the knotum API sends a draft through sevDesk, which finalises it
> ([decision B](#decided-defaults), [Sending](#sending)). The send calls are not verified (SP-SD2), the mail is pending
> approval (M13), and Storno, reminders and resending stay in sevDesk pending M14 to M16; the non-goal, the route map's
> last line, the "Never" list, SF6-2's architecture criterion and SF-PAY's dunning sentence follow.
> **Amended 2026-12-09:** decision C becomes one block per payer, following the roadmap's deviation 1 and its
> decision "Combining": the maintainer picks the lessons of one invoice and defers the rest; no setting
> ([Open lessons per payer](#open-lessons-per-payer), SF5-6).
> **Amended 2026-12-09:** following deviation 3, the knotum API reads and stores paid amount, payment day, due date
> and - once SP-SD2 verified it - the dunning level, derives a display state and refreshes on a schedule
> ([Payment state](#payment-state), SF6-3 to SF6-6); the scheduled sevDesk read needs a new ADR amending ADR 0010
> point 4 (M17); the non-goal "Detecting payments" becomes "Booking payments".
> **Amended 2026-12-09:** following deviation 4, a lesson stores the kind, time and channel of its cancellation,
> and the knotum API sets `Abgesagt` on the appointment of a late cancellation or a no-show; decision M stays as it
> is; whether the knotum API suggests "billable" or "free" from the terms' 24-hour rule, and by which reading, is
> pending (M12); SF2-6 waits for it ([Cancellations](#cancellations), SF2-5 to SF2-7).
> **Amended 2026-12-09:** following deviation 5, the import runs by itself as a job of the existing worker, and a
> vanished appointment shows instead of passing silently ([The import as a job](#the-import-as-a-job), SF4-4,
> SF4-5).
> **Amended 2026-12-09:** the non-goals "A job queue, a background sync, webhooks (ADR 0010)" and "writing to the
> calendar" are rewritten: ADR 0011 brought the queue, and the roadmap's goal 1 has billing write `Abgesagt`.
> **Amended 2026-12-09:** following deviation 9, SFP-1a to SFP-2b are re-timed to run stacked beside SF6, keeping
> their real dependencies ([Timeline](#timeline--phasing)); showing credit in hours is open (M20, SFP-2c).
> **Amended 2026-12-09:** following the roadmap's decision "Hosting", the screens are knotum Site's hosted admin app,
> not a helper on the maintainer's machine: the header, the non-goals "The screens" and "Hosting the admin
> screens" follow.
> **Amended 2026-12-09:** reads for the admin's goal 1 screens - names, prices, open lessons per payer, unconfirmed
> lessons, a sync status - each billing's own data that both the Mac and the iPad read
> ([knotum Site's asks](#knotum-sites-asks)); new sections [What exists](#what-exists-reuse-change-rebuild) and
> [Test contract](#test-contract); new slices SF1-5, SP-SD2, SP-CAL2, SF2-4 to SF2-7, SF4-4, SF4-5, SF5-5, SF5-6,
> SF6-3 to SF6-9 and SFP-2c.
> **Amended 2026-12-09:** slip - the configuration row of `GRAPH__MODE` said the calendar client has no write; it
> has had one (`set_categories`) since the calendar categories arc.
> **Amended 2026-12-09:** wording - "the helper" in decisions T and W, [Invoice states](#invoice-states) and
> [Credit accounts](#credit-accounts) is the admin app, or the knotum API's answer it shows; the sketch
> ([`PROJECT.md`](../PROJECT.md): roadmap item 3 and the Billing target in "Where we are") changes in the same PR:
> billing creates invoices in sevDesk - drafts first, then sent once the maintainer turns sending on - reads their
> payment state on a schedule, and knotum Site's hosted admin app is only the UI.
> **Amended 2026-12-10:** knotum Site's follow-up asks A-B19 to A-B25 ([knotum Site's asks](#knotum-sites-asks)):
> `GET /billable-lessons` filters by `lesson_id`; a block without a payer cannot be deferred, and a block's
> `until_next_lesson` is what "until the next lesson" sends (decision AB); a `prepaid` block names its account; the
> credit account read's fields and filters, the top-up request in minutes, `sevdesk_amount_differs` and
> `accept-sevdesk-amount` reading sevDesk first, `topup_position` storing the subject, and the upper bound of a
> top-up's total pending approval (M28) ([Credit accounts](#credit-accounts)); the `attention` view holds what needs a
> person and no final invoice ([The invoice list](#the-invoice-list)); "the helper" in M6 and M11 is the
> admin app, and the sketch's "Draft" ([`PROJECT.md`](../PROJECT.md), "Words we use") follows decision B in the same
> PR; new test rows BIL-42 and BIL-43.
> **Amended 2026-12-10:** knotum Site's asks A-B26, the rest of A-B9 and the billing side of A-R12
> ([knotum Site's asks](#knotum-sites-asks)): a refresh compares only the sum of an invoice of kind `manual`, and
> recording one refuses a sevDesk number that is not one issued invoice of the payer's contact with the lessons' sum
> (`sevdesk_invoice_not_recordable`) - both inside SF6-9, still **pending approval** (M19); M13's proposed recipient
> is the payer's one e-mail labelled exactly `invoices`, else its only e-mail, and a send without one is
> `no_invoice_recipient`, of which the preview warns while sending is on - still **pending approval** (M13, SF6-8),
> in the wording of `registration.md`'s `payer.invoice_email`; `POST /invoices/manual` joins the route map; new
> test row BIL-44, BIL-37 widened. The same day, after review: SF6-9 finds a recorded invoice by its sevDesk id and
> translates the race on `uq_invoice_sevdesk_invoice_id`; the first sentence of SF6-9 names the statuses its
> technique accepts.
> **Amended 2026-12-10:** knotum Site's asks A-B27 and A-B28 and the rest of A-B25
> ([knotum Site's asks](#knotum-sites-asks)): the credit account read lists the account's `students`
> (`students_paid_by`, SFP-1a), so a first top-up has its children, and a child outside them is `mixed_payers`; an
> issued top-up's refresh sets no `drift`, and `sevdesk_amount_differs` takes its place (SFP-2b), so SFP-2a is
> released only with SFP-2b; the Portal arc of [`PROJECT.md`](../PROJECT.md)'s roadmap names the admin app instead
> of "the admin helper". BIL-42 and BIL-43 say so.
> **Amended 2026-12-12:** knotum Site's ask A-B29 ([knotum Site's asks](#knotum-sites-asks)): a recorded
> cancellation may carry a closed `reason` - `emergency`, `school` or `other`, no free text, no health value - on
> `PUT /lessons/{lesson_id}/cancellation` and `LessonResponse.cancellation`, only with status `cancelled`, in a
> slice of its own (SF2-5b) that stays **pending approval** (M21), so SF2-4 and SF2-5 ship without it; M21's
> proposal follows the maintainer's answer knotum Site reports, not yet confirmed here; new test row BIL-45.
> **Amended 2026-12-09:** following the roadmap's decision of 2026-12-09, a tentative appointment is no lesson
> (`reason = tentative`, checked right after all-day); the slice is CW-1 of [`calendar-week.md`](calendar-week.md).
> **Amended 2026-12-09 by [`registration.md`](registration.md):** the overview reads (RG-15, RG-16) and the creation of a
> payer's sevDesk contact (RG-9, RG-10) are billing code owned by `registration.md`; this spec carries pointer rows.
> **Amended 2026-12-13** (approved by the maintainer in the session): M12, M14 to M16, M19 and M25 as proposed and
> M21 as amended on 2026-12-12 - the answers knotum Site had reported from its session of 2026-12-12
> ([For the maintainer](#for-the-maintainer)); SF2-5b, SF2-6 and SF6-9 no longer wait for an answer. The first
> release knotum Site's admin app builds on is cut once SF2-4 and SF2-5 are merged, and knotum Site's A-U6 sets how a
> breaking contract change ships ([Timeline](#timeline--phasing)). M13, M17, M18, M20, M22 to M24 and M26 to M28 stay
> open.
> **Amended 2026-12-13, round 2** (approved by the maintainer in the session): M22 to M24, M26 and M27 as proposed;
> M18 approved with no import at all - the list holds only the knotum API's invoices, and one written by hand in
> sevDesk stays there, so the P2 import is gone; M28 answered: a top-up's total has no upper bound
> ([For the maintainer](#for-the-maintainer)). M13, M17 and M20 stay open.
> **Amended 2026-12-13, round 3** (approved by the maintainer in the session): M13 as proposed - the recipient's mark
> is the CRM's contact-info label `invoices` (`INVOICE_EMAIL_LABEL`), which `registration.md`'s take-over sets, not a
> sevDesk field; M17 approved with one run a day instead of every 15 minutes - the spec sets `REFRESH_AT` to 09:00
> Berlin, after sevDesk's bank sync, and lets a run cut short by `REFRESH_BATCH` or the handler's timeout store its
> successor at once; M20 as proposed, since a family's children share one rate
> ([For the maintainer](#for-the-maintainer)). No M question stays open; Q19 (the maintainer's doctor run) and the
> spike questions Q20 to Q31 stay open until their runs.
> **Amended 2026-12-13 by [`registration.md`](registration.md):** keeping a linked sevDesk contact's address in line
> with the payer's CRM address (RG-P1-3, P1) is billing code owned by `registration.md` as well, a write on a row of
> `billing.sevdesk_contact_write`; the address itself is the CRM's (`crm-api.md`, decision P).
> **Amended 2026-12-15** (approved by the maintainer in the review of SF-PAY, #258): the payment-request lookup ignores
> drafts outright (confirmed), `billing:payment:read` is client-only (decision X), and the request log redacts the
> invoice number ([Payment-request lookup](#payment-request-lookup)).
> **Amended 2026-12-15:** Q19 is answered by the maintainer's read-only doctor run on the real account - the
> `invoiceNumber` filter lists exactly the invoice that carries the number - and moves to
> [Decided](#decided-formerly-open-questions) and [Verified behavior](#verified-behavior); the release that carries
> SF-PAY no longer waits.
> **Amended 2026-12-16 (SF2-7):** slip - `MARK_CANCELLED_CATEGORY` lives in `lessons.py` beside `record_cancellation`,
> which stores it, and `jobs.py` imports it with its handler: `jobs.py` imports `lessons.py` through the import, so the
> kind in `jobs.py` would be an import cycle. M27's ADR is [ADR 0012](../decisions/0012-lesson-mailbox-writes-use-the-group-grant.md),
> accepted by the maintainer on 2026-12-21, and scoped to this write: the categories of an event in the lesson
> calendar of `GRAPH__MAILBOX`. `set_lesson_event_categories` refuses an `etag` until SP-2 showed Graph honours
> `If-Match`, so the parameter cannot be passed by mistake. Slip, found in review: a dismiss or an assignment made
> before the cancellation would have silenced the taken-back flag, so taking a cancellation back clears the
> acknowledgment of a cancelled occurrence (`update_lesson`).
> **Amended 2026-12-16:** SF4-6 added with the maintainer's approval (knotum/site#411): an item of
> `GET /calendar/events` carries `minutes` - the appointment's length as the import measures a lesson's, `null` for
> an all-day entry or a length no lesson can have - and `student_name`, the name of its lesson's student
> ([Calendar import](#calendar-import), SF4-6); new test row BIL-49. A precondition on dismiss (`409` when the
> occurrence changed in between) is not built; it stays a proposal.
> **Amended 2026-12-17** (approved by the maintainer in the session; from knotum/site#413's review, L3): a lesson is
> `held` only from 30 minutes before its start - `POST /lessons` and `PATCH /lessons/{lesson_id}` answer a later tick
> `422 lesson_not_started`, and a cancellation is never refused for its time (decision AO, SF2-8, new test row
> BIL-53); `GET /lessons` filters by `holdable` and the quote answers it (_decided 2026-12-21_).
> **Amended 2026-12-26** (decided by the maintainer in the session): the maintainer's calendar test rounds of
> 2026-12-23 and 2026-12-24 replace the probe run SP-CAL2 that
> [ADR 0012](../decisions/0012-lesson-mailbox-writes-use-the-group-grant.md) names before the `Abgesagt` write goes out,
> and the write no longer waits for it; the ADR's other condition, that `GRAPH__MAILBOX` is a member of the group, stays.
> Q29 and Q30 are answered ([Decided](#decided-formerly-open-questions)); what the
> import showed is in [What the test rounds showed](#what-the-test-rounds-showed), and how to work in the calendar in
> [`lesson-calendar.md`](../lesson-calendar.md). These answers come from the maintainer's test rounds, and no records
> were kept. No decision, requirement or money rule of the import changed.
> **Amended 2026-12-27:** the maintainer confirmed SP-CAL2's last criterion, and decided that ADR 0012 keeps its text:
> the note above says how its condition is met.
> **Amended 2026-12-30** (the maintainer chose links in the database, managed in the admin portal; knotum/api#511): a
> subject's sevDesk part is a link in `billing.subject_part`, kept per sevDesk account, and `SEVDESK__PART_IDS` is no
> longer read (PD4, [ADR 0014](../decisions/0014-subject-parts-are-data.md),
> [Subjects and their parts](#subjects-and-their-parts), the new slice SF5-7). Where an earlier slice names the
> setting, it describes what that slice built.
> Builds on the [project sketch](../PROJECT.md), [ADR 0010](../decisions/0010-outbound-integrations.md) (outbound
> integrations), [ADR 0011](../decisions/0011-integration-jobs-and-graph-notifications.md) (integration jobs),
> [ADR 0007](../decisions/0007-crm-system-of-record.md) (the CRM is the system of record),
> [`api-conventions.md`](api-conventions.md), [`crm-api.md`](crm-api.md) and
> [`user-authentication.md`](user-authentication.md).
> The screens are knotum Site's arc (its
> `docs/specs/admin-app.md`, a draft PR in knotum Site); this spec holds no UI.
> Replacement slots, offered slots and writing appointments are `calendar-week.md`'s (goal 2); series and their
> pauses `calendar-series.md`'s (goal 3) - both specs follow this one in the same stack.
> Written to be executed by coding agents: every requirement names its symbols, files and checkable criteria.

## Problem statement

The maintainer bills lessons by hand. An appointment sits in the Outlook calendar, its hours are typed into a time
tracker (Clockodo), the tracker hands the positions to sevDesk, and for a PayPal customer the foot text is swapped
by hand. Families that pay in advance are a project with a budget per cycle in the tracker.

The knotum API cannot help today:

- **It knows no lesson.** There is no lesson, no rate, no invoice and no credit in its data.
- **It calls nobody.** `ext.sevdesk_contact` has no writer, and no route reads a calendar or writes an invoice.
- **Nothing guards a mistake.** sevDesk has no sandbox and no documented call that deletes a draft, and an issued
  invoice can only be cancelled. Code that bills must be safe to write and to test before it is right.

## Goals

1. **Lessons are central data.** The knotum API knows which lessons took place, for whom and how long.
2. **The calendar proposes, a person confirms.** Lessons are imported from the lesson calendar; only a lesson the
   maintainer ticked is billed.
3. **One rate per student**, with a valid-from date, frozen on every position.
4. **Invoices that look like today's invoices**, created in sevDesk as drafts from a preview the maintainer
   confirmed - and, once the maintainer turns sending on, sent from there (decision B). _Amended 2026-12-09._
5. **A lesson is charged at most once** - guaranteed by the database, on whatever path.
6. **Prepaid credit as an account statement** per payer, instead of a project per cycle.
7. **Safe to build.** No test, no CI job and no agent session can reach a real account.
8. **The time tracker can go** after one month in parallel.
9. **The screens compute nothing.** Amounts, sums, counts, states and suggestions that knotum Site's admin shows come
   from the knotum API, which both the Mac and the iPad read. _Added 2026-12-09._
10. **Current without a click.** The lesson calendar and the state of open invoices are read by the worker on their
    own (deviations 3 and 5). _Added 2026-12-09._ _Amended 2026-12-13: the state of open invoices is read once
    a day (decision AH, M17), so without a click it may be up to a day old._

## Non-goals

- **The screens.** Lists, previews and dialogs are knotum Site's admin app (its `docs/specs/admin-app.md`). A check
  of PR titles and bodies is repository tooling: it is not part of this spec, and no slice waits for it.
  _Amended 2026-12-09: the admin app replaces the admin helper._
- **Cancelling and dunning from the knotum API.** The maintainer cancels (Storno) and reminds in sevDesk, and the
  knotum API records a Storno after reading it (`mark-cancelled`). The knotum API never calls sevDesk's cancel,
  reminder or booking endpoints (M14, M15). _Amended 2026-12-09: sending left this non-goal - decision B, superseded
  by the maintainer's deliberate change; it was "Sending, cancelling, dunning. v1 creates drafts. The maintainer
  sends, cancels (Storno) and reminds in sevDesk, and picks the mail template there. The knotum API never calls
  sevDesk's send, enshrine, cancel or booking endpoints and sets no mail text."_
- **Booking payments.** The knotum API reads paid, partly paid, the paid amount and the payment day from sevDesk
  ([Payment state](#payment-state)) and books nothing; which way a family paid is not read (decision K).
  _Amended 2026-12-09: was "Detecting payments. Paid and partly paid show as a badge after a refresh; nothing is
  booked."_
- **Billing an authority (BuT).** By hand in v1 (decision V); no e-invoice.
- **Invoices the knotum API did not create.** Invoices written before the cut-over and any the maintainer writes by
  hand in sevDesk stay in sevDesk; the knotum API imports none (M18). `POST /invoices/manual` records only a
  hand-written invoice for lessons the knotum API holds (M19). _Added 2026-12-13._
- **A tutor per lesson.** Only the maintainer teaches.
- **Special pricing:** rates per subject, holiday or course rules, packages, discounts, trial lessons, a shared
  lesson for two children. A special case is a lesson's own rate or a lesson added by hand.
- **Split payment**, and prepaid and postpaid children under one payer.
- **What families see of their credit.** The statement exists for the maintainer; a family's view comes with the
  student portal.
- **Import from or write-back to the time tracker.**
- **Writing to the calendar, but for `Abgesagt`.** Billing writes one thing to the lesson calendar: the
  `Abgesagt` category of a recorded late cancellation or no-show ([`Abgesagt` in the calendar](#abgesagt-in-the-calendar)).
  Offered slots and deleting an appointment are `calendar-week.md`'s, series `calendar-series.md`'s.
  _Amended 2026-12-09: was "and writing to the calendar", part of the line above._
- **A scheduler or a webhook of billing's own.** The import and the refresh are jobs of the existing queue that store
  their successor ([ADR 0011](../decisions/0011-integration-jobs-and-graph-notifications.md)); no route lists or
  changes the queue's jobs. _Amended 2026-12-09: was "A job queue, a background sync, webhooks (ADR 0010)", overtaken by ADR 0011._
- **Hosting the admin screens.** knotum Site hosts its admin app, public behind the maintainer's login (the roadmap's
  decision "Hosting"); its deployment is knotum Site's. Agents never work against production.
  _Amended 2026-12-09: was "In v1 they run on the maintainer's machine against the production knotum API, over a
  connection the maintainer sets up."_
- **The move of the production database** off Neon. It happens outside this arc and before the first real invoice.

## Decided defaults

Rows A to Z are decided - by the maintainer, or as fixed guardrails of the design. No implementing agent reopens
them. Rows AA to AN came with the amendment of 2026-12-09: they follow the roadmap, or are the reversible choices
it left to the spec, each with its reason; a row marked **pending approval** waits for its open question. AO came
with SF2-8 (2026-12-17).

| Topic | Decision | Rationale |
|---|---|---|
| **A - Home** | Billing lives in the knotum API: services in `app/services/billing/`, routes in `app/api/v1/billing/` (tag `billing`), models in `app/core/db/models/billing/` (schema `billing`), third-party calls in `app/integrations/`. The portal is UI and backend-for-frontend only. | Both frontends would need the same rules (sketch); ADR 0010. |
| **B - Drafts, then sending** | The knotum API creates invoice drafts. While `BILLING__SEND_INVOICES` is off - its default, the trial phase - the maintainer sends them in sevDesk as before. Once the maintainer turns it on, the knotum API sends a draft through sevDesk on the maintainer's request (`POST /invoices/{invoice_id}/send`), which finalises it; nothing sends by itself. Storno and dunning stay in sevDesk (M14, M15). The mail's text and recipient are approved (M13, 2026-12-13); the send calls are not verified (SP-SD2). | During the trial phase a draft reaches no family, and the maintainer compares every one with today's invoice; afterwards the maintainer stops opening sevDesk for each invoice. A send is a person's click, never a job: it cannot be undone. _Amended 2026-12-09: point 2 of knotum Site's admin roadmap (deviation 2 and the decision "Drafts, then sending"), the maintainer's deliberate change, supersedes "B - Drafts only: The knotum API creates invoice drafts. Sending, Storno, dunning and the mail stay in sevDesk, with the maintainer."_ |
| **C - One block per payer** | Open lessons are grouped by payer, one block each. The maintainer picks the lessons of one payer for one invoice - the whole block, or some of it - and defers the rest (decision AB). Usually that is one lesson after the weekly session, a block when there are several. Nothing is preselected by calendar month, and there is no setting for it. | Today's practice, as the roadmap's decision "Combining" states it. The preview and the create already take any selection of one payer's lessons (PD2), so a block and a pick are the same call. _Amended 2026-12-09: replaces "C - One invoice per lesson: By default every lesson gets its own invoice. Several open lessons of one payer can be combined into one invoice by selection." (roadmap deviation 1)._ |
| **D - Invoices look as today** | Positions, head text and foot text follow today's invoices ([Family-visible texts](#family-visible-texts)). From its first draft on the knotum API sets head and foot text itself; the text templates in sevDesk are no longer picked by hand. | Families see no change, and the API cannot read the templates. |
| **E - Rate** | The default rate is 30 EUR per 60 minutes, from configuration. A student can have an own rate with a valid-from date: one rate per student, not per subject. 45 and 90 minutes are priced linearly. Resolution: the lesson's own rate, else the student's rate valid on the lesson's day, else the default. | The rate belongs to the student, so siblings with different prices can share a payer; valid-from keeps old lessons at their old price. _Amended 2026-12-13 (M20): in practice a family's children share one rate; the rate stays per student, and `hours_left` takes the highest as the tie-breaker._ |
| **F - Frozen rate** | The rate is frozen on each position when the preview is built. A later rate change touches no existing charge. | What the maintainer confirmed is what is billed. |
| **G - Quarter-hour rule** | A rate in cents per hour is divisible by 4 and a lesson's minutes by 15. Every amount is then a whole cent. | No rounding code exists, so the knotum API and sevDesk agree to the cent by construction. No rate in use today breaks the rule. |
| **H - Duration** | A lesson is billed with its planned calendar duration, correctable in 15-minute steps. One position per lesson, quantity = minutes / 60, computed per position and never across a sum. | The appointment is what was agreed, and the correction covers a lesson that ran differently. Arithmetic per position keeps rule G exact; a sum of rounded parts would not be. |
| **I - Payer** | The payer is the party with a `pays_for` relation to the student, otherwise the student. A student has exactly one payer at a time. When the payer changes, the new one applies from a date and older lessons stay with the old one ([PD1](#approved-by-the-maintainer)). An authority that pays is a company party with `pays_for`. | The CRM already holds who pays (ADR 0007). |
| **J - Recipient** | The invoice goes to the payer's sevDesk contact (`ext.sevdesk_contact`). Without that link there is no draft. | sevDesk addresses an invoice to a contact, and the `ext` link is the one place a party meets its contact - nothing is looked up by name. |
| **K - One invoice layout, no payment method** | Since 2026-11-18 every invoice uses one sevDesk layout. It always prints the GiroCode and a PayPal link to `/zahlung`, which it builds itself ([Not set by the knotum API](#not-set-by-the-knotum-api)). No payment method appears on an invoice: the knotum API reads none, freezes none and sets no PayPal link. The maintainer no longer maintains the contact field "Zahlungsverfahren". Which customers may not pay by PayPal is configuration (`BILLING__PAYPAL_BLOCKED_CUSTOMER_NUMBERS`), read only by the payment-request lookup (SF-PAY). | One layout for every family; the payment page, not the invoice, asks a blocked customer to transfer. _Amended 2026-11-25: replaces "Payment method" - the contact's custom field "Zahlungsverfahren", frozen at the preview, with the PayPal link only for `PayPal`._ |
| **L - Dates and tax** | Invoice date: the day the draft is created. Delivery date: the lesson's day, or the range from the first to the last lesson - one day alone, without an end, when all fall on one Berlin day (decided 2026-12-21); a top-up's is the day of the draft (Q15). A lesson that has not ended is never billed. Payment term: 14 days for everyone. § 19 UStG: `taxRule` 11. | A normal sevDesk invoice refuses a delivery date after its invoice date. |
| **M - Cancellations** | A late cancellation or a no-show is never billable by itself. It shows as cancelled, and the maintainer makes it billable per lesson with one click; it is then the same position as any lesson. A lesson the maintainer cancelled costs nothing, and its replacement is a normal lesson. | Each case is the maintainer's own decision. |
| **N - Calendar** | Lessons come from one Microsoft 365 calendar, read through Microsoft Graph without a signed-in user. Titles follow `<Fach> mit <Vorname Nachname>`. Lessons are online (Discord or Teams), cost the same and all count. A phone appointment and the free first meeting (`Kennenlernen mit <Name>`) are never proposed as a lesson but can be added by hand. A title without ` mit ` shows as unassigned; there is no ignore list. An alias table maps calendar names to students. | The lesson calendar holds lessons and first meetings only. Names can carry typos or belong to a student not yet in the CRM. |
| **O - One charge per lesson** | One table, `billing.lesson_charge`, holds every lesson's invoice position and prepaid debit alike. A unique index allows one active charge per lesson. "Billed" is derived from it and never stored. A top-up's positions bill no lesson and are frozen in `billing.topup_position` (SFP-2a). | The database rules out a lesson charged twice, not service discipline. _Amended at the freeze (2026-11): top-up positions._ |
| **P - Corrections** | A correction voids a charge and books a new one. An issued invoice never changes: a Storno happens in sevDesk and is recorded in the knotum API with one click, which reopens its lessons. A lesson with charge history is never hard-deleted. The calendar import never changes a ticked or charged lesson; it flags the difference. | Every charge keeps its trail. |
| **Q - Outbound writes** | Pending row, commit, call, outcome. A write is never retried. An unknown outcome is a state that a reconcile resolves. A sevDesk read error never changes money. | ADR 0010. |
| **R - Number, no reference** | The invoice number is sevDesk's: its editor assigns it before preview or issue (Q1). The knotum API never sets one: title and foot text carry sevDesk's placeholders, which sevDesk fills when it renders (Q1 to Q3); the PayPal link is the layout's (decision K). The knotum API writes no reference: `customerInternalNote` stays empty, because sevDesk prints it on the invoice (S14, [M8](#for-the-maintainer)). | A number is never invented, and families see no token of the knotum API's. _Amended at the freeze (2026-11): the reference and the sequence fallback are gone. Amended 2026-11-25: the PayPal link left the knotum API's texts. Amended 2026-12-09: with sending (decision B) nobody opens the editor that assigns the number; whether sevDesk's send assigns it is Q21 (SP-SD2). Until it is answered nothing here changes, and SF6-8 waits; a change of this row is the maintainer's at SP-SD2's freeze._ |
| **S - Credit account** | One credit account per payer, for every child the payer pays for, shown as a statement. Credit is money, not hours. A prepaid lesson is charged to the account when it is ticked and never appears on a normal invoice. Ticking is never blocked: the balance may go negative, and the minus carries into the next top-up. No balance is stored. An account closes only at balance 0. | Replaces a project and a budget per cycle. |
| **T - Top-up** | A top-up is a normal invoice with positions "N x subject" at the child's rate, without a date. Credit counts once the invoice is issued (sevDesk status >= 200), with the amount sevDesk reports; payment is only a badge. The amount per family defaults to 100 EUR and is free on every top-up, small amounts included. The account's read flags when the remaining credit is one hour or less at the highest rate valid today among the account's children ([M11](#for-the-maintainer)), the admin app shows the hint, and the maintainer triggers the top-up. A prepaid family that wants single lessons for a while stays prepaid and gets a small top-up. | Today's practice. A draft is no invoice, so it is no credit. _Amended 2026-11 by M11: the hint follows the children's rate instead of a fixed 30 EUR. Amended 2026-12-09: "the helper hints" - the admin app replaces the helper._ |
| **U - No opening balance** | A prepaid family moves to the knotum API when its running cycle in the time tracker is used up: it starts at balance 0 with a new top-up. Nothing is computed from the tracker. | No figure has to be verified per family. |
| **V - Authorities** | Lessons an authority pays for (BuT) are billed by hand in v1: they show as "bill manually" and get no draft. | Rare, and an authority may ask for an e-invoice ([L2](#recorded-not-resolved)). |
| **W - What families see** | Nothing new in v1 but, once the maintainer turns sending on, the invoice mail of [Invoice mail](#invoice-mail) (approved 2026-12-13, M13). The maintainer reads a balance from the statement when a family asks. | The admin app comes first. _Amended 2026-12-09: was "Nothing new in v1" and "The admin helper comes first"._ |
| **X - Scopes** | `billing:read` and `billing:write` on `Scope`; the `admin` role holds both. `billing:payment:read` allows only the payment-request lookup (SF-PAY): an `application` grant of knotum Site's own client, not in the `admin` role and not in `VOUCHED_SCOPES`. It is in `CLIENT_ONLY_SCOPES`, so a `delegated` grant is refused and no person's token carries it. | One permission system (sketch, principle 5); the page that answers families needs an invoice's payment state, not the billing data. _Amended 2026-11-25: `billing:payment:read`._ _Amended 2026-12-15 by the maintainer in the review of SF-PAY: client-only, since no person ever asks - the page asks as knotum Site's server, as `registration.md`'s decision Y has it for `registration:submit`; was "an `application` grant of knotum Site's own client, not in the `admin` role and not in `VOUCHED_SCOPES`", which a `delegated` grant could still reach._ |
| **Y - Testing** | Every write test against sevDesk runs on a synthetic trial account, through the two trial recipes only - `just contract-sevdesk` (SF1-3a) and `just sevdesk-spike` (SF1-3b) - and an agent runs either only after the maintainer's go in the session. The real account never gets a test object. Checks of the admin screens run only against a local knotum API with `just seed-demo` data (SF2-3). `httpx` becomes a direct runtime dependency with SF1-1 (it is already installed through `fastapi[standard]`); any other new runtime dependency is asked first. | ADR 0010; a draft cannot be deleted through the documented API. |
| **Z - Cut-over** | The time tracker ends in a hard cut-over on the first day of a month, after one month in parallel and a full export. No import, no write-back. | One month side by side shows every difference while the old way still works; after it, a lesson has one system of record. The export keeps the old records. |
| **AA - Unconfirmed** | A lesson is **unconfirmed** while no person has decided its outcome: `confirmed_at` is NULL. Every person's write that sets a status other than `planned`, or sets `billable`, stamps it - `PATCH /lessons/{lesson_id}`, the cancellation route, `POST /lessons` with `status` `held`; setting `planned` clears it; the import never sets it. The stamp is the caller's, not the status's: the import sets `cancelled` through the same `update_lesson`, so only a call that says it is a person's decision stamps (SF2-4). "Not confirmed yet" is `ended=true&confirmed=false`: a past `planned` lesson, or a `cancelled` one the import created from `Abgesagt`. | `cancelled` and not billable meant two things - imported and undecided, or the maintainer's goodwill (knotum Site's ask A-B3). A stamp tells them apart without a new status, and both devices show the same list. _Added 2026-12-09._ |
| **AB - Deferral per payer** | A payer can be deferred until a day (`billing.payer_deferral`). While the Berlin day is before `until`, the payer's block shows as deferred; on that day it is ready again by itself. A deferral groups and never blocks: the preview and the create ignore it, and a new open lesson of a deferred payer joins the deferred block. "Bill now" deletes the deferral. A block without a stored payer (`payer_missing`) has no party to defer: it stays `blocked` until `resolve-payer` stores its payer, and its lessons then join that payer's block. "Until the next lesson" sends the block's `until_next_lesson`. | Deferring waits for more lessons to combine, so it belongs to the payer, not to the lessons open today. It is billing's state of a payer, like `manual_payer`: the Mac and the iPad read it, and it outlives a session - not one screen's workflow ([`AGENTS.md`](../../AGENTS.md); knotum Site's ask A-B8). A deferral keyed by student would be a second key for one thing, and a block without a payer needs its payer before any invoice. _Added 2026-12-09 (roadmap deviation 1). Amended 2026-12-10 (knotum Site's ask A-B20): the block without a payer and `until_next_lesson`._ |
| **AC - Cancellation details** | A cancelled lesson stores who cancelled (`cancellation_kind`: `family`, `maintainer`, `no_show`), when the cancellation reached the maintainer (`cancelled_at`: required for `maintainer`, optional for `family` - `null` is "time not recorded", the one-click "Absage < 24 h" of mockups A1 and A2) and through which channel (`cancellation_channel`: `whatsapp`, `phone`, `email`; optional). The kind fixes the status: `no_show` is `cancelled`, `maintainer` is `not_held` (decision M: it costs nothing), `family` is `cancelled` (late) or `not_held` (in time), as the maintainer records it. `billable` is what the maintainer sends (decision M). The goodwill reason is a closed, optional `cancellation_reason` (`emergency`, `school`, `other`; no free text, no health value), only on a `cancelled` lesson (M21, SF2-5b). | Roadmap deviation 4. Kind and time are what the roadmap names and what the 24-hour suggestion reads (M12, SF2-6); the channel is on mockup B4. A2's and A1's one click has no time input, and an invented time would be wrong data; for a family the status already says late or in time. `status` keeps its meaning, so nothing that reads it changes. _Added 2026-12-09. Amended 2026-12-12 (knotum Site's ask A-B29): the reason was "not stored (M21)"._ |
| **AD - `Abgesagt` follows a `cancelled` lesson** | When a cancellation is recorded with status `cancelled` - a late family cancellation or a no-show - billing stores a job that adds `Abgesagt` to the lesson's appointment. Nothing else in billing writes the category, and nothing removes it. Billing never deletes an appointment: one cancelled in time, or by the maintainer, stays the maintainer's to delete in Outlook, as today - except an occurrence of a series of `calendar-series.md` that its skip or pause removes (its decisions J and L). | Q9: `Abgesagt` marks a late cancellation and a no-show, and the import reads it back as `cancelled`, so the write keeps calendar and lesson in agreement. A cancellation in time frees the slot, which a category would not (knotum Site's ask A-B15). _Added 2026-12-09 (roadmap goal 1)._ |
| **AE - The import runs by itself** | A job `billing.import_calendar` imports a window of 92 Berlin days - 28 back, today, 63 ahead - and stores its successor `IMPORT_INTERVAL` (15 minutes) later; the worker's start stores it once. A failed read is recorded and reported once per outage - also when no run ever succeeded (decided 2026-12-21) - never the end of the chain. `POST /calendar/import` stays for any other range. | Roadmap deviation 5. The window is the route's own bound and covers late corrections; the interval matches the screens' "Abgeglichen". A job that stores its successor is ADR 0011's way of doing something later (`renew_subscription`). _Added 2026-12-09._ |
| **AF - Deletions show** | An appointment that vanishes after its untouched `planned` lesson has started no longer takes the lesson with it: the lesson stays, its occurrence is flagged `vanished`, and it shows as unconfirmed. An appointment that vanishes before its lesson starts takes the lesson, as before. The vanished appointment of a `not_held` lesson needs no decision: it is marked `vanished`, not `changed`. | With the import unattended, a lesson that may have taken place must not disappear unseen; a future appointment that goes is a cancellation in time or a move. _Added 2026-12-09 (roadmap deviation 5); amended 2026-12-22: a lesson is removed only at the import that first misses the appointment._ |
| **AG - Payment state is read, never booked** | A refresh stores what sevDesk reports - status, paid amount, payment day, the due date and, once SP-SD2 verified it, the dunning level - and the knotum API derives a display state from it ([Payment state](#payment-state)). Nothing is booked, and a read error changes nothing (PD7). | Roadmap deviation 3; decision Q. _Added 2026-12-09._ |
| **AH - Refresh on a schedule** | A job `billing.refresh_invoices` refreshes the invoices that can still change once a day, due at `REFRESH_AT` (09:00 Berlin), at most `REFRESH_BATCH` per run: a run that stops before it reached every due invoice stores its successor at once, one that reached them all its successor at the next `REFRESH_AT` ([Payment state](#payment-state)). It does what `POST /invoices/{invoice_id}/refresh` does and nothing more: it never reconciles, discards, marks cancelled or voids - those stay a person's actions. Once SFP-2b exists a refresh posts a top-up's credit at issue, so the job does too (M23). The maintainer approved the job (M17); ADR 0013 records it (accepted 2026-12-21). _Amended 2026-12-13: was "stores its successor `REFRESH_INTERVAL` (15 minutes) later" and "The job itself is **pending approval** of the ADR it needs (M17)"._ | Deviation 3's "always current"; PD7 and decision Q keep every voiding a person's. Credit follows sevDesk's issue status (decision T) and is idempotent through `UNIQUE (invoice_id) WHERE voided_at IS NULL`; money moved without a click is the maintainer's to allow, and the maintainer allowed it (M23). Once a day because sevDesk updates payment states mostly once a day - on 2026-12-13 it showed its last bank sync at about 08:30 and PayPal's at about 22:15 - so a run every 15 minutes would read mostly nothing new (M17); 09:00, after that bank sync, is the spec's choice. Without a click the state may be up to a day old - longer after a failed run, which the sync status shows - and the refresh route reads one invoice at once. _Added 2026-12-09._ |
| **AI - Names in billing reads** | Billing's reads for the admin carry the display names of payers and students, read through the CRM (`display_names`, SF2-4). | knotum Site's ask A-B18: an invoice or a block without its recipient's name is unusable, the CRM stays the names' source (ADR 0007), and an `ids` filter on `GET /crm/parties` would cost a second round trip on every screen. `billing:payment:read` still sees no name (SF-PAY). _Added 2026-12-09._ |
| **AJ - Sync state** | `billing.sync_state` holds per source - `calendar_import`, `invoice_refresh` - when a run last succeeded, when one last ran and, while it fails, a stable failure code, independent of class names (decided 2026-12-21). | The screens' "Abgeglichen" and "Stand" say how current billing's copy of the calendar and of sevDesk is: billing's own state, the same for every device; the queue stays closed to routes (ADR 0011). _Added 2026-12-09._ |
| **AK - A send is explicit and once** | `POST /invoices/{invoice_id}/send` sends one draft - state `created` - with ADR 0010's four steps on the invoice's send state ([Sending](#sending)), under a row lock, so two clicks send once; it is refused while `BILLING__SEND_INVOICES` is off, and the summary says whether it is on. "Create all" is one create per ready block, then one send per invoice. | A send reaches a family and cannot be undone (decision Q). _Added 2026-12-09 (roadmap deviation 2)._ |
| **AM - The PDF is no pass-through** | `GET /invoices/{invoice_id}/pdf` reads one document of one of billing's own invoices: the service builds the request from the stored `sevdesk_invoice_id`, the caller passes nothing on to sevDesk, and the answer is never stored. The new ADR of M17 records it; if Q24 shows that the PDF needs `render` (a write), the route is asked again (M24). | ADR 0010 point 1 rules out a route that passes a request through; this route takes billing's invoice id, not a sevDesk request. Reading it as within the ADR is the maintainer's call, since deviating from an ADR is asked first; the maintainer approved it (M24). _Added 2026-12-09 (knotum Site's ask A-B12)._ |
| **AN - A block's state** | A block is `ready` (route `invoice`, no blocker, no active deferral), `deferred` (route `invoice` with an active deferral, its blockers still listed) or `blocked` (route `manual` or `prepaid`, or any blocker of the closed list without an active deferral). The summary counts blocks, not lessons, and its ready numbers hold only `ready` blocks. | The numbers above the blocks and "Create all" must not count a block the create would refuse; the API owns that rule, not the screen. _Added 2026-12-09; a deferred block with a blocker is `deferred` (decided 2026-12-21)._ |
| **AL - Prices before the preview** | Lesson reads and the quote show the amount the preview would freeze, through the same `resolve_rate` and the one formula, read at the time of the request; the preview is what freezes it (decision F). A lesson with an active charge shows the rate, the source and the amount its charge froze, whatever rate came later _(decided 2026-12-21)_. | The screens show a price on every row and compute nothing; one formula keeps the row and the invoice equal to the cent. _Added 2026-12-09._ |
| **AO - Held only from shortly before the start** | A person's write - `POST /lessons`, `PATCH /lessons/{lesson_id}` - that leaves a lesson `held` while it starts more than 30 minutes after the request is `422 lesson_not_started` and stores nothing; from 30 minutes before the start on the tick works and charges as before (SFP-1b). A cancellation is never refused for its time. The API owns the rule and its clock: `GET /lessons` filters by `holdable` and the quote answers `holdable` for the sent start (SF2-8, decided 2026-12-21). | A tick says the lesson took place, and under SFP-1b it charges credit: a tick days ahead charges a family for a lesson that may still be cancelled. The window lets the maintainer tick right before a lesson. _Added 2026-12-17, approved by the maintainer in the session (from knotum/site#413's review, L3)._ |

### Proposed with SF0

The maintainer's decisions did not settle the points below; each was proposed with its reason and is decided now.

#### Approved by the maintainer

Money logic, data protection and a change to an ADR are asked first ([`AGENTS.md`](../../AGENTS.md)). The
maintainer approved every row below in the review of SF0 (2026-11); the last column records the answer.

| Topic | Proposal | Rationale | Maintainer's answer |
|---|---|---|---|
| **PD1 - Payer on the lesson** | The payer is resolved when a lesson becomes billable - it is ticked, or a late cancellation is marked billable - and stored on it (`Lesson.payer_party_id`). Becoming billable again, or changing the student or the day, resolves afresh. When the stored payer differs from what the CRM resolves now, the preview shows the warning `payer_changed` and blocks nothing; while the CRM names several payers, `payer_ambiguous` blocks instead _(decided 2026-12-21)_. The maintainer then chooses per lesson: keep - creating the draft from that preview, whose fingerprint covers the stored payer - or resolve afresh (`resolve-payer`). A billable lesson without a stored payer blocks (`payer_missing`). | Decision I wants the new payer "from a date", and `core.party_relation` carries no dates. Freezing when a lesson becomes billable keeps older lessons with the old payer; the warning makes every remaining case a visible choice. | Approved: the warning and the choice per lesson are all "from a date" needs. |
| **PD3 - A lesson's own rate** | A lesson can carry its own rate in cents per hour, 0 included, under the same rule G. | One invariant for every amount. An own _total_ would not fit a quantity in hours. | Approved; no flat price per lesson is needed. |
| **PD6 - Upstream errors** | A fourth category joins the API's error taxonomy: `UpstreamError`, mapped to 502. It is decided in [ADR 0010](../decisions/0010-outbound-integrations.md) (point 10), which amends [ADR 0006](../decisions/0006-error-envelope.md). | Endpoints stay free of `try/except`; 502 says "not your request, not our bug". | Approved, as point 10 of ADR 0010, accepted with the freeze of SP-SD. |
| **PD9 - Party references** | Billing tables reference `core.party(id)` with `ON DELETE RESTRICT`, never `core.student`, and join `EXTERNAL_LINKS`: a party with billing rows cannot be deleted. This amends decision K of [`crm-api.md`](crm-api.md), which guards a delete by `ext` links only. | Taking a student role away must not fail on a lesson, and a charge must not lose its party. | Approved, together with the retention answer of [M10](#for-the-maintainer). |
| **PD12 - Credit entries** | `billing.prepaid_entry` knows two kinds: `topup`, always from a top-up invoice the knotum API created, and `adjustment`, a manual correction with a mandatory note. A top-up invoice written by hand in sevDesk is entered as an adjustment that names it in the note. | A correction needs a trail. With no opening balance (decision U) nothing else has to be registered from outside. Refunds are v1.1. | Approved in this form: no top-up "registered by number" in v1. |
| **PD13 - Calendar data kept** | `calendar_event.title_name` is kept only while an occurrence waits for an assignment. It is never stored for all-day, phone and first-meeting occurrences and is cleared when the occurrence is assigned. Unassigned and dismissed occurrences are deleted 90 days after their start, with the next import. | A calendar title holds a name, sometimes of a person who never becomes a student. Keep what the next step needs, and no longer. | Approved with 90 days. |

#### Decided at the freeze

The maintainer made every row below a decision at the freeze of SP-SD (2026-11).

| Topic | Decision | Rationale |
|---|---|---|
| **PD2 - Preview and create** | The preview is pure and stores nothing. It returns the planned invoice and a fingerprint; creating takes the same selection and that fingerprint, rebuilds, and refuses if they differ. | "Frozen at the preview" without a second write path: the maintainer gets exactly what was shown, or a fresh preview. |
| **PD4 - Subject and part** | A lesson's subject is the label from the calendar title (`Mathe`). The label names the CRM subject with exactly that title, and the subject's link in `billing.subject_part` names the part, per sevDesk account; a label without a linked subject blocks the preview. A lesson keeps its label and gets no foreign key to `core.subject`. _Amended 2026-12-30 ([ADR 0014](../decisions/0014-subject-parts-are-data.md)): was "Configuration maps labels to sevDesk part ids (`SEVDESK__PART_IDS`)"._ The preview reads the part's name from sevDesk and freezes it in the fingerprint and on the charge (`part_name`); the draft sends it as the position's `name`, because sevDesk shows none otherwise (Q5). | Subjects change with the work, so a new one must not need a deployment; a part belongs to one account, so its link names the account. `core.subject` and its closed error catalog stay untouched. |
| **PD5 - Payers billed by hand** | A payer is marked in `billing.manual_payer`. Their lessons show as "bill manually" and never reach a draft. A payer with an open credit account cannot be marked, and a marked one gets no account ([Credit accounts](#credit-accounts); _decided 2026-12-21_). | Decision V needs a marker, and "company" is not one: companies also get normal invoices. |
| **PD7 - Refresh only reads** | A refresh updates status, number, sums and the drift flag. It never voids a charge - not on a 404 either. Voiding is an explicit action, `mark-cancelled` or `discard`, and each first reads from sevDesk that the invoice is cancelled or gone. | A read error never changes money (decision Q), and one click must not undo a charge sevDesk still holds. |
| **PD8 - Billing scopes need a password** | `billing:read` and `billing:write` do not join `VOUCHED_SCOPES`. | A token the bot vouched for should not move money ([ADR 0009](../decisions/0009-bot-owns-its-discord-workflows.md), point 6). |
| **PD10 - `dry_run` create** | In `dry_run`, creating a draft stores nothing and sends nothing. It answers `200` with a `PlannedDraft`: the planned invoice and the `saveInvoice` request it would have sent. `201` and an invoice row exist only outside `dry_run`; `invoice_state` has no value for a dry run. | No row claims a draft that does not exist. |
| **PD11 - Command-line stage** | The command-line stage is a client of the billing API with a person's token (`scripts/billing_cli.py`), not a second path into the services. | The real sevDesk token exists only in production (ADR 0010); the same routes then serve the portal. |

## Verified behavior

"Run" means the maintainer ran it on the Microsoft 365 tenant in SP-CAL (2026-11). "Recorded" means SP-SD's run on
the sevDesk trial (2026-11-11); a name like `read-back-28` is the fixture under
`tests/fixtures/sevdesk/run202611112124164167/` ([Fixture manifest](#fixture-manifest)). "Documented" means read in
the vendor's published description.

| Question | Result |
|---|---|
| How does sevDesk authenticate? | Documented: base URL `https://my.sevdesk.de/api/v1`, the raw token in the `Authorization` header, no `Bearer` (OpenAPI description at `https://api.sevdesk.de/openapi.yaml`, read 2026-11). A token belongs to one user. |
| Is there a sandbox? | Documented: none, and no webhooks. Secondary sources: a 14-day trial with API access. Trial and real account share the host. |
| Which read identifies the account? | Not documented. Run: `GET /SevClient` names the account and its company name, and its id is the `sevClient` of `SevUser` and `ContactCustomFieldSetting` (Q7). |
| What can `POST /Invoice/Factory/saveInvoice` create? | Documented: on bookkeeping system 2.0 only drafts (status 100). The positions key is `invoicePosSave`. Recorded: the invoice's own `taxRate` must be sent - a `NULL` is refused with `400` (`invoice-24`); the client sends `discount` 0 too, which the description marks required. `taxType` and `addressCountry` may be left out (`invoice-27`). |
| Can a draft be deleted? | Documented: no `DELETE` for invoices. Recorded: it works on a draft (Q11). |
| Which tax rule is § 19 UStG? | Documented: `taxRule` 11. Recorded: sevDesk prints its own § 19 line for it, not the `taxText` sent (S14). |
| Does a draft carry a number? | Recorded: a draft created through the API has none unless the request sets one (`numbers-129`); the number comes with the editor or at issue (Q1). |
| Can text templates be read? | Documented: no. `headText` and `footText` are set by the caller and may hold HTML; a dictionary endpoint lists placeholders. Recorded: placeholders resolve in texts set through the API, link targets and `header` included (Q2). |
| How is a contact's custom field read? | Documented: `ContactCustomFieldSetting` (the definition), `ContactCustomField` (the value per contact), `Contact/Factory/findContactsByCustomFieldValue`. Recorded: all three as documented (`payment-methods-14` to `-23`). Since 2026-11-25 billing reads no custom field (decision K). |
| Can an invoice be read by its number? | Verified on the real account (Q19, 2026-12-15): `GET /Invoice` with the `invoiceNumber` filter lists exactly the invoice that carries the number - one entry, an exact match, type `RE` - for an open invoice (status 200), a paid one (1000) and a cancelled original (1000), and nothing for a number no invoice carries. _Was "Not verified. SF-PAY builds `GET /Invoice` with an `invoiceNumber` filter from sevDesk's documentation; the maintainer's read-only `just sevdesk-doctor live --invoice-number` answers it on the real account before the release that carries SF-PAY (Q19)."_ |
| Where do unit and contact-person ids come from? | Recorded: `GET /Unity` lists the units and `GET /SevUser` the users, though the description lists neither (Q6). |
| Which statuses exist? | Documented: 100 draft, 200 open, 750 partly paid, 1000 paid. Recorded: all four; a cancellation is an own invoice of type `SR` (Q12, Q13). |
| How are values typed? | Recorded: sums, prices, quantities, rates and statuses arrive as strings (`"97.5"`, `"1.5"`, `"1000"`), `paidAmount` as a JSON number; no `5xx` was met (Q14). |
| What does sevDesk's UI do to a draft from the API? | Recorded: the new invoice editor rewrites it when the maintainer opens it - the account's text templates replace head and foot text, `customerInternalNote` is emptied, an empty position is added, the delivery range becomes one day, `timeToPay` becomes 14 and a number is assigned (`read-back-61`, `-62`). The old editor ("Alte Version") keeps it; when the maintainer saves there it drops `<em>` (`<i>` stays), wraps the text in `<p>` and stores it HTML-escaped, and the PDF looks the same (the read-back's log of 139163231 and 139163755; `pdf-224`). Issuing needs an address on the contact and a number. |
| What did the invoices look like before 2026-11-18? | Observed on two redacted invoices, one per payment method: number `RE-<n>`; one position per lesson (name `<Fach>-Online`, the description of [Family-visible texts](#family-visible-texts), quantity `1,00`, unit `Std`); the § 19 line; a GiroCode and the bank block on both variants; the PayPal link rendered as `…/zahlung?re=<number>&betrag=<d,dd>%20EUR`. |
| What does `/zahlung` accept? | Read in knotum Site's code (`parsePaymentRequest` in `invoice-link.ts`): `re` matches `INVOICE_PATTERN` (letters, digits, `. _ - /`, at most 32 characters); `betrag` is an unambiguous euro figure (`90,00`, `90,00 EUR`, `1.234,56`, `90.00`; a bare `1.234` is refused) within `AMOUNT_LIMITS`. knotum Site's payment page (its `payment-page.md`, P-01) ignores `betrag` once it reads the open amount through SF-PAY. |
| What does the invoice layout print since 2026-11-18? | The maintainer's statement (2026-11-25), not probed through the API: one layout for every invoice, on the account's letterpaper, with the GiroCode and the link `https://nachhilfe.leonweimann.de/zahlung?re={{data.object.invoice_number}}&betrag={{data.object.total}}`; a dunning letter carries the same link with `betrag={{data.object.reminder_remaining_amount}}`. The lookup does not serve dunnings: a dunning's number answers `404` and ends on knotum Site's "not found" page. Whether a draft created through the API gets this layout and letterpaper, the maintainer sees on the first real draft (SF6). |
| How is one mailbox opened to an app? | Documented (Microsoft Learn, "Role Based Access Control for Applications in Exchange Online"): it replaces Application Access Policies; Entra grants and Exchange grants are a union; a change takes 30 minutes to 2 hours to apply. Run: `exchange-rbac-calendar.ps1` set it up; the service principal pointer takes the object id of the enterprise application, not of the app registration (`AADServicePrincipalNotFound` otherwise). `Test-ServicePrincipalAuthorization` answers `InScope` true for the lesson mailbox and false for the other; the recorder's read of the other mailbox got `403` (G6). The app holds no application permission in Entra (the maintainer's statement). |
| How does Graph return recurring lessons? | Documented: `calendarView` expands a series into occurrences; `originalStart` holds an occurrence's planned start. Run: 70 days held 63 single instances, 48 occurrences and 14 exceptions. An occurrence moved in Outlook keeps its `id`, `iCalUId` and `seriesMasterId` and becomes an `exception` (Q16, G2). |
| What does a lesson event carry? | Run, on 125 events over 70 days: `categories` arrive (50 events had at least one); the late-cancellation category is `Abgesagt` (Q9). `isCancelled` was never true, no event was all-day, `showAs` was always `busy`. 44 Teams meetings carry `isOnlineMeeting` and `teamsForBusiness`; a "Teams" category only colours them. Durations: 15, 30, 45, 60 and 120 minutes. Titles: 122 `<subject> mit <name>`, 1 `Kennenlernen`, 2 without the pattern. |
| Is `httpx` installed? | Yes: `uv.lock` holds it through `fastapi[standard]`. |
| How does a new schema get created? | `get_schemata` in `schemata.py` returns every model package; `migrations/env.py` creates its schema. |
| What refuses the delete of a party? | `EXTERNAL_LINKS` in `app/services/crm/parties.py`: `(kind, model, still_linked)` rows that `_external_link_kinds` matches on `model.party_id`, answered as `party_in_use`. Since SF2-1 a row is an `ExternalLink` naming its column (`party_column`). |
| How does a request commit? | `DBSession` (`get_db_session` over `Database.session`) is one transaction for the whole request; it commits before the response. |
| What does an invoice read carry about payment and sending? | Recorded (SP-SD's run): every invoice object carries `paidAmount` (a JSON number: `0`, `20`, `97.5`), `payDate` (`null` for the partly paid `read-back-195`, a day for the paid `read-back-163`), `timeToPay` (the string `"14"` or `null`), `invoiceType` (`RE`, `SR`), `origin` on an `SR`, `sendDate` (a time with seconds), `sendType` (`VPDF`, `VM`) and `enshrined` once issued. There is no due-date field. **Not verified:** that the due date is `invoiceDate` plus `timeToPay` days - documented only - and what an issued invoice reads: every issued invoice of the run (`read-back-158`, `-163`, `-168`, `-195`) reads `timeToPay` `null`, and `"14"` shows only on `read-back-61` and `-66`, drafts the new editor rewrote. The knotum API's draft sends `timeToPay` 14 (decision L); whether that survives the old editor's issue or the API's send is Q31 (SP-SD2). _Added 2026-12-09._ |
| What does an invoice read carry about dunning? | Recorded: the keys `dunningLevel`, `reminderDeadline`, `reminderDebit`, `reminderTotal` (`null`) and `reminderCharge` (`0`) on every invoice object. No reminder was ever sent on the trial and no document of another type than `RE` and `SR` was read, so what these fields hold after a reminder - and whether a reminder is a document of its own - is **not verified** (Q25, SP-SD2). _Added 2026-12-09._ |
| Can the knotum API send an invoice? | **Not verified.** Neither the knotum API nor the spike ever called a sevDesk send, enshrine or "mark as sent" endpoint; Q13 recorded only what the maintainer's sending in the UI does to the status (200, `enshrined`, `sendType`). Which call sends a draft created through the API, what it requires (an address, a number, a recipient), whether it assigns the number and how its failure reads are Q20 to Q23, answered by SP-SD2 from sevDesk's published description and the trial. _Added 2026-12-09._ |
| How is an invoice's PDF read? | Recorded (SP-SD, rows S14 and S15): `POST /Invoice/{id}/render` with `forceReload`, then `GET /Invoice/{id}/getPdf` with `download` and `preventSendBy` answers with the document itself, not JSON; a draft's PDF is titled as a draft (Q2). Whether `getPdf` without the `render` write returns the current document, and that `preventSendBy` keeps an issued invoice's send data, is **not verified** (Q24). _Added 2026-12-09._ |
| Can `GET /Invoice` list invoices without a contact filter? | **Not verified.** Every recorded listing filtered by contact, by `customerInternalNote` or (documented, Q19) by number. The scheduled refresh reads invoice by invoice (`GET /Invoice/{id}`, recorded), so it needs no such listing; Q27 asks it for a later refresh that lists. _Added 2026-12-09._ |
| What does the import do with a vanished appointment today? | Read in the code (`_vanished` and `_untouched` in `app/services/billing/calendar.py`): an untouched `planned` lesson goes with its occurrence, and so does an occurrence without a lesson; a touched lesson stays and its occurrence is flagged `vanished` and `changed` once. Only an occurrence that starts inside the imported range can vanish. Nothing runs the import but `POST /calendar/import`. _Added 2026-12-09. Amended 2026-12-27: the job `billing.import_calendar` runs it too ([The import as a job](#the-import-as-a-job))._ |
| Can billing's Graph client write a category on a lesson? | Read in the code: `GraphClient.set_categories` replaces an event's whole category list with one `PATCH` after the caller read it, so a change made between the read and the write is lost unless `If-Match` is honoured (calendar-categories SP-2 asks); `_require_mailbox_row` refuses every event read and write - on the mailbox-wide path `/users/{mailbox}/events/{id}` - to the client billing uses (the named calendar, `GraphClient.connect` without a mailbox; `test_billing_s_client_reaches_no_event`). Calendar-categories decision T makes the lesson calendar the mailbox's default calendar, the one that arc subscribes to and tags. Seen in the test rounds, on the test mailbox: a `PATCH` of the categories of one occurrence of a series turns it into an exception and leaves the other occurrences alone (Q29), and the write on the calendar-scoped path is accepted (Q30); that it ran under ADR 0011 point 5's grant is a conclusion. **Not shown:** the same write on the tutoring mailbox. _Added 2026-12-09; amended 2026-12-26, was "Not verified"._ |

## What exists: reuse, change, rebuild

_Added 2026-12-09._ The code and documents the amendment of 2026-12-09 touches, as they are on `main` - SF1-4,
SF-PAY and the test-budget stack (`docs/testing.md`) are open PRs, named where a slice builds on them. Nothing is
rebuilt: the lessons, the import, the sevDesk client, the Graph client and the queue carry the new work. New things
are in the design sections below.

| Existing | Verdict | What and why |
|---|---|---|
| `Lesson` (`app/core/db/models/billing/lesson.py`), table `billing.lesson` | change | Gains `confirmed_at` (SF2-4) and the three cancellation columns with `ck_lesson_cancellation` (SF2-5); `cancellation_reason` with `ck_lesson_cancellation_reason` (SF2-5b, M21). `LessonStatus` stays: a cancellation's kind is a column, not a status, so nothing that reads `status` changes. |
| `create_lesson`, `update_lesson`, `list_lessons`, `billable_after` (`app/services/billing/lessons.py`) | change | A keyword `decided` stamps `confirmed_at`, and setting `planned` clears it whoever calls: the person routes pass it, the import's calls never do - `_propose` and `_check` in `calendar.py` call `update_lesson(..., status=LessonStatus.CANCELLED)`, so a stamp keyed on the status would confirm what the import cancels (SF2-4). A status change clears the cancellation details; new filters; `record_cancellation` joins this module, so SFP-1b's `WRITES` registry covers it. |
| `LessonResponse`, `LessonCreateRequest`, `LessonUpdateRequest` (`app/api/v1/billing/schemas.py`), `LessonListParams` (`app/api/v1/billing/params.py`) | change | Payer, end, planned time, calendar state, names, prices and cancellation on the response; `status` on create; filters `ended`, `confirmed`, `payer_id`, `billable`. `payer_id` is the stored payer, which `_resolves_payer` drops from a lesson that is not billable, so it is `null` on every `planned` lesson. The lesson routes keep their paths. |
| `import_calendar`, `assign_event`, `_take`, `_vanished`, `_check` (`app/services/billing/calendar.py`) | change | `_vanished` gains `now` and keeps a started lesson (decision AF). `_check` changes twice (SF2-7): a cancellation that appears on a `cancelled` lesson is no difference, and a touched `planned` or `held` lesson whose occurrence is cancelled is flagged until it agrees or is dismissed - today `_check` returns before comparing anything when the occurrence did not change (`differs`), so a cancellation taken back would never show. `import_calendar` keeps its signature: the job calls it as the route does. |
| `POST /calendar/import` (route `import_calendar` in `app/api/v1/billing/calendar.py`), `CalendarImportRequest`, `MAX_IMPORT_DAYS` | change | The route stays for a range of the maintainer's choice and records a successful run in `billing.sync_state` (SF4-4). A failing route run records nothing: `CalendarUnavailableError` rolls back the request's `DBSession`; the job records failures in a session of its own. |
| `graph_calendar`, `CalendarReader` (`app/services/billing/calendar.py`), `get_calendar_reader` (`app/api/v1/billing/params.py`) | reuse | The job builds the reader from `context.settings.graph`, as the route's dependency does. |
| `ImportCounts` (`app/services/billing/calendar.py`), `CalendarImportResponse` | reuse | Stored as JSONB in `billing.sync_state.counts` and returned by `GET /sync-status`: counts only, no names. |
| `LATE_CANCELLATION_CATEGORY` (`app/services/billing/calendar_rules.py`) | reuse | The category billing writes is the one the import reads. |
| `GraphClient` (`app/integrations/graph/client.py`): `get_event`, `set_categories`, `_require_mailbox_row`, `_event_segment`, `EVENT_TEMPLATE` | reuse | Untouched: they stay a mailbox row's and mailbox-wide, so `test_billing_s_client_reaches_no_event` (`test_billing_s_client_reaches_nothing_but_its_calendar` after the test-budget stack) keeps holding. |
| `GraphClient` (`app/integrations/graph/client.py`): the lesson-calendar client's event paths | change | SF2-7 adds `lesson_event_categories` and `set_lesson_event_categories` on the calendar-scoped `CALENDAR_EVENT_TEMPLATE` (`/users/{mailbox}/calendars/{calendar_id}/events/{event_id}`) under `_require_lesson_calendar` - the guard and template `calendar-week.md`'s CW-3 brings for the same client; whichever slice lands first adds them. The path names the confirmed calendar; its ids come from that calendar's `calendarView` (whether Graph refuses an id of another calendar on it is a check of SP-CAL2's run). _Amended 2026-12-26: that run is replaced by the calendar test rounds, which did not show this; the script is not extended._ |
| `DEFAULT_CALENDAR_CATEGORIES` with `Abgesagt` as `manual` (`app/core/config.py`) | reuse | No rule of the calendar arc sets it; billing's write is no rule. |
| `HANDLERS`, `store_start_jobs`, `REPORT_LABEL` (`app/workers/jobs.py`) | change | Register `billing.import_calendar`, `billing.mark_cancelled_category` and `billing.refresh_invoices`; the start stores the two recurring ones. `REPORT_LABEL` as it is: the findings `CalendarImportFailing` and `InvoiceRefreshFailing` match it. |
| `enqueue`, `enqueue_many`, `NewJob` (`app/services/jobs/queue.py`), `Handler`, `JobContext` (`app/services/jobs/handler.py`) | reuse | A running job is no dedupe conflict, so a handler stores its successor under its own key - the pattern of `renew_subscription`. Billing's handlers open their own sessions and are idempotent. |
| Billing's import boundary: the `billing-services` row of `test_each_layer_imports_nothing_of_app_but_what_its_boundary_allows` in `tests/test_architecture.py` (test-budget stack; before it, `ALLOWED` in `tests/api/test_billing_architecture.py`) | change | Gains `app.services.jobs` with the first slice that stores a job (SF4-4); the `jobs` row (before the test-budget stack, `tests/test_jobs_architecture.py`) keeps the queue free of billing. |
| The calendar categories arc: `tag_event`, `sync`, subscriptions, `calendar.mailbox` (`app/services/calendar/`) | reuse | The code is untouched, but billing writes into the calendar it watches: decision T makes the lesson calendar the mailbox's default calendar. Billing's `Abgesagt` `PATCH` comes back as a notification and a delta item; the tagging job then reads an occurrence that carries a category, and decision N leaves it alone (only a single event and a series master are written, and only without a category). Decision P's exception checks run around the tagging's own master write only. Joining the two calendar settings is `calendar-week.md`'s P2. |
| [`calendar-categories.md`](calendar-categories.md) (goal 3, the non-goals, SP-2; rows CAL-1 and CAL-2 in `docs/testing.md`) | change (SF2-7; SP-2's sentence: SP-CAL2) | SF2-7's PR adds an **Amended** line that scopes goal 3, the non-goals "Setting `Abgesagt`" and "Touching an occurrence or an exception of a series", and CAL-1/CAL-2 to the tagging (its acceptance criteria hold the text); SP-CAL2's PR adds to SP-2 that its step also answers Q29 and Q30. This amendment's PR does not edit `calendar-categories.md`. _Amended 2026-12-26: SP-CAL2's run is replaced and has no such PR; SP-2's status there says that the test rounds answer both._ |
| `scripts/graph/probe_notifications.py` (calendar-categories SP-1 to SP-3), `tests/scripts/test_probe_notifications.py` | change | SP-2 already gives one occurrence of a synthetic series `Abgesagt` and asks whether `If-Match` is honoured; SP-CAL2 adds Q29 and Q30 to that step instead of a second script that creates and deletes another series in the same mailbox: one maintainer run, one cleanup. _Amended 2026-12-26: SP-CAL2's run is replaced, and the script is not extended._ |
| `SevdeskClient` (`app/integrations/sevdesk/client.py`) | change | Gains the send call SP-SD2 chooses (SF6-8) and the PDF read (SF6-7); `get_invoice` returns the payment fields. If Q24 shows that `getPdf` needs `render` - a write, never sent in `dry_run` - SF6-7 asks again (M24). |
| `Invoice`, `Money` (`app/integrations/sevdesk/models.py`) | change | `Invoice` has no `origin`, `invoiceType`, `paidAmount`, `payDate`, `timeToPay` or `sendDate` today. SF6-2's `mark-cancelled` reads `origin` and the type, so SF6-2 adds them (the type unless SF-PAY landed first); SF-PAY adds `paidAmount` as `Money`; SF6-3 adds `time_to_pay` (the string `"14"` or `null`), `pay_date` and `send_date`; SF6-6 the dunning field after Q25. `Money` parses `paidAmount`: `Reply.json` reads floats as `Decimal`. |
| `invoice_payload`, `InvoiceDraft` (`app/integrations/sevdesk/invoices.py`), `invoice_sequence` (`client.py`) | reuse | The draft stays as it is; whether the send needs a number from the sequence is Q21. |
| The create's two-session write (`Database.session()`, SF6-1) | reuse | The send follows the same four steps on the invoice row, with SF6-1's "outcome stored only on a row still pending" and its concurrency criterion carried over to the send state (SF6-8). |
| `scripts/sevdesk_spike.py`, `Recorder` (`app/integrations/recording.py`) | change, reuse | New steps for SP-SD2 (SF1-5); the recorder and its scrubbing as they are - it already maps e-mail addresses to `example.org`. |
| `BillingSettings` (`app/core/config.py`), `.env.example` | change | Gains `send_invoices` (`BILLING__SEND_INVOICES`, SF6-8), readable as `sending_enabled` on `GET /invoices/summary` (SF6-4) so the admin app can label its buttons. |
| `Scope.BILLING_READ`, `Scope.BILLING_WRITE` (`app/core/auth/scopes.py`) | reuse | Every new route uses one of them; sending is `billing:write` (PD8 keeps both behind a password). No new scope; the maintainer turns sending on only after knotum Site's A-U4 (a second factor on the admin login) is answered (M25). |
| `EXTERNAL_LINKS` (`app/services/crm/parties.py`) | change | Gains `payer_deferral` (SF5-6). Any deferral row counts, as for every billing reference (PD9); one `DELETE` releases it. |
| `_display_name`, `_person_display_name` (`app/api/v1/crm/schemas.py`) | change | The rule moves into `app/services/crm/names.py` as a pure `display_name(party)`, which the CRM's sync `from_model` mappers keep calling, beside the async batch read `display_names(session, party_ids)` billing uses (SF2-4). |
| `list_parties`, `_filters` (`app/services/crm/parties.py`) | change | The word rule of `q` is factored out of `_filters` into `names.py`, so `party_ids_matching(session, q)` applies exactly the rule `list_parties` does (SF6-4); `list_parties` answers as before. |
| `resolve_payer` (`app/services/crm/payers.py`), `lesson_payer` (`app/services/billing/payers.py`), `Page`, `PageParams` (`app/api/v1/common/pagination.py`) | reuse | Blocks group by the stored payer; a block's `next_lesson_on` looks at its students' lessons, since a `planned` lesson stores no payer. Lists keep the page shape and `DEFAULT_PAGE_LIMIT` (50). |
| `app/services/billing/payers.py`, `ContactInfo` (`type`, `value`, `label`; `app/core/db/models/core/contact_info.py`) | change, reuse | `payers.py` gains `INVOICE_EMAIL_LABEL` (`"invoices"`) and `invoice_recipient(session, payer_party_id)`, which reads the payer's e-mail contact infos as the CRM stores them (SF6-8, M13); `registration.md`'s take-over writes the label from the same constant (its decision EE), and its RG-6 or SF6-8, whichever lands first, adds it. The label stays the CRM's free-text field: no new column. _Added 2026-12-10 (knotum Site's ask A-R12)._ |
| `app/cli/seed_demo.py` (`just seed-demo`) | change | Writes a late family cancellation, a no-show (SF2-5) and a deferral (SF5-6). |
| [ADR 0010](../decisions/0010-outbound-integrations.md), [ADR 0011](../decisions/0011-integration-jobs-and-graph-notifications.md) | reuse | Sending and `Abgesagt` follow ADR 0010 points 2-3 and ADR 0011 point 4; the Exchange grant `Abgesagt` writes under is ADR 0011 point 5's (M27), which [ADR 0012](../decisions/0012-lesson-mailbox-writes-use-the-group-grant.md) records. ADR 0011 already amends ADR 0010 point 4 for the knotum API's own integration work as jobs, written for Microsoft Graph; the maintainer approved that grant for scheduled sevDesk reads (M17), and ADR 0013 records it. The PDF route against ADR 0010 point 1 is decision AM (M24). |
| [`AGENTS.md`](../../AGENTS.md) ("Data and secrets", the `just worker-jobs` sentence) | change | It reasons that only a `calendar.*` job calls Microsoft Graph, so an agent never runs the worker against a database that holds a mailbox. From SF4-4 a `billing.*` job calls Graph whenever `GRAPH__MAILBOX` and `GRAPH__CALENDAR_NAME` are set, from SF6-5 sevDesk too; SF4-4 and SF6-5 amend the sentence. |
| [`PROJECT.md`](../PROJECT.md) (roadmap item 3, the Billing target in "Where we are", "Draft" in "Words we use") | change | Item 3 says billing "creates invoice drafts" and names "the portal's admin area"; the Billing target says "creates invoice drafts in sevDesk"; "Draft" says "Sending stays a human step in sevDesk" (knotum Site's ask A-B25; _amended 2026-12-10_). The sketch changes first (`AGENTS.md`), in this amendment's PR: drafts, then sending; payment state read on a schedule; knotum Site's hosted admin app. The Portal item, "Later" and the "What the knotum API owns" row stay as they are (the maintainer's call). |
| `docs/testing.md` (the test-budget stack, open PRs, e.g. `test/test-budget-db-billing`) | change | Rows BIL-22 to BIL-37 and BIL-41 to BIL-45 (BIL-38 to BIL-40 are `registration.md`'s); BIL-9 and BIL-20 change ([Test contract](#test-contract)). It exists only on that stack; each slice adds its rows once the stack is merged. |

## Domain model

### Words

- **Lesson**: one appointment of one student. It comes from the calendar or is added by hand.
- **Tick**: the maintainer confirms that a lesson took place. Only then can it be billed.
- **Open lesson**: billable, ended, and without an active charge.
- **Charge**: the frozen price of one lesson - on an invoice position or as a debit on a credit account.
- **Void**: a charge or entry is marked as no longer counting (`voided_at`, `void_reason`). The row stays.
- **Payer**: who receives the invoice for a student (decision I).
- **Draft**: an invoice created in sevDesk and not sent.
- **Issued**: sevDesk reports status 200 or higher for the invoice.
- **Top-up**: an invoice that adds credit to a credit account.
- **Payment request**: what knotum Site's `/zahlung` asks about one invoice number - its state, its open amount and
  whether PayPal is allowed (SF-PAY).
- **Unconfirmed**: a lesson that has ended and whose outcome no person has decided (decision AA).
- **Block**: the open lessons of one payer on one route, shown together (decision C).
- **Deferral**: a payer's block held back until a day (decision AB).
- **Sent**: the knotum API's send call for a draft succeeded (decision B); the invoice is issued from then on.
- **Display state**: what an invoice shows, derived from its state and the payment state last read
  ([Payment state](#payment-state)).

### Tables

Schema `billing`. This is the target shape; the slice that creates a table adds it to
[`DATABASE_SCHEMA.md`](../DATABASE_SCHEMA.md). Every table has `id UUID PRIMARY KEY` (application-side `uuid4`) and
the timestamps of `TimestampMixin` unless stated. Every reference to a party is
`REFERENCES core.party(id) ON DELETE RESTRICT` (PD9). Who wrote a row is stored as in `auth.auth_audit_log`, in
two columns: `principal_type` and `principal_id`.

```sql
billing.lesson_status = ('planned', 'held', 'cancelled', 'not_held')
billing.rate_source = ('default', 'student', 'lesson')
billing.invoice_state = ('pending', 'created', 'failed', 'unknown', 'issued', 'cancelled', 'discarded')
billing.invoice_kind = ('lessons', 'topup')              -- SFP-2a; 'manual' joins with SF6-9 (M19)
billing.prepaid_entry_kind = ('topup', 'adjustment')     -- SFP-1a
billing.cancellation_kind = ('family', 'maintainer', 'no_show')   -- SF2-5
billing.cancellation_channel = ('whatsapp', 'phone', 'email')     -- SF2-5
billing.cancellation_reason = ('emergency', 'school', 'other')    -- SF2-5b (M21)
billing.send_state = ('pending', 'sent', 'failed', 'unknown')     -- SF6-8

-- billing.rate  (SF2-1) - a student's own rate from a day on
student_party_id UUID NOT NULL
cents_per_hour INTEGER NOT NULL CHECK (cents_per_hour >= 0 AND cents_per_hour % 4 = 0)  -- ck_rate_quarter_hour_cents
valid_from DATE NOT NULL
note TEXT NULL
UNIQUE (student_party_id, valid_from)

-- billing.lesson  (SF2-1)
student_party_id UUID NOT NULL
subject TEXT NOT NULL                                    -- the label of the calendar title (PD4)
starts_at TIMESTAMPTZ NOT NULL
minutes INTEGER NOT NULL CHECK (minutes > 0 AND minutes % 15 = 0)  -- ck_lesson_quarter_hour_minutes
status lesson_status NOT NULL DEFAULT 'planned'
billable BOOLEAN NOT NULL DEFAULT false                  -- ck_lesson_billable_status: only when held or cancelled
rate_cents_per_hour INTEGER NULL                         -- the lesson's own rate (PD3), same CHECK as billing.rate
payer_party_id UUID NULL                                 -- SF3-1; set when the lesson becomes billable (PD1)
calendar_event_id UUID NULL UNIQUE                       -- SF4-3; NULL for a lesson added by hand
note TEXT NULL
confirmed_at TIMESTAMPTZ NULL                            -- SF2-4; a person decided the outcome (decision AA)
cancellation_kind cancellation_kind NULL                 -- SF2-5 (decision AC)
cancelled_at TIMESTAMPTZ NULL                            -- SF2-5; when the cancellation reached the maintainer
cancellation_channel cancellation_channel NULL           -- SF2-5
cancellation_reason cancellation_reason NULL             -- SF2-5b (M21); never a health value (decision AC)
UNIQUE (student_party_id, starts_at)                     -- uq_lesson_student_start: no lesson twice
-- ck_lesson_cancellation (SF2-5): a kind only on a cancelled or not_held lesson; no_show only cancelled, maintainer
-- only not_held; cancelled_at required for maintainer, optional for family, never for no_show or without a kind; no
-- channel without a kind or for no_show
-- ck_lesson_cancellation_reason (SF2-5b, M21): a reason only on a cancelled lesson with a kind

-- billing.manual_payer  (SF3-1) - payers billed by hand (PD5)
party_id UUID PRIMARY KEY
note TEXT NULL

-- billing.calendar_alias  (SF4-2) - a name as written in the calendar, mapped to a student
name_normalized TEXT NOT NULL UNIQUE
student_party_id UUID NOT NULL

-- billing.calendar_event  (SF4-3) - one occurrence as last seen in the calendar
external_id TEXT NOT NULL UNIQUE                         -- the Graph event id (Q16)
starts_at TIMESTAMPTZ NOT NULL
ends_at TIMESTAMPTZ NOT NULL
title_subject TEXT NULL                                  -- text before " mit "
title_name TEXT NULL                                     -- text after " mit ": a name, never logged; kept per PD13
cancelled BOOLEAN NOT NULL
reason TEXT NULL                                         -- why no lesson was proposed (Calendar import)
dismissed BOOLEAN NOT NULL DEFAULT false
changed BOOLEAN NOT NULL DEFAULT false                   -- differs from its ticked or charged lesson
vanished BOOLEAN NOT NULL DEFAULT false                  -- gone from the calendar while its lesson stays
last_seen_at TIMESTAMPTZ NOT NULL

-- billing.invoice  (SF5-3)
payer_party_id UUID NOT NULL
state invoice_state NOT NULL
sevdesk_contact_id TEXT NOT NULL                         -- frozen at create; reconcile and mark-cancelled read it
invoice_date DATE NOT NULL
delivery_from DATE NOT NULL                              -- a top-up's is the day of the draft (Q15)
delivery_until DATE NULL
head_text TEXT NOT NULL                                  -- exactly what was sent; '' for kind manual (SF6-9)
foot_text TEXT NOT NULL
total_cents INTEGER NOT NULL CHECK (total_cents >= 0)
sevdesk_invoice_id TEXT NULL UNIQUE                      -- uq_invoice_sevdesk_invoice_id; SF6-9 translates it
sevdesk_number TEXT NULL                                 -- final once issued
sevdesk_status INTEGER NULL
sevdesk_total_cents INTEGER NULL                         -- sumGross as last read (amended 2026-12-24, #493;
                                                         --   was sumNet)
drift BOOLEAN NOT NULL DEFAULT false                     -- kind manual: the gross sum only (SF6-9, M19);
                                                         -- an issued top-up: never (SFP-2b)
refreshed_at TIMESTAMPTZ NULL
principal_type TEXT NOT NULL                             -- who created it
principal_id TEXT NOT NULL
kind invoice_kind NOT NULL DEFAULT 'lessons'             -- SFP-2a
prepaid_account_id UUID NULL REFERENCES billing.prepaid_account(id)  -- SFP-2a; set exactly for a top-up
sevdesk_paid_cents INTEGER NULL                          -- SF6-3; paidAmount as last read
sevdesk_gross_cents INTEGER NULL                         -- SF6-3; sumGross as last read, which open_cents counts
                                                         --   from (decided 2026-12-21)
sevdesk_pay_date DATE NULL                               -- SF6-3; payDate as last read
due_on DATE NULL                                         -- SF6-3; invoiceDate + timeToPay as last read, + 14 days
                                                         --   (decision L) while timeToPay reads null (Q31)
sevdesk_sent_at TIMESTAMPTZ NULL                         -- SF6-3; sendDate as last read
dunning_level SMALLINT NULL                              -- SF6-6, once SP-SD2 verified its source (Q25)
send_state send_state NULL                               -- SF6-8; NULL until a send is asked for
send_requested_at TIMESTAMPTZ NULL                       -- SF6-8; the pending row's time
send_principal_type TEXT NULL                            -- SF6-8; who asked for the send
send_principal_id TEXT NULL
sevdesk_missing BOOLEAN NOT NULL DEFAULT false           -- SF6-5; the last read answered 404; never voids (PD7)
refresh_attempted_at TIMESTAMPTZ NULL                    -- SF6-5; the last refresh tried, whatever its outcome

-- billing.lesson_charge  (SF5-3) - the one position model of a lesson (decision O)
lesson_id UUID NOT NULL REFERENCES billing.lesson(id) ON DELETE RESTRICT
invoice_id UUID NULL REFERENCES billing.invoice(id)      -- NOT NULL until SFP-1b
prepaid_account_id UUID NULL REFERENCES billing.prepaid_account(id)  -- SFP-1b
student_party_id UUID NOT NULL                           -- the snapshot starts here
minutes INTEGER NOT NULL CHECK (minutes % 15 = 0)        -- rule G on the frozen record (decided 2026-12-21)
rate_cents_per_hour INTEGER NOT NULL CHECK (rate_cents_per_hour % 4 = 0)
rate_source rate_source NOT NULL
amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0)
description TEXT NOT NULL                                -- the position description as sent; '' for a prepaid debit
                                                         --   and on a manual invoice (SF6-9): nothing was sent
part_name TEXT NOT NULL                                  -- the position's name as sent (PD4); '' as description
principal_type TEXT NOT NULL
principal_id TEXT NOT NULL
voided_at TIMESTAMPTZ NULL
void_reason TEXT NULL
UNIQUE (lesson_id) WHERE voided_at IS NULL               -- uq_lesson_charge_active
CHECK (num_nonnulls(invoice_id, prepaid_account_id) = 1) -- ck_lesson_charge_target (SFP-1b)

-- billing.prepaid_account  (SFP-1a)
payer_party_id UUID NOT NULL
opened_on DATE NOT NULL
closed_on DATE NULL                                      -- exclusive
default_topup_cents INTEGER NOT NULL DEFAULT 10000 CHECK (default_topup_cents BETWEEN 1 AND 500000)
note TEXT NULL
UNIQUE (payer_party_id) WHERE closed_on IS NULL          -- uq_prepaid_account_payer_open
CHECK (closed_on IS NULL OR closed_on >= opened_on)      -- ck_prepaid_account_window (SFP-1c)

-- billing.prepaid_entry  (SFP-1a) - credits; lesson debits are lesson_charge rows (PD12)
prepaid_account_id UUID NOT NULL REFERENCES billing.prepaid_account(id)
kind prepaid_entry_kind NOT NULL
amount_cents INTEGER NOT NULL                            -- topup > 0, adjustment <> 0
effective_on DATE NOT NULL
invoice_id UUID NULL REFERENCES billing.invoice(id)      -- ck_prepaid_entry_source: set exactly for a topup
note TEXT NULL                                           -- ck_prepaid_entry_note: mandatory for an adjustment
principal_type TEXT NOT NULL
principal_id TEXT NOT NULL
voided_at TIMESTAMPTZ NULL
void_reason TEXT NULL
UNIQUE (invoice_id) WHERE voided_at IS NULL

-- billing.payer_deferral  (SF5-6) - a payer's block held back (decision AB)
payer_party_id UUID PRIMARY KEY
until DATE NOT NULL                                      -- the Berlin day the block is ready again
principal_type TEXT NOT NULL
principal_id TEXT NOT NULL

-- billing.sync_state  (SF4-4) - how current billing's copies are (decision AJ); no id column
source TEXT PRIMARY KEY CHECK (source IN ('calendar_import', 'invoice_refresh'))
succeeded_at TIMESTAMPTZ NULL                            -- the last run that read everything
attempted_at TIMESTAMPTZ NOT NULL                        -- the last run, whatever its outcome
failure TEXT NULL CHECK (failure IN ('calendar_unavailable', 'sevdesk_unavailable', 'sevdesk_refused'))
                                                         -- the failing run's code (SyncFailure); NULL after a success
counts JSONB NULL                                        -- the last successful run's counts only: the import's
                                                         --   ImportCounts, the refresh's RefreshCounts

-- billing.topup_position  (SFP-2a) - a top-up's positions as sent; a top-up has no lesson_charge
invoice_id UUID NOT NULL REFERENCES billing.invoice(id) ON DELETE RESTRICT
student_party_id UUID NOT NULL                           -- the child
subject TEXT NOT NULL                                    -- a label of GET /subjects, as
                                                         --   requested; the next proposal reads it (2026-12-10)
part_name TEXT NOT NULL                                  -- the position's name as sent (PD4)
minutes INTEGER NOT NULL CHECK (minutes > 0 AND minutes % 15 = 0)  -- N x 60; quarter hours for a remainder (M6)
rate_cents_per_hour INTEGER NOT NULL CHECK (rate_cents_per_hour >= 0 AND rate_cents_per_hour % 4 = 0)  -- rule G
amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0)  -- the one formula; sent as quantity minutes / 60
description TEXT NOT NULL                                -- TOPUP_POSITION_DESCRIPTION as sent

-- billing.subject_part  (SF5-7) - a CRM subject's sevDesk part in one sevDesk account (PD4, ADR 0014); no id column
sevdesk_account_id BIGINT NOT NULL CHECK (sevdesk_account_id >= 0)  -- the SevClient id; 0 is the fake's
subject_id INTEGER NOT NULL REFERENCES core.subject(id) ON DELETE CASCADE
part_id BIGINT NOT NULL CHECK (part_id > 0)
PRIMARY KEY (sevdesk_account_id, subject_id)
```

No table stores a balance, a "billed" flag or a link from a lesson to its invoice: all three are derived from
active charges and entries.

`billing.sevdesk_contact_write` - one row per write of a payer's sevDesk contact (contact, address, e-mail), ADR
0010's four steps, with the partial unique index `uq_sevdesk_contact_write_live` - is defined in
[`registration.md`](registration.md), RG-10.

Every column that references a party has its row in `EXTERNAL_LINKS`, and the delete guard reports its kind:

| Column | Kind | Slice |
|---|---|---|
| `lesson.student_party_id` | `lesson` | SF2-1 |
| `rate.student_party_id` | `rate` | SF2-1 |
| `lesson.payer_party_id` | `lesson_payer` | SF3-1 |
| `manual_payer.party_id` | `manual_payer` | SF3-1 |
| `calendar_alias.student_party_id` | `calendar_alias` | SF4-2 |
| `invoice.payer_party_id` | `invoice` | SF5-3 |
| `lesson_charge.student_party_id` | `lesson_charge` | SF5-3 |
| `prepaid_account.payer_party_id` | `prepaid_account` | SFP-1a |
| `topup_position.student_party_id` | `topup_position` | SFP-2a |
| `payer_deferral.payer_party_id` | `payer_deferral` | SF5-6 |
| `sevdesk_contact_write.party_id` | `sevdesk_contact_write` | RG-10 of [`registration.md`](registration.md) |

### A lesson's life

| Status | Means | Billable |
|---|---|---|
| `planned` | Known, not confirmed: imported from the calendar or added by hand. | no |
| `held` | Ticked: it took place. | yes; the maintainer can switch it off (goodwill) |
| `cancelled` | Cancelled late or not attended; the appointment stayed in the calendar. | no; the maintainer can switch it on (decision M) |
| `not_held` | Did not take place and costs nothing. | no |

- A lesson is **open** when it is billable, has ended and has no active charge.
- Setting `billable` on a `planned` or `not_held` lesson is refused (`lesson_not_billable`); moving a billable
  lesson to `planned` or `not_held` clears `billable`.
- A lesson is `held` only from 30 minutes before its start: a person's write that leaves a later lesson `held` is
  refused (`lesson_not_started`); a cancellation never is (decision AO). _Added 2026-12-17 (SF2-8)._
- A lesson with an active charge on an invoice cannot be edited (`lesson_charged`); the invoice is discarded or
  cancelled first. A lesson with an active prepaid charge can: the charge follows ([Credit accounts](#credit-accounts)).
- A lesson is **unconfirmed** while it has ended and `confirmed_at` is NULL (decision AA): a past `planned` lesson,
  or a `cancelled` one the import made from `Abgesagt`. A `held` or `not_held` lesson is always confirmed - only a
  person sets those - and a return to `planned` makes it unconfirmed again. _Added 2026-12-09._
- A cancellation's details live beside its status ([Cancellations](#cancellations)): setting the status through
  `PATCH /lessons/{lesson_id}` clears them, and the cancellation route sets status and details in one write.
  _Added 2026-12-09._
- There is no delete route. "Remove" in a screen is `not_held`. Only the calendar import deletes, and only a
  `planned` lesson that was never ticked or charged and whose appointment vanished before the lesson started
  (decision AF), at the import that first misses the appointment. _Amended 2026-12-09: "before the lesson started"._
- A start set by hand is a whole minute: `POST /lessons` and `PATCH /lessons/{lesson_id}` refuse a `starts_at` with
  seconds or a fraction of a second (`422`), so no lesson set by hand at `16:00:30` stands beside one at `16:00`
  (`uq_lesson_student_start`).

## Calendar import

The import reads one calendar of one mailbox (`GRAPH__MAILBOX`, `GRAPH__CALENDAR_NAME`) for a range of at most 92
Berlin days - a bound the request model of the import route checks - through `calendarView`, which expands a series
into occurrences. It asks for times in UTC and converts with `Europe/Berlin`. It requests only the fields of
fixture G1 - never a body, attendees or an organizer.

How to work in the calendar so that lessons and appointments stay together is in
[`lesson-calendar.md`](../lesson-calendar.md): working rules, not checks of the software.

What happens to an occurrence, first match wins:

| Occurrence | Result |
|---|---|
| All day | No lesson; `reason = all_day`. |
| `showAs` is `tentative` - an offered slot of [`calendar-week.md`](calendar-week.md), or one made by hand | No lesson; `reason = tentative`. Once it is `busy`, the next import proposes its lesson like any other occurrence. |
| Category "Telefon", or a location that is a phone number: stripped, an optional leading `+`, then only digits, spaces and `/ ( ) -`, with 5 to 15 digits | No lesson; `reason = phone`. |
| Title `Kennenlernen mit <Name>`: a subject that contains `kennenlern` after normalisation, such as `Erstes Kennenlernen` or `Kennenlerngespräch` | No lesson; `reason = first_meeting`. `Kennenlernen` is never read as a subject. |
| Title without ` mit ` | No lesson; `reason = no_title_pattern`. Shows as unassigned. |
| Duration not a multiple of 15 minutes, not positive, or longer than 1440 minutes; or a start or end off the whole minute - with seconds or a fraction of a second, never rounded | No lesson; `reason = duration`. Shows as unassigned. |
| Name matches no student | No lesson; `reason = unmatched`. Shows as unassigned. |
| Name matches several students | No lesson; `reason = ambiguous`. Shows as unassigned. Never a guess. |
| Carries the late-cancellation category `Abgesagt` (Q9), or `isCancelled` | A `cancelled` lesson, not billable. |
| Anything else - a Teams meeting (`isOnlineMeeting`) included | A `planned` lesson. |

- **Title.** The subject is the text before the first ` mit ` (case-insensitive), the name the text after it.
- **Match tokens are not family-visible text.** The words the import matches on - `mit`, `Kennenlern`,
  `Telefon` and the late-cancellation category - are constants of `app/services/billing/calendar_rules.py`
  (SF4-2).
- **Matching.** An alias (`billing.calendar_alias`) wins. Otherwise the name is compared with the students'
  `firstname lastname` after normalisation: NFKC, casefold, `ä ö ü ß` to `ae oe ue ss`, hyphens and underscores to
  spaces, single spaces. First an exact match; then the one student whose name tokens contain all tokens of the
  calendar name, if that name has at least two tokens. These are the rules of the legacy knotum Bot's matcher
  (`extract_student_name`, `normalize_name`, `match_name` in its `schedule.py`) - with one difference: the legacy
  code skipped Teams meetings, billing must not. An alias counts only if its party is among the current students: a
  former student's alias leaves the name `unmatched`. A name that normalises to nothing matches nobody.
- **Unassigned occurrences** are listed until the maintainer assigns them (a student and a subject, optionally
  stored as an alias) or dismisses them. The assigned lesson starts at the occurrence's start, so one whose start is
  off the whole minute cannot be assigned (`calendar_event_not_assignable`): its lesson is added by hand
  (`POST /lessons`) at the whole minute, and the occurrence dismissed. A dismissed occurrence is not proposed again.
  Nor is an occurrence that could not get its lesson - its student has a lesson at that start already: it is flagged
  `changed` and waits for the maintainer.
- **The list** (`GET /calendar/events`) shows each occurrence as last seen, with two reads beside it for the assign
  form (SF4-6; _added 2026-12-16_): `minutes`, the appointment's length as the duration row of the table above
  measures a lesson's (`lesson_minutes` in `calendar_rules.py`) - `null` for an all-day entry, whose length is none of
  a lesson, and for a length that row refuses - and `student_name`, the display name of its lesson's student
  (decision AI), `null` without a lesson. Both are derived when read, nothing is stored: the names of a page are one
  read (`display_names`), so the list costs a fixed number of statements.
- **Idempotent.** An occurrence is upserted by `external_id`; importing the same range twice changes nothing.
- **A lesson nobody touched follows the calendar** - while the title rules still give that student and subject. A
  lesson is untouched while it is `planned`, carries no note and no own rate, and has the start and length of its
  occurrence as last seen, that occurrence not cancelled (decided 2026-12-21); it follows a move, a resize or a cancellation, also after the lesson
  has started, and it goes when its occurrence vanishes before the lesson starts, whatever the title said (decision AF; _amended 2026-12-09_). An appointment moved to a start or end off the whole minute gives no lesson, so its
  lesson does not follow and the occurrence is flagged `changed`. Only an occurrence that starts inside the imported
  range can vanish. An appointment cancelled early is deleted from the calendar and so never shows.
- **A ticked or charged lesson is never changed.** If its appointment moved, shrank or vanished, the import sets
  `changed` on the event and the maintainer decides.
- **The rules are applied at every import** to an occurrence that has a lesson as well; a dismissed or flagged
  occurrence without one is not judged again. If the title of an occurrence with a lesson names another student -
  by the rules' lesson, or by its name where the rules stop before it (a phone call, an all-day entry, a tentative
  appointment, a first meeting, a `duration` answer) - or another subject, which is compared only for the rules'
  lesson and a `duration` answer, the import flags `changed` at every import until the lesson, the title or an alias
  settles it; then a dismiss clears the flag. If the rules give no lesson, a touched lesson's appointment changed, or
  the lesson cannot follow because its student has a lesson at the new start already, it flags `changed`. In no case
  does it change the lesson.
- **One import may free a start and take it** (_added 2026-12-22_): an appointment deleted and entered anew at the same
  start, a series moved onto its own starts. Vanished occurrences are handled first, and a lesson whose start is taken
  is tried again once the others are written; only what stays blocked is flagged `changed` - two lessons that swap
  their starts, too.
- **For an occurrence with a lesson, dismissing acknowledges** what was seen - and so does assigning an
  occurrence: a "no lesson" answer and a change already seen stay quiet until start, end, cancellation, subject, a
  new no-lesson reason or the presence changes again. Another student, and another subject where it is compared, is
  never acknowledged.
- **A vanished appointment of a touched lesson** is flagged once (`calendar_event.vanished`); seen again, the
  occurrence is compared as usual, and a later vanishing is flagged again.
- **Names are kept only as long as needed** (PD13): `title_name` only while an occurrence waits for an assignment.
  Every occurrence without a lesson, whether or not it held a name, is deleted 90 Berlin days after its start, with
  the next import. Its dismissal goes with it: importing that range again proposes the
  occurrence anew, and the same import deletes it again unless it gets a lesson.

### The import as a job

_Added 2026-12-09 (roadmap deviation 5, decision AE)._ The import runs in the jobs worker
(`python -m app.workers.jobs`) without a person asking.

- **Kind and handler.** `IMPORT_CALENDAR = "billing.import_calendar"` and the handler `import_calendar_job` in a new
  `app/services/billing/jobs.py`, registered in `HANDLERS`. The payload is empty and the dedupe key fixed
  (`"lesson-calendar"`): one pending import at a time.
- **The run.** The handler opens its own session, calls `import_calendar` with the reader of `graph_calendar` and
  the window of decision AE - `IMPORT_DAYS_BEFORE` (28) Berlin days back to `IMPORT_DAYS_AFTER` (63) ahead, 92 days
  with today - and commits. `import_calendar` is idempotent and takes its advisory lock, so a run beside the route,
  or a repeated job, changes nothing twice (ADR 0011 point 1).
- **The successor.** In the same transaction as its result the handler stores the next import, due
  `IMPORT_INTERVAL` (15 minutes) later. A calendar that cannot be read is no failed job: the handler records the
  failure in `billing.sync_state`, stores the successor and returns the finding `CalendarImportFailing` only when
  the previous run had not failed - one alert per outage, not one per run; a source that fails from its first run on
  alerts too, and the next success re-arms the alert (decided 2026-12-21). A database error raises as in any
  handler: the queue retries it, and the worker's next start stores the import again (`store_start_jobs`).
- **Unconfigured.** Without `GRAPH__MAILBOX` and `GRAPH__CALENDAR_NAME` the start stores no import, and a stored one
  ends without a successor. With them set, the worker calls Microsoft Graph by itself, so `AGENTS.md`'s rule for
  `just worker-jobs` names billing's jobs from SF4-4 on (an agent runs the worker only without `GRAPH__*` and
  `SEVDESK__*` tokens configured).
- **Mode.** The import only reads, so `GRAPH__MODE` changes nothing about it.
- **Sync state.** The job writes `billing.sync_state` for `calendar_import` on every run - `attempted_at`, and on
  success `succeeded_at` and the run's `ImportCounts`, on a failure its code - recording a failure in a
  session of its own after the import's transaction rolled back. `POST /calendar/import` records a successful run
  the same way; a failing route run records nothing, because `CalendarUnavailableError` rolls back the request's
  `DBSession`, and the job's next run records the outage. A lesson the import removed shows in a count
  ([Sync status](#sync-status)).

### Deletions show

_Added 2026-12-09 (roadmap deviation 5, decision AF)._ An unattended import must not remove a lesson that may have
taken place without anyone seeing it.

| The appointment vanishes, and the lesson is | Then |
|---|---|
| Untouched `planned`, not started yet | The lesson and its occurrence go, as before: a cancellation in time or a move. The run's `lessons_removed` counts it. |
| Untouched `planned`, started | The lesson stays; its occurrence is flagged `vanished` and `changed` once. The lesson is unconfirmed (decision AA), so it shows in "not confirmed yet" with its calendar state, and the maintainer ticks it, records a cancellation or sets `not_held`. |
| `not_held` | The occurrence is marked `vanished`, not `changed`: nothing is left to decide. |
| Any other touched lesson | Flagged `vanished` and `changed` once, as before. |

A flag clears only by a dismiss (decided 2026-12-21): editing, confirming or cancelling the lesson leaves it.
What the test rounds saw of vanished appointments is [below](#what-the-test-rounds-showed).

A lesson is removed only at the import that first misses the appointment. One that outlived its appointment - started,
touched or `not_held` then - is never removed, also when an edit makes it untouched again, before or after a dismiss: an
edited or acknowledged lesson is the maintainer's record. Only an appointment that came back and vanishes again is
judged anew. If nobody flagged or acknowledged the vanishing yet (a `not_held` lesson that gets another status), the
next import flags it; an acknowledgment from before the vanishing does not count. _Amended 2026-12-22 (review of SF4-5)._

A lesson's read carries its calendar state - `none` (added by hand), `in_calendar`, `changed`, `vanished` - so a
row in any screen can show it (SF2-4).

`vanish_effects` in `app/services/billing/calendar.py` answers, for pairs of a student and a start, what this table
would do if that appointment vanished now - `none` (no lesson at that start), `removes`, `marks` or `flags` - finding
a lesson by its own start or by the last-seen start of the `billing.calendar_event` it is linked to;
[`calendar-series.md`](calendar-series.md) removes an occurrence or a single appointment it created only when the
answer is not `flags` (its CS-1, billing code). _Added 2026-12-10._

### What the test rounds showed

_Added 2026-12-26._ Observations from the maintainer's test rounds of 2026-12-23 and 2026-12-24 - invented appointments
in the test mailbox, imported locally into a throwaway database - and what the code says about them. They explain the rules of
[`lesson-calendar.md`](../lesson-calendar.md) and are no requirements. "Seen" was observed in a round, "code" is read in
the code.

**Moved and deleted appointments**

- Seen: a past appointment nobody had ticked was moved by one hour, and its lesson followed: still `planned`, the same
  id, no flag. A future lesson followed the same way. The import reports both only in `lessons_updated`.
- Code: following asks for no time. `_check`, `_follow` and `_untouched` in `app/services/billing/calendar.py` compare
  nothing with now, so an untouched past lesson follows to another day as well
  (`test_the_moved_occurrence_of_g2_is_the_same_occurrence_and_its_planned_lesson_follows`). Two limits: the new start
  lies in the imported range - an appointment moved out of it counts as vanished - and is free; if the student has
  another lesson at that start, the lesson stays where it is and is flagged.
- Seen: past lessons whose appointments were deleted stayed `planned` with the calendar state `vanished`, on the list of
  flagged appointments. Five future lessons nobody had touched went with their appointments; the only trace is the count
  `lessons_removed`.

**A series changed as a whole**

- Seen: a series changed in a calendar client to a new time - "all occurrences", as far as the maintainer remembers -
  came back with a new series id and new appointment ids. Future lessons nobody had touched were removed and new ones
  created; two of the new ones already lay in the past, `planned` and without a flag. A day deleted from the old series
  was back, and a mark on one coming day and the move of another were missing in the new series. Of the old series only
  its past part was left, one moved appointment.
- Not established: what caused the new series. No single simple action explains what the calendar extracts showed.
- Seen: on three days an old and a new lesson stood side by side. A recorded cancellation stayed on the old appointment,
  while a new `planned` lesson stood on the same day without a hint.
- Code: only a student and an exact start are unique (`uq_lesson_student_start`), and the invoice preview does not warn
  about two lessons of one student on one day (`PreviewWarning` in `preview.py`).
- Not covered: a series that was ended and replaced by a new one.

**`Abgesagt` on a whole series**

- Seen: with `Abgesagt` on all occurrences of a series the import created seven lessons as `cancelled`, without a flag.
  After the category was removed, all seven stayed `cancelled`. The six whose appointment still existed were flagged
  `changed`; the seventh was flagged `vanished`, because its appointment had been deleted.
- Code, not seen in a round: a mark set on a series whose lessons are imported already cancels every lesson in the
  import window that nobody touched, past ones too, without a flag (`_check`, `_follow`). The only traces are the count
  `lessons_updated` and the lessons' missing confirmation (decision AA): once ended they are in "not confirmed yet".
- Code: a `cancelled` lesson counts as touched (`_untouched`) and no longer follows its appointment. A lesson set back
  to `planned` gets no flag if the category is gone too before the next import, at most `IMPORT_INTERVAL` (15 minutes)
  later (`_agrees`).

**Lessons corrected, assigned or added by hand**

Code:

- A coming lesson whose student or subject was corrected by hand still goes with its old series, because `_untouched`
  compares neither. The new series brings back the title's student and subject, and nothing is on the list.
- A `cancelled` or `not_held` lesson stays when its appointment goes: `_untouched` requires `planned`, and `_vanished`
  only marks the occurrence of a `not_held` one.
- An assignment stores the subject and the length the request sends (`assign_event`). Nothing compares the length with
  the appointment afterwards; with an alias a wrong subject is flagged, without one it is not while the name matches
  nobody or several.
- An alias removed before the next import leaves the lesson of the assigned appointment with its student, without a
  flag while the name still matches nobody or several. With an import in between, every lesson of the alias in the
  import window is flagged.
- A lesson added by hand is not linked to an appointment. An appointment at another start gets a lesson of its own
  beside it, without a flag; one at exactly that start gets none and is flagged instead.
- An appointment gets no lesson while its student has any lesson at that start, a `cancelled` or `not_held` one
  included. It is flagged and not proposed again, also when that lesson goes later; an assignment is refused until then
  (`lesson_already_exists`).
- An appointment keeps its one lesson when it moves. If that lesson was ticked, cancelled or set to `not_held`, the new
  day gets no lesson of its own: the appointment is flagged, and after a dismiss nothing points to it.

**Flags**

- Seen: one flag stood for two differences - the lesson at one time and its appointment at another, and `Abgesagt` gone.
  A flag stayed although lesson and calendar agreed again.
- Code: a dismiss changes nothing in the lesson (`dismiss_event`). `changed` in an import's result counts the flagged
  occurrences of the imported range as they stand, not what is new; `GET /api/v1/billing/calendar/events` lists them
  all, whatever their date, beside the unassigned ones.

**Phone appointments**

- Seen: a single appointment marked `Telefon` whose location was changed to a link kept `Telefon`. The import made no
  lesson for it, and no list and no log line points to it.
- Code: billing makes no lesson while one category of the appointment is `Telefon` or its location is a phone number
  (`propose`), and `phone` is no reason that waits for an assignment (`WAITING`). The automatic import reaches 28 days
  back and 63 ahead.

**The settings**

- Seen: with `GRAPH__MODE=dry_run` too the import moved lessons and set flags; the mode does not act on it.
- Code: a wrong calendar name or a mailbox that cannot be read removes nothing. `verify_calendar` in
  `app/integrations/graph/identity.py` wants exactly one calendar of that name, owned by the mailbox; otherwise the
  import stops and the job reports `CalendarImportFailing`.
- Code: a setting that points at another readable calendar removes, at the worker's next start, every future lesson in
  the import window that nobody touched, and flags the others there, without a limit; a `not_held` lesson's occurrence
  is only marked `vanished` while the other calendar is read, and flagged once the right one is back. The very first
  import has nothing to remove. With the right calendar back, lessons are created anew; assignments made by hand, a
  corrected student or subject on a removed `planned` lesson, and the dismissals of removed occurrences are gone. The
  flags raised meanwhile stay until each is dismissed, and a lesson that came from the other calendar and has started
  stays too, flagged.

### `Abgesagt` in the calendar

_Added 2026-12-09 (roadmap goal 1, decision AD)._ Billing's one write to the lesson calendar.

- **When.** A cancellation recorded with status `cancelled` - a late family cancellation or a no-show - stores the
  job `MARK_CANCELLED_CATEGORY = "billing.mark_cancelled_category"` (in `lessons.py`) with the lesson's id as payload
  and dedupe key, in the transaction of the cancellation. A lesson without an occurrence (added by hand) stores none.
- **The handler** (`mark_cancelled_category` in `app/services/billing/jobs.py`) reads first and finds its own effect
  (ADR 0011 point 4): it loads the lesson and stops if it is no longer `cancelled` or has no occurrence; it reads the
  event's categories through the lesson-calendar client (`lesson_event_categories`) and stops if the event is gone
  (`None`) or already carries `Abgesagt` (`LATE_CANCELLATION_CATEGORY`); otherwise it sends the categories it read
  plus `Abgesagt` once (`set_lesson_event_categories`). The `PATCH` replaces the whole list, so a category set
  between the read and the write would be lost: if calendar-categories' SP-2 shows that Graph honours `If-Match` (not run),
  the write sends the read's `@odata.etag`, and a `412` raises, so the retry reads again. A repeat reads again, so
  it never writes twice. A write with an unknown outcome raises; the retry is its reconcile.
- **Nothing is removed.** A cancellation taken back leaves the category, and the maintainer removes it in Outlook.
  Until then the import flags the lesson: one that is `planned` - also as the import made it - or `held` while its
  occurrence is cancelled (decided 2026-12-21) is not cancelled again and is flagged `changed` at every import,
  unless the maintainer dismissed it after the take-back - a dismiss acknowledges the cancelled occurrence as it
  is, until it changes again (as for any acknowledged occurrence). Once the status or the category agrees, no
  import raises the flag again; one already raised waits for a dismiss. Taking the cancellation back ends an
  acknowledgment made before it - an assignment, an earlier dismiss: `update_lesson` clears `dismissed` of the
  occurrence and stores it as cancelled, from `cancelled` and `not_held` alike, since the category may be there
  before an import has seen it (set by the job, also when its write's outcome stayed unknown, or by hand in
  `dry_run`). If the next import finds no category, the calendar agrees and nothing is flagged. The job does the
  same after its write if the cancellation was taken back meanwhile (`abgesagt_written`). _Amended 2026-12-22
  (review)._
  _Known limits:_ a category set and a cancellation taken back while an import is reading the calendar (seconds, at
  most the client's deadline) is still read as a new cancellation by the import after it, and so is one written
  with an unknown outcome when an import ran in between. The lesson is then `cancelled` and not billable, unflagged
  but unconfirmed. And a cancellation taken back and recorded again before the next import is flagged once although
  nothing differs.
- **An occurrence of a series** is written like a single event: the `PATCH` on its id makes it an exception, as a mark
  set in a calendar client on "this occurrence only" does; in Outlook, by the maintainer's report, one mark landed on
  the whole series ([Series and their exceptions](calendar-categories.md#series-and-their-exceptions)). The test rounds
  showed that the app's write makes the one occurrence an exception and leaves the others alone (Q29 and Q30,
  [Decided](#decided-formerly-open-questions)), and using ADR 0011 point 5's grant for it is M27, recorded in [ADR
  0012](../decisions/0012-lesson-mailbox-writes-use-the-group-grant.md) (accepted 2026-12-21). The ADR names two
  conditions before the write leaves. The probe run SP-CAL2 is replaced by the test rounds, which showed the write on
  the test mailbox (the maintainer, 2026-12-26), so the write no longer waits for a probe. The other condition stays:
  `GRAPH__MAILBOX` is a member of the group. The ADR keeps its text (the maintainer, 2026-12-27). The write leaves with
  `GRAPH__MODE=live` once `GRAPH__MAILBOX` and `GRAPH__CALENDAR_NAME` are set.
- **The first real mark** is looked at once in the calendar, because the write was not yet seen on the tutoring mailbox:
  `Abgesagt` stands on that one occurrence and on no other. After the next import its appointment is not newly on the
  list of flagged appointments; had the occurrence got a new id, its old one would be flagged `vanished`. A flag from
  before the mark stays until a dismiss. One message trace is run after the first real mark on an appointment with a
  guest who accepted - whichever mark that is -, because the rounds did not cover that case ([Mail to invited
  guests](calendar-categories.md#mail-to-invited-guests)). SP-CAL2's last criterion and its issue #361 track this.
  _Added 2026-12-26._
- **The order of the categories** depends on what came first (seen): a series tagged first and an occurrence cancelled
  after show `Discord` and `Abgesagt`; an occurrence cancelled first in a series tagged after shows only `Abgesagt`.
  With `Discord` and `Teams` that shows only in the look: billing reads neither. In a series tagged `Telefon` it can
  matter (code): `propose` reads `Telefon` before `Abgesagt`, so an occurrence that shows both gives no lesson, while
  one that shows only `Abgesagt` gives a `cancelled` lesson, unless its location is a phone number.
- **The categories arc sees it.** The lesson calendar is the mailbox's default calendar (calendar-categories
  decision T), so the write comes back to that arc as a notification and a delta item. Its tagging then reads an
  event that carries a category, which decision N leaves alone, and decision P's exception checks run only around
  its own master write. `calendar-categories.md` scopes its goal 3, its non-goals "Setting `Abgesagt`" and "Touching
  an occurrence or an exception of a series", and its rows CAL-1 and CAL-2 to its tagging (SF2-7).
- **`dry_run`.** With `GRAPH__MODE=dry_run` the handler logs the planned write, sends nothing and stores no
  successor: a cancellation recorded in `dry_run` never gets `Abgesagt` from the knotum API, and the maintainer sets
  it by hand until `live`, as today. Unlike `calendar-week.md`'s and `calendar-series.md`'s jobs, nothing here must
  happen later: the category only mirrors the lesson.
- **The import agrees.** A difference in the cancellation alone, toward the status of a lesson that is already
  `cancelled`, is no difference: `_check` flags nothing for it, so the write does not flag its own lesson `changed`.
  Nor is the category's absence toward a `planned` or `held` lesson whose cancellation was taken back.
  Any other difference - start, end, subject, a vanishing - is judged as before.
- **The client.** Billing's lesson-calendar client - the named calendar confirmed by `verify_calendar` for
  `GRAPH__MAILBOX` and `GRAPH__CALENDAR_NAME` - reaches an event only on the calendar-scoped path
  `/users/{mailbox}/calendars/{calendar_id}/events/{event_id}` (`CALENDAR_EVENT_TEMPLATE`, under
  `_require_lesson_calendar`, shared with `calendar-week.md`'s CW-3); billing's code calls only
  `lesson_event_categories` and `set_lesson_event_categories` of it. The path names the confirmed calendar; its ids
  come from that calendar's `calendarView`. Two checks of SP-CAL2's run were not shown by the test rounds: whether Graph
  refuses an id of another calendar of the mailbox on it - billing uses ids of its own calendar only -, and whether an
  occurrence keeps its id once the `PATCH` makes it an exception; one that is moved keeps it (Q16). Two rounds speak
  for it (seen). After the app marked one occurrence, exactly one entry of the calendar had changed in content, in its
  type and its categories, and the other occurrence of the series had only a newer modification time; with a new id one
  entry would have gone and another come. And after the app's mark on an occurrence whose flag was already up, the
  number of flagged appointments stayed the same. The mailbox-row methods (`get_event`, `set_categories`, subscriptions,
  the category list, the delta) keep `_require_mailbox_row` untouched.

## Cancellations

_Added 2026-12-09 (roadmap deviation 4, decisions AC and AD; decision M unchanged)._

- **Recording.** `PUT /lessons/{lesson_id}/cancellation` takes `kind`, `cancelled_at`, `channel`, `status` and
  `billable` and writes them in one transaction - status, flag and details agree, and the payer is stored when the
  lesson becomes billable (PD1). It is idempotent; a lesson with an active charge on an invoice is `lesson_charged`.

  | `kind` | `status` | `cancelled_at` | `channel` | `billable` |
  |---|---|---|---|---|
  | `family` | `cancelled` (late) or `not_held` (in time) | optional; `null` = not recorded | optional | as sent; only with `cancelled` |
  | `maintainer` | `not_held` | required | optional | `false` (decision M) |
  | `no_show` | `cancelled` | none | none | as sent |

  A combination off the table is a `422` of the request model. `cancelled_at` is a whole minute, like a start.
- **One click.** Mockups A1 and A2 record a late cancellation with one click ("Absage < 24 h") and no time: that is
  this route with `kind` `family`, `status` `cancelled` and no `cancelled_at`. A2's chip "Absage < 24 h" on a ready
  row reads `cancellation.kind` `family` with `status` `cancelled`. Mockup B4 records the full details.
- **Taking it back.** Setting the status through `PATCH /lessons/{lesson_id}` - a tick, `planned` - clears the
  details; a `billable` sent alone keeps them (goodwill switched later).
- **What a read shows.** `LessonResponse.cancellation`: kind, `cancelled_at`, channel, the reason (SF2-5b), `notice`
  and `suggest_billable` (SF2-6), and `minutes_before` - the
  whole minutes from `cancelled_at` to the start, negative when the cancellation came after it; `null` for a
  `no_show` and for a family cancellation recorded without a time.
- **Before saving.** `POST /lessons/{lesson_id}/cancellation/preview` takes `kind` and `cancelled_at` and answers
  `minutes_before` and the lesson's amount (decision AL, from SF5-5) - and, from SF2-6, the suggestion (M12);
  it stores nothing.
- **The 24-hour suggestion** (SF2-6, M12). The preview and the read carry `notice` (`late` when `minutes_before` is
  below 1440, `in_time` from 1440 on) and
  `suggest_billable` (`true` for a late family cancellation and for a no-show, `false` for one in time and for a
  maintainer's cancellation). For a family cancellation without a time, `minutes_before`, `notice` and the
  suggestion are `null`: the status the maintainer chose is the record; a no-show has no time and no `notice`, and
  suggests billable. A suggestion is never stored and never sets `billable`; decision M stays: a
  late cancellation or a no-show is never billable by itself, and what the maintainer sends is what is stored.
- **The calendar.** A recorded `cancelled` stores the `Abgesagt` job; every other cancellation writes nothing to the
  calendar ([`Abgesagt` in the calendar](#abgesagt-in-the-calendar)). Deleting the appointment of a cancelled
  lesson stays the maintainer's in Outlook (decision AD; a series' skip or pause is `calendar-series.md`'s):
  `calendar-week.md` deletes only the events of its own offers, and brings
  the replacement slot (goal 2); `calendar-series.md` brings the "pause the series from here" of mockup B4 (goal 3).
  Goal 2's offer may name the lesson it replaces (`replaces_lesson_id`, its spec's).
- **The reason** (SF2-5b, M21). The route and the read carry an optional `reason`:
  `emergency`, `school` or `other` - a closed list, no free text and no health value; illness goes under
  `emergency` or `other`. It is taken only with status `cancelled` - a late family cancellation or a no-show, whose
  billing is the maintainer's goodwill (decision M) - and stored as sent: a `PUT` without it clears it. A status
  set through `PATCH` clears it with the other details; a `billable` sent alone keeps it. Nothing computes with
  it, and the preview takes none. A lesson's `note` stays free
  text the maintainer writes; what must not go into it is the maintainer's call (M21). _Amended 2026-12-12
  (knotum Site's ask A-B29): was "Not stored. The goodwill reason ("krank", "Notfall", ... in mockup B4) - it can
  be health data of a minor (M21)."_

## Open lessons per payer

_Added 2026-12-09 (roadmap deviation 1, decisions C, AB, AL and AN)._

- **Lessons with prices.** A `GET /billable-lessons` item is the lesson's `LessonResponse` (status, start, minutes,
  planned minutes, cancellation, names) plus the route, the rate in cents per hour with its `rate_source`, and
  `amount_cents` - the preview's formula over `resolve_rate`, without sevDesk. `payer_id` and `payer_name` are the
  stored payer. Filters `payer_id` and `lesson_id`: repeatable, at most `MAX_PAGE_LIMIT` (100) ids - more is a
  `422` of the request model - answering the open lessons among them: with `limit` set to the number of ids, one
  call per 100 of a block's `lesson_ids` reads its rows, also a block without a payer (knotum Site's ask A-B19;
  _amended 2026-12-10_).
- **Blocks.** `GET /billable-payers` is a `Page` of blocks - one per payer and route - ordered by the payer's oldest
  open lesson: `payer_id`, `payer_name` (the payer party's display name; a heading such as "Familie ..." is the
  admin app's wording), `route`, the students (`id`, `name`), `lesson_ids`, `lesson_count`, `total_cents`,
  `next_lesson_on`, `until_next_lesson`, `deferred_until` (an active deferral, else `null`), `prepaid_account_id`
  (the open account a `prepaid` block is settled to, `null` on the other routes), `state` (decision AN: `ready`,
  `deferred` or `blocked`), and the blockers and warnings of the preview's closed lists that need no sevDesk read
  (`payer_ambiguous`, `payer_missing`, `no_sevdesk_contact`, `manual_payer`, `prepaid_payer`,
  `subject_without_part`; `payer_changed`) - so whether a sevDesk contact is linked and whether the payer is billed
  by hand are `no_sevdesk_contact` and `manual_payer`. Filter `state`. A lesson without a stored payer forms a block
  of its own under its student, with `payer_missing`. `lesson_ids` lets the admin app read a block's rows (the
  filter `lesson_id`) and preview it, also a block without a payer.
- **The next lesson.** `next_lesson_on` is the Berlin day of the next `planned` lesson that has not started, of any
  of the block's students, `null` if there is none. It does not look at the stored payer, which a `planned` lesson
  never has (`_resolves_payer`). `until_next_lesson` is the `until` A2's deferral "until the next appointment"
  sends: the next lesson's Berlin day, at the earliest tomorrow, since a `PUT` takes only a day after today. The
  block is ready again on that day; when the next lesson is today, that lesson has joined it by then. It is `null`
  without a next lesson or without a payer, and a `PUT` with it on the Berlin day it was read is never
  `deferral_not_after_today`. _Amended 2026-12-10 (knotum Site's ask A-B20)._
- **Summary.** `GET /billable-payers/summary`: `ready_count` and `ready_total_cents` over `ready` blocks only,
  `deferred_count`, `deferred_total_cents`, `blocked_count`, and `unconfirmed_count` (decision AA) - the numbers above
  the blocks. Every count counts blocks - one block is one invoice - except `unconfirmed_count`, which counts lessons.
- **Deferral.** `PUT /parties/{party_id}/deferral` with `until`, any Berlin day after today (else
  `deferral_not_after_today`) with no upper bound _(decided 2026-12-21)_, sets or moves it; `DELETE` removes it and is
  idempotent. From `until` on the deferral is inactive: the blocks ignore it, and `PUT` replaces it. The row stays until
  a `DELETE` or a `PUT`; like every billing reference to a party it keeps the party from being deleted (PD9), and the
  delete guard names it (`payer_deferral`), so one `DELETE` releases it. A block without a payer is never `deferred`
  (decision AB): the admin app defers a block by its `payer_id`, and that block has none.
- **Creating.** "Create invoice" for a block is the preview and the create with the block's lesson ids (PD2); picking
  some is the same call with fewer; the rest stays open, and the maintainer may defer the payer. "Create all" is one
  create per `ready` block.
- **Prepaid and by hand.** A prepaid lesson's block (route `prepaid`) is settled, never invoiced (SFP-1b), through
  `POST /prepaid-accounts/{account_id}/settle` with its `prepaid_account_id` (knotum Site's ask A-B21); a
  `manual` block is billed by hand (decision V; recording that invoice is SF6-9's, M19). Both are `blocked`.
- **Quote.** `POST /lessons/quote` takes `student_id`, `starts_at`, `minutes` and an optional own rate and answers the
  amount, rate, `rate_source`, the payer (`payer_id`, `payer_name`, as the CRM resolves it now) and the route the lesson
  would have; it stores nothing (knotum Site's ask A-B5). With `lesson_id` it quotes an edit: what `PATCH
  /lessons/{lesson_id}` with these values would leave the lesson at, by the write's own rules
  ([Corrections](#credit-accounts)). The own rate is then read as the `PATCH` reads it - omitted it stays, `null` clears
  it -, and a change the `PATCH` would refuse answers its error - except `lesson_already_exists` and, from SF2-8,
  `lesson_not_started`, which only the write answers: a start at which the student already has a lesson is quoted, and
  so is a `held` lesson moved ahead, with `holdable` `false`; an unchanged charged lesson answers its frozen
  price (_added 2026-12-21_). From SF2-8 it answers `holdable`: whether a lesson with the sent `starts_at` can be ticked
  at the request's time (decision AO). The amount shown in mockup A4 and in A2's "edit lesson" popover is this answer
  and is never sent back: an own rate (PD3) is the only override, set as a rate, never as an amount - PD3 rejected an
  own total per lesson.
- **Subjects.** `GET /subjects` lists the subject labels that have a sevDesk part, so a lesson added by hand never
  meets `subject_without_part`: the titles of the linked subjects
  ([Subjects and their parts](#subjects-and-their-parts)). It calls no sevDesk.

## Subjects and their parts

_Added 2026-12-30 (PD4, [ADR 0014](../decisions/0014-subject-parts-are-data.md), SF5-7)._

The CRM holds the subjects, billing the link from a subject to its part, sevDesk the part and its name.

- **From a label to a part.** `linked_parts(session, account_id)` in `app/services/billing/subject_parts.py` is the one
  place a label gets its part: it answers each linked subject's title with its part, for one sevDesk account. A
  lesson's or a top-up position's label takes the part of the title it equals exactly, case included, as the setting
  compared it. Titles are unique ignoring case (`uq_subject_title_lower`), so one label never has two parts. Any other
  label is `subject_without_part`: nothing trims, guesses or falls back.
- **Aliases** are RG-20's ([`registration.md`](registration.md#subject-aliases)). Billing reads titles only until RG-20
  is built; whether a label may then match by alias is decided with that slice, and `linked_parts` is where it lands.
- **The account.** `sevdesk_account_id(settings)` in `sevdesk.py` answers `SEVDESK__EXPECTED_ACCOUNT_ID`, or
  `FAKE_ACCOUNT_ID` (0, which no real account has) in `SEVDESK__MODE=fake`. Without an expected account no subject is
  linked. A write stores the account the identity check just confirmed, not the setting.
- **When it is read.** The preview, the create and the payer blocks read the links in their own transaction. The create
  repeats its preview, whose fingerprint covers the part's id and name, so a link changed after the preview is
  `preview_outdated`.
- **`GET /subject-parts`** pages every CRM subject by title, each with its `part_id` or `null`: the unlinked ones are
  listed, not left out. It calls no sevDesk, so it carries no part name.
- **`GET /sevdesk-parts`** pages the account's parts - id and name, by name - read from sevDesk at the request.
- **`PUT /subject-parts/{subject_id}`** takes `part_id` and `expected_part_id`, the part the caller saw linked (`null`
  for none). It reads the account's parts first: a part sevDesk does not list is `sevdesk_part_unknown`. A link that is
  not the expected one by then is `subject_part_changed`; storing the part that is linked already changes nothing and is
  no conflict, so a retry is harmless. It works in `dry_run`: it writes nothing to sevDesk.
- **`DELETE /subject-parts/{subject_id}`** removes the link in the configured account, idempotently. It can only stop a
  subject from being billed, so it takes no expectation. Without an expected account it is `sevdesk_refused`.
- **What a change of the CRM does.** Billing follows the title. A renamed subject no longer matches the lessons with the
  old label: they are blocked until their subject is corrected. A deleted subject loses its links. Neither touches a
  charge or an invoice.

**The transition** is the maintainer's, once, after the release that carries SF5-7 is deployed:

1. Keep `SEVDESK__PART_IDS` set. The new release ignores it, and the previous one needs it if it has to come back.
2. Write the setting's value, `{"<label>": <part id>, ...}`, into a file outside every repository.
3. `just billing-link-subjects <file>` checks it and changes nothing: every label must be a CRM subject's exact title,
   every part must be listed by the confirmed account, and no subject may be linked to another part. One problem
   refuses the whole file. A label without a subject is first added to the CRM.
4. `just billing-link-subjects <file> --apply` stores the links in one transaction. A second run changes nothing.
5. Remove the setting once the invoices of the new release look right.

Until step 4 every preview is blocked by `subject_without_part`. The command prints counts, reasons and the file's
labels, never a part's name or an account id, and it refuses to run in an agent session.

## Pricing, charges and invoices

- **Amount.** `amount_cents = minutes // 15 * (rate_cents_per_hour // 4)`. Rule G makes both divisions exact; there
  is no other formula and no rounding.
- **Rate.** `resolve_rate`: the lesson's own rate, else the student's `billing.rate` with the latest `valid_from`
  on or before the lesson's Berlin day, else `BILLING__DEFAULT_RATE_CENTS_PER_HOUR`. The result carries its
  `rate_source` so a preview can show where a price comes from.
- **On the wire.** A draft carries amounts as `int` cents; the client sends quantity and price as exact decimal
  strings built from integers - the quantity without trailing zeros (`0.25`, `1.5`), the price with two decimals
  (`30.00`) - never a `float`.
- **Payer.** `resolve_payer`: exactly one incoming `pays_for` - that party; none - the student; several - ambiguous,
  which blocks.
- **Route.** `route_lesson(payer_id, day, marks)` in `payers.py` answers the path of a lesson without an active
  charge: `invoice`, `manual` (PD5) or, from SFP-1a, `prepaid`; the caller passes the lesson's Berlin day and reads
  the marks (`route_marks`). A charged lesson's charge says where it was billed. The same pure function serves the
  tick, the preview, the reads and the blocks, so no lesson falls between two rules.
- **Preview.** `POST /invoices/preview` takes lesson ids of one payer and returns the planned invoice: positions,
  texts, dates, the total, a fingerprint, every blocker at once, and warnings. Blockers are
  a closed list:

  | Code | Means |
  |---|---|
  | `lesson_not_open` | The lesson is not billable or already has an active charge. |
  | `lesson_not_ended` | The lesson ends after now. |
  | `payer_ambiguous` | The student has more than one payer in the CRM now, also when the lesson has a stored payer. |
  | `payer_missing` | The lesson is billable and has no stored payer (PD1). |
  | `no_sevdesk_contact` | The payer has no `ext.sevdesk_contact`. |
  | `manual_payer` | The payer is billed by hand. |
  | `prepaid_payer` | The lesson belongs to a credit account (SFP-1a). |
  | `subject_without_part` | No sevDesk part is configured for the lesson's subject. |

  A warning blocks nothing. The closed list has one code, `payer_changed`: the payer stored on a lesson is not the
  one the CRM resolves now (PD1). _Amended 2026-11-25: the blocker `payment_method_missing` is gone (decision K)._
  While the CRM names several payers, `payer_ambiguous` stands alone: it blocks until the CRM names one payer again
  _(decided 2026-12-21)_; `payer_changed` is not given beside it.
  From SF6-8 (M13) it gains `no_invoice_recipient` while `BILLING__SEND_INVOICES` is on: the payer has no recipient
  for the invoice mail ([Sending](#sending)), so a send would be refused - the draft can still be created, and
  "create and send" knows before the create. While sending is off the maintainer sends in sevDesk, so the warning is
  never given. _Added 2026-12-10 (knotum Site's ask A-R12); amended the same day: only while sending is on._

- **Create.** `POST /invoices` repeats the preview and compares the fingerprint (PD2). Then, in order: the invoice
  row in state `pending` and one charge per lesson are inserted and committed; `saveInvoice` is called once; the
  outcome is stored in a second transaction ([Invoice states](#invoice-states)). The request-wide `DBSession` is one
  transaction, so this route does not use it for its writes: the create service takes the `Database` and opens two
  short sessions with `Database.session()`, one before the call and one after.
- **Read-back.** After a successful create the invoice and its positions are read back, and the sum of sevDesk's
  positions is compared with `total_cents` to the cent, their number with the number submitted. A difference sets
  `drift`; nothing is corrected silently. Fewer positions are drift also when the sums match, since a position of 0
  cents (PD3) can be lost without a trace in them _(decided 2026-12-21)_; more are drift too, as a refresh has it.
  `getPositions` answers without `total` (Q18): a read-back that `invoice_positions` refuses, or positions whose
  sum differs from the invoice's `sumGross`, sets `drift` as well. The positions' sums and the sum stored are
  sevDesk's gross ones _(decided 2026-12-22, #493; was net)_. The invoice's `sumNet` must equal `total_cents` too, and
  a missing one is a difference: the knotum API sends no VAT, so a net sum that differs alone shows a tax changed in
  sevDesk that kept the gross sum _(decided 2026-12-25, #493)_.
- **The sevDesk request** follows today's invoices: `invoiceType` `RE`, `status` 100, `currency` `EUR`, the
  contact from `ext.sevdesk_contact`, the contact person and the hour unit from configuration, `taxRule` 11 with
  the § 19 text, the invoice's `taxRate` and `discount` 0, `timeToPay` 14, `invoiceDate`, `deliveryDate` and
  `deliveryDateUntil`, `header`, `headText` and `footText`, and per position the subject's `part`, its `name`, the
  quantity, the price and the description in the field `text`. No `customerInternalNote` (decision R). Fixture S11
  (`invoice-27`) shows the fields.
- **Position name.** sevDesk shows no name on a position sent with `part` and without `name` (Q5). The preview reads
  the part's name from sevDesk (`Mathe-Online`), freezes it, and the draft sends it as the position's `name`.
- **No payment method, no payment link.** The invoice layout prints the GiroCode and the `/zahlung` link itself
  (decision K, [Not set by the knotum API](#not-set-by-the-knotum-api)); the draft sends neither, and the knotum API reads no
  payment method for it. _Amended 2026-11-25: replaces the payment method of `payment_methods.py` and
  `PAYMENT_LINK`._

### sevDesk in `dry_run` and without a token

- **`dry_run` decides writes only.** A write is never sent and returns its planned request; a read is sent. The
  doctor and a real preview need reads, so they work in `dry_run` with a token.
- **`SEVDESK__ACCOUNT` and `SEVDESK__MODE` are two questions.** `ACCOUNT` (`trial` or `live`) says which account
  the token must belong to and is what the identity check enforces. `MODE` (`dry_run` or `live`) says whether
  writes leave. Production runs `ACCOUNT=live`, first with `MODE=dry_run`; the trial recipes run `ACCOUNT=trial`
  with `MODE=live`. `ACCOUNT` defaults to `trial`, so a real token without it fails closed.
- **The fake is an explicit mode.** `SEVDESK__MODE=fake` gives the billing services a fake sevDesk client instead
  of the real one. SF1 builds `IntegrationMode` with `dry_run` and `live`; `fake` is SF5-4's addition, with the
  one place the client is injected. The mode is refused together with `SEVDESK__ACCOUNT=live`. The process that runs
  the API sets it: the checks of the admin screens and the test of the command-line stage. `just seed-demo` runs in a
  process of its own and does not set it; it links its payers to the fake's contacts and, from SF5-7, its subjects
  to the fake's parts in the fake's account.
- **A missing token selects nothing.** Without a token and without `fake`, every sevDesk call is
  `sevdesk_refused`. A production that lost its token refuses; it never stores an invoice with a fake id.

### Invoice states

| State | Means | Leaves by |
|---|---|---|
| `pending` | Row and charges are committed; the call has no stored outcome. Seen only if the process died in between. | Reconcile, like `unknown`. |
| `created` | The draft exists in sevDesk; `sevdesk_invoice_id` is stored. | Refresh sees status >= 200: `issued` - also after the knotum API's send ([Sending](#sending)). `discard`: `discarded`. _Amended 2026-12-09: the send._ |
| `failed` | sevDesk provably rejected the request, or the knotum API refused to send it: nothing exists. The charges are voided, the lessons are open again. | Final. |
| `unknown` | The outcome is not proven: the draft may exist. The charges stay active, so the lessons cannot be billed again. | Reconcile finds its draft: `created`. Proves there is none: `failed`. Anything else: stays. |
| `issued` | Sent in sevDesk. The number is final; charges and snapshot never change again. | `mark-cancelled`: `cancelled`. |
| `cancelled` | The maintainer cancelled the invoice in sevDesk, and the knotum API read that from sevDesk. The charges are voided. | Final. |
| `discarded` | A draft the maintainer deleted in sevDesk, and the knotum API read that it is gone. The charges are voided. | Final. |

- **`failed` needs proof.** Only a `4xx` proves that nothing was created: sevDesk refused a missing column with
  `400` and a validation error with `422`, and no `5xx` was met (Q14). The client raises
  `IntegrationRejectedError` for it. A refusal before the request left (`IntegrationRefusedError`) is `failed` too.
  Every other answer - any `5xx`, a lost connection, a `2xx` that cannot be read (`OutcomeUnknownError`) - is
  `unknown`.
- **Reconcile** has no reference to look for (decision R). It reads the invoices of the contact frozen on the
  invoice (`sevdesk_contact_id`, never the payer's current link) whole - every status and type, `total` equal to the
  count (Q10, `deleted-read-187`) - and keeps as candidates those of type `RE` that no invoice row of the knotum API
  names and that sevDesk created no earlier than five minutes before the pending row. A candidate matches when its
  `sumGross` and its `sumNet` both equal the snapshot's sum _(the net sum too: decided 2026-12-25, #493)_ and its
  positions equal the charges - for a top-up its `topup_position` rows - in quantity, price and description (`text`,
  which carries the lesson's day and time). Exactly one candidate matches: `created`, with its id. No candidate at all:
  `failed`. Anything else - several matches, candidates that differ - leaves the invoice `unknown`, and from SF6-4 on
  reconcile's answer lists the candidates (sevDesk id, number, sum, created), which the admin app shows. _Amended
  2026-12-09: was "the helper shows the candidates"._ A listing that is not complete or cannot be read changes
  nothing. A `pending` row younger than the create's sevDesk calls - the preview's parts read, `saveInvoice` and
  the read-back's two reads, each at the transport's timeout (`DEFAULT_TIMEOUT_SECONDS`) - plus one minute
  (`RECONCILE_GRACE`) is refused (`invoice_reconcile_too_early`): its call may still be running. An `unknown` row is refused for 15
  minutes (`UNKNOWN_RECONCILE_GRACE`): sevDesk may still be saving the draft whose create gave up, and a wrong
  `failed` would bill its lessons twice. Both count on the database clock from the row's insert (decided 2026-12-21;
  was "a `pending` row younger than the transport's write timeout plus one minute"). The call's
  own outcome is stored only on a row that is still `pending`.
- **Refresh** reads status, number, positions and sums. It sets `drift` when the positions, `sumGross` or `sumNet`
  differ from the snapshot - either sum is the difference `sum` _(the net sum too: decided 2026-12-25, #493)_ -, and
  it changes no charge (PD7). An invoice of kind `manual` (SF6-9, M19) is the
  exception: sevDesk holds the maintainer's aggregated position while billing holds one charge per lesson, so its
  refresh reads no positions and sets `drift` only when sevDesk's `sumGross` (amended 2026-12-24, #493; was
  `sumNet`; gross alone: decided 2026-12-25) differs from `total_cents` to the cent. _Added 2026-12-10 (knotum Site's ask A-B26)._ From SFP-2b an issued top-up is the
  other exception: what counts is its credit, not its positions, so its refresh sets `drift` to false, a draft's mark
  included, and
  `sevdesk_amount_differs` - its active credit against the sum read ([Credit accounts](#credit-accounts)), which
  `accept-sevdesk-amount` clears - takes the place of `drift`; `sevdesk_missing` and `needs_check` count as for any
  invoice. A top-up draft keeps `drift` as any draft. _Added 2026-12-10 (knotum Site's ask A-B28)._
- **`discard` and `mark-cancelled` read first.** After the identity check, `discard` reads the draft and proceeds
  only if sevDesk answers `404` (Q17). `mark-cancelled` reads the frozen contact's invoices whole and proceeds only
  if one of type `SR` names the invoice as its `origin` and its `sumGross` is exactly the original's `sumGross`, as
  sevDesk lists it, negated (amended 2026-12-24, #493; both were `sumNet`; gross alone: decided 2026-12-25); the
  original's own status stays 1000 and proves nothing (Q12). A partial cancellation is the maintainer's by hand.
  Anything else is `invoice_state`; a read that fails changes nothing.
- **Drift on a draft** means the maintainer edited it in sevDesk. The way out is to make sevDesk match again, or to
  delete the draft there, discard it here and create a new one. Drift compares positions (quantity, price,
  description) and sums, never `header`, `headText` or `footText`: sevDesk's editor stores a text it saved in
  another form that looks the same (Verified behavior).
- **An invoice written by hand** (kind `manual`, SF6-9, M19) enters as `issued`: no draft, no
  `pending` row and no sevDesk write, so reconcile, `discard` and a send never apply (`invoice_state`). Its record
  refuses a sum that differs from its lessons' charges, so a later `drift` means sevDesk's sum changed after the
  record; the way out is the one for any issued invoice - a Storno in sevDesk and `mark-cancelled`, which reopens the
  lessons. _Added 2026-12-10 (knotum Site's ask A-B26)._

### Payment state

_Added 2026-12-09 (roadmap deviation 3, decisions AG and AH)._

- **What a refresh stores.** Besides status, number, positions and sums, a refresh - `POST /invoices/{invoice_id}/refresh`
  or the job - stores `paidAmount` (`sevdesk_paid_cents`, through `Money`), `payDate` (`sevdesk_pay_date`), the due
  date and `sendDate` (`sevdesk_sent_at`) - all keys of SP-SD's fixtures. `due_on` is sevDesk's `invoiceDate` plus
  `timeToPay` days, and plus 14 days (decision L) while `timeToPay` reads `null` - which every issued invoice of
  SP-SD's run does (`read-back-158`); Q31 checks what an invoice the knotum API created reads after issue and after
  its send. The dunning level joins once SP-SD2 shows where it is read (Q25, SF6-6). A read that fails or does not
  parse stores nothing (PD7).
- **Display state**, derived on every read, never stored:

  | `display_state` | When |
  |---|---|
  | `pending`, `unknown`, `failed` | The invoice's state. |
  | `draft` | State `created`. |
  | `cancelled`, `discarded` | The invoice's state. |
  | `paid` | `issued`; status 1000 with `paidAmount` above 0. |
  | `overdue` | `issued`; status 200 or 750, `due_on` before the Berlin day, an open amount above 0. |
  | `partly_paid` | `issued`; status 750, not overdue, `paidAmount` at most `sumGross`. |
  | `open` | `issued`; status 200, not overdue, `paidAmount` at most `sumGross`. |
  | `needs_check` | `issued` and anything else - status 200 or 750 with `paidAmount` above `sumGross` (overpaid; decided 2026-12-21), status 1000 with nothing paid (a Storno not yet recorded, Q12), a status the table does not name. |

  `drift` and `sevdesk_missing` stay flags of their own. Overdue wins over partly paid; the paid part is shown
  either way. The table is one SQL expression (`display_state_expression` in
  `app/services/billing/payment_state.py`, a SQLAlchemy `case` with the Berlin day as a bound parameter), and the
  item, the `view` filter and the per-view counts all select it, so a list, its filter and its counts cannot drift
  apart.
- **Amounts.** `open_cents` is `sumGross` minus `paidAmount` for `open`, `overdue` and `partly_paid`, 0 for `paid`,
  and `null` otherwise; `paid_cents` is `sevdesk_paid_cents`. Both are cents through `Money` (money rule 1), the
  formula SF-PAY uses.
- **Scheduled.** The job `REFRESH_INVOICES = "billing.refresh_invoices"` (`refresh_invoices_job` in
  `app/services/billing/jobs.py`) is due once a day at `REFRESH_AT` - 09:00 Berlin, after sevDesk's morning bank
  sync; a constant, so tuning it later is a code change - and refreshes up to `REFRESH_BATCH` (50) of the due
  invoices per run: every invoice in state `created`, and every `issued` one whose display state is not `paid`, that
  no refresh attempted since the last `REFRESH_AT` before the run - ordered by `refresh_attempted_at`, never tried
  first, so an invoice that keeps failing never starves the others. Without a click the state may be up to a day
  old - longer after a failed run, which the sync status's `failure` and the finding `InvoiceRefreshFailing` show; a
  PayPal payment sevDesk syncs in the evening shows after the next morning's run; the sync status's `succeeded_at`
  says how old it is, and `POST /invoices/{invoice_id}/refresh` reads one invoice at once. Each invoice is read
  (`GET /Invoice/{id}` and its positions - a `manual` one without them, SF6-9) and committed on its own:
  - a read that succeeds stores what it read and sets `refreshed_at`;
  - a `404` sets `sevdesk_missing` - nothing is voided (PD7); the invoice shows in the `attention` view, where the
    maintainer discards a draft the maintainer deleted in sevDesk (`discard` reads first); the next successful read
    clears the flag;
  - any other failure of one invoice stores nothing for it and is counted;
  - `refresh_attempted_at` moves on every attempt, whatever its outcome.

  A run stops taking new invoices before `HANDLER_TIMEOUT` (`app/services/jobs/handler.py`) and commits what it read. It stores
  its successor in its last transaction: at once when it stopped before it reached every due invoice - at
  `REFRESH_BATCH` or before the timeout - else at the next `REFRESH_AT`; a run whose identity check fails reads
  nothing and stores its successor at the next `REFRESH_AT` as well. It writes `billing.sync_state` for
  `invoice_refresh`: the run fails - `failure`, and the finding `InvoiceRefreshFailing` once per outage - only when the
  identity check fails, or when the run tried at least one invoice and every read failed - with the code
  `sevdesk_refused` when the configuration or the account could not be confirmed, else `sevdesk_unavailable`; the alert
  follows the import's rule, the very first run included (decided 2026-12-21); its counts
  (`RefreshCounts`: refreshed, missing, failed) are stored with a success. The worker's start stores the job due at
  the next `REFRESH_AT` - a pending one keeps an earlier time (`enqueue` in `app/services/jobs/queue.py`), so a
  restart runs no read early; without a sevDesk token or with `SEVDESK__MODE=fake` it stores none. It never
  reconciles, discards or marks cancelled: those can void a charge and stay a person's action (PD7); an invoice that
  needs one shows as `pending`, `unknown`, `needs_check`, `sevdesk_missing` or with `drift`. Once SFP-2b exists, the
  refresh it runs posts a top-up's credit at issue, as any refresh does (M23). _Amended 2026-12-13 (M17): was a
  successor `REFRESH_INTERVAL` (15 minutes) after each run, the rest waiting for the next run, and the worker's start
  storing the job once._
- **The ADR (M17).** ADR 0011 already amends ADR 0010 point 4: the knotum API may do its own integration work in the
  background, as jobs. ADR 0011 was written for Microsoft Graph, and its sevDesk sentence ("sevDesk stays as ADR 0010
  decided") closes its bullet on write retries. The maintainer approved that its grant reaches a scheduled read of
  sevDesk (M17, 2026-12-13); [ADR 0013](../decisions/0013-scheduled-sevdesk-reads.md), accepted on 2026-12-21,
  records it for sevDesk reads only.
- **Not read.** How a family paid - PayPal or transfer - is not read (decision K); a payment line says "paid" and
  its day.

### The invoice list

_Added 2026-12-09 (roadmap deviation 3; knotum Site's asks A-B11 and A-B12)._

- **`GET /invoices`** - a `Page` (50 by default), newest first (`invoice_date`, then `created_at`, then `id`).
  Sorting by urgency is declined: the `overdue` and `attention` views hold what is urgent, and one order keeps paging
  stable. Filters: `view` - `all` (default), `draft`, `open` (`open`, `partly_paid`, `overdue`), `overdue`, `paid`,
  `cancelled` (`cancelled`, `discarded`), `attention` - what waits for a person: the display states `pending`,
  `unknown` and `needs_check`, and an invoice in state `created` or `issued` with `drift` or `sevdesk_missing`, or
  a draft whose `send_state` is `pending`, `unknown` or `failed` (from SF6-8). From SFP-2b an issued top-up
  counts through `sevdesk_amount_differs` instead of `drift` - its refresh sets no `drift`
  ([Invoice states](#invoice-states)) - and through `needs_check` and `sevdesk_missing` as any invoice, so once
  `accept-sevdesk-amount` rebooked the sum read, its positions keep nothing waiting for a person (_amended
  2026-12-10, knotum Site's ask A-B28_). A final invoice - `failed`,
  `cancelled`, `discarded` - needs nothing more and shows only under `all`, whatever its flags (knotum Site's ask
  A-B24; _amended 2026-12-10: `attention` held `failed` and every `drift` or `sevdesk_missing`_); `q` - words that
  match the sevDesk number, or the payer's name by the CRM's search rule; `payer_id`; `kind`. An item: id,
  `sevdesk_number`, `sevdesk_invoice_id` (for the link into sevDesk),
  `invoice_date`, `kind`, `payer_id`, `payer_name`, `prepaid_account_id` (a top-up's account: its use is the
  statement's section, SFP-1c), `lesson_count` (the invoice's charges, voided ones included - a cancelled invoice
  still counts its lessons; 0 for a top-up), `topup_minutes` (a top-up's positions summed, `null` otherwise; credit left
  in hours is the account's `hours_left`, SFP-2c), `hours_total` (from SFP-2c, beside `topup_minutes`),
  `total_cents`, `paid_cents`, `open_cents`, `due_on`, `state`, `display_state`, `drift`, `sevdesk_missing` (from
  SF6-5), `send_state` (from SF6-8), `dunning_level` (from SF6-6), `sevdesk_amount_differs` (a top-up's, from SFP-2b;
  [Credit accounts](#credit-accounts)).
- **`GET /invoices/summary`** - the count per `view`, the open sum - the sum of `open_cents` over the `open` view,
  that is over the display states `open`, `partly_paid` and `overdue`, a part payment's rest included; an overpaid
  invoice is `needs_check` and lowers no other debt (decided 2026-12-21) - the invoice
  refresh's `succeeded_at`, and `sending_enabled` (`false` until SF6-8, then `BILLING__SEND_INVOICES`), so the admin
  app labels "create" or "create and send".
- **`GET /invoices/{invoice_id}`** - the item plus its positions (each charge, voided ones included with their
  `voided_at`: lesson id, `student_id`, `student_name`, start, minutes, subject, `part_name`, description and amount as
  frozen; for a top-up its `topup_position` rows with the child's id and name) and a history derived from stored columns
  only: created (`created_at`), sent (`sevdesk_sent_at`), partly paid (`paid_cents`, without a day - sevDesk reports
  none, `read-back-195`), paid (`sevdesk_pay_date`), overdue since `due_on`, the dunning level (from SF6-6), cancelled
  or discarded (the charges' `voided_at`). No event log is kept (P2).
- **`GET /invoices/{invoice_id}/pdf`** - sevDesk's PDF of the invoice, passed to the caller and never stored or
  logged (`Cache-Control: no-store`); `invoice_state` for an invoice without a sevDesk id. It must never mark an
  invoice as sent (`preventSendBy`); the call it uses waits for Q24 (decision AM, M24, SF6-7).
- **Only the knotum API's invoices.** The list holds `billing.invoice` rows. Invoices written in sevDesk before the
  cut-over - mockup A3 shows a long history - and any the maintainer writes there by hand stay in sevDesk and are
  never imported (M18); `POST /invoices/manual` records only a hand-written invoice for lessons the knotum API holds
  (M19, SF6-9). _Amended 2026-12-13: no import, not even later (M18)._

### Sending

_Added 2026-12-09 (roadmap deviation 2: decision B as superseded by the maintainer's deliberate change, decision AK).
**Pending:** SP-SD2 (Q20 to Q23); M13 is approved (2026-12-13)._

- **The switch.** `BILLING__SEND_INVOICES` (`BillingSettings.send_invoices`), `false` by default and readable as
  `sending_enabled` on `GET /invoices/summary`. While it is off - the trial phase - `POST /invoices/{invoice_id}/send`
  answers `409 invoice_sending_off` and the maintainer sends in sevDesk as before. The maintainer turns it on after
  the trial phase, and only once knotum Site's A-U4 (a second factor on the admin login) is answered (M25); agents
  never do.
- **The send** takes an invoice in state `created` whose `send_state` is `NULL` or `failed` (else `invoice_state`),
  and follows ADR 0010's four steps on the invoice row: after the identity check it reads the invoice row
  `FOR UPDATE`, checks state and send state, commits `send_state = pending` with `send_requested_at` and the
  principal, sends the call SP-SD2 chose once, and stores the outcome in a second transaction - like the create, it
  takes the `Database`, not the request's `DBSession`. Two sends at once: one commits `pending`, the other finds
  `pending` and is `invoice_state` before any call. The outcome is stored only while `send_state` is still
  `pending`. A success is `sent`, followed by a read of the invoice (the refresh): status >= 200 makes it `issued`.
  A `4xx` or a refusal before sending is `failed` - the draft stays a draft and can be sent by a new click;
  everything unproven is `unknown`. A refresh - the job's or a person's - that sees status >= 200 while a send is
  `pending` sets `issued` and leaves `send_state` alone, and the send's outcome is stored on the `issued` row all the
  same.
- **A draft changed after its preview** (`drift`): the send refuses (`invoice_state`) while `drift` is set, and
  reads the draft once more (a refresh) inside the send before it commits `pending`, refusing if that read sets
  `drift` (M22).
- **Reconcile** (`POST /invoices/{invoice_id}/reconcile`) also resolves a send that is `pending` or `unknown`: a read
  that shows status >= 200 with a `sendDate` no earlier than one minute before `send_requested_at` - sevDesk's clock
  and the knotum API's may differ - is `sent`. Which read proves that a send did not happen is Q23; until it is
  answered, nothing else resolves a send, and it stays `unknown`.
- **`dry_run`.** A send stores nothing and sends nothing; it answers `200` with the planned request (as PD10).
- **The number.** sevDesk assigns it when the editor opens a draft or at issue (Q1); whether its send assigns one,
  or the knotum API must set the number the sequence proposes (Q3), is Q21. SF6-8 follows SP-SD2's answer and
  decision R as the maintainer then amends it.
- **The mail.** Its recipient address and its subject and text are what a family sees - approved (M13, 2026-12-13);
  the text is the block of [Invoice mail](#invoice-mail).
- **The recipient** (M13, approved 2026-12-13): `invoice_recipient` in
  `app/services/billing/payers.py` reads the payer's e-mail contact infos in the CRM. The recipient is the payer's
  one e-mail contact info whose `label` is exactly `invoices` (`INVOICE_EMAIL_LABEL`, compared as stored, case
  included); without one, the payer's only e-mail; no e-mail, several labelled `invoices`, or several with none so
  labelled: no recipient. Then the send is `409 no_invoice_recipient` after the row lock and before the pending send
  state, so nothing is stored and nothing is sent; while sending is on, the preview warns `no_invoice_recipient`.
  The send passes the address to the call SP-SD2 chose (Q22). The label is the one `registration.md`'s take-over
  gives `payer.invoice_email` (its decision EE), so a family that names a separate invoice address gets its
  invoices there. The mark is the CRM's label, not a sevDesk field: the CRM is the system of record, and the knotum
  API passes the address to the send. A payer with several e-mails and none labelled `invoices` - a reused payer that
  gained a second one from the take-over's `contact.email` (`registration.md`'s decisions R and EE), say - is refused
  until the maintainer labels one `invoices` in the admin app (the CRM's
  `PATCH /crm/parties/{party_id}/contact-infos/{contact_info_id}`). The address is never logged and appears in no
  message. _Added 2026-12-10 (knotum Site's ask A-R12); amended the same day: one wording with M13, BIL-44 and
  the A-R12 row, and the warning only while sending is on. Amended 2026-12-13: approved (M13), and the mark is the
  CRM's._
- **No job sends.** A send is always a person's request (decision AK); the refresh only reads what happened.

### Errors from an integration

The integration errors (`app/integrations/errors.py`, SF1-1) are their own hierarchy and no `DomainError`. The
billing services translate them; no endpoint catches one.

| Integration error | On a read | On `saveInvoice` |
|---|---|---|
| `IntegrationRefusedError`, `IdentityCheckError` - mode, allowlist or identity said no; nothing was sent | `sevdesk_refused` (502) | Invoice `failed`. |
| `IntegrationRejectedError` - a `4xx` | `sevdesk_unavailable` (502) | Invoice `failed`. |
| `IntegrationUnavailableError` - a read failed | `sevdesk_unavailable` (502) | - |
| `UnexpectedResponseError` - a body that does not parse | `sevdesk_unavailable` (502) | - |
| `OutcomeUnknownError` - a write failed in transit, any `5xx`, an unreadable `2xx` | - | Invoice `unknown`. |

- The 502 category is approved (PD6, ADR 0010 point 10).
- An identity read that fails is an `IdentityCheckError` too, so `sevdesk_refused` tells the operator one of two
  things: the configuration does not fit the account, or sevDesk could not be asked. Either way nothing was sent.
- Every error of the calendar client is `calendar_unavailable`.

## Credit accounts

- **Account.** One open account per payer (`uq_prepaid_account_payer_open`), covering every child the payer pays
  for. Its window is `[opened_on, closed_on)`. A new account for the same payer starts on or after the last
  `closed_on`.
- **The account read.** `GET /prepaid-accounts` - a `Page`, newest `opened_on` first, then `id` - and `GET
  /prepaid-accounts/{account_id}` answer `id`, `payer_id`, `payer_name` (decision AI), `opened_on`, `closed_on`,
  `default_topup_cents`, `note`, `balance_cents` (the balance below: its entries from SFP-1a, its charges from SFP-1b)
  and `students` - `id` and `name` of every student for whom `resolve_payer` answers the account's payer now, ordered by
  name, then `id`: the children a top-up of the account accepts (knotum Site's ask A-B27); from SFP-2b also
  `topup_pending` (a top-up of the account in state `pending`, `created` or `unknown`: it carries no credit yet) and
  `low_credit` (the hint below, `false` on a closed account); from SFP-2c `hours_left` (the balance in whole quarter
  hours rounded down at the rate of the hint, an exact decimal string like a position's `quantity`; `null` on a negative
  balance - `balance_cents` is the exact debt - and at a rate of 0; at balance 0 it is `0`; decided 2026-12-21).
  Filters: `payer_id`, and from SFP-2b `low_credit`; the item and the filter select one expression, so they cannot
  disagree, at a fixed number of statements per page. _Added 2026-12-10 (knotum Site's asks A-B21 and A-B27)._
- **Routing.** A lesson is prepaid when its payer has an account whose window contains the lesson's Berlin day.
- **By hand or prepaid, never both** _(decided 2026-12-21)_. Opening an account for a payer billed by hand (PD5) is
  `payer_billed_by_hand`; marking a payer with an open account `prepaid_account_already_open`. Removing the mark is
  always allowed, and so is marking a payer whose account is closed. No constraint spans the two tables: both writes
  lock the payer's party `FOR NO KEY UPDATE` (`lock_payer_mode`) before they read the other's row, so of two racing
  writes the second is refused. Every other write goes through the same two services: `just billing-backfill` reports
  the conflict for its row and locks the marks and the accounts while it applies; a take-over of
  [`registration.md`](registration.md) answers the refusal and writes nothing. The locks have one order: the tables
  before a party, `billing.manual_payer` before `billing.prepaid_account`. The backfill locks both (`SHARE`) before its
  first read; `put_manual_payer` and `open_prepaid_account` each take their insert's own lock (`ROW EXCLUSIVE`) on their
  table as the first statement. Should both rows exist all the same, `route_lesson` lets the account win: neither route
  reaches a draft, and a prepaid charge can be voided.
- **Charging at the tick.** Every lesson write service ends with `settle_prepaid(session, lesson, *, charging,
  reprice)`, as every CRM write ends with `saved(...)`. It reads the account `FOR KEY SHARE`, checks `closed_on`
  again, and inserts the charge with `ON CONFLICT DO NOTHING` on `uq_lesson_charge_active`. Ticking is never refused
  for lack of credit. _Amended with SFP-1b: the signature took `charging` (the default rate `resolve_rate` needs and
  the principal a charge stores) and `reprice` (the write moved the student, the Berlin day or the own rate)._
  The account is held and checked before the insert, so a closed one is never named; and so is the account of a
  charge the write would void or rebook, so a void racing a close lands before it or is refused.
- **A late cancellation made billable** is charged to the account like any lesson (decision M).
- **Corrections.** Only the minutes changed: the charge is voided and booked anew at the _same_ rate. The day or
  the student changed, or the lesson was ticked again: route and rate are resolved afresh. The tick was removed or
  the lesson set to `not_held`: the charge is voided. "Ticked again" means ticked again after the tick was removed: a
  tick on a lesson still charged changes nothing. An own rate set or cleared re-prices like a day or a student: it is
  an explicit price change (decided 2026-12-21).
- **A closed account stays at balance 0** (decided 2026-12-21). A charge on it is frozen like an invoice's: a
  correction that would void, rebook or re-rate it is `prepaid_account_closed`; one that leaves the lesson as the
  charge priced it - a note, a tick again - is allowed.
- **Opening an account** charges the open lessons in its window and reports them.
- **Not charged.** A prepaid lesson without a charge - the account was opened later, the payer was fixed later -
  shows in `GET /billable-lessons` with route `prepaid`, ready to be charged, and never in an invoice.
- **Balance** = the sum of active entries minus the sum of active charges of the account, computed in SQL.
- **Statement.** Rows ordered by day - credits before lessons on the same day - then `created_at`, then `id`, with
  a running balance. Each top-up starts a section: carry-over, top-up (number, date, payment badge), lessons per
  child, remainder. A negative remainder is the next section's carry-over. Voided rows show only on request.
  _Decided 2026-12-21 (the golden statements' PR, #467): an entry is a credit whatever its sign; only an active
  top-up starts a section, and rows before the first one form a section without one, carried over from 0, if one of
  them is active - voided rows alone lead the first section's rows, so both views have the same sections; "lessons
  per child" is one sum per child and section beside the rows; a voided row sorts like an active one, counts nothing
  and shows the balance before it - a voided lesson row takes its lesson's current day, start and subject, since a
  charge stores none. The payment badge joins with SF6-3's payment state._
- **Top-up.** Positions "N x subject" per child, at the child's rate valid on the invoice date - a repeated top-up's too
  (decided 2026-12-21): the subject's part, quantity N (an N is 60 minutes), no date. The preview proposes the
  composition of the last top-up in whole hours, skipping a remainder top-up (M6), and shows the family's
  `default_topup_cents` beside the sum; the maintainer changes it freely. The draft is created on the invoice path above
  and carries **no credit**.
- **The top-up request.** The preview and the create take `positions`, one per child and subject (a pair twice is a
  `422` of the request model): `student_id`, `subject` - a label of `GET /subjects` - and `minutes`: whole hours (a
  multiple of 60; 60 is "1 x"), quarter hours only in a remainder top-up (M6), whose total equals the account's minus
  exactly. Minutes, not a count: `topup_position` stores minutes, M6's remainder needs quarter hours, and the wire's
  quantity is minutes / 60 as for a lesson. Without `positions` the preview answers as its proposal the `positions` of
  the last top-up's `topup_position` rows, priced at today's rates: the account's newest top-up that is neither `failed`
  nor `discarded` - a `cancelled` one counts - and whose positions are all whole hours (decided 2026-12-21: a remainder
  top-up settles a minus once). Without one, as before an account's first top-up, it answers no positions and a total of
  0, without an error. A closed account takes no top-up: `prepaid_account_closed` (decided 2026-12-21). The create
  always needs `positions`. Off the hour outside a remainder top-up, or a total below 1 cent, is
  `topup_amount_out_of_range`; the total has no upper bound (M28; _amended 2026-12-13: an upper bound was pending, and
  the maintainer answered none_). A child outside the account read's `students` (`students_paid_by`) is `mixed_payers`;
  a subject without a part is the blocker `subject_without_part`. The create takes the positions and the preview's
  fingerprint (PD2). _Added 2026-12-10 (knotum Site's ask A-B22); `topup_position.subject` stores the subject, since a
  part's name cannot be mapped back to its label._
- **Credit at issue.** A refresh that sees status >= 200 on a top-up posts one `topup` entry in the same
  transaction - the scheduled refresh's too (M23; _amended 2026-12-09_): the amount is sevDesk's gross sum, parsed
  with `Decimal` into cents, and `effective_on` is the invoice date. A draft shows as "top-up pending". A sum that
  does not parse posts nothing and warns. _Amended 2026-12-22 (the maintainer's decision after the review of the
  whole stack):_ only the refresh that first reads the top-up issued posts by itself. A top-up that sevDesk reports
  cancelled (status 1000 with nothing paid, Q12) gets no credit, and when the first issued read shows 0 and a later one
  a sum, the credit waits for `accept-sevdesk-amount`; both show `sevdesk_amount_differs`.
- **After issue.** A changed amount in sevDesk raises a warning with one action, `accept-sevdesk-amount` (void and
  rebook) - never by itself. The warning is `sevdesk_amount_differs` on the invoice: an issued top-up whose active
  credit differs from the sum the last refresh read (`sevdesk_gross_cents`; _amended 2026-12-24, #493; was
  `sevdesk_total_cents`_), derived, never stored.
  `accept-sevdesk-amount` reads first (money rule 13): after the identity check it reads the invoice and its
  positions as a refresh does; then, in one short transaction, it locks the invoice row, stores what
  it read, compares the read sum with the active credit and, only if they differ on an issued top-up, voids the
  credit and posts one with the sum read. No row lock waits on sevDesk. The same sum changes nothing; an invoice
  that is no issued top-up is `invoice_state`; a read that fails or does not parse is `502 sevdesk_unavailable`
  (`sevdesk_refused` for a refusal) and changes nothing. It only reads sevDesk - up to three requests (identity,
  invoice, positions), each bounded by the transport's per-phase `DEFAULT_TIMEOUT_SECONDS`
  (`app/integrations/transport.py`) - so no outcome is unknown. _Amended 2026-12-10 (knotum Site's ask A-B23)._
  _Amended 2026-12-22:_ a top-up that sevDesk reports cancelled is `invoice_state`, and so is a read that another
  read, stored while it waited for the row lock, contradicts: an older sum never replaces a newer one.
  `mark-cancelled` voids the credit. Paid and partly paid (status 1000, 750) are a
  badge; a top-up unpaid for more than 14 days is flagged.
- **Adjustment.** A manual entry with a sign and a mandatory note - the one way to correct a balance by hand
  (PD12). _Built with SFP-1c: only an adjustment is voided - a top-up's credit or a lesson's charge, by the id the
  statement shows, is `prepaid_entry_not_voidable`; `effective_on` defaults to the Berlin day of the request, and a
  void takes a reason._ An adjustment to a closed account, or the void of one, is `prepaid_account_closed` (decided
  2026-12-21).
- **Hint.** A balance of one hour or less at the highest rate valid today among the account's children
  (decision E) is flagged (`low_credit`), unless a top-up is pending (`topup_pending`) ([M11](#for-the-maintainer)).
  No threshold is stored.
- **Closing** needs balance 0, checked under `FOR UPDATE`. A minus is settled by a remainder top-up first
  ([M6](#for-the-maintainer)): positions in quarter hours at each child's rate. If no such positions add up to the minus
  exactly, the close is refused and its answer shows it instead of rounding, and the maintainer settles the minus with
  an `adjustment` (_amended 2026-12-09: was "the helper blocks"_). After closing, lessons on or after `closed_on` - and
  lessons found later inside a closed window - go to the normal invoice. A close is `prepaid_account_charged_ahead`
  while an active charge on the account lies on a lesson day after today in `Europe/Berlin`: the maintainer unticks the
  lesson or waits for its day (decided 2026-12-21). It is asked before the balance, which the untick changes. While a
  top-up of the account is `pending`, `created` or `unknown` - a draft in sevDesk or an unresolved creation - a close is
  `prepaid_account_topup_outstanding` (decided 2026-12-21), asked before the balance, which the credit changes. An
  `issued`, `cancelled`, `failed` or `discarded` top-up never blocks: its credit is posted in the transaction that marks
  it `issued`. _Amended 2026-12-23 (the maintainer's decision):_ one whose credit waits for `accept-sevdesk-amount`
  (above) does block, with the same code, since a closed account takes no credit - as long as sevDesk holds it,
  not cancelled, with a sum above 0; one reset to a draft there may be issued again and blocks too. Should sevDesk issue a top-up after the close all the same, no balance changes
  and the top-up shows
  `sevdesk_amount_differs` for the maintainer's review. `closed_on` is the Berlin day of the close, the day after it if
  a lesson of that day is charged, or the day the account opens, if that is later; a close of a closed account answers
  it as it is.
- **A lesson the maintainer cancels** is not charged and nothing is paid back: the credit stays (decision M).
  Refunds, reopening an account and closing with credit left are v1.1.

## Payment-request lookup

knotum Site's `/zahlung` (its `docs/specs/payment-page.md`) asks the knotum API for the payment state of one invoice
before it redirects to PayPal (SF-PAY). The lookup is billing's read of an invoice under its own scope, not a
frontend's workflow: it keeps no state of knotum Site's, and any client granted the scope gets the same answer.

- **Route.** `GET /api/v1/billing/payment-requests/{invoice_number}` under `billing:payment:read` (decision X).
  `{invoice_number}` is one path segment that matches `^[A-Z0-9][A-Z0-9._-]{0,31}$` - no `/`; sevDesk's numbers
  read `RE-%NUMBER` (Q3). A number off the pattern is a `422` of the request's validation and reaches no sevDesk.
- **Reads only.** After the identity check, the service reads the invoice by its number (`GET /Invoice` with an
  `invoiceNumber` filter, built from the documentation and verified on the real account, Q19) and, for a `200`, the
  invoice's contact (`GET /Contact/{id}`) for its `customerNumber`. It never writes - not to sevDesk, not to the
  database - and works in `dry_run`, which sends reads.
- **The answer.** `200` carries exactly four fields: `invoice_number`, `state` (`open` or `paid`),
  `open_amount_cents` (`int`) and `paypal` (`allowed` or `blocked`). Nothing else - no name, contact or customer
  number - in the response or in a log line. The request log writes the path with `{invoice_number}` in place of
  whatever follows `payment-requests` (`REDACTED_PATH_SEGMENTS`; a visitor may type a name there). _Added 2026-12-15
  by the maintainer in review: a number points to a family through sevDesk._

  | sevDesk reports for the number | Answer |
  |---|---|
  | An invoice of type `RE`, status 200 or 750 | `200`, `open`; `open_amount_cents` is `sumGross` minus `paidAmount`, both parsed through `Money` (money rule 1). |
  | An invoice of type `RE`, status 1000, `paidAmount` > 0 | `200`, `paid`; `open_amount_cents` 0. |
  | No invoice with that number | `404 invoice_not_payable`. |
  | A draft (status 100) | `404 invoice_not_payable`. |
  | A document of another type - a cancellation (`SR`), a dunning | `404 invoice_not_payable`. |
  | A cancelled original: status 1000, `paidAmount` 0 (Q12) | `404 invoice_not_payable`. |
  | A read that fails or is refused | `502 sevdesk_unavailable` or `502 sevdesk_refused` (PD6, [Errors from an integration](#errors-from-an-integration)). |

  Only an invoice of type `RE` is ever `open` or `paid`. Dunning stays in sevDesk (M15; _amended 2026-12-09: was
  "(decision B)", which the maintainer's deliberate change superseded for sending only_): a dunning letter
  carries the `/zahlung` link too, and its number ends on knotum Site's "not found" page. `404` never says which case
  it was. Anything the table does not name - several invoices under one number, another status, an open amount
  below 0, a sum that does not parse - is `502 sevdesk_unavailable`: the page then fails closed and redirects
  nobody. Drafts (status 100) are ignored outright, as if sevDesk had not listed them: a draft is never sent and
  never payable, and it can keep a number an issued invoice took (Q3, `RE-1003` in `deleted-read-187`). So only
  several invoices under one number that are no draft are ambiguous, exactly one is answered by the table, and
  drafts alone are `404 invoice_not_payable`, as no invoice is. _Decided 2026-11-25 by the session lead under the
  maintainer's go to build SF-PAY; confirmed by the maintainer in review on 2026-12-15: the lookup never needs a
  draft._
- **PayPal blocked.** `paypal` is `blocked` when the contact's `customerNumber` is one of
  `BILLING__PAYPAL_BLOCKED_CUSTOMER_NUMBERS`, compared exactly; otherwise `allowed`. A contact without a customer
  number is `allowed`. The setting is never logged.
- **No own limit in v1.** The knotum API does not limit the lookups itself: the page's traffic is tiny, and a lookup
  costs up to three reads (identity, invoice, contact). A throttle of sevDesk's (its own `429`) is
  `502 sevdesk_unavailable` (PD6) - on the identity read `502 sevdesk_refused`, as every failed identity read is
  ([Errors from an integration](#errors-from-an-integration)) - which knotum Site shows as "not reachable". Revisit if
  sevDesk throttling is observed.
- **Production reads the real account first.** Before knotum Site releases the page, the production knotum API reads the
  real sevDesk account (`SEVDESK__ACCOUNT=live`) - earlier than SF7 planned it (the maintainer's decision,
  2026-11-25). Writes stay `dry_run` until SF7.

## Sync status

_Added 2026-12-09 (decision AJ; knotum Site's ask A-B14)._ `GET /sync-status` (`billing:read`) answers one entry
per source - `calendar_import`, `invoice_refresh` - with exactly: `source`, `succeeded_at`, `attempted_at`,
`failure` (the failing run's code from the closed enum `SyncFailure` - `calendar_unavailable`, and from
SF6-5 `sevdesk_unavailable` and `sevdesk_refused` - or `null`) and `counts` (the last successful run's: for the import
`ImportCounts` - occurrences, lessons created, updated and removed, changed,
unassigned, deleted; for the refresh `RefreshCounts` - refreshed, missing, failed). It holds no error message, no id
and no name. A source that never ran answers `null` times. The jobs report an outage once, as the findings
`CalendarImportFailing` and `InvoiceRefreshFailing` (`REPORT_LABEL`).

## knotum Site's asks

_Added 2026-12-09._ knotum Site's admin app (its `admin-app.md`) asked for the following, and revised some asks
after its reviews; each answer names where the contract lives. Its rule is that the knotum API's names win.
_Amended 2026-12-10:_ A-B19 to A-B25 are its follow-up asks on this amendment; A-B26 and the rest of A-B9 its
third round, and A-R12 comes from its registration form (its `registration-form.md`), answered here for billing's
part. _Amended 2026-12-12:_ A-B29 comes from its mockup B4 (its Q11, for its L6).

| Ask | Answer |
|---|---|
| A-B1 Open lessons per payer, grouped | Adopted: a `GET /billable-lessons` item is the `LessonResponse` - status, planned minutes and cancellation included - plus route and prices; `GET /billable-payers` with `lesson_ids`, `route` and the blockers that say whether a contact is linked (`no_sevdesk_contact`) and whether the payer is billed by hand (`manual_payer`), and its summary ([Open lessons per payer](#open-lessons-per-payer); SF5-5, SF5-6). Declined: a contact person per block - `payer_name` is the payer party's display name, and a heading such as "Familie ..." is the admin app's wording. |
| A-B2 More on `LessonResponse`, filters | Adopted: `payer_id`, `ends_at`, `planned_starts_at`, `planned_minutes`, `calendar_state`, `confirmed_at`, names (SF2-4); `amount_cents`, `rate_cents_per_hour`, `rate_source`, the active charge (SF5-5); filters `ended`, `confirmed`, `payer_id`, `billable` (SF2-4). `payer_id` is `null` on a lesson that is not billable. |
| A-B3 "Not confirmed yet" | Adopted as proposed: `confirmed_at` (decision AA, SF2-4). |
| A-B4 Cancellation details in one call | Adapted: `PUT /lessons/{lesson_id}/cancellation` with `kind`, `cancelled_at` (optional for a family's, so A2's one click needs no time), `channel`, `status`, `billable`; the preview `POST /lessons/{lesson_id}/cancellation/preview`; the read and the preview give `minutes_before` - exact whole minutes, which the screen words as hours or days - instead of `hours_before`; `notice` and `suggest_billable` from the terms' 24-hour rule (M12, SF2-6) ([Cancellations](#cancellations); SF2-5, SF2-6). The goodwill reason is A-B29's (SF2-5b, M21); _amended 2026-12-12, was "not stored (M21)"_. |
| A-B5 Quote without storing | Adopted: `POST /lessons/quote` with the payer's name (SF5-5); its amount is never sent back (PD3). |
| A-B6 Create and tick in one call | Adopted: `status` (`planned` or `held`) on `POST /lessons` (SF2-4). |
| A-B7 Billable subjects | Adopted: `GET /subjects` under `/api/v1/billing` (SF5-5). |
| A-B8 Deferral | Adapted: `PUT`, `DELETE /parties/{party_id}/deferral`, beside `manual-billing` and `sevdesk-contact` (decision AB, SF5-6). |
| A-B9 Recording a hand-written invoice (BuT) | Adapted (M19): decision V stands - the BuT block shows "bill by hand", not "Rechnung erstellen" as A2 shows it - and `POST /invoices/manual` records the issued invoice the maintainer wrote in sevDesk as kind `manual` (SF6-9). _Amended 2026-12-10 (its refusal):_ a sevDesk number that is not one issued `RE` invoice of the payer's linked contact, whose sevDesk id an invoice row already holds (also when two records race), or whose `sumGross` (amended 2026-12-24, #493; was `sumNet`) differs from the lessons' charges is `422 sevdesk_invoice_not_recordable` (`SevdeskInvoiceNotRecordableError`; [Error catalog](#error-catalog), SF6-9). |
| A-B10, A-B13 Sending, its mode readable | Adapted: `POST /invoices/{invoice_id}/send` and the switch `BILLING__SEND_INVOICES` (on or off, not a mode), readable as `sending_enabled` on `GET /invoices/summary` (SF6-4); "Create all" is one create per ready block, then one send each ([Sending](#sending); SF6-8, pending SP-SD2). |
| A-B11 Invoice list | Adapted: `display_state` (with `needs_check` and `discarded`), `drift`, `sevdesk_missing`, `due_on`, `paid_cents`, `open_cents`, `dunning_level` (SF6-6), `kind`, `payer_name`, `lesson_count`, `topup_minutes`; the filter is `view` instead of `state`, with `q`; newest first - sorting by urgency is declined, the `overdue` and `attention` views hold it; `GET /invoices/summary` ([The invoice list](#the-invoice-list); SF6-3, SF6-4, SF6-5). |
| A-B12 Detail, history, PDF, sevDesk id, candidates, top-up use | Adopted: positions with the student, a history from stored columns, `sevdesk_invoice_id`; reconcile answers its candidates when it leaves `unknown` (SF6-4); a top-up's `prepaid_account_id`, whose use is the statement's section (SFP-1c), and hours left are the account's `hours_left` (M20; SFP-2c). `GET /invoices/{invoice_id}/pdf` after Q24, and the PDF route against ADR 0010 point 1 is decision AM (M24; SF6-7). |
| A-B13 Reminder and resend | Declined: a reminder stays in sevDesk (M15), a resend is not in v1 (M16), and a Storno stays in sevDesk (M14); the screen opens the invoice in sevDesk. The readable mode: see A-B10. |
| A-B14 Sync status | Adopted: `GET /sync-status` ([Sync status](#sync-status); SF4-4, SF6-5). The scheduled sevDesk read runs once a day (M17, approved 2026-12-13), under ADR 0013, and `POST /invoices/{invoice_id}/refresh` stays the way to a same-day state; the calendar import runs under ADR 0011 as it stands. |
| A-B15 `Abgesagt` in Outlook | Adapted: billing's own job sets it when a cancellation is recorded with status `cancelled` - a late family cancellation or a no-show; a cancellation in time or by the maintainer writes nothing, and its appointment is the maintainer's to delete (decision AD, SF2-7). `calendar-categories.md` scopes its own rules accordingly, in SF2-7's PR. |
| A-B16 Credit in hours | Adopted (M20, approved 2026-12-13): `hours_left` on the credit account read and a top-up's `hours_total` (SFP-2c); "lasts until" is the P2 forecast. |
| A-B17 Header and hosting | Adopted: the header and the non-goals point to `admin-app.md`; "Hosting the admin screens" now says knotum Site hosts it. |
| A-B18 Names | Adapted: billing's reads carry `payer_name` and `student_name` (decision AI); no `ids` filter on `GET /crm/parties` is needed. |
| A-B19 A block's rows without a payer | Adopted: `GET /billable-lessons` takes a repeatable `lesson_id`, at most `MAX_PAGE_LIMIT` (100) ids, answering the open lessons among them; with `limit` set to the number of ids, one call per 100 of a block's `lesson_ids` reads its rows ([Open lessons per payer](#open-lessons-per-payer); SF5-5). _Added 2026-12-10._ |
| A-B20 Deferring a block without a payer; "until the next lesson" today | A block without a payer cannot be deferred: it stays `blocked` until `resolve-payer` stores its payer, then joins that payer's block (decision AB). Adapted for the second part: the block carries `until_next_lesson` - the next lesson's Berlin day, at the earliest tomorrow; `null` without a next lesson or a payer - so the admin app sends it and computes nothing; a `PUT` with it on the day it was read is never refused (SF5-6). _Added 2026-12-10._ |
| A-B21 The credit account read; the prepaid block's account | Adopted: `id`, `payer_id`, `payer_name`, `opened_on`, `closed_on`, `default_topup_cents`, `note`, `balance_cents` (SFP-1a), `topup_pending` and `low_credit` (SFP-2b); filters `payer_id` and `low_credit`; a block's `prepaid_account_id` for `settle` (SF5-6 or SFP-1a, whichever lands second) ([Credit accounts](#credit-accounts)). _Added 2026-12-10._ |
| A-B22 The top-up request | Adapted: `positions` per child and subject with `minutes` instead of a count - whole hours (60 is "1 x"), quarter hours only in M6's remainder top-up; `subject` is a label of `GET /subjects`, stored on `topup_position`; without `positions` the preview proposes the last top-up's positions, before the first top-up none and a total of 0; a total below 1 cent is refused, and there is no upper bound (M28; SFP-2a). _Added 2026-12-10._ |
| A-B23 A top-up whose sevDesk amount changed | Adopted: `sevdesk_amount_differs` on the invoice (SFP-2b). `accept-sevdesk-amount` reads sevDesk first (money rule 13) and rebooks with the sum read, locking the row only after the read; it only reads - up to three requests, each bounded by the transport's per-phase `DEFAULT_TIMEOUT_SECONDS` - and a failure is `502 sevdesk_unavailable` or `sevdesk_refused` with nothing changed ([Credit accounts](#credit-accounts)). _Added 2026-12-10._ |
| A-B24 The `attention` view | Adopted: `pending`, `unknown`, `needs_check`; `drift` and `sevdesk_missing` on a `created` or `issued` invoice; a draft whose `send_state` is `pending`, `unknown` or `failed` (SF6-8); from SFP-2b an issued top-up through `sevdesk_amount_differs` instead of `drift`; a final invoice only under `all` ([The invoice list](#the-invoice-list); SF6-4, SF6-5, SF6-8, SFP-2b). _Added 2026-12-10._ |
| A-B25 "Helper" and the sketch's draft | Adopted: M6 and M11 say the admin app; `PROJECT.md`'s "Draft" follows decision B, and its roadmap's Portal arc names the admin app, in this amendment's PR. _Added 2026-12-10; the Portal arc added the same day._ |
| A-B26 A hand-written BuT invoice in the refresh | Adopted, inside SF6-9 (M19): the refresh of an invoice of kind `manual` reads no positions and sets `drift` only when sevDesk's `sumGross` (amended 2026-12-24, #493; was `sumNet`) differs from `total_cents`; the record itself refuses a differing sum (A-B9), so a drift mark means sevDesk's sum changed afterwards ([Invoice states](#invoice-states); SF6-9). _Added 2026-12-10._ |
| A-B27 The children of a first top-up | Adopted: the credit account read carries `students` (`id`, `name`) - every student for whom `resolve_payer` answers the account's payer now, the children a top-up accepts - through `students_paid_by` in `app/services/crm/payers.py` (SFP-1a). Declined: the preview's alternative of listing them with 0 minutes, a proposal the create would refuse (`topup_amount_out_of_range`) ([Credit accounts](#credit-accounts)). _Added 2026-12-10._ |
| A-B28 Drift on an issued top-up | Adopted: from SFP-2b an issued top-up's refresh sets `drift` to false; `sevdesk_amount_differs` takes the place of `drift`, and `accept-sevdesk-amount` clears it; `needs_check` and `sevdesk_missing` count as for any invoice. A top-up draft keeps `drift` as any draft ([Invoice states](#invoice-states), [The invoice list](#the-invoice-list); SFP-2b). _Added 2026-12-10._ |
| A-B29 A reason for a goodwill decision (B4) | Adopted as M21 (the maintainer's answer knotum Site reported on 2026-12-12, its Q11, "Grund" in B4 for its L6; confirmed here on 2026-12-13): an optional `reason` on `PUT /lessons/{lesson_id}/cancellation` and on `LessonResponse.cancellation` - `CancellationReason`: `emergency`, `school` or `other`, which the admin app shows as "Notfall", "Schule", "Sonstiges"; no free text, no health value, illness goes under `emergency` or `other`. The API adds: only with status `cancelled` - a late family cancellation or a no-show - else a `422` of the request model; a `PUT` without it clears it. In a slice of its own after SF2-5, so SF2-4 and SF2-5 ship without it ([Cancellations](#cancellations); SF2-5b). _Added 2026-12-12._ |
| knotum/site#411 Minutes and the student's name for the assign form (its L10) | Adopted (the maintainer, 2026-12-16): an item of `GET /calendar/events` carries `minutes` and `student_name` ([Calendar import](#calendar-import); SF4-6). Not built: a precondition on dismiss (`409` when the occurrence changed in between) stays a proposal. |
| A-R12 The invoice e-mail as recipient (billing's part) | Adopted as M13 (approved 2026-12-13): the recipient is the payer's one e-mail contact info whose `label` is exactly `invoices` (`INVOICE_EMAIL_LABEL`, compared as stored, case included); without one, the payer's only e-mail; no e-mail, several labelled `invoices`, or several with none so labelled: no recipient. The label is the one `registration.md`'s take-over gives `payer.invoice_email`. Without a recipient a send is `409 no_invoice_recipient`, and while sending is on the preview warns `no_invoice_recipient` ([Sending](#sending); SF6-8). _Added 2026-12-10._ |

## Family-visible texts

This section is the single source of every German text a family sees. The billing domain's text module
(`app/services/billing/texts.py`, SF5-2) copies each named block verbatim, and `test_texts_match_the_spec` compares
them; family-visible German text lives nowhere else (the exception in [`AGENTS.md`](../../AGENTS.md)). A block
marked **pending approval** is a proposal: it is not built before the maintainer approved it in the session.

What is _not_ family-visible text and lives elsewhere - German words included, because they are matching data:

- **Match tokens** - `mit`, `Kennenlern`, `Telefon`, the late-cancellation category
  (`app/services/billing/calendar_rules.py`).
- **The contact person.** The name under the foot text comes from sevDesk - its placeholder `[%KONTAKTPERSON%]`
  for the user behind `SEVDESK__CONTACT_PERSON_ID` - and never from `texts.py` or any file of the repository.
- **The layout's lines.** "Überweisung · mit der Banking-App scannen" under the GiroCode and "Oder bequem online
  bezahlen (PayPal) →" with the `/zahlung` link are printed by the invoice layout in sevDesk
  ([Not set by the knotum API](#not-set-by-the-knotum-api)), not sent by the knotum API: they never go into `texts.py`.

### Position

The position's name is the sevDesk part of the subject (`<Fach>-Online`: `Mathe-Online`, `Informatik-Online`, ...).
The knotum API sends the part's name read at the preview (PD4). Quantity: `minutes / 60` as the client
sends it, without trailing zeros (`1`, `1.5` for 90 minutes; decided 2026-12-21), unit `Std`.

The positions stand in the order of their lessons' starts, the lessons of several children interleaved; equal starts
stand in the order of the children's first names (decided 2026-12-21).

`POSITION_DESCRIPTION` - a lesson:

```text
<Wt>, <TT>.<MM>.<JJJJ> → <HH:MM>–<HH:MM>
```

`POSITION_DESCRIPTION_WITH_NAME` - a lesson on an invoice that holds lessons of several children:

```text
<Vorname> / <Wt>, <TT>.<MM>.<JJJJ> → <HH:MM>–<HH:MM>
```

- `<Wt>`: the weekday in two letters - `Mo`, `Di`, `Mi`, `Do`, `Fr`, `Sa`, `So`.
- `<TT>` and `<MM>` have a leading zero, `<JJJJ>` four digits. Times are `Europe/Berlin`, 24 hours, start and end.
- Between date and start stands the arrow `→` (U+2192) with one space on each side; between start and end the en
  dash `–` (U+2013) without spaces.
- Example with synthetic data: `Di, 17.11.2026 → 16:00–17:00`; with a name: `<Vorname> / Di, 17.11.2026 → 16:00–17:00`.
- A billable cancellation uses the same description (decision M).
- _Amended 2026-11-25: the maintainer's template of 2026-11-18 replaces
  `<Wochentag>, <T>. <Monat> <JJJJ> / HH:MM – HH:MM`._

A top-up position has the subject's part as its name and quantity N. Today's top-up invoices carry no
description; from the knotum API's first top-up on it carries one (M4, approved). A remainder top-up (M6) uses the same.

`TOPUP_POSITION_DESCRIPTION` - a top-up for one child:

```text
Vorauszahlung für kommende Unterrichtsstunden
```

`TOPUP_POSITION_DESCRIPTION_WITH_NAME` - a top-up for several children:

```text
<Vorname> / Vorauszahlung für kommende Unterrichtsstunden
```

### Document title

The title of the document is sevDesk's field `header`. `DOCUMENT_TITLE`, as today's template has it (M9, approved):

```text
Rechnung Nr. [%DOKUMENTENNUMMER%]
```

sevDesk resolves the placeholder in a `header` set through the API when it renders an issued invoice
(`Rechnung Nr. RE-1007`, Q2); a draft's PDF is titled as a draft.

### § 19 line

`TAX_TEXT`, as printed on today's invoices below the net total:

```text
Umsatzsteuer nicht erhoben gemäß §19UStG.
```

sevDesk prints its own line for tax rule 11, which reads exactly so; the `taxText` the knotum API sends is not printed
(S14). The knotum API still sends `TAX_TEXT` as `taxText`, a field sevDesk requires.

### Head text

The maintainer's template of 2026-11-18, raw (M3), with no blank line after the salutation. `[%VOLLEANREDE%]` is
the full salutation (`Sehr geehrte Frau …`, `Sehr geehrter Herr …`):

```text
[%VOLLEANREDE%],
vielen Dank für Ihr Vertrauen. Hier ist die Abrechnung der Nachhilfestunden im oben genannten Zeitraum:
```

`HEAD_TEXT` - the markup the knotum API sends; approved with the template (M7):

```html
{Vollanrede},<br>
vielen Dank für Ihr Vertrauen. Hier ist die Abrechnung der Nachhilfestunden im oben genannten Zeitraum:
```

`{Vollanrede}` stands for `[%VOLLEANREDE%]`, which sevDesk resolves (Q2): `Sehr geehrte Damen und Herren` for the
trial's contact without a salutation; a person's salutation the maintainer sees on the first real draft (SF6).
_Amended 2026-11-25: the template of 2026-11-18 replaces "vielen Dank für Ihren Auftrag und das damit verbundene
Vertrauen! …"._

`TOPUP_HEAD_TEXT` - a top-up's head text instead of it, since a prepayment bills no lesson and has no period (M3,
approved 2026-12-21); its salutation and markup are those of the head text above:

```html
{Vollanrede},<br>
vielen Dank für Ihr Vertrauen. Hier ist die Rechnung über Ihre Vorauszahlung für die kommenden Nachhilfestunden:
```

### Foot text

One foot text for every invoice (decision K), a top-up's with one more line (below): the maintainer's template of
2026-11-18, raw. `bis zum [%ZAHLUNGSZIEL%]` is bold; the due date is the invoice date plus 14 days.

```text
Bitte überweisen Sie den Betrag bis zum [%ZAHLUNGSZIEL%] mit dem Verwendungszweck [%RECHNUNGSNUMMER%].
Bei Fragen erreichen Sie mich jederzeit per E-Mail oder WhatsApp.
Mit freundlichen Grüßen
[%KONTAKTPERSON%]
```

The wording is the template's word for word (M1), the markup approved with it (M7).

`FOOT_TEXT`:

```html
Bitte überweisen Sie den Betrag <strong>bis zum {Zahlungsziel}</strong> mit dem Verwendungszweck {Rechnungsnummer}.<br>
Bei Fragen erreichen Sie mich jederzeit per E-Mail oder WhatsApp.<br>
Mit freundlichen Grüßen<br>
{Kontaktperson}
```

- `{Zahlungsziel}`, `{Rechnungsnummer}` and `{Kontaktperson}` stand for sevDesk's placeholders `[%ZAHLUNGSZIEL%]`,
  `[%RECHNUNGSNUMMER%]` and `[%KONTAKTPERSON%]`, which sevDesk resolves when it renders (Q2):
  `[%RECHNUNGSNUMMER%]` is empty on a draft and the number once issued. `[%ZAHLUNGSZIEL%]` printed the invoice date
  on the trial's drafts, which carried no `timeToPay`; the draft sends `timeToPay` 14 (decision L), and the first
  real draft shows the date (SF6).
- The foot text names no payment method and carries no link: the layout prints the GiroCode and the PayPal link
  (decision K).
- sevDesk prints the bank block (bank, IBAN) in the footer under an own foot text.
- _Amended 2026-11-25: `FOOT_TEXT` replaces `FOOT_TRANSFER` and `FOOT_PAYPAL`, and `PAYMENT_LINK` is gone
  (decision K)._

`TOPUP_CREDIT_SENTENCE` - approved 2026-12-21 (M2). A top-up's foot text is the one above with this line immediately
before `Bei Fragen …`; the payment line and the closing stay as they are:

```html
Der Rechnungsbetrag wird Ihrem Guthaben gutgeschrieben und mit den kommenden Unterrichtsstunden verrechnet.<br>
```

### Invoice mail

_Added 2026-12-09._ Approved 2026-12-13, as proposed (M13).

`INVOICE_MAIL_SUBJECT` and `INVOICE_MAIL_TEXT` - the subject and text of the mail the knotum API's send asks sevDesk
to deliver (SF6-8). They are the maintainer's sevDesk mail template in use today, word for word, which the
maintainer gives; whether sevDesk resolves its placeholders in a mail sent through the API is Q22. Until the
template's words stand here verbatim, the blocks hold no text, and SF6-8 does not start. Its recipient is not a text:
[Sending](#sending) states M13's rule for it (the payer's e-mail labelled `invoices`, else its only e-mail).
_Amended 2026-12-10. Amended 2026-12-13: approved (M13); was "The proposal is ... given by the maintainer" and
"Until approved, the blocks hold no text"._

`TOPUP_INVOICE_MAIL_OPENING` - the mail of a top-up opens with these two paragraphs, raw, approved 2026-12-21; the
payment paragraph and the signature after them are those of `INVOICE_MAIL_TEXT`. It is copy for the sending template
(SF6-8), not for the invoice builder:

```text
[%VOLLEANREDE%],

vielen Dank für Ihr Vertrauen. Im Anhang finden Sie die Rechnung [%DOKUMENTENNUMMER%] über [%BETRAG%] für die Aufladung Ihres Guthabens.
```

### Not set by the knotum API

While sending is off (decision B), the mail a family receives with its invoice is sent from sevDesk with sevDesk's
mail templates. Once it is on, the knotum API sends the mail of [Invoice mail](#invoice-mail)
(M13, approved 2026-12-13). _Amended 2026-12-09._

What the maintainer keeps so in sevDesk, because the knotum API cannot set it per invoice:

- **The old editor.** A draft of the knotum API's is opened in the old invoice editor ("Alte Version"). The new one
  rewrites it on opening: the account's text templates, an empty position, one delivery day instead of the range
  (Verified behavior). Drift shows such a change; the way out is the one for any drift.
- **One invoice layout** (decision K). Since 2026-11-18 every invoice uses it, on the account's letterpaper. It
  always prints the GiroCode, with "Überweisung · mit der Banking-App scannen" under it, and "Oder bequem online
  bezahlen (PayPal) →", linked to
  `https://nachhilfe.leonweimann.de/zahlung?re={{data.object.invoice_number}}&betrag={{data.object.total}}`; a
  dunning letter carries the same link with `betrag={{data.object.reminder_remaining_amount}}`. Whether a draft
  created through the API gets this layout and the account's letterpaper, the maintainer sees on the first real
  draft (SF6).
- **The document's switch "EPC-QR-Code (GiroCode)"** is on.
- **sevDesk's own PayPal display** stays at "Ausblenden": the PayPal link is the layout's.

## Route map

Target shape, under `/api/v1/billing`, tag `billing`. R is `billing:read`, W is `billing:write`, P is
`billing:payment:read`; every route follows
[`api-conventions.md`](api-conventions.md). A party id in a path that does not exist answers with the CRM's
`PartyNotFoundError`.

| Method and path | Scope | Slice | Does |
|---|---|---|---|
| `GET /lessons` | R | SF2-2 | `Page` of lessons; filters `from`, `to` (Berlin days), `student_id`, `status`; from SF2-4 also `ended`, `confirmed`, `payer_id`, `billable`; from SF2-8 `holdable` (whether the lesson can be ticked now). |
| `POST /lessons` | W | SF2-2 | Adds a lesson by hand; from SF2-4 optionally ticked at once (`status` `held`), from SF2-8 only from 30 minutes before its start (`lesson_not_started`). |
| `POST /lessons/quote` | R | SF5-5 | Amount, rate, payer and route a lesson would have, with `lesson_id` after an edit, and from SF2-8 `holdable`; stores nothing. |
| `PUT /lessons/{lesson_id}/cancellation` | W | SF2-5 | Records a cancellation: kind, time, channel, status and `billable` in one write; from SF2-5b also `reason` (M21) ([Cancellations](#cancellations)). |
| `POST /lessons/{lesson_id}/cancellation/preview` | R | SF2-5 | `minutes_before` and the amount for a cancellation not yet saved; from SF2-6 also the suggestion (M12). |
| `GET /lessons/{lesson_id}` | R | SF2-2 | One lesson, with its active charge once SF5-3 exists. |
| `PATCH /lessons/{lesson_id}` | W | SF2-2 | Status (the tick), `billable`, minutes, start, student, subject, own rate, note; from SF2-8 a lesson is `held` only from 30 minutes before its start (`lesson_not_started`). |
| `GET /students/{party_id}/rates` | R | SF2-3 | A student's rates, newest first. |
| `PUT /students/{party_id}/rates/{valid_from}` | W | SF2-3 | Sets the rate from that day on; idempotent. |
| `DELETE /students/{party_id}/rates/{valid_from}` | W | SF2-3 | Removes it; existing charges keep their frozen rate. |
| `GET /students/{party_id}/payer` | R | SF3-1 | The resolved payer, whether a sevDesk contact is linked, whether billed by hand. |
| `POST /lessons/{lesson_id}/resolve-payer` | W | SF3-1 | Resolves the payer of a billable lesson afresh (PD1). |
| `PUT`, `DELETE /parties/{party_id}/sevdesk-contact` | W | SF3-1 | Links or unlinks the party's sevDesk contact. |
| `PUT`, `DELETE /parties/{party_id}/manual-billing` | W | SF3-1 | Marks or unmarks a payer as billed by hand. |
| `GET`, `POST /calendar/aliases`, `DELETE /calendar/aliases/{alias_id}` | R, W, W | SF4-2 | The alias table. |
| `POST /calendar/import` | W | SF4-3 | Imports a range of days; answers with counts only. |
| `GET /calendar/events` | R | SF4-3, SF4-6 | `Page` of unassigned and changed occurrences, each with the appointment's `minutes` and its lesson's `student_name` (SF4-6). |
| `POST /calendar/events/{event_id}/assign` | W | SF4-3 | Student and subject for an occurrence, optionally stored as an alias; creates the lesson. A start off the whole minute is `calendar_event_not_assignable`. |
| `POST /calendar/events/{event_id}/dismiss` | W | SF4-3 | Takes an occurrence off the list. |
| `GET /billable-lessons` | R | SF5-3 | `Page` of every open lesson with its payer and route; from SF5-5 with names, rate and amount, filters `payer_id` and `lesson_id` (repeatable, at most 100). |
| `GET /billable-payers`, `GET /billable-payers/summary` | R, R | SF5-6 | Open lessons as one block per payer and route, and the numbers above them ([Open lessons per payer](#open-lessons-per-payer)). |
| `PUT`, `DELETE /parties/{party_id}/deferral` | W | SF5-6 | Defers a payer's block until a day, or releases it (decision AB). |
| `GET /subjects` | R | SF5-5 | The subject labels that have a sevDesk part. |
| `GET /subject-parts` | R | SF5-7 | `Page` of every CRM subject with its linked part or `null` ([Subjects and their parts](#subjects-and-their-parts)). |
| `PUT`, `DELETE /subject-parts/{subject_id}` | W | SF5-7 | Links the subject to a part the account lists, or unlinks it. |
| `GET /sevdesk-parts` | R | SF5-7 | `Page` of the account's parts, id and name; reads sevDesk, stores nothing (ADR 0014). |
| `POST /invoices/preview` | R | SF5-4 | The planned invoice for lesson ids of one payer; stores nothing. |
| `POST /invoices` | W | SF6-1 | Creates the draft from a selection and its fingerprint: `201` with the invoice, or `200` with a `PlannedDraft` in `dry_run` (PD10). |
| `GET /invoices`, `GET /invoices/{invoice_id}` | R | SF6-1 | Invoices with state, number, sums and drift; from SF6-3 with the payment state, from SF6-4 with filters, names, positions and history ([The invoice list](#the-invoice-list)). |
| `GET /invoices/summary` | R | SF6-4 | Counts per view, the open sum, the refresh's last success and whether sending is on. |
| `GET /invoices/{invoice_id}/pdf` | R | SF6-7 | sevDesk's PDF of the invoice; never marks it sent, stores nothing; pending Q24 (decision AM, M24). |
| `POST /invoices/{invoice_id}/send` | W | SF6-8 | Sends a draft through sevDesk once `BILLING__SEND_INVOICES` is on ([Sending](#sending)); pending SP-SD2. |
| `POST /invoices/{invoice_id}/reconcile` | W | SF6-2 | Resolves `pending` or `unknown`; from SF6-4 its answer lists the candidates when it stays `unknown`; from SF6-8 also a send's. |
| `POST /invoices/{invoice_id}/refresh` | W | SF6-2 | Reads status, number, positions and sums from sevDesk. |
| `POST /invoices/{invoice_id}/mark-cancelled` | W | SF6-2 | Reads the frozen contact's invoices whole; voids the charges only if an `SR` names the invoice as its `origin` and negates its sum exactly. |
| `POST /invoices/{invoice_id}/discard` | W | SF6-2 | Reads that the draft is gone in sevDesk, then voids the charges. |
| `POST /invoices/manual` | W | SF6-9 | Records an issued invoice the maintainer wrote in sevDesk, by its number, for open lessons of one payer billed by hand; reads sevDesk, writes nothing there (M19). _Added 2026-12-10._ |
| `GET /payment-requests/{invoice_number}` | P | SF-PAY | The payment state of one invoice for knotum Site's `/zahlung`: state, open amount, whether PayPal is allowed ([Payment-request lookup](#payment-request-lookup)). Reads sevDesk, writes nothing. |
| `GET`, `POST /prepaid-accounts`, `GET`, `PATCH /prepaid-accounts/{account_id}` | R, W, R, W | SFP-1a | Credit accounts with payer, balance and, from SFP-2b, `topup_pending` and `low_credit`, from SFP-2c `hours_left`; filters `payer_id` and, from SFP-2b, `low_credit` ([Credit accounts](#credit-accounts)). |
| `POST /prepaid-accounts/{account_id}/settle` | W | SFP-1b | Charges every open lesson in the account's window; idempotent. |
| `GET /prepaid-accounts/{account_id}/statement` | R | SFP-1c | The statement in sections. |
| `POST /prepaid-accounts/{account_id}/entries` | W | SFP-1c | An adjustment with its note. |
| `POST /prepaid-accounts/{account_id}/entries/{entry_id}/void` | W | SFP-1c | Voids an adjustment. |
| `POST /prepaid-accounts/{account_id}/close` | W | SFP-1c, SFP-2b | Closes at balance 0, with no lesson charged ahead and no top-up outstanding. |
| `POST /prepaid-accounts/{account_id}/topups/preview` | R | SFP-2a | The planned top-up invoice for `positions` in minutes per child and subject, or the composition of the last top-up in whole hours. |
| `POST /prepaid-accounts/{account_id}/topups` | W | SFP-2a | Creates the top-up draft on the invoice path. |
| `POST /invoices/{invoice_id}/accept-sevdesk-amount` | W | SFP-2b | Reads the top-up from sevDesk, then rebooks its credit with the sum read if it differs. |
| `GET /sync-status` | R | SF4-4 | How current the calendar import and the invoice refresh are ([Sync status](#sync-status)). |
| `GET /overview` | R | RG-15 of [`registration.md`](registration.md) | Key figures of a week or month: held and scheduled minutes, revenue, cancellations, per-day or per-ISO-week buckets. |
| `GET /overview/students` | R | RG-16 of [`registration.md`](registration.md) | The same figures per student, paged. |

Only `POST /invoices/{invoice_id}/send` sends, and only while `BILLING__SEND_INVOICES` is on; no route cancels,
reminds or books in sevDesk or enshrines an invoice by any other way, and none passes a request through to a
third-party system - the PDF route reads one document of one of billing's invoices (decision AM, M24).
_Amended 2026-12-09: was "No route sends,
enshrines, cancels or books in sevDesk, and none passes a request through to a third-party system." (decision B,
superseded by the maintainer's deliberate change)._

## Error catalog

Closed. The classes live in `app/services/billing/errors.py`; the `code` is derived from the class name
(`lesson_not_found`). A slice that seems to need another class stops and reports.

| Category | Classes |
|---|---|
| `NotFoundError` (404) | `LessonNotFoundError`, `RateNotFoundError`, `CalendarEventNotFoundError`, `CalendarAliasNotFoundError`, `InvoiceNotFoundError`, `PrepaidAccountNotFoundError`, `PrepaidEntryNotFoundError`, `InvoiceNotPayableError` |
| `ConflictError` (409) | `InvoiceSendingOffError` (SF6-8), `NoInvoiceRecipientError` (SF6-8), `LessonAlreadyExistsError`, `LessonChargedError`, `CalendarAliasAlreadyExistsError`, `CalendarEventAlreadyAssignedError`, `SevdeskContactAlreadyLinkedError`, `PreviewOutdatedError`, `InvoiceStateError`, `PayerBilledByHandError` (SFP-1a), `InvoiceReconcileTooEarlyError` (SF6-2), `PrepaidAccountAlreadyOpenError`, `PrepaidAccountChargedAheadError` (SFP-1c), `PrepaidAccountClosedError` (SFP-1b), `PrepaidAccountNotSettledError`, `PrepaidAccountStartsBeforeLastCloseError`, `PrepaidAccountTopupOutstandingError` (SFP-2b), `PrepaidEntryAlreadyVoidedError`, `SubjectPartChangedError` (SF5-7) |
| `DomainValidationError` (422) | `DeferralNotAfterTodayError` (SF5-6), `SevdeskInvoiceNotRecordableError` (SF6-9, M19), `UnknownStudentError`, `RateNotQuarterHourError`, `LessonNotBillableError`, `LessonNotStartedError` (SF2-8), `CalendarEventNotAssignableError`, `MixedPayersError`, `InvoiceBlockedError`, `PrepaidEntryNotVoidableError`, `TopupAmountOutOfRangeError`, `SevdeskPartUnknownError` (SF5-7) |
| `UpstreamError` (502; PD6) | `SevdeskUnavailableError`, `SevdeskRefusedError`, `CalendarUnavailableError` |

- A preview never raises for a blocker: it lists them. `InvoiceBlockedError` answers a create whose preview has
  one - a lesson that is not open included, but a lesson with an active charge, also one charged meanwhile, answers
  `LessonChargedError`.
- `LessonNotBillableError` answers `billable` set on a `planned` or `not_held` lesson.
- `PayerBilledByHandError` answers opening a credit account for a payer billed by hand;
  `PrepaidAccountAlreadyOpenError` a second open account, and the manual mark for a payer with an open one
  _(the exclusion: decided 2026-12-21)_.
- `LessonNotStartedError` answers a `POST /lessons` or `PATCH /lessons/{lesson_id}` that would leave a lesson `held`
  while it starts more than 30 minutes after the request - a tick, a `held` lesson moved ahead, any other change of
  such a lesson; nothing is stored or charged, and a cancellation never answers it (decision AO). _Added 2026-12-17
  (SF2-8)._
- `InvoiceStateError` answers an action that does not fit the invoice's state, in the knotum API or in sevDesk - a
  discard of a draft that still exists, for instance. `InvoiceReconcileTooEarlyError` answers a reconcile inside its
  state's grace ([Invoice states](#invoice-states)): the same call is allowed later. _Added 2026-12-21._
- `PrepaidAccountClosedError` answers a write that would change what a closed credit account holds
  ([Credit accounts](#credit-accounts)); `LessonChargedError` stays for a charge on an invoice. _Added 2026-12-21._
- Creating a draft answers `201` with the invoice in state `created`, `failed` or `unknown`: the row exists in all
  three, so the outcome is returned, not raised (the pattern of decision O in
  [`user-authentication.md`](user-authentication.md)).
- `InvoiceNotPayableError` answers a payment request for a number that is no payable invoice - none, a draft, a
  cancellation, a cancelled original - and never says which.
- No message repeats a name, a calendar title, a customer number or a sevDesk id.
- _Amended 2026-11-25: `InvoiceNotPayableError` (SF-PAY)._
- `InvoiceSendingOffError` answers a send while `BILLING__SEND_INVOICES` is off; `DeferralNotAfterTodayError` a
  deferral whose day is not after the Berlin day. A send of an invoice that is no unsent draft, and a PDF of one
  without a sevDesk id, are `InvoiceStateError`. A cancellation whose kind, status, time, channel and - from
  SF2-5b (M21) - reason do not fit is a `422` of the request model. A cancellation of a lesson with an
  active charge on an invoice is `LessonChargedError`. _Amended 2026-12-09: the two classes. Amended 2026-12-12:
  the reason (knotum Site's ask A-B29)._
- `TopupAmountOutOfRangeError` answers a top-up whose total is below 1 cent (there is no upper bound, M28), or
  whose positions leave the whole hour outside a remainder top-up (M6); `accept-sevdesk-amount` on an invoice that
  is no issued top-up is `InvoiceStateError`. _Amended 2026-12-10._
- `SubjectPartChangedError` answers a link whose subject meanwhile has another part than the request expected, or
  none; `SevdeskPartUnknownError` a part the account does not list. A subject that does not exist is the CRM's
  `SubjectNotFoundError`. _Added 2026-12-30 (SF5-7)._
- `SevdeskInvoiceNotRecordableError` answers a record of an invoice written by hand (`POST /invoices/manual`) whose
  sevDesk number is not exactly one invoice of type `RE` of the payer's linked contact with status 200, 750, or
  1000 with `paidAmount` above 0, whose sevDesk id an invoice row already holds (`sevdesk_invoice_id`), also when
  two records race (the `uq_invoice_sevdesk_invoice_id` violation is translated to the same error), or whose
  `sumGross` (amended 2026-12-24, #493; was `sumNet`) differs from the lessons' charges to the cent - the
  pattern of `UnknownStudentError`, a reference in the body that does not fit.
  Its message says which condition failed, never the number, a sevDesk id or a sum. Lessons of more than one payer
  are `MixedPayersError`; a lesson with an active charge, also one charged meanwhile, is `LessonChargedError`; a
  lesson not open for another reason, or whose payer is not billed by hand, is `InvoiceBlockedError`.
  `NoInvoiceRecipientError` answers a send whose payer has no recipient for the invoice mail ([Sending](#sending)); it
  never names the address. _Amended 2026-12-10 (knotum Site's asks A-B9 and A-R12): the two classes, each pending its
  question (M19, M13)._ _Amended 2026-12-13: both are approved._

## Configuration

Settings are nested in `Settings` (`app/core/config.py`) and optional: the knotum API starts without them (ADR 0010).
Every key gets its line in `.env.example` with the slice that adds it; no real value appears anywhere in the
repository.

| Setting | Slice | Meaning |
|---|---|---|
| `SEVDESK__MODE` | SF1-2 | `dry_run` (default) or `live`: whether writes leave. From SF5-4 also `fake`: the fake client, refused with `SEVDESK__ACCOUNT=live`. |
| `SEVDESK__ACCOUNT` | SF1-2 | `trial` (default) or `live`: which account the token must belong to. |
| `SEVDESK__TOKEN` | SF1-2 | The API token; a secret. |
| `SEVDESK__EXPECTED_ACCOUNT_ID` | SF1-2 | The identity the account must report before any other call. |
| `SEVDESK__CONTACT_PERSON_ID` | SF1-2 | The contact person on invoices. |
| `SEVDESK__HOUR_UNIT_ID` | SF1-2 | The unit `Std`. |
| `SEVDESK__CUSTOMER_CATEGORY_ID` | RG-9 of [`registration.md`](registration.md) | The category id of a new contact; account data; empty means unset; checked by `just sevdesk-doctor`. |
| `GRAPH__MODE` | SF4-1 | As for sevDesk. Billing's import only reads, so both values behave alike for it; from SF2-7 the `Abgesagt` write leaves only in `live`. The Graph client's writes are the calendar categories arc's (`set_categories` and the subscription calls), SF2-7's, and the lesson-calendar event writes of `calendar-week.md` (CW-3) and `calendar-series.md` (CS-2). _Amended 2026-12-04 by the calendar-categories arc: the calendar client now writes - an event's categories, a subscription, the category list - and in `dry_run` only plans those writes; billing's reads behave alike in both modes._ _Amended 2026-12-09: said "The calendar client has no write - its token request is declared a read"._ |
| `GRAPH__TENANT_ID`, `GRAPH__CLIENT_ID` | SF4-1 | The Entra app `knotum-api`. |
| `GRAPH__CERTIFICATE_PEM`, `GRAPH__PRIVATE_KEY_PEM` | SF4-1 | This location's credential in secret settings: the PEM text, base64-encoded into one line. No file is mounted. |
| `GRAPH__MAILBOX`, `GRAPH__CALENDAR_NAME` | SF4-1 | The one lesson calendar. |
| `BILLING__DEFAULT_RATE_CENTS_PER_HOUR` | SF2-1 | The default rate; default `3000`. |
| `BILLING__SEND_INVOICES` | SF6-8 | `false` (default) or `true`: whether `POST /invoices/{invoice_id}/send` may send (decision B). The maintainer turns it on after the trial phase. |
| `BILLING__PAYPAL_BLOCKED_CUSTOMER_NUMBERS` | SF-PAY | The sevDesk customer numbers that may not pay by PayPal, comma-separated; default empty, about five entries. Read only by the payment-request lookup and never logged. |

- `SEVDESK__PART_IDS` (SF5-4) is gone with SF5-7: the links are data (PD4). A variable left over in a deployment is
  ignored. _Amended 2026-12-30._
- `SEVDESK__PAYMENT_METHOD_FIELD_SETTING_ID` (SF1-2) is gone with decision K; SF1-4 removes it from the code and
  `.env.example`. _Amended 2026-11-25._
- Production reads the real sevDesk account before knotum Site releases its payment page: `SEVDESK__ACCOUNT=live`
  with `SEVDESK__MODE=dry_run`, the token and the expected account id (SF-PAY); writes leave only with SF7.
- `KNOTUM_API_CONTRACT_RUN=1` is no setting: only the two trial recipes set it, and it is what lets a test reach
  the trial.
- The trial's settings live in `~/.config/knotum/sevdesk-trial.env`, outside the repository; only the two
  trial recipes load it. From SF1-5 it also holds `SPIKE_SEND_TO`, the address SP-SD2's sends go to, which the
  maintainer sets. The recorder of SP-CAL reads its own env file with paths to this location's certificate
  and key.

## Fixture manifest

Every response shape SF1, SF6 and SFP-2 build on is recorded once, scrubbed, and never edited by hand - a changed
shape is recorded again and the diff reviewed. sevDesk fixtures come from the trial account through the recorder
of SF1-3b and live under `tests/fixtures/sevdesk/<run id>/`; Graph fixtures are the exception: the maintainer runs
the recorder of SP-CAL once, outside every work tree, and hands over its redacted summary; an agent builds G1 to G7
as synthetic fixtures of that shape under `tests/fixtures/graph/` - G7 in the documented shape, since the recorder
reads tokens through MSAL and records no token exchange. The maintainer compares them with the recording once and
then deletes it: nothing recorded from the calendar enters the repository.

"Script" is the spike script (`just sevdesk-spike`). It reads, creates synthetic contacts and drafts, and deletes
nothing - except in S18. What changes an invoice after its creation the maintainer does by hand in the trial's UI;
the script then only reads.

| Id | Recorded | By | Needed by | Answers |
|---|---|---|---|---|
| S1 | `GET /Tools/bookkeepingSystemVersion` | Script | SF1-2 | Q8 |
| S2 | The account's identity and company name: `GET /SevClient`; for comparison `GET /SevUser` and `GET /ContactCustomFieldSetting` with their client ids | Script | SF1-2 | Q7 |
| S3 | A synthetic contact: `GET /Contact/{id}`, `GET /Contact?customerNumber=...&depth=1` | Script | SF1-2, SF5-4 | |
| S4 | `GET /ContactCustomFieldSetting` with the "Zahlungsverfahren" setting. _Dropped 2026-11-25 (decision K): no slice reads it; the recorded files stay as recorded._ | Script | - | |
| S5 | `GET /ContactCustomField` and `GET /Contact/Factory/findContactsByCustomFieldValue`: a contact with `PayPal`, one with `Überweisung`, one empty; the listing with `countAll`. _Dropped 2026-11-25 (decision K), as S4._ | Script | - | Q18 |
| S6 | The hour unit as it appears on a position or a part | Script | SF1-2 | Q6 |
| S7 | The contact person as it appears on an invoice | Script | SF1-2 | Q6 |
| S8 | `GET /SevSequence/Factory/getByType?objectType=Invoice&type=RE` | Script | SF6-1 | Q1, Q3 |
| S9 | `GET /Part`: one part per subject, with `countAll` | Script | SF5-4 | Q5, Q18 |
| S10 | `GET /Textparser/fetchDictionaryEntriesByType?objectName=Invoice` | Script | SF5-2 | Q2 |
| S11 | `saveInvoice` drafts, request and response: one lesson; several lessons; several children; a top-up "N x subject" | Script | SF1-2, SF6-1, SFP-2a | Q5 |
| S12 | Read-back of S11: `GET /Invoice/{id}`, `GET /Invoice/{id}/getPositions` with `countAll` | Script | SF6-1 | Q18 |
| S13 | Status values: a draft; the same invoice after each way of sending; a booked payment if reachable | The maintainer sends and books in the UI; script reads | SF6-2, SFP-2b | Q13 |
| S14 | The rendered PDF: the title (`header`), the texts, the § 19 line, GiroCode, bank block, and whether the reference (`customerInternalNote`) is printed. _Amended 2026-11-25: one foot text (decision K); SP-SD rendered both of its time._ | Script | SF5-2 | Q2, Q4 |
| S15 | Placeholders and markup in a head and a foot text set through the API - bold, italic, a link, a placeholder inside a link target, line breaks; rendered | Script | SF5-2 | Q2 |
| S16 | Read-back after an edit: a changed quantity, a changed price, an added position | The maintainer edits in the UI; script reads | SF6-2 | |
| S17 | A cancellation: the original and the cancellation invoice | The maintainer cancels in the UI; script reads | SF6-2, SFP-2b | Q12 |
| S18 | `DELETE /Invoice/{id}` on a draft the run created - the script's only delete, on the trial only | Script | SF6-2 | Q11 |
| S19 | Rounding parity: positions with quantities `0.25`, `0.75`, `1.5` at several rates; sevDesk's sums against local cents | Script | SF6-1 | Q14 |
| S20 | A cut connection on `saveInvoice`, then the lookup by reference: the filter on `customerInternalNote` and the list of the contact's drafts | Script | SF6-1, SF6-2 | Q10, Q18 |
| S21 | Error bodies: a validation error with its status, a wrong token | Script | SF1-2, SF6-1 | Q14 |
| S22 | `invoiceNumber` on one draft, on a second draft, after issue | Script; the maintainer issues in the UI | SF6-1 | Q1 |
| S23 | Two drafts created back to back, each with a number from S8; issued in either order: are the numbers kept | Script; the maintainer opens and issues in the UI | SF6-1 | Q3 |
| S24 | `deliveryDate` and `deliveryDateUntil` around midnight and both clock changes: which day sevDesk shows | Script | SF6-1 | Q15 |
| S25 | A draft deleted in the UI: `GET /Invoice/{id}` and the contact's invoice list afterwards | The maintainer deletes in the UI; script reads | SF6-2 | Q17 |
| S26 | A send of a draft created through the API by the send-by-mail call of sevDesk's description (`sendViaEmail` is the candidate), to the address of `SPIKE_SEND_TO` in the trial env file, with a synthetic subject and text holding placeholders: request, answer, and the read-back of status, number, `sendDate`, `sendType`, `enshrined`, `invoiceDate` and `timeToPay` | Script; the maintainer looks at the mail received | SF6-8 | Q20, Q21, Q22, Q31 |
| S27 | "Mark as sent" without a mail on a second draft (`sendBy` with `VPDF` is the candidate): the same reads | Script | SF6-8 | Q20, Q21 |
| S28 | A refused send: a draft whose contact has no address, and - if S26 needed one - a draft without a number; the error bodies and a read-back of each draft | Script | SF6-8 | Q23 |
| S29 | `getPdf` with `download` and `preventSendBy`, without `render`, on a draft and on an issued invoice; the read-back afterwards | Script | SF6-7 | Q24 |
| S30 | Reminders: on an invoice made overdue - invoice date 20 days back, `timeToPay` 14 - the maintainer sends a first and a second reminder in the UI; the script reads the invoice and the contact's invoices whole after each; the read after the old editor's issue shows `invoiceDate` and `timeToPay` | The maintainer in the UI; script reads | SF6-6, SF6-3 | Q25, Q31 |
| S31 | A part payment, then the rest, booked in the UI: the invoice read after each | The maintainer in the UI; script reads | SF6-3 | Q26 |
| S32 | `GET /Invoice` without a contact filter, by `status`, with `countAll` and `limit`, over two pages | Script | - | Q27 |
| S33 | A second send of an issued invoice through S26's call | Script | - | Q28 |
| G1 | A `calendarView` page of the lesson calendar with its paging link; the selected fields | The maintainer | SF4-1 | |
| G2 | A series: an occurrence, a moved occurrence, the same range read twice | The maintainer | SF4-3 | Q16 |
| G3 | A lesson cancelled late, with its category | The maintainer | SF4-2, SF4-3 | Q9 |
| G4 | A Teams lesson, a phone appointment, an all-day entry, a `Kennenlernen` entry, a title without ` mit ` | The maintainer | SF4-2 | |
| G5 | Lessons in the weeks of both clock changes | The maintainer | SF4-3 | |
| G6 | The answer for a mailbox outside the restriction | The maintainer | SF4-1 | |
| G7 | The token response and an error response, in the documented shape | An agent | SF4-1 | |

SP-SD recorded every S row in one run, `run202611112124164167` (2026-11-11). Each step run starts with the
identity reads (`identity-*`); the rows' fixtures:

| Id | Fixtures | Note |
|---|---|---|
| S1 | `version-03` | |
| S2 | `identity-01`, `-02`, `custom-fields-04`, `discovery-06` | The recorder writes every `sevClient` id as `0`. |
| S3 | `contact-11`, `contact-reads-12`, `-13` | |
| S4 | `custom-fields-04`, `payment-methods-14` | Unused since 2026-11-25 (decision K). |
| S5 | `payment-methods-15` to `-23` | Unused since 2026-11-25 (decision K). |
| S6, S7 | `discovery-05`, `-06` | |
| S8 | `numbers-48`, `-127`, `sequence-144` | |
| S9 | `discovery-07` | |
| S10 | `discovery-08` | |
| S11 | `invoice-24` (refused, before the fix), `invoice-27`, `invoice-variants-37` to `-44`, `-132` to `-139` | |
| S12 | `read-back-28` to `-30` | |
| S13 | `read-back-153` to `-165`, `-195` to `-197` | Sent and paid by the maintainer in the UI. |
| S14, S15 | `pdf-*` (render and download), `read-back-213`, `-218` | The PDFs stay outside the repository; the render's fixture keeps their size, not their content. |
| S16 | `read-back-173`, `-174`, `-200`, `-201` | Edited by the maintainer in the old editor. |
| S17 | `read-back-168`, `-169`, `-190`, `-191`, `deleted-read-186`, `-187` | Cancelled by the maintainer in the UI. |
| S18 | `delete-147`, `-148`, `deleted-read-149`, `-150` | |
| S19 | `rounding-45` to `-47` | |
| S20 | `cut-connection-140`, `-141` | The cut write itself is unrecorded by design; its draft is found by the lookups. |
| S21 | `error-bodies-142`, `-143`, `invoice-24` | |
| S22 | `read-back-28`, `-61`, `-80`, `numbers-129`, `-131`, `read-back-153`, `-158` | |
| S23 | `numbers-127` to `-131`, `read-back-153`, `-158`, `-173`, `-200` | Issued by the maintainer in reverse order. |
| S24 | `delivery-dates-53` to `-58` | |
| S25 | `deleted-read-125`, `-126` | Deleted by the maintainer in the UI. |

The recorder scrubs a text field (`header`, `headText`, `footText`) whole unless it is exactly what the step run
sent, and replaces every value it learned in a scrubbed place wherever it shows up later - in requests and query
parameters too. From the second step run on, the texts and the run tag therefore mostly read `[SCRUBBED]`, also in
drafts no one touched (`numbers-128`, `read-back-80`, `cut-connection-140`). The texts are in the run's log.

The trial lasts 14 days. SF6 and SFP-2 are built on the recorded fixtures and on fault injection, not on a live
trial.

**SF-PAY records nothing new.** Its tests use this run's fixtures for the invoice states - status 100 (the
numbered draft `139163753`, `RE-1003`, in `deleted-read-187`), 200 (`read-back-158`), 750 (`-195`), 1000 with
`paidAmount` (`-163`) and without it - a cancelled original (`-168`) - and the `SR` (`-190`); the `GET /Invoice`
listing's shape (`deleted-read-187`); and the contact with its `customerNumber` (`contact-reads-12`). The listing filtered by `invoiceNumber` is derived from sevDesk's
documentation and kept apart from every recorded run, in `tests/fixtures/sevdesk/documented/`, each file marked
"derived from the documentation, not recorded". Whether the real account answers that filter as documented, the
maintainer's read-only doctor run showed on 2026-12-15 (Q19: it does); it records nothing, and the real account gets
no test object (decision Y). No second trial is needed. _Amended 2026-11-25._

**SP-SD2 records S26 to S33** on a new trial in one run of its own, through the same recorder, scan and rules: every
object it creates carries the run id, every write is sent once, and the address S26 and S33 send to is the
maintainer's own for the run, read from the trial env file's `SPIKE_SEND_TO`, which the maintainer sets and agents
never read, scrubbed from every fixture (to `example.org`) and never
logged. Mails go only to that address: every contact of the run is synthetic. _Added 2026-12-09._

## Success metrics

- In the month in parallel, every draft matches the invoice the maintainer wrote by hand - positions, texts and the
  sum to the cent - or the difference is explained.
- No lesson has two active charges - ever, checked by `uq_lesson_charge_active`, not by a report.
- No draft exists in the real account that the maintainer did not create from a preview.
- No test object, real name, token or account id is in the repository or in a fixture.
- After the cut-over the maintainer bills without the time tracker and without swapping a foot text by hand.
- No lesson that took place disappears from billing without the maintainer seeing it: every vanished appointment of
  a started lesson is in "not confirmed yet" or flagged (decision AF). _Added 2026-12-09._
- Every number a screen of goal 1 shows - amount, sum, count, state - and the cancellation's suggestion (M12) - is an
  answer of the knotum API.
  _Added 2026-12-09._
- Once sending is on, no invoice is sent twice and none without the maintainer's click (decision AK).
  _Added 2026-12-09._

## Requirements

Slice ids follow the arc: `SF` is the knotum API (SkillForge when the arc began), `SP` a spike, `SFP` prepaid. Every
slice is one PR of at most about 400 lines of code ([`README.md`](README.md)); a slice that outgrows that is split
into a stack, with the reason in the PR. A slice without a _Tests that change_ line edits no existing test.

### Must-have (P0)

**Standing criteria** - they hold for every slice and are ticked with the last one:

- [ ] No test, CI job or agent session reaches a live system: the suite passes without network. Only the two trial
      recipes reach the trial, and an agent runs them only after the maintainer's go in the session.
- [ ] The `crm-services` and `crm-api` rows of `tests/test_architecture.py` pass unchanged: the CRM imports
      nothing of `app.services.billing`, `app.api.v1.billing` or `app.integrations`.
- [ ] `app/services/billing/` imports `app.core`, `app.integrations`, `app.services.crm` and itself (architecture
      test, from SF2-2 on) - and `app.services.jobs` from SF4-4 on. _Amended 2026-12-09._
- [ ] No job of billing's sends an invoice, voids a charge or removes a category, and none posts credit but as a
      person's refresh does (M23); its payload holds ids only. _Added 2026-12-09._
- [ ] Every foreign key from `billing` into `core.party` has its row in `EXTERNAL_LINKS`: a test walks the
      metadata (from SF2-1 on), so a new column without a row fails.
- [ ] No real name, e-mail address, token, tenant id or id of a real account in code, tests, fixtures, logs or
      docs; the fixture scan of SF1-3b is green.
- [ ] No name, calendar title, contact id, customer number or token in a log line or an error message.
- [ ] Every route follows the API conventions; `openapi.json` is regenerated, never edited.
- [ ] `just check-all` is green on every slice that touches the database, auth or money, `just check` on the
      others.
- [ ] `ARCHITECTURE.md`, `DATABASE_SCHEMA.md` and `.env.example` change in the slice that changes what they
      describe.

**SF0 - Spec, ADR and roadmap.** _Docs only._

- _Technique:_ this spec as a Draft; [ADR 0010](../decisions/0010-outbound-integrations.md) as `Proposed`, with its
  row in the decisions index; [`PROJECT.md`](../PROJECT.md): the billing arc in the roadmap, lessons out of
  "Later", the two rows of "What the knotum API owns", principle 3, the words, "Where we are".
- _Acceptance criteria:_
  - [x] This spec is on the branch in the shape of [`README.md`](README.md), status Draft; every point that waits
        for a spike or an approval is marked **open** or **pending approval**.
  - [x] ADR 0010 exists and the decisions index lists it; no other ADR changed.
  - [x] `PROJECT.md` names the billing arc with this spec and ADR 0010; principle 3 says why a call to a
        third-party system is not pushing.
  - [x] The four files hold no private path, no real name, no account or tenant id and no plan in hours or dates.
  - [x] `just check` is green.

**SP-CAL - Calendar spike.** _Scripts by agents, run by the maintainer._

- _Technique:_ `scripts/graph/exchange-rbac-calendar.ps1` sets up Exchange "RBAC for Applications" for the Entra app
  `knotum-api`: the service principal pointer, a management scope that filters on the lesson mailbox's
  `ExternalDirectoryObjectId`, the role assignment `Application Calendars.Read`. `-OutOfScopeMailbox` is mandatory,
  and the script verifies both mailboxes with `Test-ServicePrincipalAuthorization`; it is idempotent and can undo
  itself. `scripts/graph/record_calendar.py` declares its own dependencies (`msal`, `httpx`) as script metadata, so
  the project gains none. It reads the lesson calendar with this location's certificate from an env file outside
  the repository and pseudonymises every event in memory - names, ids, and categories unless one is allowlisted
  with `--category` - with a fresh secret week offset per recording. It writes only outside any git work tree and
  prints a summary that is safe to paste. Agents write both scripts and never run them against Microsoft. The
  maintainer runs them once and hands over the redacted summary; an agent builds synthetic fixtures of its shape
  under `tests/fixtures/graph/` once the fixture scan of SF1-3b exists, and the maintainer deletes the recording
  after one comparison.
- _Acceptance criteria:_
  - [x] Both scripts exist; tests on synthetic events show that a fixture and a summary hold no name, address or
        id, and that the recorder refuses an output path inside a git work tree.
  - [x] The maintainer ran the setup: the lesson mailbox is in scope, the other mailbox is not, and the app holds
        no application permission in Entra (the maintainer's statement, in the PR).
  - [x] The recorder's probe of a mailbox outside the restriction was refused (G6).
  - [x] Synthetic fixtures G1 to G7 are in the repository and pass the fixture scan; the maintainer compared G1 to
        G5 with the recording and deleted it.
  - [x] Q9 and Q16 are answered in this spec, and "Verified behavior" says what was run.

**SF1-1 - Integration foundation.**

- _Technique:_ the package `app/integrations/`. `config.py`: `IntegrationMode` (`dry_run` by default, `live`).
  `errors.py`: the integration errors, their own hierarchy and no `DomainError` - `IntegrationRefusedError` with
  `IdentityCheckError`, `IntegrationRejectedError`, `IntegrationUnavailableError`, `UnexpectedResponseError`,
  `OutcomeUnknownError`. `guards.py` and `transport.py`: the guarded `httpx` transport - https only, an exact host
  allowlist per client, no redirects, `retries=0`. The client says per call whether it is a read (GET) or a write
  (POST, PUT, DELETE). Every request writes one `integration_request` log line: method, path template
  (`/Contact/{id}`, never an id), status, duration.
  Under pytest the transport refuses any real network and refuses `live`, unless the contract run is active
  (`KNOTUM_API_CONTRACT_RUN=1`; the gate is in `tests/conftest.py`). Integration settings are nested in `Settings`
  and optional. `httpx` becomes a direct runtime dependency (decision Y). The integration rules live in
  [`app/integrations/AGENTS.md`](../../app/integrations/AGENTS.md).
- _Acceptance criteria:_
  - [x] A request to a host outside the allowlist, over plain http, or following a redirect is refused before a
        connection opens.
  - [x] Under pytest a real connection is refused and `live` is refused, each unless the contract run is active.
  - [x] No request is repeated by the transport, whatever the error.
  - [x] Architecture tests: no module under `app/` imports `httpx`, except the transport module; `app/integrations/`
        imports only `app.core`.
  - [x] The app starts, and `just check` passes, with no integration setting present.
  - [x] `app/integrations/AGENTS.md` exists.

**SF1-2 - sevDesk client.** _Lands as two PRs: SF1-2, the client and its identity check; SF1-2b, the invoice
write (`invoices.py`)._

- _Technique:_ `app/integrations/sevdesk/`: `config.py` (the settings of [Configuration](#configuration)),
  `models.py` (typed, lenient parsing: sevDesk sends numbers as strings), `identity.py`, `invoices.py`,
  `client.py`. A thin, hand-written async client over the guarded transport; base `https://my.sevdesk.de/api/v1`;
  the raw token in the header. **Identity:** `GET /SevClient` - not in the published description; the account id
  is the SevClient's id, and a trial's company name contains `TRIAL`, case-sensitive. No other call leaves before
  this check passed; it fails closed (`IdentityCheckError`). Q7 and S2 confirm the endpoint. **Writes:**
  `saveInvoice` creates a draft; in `dry_run` it returns the planned request and sends nothing, while reads are
  sent. A draft carries amounts as `int` cents and sends them as exact decimal strings. A write is never retried:
  a `4xx` is `IntegrationRejectedError`; a failure in transit, a `5xx` or an unreadable `2xx` is
  `OutcomeUnknownError`.
- _Acceptance criteria:_
  - [x] In `dry_run`, `saveInvoice` returns the planned request and the transport saw no write; a read is sent.
  - [x] A write that fails in transit, gets a `5xx` or an unreadable `2xx` raises `OutcomeUnknownError` and was
        sent exactly once; a `4xx` raises `IntegrationRejectedError`.
  - [x] No call leaves before the identity check passed; a wrong account id and a trial whose company name lacks
        `TRIAL` each fail closed; `SEVDESK__ACCOUNT` defaults to `trial`.
  - [x] Numbers that arrive as strings parse (`"100"`, `"100.00"`); an amount never passes through `float`, in
        either direction.
  - [x] The token appears in no log line, exception message or `repr`.

**SF1-3a - Doctor and contract run.**

- _Technique:_ `app/cli/sevdesk_doctor.py` and the recipe `just sevdesk-doctor trial|live [--discover]`:
  read-only, checks that every configured id exists, prints ids and object kinds only - never a person's name. Its
  `--discover` mode is how the expected account id is first learned: it reads `GET /SevClient`, `GET /SevUser` and
  `GET /ContactCustomFieldSetting`, and prints the `sevClient` ids they report and "TRIAL marker: yes/no". It is
  the one path that reads before an expected id is configured. The live run is the maintainer's, from the
  maintainer's own terminal. The recipe `just contract-sevdesk`: loads `~/.config/knotum/sevdesk-trial.env`
  (`KNOTUM_API_SEVDESK_TRIAL_ENV` overrides the path), sets the contract run, runs `pytest -m contract`. The trial
  recipes refuse in CI, when any `SEVDESK__*` variable is already set in the shell - in any letter case - and an env
  file inside the repository or any other git work tree, symlinks resolved, or with whitespace in its path
  (`scripts/sevdesk_trial_env.sh`); a `401` on the
  identity read skips with "trial expired".
- _Acceptance criteria:_
  - [x] The doctor sends only reads and prints ids and kinds - no name, address or e-mail of a person (test on a
        synthetic response).
  - [x] `--discover` sends exactly its three reads and works without an expected id; without it, no call leaves
        before the identity check.
  - [x] `pytest -m contract` is registered as a marker, deselected by `just check` and `just check-all`, and
        absent from CI.
  - [x] `just contract-sevdesk` refuses in CI and with a `SEVDESK__*` variable already set; without the env file,
        or with a `401` on the identity read, it ends with a skip message and exit code 0.
  - [x] The agent guide says it in these words: agents run the trial recipes only after the maintainer's go in
        the session.

**SF1-3b - Recorder and spike.**

- _Technique:_ `app/integrations/recording.py`: the recorder. Nothing is recorded before the identity check
  passed. It drops the `Authorization` header and cookies; person and company objects - SevClient, SevUser,
  Contact, ContactAddress, CommunicationWay - are scrubbed by allowlist at every depth, so only listed fields
  survive; free text elsewhere, an invoice's address among it, goes unless the run sent exactly that string; a whole
  placeholder (`[%RECHNUNGSNUMMER%]`) stays anywhere; IBANs, e-mail addresses (to `example.org`) and phone numbers
  are replaced. Fixtures go to `tests/fixtures/sevdesk/<run id>/`, and no file is overwritten.
  `tests/test_fixture_scan.py` runs in
  `just check`: token-like strings, an e-mail address outside `example.org`, IBAN patterns, phone numbers, the
  `TRIAL` company marker. `scripts/sevdesk_spike.py` with the recipe `just sevdesk-spike`: trial only, with the
  refusals of `just contract-sevdesk`; it walks the [fixture manifest](#fixture-manifest), never retries a write,
  tags every object it creates with its run id (`run` and 18 digits) in `customerInternalNote`, stops when the
  recorder fails, and its only `DELETE` is S18 - on a draft it read first and found carrying its tag.
- _Acceptance criteria:_
  - [x] The scan fails on each of its five patterns (one bad sample per rule, built in the test) and passes on the
        recorder's output for a response that held all five.
  - [x] A field that is not on the allowlist of a person or company object does not reach a fixture.
  - [x] The recorder writes nothing before the identity check passed.
  - [x] `just sevdesk-spike` refuses `SEVDESK__ACCOUNT=live`, CI, and a `SEVDESK__*` variable already set; the
        agent guide's rule - only after the maintainer's go in the session - names this recipe too.
  - [x] The spike script sends every write once and tags it with the run id; its one `DELETE` targets a draft the
        same run created.

**SF1-3c - The manifest's steps.** _On SF1-3b, before the trial exists, so its 14 days are spent recording._

- _Technique:_ the remaining rows of the [fixture manifest](#fixture-manifest) as steps of
  `scripts/sevdesk_spike.py`: S3 (`contact-reads`), S5 (`payment-methods`: two more contacts with a payment method
  each, the run's first without), the S11 variants (`invoice-variants`: several lessons, several children, the
  transfer foot text, a top-up, and for Q5 a position with a part and no name, whose refusal is Q5's answer; each
  lesson with a description in the form of `POSITION_DESCRIPTION`, the top-up's open; the part from `discovery`
  unless `--part-id` names one), S15 (`--head-text` and `--foot-text`, on every draft: `HEAD_TEXT` and
  `FOOT_PAYPAL` line by line as written here, `<br>` and line break included, with placeholders, also in a link
  target with `re=` and `&betrag=`), S19 (`rounding`: quarter, three quarters and one and a half hours at three
  rates, against the local sum), S20 (`cut-connection`: the spike's transport drops the answer of one
  `saveInvoice` after it went out, then the lookups by reference and the contact's drafts), S21 (`error-bodies`: a
  draft without contact, a wrong token), S23 (`numbers`: two drafts back to back with numbers from S8), S24
  (`delivery-dates`, in the year before the invoice date - decision L) and the read of S25 (`deleted-read`). The
  spike reads the listings of Q18 raw with `countAll` and reports whether `total` came back, so an open answer never
  stops the walk; `discovery` prints the placeholders with their values. A row the maintainer completes in the
  trial's UI stays manual: the script reads afterwards, in a step run on its own (`--run-id`, `--step`), never in
  the walk. The write rules of SF1-3b hold for every new step, and a write whose exchange could not be recorded
  stops the run before the next call.
- _Tests that change:_ in `tests/integrations/sevdesk/test_sevdesk_spike.py`, the `trial` fixture gains routes and
  the walk of SF1-3b more steps:
  `test_a_full_walk_creates_tagged_objects_records_everything_and_saves_the_pdf` counts the new writes and texts
  and one write the cut connection leaves unrecorded; `test_a_single_step_runs_alone`,
  `test_delete_reads_first_and_deletes_only_a_draft_of_this_run` and
  `test_delete_of_this_runs_draft_reads_it_then_deletes_it` see the `GET /SevUser` read after the identity check
  and the raw listing of read-back; `test_a_failure_to_record_stops_the_walk` collides with that read;
  `test_a_write_with_an_unknown_outcome_is_not_retried_and_stops_the_walk` finds more writes before the failing
  one.
- _Acceptance criteria:_
  - [x] Every new write is sent once and carries the run id - a contact in its name, a draft in
        `customerInternalNote` - and the walk's fixtures pass the scan.
  - [x] The cut connection leaves its write unknown, sends it once, and is followed by reads only.
  - [x] A step that reads what the maintainer did in the UI is no part of the walk.

**SP-SD - sevDesk spike and freeze.** _After SF1-3c; the trial runs 14 days._

- _Technique:_ the maintainer creates the trial and its env file - the expected account id comes from
  `just sevdesk-doctor trial --discover`. The trial holds synthetic data only: a company name that contains `TRIAL`,
  § 19, a payment term of 14 days, the custom field "Zahlungsverfahren" with its two values and a public example
  IBAN. After the maintainer's go in the session, an agent runs `just sevdesk-spike`, records the manifest and
  writes the answers into this spec; the maintainer does the manifest's UI steps (send, edit, cancel, issue,
  delete a draft) in the trial. What only the real account can show - the raw templates, a top-up invoice of
  today, the ids - the maintainer reads in person (`just sevdesk-doctor live`) and passes on without
  personal data. Then the spec is frozen: open questions move to
  [Decided](#decided-formerly-open-questions), every proposal becomes a
  decision or is replaced, the status becomes `Accepted`, and so does ADR 0010's status line - with ADR 0006's
  status line gaining "amended by 0010".
- _Acceptance criteria:_
  - [x] Every row S1 to S25 has a scrubbed fixture, or a written reason why it could not be recorded; the scan is
        green.
  - [x] Every created object carries the run id, and the script's log shows one request per write.
  - [x] Q1 to Q8, Q10 to Q15, Q17 and Q18 are answered, each naming its fixture.
  - [x] Trial and real account both report bookkeeping system 2.0.
  - [x] Every **pending approval** in [Family-visible texts](#family-visible-texts), every row of
        [Approved by the maintainer](#approved-by-the-maintainer) and every item of
        [For the maintainer](#for-the-maintainer) is approved, deferred or replaced by the maintainer, in the session.
  - [x] The status block says `Accepted`, ADR 0010 says `Accepted`, and no criterion below rests on an open point.

**SF2-1 - Lesson and rate schema.** _Needs PD3 and PD9._

- _Technique:_ the model package `app/core/db/models/billing/` (schema `billing`; `get_schemata` makes
  `migrations/env.py` create it) with `Lesson` and `Rate`; revision `0015`, enum types dropped on downgrade;
  `Scope.BILLING_READ` and `Scope.BILLING_WRITE`, both in `ROLE_SCOPES` for the admin role and not in
  `VOUCHED_SCOPES` (PD8); `BILLING__DEFAULT_RATE_CENTS_PER_HOUR`; `AGENTS.md`'s schema list gains `billing`.
  **The delete guard**, under the CRM's conventions: an `EXTERNAL_LINKS` row is `(kind, model, still_linked)`
  today and `_external_link_kinds` matches `model.party_id`. Billing tables reference the party through
  `student_party_id` and `payer_party_id`, so from this slice on a row names its column
  (`SevdeskContact.party_id`, `Lesson.student_party_id`, `Rate.student_party_id`), and a test walks the metadata
  for billing columns without a row. `PartyInUseError`'s client-visible detail speaks of "external systems"; it
  becomes "Party is still in use", followed by the kinds, and the code stays `party_in_use`. The class's
  docstring, the comment on `EXTERNAL_LINKS` and the comment in `delete_party` - every foreign key into
  `core.party` cascades - are corrected: billing's are `RESTRICT`, and the guard is what answers before the
  database does. [`crm-api.md`](crm-api.md) gets an **Amended** line: decision K and the `PartyInUseError` row of
  its error catalog.
- _Tests that change:_ the admin role's scope set in `tests/auth/test_roles.py`;
  `test_seed_default_scopes_is_idempotent` in `tests/db/test_auth_service.py`;
  `test_the_models_define_the_five_schemas` in `tests/db/models/test_schemata.py`; `_APPLICATION_SCHEMAS` in
  `tests/db/test_migration_apply.py`; `LINKS` and the detail text in
  `tests/db/crm/test_crm_party_delete_api.py`; `PARTY_IN_USE` in `tests/api/test_crm_error_contract.py`.
- _Acceptance criteria:_
  - [x] Upgrade, downgrade by one and upgrade again pass in `tests/db/test_migration_apply.py`.
  - [x] The database refuses a rate not divisible by 4 and a lesson's minutes not divisible by 15
        (`ck_rate_quarter_hour_cents`, `ck_lesson_quarter_hour_minutes`).
  - [x] Deleting a party that has a lesson or a rate answers `409 party_in_use` and names the kind; no path reaches
        the database's `RESTRICT` as a 500.
  - [x] The existing link kinds answer as before, apart from the detail's first words.
  - [x] A token from the Discord exchange never carries a billing scope.

**SF2-2 - Lessons.**

- _Technique:_ `app/services/billing/lessons.py` (function modules, `session` first, no commit - the CRM's shape),
  `app/api/v1/billing/` with router, `lessons.py`, `params.py`, `schemas.py`; the lesson routes of the
  [route map](#route-map); the statuses of [A lesson's life](#a-lessons-life); the billing architecture test
  (pattern: `tests/api/test_crm_architecture.py`) and error-contract test (pattern:
  `tests/api/test_crm_error_contract.py`).
- _Tests that change:_ `test_the_bot_api_is_gone` in `tests/api/test_openapi_contract.py`: the areas and tags gain
  `billing`; in the same file `OPERATION_ID_PATTERN` gains the `billing` prefix.
- _Acceptance criteria:_
  - [x] A tick sets `held` and `billable`; a `cancelled` lesson is billable only after the maintainer said so;
        `billable` on a `planned` or `not_held` lesson is `lesson_not_billable`, and moving a
        billable lesson to `planned` or `not_held` clears the flag (`ck_lesson_billable_status` holds in the
        database).
  - [x] Minutes not divisible by 15 are a `422`; a second lesson of one student at one start is
        `lesson_already_exists`.
  - [x] The list filters by Berlin days: a lesson late in the evening belongs to its Berlin day, in summer and in
        winter time and in the nights of both clock changes.
  - [x] No route deletes a lesson.
  - [x] The error-contract test pins every route's errors.

**SF2-3 - Rates and demo data.**

- _Technique:_ `app/services/billing/rates.py` and the rate routes; `just seed-demo` (`app/cli/seed_demo.py`):
  synthetic families, students, payers, rates and lessons for local screens. It runs only against a local
  database: the host is `localhost` or a loopback address; any other name is refused. _(Amended 2026-12-12: a
  single-label name such as a compose service no longer passes - it may as well be a tailnet machine; the check
  moved to `app/core/db/local_host.py`, where an agent session's database connections use it too.)_ `AGENTS.md`
  names the recipe among the commands that need a local database.
- _Tests that change:_ the registries of the billing route tests gain the rate routes: `PATH_VALUES` in
  `tests/api/test_billing_auth.py`; the endpoint list of `test_the_billing_endpoints_carry_no_boilerplate` in
  `tests/api/test_billing_architecture.py`; in `tests/api/test_billing_error_contract.py`, `ENDPOINTS`,
  `EXPECTATIONS` and `CATALOG` gain the rate routes and `RateNotFoundError`, and
  `test_every_pinned_error_is_documented_on_its_route` and `test_no_route_documents_a_domain_error_that_is_not_pinned`
  also walk the new `CRM_EXPECTATIONS` - the CRM's `party_not_found` on the rate routes.
- _Acceptance criteria:_
  - [x] Setting a rate twice for the same day changes nothing; a rate that breaks rule G is
        `rate_not_quarter_hour`.
  - [x] Deleting a rate changes no stored charge (test from SF5-3 on).
  - [x] `just seed-demo` writes synthetic data only and can run twice.
  - [x] It accepts `localhost`, a loopback address and a compose host name, and refuses a fully qualified host
        name (one test each).

**SF3-1 - Payer and sevDesk contact.** _Needs PD1._

- _Technique:_ `resolve_payer` in a new `app/services/crm/payers.py` - a CRM read under the CRM's conventions,
  importing only `app.core` and the CRM. In billing: `app/services/billing/payers.py` stores the payer on a lesson
  when it becomes billable - ticked, or a late cancellation marked billable - resolves it afresh on request
  (`resolve-payer`), is the one writer of `ext.sevdesk_contact`,
  and keeps `billing.manual_payer` (PD5); the payer routes; one revision; `Lesson.payer_party_id` and
  `ManualPayer.party_id` join `EXTERNAL_LINKS`.
- _Tests that change:_ `NOT_AGGREGATE_WRITES` in `tests/db/crm/test_crm_write_services.py` gains `resolve_payer`;
  `LINKS` in `tests/db/crm/test_crm_party_delete_api.py` gains `manual_payer` - a `lesson_payer` row names its party
  in `payer_party_id`, not `party_id`, so it gets a test of its own in the same file. The registries of the billing
  route tests gain the payer routes: the endpoint list of `test_the_billing_endpoints_carry_no_boilerplate` in
  `tests/api/test_billing_architecture.py`; in `tests/api/test_billing_error_contract.py`, `ENDPOINTS`,
  `EXPECTATIONS`, `CRM_EXPECTATIONS` and `CATALOG` gain the payer routes and `SevdeskContactAlreadyLinkedError`.
  `test_the_billing_party_references_are_lesson_and_rate_and_restrict` in `tests/db/models/test_billing_models.py`
  gains `lesson.payer_party_id` and `manual_payer.party_id`.
- _Acceptance criteria:_
  - [x] No `pays_for`: the student. One: that party, a company included. Two: ambiguous.
  - [x] A lesson gets its payer when it becomes billable: by a tick, and by a late cancellation marked billable.
  - [x] A billable lesson keeps its payer when `pays_for` changes afterwards; becoming billable again, or
        `resolve-payer`, resolves afresh.
  - [x] Only `app/services/billing/payers.py` writes `ext.sevdesk_contact` (architecture test).
  - [x] A contact already linked to another party, or a second contact for one party, is
        `sevdesk_contact_already_linked`.

**SF3-2 - Backfill.**

- _Technique:_ `just billing-backfill <file>` (`app/cli/billing_backfill.py`) reads a mapping CSV the maintainer
  confirmed - student, payer, sevDesk contact id, own rate with its day, billed by hand - from outside the
  repository and applies it through the services: `pays_for` through the CRM's relation service, the contact link,
  the rate, the marker. It is a data step: the maintainer runs it, an agent sees counts and the rates' span. Every
  run - the dry run and `--apply` - prints, before anything is written, the smallest and the largest rate of the
  file in euros per hour: rule G cannot catch euros typed as cents (`32`). The file's columns:
  `student_party_id`, `payer_party_id`, `sevdesk_contact_id`, `manual_billing`, `rate_cents_per_hour`,
  `rate_valid_from` - parties by id, never by name; the module docstring holds the format.
- _Acceptance criteria:_
  - [x] Without `--apply` nothing is written; with it, a second run changes nothing.
  - [x] One bad row - an unknown party, a rate against rule G, a second payer - rejects the whole file before the
        first write.
  - [x] The output holds counts and row numbers, never a name or a contact id.
  - [x] A path inside the repository is refused.

**SF4-1 - Calendar client.** _After SP-CAL. M5 is approved: `pyjwt[crypto]` joins the runtime dependencies here._

- _Technique:_ a Graph client in `app/integrations/` over the guarded transport, with an allowlist of the Microsoft
  login host and the Graph host; a token for the app with this location's certificate, read from the PEM settings
  ([M5](#for-the-maintainer)); `calendarView` of the configured calendar with the fields of G1, paged by
  `@odata.nextLink`, times in UTC. The token request is a POST that changes nothing; the client declares it a read.
  The identity check: before any calendar read the client reads the mailbox's calendars
  (`GET /users/{mailbox}/calendars?$select=id,name,owner`) - the app holds Exchange RBAC for one mailbox and no
  directory permission, so it cannot read the mailbox itself - and finds the one named `GRAPH__CALENDAR_NAME`; if
  that calendar is missing, has no owner or its `owner.address` is not `GRAPH__MAILBOX`, or the read fails, it
  refuses to work (`IdentityCheckError`).
- _Tests that change:_ `CORE_TO_INTEGRATIONS` in `tests/integrations/test_integrations_architecture.py` gains
  `app.integrations.graph.config`, so that `Settings` can nest `GraphSettings`.
- _Acceptance criteria:_
  - [x] Every test runs through a mocked transport: on fixtures G1 to G7, and on an answer built in the test where
        no fixture holds the case - a `429`, a `5xx`, a body that is no JSON or does not parse, an unusable token,
        a transport error.
  - [x] Paging reads to the end; a `429` is repeated as `Retry-After` says, within a total deadline per read, a
        `403` is not.
  - [x] Only the fields of G1 are requested.
  - [x] No calendar read leaves before the identity check passed; a calendar owned by another address and a
        missing calendar each fail closed.
  - [x] Certificate, key and token appear in no log line or exception.

**SF4-2 - Title rules, matching, aliases.**

- _Technique:_ `app/services/billing/calendar_rules.py`, pure: the table, the match tokens and the matching of
  [Calendar import](#calendar-import); `billing.calendar_alias` with its revision and routes;
  `CalendarAlias.student_party_id` joins `EXTERNAL_LINKS`.
- _Tests that change:_ `BILLING_ROWS` in `tests/db/crm/test_crm_party_delete_api.py` gains `calendar_alias` - the
  alias names its party in `student_party_id`, as the other billing rows do, not in `party_id` as `LINKS` expects.
  The registries of the billing route tests gain the alias routes: `PATH_VALUES` in `tests/api/test_billing_auth.py`
  gains `alias_id`; the endpoint list of `test_the_billing_endpoints_carry_no_boilerplate` in
  `tests/api/test_billing_architecture.py`; in `tests/api/test_billing_error_contract.py`, `ENDPOINTS`,
  `EXPECTATIONS` and `CATALOG` gain the alias routes, `CalendarAliasNotFoundError` and
  `CalendarAliasAlreadyExistsError`. `test_the_billing_party_references_are_lesson_and_rate_and_restrict` in
  `tests/db/models/test_billing_models.py` gains `calendar_alias.student_party_id`.
- _Acceptance criteria:_
  - [x] One test per row of the table, on synthetic titles: a Teams lesson is kept; phone, all-day, `Kennenlernen`
        and a title without ` mit ` propose no lesson.
  - [x] Matching: exact; the one student whose tokens contain the name's tokens; several candidates are ambiguous;
        an alias wins.
  - [x] The module imports no session, no integration and reads no clock (architecture test).

**SF4-3 - Calendar import.** _Needs PD13._

- _Technique:_ `billing.calendar_event` with its revision; `import_calendar` in
  `app/services/billing/calendar.py`; the calendar routes; what is kept of a name follows PD13. `UpstreamError` in
  `app/core/errors.py` with its 502 in `STATUS_BY_ERROR` lands here, not with SF5-4: `CalendarUnavailableError` is
  the first class of the category, and the import is the first route that reads another system.
- _Tests that change:_ `tests/test_errors.py` and `tests/api/test_common_errors.py`, only where they list the
  categories, to add the fourth. The registries of the billing route tests gain the calendar routes: `PATH_VALUES`
  in `tests/api/test_billing_auth.py` gains `event_id`; the endpoint list of
  `test_the_billing_endpoints_carry_no_boilerplate` in `tests/api/test_billing_architecture.py`; in
  `tests/api/test_billing_error_contract.py`, `ENDPOINTS`, `EXPECTATIONS` and `CATALOG` gain the calendar routes,
  `CalendarEventNotFoundError`, `CalendarEventAlreadyAssignedError` and `CalendarUnavailableError`.
- _Acceptance criteria:_
  - [x] Importing a range twice changes no row.
  - [x] A ticked or charged lesson is never changed or removed: a moved, shortened or vanished appointment sets
        `changed` (one test each).
  - [x] A `planned` lesson nobody touched follows its appointment: moved, or removed.
  - [x] A late cancellation becomes a `cancelled` lesson that is not billable (G3).
  - [x] Lessons in the weeks of both clock changes land on the right Berlin day and time (G5).
  - [x] `title_name` is stored and cleared as PD13 says, and old unassigned occurrences are deleted (one test per
        rule).
  - [x] The import answers with counts only.

**SF5-1 - Scenarios and golden fixtures.** _After the freeze. Own PR, no code under `app/`._

- _Technique:_ `tests/billing/scenarios/`, a new test area that `AGENTS.md`'s table gains. Each scenario is
  synthetic input (lessons, rates, payer) and the expected invoice worked out by hand: positions, descriptions,
  quantities, prices, amounts, texts, dates, total, and the planned `saveInvoice` request. The set: one lesson;
  45 and 90 minutes; several lessons of one child with a delivery
  range; two children with different rates on one invoice; a rate change between two lessons; a lesson's own rate,
  0 included; a billable cancellation; lessons around midnight and both clock changes; a total of 1,000 EUR or
  more.
- _Tests:_ BIL-46.
- _Acceptance criteria:_
  - [x] The scenarios load and validate against their schema; no expected value was produced by code of this arc.
  - [ ] The maintainer signed the scenarios off, in the session; the PR says so.

**SF5-2 - Texts and pure builders.**

- _Technique:_ `app/services/billing/texts.py` (the one home of family-visible German text), `money.py`
  (`amount_cents`, `quantity`), `builder.py` (`resolve_rate`, `position_description`,
  `build_invoice` returning a frozen `PlannedInvoice`). [`app/services/billing/AGENTS.md`](../../app/services/billing/AGENTS.md)
  carries the [money rules](#money-rules) verbatim.
- _Tests that change:_ `tests/test_architecture.py`: the purity table gains rows for the new pure modules, and
  `test_the_payment_request_lookup_holds_no_float` becomes `test_a_money_module_holds_no_float`, one row per money
  module - no scenario or golden file. _Slip corrected with SF5-2 (2026-12-16): the line said "none"._
- _Tests:_ BIL-46, BIL-16, OPS-4.
- _Acceptance criteria:_
  - [x] Every scenario of SF5-1 passes exactly.
  - [x] `test_texts_match_the_spec`: every constant of `texts.py` equals its named block in this spec.
  - [x] Architecture tests: no `float` in `money.py` and `builder.py` (no float literal, no `float(`, no `/` on an
        amount); the builders import no session and no integration and read no clock.
  - [x] For every duration from 15 to 600 minutes and every rate divisible by 4, `amount_cents` equals quantity
        times price.
  - [x] `texts.py` holds one foot text and no link, and no constant names a payment method (decision K).
  - [ ] The PR names its mutation probes - the order of rate resolution, the first-name rule, the Berlin
        conversion - and the reviewing session ran them again.

**SF5-3 - Charges and open lessons.**

- _Technique:_ `Invoice` and `LessonCharge` with their revision; `route_lesson`; `GET /billable-lessons` in
  `app/services/billing/invoices.py`; `LessonChargedError` on lesson edits; `Invoice.payer_party_id` and
  `LessonCharge.student_party_id` join `EXTERNAL_LINKS`.
- _Tests that change:_ `LINKS` in `tests/db/crm/test_crm_party_delete_api.py` gains `invoice` and `lesson_charge`.
- _Tests:_ BIL-6, BIL-10, BIL-47, MIG-1 to MIG-4. _BIL-47 added with the slice: the open lessons and
  `lesson_charged` had no contract row._
- _Acceptance criteria:_
  - [x] A second active charge for one lesson violates `uq_lesson_charge_active`; a voided charge frees the lesson.
  - [x] Every open lesson appears in `GET /billable-lessons` exactly once, with its route (`invoice` or `manual`).
  - [x] A lesson with an active charge on an invoice cannot be edited (`lesson_charged`).
  - [x] A lesson that has a charge - a voided one included - is never deleted: the import leaves it, and the
        database refuses (`ON DELETE RESTRICT`).
  - [x] The database refuses a charge whose minutes or rate break rule G (decided 2026-12-21).

**SF5-4 - Preview.** _Needs PD6._

- _Technique:_ `POST /invoices/preview`: blockers, fingerprint (PD2), `SEVDESK__PART_IDS`; no payment method
  (decision K). The one place the sevDesk client is
  injected into the billing services, and the mode `fake` with its fake client
  ([sevDesk in `dry_run` and without a token](#sevdesk-in-dry_run-and-without-a-token)); `just seed-demo` links its
  payers to the fake's contacts. The sevDesk mapping of [Errors from an integration](#errors-from-an-integration);
  `UpstreamError` itself came with SF4-3.
- _Tests that change:_ `_required_scope` in `tests/api/test_billing_auth.py`, which maps every route but a `GET` to
  `billing:write`, learns the preview - a `POST` under `billing:read`. The registries of the billing route tests gain
  the preview: the endpoint list of `test_the_billing_endpoints_carry_no_boilerplate` in
  `tests/api/test_billing_architecture.py`; `ENDPOINTS`, `EXPECTATIONS` and `CATALOG` in
  `tests/api/test_billing_error_contract.py` with its errors. _Built (2026-12-16) on the files of B2 and B6: the
  preview's row and its `SCOPE_EXCEPTIONS` entry in `tests/api/test_route_contract.py`, `preview.py` in the money-module
  row of `tests/test_architecture.py`._
- _Tests:_ BIL-48. _Added with the slice: the preview had no contract row._
- _Acceptance criteria:_
  - [x] The preview changes no row. The same state gives the same fingerprint; a changed rate, duration, payer or
        part name gives another.
  - [x] Every blocker of the closed list is reported, several at once (one test per code); `payer_changed` is
        reported as a warning and blocks nothing; a kept payer and a re-resolved one give different fingerprints.
        _`prepaid_payer` is in the list and the schema, but nothing raises it before SFP-1a brings the credit
        accounts; its test is SFP-1a's ("A prepaid lesson is never in an invoice preview"), a row of the blocker
        table since 2026-12-17._
  - [x] Lessons of two payers are `mixed_payers`.
  - [x] A failed read is `502 sevdesk_unavailable`, a refusal `502 sevdesk_refused`; neither stores anything, and
        no endpoint catches an integration error (architecture test).
  - [x] The fake client is used only with `SEVDESK__MODE=fake`; that mode is refused with `SEVDESK__ACCOUNT=live`;
        without a token and without it, a sevDesk call is `sevdesk_refused` and nothing is stored (one test each).

**SF6-1 - Create the draft.**

- _Technique:_ `POST /invoices` as in [Pricing, charges and invoices](#pricing-charges-and-invoices): fingerprint,
  pending row and charges, commit, one call, outcome, read-back; `GET /invoices...`. The billing services never
  set `customer_internal_note` (decision R) and send each position's frozen part name (PD4). `invoice_positions` in
  the sevDesk client reads with `limit=1000` instead of `countAll`, which `getPositions` ignores (Q18), and refuses
  a listing as long as the limit; read-back and refresh compare the positions' sum with `sumGross` (amended
  2026-12-24, #493; was `sumNet`), and the invoice's `sumNet` with `total_cents` as well _(decided 2026-12-25, #493)_. The
  client's module docstring no longer speaks of validation errors as `500` (Q14).
  The client reads an error's message from both recorded shapes (`{"error": {"message"}}` and the `401`'s `{"message"}`, S21). The create
  service takes the `Database`, not the request's `DBSession`, and opens two short sessions; the billing architecture test names
  this route as the one that may.
- _Tests that change:_ none - and no scenario or golden file. _Built (2026-12-17): the client's row "invoice
  positions" in `tests/integrations/sevdesk/test_sevdesk_client.py` expects Q18's one read with `limit=1000`, and the
  stubbed app of the route tests stubs the `Database` as it stubs the session; the create's row and its
  `REFUSED_BODIES` entry join `tests/api/test_route_contract.py`, and `test_architecture.py` names the create as the
  one billing endpoint that takes the `Database` (`OWN_SESSIONS`). After the review (2026-12-17) the create refuses,
  before anything is stored, a missing `SEVDESK__HOUR_UNIT_ID` or `SEVDESK__CONTACT_PERSON_ID` and the fake client on
  a database that is not local (`sevdesk_refused`), and a `201` carries a `Location` header._
- _Tests:_ BIL-50, and BIL-46's request. _Added with the slice: the create had no contract row._
- _Acceptance criteria:_
  - [x] The pending row and its charges are committed before the transport sees the request (a second session
        reads them inside the mocked call).
  - [x] The outcome is stored only on a row that is still `pending`: a row a reconcile already resolved keeps its
        state.
  - [x] `saveInvoice` is sent exactly once per create: on success, on an error and on a lost connection.
  - [x] `failed` only on proof: a `4xx` or a refusal before sending. A lost connection, a `5xx` and an unreadable
        `2xx` give `unknown` and keep the charges (one test each).
  - [x] Two creates for one lesson at the same time: one wins, the other is `lesson_charged` before any call.
        _The create locks its lessons before it repeats the preview, so a lesson charged before the create is
        `lesson_charged` too; `invoice_blocked` answers the other blockers._
  - [x] An outdated fingerprint is `preview_outdated`: nothing stored, nothing sent.
  - [x] The request equals each scenario's planned request (SF5-1). _The scenarios' order, delivery
        date and quantity form are decided (2026-12-21, #450)._
  - [x] The read-back sum, gross and net _(decided 2026-12-25, #493)_, equals the local total to the cent; a
        difference sets `drift` (S19), and so do fewer
        positions than submitted, also with equal sums _(decided 2026-12-21)_, and more. _A read-back that
        fails sets `drift` as well: the sum is not proven (money rule 10)._
  - [x] In `dry_run` the answer is `200` with a `PlannedDraft`; nothing is stored and nothing is sent (PD10).
  - [x] Mutation probes: without the commit before the call, with a retry, and with every non-`2xx` treated as
        `failed`, a named test fails.

**SF6-2 - Reconcile, refresh, cancel.**

- _Technique:_ the four invoice actions of the [route map](#route-map) and the transitions of
  [Invoice states](#invoice-states). _Amended 2026-12-09:_ `Invoice` in `app/integrations/sevdesk/models.py` gains
  `origin` and - unless SF-PAY landed first - the type (`invoiceType`), which `mark-cancelled` reads; it has neither
  today. _Built (2026-12-17): `invoice_actions.py`; SF-PAY had added `invoiceType`, this slice adds `origin`, `create`
  (`created`) and a position's `text`; the client lists a contact's invoices (`contact_invoices`) and `get_invoice`
  answers `None` only for a `404`; the refresh answers its `differences` (`sum`, `positions`); the age guard
  is `RECONCILE_GRACE` for a `pending` and `UNKNOWN_RECONCILE_GRACE` for an `unknown` row (see
  [Invoice states](#invoice-states)). No migration._
- _Tests:_ BIL-20, BIL-51. _Added with the slice: the actions had no contract row._
- _Acceptance criteria:_
  - [x] Reconcile: exactly one matching candidate, its gross and net sums included _(decided 2026-12-25, #493)_ -
        `created`; no candidate in a complete listing - `failed`,
        charges voided; several matches, a candidate that differs, an incomplete listing or a failed read -
        unchanged (S20, one test each). `find_invoices` and its `customerInternalNote` filter leave the sevDesk
        client. _A failed or incomplete read answers `502 sevdesk_unavailable`._
  - [x] Two `unknown` invoices of one contact with equal quantities and prices but different lesson days never bind
        to the same draft: the description decides. One match among several candidates is `created`.
  - [x] Reconcile and `mark-cancelled` read the contact frozen on the invoice; relinking the payer changes neither.
  - [x] Reconcile refuses a `pending` row younger than the create's four sevDesk calls at the transport's timeout,
        plus one minute, and an `unknown` row younger than 15 minutes (`invoice_reconcile_too_early`;
        decided 2026-12-21).
  - [x] Refresh never changes a charge - not on a `404`, a `401` or a `5xx` (one test each).
  - [x] Refresh sets `drift` when positions or a sum, gross or net _(decided 2026-12-25, #493)_, differ, and names
        the difference (S16).
  - [x] No route changes the charges or the snapshot of an issued invoice, except `mark-cancelled`.
  - [x] `discard` voids only after sevDesk answered that the draft does not exist (S25); a draft that still exists
        is `invoice_state`, a failed read is a `502`, and neither changes a charge.
  - [x] `discard` on an issued invoice is `invoice_state`, whatever sevDesk says.
  - [x] `mark-cancelled` voids only when the frozen contact's complete invoice list holds an `SR` whose `origin` is
        the invoice and whose `sumGross` negates its sum exactly (S17; amended 2026-12-24, #493; was `sumNet`);
        status 1000 without one, or a partial `SR`, is `invoice_state`; a failed or incomplete read changes nothing.
        _Exactly one `SR` naming the invoice: an exact one beside a partial one is `invoice_state` too._
  - [x] The sevDesk client offers no call that sends, enshrines, cancels, books or deletes (architecture test).
        _Amended 2026-12-09: from SF6-8 the test allows exactly one more write, the send call SP-SD2 chose, used
        only by the send service; cancel, book, remind and delete stay refused (decision B as superseded by the
        maintainer's deliberate change)._

**SF7 - Release and production.** _The maintainer's steps; agents write the runbook._

- _Technique:_ a section "Operating" in this spec: billing a lesson, what `unknown`, `failed` and `drift` mean and
  what to do, a new sevDesk token, a new certificate, the cut-over list. Agents change nothing on the deploy
  side, neither `compose.yml` nor a secret: the PR lists under "For the maintainer" what production needs. That is
  the sevDesk settings with the ids from the doctor, the Graph certificate and key as PEM secrets, and
  `billing:read` and `billing:write` as delegated grants of the login clients - the portal's backend-for-frontend
  and, once SF-CLI is built (deferred, M26), the command-line stage (`just bootstrap-client`). The maintainer sets
  it, runs the doctor on the real account, ships the release and creates the first real draft in person.
- _Acceptance criteria:_
  - [ ] "Operating" exists and names every state a draft can be left in.
  - [ ] `.env.example` lists every setting of [Configuration](#configuration) without a real value.
  - [ ] The maintainer confirmed: the production database has moved, the configuration is set, the doctor is green
        on the real account, `/health` reports the released version.
  - [ ] The maintainer created the first real draft and checked it in sevDesk: title, texts, the layout with
        GiroCode and PayPal link, the account's letterpaper, sum; a refresh after saving it in the old editor
        shows no drift.

**SF-CLI - Command-line stage.** _After SF7. Deferred, as M26 decides it (approved 2026-12-13, as proposed): the
admin app reads the same routes. Amended 2026-12-13: was "After SF7, before the admin screens."_

- _Technique:_ `just billing-drafts` (`scripts/billing_cli.py`), a client of the billing API with a person's token
  (PD11): it imports the calendar for a range, applies a correction file - ticks, cancellations made billable,
  corrected minutes, lessons added by hand - through the lesson routes, prints the preview of the open lessons and,
  with `--create`, creates the drafts: one per lesson, or one per group the file names. Against production only
  the maintainer runs it.
- _Acceptance criteria:_
  - [ ] It uses only routes of the [route map](#route-map) and the token endpoint; it imports nothing from `app/`.
  - [ ] Without `--create` it creates nothing. With it, a create is sent once; `unknown` is printed with the hint to
        reconcile.
  - [ ] A correction row that matches no lesson stops the run before the first change.
  - [ ] Password and client secret come from a prompt or the environment, never from an argument, and are never
        printed.
  - [ ] A test runs it end to end against the app in-process with demo data and `SEVDESK__MODE=fake`.

**SF1-4 - Drop the payment-method reads.** _Added 2026-11-25 with decision K; the first slice of SF-PAY's stack._

- _Technique:_ decision K leaves nothing to read about a payment method. `payment_method_field_setting_id` leaves
  `SevdeskSettings` (`app/integrations/sevdesk/config.py`) and `SEVDESK__PAYMENT_METHOD_FIELD_SETTING_ID` leaves
  `.env.example`; `configured_ids` in `app/cli/sevdesk_doctor.py` loses its payment-method check. `SevdeskClient`
  loses `custom_field_settings`, `get_custom_field_setting`, `contact_custom_fields` and
  `find_contacts_by_custom_field`, and `models.py` loses `ContactCustomField`. `SevdeskClient.discover` keeps its read
  of `GET /ContactCustomFieldSetting`, and with it `CustomFieldSetting`: it compares account ids (S2, Q7), not a
  payment method. `scripts/sevdesk_spike.py` loses the steps `custom-fields` and `payment-methods` and
  `PAYMENT_METHODS`, and `FOOT_TRANSFER`, `_FOOT_REST`, `FOOT_TEXT_DOCUMENT_NUMBER`, `PAY_LINK`,
  `PAY_LINK_DOCUMENT_NUMBER` and the variants "the transfer foot text" and "pay link" that send them; its S15 texts
  `HEAD_TEXT` and `FOOT_TEXT` follow this spec since the amendment of 2026-11-25. `PAYMENT_METHODS` leaves
  `app/integrations/recording.py`. The recorded fixtures of S4 and S5 stay as recorded.
- _Tests that change:_ in `tests/integrations/sevdesk/test_sevdesk_client.py`, `test_the_configuration_reads`,
  `test_contacts_by_custom_field_send_the_field_and_value`, `test_custom_fields_of_another_contact_are_dropped`,
  `test_a_reference_typed_as_a_list_of_one_is_accepted` and `test_no_id_appears_in_a_log_line_or_an_error_message`;
  the `settings` fixture in `tests/integrations/sevdesk/conftest.py`; the `configured` fixture and
  `test_a_complete_configuration_passes_without_printing_personal_data` in `test_sevdesk_doctor.py`; `clean_env`,
  `test_the_variables_are_read_under_their_prefix` and `test_an_empty_variable_means_unset` in
  `test_sevdesk_settings.py`; in `test_sevdesk_spike.py` the `trial` fixture,
  `test_a_full_walk_creates_tagged_objects_records_everything_and_saves_the_pdf`,
  `test_the_manifest_steps_report_what_the_rows_ask`, `test_a_failure_to_record_a_write_stops_before_the_next_call`
  and `test_a_failure_to_record_a_read_sends_no_write_after_it`; `test_payment_methods_and_configuration_names_stay`,
  `test_nothing_is_learned_from_what_the_run_sent` and `test_a_text_the_run_sent_stays_and_any_other_goes` in
  `tests/integrations/test_integration_recording.py`; `test_the_reads_billing_needs_parse` in
  `tests/contract/test_sevdesk_contract.py`.
- _Acceptance criteria:_
  - [x] No file under `app/`, `scripts/` or `tests/` - recorded fixtures aside - names `payment_method`,
        `PAYMENT_METHODS`, `contact_custom_fields`, `find_contacts_by_custom_field` or the model
        `ContactCustomField` (`git grep`); `ContactCustomFieldSetting` stays for `discover`.
  - [x] `just sevdesk-doctor` checks the contact person and the hour unit; `--discover` still sends its three reads.
  - [x] No recorded fixture changed.

**SF-PAY - The payment-request lookup.** _Added 2026-11-25. Needs SF1-2 and SF1-4; independent of SF5; its release
waited for Q19, answered 2026-12-15.
knotum Site's `docs/specs/payment-page.md` consumes it.
The route is a read of the billing domain - is an invoice open, how much is left, may it be paid
by PayPal - not one frontend's workflow ([`AGENTS.md`](../../AGENTS.md)); confirmed by the maintainer on 2026-11-25._

- _Technique:_ the [Payment-request lookup](#payment-request-lookup). `Scope.BILLING_PAYMENT_READ`
  (`billing:payment:read`) in `scopes.py`, in no entry of `ROLE_SCOPES` and not in `VOUCHED_SCOPES` (decision X); in
  `CLIENT_ONLY_SCOPES`, so the route guards with `require_application_scopes` (_amended 2026-12-15_).
  `InvoiceNotPayableError` joins `app/services/billing/errors.py`. No own limit on lookups in v1: no `429`, no new
  error category; revisit if sevDesk throttling is observed.
  `BillingSettings` gains `paypal_blocked_customer_numbers` (`BILLING__PAYPAL_BLOCKED_CUSTOMER_NUMBERS`), with its
  line in `.env.example`. The sevDesk client reads invoices by number (`GET /Invoice` with `invoiceNumber`, as
  documented), and `Invoice` gains the fields the answer needs: its type and `paidAmount` as `Money`. The service
  `app/services/billing/payment_requests.py` holds the answer table and the PayPal check; the route
  `app/api/v1/billing/payment_requests.py` with the response model `PaymentRequest`. `just sevdesk-doctor`
  gains `--invoice-number <number>` (repeatable; `app/cli/sevdesk_doctor.py`): after the identity check it reads
  `GET /Invoice` with that filter and prints, per number, how many invoices came back, whether the number matches
  exactly, the type and the status - no name, contact, customer number or amount. A number nothing lists prints a
  neutral `info` line, neither pass nor fail, and stays out of the exit code. The tests' fixtures follow the
  [fixture manifest](#fixture-manifest): recorded ones from SP-SD, never edited; the filtered listing in
  `tests/fixtures/sevdesk/documented/`.
- _Tests that change:_ `_required_scope` in `tests/api/test_billing_auth.py` learns the lookup - a `GET` under
  `billing:payment:read` - and `PATH_VALUES` gains `invoice_number`; the endpoint list of
  `test_the_billing_endpoints_carry_no_boilerplate` in `tests/api/test_billing_architecture.py`; `ENDPOINTS`,
  `EXPECTATIONS` and `CATALOG` in `tests/api/test_billing_error_contract.py` with the lookup's errors;
  `test_seed_default_scopes_is_idempotent` in `tests/db/test_auth_service.py`.
- _Acceptance criteria:_
  - [x] One test per row of the answer table through a mocked transport: open, partly paid, paid, unknown number,
        draft, another type (an `SR`), cancelled original, a failed read - the invoice states from SP-SD's recorded
        fixtures, the filtered listing from `tests/fixtures/sevdesk/documented/`; no recorded fixture changed.
  - [x] `open_amount_cents` is `sumGross` minus `paidAmount` in `int` cents through `Money`; no `float` in the
        service (architecture test).
  - [x] A number off `^[A-Z0-9][A-Z0-9._-]{0,31}$` is a `422`, and the transport saw no request.
  - [x] `paypal` is `blocked` exactly for a contact whose customer number is in the setting, and `allowed` with the
        setting empty.
  - [x] The `200` body holds the four fields only; no response, log line or error message holds a name, a contact
        id or a customer number (test on captured logs).
  - [x] The request log shows the path with `{invoice_number}`, never the number nor anything else a visitor typed
        (DP-5, rows of the logged-path table; added 2026-12-15).
  - [x] A failed read - a `429` of sevDesk's included - is `502 sevdesk_unavailable`, a refusal or a failed
        identity read `502 sevdesk_refused`; the transport sees reads only, and no row changes.
  - [x] `billing:read` or `billing:write` alone is `403`; the `admin` role does not hold `billing:payment:read`, and
        a token from the Discord exchange never carries it. It is client-only: a `delegated` grant is refused, and no
        person's token carries it (AUTH-7; added 2026-12-15).
  - [x] `--invoice-number` sends only the identity reads and `GET /Invoice` with the filter, and prints counts, the
        exact match, type and status - never a name, contact, customer number or amount (test on a synthetic
        response).
  - [x] Before the release that carries SF-PAY - not before its merge - Q19 is answered in this spec from the
        maintainer's `just sevdesk-doctor live --invoice-number` run with an open, a paid and a cancelled number
        of the maintainer's and one that does not exist, read as [Q19](#before-sf-pays-release) states; a mismatch
        stops the release, and the filter is fixed first.
  - [ ] _For the maintainer_ names: the doctor run of Q19 on the real account before the release; knotum Site's
        client with the `application` grant `billing:payment:read` (`just bootstrap-client`); the blocked customer
        numbers; production reading the real account (`SEVDESK__ACCOUNT=live`, `SEVDESK__MODE=dry_run`, token,
        expected account id) before knotum Site releases the page.

**SFP-1a - Credit accounts.** _After SF5-4 and SF2-4 (names); needs PD12. The slices before it hold no prepaid
code. Amended 2026-12-09: was "After SF6-2" - the roadmap builds credit accounts in parallel (deviation 9), and
SFP-1a needs only `route_lesson`, the charges (SF5-3) and the preview's blockers (SF5-4). Amended 2026-12-10: SF2-4
for `payer_name` (knotum Site's ask A-B21)._

- _Technique:_ `PrepaidAccount` and `PrepaidEntry` with their revision; the account routes; `route_lesson` answers
  `prepaid`, and the preview reports `prepaid_payer`; `PrepaidAccount.payer_party_id` joins `EXTERNAL_LINKS`.
  `open_prepaid_account(session, payer_party_id, *, opened_on, default_topup_cents=None)` in
  `app/services/billing/prepaid.py`, behind `POST /prepaid-accounts`: it refuses a payer billed by hand
  (`PayerBilledByHandError`), one with an open account (`PrepaidAccountAlreadyOpenError`) and an `opened_on` before the
  last close (`PrepaidAccountStartsBeforeLastCloseError`), takes the column's default top-up when none is given, and -
  from SFP-1b on, which brings the prepaid charge - charges the open lessons in its window. _Amended 2026-12-09: named,
  since `registration.md`'s RG-7 calls it; the windows `route_lesson` reads come from `prepaid_windows(session,
  payer_party_ids)` - in `payers.py` since SFP-1b -, which `calendar-week.md`'s `prepaid` marker reads too._ The account
  read's fields and its filter `payer_id` ([Credit accounts](#credit-accounts)), names through `display_names`; if SF5-6 landed
  first, its blocks gain `prepaid_account_id` here (_added 2026-12-10_). The account's `students` come from
  `students_paid_by(session, payer_party_ids)` in `app/services/crm/payers.py`, beside `resolve_payer`: the same rule
  for a page of payers in one query - the students among the targets of a payer's `pays_for` that no other party pays
  for, and the payer itself when it is a student no party pays for (_added 2026-12-10, knotum Site's ask A-B27_).
- _Tests that change:_ the preview and `GET /billable-lessons` tests of SF5-3 and SF5-4 gain the route `prepaid`;
  `NOT_AGGREGATE_WRITES` in `tests/db/crm/test_crm_write_services.py` gains `students_paid_by`, a read for billing
  like `resolve_payer`; `LINKS` in `tests/db/crm/test_crm_party_delete_api.py` gains `prepaid_account`; if SF5-6
  landed first, its block tests gain `prepaid_account_id`. _Built (2026-12-17) on the files of B2 and B6: besides,
  the four routes' rows, the three errors and two refused bodies in `tests/api/test_route_contract.py`,
  `prepaid_account.payer_party_id` in `tests/db/models/test_billing_models.py`, the migration tests' seed, refusals
  and round trip, and `prepaid.py` in the money-module row of `tests/test_architecture.py`._
- _Tests:_ BIL-42.
- _Acceptance criteria:_
  - [x] One open account per payer; a new one starts on or after the last close.
  - [x] The account read carries exactly the SFP-1a fields of [Credit accounts](#credit-accounts); `balance_cents`
        equals a recomputation over its active entries; a page of 50 costs a fixed number of statements.
  - [x] `students` lists exactly the students `resolve_payer` answers the account's payer for: a child with a
        second `pays_for`, and a child of another payer, are absent; the payer itself is listed when it is a student
        no party pays for; `students_paid_by` agrees with `resolve_payer` on every synthetic case.
  - [x] A lesson whose Berlin day lies in the window of its payer's account routes to `prepaid`; outside it, to
        the invoice. _Built (2026-12-17): the window of the payer's open account._
  - [x] A payer billed by hand gets no account (`payer_billed_by_hand`), one with an open account no manual mark
        (`prepaid_account_already_open`), also when the two race, in either order; removing the mark is never
        refused. Mutation probe: with `hold_party` in either write, the race test fails. _Decided 2026-12-21._
  - [x] A prepaid lesson is never in an invoice preview (`prepaid_payer`).
  - [x] A topup entry without an invoice, and an adjustment without a note, are refused by the database.

**SFP-1b - Charging at the tick.**

- _Technique:_ `lesson_charge` gains `prepaid_account_id` and `ck_lesson_charge_target`; `settle_prepaid` at the
  end of every lesson write service, pinned by a `WRITES` registry
  (`tests/db/billing/test_billing_write_services.py`, pattern: `tests/db/crm/test_crm_write_services.py`); the
  route `settle`; one revision; `open_prepaid_account` charges the open lessons in the new window; the account
  read's `balance_cents` subtracts the active charges (_added 2026-12-10_).
- _Tests that change:_ the SFP-1a tests that ticked a lesson in an open window - the open lessons, the preview's
  `prepaid payer` row, the `prepaid` block, the route test - now see it charged; each that needs an uncharged
  `prepaid` lesson writes its account after the tick. Every direct call of a lesson write passes `charging`. _Built
  (2026-12-17)._
- _Tests:_ BIL-42, MIG-1 to MIG-4.
- _Acceptance criteria:_
  - [x] Every public write coroutine of `app/services/billing/lessons.py` has a scenario in `WRITES` and ends with
        `settle_prepaid` - `record_cancellation` (SF2-5) included: whichever of SF2-5 and SFP-1b lands second adds it
        to `WRITES` and ends it with `settle_prepaid` (_added 2026-12-09_: the two stacks run in parallel). _Built
        (2026-12-17): `create_lesson`, `update_lesson`, `record_cancellation` and `resolve_lesson_payer`, moved
        here from `payers.py`._
  - [x] A tick on a prepaid lesson creates one charge at the child's frozen rate; two ticks at once create one.
  - [x] A tick that races a close either lands before it or routes to the invoice (DB test). _Built against a
        stand-in for SFP-1c's close: the account `FOR UPDATE`, its balance, then `closed_on`; a void racing it lands
        before it or is `prepaid_account_closed`._
  - [x] Corrections follow [Credit accounts](#credit-accounts): minutes only, day or student, own rate, tick removed;
        a quote with `lesson_id` equals what the `PATCH` stores.
  - [x] A late cancellation made billable is charged like a lesson.
  - [x] No lesson has a charge on both paths, and a tick is never refused for lack of credit.
  - [x] The account read's `balance_cents` equals a recomputation over its active entries minus its active charges.

**SFP-1c - Statement, adjustments, close.**

- _Technique:_ the statement query (a running sum in SQL), the entry routes, `close`; `just billing-backfill`
  learns the prepaid columns (account, default top-up) and no opening balance. _Note from SFP-1b (#464): the close
  takes the account `FOR UPDATE` and reads the balance in a statement after it - a scalar subquery inside the
  `SELECT ... FOR UPDATE` sees the snapshot from before the wait. It never calls `settle_account` while it holds the
  account `FOR UPDATE`: a tick locks the lesson `FOR UPDATE`, then the account `FOR KEY SHARE`, so the two would
  deadlock. Run `test_a_write_that_races_a_close_lands_before_it_or_finds_the_account_closed` against the real
  close, its void rows included._
- _Tests that change:_ none. The statement scenarios land in their own PR first.
- _Tests:_ BIL-42, BIL-46, MIG-1 to MIG-4. _Built (2026-12-17): the statement in `statement.py`
  (`prepaid_statement`), the adjustment, its void and the close in `prepaid.py` (`add_adjustment`, `void_adjustment`,
  `close_prepaid_account`); `ck_prepaid_account_window` in revision `0033_billing_prepaid_close`; the backfill's
  columns `prepaid_opened_on` and `default_topup_cents`, with the count of the charges an opening books
  (`prepaid_charges`). A payer billed by hand - in the database or in the file - gets no account: the row is
  `prepaid_conflict`. The race test runs against the real close, an adjustment and a void of one included._
- _Acceptance criteria:_
  - [x] The balance equals a recomputation in Python over synthetic entries and charges; no column stores it.
  - [x] The statement's order and sections match the golden statements, a negative carry-over included.
  - [x] Voided rows appear only on request.
  - [x] Close succeeds at balance 0 and is `prepaid_account_not_settled` otherwise.
  - [x] Close is `prepaid_account_charged_ahead` while a lesson after today is charged to the account, a tick or a
        move racing it included; an adjustment to a closed account or its void is `prepaid_account_closed` (_decided
        2026-12-21_).
  - [x] After a close, later lessons and lessons found inside the closed window go to the invoice.
  - [x] Only an adjustment can be voided through the entry routes; a lesson's charge and a top-up's credit are
        `prepaid_entry_not_voidable`.

**SFP-2a - Top-up invoices.** _Needs SFP-1c and SF6-1 (re-timed 2026-12-09, roadmap deviation 9). A top-up's
total has its lower bound only: the maintainer answered M28 with no upper bound (2026-12-13)._

- _Technique:_ `invoice.kind` and `invoice.prepaid_account_id`; `billing.topup_position`, which freezes a top-up's
  positions as sent - reconcile and a draft's drift compare them as they compare a lessons invoice's charges, and
  the next top-up's proposal reads them (decided at the freeze), its subject from `topup_position.subject` (_added
  2026-12-10_); `TopupPosition.student_party_id` joins `EXTERNAL_LINKS`;
  the top-up preview and create on the path of SF5-4 and SF6-1, with the request of
  [Credit accounts](#credit-accounts) (_amended 2026-12-10_); the top-up texts. The top-up scenarios land in their
  own PR first. The invoice list's `kind`, `prepaid_account_id` and `topup_minutes` and its filter `kind`, which
  SF6-4 left for the column this slice adds (SF6-4's _Built_ note).
- _Tests that change:_ `BILLING_ROWS` in `tests/db/crm/test_crm_party_delete_api.py` gains `topup_position`;
  `test_the_billing_party_references_are_lesson_and_rate_and_restrict` in `tests/db/models/test_billing_models.py`
  gains `topup_position.student_party_id`. No scenario or golden file.
- _Built (2026-12-17):_ `preview_topup`, `create_topup` and `last_topup` in `topups.py`; `build_topup`, `topup_order`
  and `rate_on` in `builder.py`, which `resolve_rate` now reads too; `TopupAmountOutOfRangeError`. A top-up's positions
  come by the child's first name, then the subject (it awaits the sign-off of the golden top-ups, #472), and its rate is
  the child's on the draft's Berlin day (decided 2026-12-21); a blocker (`no_sevdesk_contact`, `subject_without_part`)
  is reported, not raised, as the invoice preview's; the proposal skips a `failed` or `discarded` top-up and a remainder
  top-up; a top-up on a closed account is `prepaid_account_closed`, as an adjustment (decided 2026-12-21). One preview
  creates one top-up: the fingerprint covers the number of the account's top-ups and the newest of them, and the create
  holds the account `FOR NO KEY UPDATE`, so a second create with the same fingerprint is `preview_outdated` before any
  call (the review of #473). Reconcile and refresh compare a top-up's sevDesk positions with its `topup_position` rows
  (`_sent_positions` in `invoice_actions.py`).
- _Tests:_ BIL-32, BIL-46, BIL-50, BIL-51, BIL-52, MIG-3, MIG-4, CRM-10.
- _Acceptance criteria:_
  - [x] Positions: one per child and subject, the subject's part, quantity N, the child's rate, no date; the proposal is
        the composition of the last top-up in whole hours, and its positions, sent back unchanged, preview the same
        composition at today's rates; without such a top-up it holds no positions and a total of 0.
  - [x] `minutes` off the whole hour is `topup_amount_out_of_range` unless the top-up's total equals the account's
        minus exactly; a total below 1 cent is too; a child outside the account read's `students` - another
        payer's, one with a second `pays_for`, a person without the student role - is `mixed_payers`, and every
        child in it passes that check.
  - [x] Creating a top-up draft changes no balance.
  - [x] The create is SF6-1's: pending row, one call, `unknown` and reconcile; the top-up's positions are in
        `topup_position` before the call, and reconcile and drift compare them (one test each).
  - [x] The texts are those [Family-visible texts](#family-visible-texts) holds for a top-up (M2, M3, approved
        2026-12-21); no payment method is read.

**SFP-2b - Credit at issue.** _Needs SFP-2a and SF6-2 (re-timed 2026-12-09, roadmap deviation 9)._

- _Technique:_ the refresh of SF6-2 posts the credit for a top-up; `accept-sevdesk-amount`, which reads first and
  locks the row only after the read; `mark-cancelled` voids the credit; the payment badge, the unpaid-14-days flag,
  `topup_pending`, `low_credit` and its filter on the account read, `sevdesk_amount_differs` on the invoice, which
  replaces `drift` for an issued top-up - its refresh sets `drift` to false ([Credit accounts](#credit-accounts),
  [Invoice states](#invoice-states), [The invoice list](#the-invoice-list); _amended 2026-12-10_).
- _Tests that change:_ the refresh tests of SF6-2 gain the top-up cases; the list tests of SF6-4 gain the top-up's
  `attention`.
- _Built (2026-12-17):_ `post_topup_credit`, `rebook_topup_credit` and `void_topup_credit` in `prepaid.py`;
  `accept_sevdesk_amount` and `_store_read` in `invoice_actions.py`, which `refresh_invoice` shares - it takes the
  principal of the credit, the job's `billing.refresh_invoices`; `amount_differs_expression` and
  `unpaid_too_long_expression` in `payment_state.py`, `PaymentRead.invoice_on`; `topup_pending` and `low_credit` in
  `prepaid.py` over `paid_students` (`app/services/crm/payers.py`); the statement's top-up row carries
  `invoice_display_state` (the payment badge) and `unpaid_over_14_days`. No column: `sevdesk_amount_differs`,
  `topup_pending`, `low_credit` and the 14-day flag are derived; the flag counts from the active credit's
  `effective_on` - sevDesk's invoice date -, else from the draft's `invoice_date`. A refresh posts only on a read that
  shows the top-up issued too: one reset to a draft in sevDesk posts nothing. Proposed in the slice's PR:
  `sevdesk_amount_differs` compares the active credit with `sevdesk_gross_cents`, the sum the credit is posted with
  (`sevdesk_total_cents` holds the same sum since #493), and a top-up without an active credit shows it too; a gross sum of 0
  or below posts nothing at a refresh and is `invoice_state` for `accept-sevdesk-amount` (the PR's open Decide). Decided
  2026-12-21: a refresh on a closed account posts nothing and flags the top-up; `accept-sevdesk-amount` and
  `mark-cancelled` that would change a closed account's balance are `prepaid_account_closed`; the close is
  `prepaid_account_topup_outstanding` while a top-up is outstanding (`UNCREDITED_STATES`, the rule `topup_pending`
  shows; since 2026-12-23 also while a credit waits, `credit_waits_expression`).
- _Tests:_ BIL-32, BIL-33 (if it lands after SF6-5, M23), BIL-42, BIL-43.
- _Acceptance criteria:_
  - [x] A refresh that sees status >= 200 posts one `topup` entry with sevDesk's gross sum and the invoice date; a
        second refresh posts nothing.
  - [x] A sum that is not a euro amount with at most two decimals posts nothing and warns. _The read itself fails to
        parse (`Money`): the refresh is `sevdesk_unavailable`, stores nothing and logs it._
  - [x] A `404`, a `401` and a `5xx` change no entry.
  - [x] A changed amount after issue sets `sevdesk_amount_differs`; only `accept-sevdesk-amount` rebooks, and only
        with the sum its own read shows; the same sum changes nothing; a read that fails changes nothing and is
        `502`; two calls at once leave one active credit; after `accept-sevdesk-amount` the top-up leaves
        `attention`.
  - [x] The refresh of an issued top-up sets `drift` to false although its positions or its sum differ, a draft's
        mark included; after `accept-sevdesk-amount` its list item carries neither `drift` nor
        `sevdesk_amount_differs` (_added 2026-12-10_).
  - [x] `mark-cancelled` on a top-up voids its credit.
  - [x] A close is `prepaid_account_topup_outstanding` while a top-up is `pending`, `created` or `unknown`, a create or
        a credit racing it included, or issued with a credit that waits for `accept-sevdesk-amount` (_added
        2026-12-23_); otherwise issued, cancelled, failed and discarded top-ups do not block it; a rebook or a void
        of a closed account's credit is `prepaid_account_closed` (_decided 2026-12-21_).
  - [x] Status 750 and 1000 show as a field (the statement's `invoice_display_state`: `paid`, `partly_paid`); a
        top-up unpaid for more than 14 days is flagged; a balance of one hour or less at the highest rate valid today
        among the account's children is flagged unless a top-up is pending; a closed account is never flagged; the
        `low_credit` filter returns exactly the flagged accounts.
  - [x] If SF6-5 landed first (M23): a run of the scheduled refresh that sees a top-up issued posts its credit
        once, a second run posts nothing, and no run voids an entry; with the job's refresh skipping the credit, a
        named test fails.
  - [x] Mutation probe: with `accept-sevdesk-amount` rebooking the stored sum without reading sevDesk, a named test
        fails.

#### Added 2026-12-09: the admin's goal 1

The slices below follow knotum Site's admin roadmap (deviations 1 to 5 and 9). Their ids continue the groups above -
`SF1` sevDesk tooling, `SF2` lessons, `SF4` the calendar, `SF5` open lessons, `SF6` invoices, `SP` a spike the
maintainer runs - so a slice's group names its domain and no existing id changes. Every one is `Review: deep`
([Review](#review)), carries a `_Tests:_` line naming rows of the [Test contract](#test-contract), and adds its rows
to `docs/testing.md` before its first test. A slice marked **pending** does not start before its question is answered.
"The registries of the billing route tests" are, once the test-budget stack has landed, the route's row in `ROUTES`
of `tests/api/test_route_contract.py` (its scope and its error rows); before it, as in the slices above,
`PATH_VALUES` and `_required_scope` in `tests/api/test_billing_auth.py`, the endpoint list of
`test_the_billing_endpoints_carry_no_boilerplate` in `tests/api/test_billing_architecture.py`, and `ENDPOINTS` and
`EXPECTATIONS` in `tests/api/test_billing_error_contract.py`, with a new error class in `CATALOG` and
`SPEC_CATALOG`. Likewise an import boundary is a row of
`test_each_layer_imports_nothing_of_app_but_what_its_boundary_allows` in `tests/test_architecture.py` (before:
`ALLOWED` in `tests/api/test_billing_architecture.py`). The test-budget stack deletes the per-domain files; no
slice recreates one.

**SF1-5 - The second spike's steps.** _Needs SF1-4 (the trimmed spike). Scripts only; run by SP-SD2._

- _Technique:_ the rows S26 to S33 of the [fixture manifest](#fixture-manifest) as steps of `scripts/sevdesk_spike.py`:
  `send` (S26: the send-by-mail call named in sevDesk's published description, to the address the trial env file names
  in `SPIKE_SEND_TO` - never an argument, never logged, scrubbed by the recorder - and a synthetic subject and text with
  placeholders), `send-by` (S27), `send-refused` (S28: a synthetic contact without an address), `pdf-plain` (S29: no
  `render` before `getPdf`), `overdue` (S30's draft: invoice date 20 days back, `timeToPay` 14; the reminders and their
  reads are a step run on its own, `--step reminders-read`), `payments-read` (S31, after the maintainer's bookings),
  `listing` (S32), `resend` (S33). Which endpoint each step calls is taken from the description and named in the step's
  docstring as "documented, not yet recorded". The write rules of SF1-3b hold: one request per write, the run id on
  every object, a write whose exchange could not be recorded stops the run.
- _Tests that change:_ in `tests/integrations/sevdesk/test_sevdesk_spike.py`, the `trial` fixture gains the new
  routes and `test_a_full_walk_creates_tagged_objects_records_everything_and_saves_the_pdf` counts the new writes;
  `test_the_manifest_steps_report_what_the_rows_ask` gains the new rows.
- _Tests:_ BIL-14, BIL-17, BIL-18.
- _Acceptance criteria:_
  - [ ] Every new write is sent once and carries the run id; a send goes only to the address of `SPIKE_SEND_TO`, and
        without that entry the send steps refuse before any call.
  - [ ] The address appears in no argument, fixture, log line or output (test on the recorder's output for a
        synthetic run).
  - [ ] A step the maintainer completes in the UI is no part of the walk.
  - [ ] The recipe refuses `SEVDESK__ACCOUNT=live`, CI and a `SEVDESK__*` variable in the shell, as before.

**SP-SD2 - Second sevDesk spike.** _After SF1-5. The maintainer creates a new trial (14 days) and gives the go in
the session; an agent then runs `just sevdesk-spike` and writes the answers here._

- _Technique:_ as SP-SD: the run records S26 to S33, the maintainer does the UI steps (reminders, bookings, the old
  editor's issue of S30's draft) and reads the mails S26 and S33 sent to the maintainer's own address. The maintainer
  sets `SPIKE_SEND_TO` in the trial env file before the go; the agent's command line carries no address. The answers to
  Q20 to Q28 and Q31 move to [Decided](#decided-formerly-open-questions) with their fixtures, "Verified behavior" says
  what was run, and the maintainer amends decision R if Q21 asks for it.
- _Tests:_ none.
- _Acceptance criteria:_
  - [ ] Every row S26 to S33 has a scrubbed fixture or a written reason; the scan is green.
  - [ ] Q20 to Q28 and Q31 are answered, each naming its fixture.
  - [ ] The mails went only to the maintainer's address (the maintainer's statement, in the PR).
  - [ ] Decision R and [Sending](#sending) are settled for SF6-8, or SF6-8 stays pending with the reason.

**SP-CAL2 - `Abgesagt` questions in calendar-categories' SP-2.** _Script change by an agent, run by the maintainer.
Needed before the release that lets SF2-7's write leave. Replaced 2026-12-26: the maintainer decided that the calendar
test rounds stand for this run, so the script is not extended and SF2-7's write waits for nothing here. That decision
settles the first three criteria, which can no longer be ticked; the slice and its issue #361 are done with the last
one._

- _Technique:_ SP-2 of `scripts/graph/probe_notifications.py` already gives one occurrence of a synthetic series
  `Abgesagt` through the app and asks whether a stale `If-Match` is refused; SP-CAL2 extends that step instead of a
  second script that creates and deletes another series in the same mailbox. It addresses the series through the
  calendar named `GRAPH__CALENDAR_NAME` in `GRAPH__MAILBOX` on the calendar-scoped path billing uses
  (`/users/{mailbox}/calendars/{calendar_id}/events/{event_id}`), and prints, without ids: the status of the
  category write there (Q30), whether the occurrence became an exception carrying `Abgesagt`, and whether the
  series' other occurrences kept their categories (Q29). Its refusals, its cleanup and its summary stay as SP-2 has
  them (DP-9). If the maintainer ran SP-2 before this slice lands, the extended step runs once more on its own.
- _Tests that change:_ the SP-2 tests in `tests/scripts/test_probe_notifications.py` see the calendar-scoped path
  and the two new lines of the summary.
- _Tests:_ DP-9.
- _Acceptance criteria:_
  - [ ] Tests on a mock transport show one request per write, the cleanup after an interrupt, and a summary without
        an id, title or address. _Not built: the extended step served only the replaced run._
  - [ ] The maintainer ran it; Q29 and Q30 are answered in this spec from its summary, and calendar-categories' SP-2
        answers stay that spec's. _Replaced: the test rounds answered both
        ([Decided](#decided-formerly-open-questions)), without the script's summary._
  - [ ] `calendar-categories.md`'s SP-2 gains one sentence in this slice's PR: its step also answers `billing.md`'s
        Q29 and Q30 (SP-CAL2). _Replaced: SP-2's status there says that the rounds answer both._
  - [ ] _Added 2026-12-26, confirmed by the maintainer 2026-12-27; after the lesson calendar is named:_ the maintainer
        looked at the first real cancellation mark in the calendar, saw after the next import that its appointment is
        not newly flagged, and ran one message trace after the first real mark on an appointment with a guest who
        accepted ([`Abgesagt` in the calendar](#abgesagt-in-the-calendar)).

**SF2-4 - Lesson reads for the screens.** _Needs SF2-2. Can start at once._

- _Technique:_ `Lesson.confirmed_at` with its revision - the next free number in merge order - which sets
  `confirmed_at = updated_at` for every `held` and `not_held` lesson and every billable `cancelled` one, and leaves a
  `cancelled` one that is not billable unconfirmed, so it shows once. The stamp is the caller's (decision AA):
  `create_lesson` and `update_lesson` take a keyword `decided: bool = False`; with it, a status other than `planned`
  or a `billable` in the change stamps `confirmed_at`, and `planned` clears it. `POST /lessons`, `PATCH
  /lessons/{lesson_id}` and (SF2-5) the cancellation route pass `decided=True`; the import's call sites - `_propose`
  and `_check` (`update_lesson(..., status=LessonStatus.CANCELLED)` and the follow) and `assign_event` - never do.
  `POST /lessons` takes an optional `status` (`planned` default, or `held`: ticked, billable, payer stored -
  `billable_after` and PD1 as for a tick). `LessonResponse` gains `payer_id` (the stored payer; `null` on a lesson
  that is not billable, every `planned` one included), `ends_at`, `planned_starts_at` and `planned_minutes` (the
  occurrence as last seen; `null` for a lesson added by hand), `calendar_state` (`none`, `in_calendar`, `changed`,
  `vanished`), `confirmed_at`, `student_name`. `LessonListParams` gains `ended`, `confirmed`, `payer_id`,
  `billable`; `ended` compares `starts_at` plus `minutes` with the request's time. Names come from
  `app/services/crm/names.py`: a pure `display_name(party)`, which takes over the rule of `_display_name` and
  `_person_display_name` in `app/api/v1/crm/schemas.py` - the CRM's sync `from_model` mappers call it - and the
  async batch read `display_names(session, party_ids)` billing uses. One query per page for names, not one per row.
- _Tests that change:_ `NOT_AGGREGATE_WRITES` in `tests/db/crm/test_crm_write_services.py` gains
  `names.display_names`; the `list-unknown-parameter` row in `tests/test_billing_requests.py`, whose unknown
  parameter must not be one of the new filters (`from_` is none).
- _Tests:_ BIL-3, BIL-22, BIL-23, MIG-1 to MIG-4.
- _Acceptance criteria:_
  - [x] A tick, a status, `billable` and `POST /lessons` with `held` stamp `confirmed_at`; `planned` clears it; an
        import that creates, follows or cancels a lesson, and an assignment of an occurrence whose appointment is
        cancelled, never set it (DB tests).
  - [x] `ended=true&confirmed=false` returns exactly the past `planned` lessons and the imported `cancelled` ones
        nobody decided - one that ended a minute ago included, one that ends in a minute not; its `total` is the
        count.
  - [x] The revision's backfill leaves a `cancelled` lesson that is not billable unconfirmed and stamps the others;
        upgrade, downgrade by one and upgrade again pass.
  - [x] A lesson's `calendar_state` follows its occurrence's flags; `planned_minutes` is the occurrence's length as
        last seen.
  - [x] Names equal what `GET /crm/parties/{party_id}` shows; a page of 50 lessons costs a fixed number of
        statements (statement count test).
  - [x] Mutation probe: with the import's `update_lesson` call passing `decided=True`, a named test fails.

**SF2-5 - Cancellation details.** _Needs SF2-4._

- _Technique:_ `CancellationKind` and `CancellationChannel` with `Lesson.cancellation_kind`, `cancelled_at`,
  `cancellation_channel` and `ck_lesson_cancellation` in one revision (enum types dropped on downgrade);
  `record_cancellation` in `app/services/billing/lessons.py` - a person's decision, so it stamps `confirmed_at` - and
  `PUT /lessons/{lesson_id}/cancellation` with `CancellationRequest`, which checks the table of
  [Cancellations](#cancellations) in a model validator; `POST /lessons/{lesson_id}/cancellation/preview`
  (`billing:read`) with `minutes_before`; `update_lesson` clears the details when it sets a status;
  `LessonResponse.cancellation`. If SFP-1b landed first, `record_cancellation` joins its `WRITES` and ends with
  `settle_prepaid`. `just seed-demo` writes one late family cancellation and one no-show.
- _Tests that change:_ the registries of the billing route tests gain the two routes (the preview is a `POST` under
  `billing:read`).
- _Tests:_ BIL-3, BIL-24, MIG-1 to MIG-4.
- _Acceptance criteria:_
  - [x] Every row of the table is accepted and every combination off it is a `422` that stores nothing (one
        parametrised test); the database refuses the same through `ck_lesson_cancellation`.
  - [x] A family cancellation without `cancelled_at` is accepted, and its `minutes_before` is `null`.
  - [x] Recording a cancellation never makes a lesson billable unless `billable` is sent `true`; a `cancelled` one
        made billable stores its payer (PD1).
  - [x] A status set through `PATCH` clears the details; a `billable` sent alone keeps them.
  - [x] A lesson with an active charge on an invoice is `lesson_charged` (from SF5-3 on).
  - [x] `minutes_before` is exact in whole minutes across both clock changes, negative after the start, and the
        preview stores nothing.
  - [x] Mutation probe: with the `billable` default flipped to `true`, a named test fails.

**SF2-5b - The cancellation's reason.** _Added 2026-12-12 (knotum Site's ask A-B29). Needs SF2-5; SF2-4 and SF2-5
do not wait for it._ As M21 decides it (approved 2026-12-13, as amended on 2026-12-12):

- _Technique:_ `CancellationReason` (`emergency`, `school`, `other`) with `Lesson.cancellation_reason` and
  `ck_lesson_cancellation_reason` (a reason only on a `cancelled` lesson with a kind) in one revision - the next
  free number in merge order - that drops the enum type on downgrade; `CancellationRequest` gains an optional
  `reason`, checked against the status in its model validator; `record_cancellation` stores it as sent, and
  `update_lesson` clears it with the other details when it sets a status; `LessonResponse.cancellation` gains
  `reason`. The preview takes none, and no code reads the reason to decide anything.
- _Tests that change:_ SF2-5's parametrised test of the [Cancellations](#cancellations) table gains the reason's
  rows; no route is added, so the registries of the billing route tests stay as SF2-5 left them.
- _Tests:_ BIL-3, BIL-45, MIG-1 to MIG-4.
- _Acceptance criteria:_
  - [x] `reason` is `emergency`, `school`, `other` or absent; any other value, free text included, is a `422` that
        stores nothing, and the schema in `openapi.json` lists exactly these three values.
  - [x] A reason with status `not_held`, with kind `maintainer` or without a kind is a `422`; the database refuses
        the same through `ck_lesson_cancellation_reason`.
  - [x] The read shows the stored reason; a `PUT` without `reason` clears it; a status set through `PATCH` clears
        it, and a `billable` sent alone keeps it.
  - [x] A reason changes neither `billable` nor the status (test that records a reason without `billable`).
  - [x] Upgrade, downgrade by one and upgrade again pass, and the downgrade drops `cancellation_reason`.
  - [x] Mutation probe: with `ck_lesson_cancellation_reason` left out of the revision, a named test fails.

**SF2-6 - The 24-hour suggestion.** _Added 2026-12-09. Needs SF2-5._ As M12 decides it (approved 2026-12-13, as
proposed):

- _Technique:_ `notice` (`late` when `minutes_before` is below 1440, `in_time` otherwise) and `suggest_billable`
  (`true` for a late family cancellation and a no-show, `false` for one in time and a maintainer's; all `null` for a
  family cancellation without a time; a no-show's `notice` is `null`), computed in a pure function of
  `app/services/billing/lessons.py` from two named constants, on the preview and on `LessonResponse.cancellation`;
  never stored.
- _Tests:_ BIL-25.
- _Acceptance criteria:_
  - [x] The boundary: 1439 minutes is `late`, 1440 `in_time` (one test each), across both clock changes.
  - [x] A no-show suggests billable; a family cancellation without a time suggests nothing.
  - [x] No write reads the suggestion: `billable` stays what was sent (test that records a late cancellation
        without `billable`).
  - [x] Mutation probe: with `<=` for `<`, a named test fails.

**SF2-7 - `Abgesagt` in the calendar.** _Needs SF2-5 and SF4-4 (billing's first job). Its write leaves only once
Q29 and Q30 are answered (they are, 2026-12-26) and `GRAPH__MODE` is `live`. Its PR carries M27's ADR on the lesson mailbox's grant,
[ADR 0012](../decisions/0012-lesson-mailbox-writes-use-the-group-grant.md), accepted by the maintainer on 2026-12-21._

- _Technique:_ `MARK_CANCELLED_CATEGORY` (in `app/services/billing/lessons.py`, amended 2026-12-16) and
  `mark_cancelled_category` in `app/services/billing/jobs.py`, registered in `HANDLERS`; `record_cancellation` stores the job for a `cancelled` lesson with an occurrence
  ([`Abgesagt` in the calendar](#abgesagt-in-the-calendar)). `GraphClient`: `lesson_event_categories(event_id)` -
  the categories and `@odata.etag`, or `None` on a `404` - and `set_lesson_event_categories(event_id, categories,
  *, etag=None)`, both on `CALENDAR_EVENT_TEMPLATE` under `_require_lesson_calendar`; whichever of SF2-7 and
  `calendar-week.md`'s CW-3 lands first adds that guard and template. `get_event`, `set_categories` and
  `_require_mailbox_row` stay untouched. The `etag` is sent only once calendar-categories' SP-2 showed that Graph
  honours `If-Match`. `_check` in `app/services/billing/calendar.py` learns two rules: a difference in the
  cancellation alone, toward a `cancelled` lesson, is no difference; and a touched `planned` or `held` lesson whose
  occurrence is cancelled is flagged `changed` unless dismissed, at every import. SF2-7's PR adds the **Amended** line
  to [`calendar-categories.md`](calendar-categories.md) and the CAL-1/CAL-2 wording its acceptance criteria give.
- _Tests that change:_ in `tests/db/billing/test_billing_calendar_import.py`, the tests of a touched `cancelled`
  lesson whose occurrence gains the cancellation; `test_billing_s_client_reaches_no_event` in
  `tests/integrations/graph/test_graph_events.py` (`test_billing_s_client_reaches_nothing_but_its_calendar` after the
  test-budget stack) stays unchanged.
- _Tests:_ BIL-10, BIL-26, CAL-7, CAL-8, CAL-18.
- _Acceptance criteria:_
  - [x] A recorded `cancelled` with an occurrence stores one job; a `not_held` one, and a lesson added by hand,
        store none.
  - [x] The handler adds `Abgesagt` once and keeps the other categories; with `Abgesagt` present, a vanished event,
        or a lesson no longer `cancelled`, it sends nothing (one test each, mock transport).
  - [x] A write with an unknown outcome raises and is not repeated by the client; the retry reads first and writes
        nothing once the category is there.
  - [x] In `dry_run` nothing is sent, no successor is stored, and the planned write is logged without an id or
        title.
  - [x] An import after the write flags nothing for the cancelled lesson. A cancellation taken back - the lesson
        set to `held` or `planned` while its occurrence keeps `Abgesagt` - is flagged at the next import and at every one after,
        until the category goes or the maintainer dismisses it after the take-back - an assignment or a dismissed
        move from before the cancellation does not silence it (one test each). No import cancels it again, neither
        when its appointment moves nor when it was taken back before an import saw the category, during the job's
        write included. Without the category nothing is flagged.
  - [x] `lesson_event_categories` and `set_lesson_event_categories` reach only the confirmed calendar's event path,
        and of an event only its categories; billing's code calls no other lesson-calendar method that writes; the
        client still reaches no subscription, category list, delta or mailbox-wide event path.
  - [x] Mutation probe: with the handler writing without reading first, a named test fails.
  - [x] M27's ADR (0012, accepted 2026-12-21) amends ADR 0010 point 9 for category writes to the lesson mailbox
        only, and the decisions index lists it.
  - [x] `calendar-categories.md`'s status block gains, with the merge date, the line "> **Amended YYYY-MM-DD:**
        billing sets `Abgesagt` on the appointment of a lesson whose late cancellation or no-show the maintainer
        records - a single event or an occurrence of a series - through its own job on the lesson calendar
        ([`billing.md`](billing.md), decision AD, SF2-7). Goal 3, the non-goals "Setting `Abgesagt`" and "Touching
        an occurrence or an exception of a series", and CAL-1 and CAL-2 hold for this arc's tagging, not for
        billing's job; decision N leaves an event with a category alone, so the write's echo changes nothing."; CAL-1
        in `docs/testing.md` reads "The tagging never writes an event that has a category - not at once, not after a
        later change, not on the echo of our own write - and never an occurrence or an exception." and CAL-2 "No
        tagging rule sets a category marked manual (`Abgesagt`): the settings refuse it, a mailbox's stored rules are
        checked again on every run, and the handler refuses it." Whichever of SF2-7 and `calendar-series.md`'s CS-9
        lands first writes this CAL-1 text; the other checks it.

**SF2-8 - Held only from shortly before the start.** _Added 2026-12-17, approved by the maintainer in the session;
from knotum/site#413's review. Needs SF2-4 and SFP-1b._ As decision AO has it:

- _Rule:_ `POST /lessons` and `PATCH /lessons/{lesson_id}` refuse a write that leaves a lesson `held` while its
  `starts_at` is more than 30 minutes after the request's time: `422 lesson_not_started`, nothing stored or charged.
  From 30 minutes before the start on - exactly 30 minutes included - the tick works and, under SFP-1b, charges at the
  tick as before. The cancellation route, and a `PATCH` to `planned`, `cancelled` or `not_held`, are never refused for
  the time. `GET /lessons` gains the filter `holdable`, evaluated at the request's time like `ended`: `true` keeps the
  lessons that start at most 30 minutes later, `false` the rest, whatever their status; the admin lists the lessons that
  may be ticked and nobody decided with `holdable=true&confirmed=false`. `POST /lessons/quote` answers `holdable` for
  the sent `starts_at`. So no client holds the window or a clock (decided 2026-12-21; replaces the filter
  `starts_before` proposed before).
- _Technique:_ `HELD_WINDOW` (`timedelta(minutes=30)`, a constant, no setting) and `require_started(status, starts_at,
  *, now)` in `app/services/billing/lessons.py`; `create_lesson` and `update_lesson` take a keyword `now: datetime |
  None = None`, the request's time, which only the two routes pass (`datetime.now(UTC)`, as the list's `ended`).
  `create_lesson` checks before it adds the row; `_update_lesson` checks the lesson's status and start after the change,
  under the lesson's lock, before it changes anything. `record_cancellation` passes no `now`; the import and
  `assign_event` (`POST /calendar/events/{event_id}/assign`) never end a write in `held` (they create `planned` lessons
  and set `cancelled`), and `seed-demo` ticks only lessons of the month before; `now=None` skips the check.
  `LessonNotStartedError` (`DomainValidationError`) joins the [Error catalog](#error-catalog). `is_holdable(starts_at,
  now)` is the one comparison, on a datetime and on the column: of `require_started`, of `lesson_filters`' `holdable`,
  combined with every other filter, and of `Quote.holdable`.
- _Tests that change:_ the registries of the billing route tests gain `lesson_not_started` on `POST /lessons` and
  `PATCH /lessons/{lesson_id}` and the class in the spec's catalog. Three tests ticked a lesson ahead through a
  route: SF2-4's statement-count test adds its `held` lessons in November instead of December; SF5-3's list of open
  lessons ticks its lesson that has not started 30 minutes ahead instead of a day; SFP-1c's close ticks the lesson
  after the close through `create_lesson` without `now`, as the route would once the lesson ran.
- _Tests:_ BIL-3, BIL-53.
- _Acceptance criteria:_
  - [x] A lesson exactly 30 minutes ahead is ticked - added as `held`, ticked, or a `held` lesson moved there - and
        charged to its payer's credit account; 30 minutes and one second ahead is `lesson_not_started`, which stores
        and charges nothing (one parametrised DB test).
  - [x] On the routes, two hours ahead: `held` through `POST` and `PATCH` is `lesson_not_started` and stores
        nothing; `cancelled` and `not_held` through the cancellation route are recorded.
  - [x] `holdable=true` lists a lesson exactly 30 minutes ahead and `holdable=false` one 30 minutes and one second
        ahead, each combined with `confirmed=false`; the quote's `holdable` agrees at both.
  - [x] Mutation probes: with `<` for `<=` in `is_holdable`, without the check in `PATCH`, with the check applied to
        the cancellation, with the end instead of the start, and with the check after the charge, a named test fails.
  - [ ] _For the maintainer_, at the release: review every `held` lesson that starts more than 30 minutes after it -
        charged and uncharged, `GET /lessons?status=held&holdable=false` right after the release - and set it back to
        `planned` as needed; that voids a credit charge. No migration and no bulk correction (decided 2026-12-21).

**SF4-4 - The import as a job.** _Needs SF4-3. Can start at once._

- _Technique:_ `IMPORT_CALENDAR`, `import_calendar_job`, `IMPORT_INTERVAL`, `IMPORT_DAYS_BEFORE` and
  `IMPORT_DAYS_AFTER` in a new `app/services/billing/jobs.py`, registered in `HANDLERS`; `store_start_jobs` stores
  it once when the lesson calendar is configured ([The import as a job](#the-import-as-a-job)); the reader comes from
  `graph_calendar` over `context.settings.graph`. `billing.sync_state` with its model `SyncState` and revision;
  `record_sync` in `app/services/billing/sync_state.py`, called by the job - a failure in a session of its own - and
  by `POST /calendar/import` for a success; `GET /sync-status` in `app/api/v1/billing/sync_status.py`. Billing's import
  boundary gains `app.services.jobs` (the `billing-services` row of `tests/test_architecture.py`; before the
  test-budget stack, `ALLOWED` in `tests/api/test_billing_architecture.py`). `docs/ARCHITECTURE.md` names the kind.
  `AGENTS.md`'s sentence on `just worker-jobs` ("Data and secrets") says that a `billing.*` job calls Microsoft
  Graph with the configured settings too, so an agent runs the worker only without `GRAPH__*` and `SEVDESK__*`
  tokens configured.
- _Tests that change:_ billing's import boundary as named above; the registries of the billing route tests gain
  `GET /sync-status`.
- _Tests:_ BIL-9, BIL-13, BIL-27, JOB-8, MIG-1 to MIG-4.
- _Acceptance criteria:_
  - [x] A run imports the window of decision AE and stores exactly one successor, due `IMPORT_INTERVAL` later.
  - [x] A calendar that cannot be read stores a successor, records the failure's code, changes no lesson, and
        returns `CalendarImportFailing` only on an outage's first failing run, the very first run included.
  - [x] A successful route run updates `succeeded_at` and the counts; a failing route run changes no row.
  - [x] Two runs at once, or a run beside the route, change nothing twice (DB test with two sessions).
  - [x] Without the calendar settings the start stores no import, and a stored one ends without a successor.
  - [x] `GET /sync-status` holds exactly the fields of [Sync status](#sync-status) - no message, id or name (test
        on its answer).

**SF4-5 - Deletions show.** _Needs SF4-4 and SF2-4._

- _Technique:_ `_vanished` in `app/services/billing/calendar.py` takes `now`, as `_take` does, and keeps an
  untouched `planned` lesson whose start has passed and flags its occurrence; a `not_held` lesson's occurrence is
  marked `vanished` without `changed` ([Deletions show](#deletions-show)).
- _Tests that change:_ `test_a_planned_lesson_nobody_touched_goes_with_its_vanished_appointment` in
  `tests/db/billing/test_billing_calendar_import.py` takes a lesson that has not started.
- _Tests:_ BIL-9, BIL-10, BIL-28.
- _Acceptance criteria:_
  - [x] One test per row of the table in [Deletions show](#deletions-show).
  - [x] A kept lesson is unconfirmed and its `calendar_state` is `vanished`; a second import changes nothing.
  - [x] A lesson that outlived its appointment is not removed, whatever an edit or a dismiss makes of it.
  - [x] A flagged vanishing outlives an edit, a tick and a cancellation of its lesson until a dismiss (decided
        2026-12-21).
  - [x] Mutation probe: with the start check removed, a named test fails.

**SF4-6 - Minutes and the student's name on the calendar occurrences.** _Needs SF4-3 and SF2-4. Added 2026-12-16
with the maintainer's approval, for knotum Site's assign form (its screen L10, knotum/site#411)._

- _Technique:_ `lesson_minutes` in `app/services/billing/calendar_rules.py` is the one rule of a lesson's length -
  positive, at most `MAX_LESSON_DURATION`, a multiple of `LESSON_STEP`, start and end on the whole minute - which
  `propose` calls for its `duration` row; `appointment_minutes` in `app/services/billing/calendar.py` applies it to
  an occurrence's stored `starts_at` and `ends_at`, and gives `None` for the reason `all_day`. `list_events` selects
  the lesson's student beside its id and reads the page's names once through `display_names`
  (`app/services/crm/names.py`, decision AI); `ListedEvent` carries both, and `CalendarEventResponse` gains
  `minutes` and `student_name`. No column, no revision. A precondition on dismiss (`409` when the occurrence changed
  in between) is not built: it stays a proposal.
- _Tests that change:_ `test_the_list_holds_what_waits_and_what_changed_by_start` in
  `tests/db/billing/test_billing_calendar_events_api.py` expects the two fields.
- _Tests:_ BIL-11, BIL-49. _BIL-49 added with the slice: the list had no contract row._
- _Acceptance criteria:_
  - [x] `minutes` is the appointment's length for a waiting occurrence, also one without the title pattern, and
        `null` for an all-day entry, a length off the quarter hour and a start off the whole minute (one row each).
  - [x] `student_name` is the lesson's student's display name beside a lesson and `null` without one.
  - [x] A page of five named occurrences costs as many statements as a page of one.
  - [x] Mutation probe: with the all-day check of `appointment_minutes` removed, a named test fails
        (`test_the_list_gives_the_appointments_length_as_a_lessons_minutes_and_the_lessons_student[all-day]`).

**SF5-5 - Prices on the reads, the quote and the subjects.** _Needs SF5-4 and SF2-4._

- _Technique:_ `GET /billable-lessons` items become the `LessonResponse` plus route and prices; they and
  `LessonResponse` gain `amount_cents`, `rate_cents_per_hour`, `rate_source`, the route and - on the lesson - the
  active charge (`invoice_id` or `prepaid_account_id`) through `resolve_rate`, `amount_cents` and `route_lesson` of
  SF5-2 and SF5-3; `GET /billable-lessons` gains the filters `payer_id` and `lesson_id` (repeatable, at most
  `MAX_PAGE_LIMIT`; _amended 2026-12-10_) and the names. `POST /lessons/quote`
  (`billing:read`, answering the payer with its name) and `GET /subjects` (`billing:read`, the keys of
  `SEVDESK__PART_IDS` as a `Page`) in `app/api/v1/billing/lessons.py` and a new `subjects.py`.
- _Tests that change:_ the registries of the billing route tests gain the two routes (`_required_scope` learns the
  quote, a `POST` under `billing:read`). _Built (2026-12-16) on the files of B2 and B6: the two rows, the quote's
  `SCOPE_EXCEPTIONS` entry and a refused body in `tests/api/test_route_contract.py`; the lesson reads' expected
  answers gain the new fields._
- _Tests:_ BIL-1, BIL-29.
- _Acceptance criteria:_
  - [x] For every scenario of SF5-1 the amounts on the lesson read, the list and the quote equal the preview's to
        the cent.
  - [x] The quote and the reads change no row and call no sevDesk (mock transport sees nothing).
  - [x] An own rate gives `rate_source` `lesson`; a student's rate `student`; else `default`.
  - [x] A lesson with an active charge reads its charge's rate, source and amount, also after its student's rate
        changed; `own_rate_cents_per_hour` is the lesson's own rate, which the writes set as `rate_cents_per_hour`,
        apart from the price shown. _Decided 2026-12-21._
  - [x] `GET /subjects` lists exactly the configured labels.
  - [x] `lesson_id` answers exactly the open lessons among its ids - those of a block without a payer included - and
        101 ids are `422`.
  - [x] Mutation probe: with the student's rate resolved before the lesson's own rate, a named test fails
        (`test_the_builders_plan_a_golden_scenario_exactly[lesson-own-rate]`; BIL-29's rows compare with the preview,
        which shares `resolve_rate`, so they cannot see it).

**SF5-6 - Payer blocks and deferrals.** _Needs SF5-5._

- _Technique:_ `billing.payer_deferral` with its model `PayerDeferral` and revision; `PayerDeferral.payer_party_id`
  joins `EXTERNAL_LINKS` (`payer_deferral`); `app/services/billing/blocks.py` with the grouped read, the state of
  decision AN, `next_lesson_on` over the block's students and `until_next_lesson` (_amended 2026-12-10_), its
  summary and the local blockers; `PUT`,
  `DELETE /parties/{party_id}/deferral` and `GET /billable-payers`, `GET /billable-payers/summary`
  ([Open lessons per payer](#open-lessons-per-payer)); `DeferralNotAfterTodayError`. `just seed-demo` writes one
  deferral. The block's `prepaid_account_id` comes with whichever of SF5-6 and SFP-1a lands second, since the route
  `prepaid` is SFP-1a's.
- _Tests that change:_ `BILLING_ROWS` in `tests/db/crm/test_crm_party_delete_api.py` gains `payer_deferral`;
  `test_the_billing_party_references_are_lesson_and_rate_and_restrict` in `tests/db/models/test_billing_models.py`
  gains `payer_deferral.payer_party_id`; the registries of the billing route tests gain the four routes and the
  new error. _Built (2026-12-16) on the files of B2 and B6: the four rows, the error's catalog entry and a refused
  body in `tests/api/test_route_contract.py`, `LINKS` in `tests/db/crm/test_crm_party_delete_api.py`; besides,
  `NOT_AGGREGATE_WRITES` in `tests/db/crm/test_crm_write_services.py` gains `payers.resolve_payers`, the batch read
  the blocks need for a fixed number of statements, and the migration tests and `tests/db/billing/test_seed_demo.py`
  gain their rows for the new table and the seeded deferral._
- _Tests:_ BIL-6, BIL-30, CRM-10, MIG-1 to MIG-4.
- _Acceptance criteria:_
  - [x] Every open lesson is in exactly one block; `total_cents` equals the sum of its lessons' amounts, and
        `lesson_ids` lists them.
  - [x] A block on route `manual` or `prepaid` is `blocked`, deferred or not. On route `invoice` a block with any
        blocker is `blocked`, unless its payer's deferral is active: then it is `deferred`, its blockers still listed.
        The summary's ready numbers exclude both and count blocks; the summary equals the blocks' sums and counts.
        _Amended (decided 2026-12-21): was "A block with any blocker, or on route `manual` or `prepaid`, is
        `blocked`"._
  - [x] `next_lesson_on` is the next `planned` lesson of the block's students, also when none of them has a stored
        payer (a test with a planned future lesson), and `null` without one; `until_next_lesson` is `next_lesson_on`,
        or tomorrow when that is today in Berlin, `null` without a next lesson or a payer, and a `PUT` with it on the
        Berlin day it was read is never `deferral_not_after_today`.
  - [x] A block without a payer is never `deferred`.
  - [x] A `prepaid` block names its payer's open account, every other block `null` (with SFP-1a). _Built with
        SFP-1a, which landed second (2026-12-17)._
  - [x] A deferral makes its block `deferred` until the day before `until` and lets it go on that day, in Berlin
        time; a new open lesson joins the deferred block.
  - [x] A deferral changes no preview and no create (test: the same fingerprint with and without it). _The create is
        SF6-1's; it compares this fingerprint._
  - [x] `until` not after today is `deferral_not_after_today`; `DELETE` twice answers `204` twice.
  - [x] A party with a deferral cannot be deleted (`409 party_in_use`, naming `payer_deferral`); after its `DELETE`
        it can.
  - [x] Mutation probe: with `until` compared by `<=`, a named test fails
        (`test_a_deferral_holds_an_invoice_block_until_the_day_before_until_and_lets_it_go_on_that_day[until]`).

**SF5-7 - Subjects linked to their parts in the database.** _Needs SF5-6 and SFP-2a. knotum/api#511._

- _Technique:_ [Subjects and their parts](#subjects-and-their-parts). `SubjectPart` in
  `app/core/db/models/billing/subject_part.py` and one revision creating `billing.subject_part`, without data;
  `app/services/billing/subject_parts.py` with `linked_parts`, `list_subject_links`, `list_sevdesk_parts`,
  `link_subject`, `store_link` and `unlink_subject`; `sevdesk_account_id` in `sevdesk.py` and `account_id` on `SevdeskApi`;
  `app/api/v1/billing/subject_parts.py`; `app/cli/link_subjects.py` with `just billing-link-subjects`. `part_ids`
  gives way to the account id in `preview.py`, `invoice_create.py`, `topups.py` and `blocks.py`. `SEVDESK__PART_IDS`,
  `part_ids` and `FAKE_PART_IDS` go; `just seed-demo` writes the demo subjects and their links.
- _Contract:_ compatible with v1.0.0: `GET /subjects` keeps its shape and meaning, no response enum gains a value, and
  the new error codes are on new routes only.
- _Tests that change:_ those that override `get_part_ids` or pass `part_ids` link subjects instead
  (`test_billing_invoice_preview_api.py`, `test_billing_invoice_create.py`, `test_billing_topups.py`,
  `test_billing_payer_blocks.py`); `test_billing_subjects_api.py` gives way to `tests/db/billing/test_billing_subject_parts.py`, as the route now
  reads the database; `test_sevdesk_settings.py` loses the setting's row; the registries of the route tests gain the four routes. No
  scenario, golden or recorded file changes.
- _Tests:_ BIL-54.
- _Acceptance criteria:_
  - [x] A subject created in the CRM is listed as unlinked at once; linked, it is in `GET /subjects` and previews
        without a restart.
  - [x] An unlinked subject, another spelling of a title and a link of another account each block the preview with
        `subject_without_part`, and sevDesk's parts are not read.
  - [x] A part the account does not list, a refused or failed read and an outdated expectation store nothing; of two
        writers with the same expectation one gets `subject_part_changed`.
  - [x] A link changed between preview and create is `preview_outdated`, with nothing stored or sent. A stored charge and
        its invoice stay as they are.
  - [x] `billing:read` alone cannot link or unlink.
  - [x] The command changes nothing without `--apply` or with one problem in the file, and a second `--apply` changes
        nothing.
  - [x] Mutation probes: without the account in `linked_parts`, without the check of the part list, without the
        comparison with `expected_part_id`, and with a comparison ignoring case, a named test fails each time.
        _Built (2026-12-31): also without the lock on the subject in `store_link`. A link's write touches
        `billing.subject_part` only, so no stored charge or invoice can change with it._

**SF6-3 - Payment state.** _Needs SF6-2 and SF-PAY (the invoice's type and `paidAmount` on `Invoice`)._

- _Technique:_ `Invoice` in `app/integrations/sevdesk/models.py` gains `time_to_pay` (the string `"14"` or `null`),
  `pay_date` and `send_date` (`origin` came with SF6-2); the invoice columns `sevdesk_paid_cents`,
  `sevdesk_pay_date`, `due_on`, `sevdesk_sent_at` with their revision; the refresh of SF6-2 stores them, `due_on`
  with the 14-day fallback of [Payment state](#payment-state); `display_state_expression`, `open_cents` and
  `paid_cents` in `app/services/billing/payment_state.py`, one SQL expression the invoice responses select.
  _Built (2026-12-17): `payment_read`, `due_on`, `DisplayState`, `display_state_expression` and
  `open_cents_expression` in `payment_state.py`; the invoice reads (`InvoiceRead` in `invoices.py`) select both
  expressions, and every invoice response carries `display_state`, `paid_cents`, `open_cents` and `due_on`. The
  revision `0032_billing_invoice_payment` also stores `sumGross` (`sevdesk_gross_cents`, decided 2026-12-21:
  `open_cents` counts from it; `sevdesk_total_cents` holds `sumGross` too since #493, also where no payment state is
  stored) and adds `ck_invoice_payment_read` (paid amount, gross sum
  and due day stored together) and `ck_invoice_sevdesk_paid_cents`; its downgrade refuses while an invoice holds a
  payment state. An issued invoice's read without an invoice date, a gross sum or a paid amount, with a paid amount
  below 0 or a `timeToPay` that is no whole number of days, is `sevdesk_unavailable` and stores nothing; a draft's
  such read stores no payment state. `timeToPay`, `payDate` and `sendDate` stay raw on `Invoice` and are parsed only
  by the refresh (`payment_read`), so a listing never fails on them._
- _Tests that change:_ the refresh tests of SF6-2 gain the stored fields.
- _Tests:_ BIL-16, BIL-31, MIG-1 to MIG-4.
- _Acceptance criteria:_
  - [x] One test per row of the display-state table, on SP-SD's recorded invoices (`read-back-28`, `-158`, `-195`,
        `-163`, `-168`) and a derived overdue case; no recorded fixture changed.
        _`test_a_refresh_stores_the_payment_state_and_the_display_state_follows_its_table`, one row per table row._
  - [x] `due_on` is `invoiceDate` plus `timeToPay` in Berlin days; on `read-back-158`, whose `timeToPay` is `null`,
        it is `invoiceDate` plus 14 days.
  - [x] A failed or unparsable read stores nothing (PD7); amounts pass through `Money`, no `float` (architecture
        test).
  - [x] Mutation probe: with `<=` for the overdue comparison, a named test fails
        (`test_a_refresh_stores_the_payment_state_and_the_display_state_follows_its_table[open on its due day]`).

**SF6-4 - The invoice list for the screens.** _Needs SF6-3 and SF5-5._

- _Technique:_ `GET /invoices` with `InvoiceListParams` (`view`, `q`, `payer_id`, `kind`) and the newest-first
  order; `GET /invoices/summary` with `sending_enabled` (`false` until SF6-8); the detail's positions and history
  ([The invoice list](#the-invoice-list)); reconcile's answer lists the candidates when it stays `unknown`. `q`
  matches the number and the payer through a CRM read `party_ids_matching(session, q)` in
  `app/services/crm/names.py`; the word rule of `q` moves out of `_filters` in `app/services/crm/parties.py` into
  that module, so `list_parties` and `party_ids_matching` apply the same rule.
- _Tests that change:_ `NOT_AGGREGATE_WRITES` in `tests/db/crm/test_crm_write_services.py` gains
  `names.party_ids_matching`; the reconcile tests of SF6-2 see the candidates; the registries of the billing route
  tests gain the summary route.
  _Built (2026-12-17): `InvoiceView`, `in_view`, `invoice_summary`, `get_invoice_detail` and `history` in
  `invoices.py`; `InvoiceRead` gains `payer_name` and `lesson_count`, so every invoice response carries them, and the
  detail answers `positions` and `history`. The word rule is `words_match` in `names.py`, which `_filters` and
  `party_ids_matching` both apply. `q` matches when every word is in the sevDesk number, or every word matches the
  payer by that rule. Reconcile answers `{invoice, candidates}` (`Reconciled`, `Candidate` in `invoice_actions.py`),
  as refresh answers `{invoice, differences}`. `MAX_SEARCH_LENGTH` moved to `app/api/v1/common/pagination.py` (from
  `app/api/v1/crm/params.py`), shared by both searches. Without `billing.invoice.kind` (SFP-2a), the item's `kind`,
  `prepaid_account_id` and `topup_minutes` and the filter `kind` join with SFP-2a - built with it (2026-12-17)._
- _Tests:_ BIL-32, CRM-12.
- _Acceptance criteria:_
  - [x] Each `view` returns exactly its display states and flags; the summary's counts equal each view's `total`.
        _`test_each_view_holds_exactly_its_display_states_and_flags_and_the_summary_counts_its_total`, one row per
        view._
  - [x] `attention` holds no `failed`, `cancelled` or `discarded` invoice, whatever its flags, and a `created`
        or `issued` one with `drift` (_added 2026-12-10_).
  - [x] The open sum is the sum of `open_cents` over the `open` view - `open`, `partly_paid` and `overdue` - with a
        partly paid invoice counted by its rest (test).
  - [x] `lesson_count` counts a cancelled invoice's voided charges; a position names its student.
  - [x] The order is newest first with a stable tie-break; a page of 50 costs a fixed number of statements.
  - [x] The history holds only what stored columns say.
  - [x] `GET /crm/parties?q=` answers as before. _The CRM's list tests, unchanged._

**SF6-5 - The scheduled refresh.** _Needs SF6-3 and SF4-4. M17 is approved (2026-12-13), with one run a day;
ADR 0013 on scheduled sevDesk reads, written with this slice, is accepted (2026-12-21). As M23 decides it (approved
2026-12-13, as proposed), the job's refresh posts a top-up's credit at issue as any refresh does; whichever of this
slice and SFP-2b lands second proves it (BIL-33), with a mutation probe._

- _Technique:_ `REFRESH_INVOICES`, `refresh_invoices_job`, `REFRESH_AT`, `REFRESH_BATCH` and `RefreshCounts`
  in `app/services/billing/jobs.py`, registered in `HANDLERS`, stored at the start ([Payment state](#payment-state));
  the columns `sevdesk_missing` and `refresh_attempted_at` with their revision, set by every refresh - the route's
  too - and the `attention` view gains `sevdesk_missing` on a `created` or `issued` invoice; `record_sync` for
  `invoice_refresh`; the ADR in `docs/decisions/` with the next free number. `AGENTS.md`'s sentence on
  `just worker-jobs` names sevDesk.
- _Tests that change:_ the refresh and list tests of SF6-2 and SF6-4 gain the two columns.
  _Built (2026-12-17): the handler, `last_refresh_at`, `next_refresh_at`, `store_refresh` and `REFRESH_TIME_LEFT`
  (3 min before `HANDLER_TIMEOUT`, which moved to `app/services/jobs/handler.py` so billing's handler can count on it)
  in `jobs.py`; revision `0034_billing_invoice_refresh`, whose downgrade drops both columns and
  `ck_sync_state_failure`, the check on the failure codes. The job connects once
  and hands the confirmed client to `refresh_invoice` for each invoice, in a transaction of its own; any failure of one
  invoice - a failed read, or one that cannot be stored - is rolled back to a savepoint and stores only
  `refresh_attempted_at`; only a database that cannot take that stamp raises. The refresh route's `404` stores
  `sevdesk_missing` and answers `200` with empty `differences` - it answered `invoice_state` (SF6-2) - since a raised
  error would roll the flag back. `GET /sync-status`'s `invoice_refresh.counts` is typed (`refreshed`, `missing`,
  `failed`). SFP-2b is not built, so the M23 criterion waits for it._
- _Tests:_ BIL-27, BIL-32, BIL-33, MIG-1 to MIG-4.
- _Acceptance criteria:_
  - [x] A run refreshes at most `REFRESH_BATCH` of the due invoices, never tried first, then oldest attempt; one
        attempted since the last `REFRESH_AT` is not due.
  - [x] A run stores one successor: at once when due invoices remain at `REFRESH_BATCH` or at the timeout, else -
        also after a failed identity check - at the next `REFRESH_AT` (09:00 Berlin), across a change of daylight
        saving time too (one test each).
  - [x] Each invoice commits on its own: a `404` sets `sevdesk_missing` and voids nothing; a read error of one
        invoice is counted and moves its `refresh_attempted_at`; a run where one invoice keeps failing still
        refreshes the others (one test each).
  - [x] A run never reconciles, discards, marks cancelled or voids a charge - not on a `404`, a `401` or a `5xx` -
        and records a failing run only when the identity check fails or every read it tried failed.
  - [x] `attention` holds a `created` or `issued` invoice with `sevdesk_missing`, and no `discarded` one that keeps
        the flag (_added 2026-12-10_).
  - [x] Without a token, or with `SEVDESK__MODE=fake`, the start stores no refresh; with one, it stores the refresh
        due at the next `REFRESH_AT`, and a pending one keeps an earlier time.
  - [x] The ADR exists, amends ADR 0010 point 4 for scheduled sevDesk reads only, records decision AM (M24), says
        that the daily `REFRESH_AT` is the due time of a successor the handler stores - no schedule in the queue
        (ADR 0011 point 1) - and the index lists it. _ADR 0013, accepted by the maintainer on 2026-12-21._
  - [x] Once SFP-2b exists - in whichever of the two lands second (M23): a run that sees a top-up issued posts its
        credit once, a second run posts nothing, and no run voids an entry; with the job's refresh skipping the credit,
        a named test fails. _Proved by SFP-2b, which landed second._
  - [x] Mutation probe: with the job calling reconcile on an `unknown` invoice, a named test fails.

**SF6-6 - Dunning level.** _Needs SF6-3 and SP-SD2 (Q25)._

- _Technique:_ as Q25 is answered: the field or document the level is read from, `dunning_level` with its
  revision, the refresh stores it, the list and detail show it, and the detail's history gains an entry "dunning
  level n" - dated with the reminder's date if Q25 shows that sevDesk reports one, else undated like "partly paid".
- _Tests:_ BIL-36, MIG-1 to MIG-4.
- _Acceptance criteria:_
  - [ ] On S30's recorded fixtures the level reads 1 and 2; an invoice without a reminder reads `null`.
  - [ ] A level that does not parse stores nothing.
  - [ ] A level-1 fixture shows one dunning entry in the history; an invoice without a reminder shows none.
  - [ ] Mutation probe: with a missing level defaulted to 0, a named test fails.

**SF6-7 - The PDF.** _Needs SF6-1 and SP-SD2 (Q24). As M24 decides it (approved 2026-12-13, as proposed;
decision AM)._

- _Technique:_ `SevdeskClient.invoice_pdf` - the read Q24 settles, with `preventSendBy` - and
  `GET /invoices/{invoice_id}/pdf` answering `application/pdf` with `Cache-Control: no-store`. If Q24 shows that
  `getPdf` returns the current document only after `render`, the route would write to sevDesk - not sent in
  `dry_run` - and this slice stays pending until the maintainer decides it again in M24.
- _Tests that change:_ the registries of the billing route tests gain the route.
- _Tests:_ BIL-17, BIL-34.
- _Acceptance criteria:_
  - [ ] The request carries `preventSendBy`; the document is passed on and not stored or logged.
  - [ ] An invoice without a sevDesk id is `invoice_state`; a failed read is `502 sevdesk_unavailable`.
  - [ ] Mutation probe: with `preventSendBy` dropped from the request, a named test fails.

**SF6-8 - Sending.** _Needs SF6-3 and SP-SD2 (Q20 to Q23). M13 is approved (2026-12-13, as proposed): the mail's
recipient and text; the text's words stand in [Invoice mail](#invoice-mail) first. M22 is approved (2026-12-13, as
proposed): a draft changed after its preview is not sent. May be split into a stack: the client's send call, then the
route._

- _Technique:_ `send_state`, `send_requested_at`, `send_principal_type`, `send_principal_id` with their revision
  (enum dropped on downgrade); `BillingSettings.send_invoices` and its line in `.env.example`, read by the summary's
  `sending_enabled`; the send call in `SevdeskClient` as SP-SD2 chose it; `send_invoice` in
  `app/services/billing/sending.py`, taking the `Database` and opening two short sessions, the first reading the
  invoice row `FOR UPDATE`; the send refuses a draft with `drift`, also when a refresh before it commits `pending`
  sets it (M22) - and stops when that refresh answers `missing`, since a `404` raises no error since SF6-5; `POST /invoices/{invoice_id}/send`; reconcile learns a send; the mail texts in
  `texts.py` as approved; `InvoiceSendingOffError` ([Sending](#sending)); the `attention` view gains a draft whose
  `send_state` is `pending`, `unknown` or `failed` (_added 2026-12-10_). The architecture test of SF6-2 allows this
  one call, from `sending.py` only. _For the maintainer_ names turning the switch on, only after knotum Site's A-U4
  is answered (M25).
  _Added 2026-12-10 (knotum Site's ask A-R12), as M13 is approved:_ `INVOICE_EMAIL_LABEL` - unless `registration.md`'s
  take-over added it first - and `invoice_recipient(session, payer_party_id)` in `app/services/billing/payers.py`,
  reading the payer's e-mail contact infos; `NoInvoiceRecipientError`, raised by the send under the row lock before
  the pending send state; the preview's warning `no_invoice_recipient` while sending is on ([Sending](#sending)).
- _Tests that change:_ the architecture test of SF6-2 named above; the reconcile tests of SF6-2 gain the send; the
  registries of the billing route tests gain the route and the new errors; the list tests of SF6-4 gain the send
  states in `attention`; the preview tests of SF5-4 gain the warning, with sending on and off.
- _Tests:_ BIL-14, BIL-20, BIL-32, BIL-35, BIL-44, MIG-1 to MIG-4.
- _Acceptance criteria:_
  - [ ] With the setting off the route answers `409 invoice_sending_off` and the transport sees nothing.
  - [ ] The pending send state is committed before the transport sees the call; the call is sent exactly once - on
        success, on an error and on a lost connection.
  - [ ] Two sends at once: one commits `pending` under the row lock, the other is `invoice_state` before any call
        (DB test with two sessions).
  - [ ] The outcome is stored only while `send_state` is `pending`; a refresh that sees status >= 200 during a
        pending send sets `issued` and leaves `send_state` alone, and the outcome is stored on the `issued` row.
  - [ ] `failed` only on proof (a `4xx`, a refusal before sending); a lost connection, a `5xx` and an unreadable
        `2xx` are `unknown`, and only reconcile resolves them; reconcile accepts a `sendDate` up to one minute
        before `send_requested_at`, not earlier.
  - [ ] Only a `created` invoice with no send or a failed one is sent; anything else is `invoice_state`.
  - [ ] A draft with `drift` is `invoice_state` before any call; so is one whose refresh inside the send sets
        `drift`, with no send state stored and nothing sent (M22, one test each).
  - [ ] A draft whose send is `pending`, `unknown` or `failed` is in the `attention` view; once issued it leaves it.
  - [ ] In `dry_run` the answer is the planned request, and nothing is stored or sent.
  - [ ] The mail's texts equal the approved blocks (`test_texts_match_the_spec`).
  - [ ] The recipient is the payer's one e-mail labelled `invoices` when there is one, even beside other e-mails;
        else the payer's only e-mail; no e-mail, two labelled `invoices`, or two with neither labelled is
        `409 no_invoice_recipient`, with no send state stored and nothing sent; a label `Invoices` or `Rechnung`
        does not count (one test each). With sending on, the preview warns `no_invoice_recipient` in exactly these
        cases, and never while it is off; a create still succeeds. No log line or message carries the address.
  - [ ] Mutation probes: without the commit before the call, with a retry, without the row lock, with every
        non-`2xx` as `failed`, and with the labelled e-mail ignored in favour of the first one, a named test fails.

### Nice-to-have (P1)

- **SF8 - No GiroCode on PayPal invoices.** Dropped at the freeze: the API has no documented switch per invoice
  (Q4). Moot since 2026-11-25: the layout prints the GiroCode on every invoice (decision K).
- **SFP-3 - "Record as sent".** Dropped at the freeze: both ways the maintainer sends move an invoice to 200 (Q13).
- **SF6-9 - Recording an invoice written by hand.** _Added 2026-12-09. Needs SF6-3._ As M19 decides it (approved
  2026-12-13, as proposed): `POST /invoices/manual` (`billing:write`) takes the lesson ids of one `manual` payer and
  the sevDesk number of the invoice the maintainer wrote; after the identity check it reads that invoice by
  number (SF-PAY's read by number), refuses unless it is one `RE` invoice of the payer's linked contact with
  status 200, 750, or 1000 with `paidAmount` above 0 (the technique below), and stores an `issued` invoice of kind
  `manual` - `billing.invoice_kind` gains the value in this slice's revision - with one charge per lesson at the
  frozen rate, in one transaction - no sevDesk write. The mockups' aggregated BuT position and timesheet stay
  sevDesk's (M19). _Amended 2026-12-10 (knotum Site's asks A-B9
  and A-B26), still as proposed:_
  - _Technique:_ `ManualInvoiceRequest` (`lesson_ids`, `sevdesk_number` on SF-PAY's number pattern);
    `record_manual_invoice` in `app/services/billing/manual_invoices.py`. It checks the lessons first - one payer
    (`mixed_payers`), each open and its payer marked in `billing.manual_payer` (`invoice_blocked`), none with an active
    charge (`lesson_charged`) - then reads the invoice by number and, in one transaction, stores the invoice with
    `sevdesk_invoice_id`, `sevdesk_number`, `sevdesk_status`, `invoice_date`, `sevdesk_total_cents` and the payment
    state as read (SF6-3's parsing), `sevdesk_contact_id` the payer's linked contact, `delivery_from` and
    `delivery_until` the first and last lesson's Berlin day, `head_text` and `foot_text` `''`, `total_cents` the
    charges' sum; each charge at `resolve_rate`'s rate with `description` and `part_name` `''` - nothing was sent. A
    number that is not one `RE` invoice of the linked contact with status 200, 750, or 1000 with `paidAmount` above 0,
    an invoice whose sevDesk id an invoice row already holds (`sevdesk_invoice_id`, not `sevdesk_number`, which
    stays `NULL` on a created invoice until a refresh reads its number), also when two records race - the insert
    runs in a SAVEPOINT and a `uq_invoice_sevdesk_invoice_id` violation is translated to the same `422`, as
    `violated_constraint` in `app/core/db/integrity.py` reads `uq_lesson_student_start` for `lessons.py` - or a `sumGross`
    (amended 2026-12-24, #493; was `sumNet`) other than the charges' sum to the cent is
    `422 sevdesk_invoice_not_recordable`
    (`SevdeskInvoiceNotRecordableError`), with nothing stored; a different authority rate is set first as the
    lessons' own rate (PD3). The refresh of a `manual` invoice - a person's or
    the job's - reads no positions and sets `drift` only on a gross sum that differs _(gross alone: decided 2026-12-25,
    #493)_ ([Invoice states](#invoice-states)). The revision adds `manual` to `billing.invoice_kind`; its
    downgrade recreates the type without it and refuses while a row holds it.
  - _Tests that change:_ the refresh tests of SF6-2 and SF6-5 gain a `manual` invoice; the registries of the billing
    route tests gain the route and the new error.
  - _Tests:_ BIL-14, BIL-37, MIG-1 to MIG-4.
  - _Acceptance criteria:_
    - [ ] The lessons leave the open list; a second record of a lesson is `lesson_charged`, also when two records
          race (DB test with two sessions); a lesson of a payer not billed by hand is `invoice_blocked`.
    - [ ] Each of these is `sevdesk_invoice_not_recordable` with nothing stored (one test each): no invoice under the
          number, several, another type, another contact, a payer without a linked contact, a draft, status 1000
          with nothing paid, a number already recorded, the number of a created invoice whose `sevdesk_number` is
          still `NULL`, a `sumGross` (amended 2026-12-24, #493; was `sumNet`) one cent off. The message
          names no number, id or sum.
    - [ ] Two records of one number with different lessons race: one is stored, the other is
          `sevdesk_invoice_not_recordable` with nothing stored (DB test with two sessions).
    - [ ] A failed or refused read is `502` with nothing stored; no sevDesk write is sent (the transport sees only
          reads).
    - [ ] A refresh of a `manual` invoice whose sum still matches leaves `drift` unset although its positions differ;
          a gross sum one cent off sets it _(gross alone: decided 2026-12-25, #493)_; it changes no charge.
    - [ ] `mark-cancelled` reopens the lessons as for any invoice; reconcile, `discard` and send are `invoice_state`.
    - [ ] Mutation probes: with the sum check dropped from the record, with positions compared on a `manual`
          refresh, and with the duplicate check made on `sevdesk_number` instead of `sevdesk_invoice_id`, a named
          test fails.
- **SFP-2c - Credit in hours.** _Added 2026-12-09. M20 is approved (2026-12-13, as proposed); needs SFP-2b._
  `GET /prepaid-accounts...` gains `hours_left`, the balance at the account's rate - a family's children share one rate;
  should two ever differ, the highest valid today among the account's children (the basis of M11) - in whole quarter
  hours rounded down, and the top-up's `hours_total` from its positions, on the invoice item beside `topup_minutes`;
  the balance stays money (decision S), and the rate model stays one rate per student (decision E). _Tests:_ BIL-41.
  _Built:_ `account_rate_cents` in `prepaid.py` is the one rate of `low_credit` and `hours_left`; both fields are exact
  decimal strings of hours, as a position's `quantity`; no migration.
  - _Acceptance criteria:_
    - [x] A balance that is no whole quarter hour shows the quarter hours below it; a negative balance shows no hours
          (`null`), one of 0 shows `0` (_decided 2026-12-21_).
    - [x] No stored hour.

### Future considerations (P2)

v1.1 and later, none of it designed here: how long billing data is kept and how a person's data is erased
([M10](#for-the-maintainer)); the statement for families (text, PDF, mail, the portal with `billing:read:own`);
booking payments and Storno from the knotum API; a low-balance forecast ("reicht bis" in mockup A2); an invoice
event log, and "replaced by" between a cancelled invoice and its successor; a refresh that lists invoices instead
of reading each (Q27); reopening an account; refunding credit and the Storno path when closing; hour packs; prepaid
and postpaid under one payer; an overdraft limit; e-invoices for authorities; bookings made in the portal so that
names always match; a tutor per lesson.
_Amended 2026-12-13: "importing invoices written before the cut-over (M18)" left this list; none is imported._

## Test contract

_Added 2026-12-09._ The billing rows live in `docs/testing.md` (from the test-budget stack): BIL-1 to BIL-21 guard
what is built, and that file's rule holds - a slice adds its rows before its first test. The amendment of
2026-12-09 adds the rows below, each with the slice that adds it, and changes two; that of 2026-12-10 adds BIL-42,
BIL-43 and BIL-44 and widens BIL-30, BIL-32 and BIL-37; that of 2026-12-12 adds BIL-45; that of 2026-12-13 widens
BIL-35 (M22) and settles BIL-33 (M23); SF5-1 adds BIL-46 (2026-12-16); SF5-3, whose slice had no row, adds BIL-47, and SF5-4, likewise, BIL-48; SF4-6, likewise, BIL-49 (2026-12-16); SF6-1, likewise, BIL-50 (2026-12-17); SF6-2, likewise, BIL-51 (2026-12-17); SFP-2a, likewise, BIL-52 (2026-12-17); SF2-8 adds BIL-53 (2026-12-17). `$`
marks a row that costs money, rights or data when it is wrong: its tests get a mutation probe.

| Id | Contract | Layer | Slice |
|---|---|---|---|
| BIL-22 $ | A person's decision stamps `confirmed_at`, `planned` clears it, the import never sets it; "not confirmed yet" lists exactly the ended lessons nobody decided. | DB | SF2-4 |
| BIL-23 | A lesson read carries its stored payer, its planned time, its calendar state and the names the CRM shows, at a fixed number of statements per page. | DB | SF2-4 |
| BIL-24 $ | A cancellation's kind, status, time and channel agree, in the request and in the database; recording one never makes a lesson billable unless sent; a status set through `PATCH` clears it; `minutes_before` is exact. | Unit, DB | SF2-5 |
| BIL-25 $ | The 24-hour suggestion has its boundary at 1440 minutes (1440 is in time), suggests billable for a no-show, nothing for a family cancellation without a time, and is never stored and never sets `billable`. | Unit, DB | SF2-6 |
| BIL-26 $ | `Abgesagt` is stored only for a recorded `cancelled` lesson with an occurrence; the job reads first, only adds, keeps the other categories, writes at most once, only on the confirmed calendar's path, writes nothing in `dry_run`; the import does not flag its own lesson for it, and flags a cancellation taken back, never reversing it, until it agrees or is dismissed. | Integrations, DB | SF2-7 |
| BIL-27 | The import and the refresh run by themselves: one successor per run, a failure recorded and reported once per outage, never the end of the chain; one invoice's failure never stops the others; the sync status holds no message, id or name. | DB, workers | SF4-4, SF6-5 |
| BIL-28 $ | A vanished appointment never takes a started lesson with it; a `not_held` lesson's vanishing needs no decision; a flagged vanishing clears only by a dismiss; a lesson that outlived its appointment is not removed. | DB | SF4-5 |
| BIL-29 $ | Amounts on lesson reads, lists and the quote equal the preview's to the cent, and a lesson with an active charge shows the price its charge froze; none of them stores anything or calls sevDesk. | DB | SF5-5 |
| BIL-30 $ | Every open lesson is in one block; the sums and the summary agree with the lessons, and the ready numbers hold no blocked block; a deferral groups, never blocks a create, and ends on its day; a block without a payer is never deferred, and a `PUT` with `until_next_lesson` on the Berlin day it was read is never refused; a deferred party cannot be deleted; the blocks at a fixed number of statements per page. | DB | SF5-6 |
| BIL-31 $ | A refresh stores the payment state sevDesk reported, through `Money`; the display state follows its table; a failed or unparsable read stores nothing. | Integrations, DB | SF6-3 |
| BIL-32 | Each view of the invoice list returns exactly its display states and flags, newest first, and `attention` no final invoice and no accepted top-up; the summary equals the views, and its open sum counts a part payment's rest. | DB | SF6-4, SF6-5, SF6-8, SFP-2b |
| BIL-33 $ | The scheduled refresh never reconciles, discards, marks cancelled or voids - a `404` only flags; it posts a top-up's credit only as any refresh does (M23). | DB | SF6-5, SFP-2b |
| BIL-34 $ | The PDF read never marks an invoice sent, and stores and logs nothing of the document. | Integrations | SF6-7 |
| BIL-35 $ | A send happens only with the switch on, only for an unsent draft without `drift`, also after its refresh inside the send (M22), as ADR 0010's four steps under a row lock, sent once even for two clicks; its outcome is stored only while pending, also when a refresh issued the invoice meanwhile; `unknown` is resolved only by reconcile; `dry_run` sends nothing. | Integrations, DB | SF6-8 |
| BIL-36 $ | The dunning level is what sevDesk reports, or nothing. | Integrations, DB | SF6-6 |
| BIL-37 $ | An invoice written by hand (M19) is recorded only after sevDesk shows it, issued, for the payer's contact with the sum of its lessons' charges, and charges its lessons once; its refresh compares the gross sum only _(gross alone: decided 2026-12-25, #493)_. | Integrations, DB | SF6-9 |
| BIL-41 | `hours_left` is the balance divided by the highest rate valid today among the account's children, rounded down to whole quarter hours, `null` on a negative balance; nothing stores hours. | Unit, DB | SFP-2c |
| BIL-42 $ | A credit account's balance on its read equals its own entries minus its own charges, also beside other accounts; its `students` are exactly the students for whom `resolve_payer` answers its payer; a payer is billed by hand or has an open account, never both, also when the two writes race (`payer_billed_by_hand`, `prepaid_account_already_open`); `low_credit` is the hint of M11 - never on a closed account or with a top-up pending - and its filter agrees with the item. | DB | SFP-1a, SFP-1b, SFP-2b |
| BIL-43 $ | A top-up's credit is rebooked only by `accept-sevdesk-amount`, after its own read of sevDesk shows the issued top-up with another sum; a read that fails, one that another read stored meanwhile contradicts, or the same sum changes nothing; a top-up cancelled in sevDesk gets no credit; an issued top-up's refresh never sets `drift`. | Integrations, DB | SFP-2b |
| BIL-44 $ | The invoice mail goes to the payer's one e-mail contact info whose `label` is exactly `invoices` (`INVOICE_EMAIL_LABEL`, compared as stored, case included); without one, the payer's only e-mail; no e-mail, several labelled `invoices`, or several with none so labelled: no recipient; without a recipient the send is refused before its pending state, stores nothing and sends nothing, and the preview warns of it while sending is on. | DB | SF6-8 |
| BIL-45 $ | A cancellation's reason is `emergency`, `school`, `other` or none - never free text - and only on a `cancelled` lesson with a kind, in the request and in the database; a `PUT` without it and a status set through `PATCH` clear it; nothing computes with it. | Unit, DB | SF2-5b |
| BIL-46 $ | Every golden scenario (`tests/billing/scenarios/`) loads and validates against its schema, and together they cover every case SF5-1 names; from SF5-2 the builders plan each scenario's invoice exactly - positions, descriptions, quantities, prices, amounts, texts, dates and total - and from SF6-1 the `saveInvoice` request equals its planned request. | Unit | SF5-1, SF5-2, SF6-1 |
| BIL-47 $ | A lesson has at most one active charge (`uq_lesson_charge_active`), and a voided charge frees it (money rule 5). A lesson is open while it is billable, has ended and has no active charge; `GET /billable-lessons` lists every open lesson once, with its route (`invoice`, or `manual` for a payer billed by hand); a lesson with an active charge on an invoice cannot be edited (`lesson_charged`); the import never changes or deletes a lesson with a charge, a voided one included; a rate change touches no charge. | DB | SF5-3 |
| BIL-48 $ | The invoice preview changes no row and reads sevDesk only for a selection without a blocker; the same state gives the same fingerprint, and a changed rate, duration, payer, sevDesk contact or part name another (money rule 2); every blocker of the closed list is reported at once with its lessons, `payer_changed` warns and blocks nothing, lessons of two payers are `mixed_payers`; a failed sevDesk read is `502 sevdesk_unavailable`, a refusal - no token, another account - `502 sevdesk_refused`, and neither stores anything; `SEVDESK__MODE=fake` answers from the fake client and sends nothing, and is refused with `SEVDESK__ACCOUNT=live`; the fake mode previews, creates and reads back in-process and sends nothing, and creates only on a local database (_proposed in SF6-1's PR_). | DB, Unit (integrations) | SF5-4 |
| BIL-49 | An item of the calendar list carries the appointment's length as a lesson's minutes - `null` for an all-day entry and a length no lesson can have - and its lesson's student's name, `null` without a lesson, at a fixed number of statements per page. | DB | SF4-6 |
| BIL-50 $ | Creating a draft commits its pending row and charges before `saveInvoice` leaves, sends it once and never again, and stores its outcome only on a row still `pending`: `failed` - charges voided - only for a `4xx` or a refusal before sending, `unknown` - charges kept - for anything else; two creates of one lesson charge it once, the other is `lesson_charged` before any call; a blocker or an outdated fingerprint - also one a change committed while the create waits for its lessons makes - stores and sends nothing, and so does a create that could not send its draft (no hour unit, no contact person), which is `sevdesk_refused`; the gross and the net sum read back each equal the local total to the cent and the number of positions the one submitted, else `drift`; `dry_run` answers the planned draft and stores and sends nothing; only the create takes the `Database`. | DB, Unit | SF6-1 |
| BIL-51 $ | An action on a stored invoice voids only on proof read from sevDesk, and a read that fails or is incomplete changes nothing: reconcile reads the frozen contact's whole list, binds exactly one draft whose gross sum, net sum and positions - quantity, price, description - equal the charges, fails the invoice only when the list holds no candidate, and refuses a `pending` row while its create's sevDesk calls may still run and an `unknown` row for 15 minutes from its insert; refresh never changes a charge and sets `drift` exactly when the gross sum, the net sum or the positions differ, naming which; discard voids a draft only after sevDesk's `404`; mark-cancelled voids an issued invoice only on one `SR` that names it and negates its gross sum exactly; no other action changes an issued invoice's charges or snapshot. | DB | SF6-2 |
| BIL-52 $ | A top-up's preview refuses quarter hours unless its total pays the account's minus exactly, a total below 1 cent (`topup_amount_out_of_range`), a child the account's payer does not pay for now - another payer's, one with a second payer, a person without the student role (`mixed_payers`) - and a closed account (`prepaid_account_closed`), all before sevDesk is read; it reports a payer without a sevDesk contact and a subject without a part as blockers, with no invoice and no sevDesk read; without positions it proposes the composition of the last top-up that sevDesk may hold - not a failed one - and that is in whole hours, no remainder top-up, at today's rates, and none without one. | DB | SFP-2a |
| BIL-53 $ | A person's write leaves a lesson `held` only from 30 minutes before its start - exactly 30 minutes included - on create, tick and move alike; one that starts later is `lesson_not_started` and stores and charges nothing; a cancellation is never refused for its time; the list's and the quote's `holdable` answer the same rule. | DB | SF2-8 |
| BIL-54 $ | A label is billed only to the part its CRM subject, by exact title, is linked to in the expected sevDesk account: another account's link, another spelling and an unlinked subject are `subject_without_part`, never another part. A link is stored only for a part the confirmed account lists, and only over the part the caller saw; a link changed after the preview makes the create `preview_outdated`; no link change moves a charge or an invoice. The transition command writes nothing without `--apply`, and nothing at all when one label has a problem. | DB | SF5-7 |

- **BIL-9 changes with SF4-5:** an untouched planned lesson follows a vanished appointment only before it starts.
- **BIL-20 changes with SF6-8:** the client's writes are `saveInvoice` and the one send call; nothing cancels,
  reminds, books or deletes.
- **BIL-20 changes again with RG-9 of [`registration.md`](registration.md):** the client's writes are `saveInvoice`,
  the send call of SF6-8 and the three contact creates.
- BIL-38 to BIL-40 are defined in [`registration.md`](registration.md).
- **BIL-6** covers the invoice and the charge from SF5-3 on, the payer deferral from SF5-6 on.

## Decided (formerly open questions)

SP-CAL and SP-SD move each answered question here, with the fixture that shows it.

| Id | Question | Answer | Fixture |
|---|---|---|---|
| Q1 | Which `invoiceNumber` does the API return for a draft, for a second draft, and after issue? | A draft created through the API reads `null`, the second one too. A draft the maintainer opens in the new editor gets the next number at once; in the old editor a draft needs a number before preview, PDF or sending; sevDesk proposes the next one (the maintainer typed `12` into one by hand, `read-back-73`). After issue the number is final. The sequence's `nextSequence` does not move with numbered drafts. | `read-back-28`, `-80`, `numbers-129`, `-131`, `read-back-61`, `read-back-158`, `read-back-163`, `sequence-144` |
| Q2 | Placeholders, markup and title in texts set through the API. | The dictionary holds `[%VOLLEANREDE%]`, `[%ZAHLUNGSZIEL%]`, `[%KONTAKTPERSON%]`, `[%RECHNUNGSNUMMER%]` and `[%BETRAG%]`; `[%DOKUMENTENNUMMER%]` is not listed but resolves as well. Each resolves when sevDesk renders - in head and foot text, inside a link target (`re=` empty on a draft, the number once issued; `betrag=97,50%20EUR`), and in `header` (`Rechnung Nr. RE-1007` once issued). Without a salutation on the contact `[%VOLLEANREDE%]` reads `Sehr geehrte Damen und Herren`; `[%ZAHLUNGSZIEL%]` printed the invoice date on drafts sent without `timeToPay`; a draft with `timeToPay` was not rendered. `<strong>`, `<i>`, `<a href>` and `<br>` render; `<em>` renders too but the old editor drops it on save (Verified behavior). A draft's PDF is titled as a draft; an issued one prints `header`. | `discovery-08`; the rendered PDFs (`pdf-79`, `pdf-179`, `pdf-228`), which stay outside the repository |
| Q3 | Does sevDesk keep a draft number set from its sequence? | Yes: `RE-1000` and `RE-1001`, set back to back, were issued in reverse order and kept. sevDesk's next proposal follows the highest number (`RE-1002`). A number already taken is replaced at issue (`RE-1003` became `RE-1005`). The format is `RE-%NUMBER`. | `numbers-127` to `-131`, `read-back-153`, `-158`, `-163`, `-168`, `-173`, `-200` |
| Q4 | GiroCode and bank block under an own foot text; the GiroCode per invoice. | The bank block (bank, IBAN) is printed in the footer under an own foot text. No trial PDF carried a GiroCode - draft or issued, transfer or PayPal - not even with the document's switch "EPC-QR-Code (GiroCode)" on and IBAN and BIC entered. The render names a per-document parameter `epcQrCode` (yes or no), but `PUT /Invoice/{id}/changeParameter` documents only `language`, `template`, `letterpaper` and `payPal`: the API has no documented switch per invoice. Whether the real account still prints its GiroCode under an own foot text, the maintainer sees on the first real draft (SF6). Since 2026-11-18 the invoice layout prints the GiroCode (decision K). | `pdf-209`, `pdf-224`, `pdf-228` |
| Q5 | The part per subject; a position with `part` and no `name`. | `GET /Part` gives id, name (`Mathe-Online`), unit and price. A position sent with `part` and without `name` is accepted and shows **no** name - sevDesk does not take the part's. The real ids the maintainer reads in the account; the doctor lists no parts. | `discovery-07`, `invoice-variants-43`, `-44`, `-138`, `-139`, `pdf-107` |
| Q6 | The ids of the unit `Std` and of the contact person. | `GET /Unity` lists the units (`Std`, `UNITY_HOUR`) and `GET /SevUser` the users, though the description lists neither; `just sevdesk-doctor` checks the configured ids. | `discovery-05`, `discovery-06` |
| Q7 | Is `GET /SevClient` the identity read? | Yes: it names the account and its company name, and its id equals `sevClient` on `SevUser` and `ContactCustomFieldSetting` - shown by `just sevdesk-doctor trial --discover` and by the identity check passing before every step run. The fixtures show the reads' shape only: the recorder writes every account id as `0`. | `identity-01`, `-02`, `custom-fields-04`, `discovery-06` |
| Q8 | Does the trial run bookkeeping system 2.0 with the functions of "Buchhaltung Pro", like the real account? | Yes: both report 2.0 - the trial in the run, the real account in the maintainer's `just sevdesk-doctor live` (2026-11-11), which runs "Buchhaltung Pro". | `version-03` |
| Q9 | The exact name of the Outlook category for a late cancellation, and whether Graph delivers `categories` for the lesson calendar. | `Abgesagt`, for a late cancellation and a no-show alike (decision M); Graph delivers `categories`. The category only presets the status; the maintainer decides in the portal. | G3 |
| Q10 | The `customerInternalNote` filter; the contact's drafts. | The filter works as `customerInternalNote` (the description spells it `customerIntenalNote`) and matches the whole value: the run's tag lists 21 invoices, not the draft whose note carries a suffix. A cancellation copies the note, so it is listed too. The contact's drafts (`contact[id]`, `status=100`, `countAll`, `limit=1000`) came back complete, `total` equal to the count; without a status filter too: 22 of 22, the `SR` included. | `cut-connection-140`, `-141`, `read-back-155`, `deleted-read-187` |
| Q11 | Does `DELETE` work on a draft? | Yes: `200` with `{"objects": [null]}`; afterwards `404` and gone from the listing. | `delete-147`, `-148`, `deleted-read-149`, `-150` |
| Q12 | How does a cancelled invoice read? | The original reads status 1000, `paidAmount` 0 and `payDate` null - like a paid invoice but for the amount. The cancellation is an own invoice: `invoiceType` `SR`, `origin` the original, the next number of the same sequence (`RE-1004`), negative sums and prices, status 1000. | `read-back-168`, `-169`, `read-back-190`, `-191` |
| Q13 | Does the maintainer's way of sending move an invoice to 200? | Yes. Issued as a downloaded PDF (`sendType` `VPDF`) the invoice reads 200, `enshrined` set at once. The mailed one (`VM`, with `sendDate`) was read only after its payment, at 1000 - at least 200 either way, which is what credit needs (decision T). A partial payment reads 750, a full one 1000 with `paidAmount` and `payDate`. | `read-back-158`, `-163`, `-195` |
| Q14 | Types in responses; error bodies. | Sums, prices, quantities, rates and statuses are strings (`"97.5"`), `paidAmount` is a JSON number. sevDesk's sums equal the local cents. Errors met: a missing NOT NULL column `400`, a validation error `422`, both `{"error": {"message": ...}}`; a wrong token `401` with `{"status", "message"}`. No `5xx` was met, so none is proven to be a rejection. | `rounding-45` to `-47`, `invoice-24`, `error-bodies-142`, `-143` |
| Q15 | The time zone of `deliveryDate`; a top-up's delivery date. | sevDesk keeps calendar days and returns them at midnight Berlin time with that day's offset: `2025-03-30` `+01:00`, `2025-10-25` to `-26` `+02:00`, `2025-12-31`. A top-up of today carries the invoice date as delivery date (the maintainer): `delivery_from` on a top-up is the draft's day. | `delivery-dates-53` to `-58` |
| Q16 | Which Graph id stays the same when an occurrence of a series moves? | All three: `id`, `iCalUId` and `seriesMasterId`; the occurrence becomes an `exception`. `calendar_event.external_id` is the event `id`, the one `calendarView` addresses. | G2 |
| Q17 | A draft deleted in the UI. | `GET /Invoice/{id}` answers `404`, and it is gone from the contact's list. | `deleted-read-125`, `-126` |
| Q18 | Which listings answer `countAll=true` with `total`? | `/Part`, `/ContactCustomField` and `/Invoice` do; `/Invoice/{id}/getPositions` does not (`total` null). | `discovery-07`, `payment-methods-19` to `-21`, `read-back-29`, `-30` |
| Q19 | Does `GET /Invoice` filter by `invoiceNumber` - exactly, every type and status included - and what does it answer for a number that does not exist? | Yes, exactly: in the maintainer's read-only `just sevdesk-doctor live --invoice-number` run of 2026-12-15 on the real account, an open, a paid and a cancelled invoice's number each listed one entry - an exact match, type `RE`, status 200, 1000 and 1000 - and a number no invoice carries listed nothing (`info`). No draft shared a number in the run. | None: the doctor prints counts, match, type and status only; the listing's shape stays the documented one in `tests/fixtures/sevdesk/documented/`. |
| Q29 | Does a `PATCH` of `categories` on an occurrence of a series through the app's grant make it an exception carrying `Abgesagt`, and keep the other occurrences as they are? | Yes: seen in the test rounds, on one occurrence each in two series and again in two later rounds. Exactly one occurrence becomes an exception with `Abgesagt`; categories, times and ids of the others stay. Only the `lastModifiedDateTime` of the unchanged occurrences moves along; the import does not use it. _Answered 2026-12-26._ | None: no records were kept. |
| Q30 | Does the location's Exchange grant (ADR 0011 point 5) cover a write to the lesson calendar of `GRAPH__MAILBOX`? | Yes, for the test mailbox: seen in the test rounds, the write on the calendar-scoped path was accepted. Not shown for the tutoring mailbox, where the write is armed only once the lesson calendar is named; the tagging's category writes there went out on the mailbox-wide path. That the writes on both mailboxes used this grant is a conclusion from ADR 0011, not an observation. _Answered 2026-12-26._ | None: no records were kept. |

## Open questions

### For the spikes

SP-CAL and SP-SD answered every question of their time ([Decided](#decided-formerly-open-questions)). _Amended
2026-12-09:_ the admin's goal 1 asks new ones; SP-SD2 answers Q20 to Q28 and Q31 on a new trial. Q29 and Q30 are answered (2026-12-26). A
slice that needs one does not start before its answer is here.

| Id | Question | Answered by | Blocks |
|---|---|---|---|
| Q20 | Which call sends a draft created through the API - by mail, and "mark as sent" without one - and what does the invoice read afterwards: status, `sendDate`, `sendType`, `enshrined`? | SP-SD2, S26 and S27 | SF6-8 |
| Q21 | Does a draft without a number get one when it is sent through the API, and is it the next of the sequence? If not, does decision R have to change so the knotum API sets the number the sequence proposes (Q3)? | SP-SD2, S26 and S27; decision R is the maintainer's | SF6-8 |
| Q22 | Which recipient, subject and text does the send take, and does sevDesk resolve its placeholders in them? | SP-SD2, S26, read by the maintainer in the mail received | SF6-8 and the mail's blocks (M13) |
| Q23 | What does a refused send answer, and which read proves that a send did not happen - so a lost answer can be resolved? | SP-SD2, S28 | SF6-8 |
| Q24 | Does `getPdf` without `render` return the current document of a draft and of an issued invoice, and does `preventSendBy` keep the invoice unsent? | SP-SD2, S29 | SF6-7 |
| Q25 | Where is a reminder's level read: a field of the invoice (`dunningLevel`, `reminder*` read `null` on SP-SD's invoices), or a document of its own? | SP-SD2, S30 | SF6-6 |
| Q26 | How do a part payment and the rest read: `paidAmount`, `payDate` after each, and status 750 then 1000? | SP-SD2, S31 | none (SF6-3 is built on `read-back-195` and `-163`; a mismatch is recorded again) |
| Q27 | Does `GET /Invoice` without a contact filter page by status, with `total`? | SP-SD2, S32 | none (P2) |
| Q28 | What does a second send of an issued invoice do? | SP-SD2, S33 | none (M16) |
| Q31 | What do `invoiceDate` and `timeToPay` read on an invoice the knotum API created (`timeToPay` 14) after the old editor's issue and after the API's send? Every issued invoice of SP-SD's run reads `timeToPay` `null`. | SP-SD2, S26 and S30 | none (SF6-3 falls back to 14 days, decision L; a different answer changes `due_on`'s source) |
| Q32 | Does an invoice read carry its `currency`, and what does a top-up switched to another currency in sevDesk read? The recorded fixtures scrub `currency`, so the refresh reads none and credits a top-up's gross sum as euro cents. _Added 2026-12-17 by SFP-2b's review._ | A new recording on the trial | none (until then a top-up is issued in euro only; a different answer adds a currency check before the credit) |

### Before SF-PAY's release

Added 2026-11-25. SF-PAY was built before Q19 was answered, and its release waited for the answer. Answered on
2026-12-15 by the maintainer's run, Q19 moved to [Decided](#decided-formerly-open-questions) and
[Verified behavior](#verified-behavior); nothing waits here. What follows says how to read the doctor's output, should
it run again.

The expected output, line by line as the doctor prints it (`<number>` stands for the number asked). An existing
number lists its invoice, with the exact match and type `RE`:

```text
ok   invoice number <number>: 1 listed - exact match yes, type RE, status 200
```

The status is the invoice's: 200 open (750 partly paid), 1000 paid, and 1000 for a cancelled original too - the
cancellation (`SR`) carries the next number of the sequence (Q12), not this one. A draft that kept the same number
(`deleted-read-187`) may add a second entry, `exact match yes, type RE, status 100`. A number that does not exist
lists nothing, and the doctor prints it neutrally - neither pass nor fail, left out of the exit code:

```text
info invoice number <number>: 0 listed - expected only for a number no invoice carries
```

That `info` line for an existing number is the failure Q19 looks for - a wrong filter name or semantics, or a
default exclusion of a status or type - and stops the release, as does any `FAIL` line: a listed invoice whose
number is not an exact match, or a failed read.

### For the maintainer

The maintainer answered M1 to M11 in the review of SF0 (2026-11), as the six rows of
[Approved by the maintainer](#approved-by-the-maintainer), and M8 changed at the freeze; M12, M14 to M16, M19, M21
and M25 were answered on 2026-12-13, in the session, M18, M22 to M24 and M26 to M28 in a second round the same
day, and M13, M17 and M20 in a third; no M question is open.

| Id | Point | Answer |
|---|---|---|
| M1 | The foot text the knotum API sets after its first line. | Approved: today's wording word for word (`FOOT_TRANSFER`, `FOOT_PAYPAL`). _Amended 2026-11-25: one foot text, the maintainer's template of 2026-11-18 word for word (`FOOT_TEXT`)._ |
| M2 | The sentence about credit on a top-up. | Approved 2026-12-21: `TOPUP_CREDIT_SENTENCE` in a top-up's foot text, immediately before "Bei Fragen …"; every other invoice keeps `FOOT_TEXT`. _Was deferred to SFP._ |
| M3 | The head text's raw template, and a top-up's head text. | Given: [Head text](#head-text) with `[%VOLLEANREDE%]`; a top-up uses the same head text, as today. _Amended 2026-11-25: the template of 2026-11-18; a top-up's head text is deferred to SFP, since this one speaks of "Abrechnung der Nachhilfestunden". Approved 2026-12-21: `TOPUP_HEAD_TEXT` for a top-up, and a mail opening of its own ([Invoice mail](#invoice-mail))._ |
| M4 | The description of a top-up position. | Approved: `TOPUP_POSITION_DESCRIPTION`, and `TOPUP_POSITION_DESCRIPTION_WITH_NAME` for several children; today's top-ups carry none. |
| M5 | How the knotum API gets its Graph token with a certificate. Signing the request needs `cryptography`, a new runtime dependency; Microsoft's own library (`msal`) brings its own HTTP client, past the guarded transport. | Approved: the token request goes through the guarded transport, signed with `pyjwt[crypto]`; the dependency is added with SF4-1. |
| M6 | A remainder top-up whose amount is not a whole number of hours at the child's rate. | Approved: positions in quarter hours at each child's rate, described as any top-up. If none add up to the minus exactly, the close is refused and its answer shows it instead of rounding, and the maintainer settles it with an `adjustment`; SFP works the case out. _Amended 2026-12-10: wording, was "the helper blocks" (knotum Site's ask A-B25)._ |
| M7 | The markup of head and foot text (bold, italic, link, line breaks). | Approved as today's look: S15 changed how the blocks are written (`<i>`), not how they look; a visible difference is asked again. _Amended 2026-11-25: `HEAD_TEXT` and `FOOT_TEXT` as given, approved with the templates of 2026-11-18._ |
| M8 | The reference in `customerInternalNote`. If sevDesk prints it (S14), a family sees it. | Changed at the freeze: S14 shows it printed, so the knotum API writes no reference; reconcile matches the contact's invoices by positions and sum (decision R, [Invoice states](#invoice-states)). |
| M9 | The document title (`header`). | Approved: as today, `DOCUMENT_TITLE`; its placeholder resolves through the API (Q2). |
| M11 | The hint at low credit. | Changed: the account's read flags one hour or less at the highest rate valid today among the account's children (`low_credit`), and the admin app shows the hint; no threshold is stored. _Amended 2026-12-10: wording, was "the helper hints" (knotum Site's ask A-B25)._ |
| M10 | Data protection: how long lessons, charges, invoices and calendar occurrences are kept, and what erasing a person means while a party with billing rows cannot be deleted (PD9). | Approved: v1 deletes no billing row; the maintainer sets the periods before the cut-over. Not built in v1 (P2). |
| M12 | Whether the knotum API suggests "billable" or "free" for a cancellation at all, and if so by which reading of the terms. Decision M stays either way: a late cancellation or a no-show is never billable by itself. The roadmap's deviation 4 names "a 24-hour suggestion", goal 1 "a 'bill' suggestion under 24 hours, the maintainer decides"; mockup B4 shows "21,5 Stunden vorher · unter 24 h" and preselects "Berechnen" in its late dialog. | Approved 2026-12-13, as proposed: yes - `notice` and `suggest_billable` on the preview and on `LessonResponse.cancellation`, never stored and never setting `billable`, read as: 1440 minutes or more before the start is in time and suggests "free"; under 1440 minutes is late and suggests "billable"; a no-show suggests "billable"; a maintainer's cancellation suggests "free" (SF2-6). Decision M stays: a late cancellation or a no-show is never billable by itself. Reason: the terms make a cancellation "bis 24 Stunden vor dem vereinbarten Beginn" free and bill "eine spätere Absage oder ... Nichterscheinen" unless an important reason is shown; the legal text does not change. |
| M13 | The invoice mail once the knotum API sends: its recipient, subject and text. | Approved 2026-12-13, as proposed: the recipient is the payer's one e-mail contact info whose `label` is exactly `invoices` (`INVOICE_EMAIL_LABEL`, compared as stored, case included); without one, the payer's only e-mail; no e-mail, several labelled `invoices`, or several with none so labelled: no recipient; without a recipient the send is refused (`409 no_invoice_recipient`, nothing stored or sent), and while sending is on the preview warns `no_invoice_recipient`. The subject and text are the maintainer's current sevDesk template, word for word, as two blocks in `texts.py`. The mark is the CRM's contact-info label `invoices`, not a sevDesk field: the CRM is the system of record, the knotum API passes the recipient to the send, and `registration.md`'s take-over sets the label (its decision EE); a payer with several e-mails and none labelled `invoices` is refused until the maintainer labels one in the admin app. The maintainer then confirmed it: the CRM holds no payer yet, the maintainer labels each payer with several e-mails once before sending is turned on, and a payer left without a label must be an error the maintainer notices - the preview's warning and the send's refusal are that error; a screen to pick the invoice e-mail can follow in knotum Site, on the CRM's contact-info route. Reason: families see it; today's mail is what they know; a payer usually has one e-mail, and of several the one marked as invoice address is right - the maintainer approved and asked whether that mark was a sevDesk label: it is the CRM's; `registration.md`'s take-over stores a separate invoice address (`payer.invoice_email`) under that label, so a family that names one gets its invoices there and does not block sending, and a payer with several unlabelled addresses gets no guessed recipient; a reused payer that gains a second e-mail without the label from the take-over's `contact.email` (`registration.md`'s decisions R and EE) has no recipient until the maintainer labels one `invoices` in the CRM, and the preview warns `no_invoice_recipient` while sending is on. _Amended 2026-12-10 (knotum Site's ask A-R12): was "the payer's e-mail in the CRM - exactly one, else a blocker"; the label compared as stored, case included, in the same words as Sending, BIL-44 and the A-R12 row, and the preview's warning only while `BILLING__SEND_INVOICES` is on._ |
| M14 | Storno from the screen (mockup A3 "Stornieren"). | Approved 2026-12-13, as proposed: stays in sevDesk; the screen's button opens the invoice in sevDesk, and `mark-cancelled` records it afterwards, as today (PD7). Reason: a Storno is an own invoice with the next number (Q12) - money logic outside this spec, and ADR 0010 point 3 would need its own reconcile. |
| M15 | Sending a reminder (mockup A3 "1. Erinnerung senden"). | Approved 2026-12-13, as proposed: stays in sevDesk; the knotum API reads the level (SF6-6) and the screen links into sevDesk. Reason: a reminder is a family-visible mail with a fee rule of its own, and sevDesk's reminder call is not recorded. |
| M16 | Sending again (mockup A3 "Erneut senden"). | Approved 2026-12-13, as proposed: not in v1; the screen opens the invoice in sevDesk. Reason: a second send's effect is Q28, and a resend from the knotum API needs its own idempotency. |
| M17 | A scheduled read of sevDesk (the payment state's refresh job). ADR 0011 already amends ADR 0010 point 4 for the knotum API's own integration work as jobs, but it was written for Microsoft Graph, and its sevDesk sentence closes its bullet on write retries. | Approved 2026-12-13, with one run a day: the roadmap's "reconciled on a schedule" is the maintainer's decision that ADR 0011's grant reaches scheduled sevDesk reads, and ADR 0013, accepted on 2026-12-21, says so for sevDesk reads only (it also records decision AM, M24). The spec sets the job due once a day at `REFRESH_AT`, 09:00 Berlin, a constant in `app/services/billing/jobs.py`; a run cut short by `REFRESH_BATCH` or the timeout stores its successor at once, one that reached every due invoice its successor at the next `REFRESH_AT`; `POST /invoices/{invoice_id}/refresh` stays the way to a same-day state (decision AH, [Payment state](#payment-state)). Reason: an accepted ADR's body never changes, deviating from an ADR is asked first, and the screens need the state without a click; writes stay as ADR 0010 decided. Once a day because sevDesk updates payment states mostly once a day - on 2026-12-13 it showed its last bank sync at about 08:30 and PayPal's at about 22:15 - so reading every 15 minutes would read mostly nothing new; the maintainer may fine-tune it later, a code change. The calendar import job runs under ADR 0011 as it stands. _Amended 2026-12-13: decision AH had the job every 15 minutes (`REFRESH_INTERVAL`)._ |
| M18 | Invoices not created by the knotum API. | Approved 2026-12-13, and no import: the list holds only the knotum API's invoices; older ones and any the maintainer writes by hand in sevDesk stay in sevDesk, and none is imported, not even later (P2 no longer lists it). `POST /invoices/manual` (M19) still records a hand-written invoice for lessons the knotum API holds. Reason: the admin app needs nothing it did not create; an imported invoice has no charges and no positions of the knotum API's, and its state would need rules of its own. _Amended 2026-12-13: the proposal was "older ones stay in sevDesk, and importing them is P2"._ |
| M19 | Billing an authority (BuT). Decision V bills it by hand with no draft, but mockup A2 shows a BuT block with "Rechnung erstellen", and mockup A3 lists a BuT invoice (RE-1868) with one aggregated position for a month and the history "Versendet per Mail mit Stundenzettel"; the roadmap's nine deviations do not name it. Does decision V stand, and should billing record the invoice written by hand? | Approved 2026-12-13, as proposed: decision V stands; the BuT block shows "bill by hand", not "Rechnung erstellen". `POST /invoices/manual` records the sevDesk invoice the maintainer wrote, by number, after sevDesk shows it for the payer's contact with status >= 200, and charges the lessons at their frozen rates as an invoice of kind `manual` (SF6-9); the aggregated position and the timesheet stay sevDesk's. Reason: lessons leave the open list only with a charge (money rule 5); the charges must equal what sevDesk billed, and comparing positions would mark every BuT invoice with drift, since sevDesk holds one aggregated position. _Amended 2026-12-10 (knotum Site's asks A-B9 and A-B26):_ the record also refuses a `sumGross` (amended 2026-12-24, #493; was `sumNet`) other than the charges' sum, a number already recorded (by its sevDesk id, also in a race), and a draft or a cancelled original, all as `422 sevdesk_invoice_not_recordable` - an authority's other rate is set first as the lessons' own rate (PD3); the refresh of a `manual` invoice compares only its sum. |
| M20 | Credit shown in hours (mockups A2 "Vorkasse bald aufgebraucht" and A3 "Vorkasse"; knotum Site's ask A-B16). | Approved 2026-12-13, as proposed: `hours_left` is the balance at the account's rate, in quarter hours rounded down - a family's children always share one rate, so "the highest rate valid today among the account's children" stays only as the tie-breaker should two rates ever differ - and a top-up's `hours_total` from its positions; the balance stays money (decision S), and the rate model stays one rate per student (decision E). Reason: hours need a rate, and the rate of M11's hint is the only one the spec already uses; the maintainer: a price is per family, so two children of one family always have the same rate. |
| M21 | The reason for a goodwill decision ("krank", "Notfall" in mockup B4). | Approved 2026-12-13, as amended on 2026-12-12: an optional, closed `reason` on `PUT /lessons/{lesson_id}/cancellation` and on `LessonResponse.cancellation`: `emergency`, `school` or `other` (knotum Site shows "Notfall", "Schule", "Sonstiges"); no free text, no health value - illness goes under `emergency` or `other`. The knotum API adds: only on a `cancelled` lesson - a late family cancellation or a no-show (SF2-5b). Reason: a closed list without a health value records why goodwill was granted and stores no diagnosis about a minor, and nothing computes with it; the lesson's `note` stays free text, and what still must not go into it is the maintainer's call. _Amended 2026-12-12 (knotum Site's ask A-B29): was "Not stored; the maintainer may write the lesson's free-text note", for the reason that it can be health data of a minor, and nothing computes with it._ |
| M22 | A send of a draft that changed after its preview (`drift`: edited in sevDesk) or was not refreshed lately. The roadmap creates the invoice "only while it still matches the preview". | Approved 2026-12-13, as proposed: the send refuses (`invoice_state`) while `drift` is set, and reads the draft once more (a refresh) inside the send before it commits `pending`, refusing if that read sets `drift`. Reason: a send cannot be undone and reaches a family, so sending something other than what the maintainer confirmed is money logic the spec does not settle. |
| M23 | Does the scheduled refresh post a top-up's credit (SFP-2b) without a person's click? | Approved 2026-12-13, as proposed: yes - credit follows sevDesk's issue status (decision T), is idempotent through the unique entry per invoice, and never voids; decision AH and BIL-33 say so, with a mutation probe. Reason: AH was written as "only reads", and money moved by a background job needs an explicit decision. |
| M24 | Is the PDF route within ADR 0010 point 1 ("no route that passes a request through")? | Approved 2026-12-13, as proposed: yes, as decision AM: the route takes billing's own invoice id, the service builds the one read, and nothing is stored; the new ADR of M17 records it. If Q24 shows that the PDF needs `render` (a write), the route is asked again. Reason: deviating from an ADR is asked first, and knotum Site asked for the exception explicitly. |
| M25 | Does turning `BILLING__SEND_INVOICES` on wait for a second factor on the admin login (knotum Site's ask A-U4)? | Approved 2026-12-13, as proposed: yes - SF6-8 may merge, but the maintainer turns sending on only after A-U4 is answered; SF6-8's _For the maintainer_ names it. Reason: the admin is public behind one password (the roadmap's decision "Hosting"), and a send reaches families and cannot be undone. |
| M26 | Is the command-line stage (SF-CLI) still wanted? | Approved 2026-12-13, as proposed: deferred - the admin app reads the same routes, and the slices added on 2026-12-09 do not wait for SF7. Reason: one client fewer to keep; the maintainer can bill from the admin app. |
| M27 | The Exchange grant for writes to the lesson calendar of `GRAPH__MAILBOX`: billing's `Abgesagt` (SF2-7), and later `calendar-week.md`'s offers and `calendar-series.md`'s series. ADR 0010 point 9 says every feature adds its own Exchange RBAC role assignment; ADR 0011 point 5 holds `Application Calendars.ReadWrite` on the group scope, written for the category of an event. | Approved 2026-12-13, as proposed: use ADR 0011 point 5's grant with `GRAPH__MAILBOX` a member of the group, and let the first slice that writes to the lesson mailbox (SF2-7, or `calendar-week.md`'s CW-3 if it lands first) write a new ADR saying so, as `Proposed`, for the maintainer to accept before the merge. Reason: the same role on the same scope - the role cannot be narrowed to categories or to creating events - and an accepted ADR's body never changes; deviating from an ADR is asked first. Q30 stays the fact question whether the grant reaches that calendar. _ADR 0012 (SF2-7) is accepted, 2026-12-21, for an event's categories only; creating, moving or deleting events needs its own decision._ |
| M28 | The upper bound of a top-up's total. Decision T leaves the amount free on every top-up, and `TopupAmountOutOfRangeError` names no bounds. _Added 2026-12-10._ | Answered 2026-12-13: no upper bound - a top-up's total has its lower bound only, 1 cent (SFP-2a). _Amended 2026-12-13: the proposal was "500 000 cents, the bounds of `default_topup_cents`"; the maintainer saw no need for a bound._ |

### Recorded, not resolved

These are observations, not legal advice, and no slice depends on them.

- **L1 - Terms and prepaid.** The terms and conditions on the website speak of billing after the lesson and of
  paying back amounts for lessons that did not take place. A top-up in advance, credit that stays when the
  maintainer cancels, and "no refund in v1" do not quite match that wording.
- **L2 - E-invoices for authorities.** Whether an authority that pays for a student (BuT) requires an e-invoice
  (XRechnung) is unclear. v1 bills those lessons by hand (decision V).
- **L3 - Privacy text.** Before the first real invoice, the privacy text should mention lessons and billing data
  in the knotum API, the read of the lesson calendar through Microsoft Graph, and the periods of M10. It is a legal
  text: it changes only on the maintainer's request.

## Timeline / phasing

No slice waits for a merge: dependent PRs form a stack ([`AGENTS.md`](../../AGENTS.md)).

| Slice | Needs | Note |
|---|---|---|
| **SF0** | - | |
| **SF1-1**, **SF1-2**, **SF1-2b**, **SF1-3a**, **SF1-3b**, **SF1-3c** | SF0, each the one before | One stack. |
| **SP-CAL** | SF0 | The scripts can start at once; its fixture PR needs the scan of SF1-3b. |
| **SP-SD** | SF1-3c | The maintainer creates the trial only when SF1-3c is merged, so its 14 days are not spent waiting. Freezes the spec. |
| **SF2-1**, **SF2-2**, **SF2-3** | SF0, PD3, PD9; each the one before | Can run beside SF1; both proposals are approved. |
| **SF3-1**, **SF3-2** | SF2-2, PD1 | |
| **SF4-1** | SP-CAL, SF1-1, M5 | |
| **SF4-2** | SF2-1 | |
| **SF4-3** | SF4-1, SF4-2, SF2-2, PD13 | |
| **SF5-1** | the freeze | |
| **SF5-2**, **SF5-3**, **SF5-4** | SF5-1, each the one before; SF5-3 also SF3-1; SF5-4 also SF1-2 and PD6 | |
| **SF6-1**, **SF6-2** | SF5-4 | |
| **SF7** | SF6-2, SF4-3 | The release that carries the slices so far. |
| **SF-CLI** | SF7 | The maintainer can bill from here on; the admin screens follow. _Amended 2026-12-09: the admin app's screens read the slices added on 2026-12-09, which do not wait for SF7; whether SF-CLI is still wanted is M26 (proposal: defer it)._ _Amended 2026-12-13: deferred as proposed (M26)._ |
| **SF1-4**, **SF-PAY** | SF1-2; SF-PAY also SF1-4 | One stack, independent of SF5. The release that carries SF-PAY waited for Q19, the maintainer's doctor run on the real account; answered 2026-12-15. |
| **SFP-1a**, **SFP-1b**, **SFP-1c** | SF5-4, PD12; each the one before; SFP-1a also SF2-4 | Their scenarios land in their own PRs first. _Re-timed 2026-12-09 (deviation 9): in parallel with SF6, stacked on SF5-4. Amended 2026-12-10: SF2-4 for the account read's names._ |
| **SFP-2a**, **SFP-2b** | SFP-1c; SFP-2a also SF6-1, SFP-2b also SFP-2a and SF6-2 | _Re-timed 2026-12-09._ SFP-2a sets no upper bound on a top-up's total (M28; _added 2026-12-10, amended 2026-12-13_). SFP-2a is released only together with SFP-2b: a top-up issued in between would carry no credit and a `drift` from its positions (_added 2026-12-10, knotum Site's ask A-B28_). |
| **SFP-2c** | SFP-2b | _Added 2026-12-09._ M20 is approved (2026-12-13). |
| **SF2-4**, **SF2-5** | SF2-2; each the one before | _Added 2026-12-09._ Can start at once. |
| **SF2-5b** | SF2-5 | _Added 2026-12-12 (knotum Site's ask A-B29)._ M21 is approved (2026-12-13); SF2-4 and SF2-5 ship without it. |
| **SF2-6** | SF2-5 | _Added 2026-12-09._ M12 is approved (2026-12-13). |
| **SF4-4**, **SF4-5** | SF4-3; SF4-5 also SF4-4 and SF2-4 | _Added 2026-12-09._ Can start at once. |
| **SF4-6** | SF4-3, SF2-4 | _Added 2026-12-16_ (knotum/site#411). Stacked on SF5-5. |
| **SF2-7** | SF2-5, SF4-4 | _Added 2026-12-09._ Its write leaves in `live`; Q29 and Q30 are answered (2026-12-26), and M27's ADR 0012 is accepted (2026-12-21). |
| **SP-CAL2** | SF4-1 | _Added 2026-12-09._ Extends calendar-categories' SP-2 step; can be written at once, ideally before the maintainer runs SP-2, so one run answers both; the maintainer runs it before the release of SF2-7's write. _Replaced 2026-12-26 by the calendar test rounds; open is the look at the first real mark._ |
| **SF5-5**, **SF5-6** | SF5-4 and SF2-4; each the one before | _Added 2026-12-09._ |
| **SF5-7** | SF5-6, SFP-2a | _Added 2026-12-30._ knotum Site's subject management follows the release that carries it; the maintainer runs the [transition](#subjects-and-their-parts) right after that release is deployed. |
| **SF6-3**, **SF6-4** | SF6-2 and SF-PAY; SF6-4 also SF6-3 and SF5-5 | _Added 2026-12-09._ |
| **SF6-5** | SF6-3, SF4-4 | _Added 2026-12-09._ M17 is approved (2026-12-13), with one run a day; its ADR 0013 is accepted (2026-12-21). M23 is approved (2026-12-13): whichever of SF6-5 and SFP-2b lands second proves the job's credit at issue (BIL-33). |
| **SF1-5**, **SP-SD2** | SF1-4; SP-SD2 also SF1-5 | _Added 2026-12-09._ The maintainer creates the new trial only when SF1-5 is merged. |
| **SF6-6**, **SF6-7**, **SF6-8** | SF6-3 or SF6-1 and SP-SD2; SF6-8 also the mail's words in [Invoice mail](#invoice-mail) | _Added 2026-12-09._ M13, M22 and M24 are approved (2026-12-13). The maintainer turns sending on only after knotum Site's A-U4 is answered (M25). _Amended 2026-12-10:_ SF6-8's recipient rule rides on M13; `INVOICE_EMAIL_LABEL` comes from SF6-8 or `registration.md`'s RG-6, whichever lands first. |
| **SF6-9** | SF6-3 | _Added 2026-12-09._ P1; M19 is approved (2026-12-13). _Amended 2026-12-10:_ its refusal `sevdesk_invoice_not_recordable` and the sum-only refresh of a `manual` invoice ride on M19 (knotum Site's asks A-B9, A-B26). |

- **Before the freeze** only SF1, SF2, SF3 and the scripts of SP-CAL are built - SF2 and SF3 only once their
  proposals are approved. SF4 waits for SP-CAL; SF5, SF6 and SFP-2 wait for the freeze.
- **Revisions:** `0015` is SF2-1's. Every later revision takes the next free number in merge order; a slice that
  is rebased onto a new revision moves its `down_revision` (`tests/test_migrations.py` wants one head).
- **Shared files:** `openapi.json` is never merged by hand - take either side, run `just openapi` and
  `just check-all`. `app/core/config.py`, `.env.example`, `justfile`, `pyproject.toml` and `scopes.py` are touched
  by several slices; the later one rebases.
- **knotum Site** builds each module after the release that carries its knotum API slices, starting with a sync of
  the contract. Its payment page (`payment-page.md`) builds its lookup after SF-PAY is merged and ships after the
  release with SF-PAY is live and production reads the real sevDesk account - before SF7, with writes in `dry_run`
  (the maintainer's decision, 2026-11-25). _Amended 2026-12-09:_ goal 1's screens (its `admin-app.md`) need
  SF2-4, SF2-5, SF4-4, SF4-5, SF5-5, SF5-6, SF6-3 and SF6-4; sending (SF6-8) and the scheduled refresh (SF6-5)
  follow their questions. _Amended 2026-12-13 (the maintainer; knotum Site's A-U6):_ the first release that the
  admin app builds on is cut once SF2-4 and SF2-5 are merged, and later releases follow per slice group; from the
  admin app's first production release, a renamed or removed operation or field is marked `!` in the PR title and
  ships together with a knotum Site PR in the same release window, and `openapi.json` is not attached as a release
  asset. _Amended 2026-12-13, round 3: M13 and M17 are answered; SF6-8 still follows SP-SD2 and the mail's words, SF6-5
  the acceptance of its ADR._
- **Cut-over:** families billed after the lesson switch on the first day of a month, after one month in parallel
  and the full export from the time tracker. A prepaid family switches when its running cycle is used up
  (decision U). _Added 2026-12-27 (the maintainer):_ in the month in parallel the lessons of families billed after
  the lesson are ticked and recorded as usual; each draft is compared with the invoice written by hand, deleted in
  sevDesk and discarded here, and only then are the lessons on invoices written by hand set to `billable: false`
  ([Lessons billed elsewhere](../lesson-calendar.md#lessons-billed-elsewhere)).

## Rules for implementing agents

[`AGENTS.md`](../../AGENTS.md) applies in full, the nested guides of `app/integrations/` and
`app/services/billing/` too. Billing slices run only in Claude Code. Agents write all code of this arc, the CRM
parts included - payer resolution and `EXTERNAL_LINKS` - under the CRM's conventions.

### Money rules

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

### Never

- Call a live system: sevDesk, Microsoft Graph, the production database. Only `just sevdesk-doctor trial`,
  `just contract-sevdesk` and `just sevdesk-spike` reach the trial - and an agent runs each only after the
  maintainer's go in the session.
- Run `scripts/graph/exchange-rbac-calendar.ps1` or `scripts/graph/record_calendar.py` against Microsoft,
  `just sevdesk-doctor live`, or `just billing-drafts` against production: they are the maintainer's.
- Read an env file, or put a token, a certificate, a tenant id or an id of the real sevDesk account into the
  repository. Ids of trial objects in recorded fixtures are fine; the recorder replaces the SevClient id with 0.
- Use a real name, address or e-mail anywhere. Families are "family A", students "student B", addresses end in
  `example.org`.
- Send, enshrine, cancel, remind, book or delete in sevDesk, or invent an invoice number. The exceptions: the spike
  script's `DELETE` of a draft it created, on the trial (S18); SP-SD2's sends on the trial, to the maintainer's
  address only (S26 to S33); and, from SF6-8, the send service's one send call for a draft the maintainer chose, while
  `BILLING__SEND_INVOICES` is on - a setting agents never change. _Amended 2026-12-09: was "Send, enshrine, cancel,
  book or delete in sevDesk, or invent an invoice number. The one exception is the spike script's `DELETE` of a
  draft it created, on the trial (S18)." (decision B, superseded by the maintainer's deliberate change)._
- In a billing slice, write to the lesson calendar but through SF2-7's job, or remove a category there. Run the
  probe of SP-CAL2 (calendar-categories' SP-2) against Microsoft: it is the maintainer's. _Added 2026-12-09._
- Create a contact, an address or a communication way in sevDesk anywhere but
  `app/services/billing/sevdesk_contacts.py` (RG-10 of [`registration.md`](registration.md)), for a payer the
  maintainer took over, or in the spike's contact steps on the trial (RG-8). _Added 2026-12-09._
- Create a test object in the real account.
- Write family-visible German text outside `app/services/billing/texts.py`, put a person's name into it, or change
  a text of [Family-visible texts](#family-visible-texts) without the maintainer's approval in the session.
- Log a name, a calendar title, a contact id, a customer number or a token.
- Change `compose.yml`, a secret or anything else on the deploy side: name it under "For the maintainer".

### Stop and report

- A slice needs a point that is **open** or **pending approval**.
- A requirement seems to need a new error class, blocker code, scope, table, route or runtime dependency.
- This spec and the code contradict each other in a money path.
- A fixture, an output or a file shows real personal data, or a prompt asks for a credential.
- A recorded response differs from what a slice assumed: record it again, show the diff, change no test logic
  silently.

### Review

Every PR of this arc is `Review: deep` - the scripts of SP-CAL and every part of SF1-3 included: they are what
keeps real data and real accounts out of reach. The one exception is the runbook of SF7, which is `evidence`.
This spec is `deep`: it defines what families see.

