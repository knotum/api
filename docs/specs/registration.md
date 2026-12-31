# Spec: Registration (the registration as a process: the personal link, the answers, the take-over; the overview)

> Status: Draft, 2026-12-09 - no slice started | Arc `registration`
> **Amended 2026-12-10** (knotum Site's A-R10, A-R11): decision M gains the consents-only resubmit; new decision DD
> and slice RG-19 record the contract confirmation; Q3 gains taking back an early start; RG-13 checks the required
> consents current after a submit; new Q15.
> **Amended 2026-12-10, round 3** (knotum Site's A-R12, A-R13): new decision EE and the request code
> `invoice_email_conflict` - the invoice e-mail is the payer's contact info labelled `invoices`, the recipient billing's
> M13 proposes (pending approval); decision P keeps it off a `payer_party_id`; Q4's proposal gains a period for a
> `submitted` registration and keeps grade, school type and, after a yes to knotum Site's Q2, the declarations; decision
> T and Q9 say that the knotum API cannot tell a foreign five-digit postal code from a German one. Settled the same day
> after review: M13 is named as billing's proposal, pending approval; decision EE names a reused payer left without a
> recipient; RG-P1-2 copies the kept grade and school type onto the student before the clearing.
> **Amended 2026-12-12** (knotum Site's A-R14, A-R15): decision S maps a title by a subject's title or its alias; the
> new slice RG-20 brings the aliases to the CRM (`core.subject_alias`, `aliases` on the subject routes) before RG-5;
> RG-1's vocabulary gains `registration.declared_adult` and `registration.declared_guardian`; Q4's proposal keeps
> the declarations unconditionally, as knotum Site reports the maintainer's answer to its Q2 - still pending here.
> Settled the same day after review: an alias update takes the subject lock before it loads the subject; an alias
> equal to its request's title is a `422`; RG-20 waits for goal 3; RG-20 renames `_unique_title` in `crm-api.md` too.
> **Amended 2026-12-13** (approved by the maintainer in the session): Q3, Q4, Q6, Q7, Q8, Q9, Q13 and Q14 are answered
> as knotum Site reported from its session of 2026-12-12 and move to Decided; Q3 chooses no `revoked_early_start` kind.
> RG-4b, RG-4c, RG-12 (apart from RS5), RG-13 and RG-14 no longer wait for an answer of their own; RG-4 goes live only
> after knotum Site's privacy-policy change (Q13). Q1, Q2, Q5, Q10, Q11, Q12 and Q15 stay open.
> **Amended 2026-12-13, round 2** (approved by the maintainer in the session): Q2, Q12 and Q15 are approved as
> proposed and move to Decided; Q5 is answered no - the knotum API sends no registration e-mail, and RG-P1-1 moves to
> P2. Q1, Q10 and Q11 stay open; Q1 and Q10 state more plainly what they ask.
> **Amended 2026-12-13, round 3** (approved by the maintainer in the session): Q1 is decided against its proposal -
> addresses go into the CRM: the new slice RG-21 brings one postal address per party (`core.address`, amending
> `crm-api.md`), the take-over (RG-6) writes the answers' address onto the payer's, RG-11 creates the sevDesk contact
> from it, and RG-P1-3 keeps the contact's address in line later; as this spec's consequence, `payer.address.country`
> joins RG-1's vocabulary (with `other`) and `create` checks the country itself (Q9, decisions T, BB). Q5 is amended:
> both registration mails are wanted from the knotum API eventually, sent by hand at launch, and RG-P1-1 returns to
> P1. Q10 is decided: the rate is valid from the Berlin day of `sent_at`, with no request field. Q11 is approved as
> proposed and RG-18 joins wave 2c. No question stays open. Billing's M13 is approved the same day, so decision EE's
> label is the invoice mail's recipient. Settled the same day after review: a continued or reconciled address step
> checks the CRM address it reads (decision T, [The sevDesk contact](#the-sevdesk-contact)); RG-21 amends CRM-6, CRM-9
> and CRM-15 instead of adding a row; RG-P1-3 states its intent and constraints only.
> **Amended 2026-12-13, round 4** (approved by the maintainer in the session): Q9 is amended - every address is
> German: knotum Site's form asks no country, `payer.address.country` and the kind _country_ with its `other` leave
> RG-1's vocabulary, and the CRM's address (RG-21, `crm-api.md` decision P) holds no country; `create` sends the
> country Germany and checks street, city and a five-digit postal code (decisions T, BB). A family abroad is outside
> the form.
> Builds on knotum Site's [admin roadmap](https://github.com/knotum/site/blob/main/docs/admin/roadmap.md) (goal 4 and
> the maintainer's decisions of 2026-12-09) and its mockups D1 (`F-Anmeldungen.dc.html`) and D2
> (`F-Uebersicht.dc.html`), [ADR 0007](../decisions/0007-crm-system-of-record.md),
> [ADR 0008](../decisions/0008-user-authentication-and-reach.md),
> [ADR 0009](../decisions/0009-bot-owns-its-discord-workflows.md),
> [ADR 0010](../decisions/0010-outbound-integrations.md),
> [ADR 0011](../decisions/0011-integration-jobs-and-graph-notifications.md), [`crm-api.md`](crm-api.md),
> [`billing.md`](billing.md) (as amended on 2026-12-09), [`api-conventions.md`](api-conventions.md) and
> [`user-authentication.md`](user-authentication.md).
> knotum Site writes the form (its `docs/specs/registration-form.md`) and the screens D1 and D2 (its
> `docs/specs/admin-app.md`); this spec holds no UI.
> Written to be executed by coding agents: every requirement names its symbols, files and checkable criteria.

## Problem statement

A new family reaches the maintainer through the free first meeting. What follows is done by hand today: a form of a
third-party service collects the registration, and the maintainer types its answers into the CRM, sets the rate,
marks the payer and creates the contact in sevDesk. The knotum API cannot help:

- **It knows no registration.** There is no record of who was asked to register, when and how, what came back, or
  what became of it.
- **It records no consent.** Which version of the terms and conditions and of the privacy policy a family accepted
  is stored nowhere.
- **It can only link a sevDesk contact,** never create one (`link_sevdesk_contact` in
  `app/services/billing/payers.py`), and it holds no billing address.
- **Nothing turns answers into a student.** The CRM's nested create covers one person; a student, a parent who pays,
  their contact data, the rate, the billing mode and the sevDesk contact are five calls of two domains and a sixth
  in sevDesk's UI.
- **Nothing counts.** The overview D2 wants held and planned hours, revenue and cancellations per week and month;
  no route aggregates lessons.

## Goals

1. **A registration is central data.** The knotum API knows to whom a registration was sent, when and over which
   channel, what came back, which consents with which version, what became of it, and when the contract
   confirmation went out.
2. **One take-over, no retyping.** From a filled-in registration one action creates the student, the contact, the
   payer, their contact data, the rate, the billing mode and the sevDesk contact (the roadmap's "Done when").
3. **A new field needs no database change.** The answers are stored in full with the form's id and version; where
   a field goes on take-over is a vocabulary in code.
4. **The link is a credential.** Unguessable, stored as a digest, never in a URL the knotum API sees, never in a log.
5. **Keep what the next step needs, and no longer.** Answers of a registration that led nowhere do not stay (Q4).
6. **The overview counts on the server.** Key figures of a week or a month come from the knotum API; knotum Site
   computes nothing.

## Non-goals

- **The form and the screens.** Fields, labels, options, texts and the D1 and D2 layouts are knotum Site's.
- **Sending e-mail at launch.** The maintainer sends the link, the reminder and the contract confirmation by hand; at
  launch the knotum API sends no registration e-mail - until RG-P1-1 sends the link and the reminder (Q5). The knotum
  API records only that the confirmation went out (decision DD); it neither composes nor stores the confirmation.
  _Amended 2026-12-13: sending the link and the reminder was P1, pending Q5; it is P2 now, only if the maintainer asks
  for it._ _Amended 2026-12-13, round 3: P1 again (RG-P1-1); was "the knotum API sends no registration e-mail"._
- **Reading the first meeting.** The registration reads no Cal.com booking and keeps no first-meeting title (billing
  PD13); the maintainer enters what the form shows prefilled. Joining a registration to its first-meeting
  appointment is P2. _Amended 2026-12-13: was "The knotum API reads no Cal.com booking"; `calendar-week.md`'s booking
  reconcile (decision AD) reads Cal.com's bookings by the knotum API's own key, and nothing of them reaches a
  registration._
- **The school year in the CRM** (Q2). _Amended 2026-12-13, round 3: was "An address model, or the school year, in
  the CRM (Q1, Q2)"; Q1 brings addresses to the CRM (RG-21)._
- **A sevDesk contact for a payer outside a registration.** P2; it would be created from the payer's CRM address
  (RG-21). _Amended 2026-12-13, round 3: was "Without an address in the CRM there is nothing to create it from"._
- **Looking up sevDesk contacts by name** to offer them for linking (billing decision J). A contact is linked by its
  id or created.
- **Billing an authority (BuT) by invoice.** Billing decision V stands; the take-over only marks the payer.
- **A top-up invoice at take-over.** "Vorkasse" opens the credit account; the first top-up is billing's action.
- **Several students in one registration.** A sibling gets a registration of its own; the take-over reuses the
  parent (decision R).
- **Reopening a closed registration,** and telling a family that it was declined or taken over: the knotum API sends
  nothing (ADR 0009).
- **Erasing or anonymising a person** ([`crm-api.md`](crm-api.md), non-goals).
- **A rate limit per address in the knotum API.** It sees only knotum Site's address; knotum Site limits its form, a
  256-bit token cannot be guessed (decision E), and a registration takes a bounded number of submits (decision M).

## Decided defaults

| Topic | Decision | Rationale |
|---|---|---|
| **A - Home** | Services in `app/services/registration/`, routes in `app/api/v1/registration/` under `/api/v1/registrations` (tag `registration`), models in `app/core/db/models/registration/` (schema `registration`). The services import `app.core`, `app.services.crm`, `app.services.billing` and themselves; a third-party system only through billing's services. Neither the CRM nor billing imports anything of `app.services.registration` or `app.api.v1.registration`; the CRM's `EXTERNAL_LINKS` names the registration's party columns through their models, which live in `app.core` (decision X). | The registration is a process of its own (roadmap). The CRM imports no other domain (ADR 0007, `AGENTS.md`), and sevDesk is billing's. Models under `app.core.db.models` are inside the CRM's allowed imports (the `crm-services` row of `test_each_layer_imports_nothing_of_app_but_what_its_boundary_allows` in `tests/test_architecture.py`; before the test-budget stack, `tests/api/test_crm_architecture.py`). |
| **B - Domain data** | The registration, its answers and its consents are central data: the admin reads them on the Mac and the iPad, the student page of goal 5 reads when and with which consents a student registered, and the take-over writes from them. The two routes behind the personal link serve whoever holds the family's link, through an application grant - today knotum Site's server; the token, not the frontend, decides what is answered. These two routes take no `Access` from `require_access(...)`: they have no person principal (an application principal), the token is the credential, and they read no CRM data - the registration row the token's digest names is all they answer. | `AGENTS.md`: no route, table or job for one frontend's workflow. The precedent is billing's payment-request lookup (SF-PAY): one application scope, one family-facing question. `AGENTS.md`'s `require_access` rule is for people restricted to their own data ([ADR 0008](../decisions/0008-user-authentication-and-reach.md)); a family has no account here. |
| **C - States** | `sent`, `submitted`, `taken_over`, `declined`, `discarded`, with the transitions of [States](#states). The last three are closed and final; a `taken_over` one takes only the record of its contract confirmation (decision DD). | The roadmap's five states: sent, filled in, taken over, declined, discarded. |
| **D - Created as sent** | The maintainer creates a registration when the link goes out and names the channel (`whatsapp`, `email`, `other`); the registration starts as `sent`, with `sent_at` and `sent_by` (the principal's `subject`). There is no draft state. | Mockup A1 marks "sent per WhatsApp" with its time, D1 shows "gesendet ... per WhatsApp"; a link nobody sent is no registration. |
| **E - The token** | `generate_secret("rg_")` (`app/core/auth/secrets.py`): the prefix and 32 random bytes, 46 characters matching `^rg_[A-Za-z0-9_-]{43}$`. Stored only as `digest` (SHA-256, hex); the plaintext is answered once - by the create, a new link, or the submit that rotates it (decision F). | The one-time tokens' pattern (`issue_action_token`); knotum Site checks the shape before it calls (A-R1, A-R7). 256 bits make guessing pointless; a submit cap per registration (decision M) bounds what a leaked token can do. |
| **F - Life of a token** | A registration has one live token. The maintainer's link (`token_kind` `link`) is replaced at the first submit made with it by a rotated token (`token_kind` `rotated`), answered by that submit; the link then is unknown - from RG-4c a replaced link answers `409 registration_submitted` while the registration is `submitted` (Q8). A token works until its registration is closed or `token_expires_at` has passed - `REGISTRATION__TOKEN_EXPIRE_DAYS` (default 30) after it was issued. A new link from the maintainer replaces whatever token is live. | A-R6, A-R7: the link travels in a message that may be forwarded; the rotated token lives only in the family's browser (knotum Site's session cookie), so only it reads answers back. 30 days cover the reminders D1 shows ("seit 4 Tagen"). The values are Q14's. |
| **G - Token in the body** | The family-facing routes are `POST /registrations/lookup` and `POST /registrations/submit`, the token in the JSON body - never in the path or the query. | Paths are logged: the request log redacts only Discord ids (`REDACTED_PATH_SEGMENTS` in `app/core/logging/middleware.py`), and proxies log paths too. The redeem routes (`app/api/v1/auth/password.py`) take their token the same way (A-R1, revised). |
| **H - What a token answers** | Unknown, replaced or expired: `404 registration_not_found`. Closed: `409 registration_closed` - a closed registration answers so even after its token expired. Otherwise `registration_id`, `state` (`open` or `submitted`), the expiry, the prefill and the current consents' kind, document and version. From RG-4b (Q7), a rotated token in `submitted` also gets the stored answers' keys and values and the form's id and version, so the form can show them for a change; before RG-4b no token gets answers back. Never party ids or a name of the maintainer's. Every `200` carries `Cache-Control: no-store`; an error body carries nothing personal (decision AA), so the shared error handlers stay as they are. | A-R6 (revised): answers go back only to the token that lives in the family's browser, and only until the take-over - but they are a minor's data, so returning them was the maintainer's call (Q7). The consents' versions let knotum Site ask again after a legal text changed (A-R4); the knotum API does not know the site's current versions. Domain errors are answered by `handle_domain_error` in `app/api/v1/common/errors.py`, which sets no route headers. |
| **I - Reminder is a log** | `POST /registrations/{id}/reminders` stamps `reminded_at` and counts `reminder_count`; nothing is sent. | D1's past-tense "Erinnerung gesendet"; at launch the knotum API sends no e-mail, the maintainer sends the reminder by hand (Q5); RG-P1-1 is planned to send it later. |
| **J - Answers in full** | The answers are stored as given: a snapshot with `form_id`, `form_version` and per field `key`, `section`, `label`, `value`, `display`, `target` (JSONB). The knotum API checks bounds and, per target, the value's kind; it reads a value only by its target - at the take-over, for its checks and for the list's headline. | The roadmap: "a new field arrives without a database change". The admin reads labels from the snapshot, so an old registration reads right after the form changed (A-R2). |
| **K - Targets** | `RegistrationTarget`, a `StrEnum` in `app/services/registration/targets.py`, is the closed vocabulary of where a field goes; it is part of `openapi.json`. A field without a target is kept in the answers only. | A-R3. The take-over owns what a target means; a new target is a code change with its mapping. |
| **L - Consents** | A consent is a `kind` (`accepted`, `acknowledged`, `requested_early_start`) for a `document` (`agb`, `datenschutz`, `widerruf`) with the document's `version` (an opaque string) and `effective_date` as the form showed them. Append-only, per pair of kind and document: the current consent of a pair is its latest row. A submit appends, with one `given_at` stamped by the knotum API, a row for each pair it carries whose version or effective date differs from that pair's current row; a pair it leaves out keeps its current row, and an empty list changes nothing. No row is ever updated or withdrawn, so leaving out `requested_early_start` takes a requested early start nothing back. No IP address, no user agent. A submit must leave `accepted` `agb`, `acknowledged` `datenschutz` and `acknowledged` `widerruf` current - `requested_early_start` is optional (RG-13); before the take-over, a family takes a requested early start back only by writing to the maintainer, who declines the registration and creates a new one (Q3). | A-R4 (revised). D1's third consent, "Beginn vor Ende der Widerrufsfrist", is the request for an early start, not an acknowledgement; the kind keeps them apart. The version is the front matter's free line text, so it is never parsed. Earlier rows stay as the history of what the family agreed to; per pair, a resubmit that leaves a consent out cannot make a set without it current. _Amended 2026-12-10: taking back an early start is Q3._ |
| **M - Resubmitting** | A submit in `submitted` replaces the answers and, if they differ, appends consents. A submit without `answers`, `form_id` and `form_version` - a consents-only submit - is allowed in `submitted` only (in `sent` it is `409 registration_state`): it keeps the stored answers, appends consents and returns none of the answers. Either kind identical to what is stored changes nothing; one that changes something moves `submitted_at`, so a take-over prepared before it is `409 registration_changed` (decision N), and a link it is made with rotates (decision F). A registration takes at most `MAX_SUBMITS` (20) submits that changed something; the next is `409 registration_submit_limit`. A new link (`POST /{registration_id}/link`) resets `submit_count` to 0. | A-R6: the same submit again is `200` and the same registration; an unchanged write is no write ([`crm-api.md`](crm-api.md)). The cap is A-R1's: the knotum API sees only knotum Site's address, never the family's. The reset is the maintainer's way out for a family at the cap: the maintainer decides to trust the family again, and the old token is gone with it. The consents-only submit is A-R11: after a legal text changed before the take-over, the family confirms again through a new link without retyping the form, and since it returns nothing, decision H and Q7 stand. A link holder could replace every answer already, so it opens nothing new. The values are Q14's. _Amended 2026-12-10: the consents-only submit._ |
| **N - One take-over** | `take_over` in `app/services/registration/take_over.py` takes the `Database` (`get_database`), not the request's `DBSession`, and writes the CRM, billing and the registration in one session of `Database.session()` that it commits itself; a blocker or a failing part writes nothing. The sevDesk contact follows after that commit, as ADR 0010's writes in sessions of their own (decision U). The request names the `submitted_at` it was shown; a later submit makes it `409 registration_changed`. | The CRM side is the knotum API's own data and can be atomic; a sevDesk call cannot be part of a transaction. `DBSession` is one transaction for the whole request and commits only before the response (`app/core/db/dependencies.py`), so a contact step in its own session would not see the student and payer; billing's draft create takes the `Database` for the same reason. The maintainer takes over what was read. |
| **O - Mapping** | As in [Target vocabulary](#target-vocabulary). The student gets the student role with its meeting tool and subjects; for `registration.registrant` `guardian` a contact person, `parent_of` for a mother or father and `pays_for`; for `student` the contact data go onto the student, who pays. | The CRM's reference flow "a new student whose mother pays" ([`crm-api.md`](crm-api.md)); billing decision I: no `pays_for` means the student pays. |
| **P - Billing mode** | `invoice` ("Rechnung nach Termin"): nothing to write. `manual` ("BuT"): `put_manual_payer` on the payer. `prepaid` ("Vorkasse"): open a credit account for the payer (SFP-1a), no top-up. An optional `payer_party_id` - an existing party, an authority's company for instance - replaces the family as payer; such a payer's sevDesk contact is never created from the registration (`sevdesk_contact.mode` `create` is the blocker `payer_not_from_registration`; `link`, `keep` and `later` stay), and `payer.invoice_email` is not written onto it (decision EE). | The mockup's three modes are billing's existing concepts: the default route, PD5 ("billed by hand") and decision S. Decision I: an authority that pays is a company with `pays_for`. The answers' billing address and invoice e-mail are the family's, so a contact built from them under an authority's name would carry a wrong recipient address, and the family's e-mail on the authority's party would make it the authority's invoice recipient (billing M13). _Amended 2026-12-10: the invoice e-mail._ |
| **Q - Rate** | The take-over request carries `rate_cents_per_hour` (D1 shows the default from the registration's read). A rate is written (`put_rate`) only when it differs from the rate the student has on that day - for a new student `BILLING__DEFAULT_RATE_CENTS_PER_HOUR`, for a student named by `student_party_id` (RG-18) its own rate valid that day, else the default - valid from the Berlin day of the registration's `sent_at`, the day the maintainer sent the link (Q10). The request has no field for the first day. A family's children share one rate (billing M20, approved 2026-12-13): for a sibling whose payer is reused, the maintainer enters the family's rate. _Amended 2026-12-13, round 3: was "valid from the take-over's Berlin day - **pending approval** (Q10: whether the maintainer may name an earlier first day)"._ | Billing decision E: without an own rate the default applies, and a student on the default follows a change of it. The rate was agreed before the link went out, so every lesson after that day is priced at it; a lesson before it keeps the rate it had (Q10). A rate dated back re-prices no charge: billing decision F freezes the rate on each charge, and a later rate change touches none. |
| **R - Duplicates are never guessed** | The registration's read lists parties whose stored e-mail or phone equals a contact value of the answers, normalised. The maintainer passes `contact_party_id` to reuse one; without it the take-over creates a new person. It adds to a reused party only the contact infos it lacks, and the label `invoices` as decision EE says. From RG-18 the maintainer may name an existing student by `student_party_id` (Q11); without it the student is a new person. _Amended 2026-12-13, round 3: was "The student is always a new person until Q11 is answered (RG-18)."_ | A sibling's parent exists already. The CRM's duplicate check is a search (`crm-api.md`, decision L); a match by name would merge strangers. |
| **S - Subjects** | `student.subjects` holds the form's titles; the take-over maps each to a `core.subject` by its title or, when no title matches, by one of its aliases (`core.subject_alias`, RG-20) - both compared with `lower()` in the database, as `uq_subject_title_lower` compares. Titles and aliases are one name space (see [Subject aliases](#subject-aliases)), so a title matches at most one subject. A title that matches neither is the blocker `subject_unknown`, which a request resolves by naming `subject_ids`; those then replace the mapped subjects in full. The maintainer keeps the aliases through the CRM's subject routes. | knotum Site sends titles from its own list (A-R3); the CRM's subjects are reference data the maintainer keeps. A-R14: knotum Site reports that the maintainer answered its Q1 on 2026-12-12 - the maintainer keeps aliases ("Mathematik" for "Mathe"), and knotum Site's chips send knotum Site's titles. An alias is CRM reference data beside the title, not registration state: a registration-owned lookup would be a table for one frontend's vocabulary (`AGENTS.md`, "Frontends pull"), while an alias names the subject for whoever writes a title, the maintainer's prefill included. Reversible, so decided here. _Amended 2026-12-12: aliases._ |
| **T - sevDesk contact** | The take-over request's `sevdesk_contact.mode`: `create` (from the payer's CRM name, the payer's CRM address (RG-21) and the answers' `payer.invoice_email`, else their `contact.email` - the address decision EE labels `invoices`), `link` (an id the maintainer gives, through `link_sevdesk_contact`), `keep` (the payer is linked already), `later` (nothing now). Category: `SEVDESK__CUSTOMER_CATEGORY_ID`. The take-over writes the answers' `payer.address.*` onto the payer's CRM address (`put_address`, RG-21) when street, postal code and city are answered, on a payer from the registration only, as decision EE writes the invoice e-mail, never onto a `payer_party_id`; a reused payer's different address is replaced by the answer. `create` sends the address with the country Germany and only with a postal code of five digits, street and city; any other address is the blocker `billing_address_incomplete`, and the maintainer links a contact made by hand. The submit refuses no postal code (decision BB). _Amended 2026-12-13, round 4 (Q9): was "when street, postal code and city are answered - the country `DE` without a country answer (Q9); a country answer `other` writes no address, and the maintainer enters it in the CRM - on a payer ..." and "`create` sends only a German address: country `DE`, a postal code of five digits, street and city"._ | The roadmap: "Creating the sevDesk contact; so far the knotum API can only link one". Category ids are account data (ADR 0010, point 11). Every address is German (Q9), so Germany is the one country whose sevDesk id RS1 records. The address lives in the CRM because the maintainer will manage addresses in the portal, the source of truth that syncs into the other systems (Q1); the answer is the family's latest statement, so it replaces an older address, and a linked contact's address follows through RG-P1-3 - until then the maintainer changes it in sevDesk too. _Amended 2026-12-10: the e-mail and the country._ _Amended 2026-12-13, round 3 (Q1): was "from the payer's CRM name, the answers' billing address ..." and "The knotum API cannot tell a foreign address with a five-digit postal code from a German one: the form's country answer has no target until `payer.address.country` joins the vocabulary (Q9), so knotum Site's admin offers `create` only when that answer is Germany (its _Hand-off to the admin_)."_ _Amended 2026-12-13, round 4 (Q9): was "Germany is the one country whose sevDesk id RS1 records; for other addresses the maintainer links a contact made by hand (Q9)." and "With the country a target from RG-1, the knotum API tells a foreign address with a five-digit postal code from a German one itself; `other` has no code the CRM could store."_ |
| **U - Contact writes** | Three writes, each ADR 0010's four steps on its own row of `billing.sevdesk_contact_write`: the contact, its address, its e-mail. Never retried; `failed` only with proof; `unknown` is resolved only by a reconcile that reads; a person may send a `failed` step again. The contact is linked to the payer in the transaction that records its success. | ADR 0010, points 2 and 3; ADR 0011 point 4 keeps sevDesk writes out of the jobs. A step proven not created may be sent again without a duplicate. |
| **V - `dry_run`** | With `SEVDESK__MODE=dry_run` the take-over commits its own part, stores no contact write and answers the contact step's planned request by method and path; the address and e-mail steps need the contact's id, which a plan does not have, so they are answered as `not_started`. | Billing PD10: no row claims an object that does not exist. The CRM side does not depend on the mode. |
| **W - Fields without a CRM home** | School year and school type stay in the answers (Q2). The Discord name stays in the answers: the bot owns Discord identities (ADR 0009). WhatsApp becomes the label `WhatsApp` of the phone's contact info. The relation's kind (mother, father) stays in the answers; the CRM knows `parent_of` only. The billing address goes onto the payer's CRM address and from there to sevDesk (Q1, decision T). _Amended 2026-12-13, round 3: was "The billing address goes to sevDesk only (Q1)."_ Wish and duration stay in the answers. The declarations of age and of being a guardian stay in the answers under targets of their own (`registration.declared_adult`, `registration.declared_guardian`), which RG-14's clearing keeps as Q4 decides. | Nothing in goal 4 computes with them; the CRM's fields stay as `crm-api.md` decided. The label is an existing free-text field. A-R15: the declarations show who contracted; a target is what lets the clearing keep an item (decisions J, K). _Amended 2026-12-12: the declarations._ |
| **X - Party links** | `student_party_id`, `contact_party_id` and `payer_party_id` reference `core.party` with `ON DELETE RESTRICT` and join `EXTERNAL_LINKS`. | The consents are the contract's evidence: deleting the student must be a conscious step (billing PD9's pattern), not a cascade. |
| **Y - Scopes** | `registration:read` and `registration:write` join the `admin` role. `registration:submit` joins `CLIENT_ONLY_SCOPES`: an `application` grant only, in no role, never in a person's token. None joins `VOUCHED_SCOPES`. | Registrations hold minors' data and need a password login. `CLIENT_ONLY_SCOPES` refuses a `delegated` grant of `submit` by code, as billing's decision X does for `billing:payment:read`. _Amended 2026-12-15: was "a step beyond `billing:payment:read`, which is in no role but grantable either way"; billing's SF-PAY made it client-only._ |
| **Z - The overview is a billing read** | `GET /api/v1/billing/overview` and `GET /api/v1/billing/overview/students` (`billing:read`), in `app/services/billing/overview.py`, with the definitions of [Overview](#overview). The open-invoice figure is `GET /invoices/summary` (billing SF6-4), not repeated here. | The roadmap: "key figures from held lessons and billed amounts ... only a query is missing". Lessons and invoices are billing's; one definition of the open sum. |
| **AA - Nothing personal in side channels** | No answer, prefill value, name, address, e-mail, phone number, Discord name, token or digest appears in a log line, an error body, an audit detail, a job payload or a `repr`. Errors name keys, targets and blocker codes only. | `AGENTS.md`; DP-7; billing's "Never" list. |
| **BB - Postal codes at the submit** | `payer.address.postal_code` is _text(20)_: the submit refuses no postal code, and neither does the CRM's address (RG-21). Only the sevDesk `create` asks for five digits (decision T). _Amended 2026-12-13, round 4 (Q9): every address is German and the form asks no country; was "the submit refuses no address for its country, ... Only the sevDesk `create` asks for a German one (decision T). The form takes an optional country (`payer.address.country`, from RG-1 ...); while `create` is German-only, a foreign address reaches sevDesk through a contact the maintainer makes by hand and links (Q9)."_ | A refused form is something families see (`AGENTS.md`, ask first). Accepting more at the submit is the reversible side. _Amended 2026-12-13, round 4: was "..., and lessons are online; nothing in the roadmap or the mockups limits the form to Germany."_ |
| **CC - After the take-over's commit** | The take-over always answers `200` with the registration's read once its own part is committed, whatever sevDesk does: a connect or account check that fails leaves the contact steps `not_started`; a step refused before sending (no `SEVDESK__CUSTOMER_CATEGORY_ID`) is `failed`, with `error_label` as proof that nothing left; a sent step is `succeeded`, `failed` or `unknown`. Only `POST /{registration_id}/sevdesk-contact` and `.../sevdesk-contact/reconcile` answer `502 sevdesk_unavailable` or `502 sevdesk_refused`, when sevDesk cannot be reached or its account check fails before any step. | A `5xx` after the commit would make the maintainer retry a take-over that happened, and the retry ends in `409 registration_state`. The read shows what is left to do; continuing is its own route. |
| **DD - The contract confirmation is a record** | `POST /{registration_id}/confirmation` records, in `taken_over` only, that the maintainer sent the contract confirmation: `confirmation_sent_at` (the request's `sent_at`, default the request's time; after that time or before `submitted_at` it is `422 registration_confirmation_invalid`), `confirmation_channel` (`whatsapp`, `email`, `other`) and `confirmation_recorded_by` (the principal's `subject`). Recording again corrects the channel, and the time only when `sent_at` is given: without it, a registration that has a record keeps its `confirmation_sent_at`, so a retry or a double click moves nothing. A record equal to the stored one changes nothing. No content, no document and no copy of the message is stored. Nothing waits for it. What the confirmation holds, when it must go out and how are knotum Site's Q4 and the maintainer's; what the record proves is decided by Q15. | A-R10 (§ 312f BGB): a fact the maintainer reports is central data the Mac and the iPad read, and it outlives a session. A route of its own, not a field of the take-over: a take-over field would record a promise. The route opens only in `taken_over`, since only then a contract is recorded; the time may lie before `closed_at`, because the contract forms when the maintainer confirms (knotum Site's Q4), and the maintainer may send the message in the same sitting before recording the take-over, but never before the answers it confirms. The legal duty itself is not the knotum API's to decide (`AGENTS.md`, ask first). _Added 2026-12-10._ |
| **EE - The invoice e-mail is a label** | The payer's invoice e-mail is the e-mail contact info (`ContactInfo`, `type` `email`) whose `label` is exactly `invoices` - the constant `INVOICE_EMAIL_LABEL` in `app/services/billing/payers.py`, compared as stored, case included. The take-over writes `payer.invoice_email` only onto a payer that comes from the registration (the contact for `guardian`, a reused `contact_party_id` included; the student for `student`), never onto a `payer_party_id` (decision P): a payer it creates gets the address with that label - one contact info when `contact.email` is the same address after `normalize_contact_value`; a reused payer that holds the address with no label gets the label (`update_contact_info`), one that lacks it gets it added with the label (`add_contact_info`). A reused payer that holds the address under another label, or another e-mail labelled `invoices`, is the request code `invoice_email_conflict`: the take-over changes no label the maintainer set. Without the answer nothing is labelled. A reused payer that gains a second e-mail without the label from `contact.email` (decision R) has no recipient under billing's M13 (approved 2026-12-13) until the maintainer labels one `invoices` in the CRM; while sending is on, billing's preview warns `no_invoice_recipient`. | knotum Site's A-R12: billing's M13 (approved 2026-12-13) takes as the recipient the payer's one e-mail contact info whose `label` is exactly `invoices` (`INVOICE_EMAIL_LABEL`, compared as stored, case included); without one, the payer's only e-mail; no e-mail, several labelled `invoices`, or several with none so labelled: no recipient - a send is then `409 no_invoice_recipient`; the take-over keeps the first case to at most one such e-mail, so the recipient is never a guess. The label is the CRM's existing free-text field, so neither the CRM nor its schema changes; the constant lives in billing, whose M13 reads it and which the registration may import, never the reverse. A family's answer silently overruled by an older label, or a label the maintainer chose silently overwritten, would send invoices where nobody meant. _Added 2026-12-10._ |

## Verified behavior

"Recorded" means a fixture of SP-SD's run `run202611112124164167` (billing.md); "Docs" means a reading of the
code named; "Not verified" is answered by RG-SP1, which the maintainer runs.

| Question | Result |
|---|---|
| Does `POST /Contact` create a person contact? | Recorded (`contact-11`, the spike's `_new_contact`): `surename`, `familyname` and `category` `{"id": 3, "objectName": "Category"}` answer `201` with the contact; sevDesk assigns `customerNumber`. |
| Which keys does a contact read carry? | Recorded (`contact-reads-12`): `surename`, `familyname`, `name`, `customerNumber`, `category`, `status`, `gender`, `academicTitle`, `titel` among others; `Contact` in `app/integrations/sevdesk/models.py` models id, `customerNumber`, `category` and `sevClient` only. |
| Does an invoice need an address on its contact? | Recorded (billing.md, Verified behavior): "Issuing needs an address on the contact and a number". Drafts take the contact's default address (`takeDefaultAddress` in `invoice_payload`). |
| How is a billing address added? | **Not verified.** No knotum API code or spike step ever wrote or read `ContactAddress`; only the recorder's scrub list (`_PEOPLE` in `app/integrations/recording.py`) names it. RS1. |
| How is an e-mail added? | **Not verified.** As above for `CommunicationWay`. RS2. |
| Can a reconcile find a contact it created? | Partly recorded: `GET /Contact?customerNumber=...&depth=1` is recorded (S3), and `create` (the creation time) is on every contact read (`contact-11`, `contact-reads-12`). **Not verified:** a filter by name and `countAll` on the listing. RS3. |
| Can the doctor check the category id? | **Not verified.** No knotum API code reads a `Category`; `_exists` in `app/cli/sevdesk_doctor.py` checks the user, the unit and the custom field setting only. RS3 records `GET /Category/{id}`. |
| Does a new address become the one an invoice takes? | **Not verified.** RS4. |
| Which contact field makes `[%VOLLEANREDE%]` greet "Sehr geehrte Frau ..."? | **Not verified.** The trial's contact without one greets "Sehr geehrte Damen und Herren" (billing.md, Head text). RS5; no fixture can answer it alone, because the recorder keeps only `customerNumber` and `status` of a `Contact` (`_PEOPLE` in `app/integrations/recording.py`) and a rendered PDF by its size: the maintainer reads the rendered PDFs, which stay outside the repository, as for billing's Q2. |
| How does a refused address or e-mail write read? | **Not verified.** RS6. |
| Which version does a legal text carry? | Docs (knotum Site, `packages/documents/`): front matter `version` (free line text) and `effectiveDate`, exported as `documentVersions` by `@knotum/documents/meta`; the withdrawal notice includes the AGB's partial, and the build fails when the two differ - so `widerruf` always carries the AGB's version. |
| How long is a token? | Docs: `generate_secret` returns its prefix and `secrets.token_urlsafe(nbytes)`; 32 bytes are 43 URL-safe characters without padding, 46 with `rg_`. |

## What exists: reuse, change, rebuild

| Existing | Verdict | What and why |
|---|---|---|
| `generate_secret`, `digest` (`app/core/auth/secrets.py`) | reuse | The link token and its stored form (decision E). |
| `issue_action_token`, `find_live_action_token`, `spend_action_token` (`app/services/auth/action_tokens.py`), `UserActionToken` (`auth.user_action_token`) | reuse (the pattern) | The table belongs to a user account (`user_account_id`, `UserActionTokenPurpose`); a family has none. The registration keeps its digest in its own row, with the same rules: answered once, digest only, a new one replaces the old. |
| `Scope`, `CLIENT_ONLY_SCOPES` (`app/core/auth/scopes.py`), `ROLE_SCOPES` (`app/core/auth/roles.py`) | change | Three scopes; `registration:submit` client-only; read and write in the `admin` role (decision Y). `VOUCHED_SCOPES` stays as it is. RG-1 adds `registration:submit` to the members of `CLIENT_ONLY_SCOPES` that [`user-authentication.md`](user-authentication.md) and AUTH-7 name (_amended 2026-12-15: was "`docs/ARCHITECTURE.md` (auth section) and `user-authentication.md` describe `CLIENT_ONLY_SCOPES` as the login and exchange scopes; both change in RG-1"; billing's SF-PAY rewrote that description first_). |
| `grant_client_scopes`, `EXCLUSIVE_CLIENT_SCOPES`, `resolve_token_scopes` (`app/services/auth/scopes.py`), `just bootstrap-client` | reuse | A client-only scope is refused in `delegated` mode already. A person's token carries the client's delegated grants intersected with the role's scopes ([ADR 0008](../decisions/0008-user-authentication-and-reach.md), point 3), so the maintainer grants `registration:submit` (`application`) to knotum Site's client and `registration:read registration:write` (`delegated`) to the admin's client with the existing recipe ([Configuration](#configuration)). |
| `require_scopes`, `require_application_scopes`, `ApplicationPrincipal`, `Principal.subject` (`app/core/auth/`) | reuse | Admin routes guard by scope; the form's routes take `Annotated[ApplicationPrincipal, require_application_scopes(Scope.REGISTRATION_SUBMIT)]`, as `ExchangeClient` in `app/api/v1/auth/params.py`. |
| `create_person`, `NewContactInfo`, `StudentRoleData` (`app/services/crm/persons.py`, `inputs.py`), `add_contact_info`, `update_contact_info`, `put_relation`, `load_party`, `saved` | reuse | The take-over's CRM writes, each ending as the CRM's write services do; `NewContactInfo.label` and `update_contact_info`'s `label` carry the label `invoices` (decision EE). |
| `Party`, `PARTY_GRAPH` (`app/services/crm/parties.py`), `PersonDetail`, `CompanyDetail` (`app/api/v1/crm/schemas.py`), the CRM's error catalog (`app/services/crm/errors.py`) | change | RG-21 (Q1): the new `Address` (`core.address`, one per party) and `Party.address`, loaded by `PARTY_GRAPH` and shown as `address` in both details; `put_address` and `remove_address` in the new `app/services/crm/addresses.py`; the take-over writes through `put_address`, billing's contact steps and RG-P1-3 read `Address` from `app.core.db.models`; `AddressNotFoundError` joins the closed catalog ([`crm-api.md`](crm-api.md), amended 2026-12-13). |
| `app/services/crm/subjects.py` (`require_subjects`, `list_subjects`, `get_subject`, `create_subject`, `update_subject`, `_unique_title`) | change | RG-20: `create_subject` and `update_subject` take `aliases` and set them as a whole; `list_subjects` and `get_subject` load them; `_unique_title` becomes `_unique_names`, which locks the subject table and checks titles and aliases together ([Subject aliases](#subject-aliases)). No public coroutine is added, so `NOT_AGGREGATE_WRITES` in `tests/db/crm/test_crm_write_services.py` is unaffected by RG-20 (it lists all four already). RG-5: the module gains the public read `subjects_by_title` - titles to subjects ignoring case, by title, then alias, the unknown ones named (decision S); `NOT_AGGREGATE_WRITES` gains it. `require_subjects` stays. |
| `Subject`, `uq_subject_title_lower` (`app/core/db/models/core/subject.py`) | change | Gains the relationship `aliases` to the new `SubjectAlias` (RG-20); the index stays and keeps deciding title against title. |
| `SubjectResponse`, `SubjectCreateRequest`, `SubjectUpdateRequest`, `_subjects` (`app/api/v1/crm/schemas.py`); `list_subjects`, `create_subject`, `update_subject` (`app/api/v1/crm/subjects.py`) | change, reuse | RG-20: the request models gain `aliases`; the three routes answer the new `SubjectDetail` (`id`, `title`, `aliases`). `SubjectResponse` and `_subjects` stay as the student and tutor roles embed them: `PARTY_GRAPH` (`app/services/crm/parties.py`) loads no alias, and a `from_model` touches only what it loads, so the roles show no aliases and the graph stays as it is. |
| `SubjectAlreadyExistsError` (`app/services/crm/errors.py`) | reuse | The CRM's catalog is closed: an alias equal to a title or another alias, case ignored, is this error (`409 subject_already_exists`), already declared on the create and the update. |
| `app/services/crm/contact_infos.py` | change | Gains the public read `parties_by_contact_values` - parties holding any of the given normalised values (decision R); `NOT_AGGREGATE_WRITES` gains it too (RG-5). |
| `normalize_contact_value`, `require_storable_text` (`app/services/crm/inputs.py`) | reuse | Every contact target is checked at submit as the CRM stores it; every string of the envelope is storable; neither message repeats the value (decision AA). |
| `Name` (`app/api/v1/crm/schemas.py`) | reuse (the bounds) | `app/services/registration/targets.py` may not import the CRM's API package, so the _name_ kind restates its bounds: stripped, 1 to 200 characters, storable. |
| `EXTERNAL_LINKS` (`app/services/crm/parties.py`), `PartyInUseError` | change | Gains the registration's three party columns (RG-1) and `billing.sevdesk_contact_write.party_id` (RG-10); the CRM imports their models from `app.core.db.models`, inside its border (decision A). The delete-guard registry of `tests/db/crm/test_crm_party_delete_api.py` gains them: `LINKS` once the test-budget stack has landed, `BILLING_ROWS` (the `RESTRICT` rows) before it. |
| `resolve_payer` (`app/services/crm/payers.py`) | reuse | The checks show whether a matched party already pays for someone; it is already a billing read in `NOT_AGGREGATE_WRITES`. |
| `display_names(session, party_ids)` (`app/services/crm/names.py`, billing SF2-4; not on `main`) | reuse | Names in the checks and the overview. SF2-4 moves `_display_name` out of `app/api/v1/crm/schemas.py` into it. |
| [`crm-api.md`](crm-api.md) non-goals "A composite onboarding endpoint", "Addresses" | change | The take-over is the "revisit with a real UI" that the first non-goal names: it composes CRM writes outside the CRM, and the CRM gains no route for it. A pointer line under that non-goal says so (this spec's PR). Its routes, representations, service layer, error rules and schema change gain the subject aliases (this spec's PR; built by RG-20) and the address (this spec's PR; built by RG-21), which lifts the non-goal "Addresses" but keeps its postal-code lookup out. _Amended 2026-12-13, round 3: was "the CRM gains no route and no address"._ |
| `put_rate`, `require_quarter_hour_rate` (`app/services/billing/rates.py`) | reuse | Decision Q; rule G holds for the take-over's rate. |
| `put_manual_payer`, `link_sevdesk_contact`, `get_student_payer` (`app/services/billing/payers.py`) | reuse, change | Billing mode `manual`, sevDesk modes `link`, `create` (after success) and `keep`. `link_sevdesk_contact` stays the one writer of `ext.sevdesk_contact`. The module gains `INVOICE_EMAIL_LABEL` (decision EE), which the recipient of billing's M13 (approved 2026-12-13) reads; RG-6 or billing's SF6-8, whichever lands first, adds it. |
| `BillingSettings.default_rate_cents_per_hour` (`app/core/config.py`) | reuse | The rate the read proposes and decision Q compares with. |
| `Lesson`, `LessonStatus` (`app/core/db/models/billing/lesson.py`) | reuse | The overview counts lessons; it adds no column. It reads `confirmed_at` (SF2-4) and the charges (SF5-3, SF5-5, SFP-1b), none of them on `main`; `billable` may be false on a held lesson (`ck_lesson_billable_status`), so revenue counts `billable` lessons only ([Overview](#overview)). |
| `Database`, `get_database` (`app/core/db/database.py`, `app/core/db/dependencies.py`) versus `DBSession` | reuse | The take-over and the two sevDesk-contact routes take the `Database` and open their own sessions (decision N); every other route keeps `DBSession`. |
| `SevdeskClient` (`app/integrations/sevdesk/client.py`) | change | Gains the contact writes, the reads their reconcile needs and `get_category` (RG-9); each write refuses before sending when an id setting is missing, as `save_invoice` does. |
| `SevdeskConnect`, `sevdesk_connect` (`app/services/billing/payment_requests.py`), `SevdeskUnavailableError`, `SevdeskRefusedError` (`app/services/billing/errors.py`) - SF-PAY, **not merged** (branch `feat/billing-payment-requests`) | reuse | The connection and its errors for RG-10 and RG-11; RG-10 needs SF-PAY on `main`. |
| `_exists` checks (`app/cli/sevdesk_doctor.py`) | change | The doctor checks every configured account id; `SEVDESK__CUSTOMER_CATEGORY_ID` gets the same check through `get_category` (RG-9), or a wrong id shows only at the first take-over. |
| `Contact` (`app/integrations/sevdesk/models.py`) | reuse | Stays as it is; the reconcile reads names through a model of its own, used nowhere else. |
| `IntegrationHttp.write`, `PlannedRequest` (`app/integrations/transport.py`), `OutcomeUnknownError` (`app/integrations/errors.py`) | reuse | Every contact write: `dry_run` plans, a write leaves once, an unclear answer is unknown. |
| `SevdeskSettings` (`app/integrations/sevdesk/config.py`) | change | Gains `customer_category_id` (`SEVDESK__CUSTOMER_CATEGORY_ID`). |
| `scripts/sevdesk_spike.py` (`_new_contact`, `CUSTOMER_CATEGORY_ID`), `Recorder`, `_PEOPLE` (`app/integrations/recording.py`) | change, reuse | New steps RS1 to RS6 (RG-8); the recorder already scrubs `ContactAddress` and `CommunicationWay` to structure, keeps of a `Contact` only `customerNumber` and `status` (so `gender` and the like go), and records a PDF by its size (`MAX_STRING`): RS5's answer is the maintainer's reading of the rendered PDF. |
| `PASSES` (`app/workers/housekeeping.py`) | change | Gains the retention passes (RG-14, Q4). |
| `REDACTED_PATH_SEGMENTS`, `_logged_path` (`app/core/logging/middleware.py`) | reuse | Only paths are logged, never a body, and no token reaches a path (decision G), so nothing is added. |
| `handle_domain_error` (`app/api/v1/common/errors.py`) | reuse | Builds the error envelope without route headers; `no-store` is set on `200` answers only (decision H). |
| `OPENAPI_TAGS` (`app/api/v1/common/openapi.py`), `router` (`app/api/v1/router.py`) | change | The tag `registration` and its router; `operation_id` derives as `registration_<name>`. |
| `get_schemata` (`app/core/db/models/schemata.py`), `migrations/env.py` | reuse | The model package `registration` brings its schema (MIG-6). `_APPLICATION_SCHEMAS` changes (RG-1), and `test_the_models_define_the_six_schemas` before the test-budget stack, which replaces it with a test that derives the schemas. |
| `tests/api/test_openapi_contract.py` (`OPERATION_ID_PATTERN`; before the test-budget stack also `test_the_bot_api_is_gone` and `PAGED_ENDPOINTS`, which that stack removes) | change | The pattern names `registration` (RG-2). Before that stack lands, the path areas of `test_the_bot_api_is_gone` name `registrations` and each paged route gets its `PAGED_ENDPOINTS` entry (RG-2, RG-16); after it, nothing else here changes. |
| `tests/db/crm/test_crm_write_services.py` (`NOT_AGGREGATE_WRITES`) | change | The two new CRM reads join it (RG-5), as SF2-4's `names.display_names` does. |
| The `crm-services` and `crm-api` rows of `test_each_layer_imports_nothing_of_app_but_what_its_boundary_allows` (`tests/test_architecture.py`, test-budget stack; before it, `tests/api/test_crm_architecture.py`) | reuse | Their allowed imports already cover `app.core`, where the registration's models live; the CRM may not import the registration's services. |
| `test_each_layer_imports_nothing_of_app_but_what_its_boundary_allows`, `test_only_the_payer_service_writes_sevdesk_contacts`, the package list of `test_the_endpoints_neither_catch_errors_nor_raise_http_exceptions_and_type_every_parameter_by_an_alias` (`tests/test_architecture.py`, test-budget stack; before it, `tests/api/test_billing_architecture.py` and per-domain files) | change | RG-1 adds the boundary rows `registration-services` and `registration-api`; RG-2 adds `app/api/v1/registration` to the package list; RG-10 names `sevdesk_contacts.py` among the billing services that may take the `Database` (SF6-1's check) and `test_only_the_payer_service_writes_sevdesk_contacts` keeps `link_sevdesk_contact` the one writer of `ext.sevdesk_contact`. The `billing-services` and `billing-api` rows stay. |
| `ROUTES` (`tests/api/test_route_contract.py`, test-budget stack; before it, `PATH_VALUES` and `_required_scope` in `tests/api/test_billing_auth.py`, `test_the_billing_endpoints_carry_no_boilerplate`, and `ENDPOINTS` and `EXPECTATIONS` in `tests/api/test_billing_error_contract.py`) | change | One row per route - its scope and its error rows: the registration's routes (RG-2, RG-3, RG-4, RG-6, RG-11, RG-19) and the overview's (RG-15, RG-16). |
| [ADR 0009](../decisions/0009-bot-owns-its-discord-workflows.md), [ADR 0010](../decisions/0010-outbound-integrations.md), [ADR 0011](../decisions/0011-integration-jobs-and-graph-notifications.md) | reuse | Decision B reads ADR 0009; the contact writes follow ADR 0010 points 2 and 3; nothing here is a job but the retention passes. |
| [`billing.md`](billing.md) | change | Pointer rows for the overview routes, the contact writes, the setting and the "Never" list (this spec's PR). |
| `docs/testing.md` (test-budget stack) | change | REG-1 to REG-13, BIL-38 to BIL-40; BIL-20, CRM-9 and CRM-10 change ([Test contract](#test-contract)); added by RG-1. CRM-5 changes with RG-20. |
| `docs/ARCHITECTURE.md`, `docs/DATABASE_SCHEMA.md`, `AGENTS.md` (schema and test lists), `.env.example` | change | The new domain, schema, tests and settings, each in the slice that brings them. RG-20: `core.subject_alias` in `DATABASE_SCHEMA.md`; in `ARCHITECTURE.md` the "Uniqueness by constraint" bullet (`_unique_names`, and the check across titles and aliases under a table lock, which no single constraint can make) and "Not in any feed" (subject titles and aliases). |

## States

| From | Action | To | Who |
|---|---|---|---|
| - | create (`POST /registrations`) | `sent` | the maintainer |
| `sent` | submit (`POST /registrations/submit`; a link token rotates) | `submitted` | the family |
| `submitted` | submit again | `submitted` (answers replaced, or consents added by a consents-only submit) | the family |
| `sent`, `submitted` | new link (`POST .../link`) | unchanged | the maintainer |
| `sent` | reminder (`POST .../reminders`), change (`PATCH`) | `sent` | the maintainer |
| `sent` | discard (`POST .../discard`) | `discarded` | the maintainer |
| `submitted` | decline (`POST .../decline`) | `declined` | the maintainer |
| `submitted` | take over (`POST .../take-over`) | `taken_over` | the maintainer |
| `taken_over` | record the contract confirmation (`POST .../confirmation`) | `taken_over` | the maintainer |

Every other action on a registration is `409 registration_state`. Every action locks the registration's row first,
so two take-overs, or a take-over and a submit, run one after the other. `closed_at` is set when a registration
reaches a closed state. Toward the family, `sent` reads `open` and `submitted` reads `submitted`; a closed one is
`registration_closed` (decision H).

## The registration

### Tables

```text
registration.registration
  id                    UUID PK
  state                 registration_state NOT NULL           -- sent | submitted | taken_over | declined | discarded
  channel               registration_channel NOT NULL         -- whatsapp | email | other
  sent_at               TIMESTAMPTZ NOT NULL
  sent_by               TEXT NOT NULL                          -- Principal.subject
  first_meeting_on      DATE NULL                              -- D1 "Kennenlernen am ..."
  token_digest          TEXT NOT NULL UNIQUE                   -- the live token, decision E
  token_kind            registration_token_kind NOT NULL      -- link | rotated, decision F
  token_expires_at      TIMESTAMPTZ NOT NULL
  submit_count          SMALLINT NOT NULL DEFAULT 0           -- submits that changed something, decision M
  reminded_at           TIMESTAMPTZ NULL
  reminder_count        SMALLINT NOT NULL DEFAULT 0
  prefill               JSONB NOT NULL                         -- [{target, value}], decision H
  form_id               TEXT NULL
  form_version          TEXT NULL
  answers               JSONB NULL                             -- the snapshot, decision J
  submitted_at          TIMESTAMPTZ NULL                       -- the last submit that changed something
  closed_at             TIMESTAMPTZ NULL
  student_party_id      UUID NULL -> core.party ON DELETE RESTRICT
  contact_party_id      UUID NULL -> core.party ON DELETE RESTRICT
  payer_party_id        UUID NULL -> core.party ON DELETE RESTRICT
  answers_cleared_at    TIMESTAMPTZ NULL                       -- RG-14, Q4
  confirmation_sent_at  TIMESTAMPTZ NULL                       -- decision DD, written by RG-19
  confirmation_channel  registration_channel NULL
  confirmation_recorded_by TEXT NULL                           -- Principal.subject
  created_at, updated_at
  ck_registration_state: sent -> answers, submitted_at, closed_at NULL;
                         submitted -> answers, form_id, form_version, submitted_at NOT NULL, closed_at NULL;
                         taken_over -> submitted_at, closed_at, student_party_id, payer_party_id NOT NULL;
                         declined, discarded -> closed_at NOT NULL;
                         answers NULL only in sent or once answers_cleared_at is set;
                         the three confirmation_* columns all NULL or all set, set only in taken_over
  ix_registration_state_updated (state, updated_at DESC)

registration.consent                                          -- append-only, decision L
  id                    UUID PK
  registration_id       UUID NOT NULL -> registration.registration ON DELETE CASCADE
  kind                  consent_kind NOT NULL                 -- accepted | acknowledged | requested_early_start
  document              consent_document NOT NULL             -- agb | datenschutz | widerruf
  version               TEXT NOT NULL
  effective_date        DATE NOT NULL
  given_at              TIMESTAMPTZ NOT NULL                  -- one value per submitted set
  uq_consent_set UNIQUE (registration_id, given_at, kind, document)
```

The current consent of a pair of `kind` and `document` is that pair's row with the latest `given_at` (decision L).
The revision is the next free number in merge order; its downgrade drops the five enum types. RG-4c (Q8) adds
`replaced_link_digest TEXT NULL UNIQUE` in a revision of its own.

### Admin routes

Under `/api/v1/registrations`, tag `registration`. R is `registration:read`, W is `registration:write`. The static
path `summary` is declared before `/{registration_id}`.

- **`POST /`** (W) - `channel`, optional `first_meeting_on`, `prefill` (a list of `{target, value}`, each target at
  most once, checked as an answer of that target, with `student.firstname` and `student.lastname` present). `201`
  with the registration and `link`: `{token, expires_at}` (decision E).
- **`GET /`** (R) - `Page` of list items, newest change first (`updated_at`, then `id`); filters `state` and
  `student_id`. An item: `id`, `state`, `student_name` (from the answers' or else the prefill's student names),
  `subjects` and `grade` (the same way), `registrant`, `contact_relation`, `channel`, `sent_at`, `waiting_days` (in
  `sent`: Berlin days since the Berlin day of `sent_at`), `reminded_at`, `reminder_count`, `submitted_at`,
  `closed_at`, `student_party_id`, `confirmation_sent_at` (from RG-19), `updated_at`.
- **`GET /summary`** (R) - the count per state.
- **`GET /{registration_id}`** (R) - the item plus `first_meeting_on`, `token_expires_at`, `prefill`, `form_id`,
  `form_version`, `answers` (in full), `answers_cleared_at`, `submit_count`, `consents` (every set: kind, document,
  version, effective date, given at, `current`; newest first), `contact_party_id`, `payer_party_id`, `checks` (in
  `submitted`; [Take-over](#take-over)) and `sevdesk_contact` (after a take-over; [The sevDesk
  contact](#the-sevdesk-contact)).
- **`PATCH /{registration_id}`** (W) - `channel`, `first_meeting_on`, `prefill`; in `sent` only.
- **`POST /{registration_id}/link`** (W) - a new link in `sent` or `submitted`; the live token, a rotated one
  included, is unknown at once, and `submit_count` starts again at 0 (decision M); `sent_at` stays the first link's
  time, the rate's first day (decision Q). `200` with the registration's read and `link`: `{token, expires_at}`.
- **`POST /{registration_id}/reminders`** (W) - decision I; in `sent` only.
- **`POST /{registration_id}/discard`**, **`POST /{registration_id}/decline`** (W) - decision C.
- **`POST /{registration_id}/confirmation`** (W) - `channel`, optional `sent_at`; in `taken_over` only (decision DD).
  Without `sent_at` a stored time stays. The read then carries `confirmation` (`sent_at`, `channel`; `null` before),
  the list item `confirmation_sent_at`.
- **`POST /{registration_id}/take-over`**, **`POST /{registration_id}/sevdesk-contact`**,
  **`POST /{registration_id}/sevdesk-contact/reconcile`** (W) - [Take-over](#take-over). These three take the
  `Database`, not `DBSession` (decision N); a check in `tests/test_architecture.py` names them as the only
  registration routes that may.

`POST /` and `POST /{registration_id}/link` answer the registration's read plus `link`; every other write answers the
registration's read. An unknown id is `404 registration_not_found`.

### The form's routes

Both need an application principal with `registration:submit` (`Annotated[ApplicationPrincipal,
require_application_scopes(Scope.REGISTRATION_SUBMIT)]`), take the token in the body and answer a `200` with
`Cache-Control: no-store` (decisions G, H).

- **`POST /lookup`** - `{token}`; `200` with `registration_id`, `state` (`open` or `submitted`), `expires_at`,
  `prefill` (`{target, value}`) and `consents` (the current consent of each pair: kind, document, version). From
  RG-4b (Q7), a rotated token in `submitted` also gets `form_id`, `form_version` and `answers` as
  `{key, value}`. It writes nothing.
- **`POST /submit`** - `{token}` and the envelope below; `200` with `registration_id`, `state` `submitted`,
  `submitted_at` and, when the token was a link, `rotated`: `{token, expires_at}` - the token the family's browser
  keeps (decision F). In `sent` it submits, in `submitted` it replaces - or, without answers, only adds consents
  (decision M).

A token that does not match `^rg_[A-Za-z0-9_-]{43}$` is a `422` of the request model; it reads no row.

### The envelope

| Part | Bounds |
|---|---|
| `form_id`, `form_version`, `answers` | All three, or none in a consents-only submit (decision M) |
| `form_id` | `^[a-z0-9][a-z0-9-]{0,63}$` |
| `form_version` | 1 to 64 characters of `[A-Za-z0-9._-]` (knotum Site computes 12 hex digits) |
| `answers` | 1 to 100 items; `key` unique and `^[A-Za-z][A-Za-z0-9_.-]{0,63}$`; a target at most once |
| `section`, `label` | 1 to 100, 1 to 300 characters |
| `value` | a string of 0 to 2000 characters, a list of at most 20 strings of 1 to 200 characters, or a boolean |
| `display` | 0 to 2000 characters |
| `target` | a `RegistrationTarget` or `null`; a value of a target must have that target's kind (next section) |
| `consents` | at most 6, at least 1 in a consents-only submit; each pair of `kind` and `document` once; `version` 1 to 100 characters; `effective_date` a date |
| The whole | at most 64 KiB as stored JSON; every string storable (`require_storable_text`); with answers, `student.firstname` and `student.lastname` present |

A refusal is a `422` of the request model whose `errors` name the place (`["body", "answers", 3, "value"]`) and never
the value. A refused submit stores nothing.

### Target vocabulary

The kinds: _name_ - 1 to 200 characters, stripped, storable (the bounds of the CRM's `Name`, restated in
`targets.py`, which may not import the CRM's API package); _text(n)_ - 1 to n characters; _e-mail_, _phone_ -
accepted by `normalize_contact_value`; _flag_ - a boolean; _choice_ - one of the values listed; _titles_ - 1 to 10
strings of 1 to 200 characters. _Amended 2026-12-13, round 4 (Q9): the kind country (an ISO 3166-1 alpha-2 code
by its form, or `other` for knotum Site's "anderes Land"), added in round 3, is dropped._

| Target | Kind | What the take-over does with it |
|---|---|---|
| `registration.registrant` | choice `guardian`, `student` | `guardian`: the contact is a person of its own and pays. `student`: the student registers for themself, holds the contact data and pays. |
| `student.firstname`, `student.lastname` | name | The student's `Person`. |
| `student.grade` | text(20) | Answers only (Q2). |
| `student.school_type` | text(100) | Answers only (Q2). |
| `student.subjects` | titles | The student role's subjects (decision S). |
| `student.preferred_meeting_tool` | choice of `PreferredMeetingTool`'s values | The student role's `preferred_meeting_tool`. |
| `student.discord_name` | text(100) | Answers only (decision W). |
| `contact.firstname`, `contact.lastname` | name | The contact's `Person` (`guardian` only). |
| `contact.relation` | choice `mother`, `father`, `other` | `mother`, `father`: `parent_of` from the contact to the student. |
| `contact.phone` | phone | A phone contact info - the contact's for `guardian`, the student's for `student`. |
| `contact.whatsapp` | flag | `true`: that phone's label is `WhatsApp`. |
| `contact.email` | e-mail | An e-mail contact info, on the same party as the phone. |
| `payer.invoice_email` | e-mail | The payer's e-mail contact info labelled `invoices` - the recipient of billing's M13 (approved 2026-12-13) - on a payer from the registration only (decision EE); the sevDesk contact's e-mail (decision T). |
| `payer.salutation` | choice `female`, `male`, `none` | The sevDesk contact's salutation, in the field RS5 identifies (Q6), from RG-12; answers only until then. |
| `payer.address.street` | text(200) | The payer's CRM address (`put_address`, RG-21), on a payer from the registration only, when street, postal code and city are answered; RG-11 creates the sevDesk contact's address from it (Q1, decision T). _Amended 2026-12-13, round 3: was "The sevDesk contact's address (Q1)."_ |
| `payer.address.postal_code` | text(20) | As above; `create` takes only five digits (decisions T, BB). |
| `payer.address.city` | text(100) | As above. |
| `lesson.minutes` | choice `45`, `60`, `90` | Answers only (planning a series is goal 3's). |
| `registration.declared_adult` | flag | Answers only: the registrant's declaration "of age" (knotum Site's field `adult`, sent for `student`). RG-14's clearing keeps the item until the P2 statement is recorded from it (Q4). |
| `registration.declared_guardian` | flag | Answers only: the contact's declaration of being a guardian (knotum Site's field `guardian`, sent for `guardian`). Kept as `registration.declared_adult` is (Q4). |

A value whose target the knotum API does not know is refused at the submit; knotum Site's form takes its targets from
the generated client. Q9 decides that every address is German: the form asks no country, and the vocabulary has no
country target. _Amended 2026-12-13, round 3, as this spec's consequence of Q1: was "it joins the vocabulary once RS1
has shown sevDesk's country list, in a slice this spec adds then (decision K), and until then the form's country
answer is kept without a target"._ _Amended 2026-12-13, round 4 (Q9): was "Q9 decides the `payer.address.country`
target (ISO 3166-1 alpha-2 or `other`, default `DE`); it joins the vocabulary with RG-1, before RG-4 goes live,
because the CRM's address stores the country (Q1); `other` keeps knotum Site's "anderes Land" from defaulting to
`DE`", and the table's row `payer.address.country` is dropped._ The two declarations are statements
of the answer, not CRM fields, so they sit under `registration.` beside `registration.registrant` (the A-R3 pattern); a
flag, since knotum Site's form sends a checkbox's boolean. The knotum API checks only the kind: which declaration a
registrant must give is the form's rule (knotum Site's Q2), and the take-over raises no blocker for a missing one.

## Subject aliases

CRM code, owned by this spec as its other CRM-composing parts are, built by RG-20 before RG-5 (decision S). The CRM's
rules hold: it imports only `app.core` and itself, its error catalog is closed, and subjects stay reference data
outside the party aggregate (no `saved(...)`, no party's `updated_at`).

```text
core.subject_alias
  subject_id            INTEGER NOT NULL -> core.subject ON DELETE CASCADE
  alias                 TEXT NOT NULL
  PRIMARY KEY (subject_id, alias)
  uq_subject_alias_lower UNIQUE INDEX (lower(alias))
```

- **Model.** `SubjectAlias` in `app/core/db/models/core/subject_alias.py`, exported by `app.core.db.models`;
  `Subject.aliases` with `cascade="all, delete-orphan"` and `passive_deletes=True`, as the foreign key cascades. The
  revision takes the next free number in merge order; its downgrade drops the table.
- **Routes.** `GET /api/v1/crm/subjects`, `POST /api/v1/crm/subjects` and `PATCH /api/v1/crm/subjects/{subject_id}`
  answer `SubjectDetail` (`id`, `title`, `aliases` - sorted ignoring case, then as stored). `SubjectCreateRequest`
  gains `aliases: list[Name]` (default empty), `SubjectUpdateRequest` `aliases: list[Name] | MISSING`; a list holds
  at most `MAX_SUBJECT_ALIASES` (20) aliases, and two equal ignoring case are a `422` of the request model, as is an
  alias equal, ignoring case, to the `title` sent in the same body (crm-api.md decision I(2): what needs no database
  lives in the model). A sent list replaces the subject's aliases in full; an empty one removes them; a `PATCH`
  without it keeps them. Scopes, operation ids and error rows stay. `SubjectResponse` stays `id`, `title`: the roles
  embed it, and `PARTY_GRAPH` loads no alias.
- **Services.** `create_subject(session, *, title, aliases=())` and `update_subject(session, subject_id, *,
  title=None, aliases=None)` (`None`: unchanged); `list_subjects` and `get_subject` load the aliases with
  `selectinload(Subject.aliases)`. The update deletes the aliases it drops and flushes before it adds the new ones:
  the unit of work inserts before it deletes, which a re-spelled alias would trip on `uq_subject_alias_lower`. An
  update that changes anything takes the lock of `_unique_names` first and only then loads the subject with its
  aliases (`populate_existing=True`, as `update_lesson` in `app/services/billing/lessons.py` loads after its row
  lock), so the set it replaces is the committed one and a subject deleted meanwhile is `404 subject_not_found`.
- **One name space.** No title or alias equals, case ignored, another subject's title or any other alias, and no
  alias equals its own subject's title. `_unique_title` becomes `_unique_names`: before an update loads the
  subject, and before its SAVEPOINT, it takes `LOCK TABLE core.subject IN SHARE ROW EXCLUSIVE MODE` (that mode
  conflicts with itself and with a delete's `ROW EXCLUSIVE`, not with readers or with the `FOR KEY SHARE` of a
  role's foreign key), so two subject writes run one after the other; inside the SAVEPOINT
  it makes the change, flushes and counts the written subject's title and aliases among all titles and aliases by
  `lower()`, raising `SubjectAlreadyExistsError` for any name found twice. Both directions are that one check: a new
  title equal to another subject's alias, and a new alias equal to any title. `uq_subject_title_lower` and
  `uq_subject_alias_lower` stay the backstop within each table, and an `IntegrityError` is the same error, as today.
  Race: the second of two concurrent writes waits for the lock until the first commits, and its check then sees the
  committed names (Postgres reads each statement against a fresh snapshot in `READ COMMITTED`).
- **Billing.** `linked_parts` ([`billing.md`](billing.md#subjects-and-their-parts), SF5-7) matches a lesson's label by
  title only. Whether it may match by alias too is decided with RG-20. _Added 2026-12-30._
- **Matching.** `subjects_by_title` (RG-5) answers per title the subject whose `lower(title)` equals it, else the
  one whose `lower(alias)` does, in one statement; the name space makes both at once impossible, and the order is
  the tie-break the spec fixes should a row ever bypass the service.

Uniqueness across two tables is the one place where `ARCHITECTURE.md`'s "Uniqueness by constraint" cannot hold by an
index alone: Postgres has no unique index over two tables, and a trigger would be the first in the schema. A check
under a table lock that only subject writes take is the smallest step; RG-20 states it in that bullet.

## Take-over

### Checks

The read of a `submitted` registration carries `checks`, computed on every read and never stored:

- `blockers` - the codes of the table below that the answers raise, with `unmapped_subjects` (the titles) for
  `subject_unknown`.
- `subject_ids` - the subjects the titles map to, by title or alias (decision S).
- `contact_matches` - per party holding a contact value of the answers: `party_id`, `name`, `matched_on` (`email`,
  `phone`), `sevdesk_linked`, `manual_billing`, `pays_for_count` (decision R).
- `default_rate_cents_per_hour`.

The blocker codes are a closed list. "Read" codes come from the answers and appear in `checks`; "request" codes
come from the take-over request and appear only in a refusal's `detail`.

| Code | Raised by | What resolves it |
|---|---|---|
| `registrant_missing` | read: no `registration.registrant` answer | Nothing in the request: a new link and a resubmit. |
| `meeting_tool_missing` | read: no `student.preferred_meeting_tool` answer | Nothing in the request: a new link and a resubmit. |
| `subject_unknown` | read: a title that matches no subject's title or alias | `subject_ids` in the request (decision S), or an alias the maintainer adds in the CRM before taking over. |
| `contact_missing` | read: `guardian` without contact names | `contact_party_id` in the request. |
| `billing_address_incomplete` | read: street, city or a five-digit postal code missing (decision T; _amended 2026-12-13, round 4 (Q9): was "..., or a country answer other than `DE`", added in round 3_) | Any `sevdesk_contact.mode` but `create`. |
| `payer_not_linked` | request: `keep` on a payer without a sevDesk link | Another mode. |
| `payer_not_from_registration` | request: `create` with a `payer_party_id` (decision P) | Another mode. |
| `invoice_email_conflict` | request: `payer.invoice_email` answered and the reused `contact_party_id` that pays holds it under another label, or holds another e-mail labelled `invoices` (decision EE) | The maintainer sets the labels in the CRM (`PATCH /api/v1/crm/parties/{party_id}/contact-infos/{contact_info_id}`) and takes over again, or names no `contact_party_id`. |
| `sevdesk_contact_in_progress` | request: `create` on a payer with a contact write that is `pending` or `unknown` | `later`, or `keep` once that write is done. |
| `billing_mode_unavailable` | request: `prepaid` before RG-7 | Another billing mode; the code goes with RG-7. |
| `sevdesk_create_unavailable` | request: `create` before RG-11 | Another mode; the code goes with RG-11. |

### Request and result

`POST /registrations/{id}/take-over` takes `submitted_at` (as read), `rate_cents_per_hour` (rule G), `billing_mode`
(`invoice`, `manual`, `prepaid`), `sevdesk_contact` (`{mode: create | keep | later}` or `{mode: link,
sevdesk_contact_id}`), and optionally `contact_party_id` (a person party), `payer_party_id` (any party), `subject_ids`
and, from RG-18, `student_party_id` (Q11). A blocker the request does not resolve is `422 registration_not_takeable`,
its `detail` naming the codes. A `contact_party_id` or `payer_party_id` that names no party of the right type is `422
registration_party_invalid`; a `subject_ids` entry that names no subject is the CRM's `422 unknown_subject`
(`UnknownSubjectError`, declared on the route). `create` on a payer with a sevDesk link is `409
sevdesk_contact_already_linked`.

`take_over(database, ...)` opens one session with `Database.session()` and, in this order:

1. Lock the registration; check its state and `submitted_at`.
2. The student: `create_person` with the student role (`preferred_meeting_tool`, `subject_ids`) - and, for
   `student`, the phone and e-mail; from RG-18, the party `student_party_id` names instead.
3. For `guardian`: the contact - `contact_party_id`, or `create_person` with the phone and e-mail; on a reused
   party `add_contact_info` only for values it lacks. `put_relation` `parent_of` for a mother or father.
4. The payer: `payer_party_id`, else the contact for `guardian`, else the student. `put_relation` `pays_for` from the
   payer to the student unless the payer is the student. `payer.invoice_email` as decision EE says; the answers'
   address onto the payer's CRM address (`put_address`) as decision T says.
5. `put_rate` (decision Q, valid from the Berlin day of `sent_at`); `put_manual_payer` for `manual`; the credit account
   for `prepaid` (RG-7). A reused payer is billed by hand or has an open credit account, never both
   ([`billing.md`](billing.md#credit-accounts)): `manual` for one with an open account is billing's `409
   prepaid_account_already_open`, `prepaid` for one billed by hand its `409 payer_billed_by_hand`, both declared on the
   route; nothing is written. Before step 2 locks a party, the take-over takes the table lock of its billing mode, `IN
   ROW EXCLUSIVE MODE`: `billing.manual_payer` for `manual`, as `put_manual_payer` does, `billing.prepaid_account` for
   `prepaid`, as `open_prepaid_account` does. `just billing-backfill` locks both tables before its parties, and the
   other order could deadlock. _Amended 2026-12-21._
6. `link_sevdesk_contact` for `link`.
7. The registration: `taken_over`, `closed_at`, the three party ids.
8. Commit.

After the commit, for `create`, the sevDesk contact in sessions of its own, which read the committed payer
([The sevDesk contact](#the-sevdesk-contact)). The answer is `200` with the registration's read whatever sevDesk did
(decision CC): steps that never started, a step `failed` or `unknown` are part of the read, not an error - the
registration is taken over either way, as billing answers a draft in state `unknown` with `201`.

## The sevDesk contact

`app/services/billing/sevdesk_contacts.py` (billing code, owned by this spec) creates a payer's sevDesk contact in
three writes. Each is ADR 0010's four steps on its own row:

```text
billing.sevdesk_contact_write
  id                    UUID PK
  party_id              UUID NOT NULL -> core.party ON DELETE RESTRICT
  step                  sevdesk_contact_step NOT NULL         -- contact | address | email
  state                 sevdesk_contact_write_state NOT NULL  -- pending | succeeded | failed | unknown
  sevdesk_contact_id    TEXT NULL                             -- known once the contact step succeeded
  sevdesk_object_id     TEXT NULL                             -- the address's or the e-mail's id
  error_label           TEXT NULL                             -- the error class and HTTP status, never a message
  requested_at, finished_at, created_at, updated_at
  uq_sevdesk_contact_write_live UNIQUE INDEX (party_id, step) WHERE state <> 'failed'   -- a partial unique index
```

It stores no name, address or e-mail: those are read again when a step is sent or reconciled - the name and the
address from the CRM (`core.address`, RG-21), the e-mail from the registration's answers.

- **Create** - `create_sevdesk_contact(database, connect, request)`: it checks first - a party linked to a sevDesk
  contact is `SevdeskContactAlreadyLinkedError`, a party with a step `pending` or `unknown` is refused before any
  write (the take-over reports it as `sevdesk_contact_in_progress`); the partial unique index is only the backstop.
  Then, for each step not yet `succeeded`, in the order contact, address, e-mail: commit a `pending` row, send once,
  record the outcome in a second transaction. A step refused before it is sent (no category id) is recorded
  `failed` with its `error_label` (decision CC). The contact step reads the payer's name from the CRM (a person's
  first and last name, a company's name) and sends the category `SEVDESK__CUSTOMER_CATEGORY_ID`; the transaction that
  records its success links the contact (`link_sevdesk_contact`). The address step reads the payer's CRM address and
  sends it with the country Germany (its sevDesk id as RS1 shows it); it is refused before it is sent - recorded
  `failed` with its `error_label`, as a missing category id is - when the payer holds no CRM address or its postal
  code is not five digits, since a continuation reads the CRM after the take-over's checks (_added 2026-12-13,
  round 3; amended 2026-12-13, round 4 (Q9): was "its country is not `DE` or its postal code is not five digits"_). A
  step whose earlier step is not `succeeded` is not sent; the e-mail step is skipped without an e-mail. An `unknown`
  step stops the run.
- **Reconcile** - `reconcile_sevdesk_contact(database, connect, request)` resolves every `unknown` step by reading:
  the contact - a contact the party is already linked to, else exactly one contact with the name sent, created at
  or after `requested_at`, in a complete listing (RS3); the address or the e-mail - the contact's addresses or
  communication ways holding what was sent. One found: `succeeded`; none in a complete read: `failed`; anything else
  stays `unknown`, and the maintainer links by hand (`PUT /parties/{party_id}/sevdesk-contact`), which the next
  reconcile reads. The address step's reconcile proves `failed` only while the payer's `core.address.updated_at` is
  not later than the step's `requested_at`: the row stores no address, so after a change in the CRM what was sent is
  no longer known, the step stays `unknown`, and the maintainer checks the contact in sevDesk (ADR 0010, point 2).
  _Added 2026-12-13, round 3._
- **Again** - a `failed` step is sent again only by a person's request (`POST /registrations/{id}/sevdesk-contact`);
  a step proven `failed` that is sent again is a new write, not a retry.
- **`dry_run`** - decision V: nothing stored, the contact step's planned request answered, the later steps
  `not_started`.
- **Read** - the registration's read carries `sevdesk_contact`: per step its state - `not_started` for a step
  without a row, else the row's state - and `done`.

The registration's wrappers are `continue_contact_creation` and `reconcile_contact_creation` in
`app/services/registration/take_over.py`; they read the answers and call billing's two functions.

The registration's routes pass the e-mail from the answers; once the answers are cleared (RG-14), continuing is the
maintainer's in sevDesk. _Amended 2026-12-13, round 3 (Q1): was "pass the address and the e-mail from the answers";
the address comes from the CRM._ Billing decision J stays: the reconcile finds an object the knotum API
created, never a recipient.

## Overview

Mockup D2, a billing read (decision Z). `GET /api/v1/billing/overview?period=week|month&on=YYYY-MM-DD` (`on` defaults
to the Berlin day) and `GET /api/v1/billing/overview/students` with the same parameters and a page. A week is the ISO
week (Monday to Sunday) holding `on`, a month the calendar month; a lesson counts by the Berlin day of its start
(billing money rule 9).

| Field | Definition |
|---|---|
| `starts_on`, `ends_on` | The period, both days included. |
| `iso_week` | A week period's ISO week number (D2's "KW 50"); `null` for a month. |
| `held_minutes` | Minutes of the lessons with status `held`. |
| `scheduled_minutes` | Minutes of the lessons with status `planned` or `held` - so it includes held, as D2's bars show. Not billing's `planned_minutes` of a lesson read (SF2-4), the length of one occurrence. |
| `to_confirm_count` | Lessons that ended and that nobody decided: billing SF2-4's "not confirmed yet". |
| `revenue_cents` | The amounts of the lessons with `billable` true (held or cancelled; a held lesson with `billable` false counts nothing): the active charge's frozen amount, else the amount SF5-5's lesson read shows. |
| `uncharged_cents` | The part of `revenue_cents` of lessons without an active charge (D2 "noch nicht abgerechnet"). |
| `cancellation_count` | Lessons with status `cancelled`, every kind. |
| `billable_cancellation_count` | Those of them with `billable` (D2 "berechnet"). |
| `previous_held_minutes` | `held_minutes` of the period before (D2 "Vormonat"). |
| `buckets` | A week: seven days. A month: each ISO week that overlaps it, cut to the month's days, with `iso_week`. Each: `starts_on`, `ends_on`, `held_minutes`, `scheduled_minutes`; the buckets add up to the period's figures. |

`/overview/students` is a `Page` of `student_id`, `student_name`, `held_minutes`, `cancellation_count` and
`revenue_cents` per party that holds the student role or has a lesson in the period - zeros included, as D2's table
shows them - ordered by `held_minutes`, then `revenue_cents` (both descending), then the name and the id. D2's fourth
figure, the open invoices and how many are overdue, is `GET /api/v1/billing/invoices/summary` (decision Z).

## Route map

Under `/api/v1/registrations`, tag `registration`; R `registration:read`, W `registration:write`, S
`registration:submit` (application principal).

| Method and path | Scope | Slice | Does |
|---|---|---|---|
| `POST /` | W | RG-2 | Creates a sent registration with its link. |
| `GET /`, `GET /summary`, `GET /{registration_id}` | R | RG-2 | The list, the counts, one registration; from RG-5 with `checks`, from RG-11 with `sevdesk_contact`, from RG-19 with `confirmation`. |
| `PATCH /{registration_id}` | W | RG-2 | Channel, first meeting, prefill of a sent one. |
| `POST /{registration_id}/link` | W | RG-2 | A new link; the old one stops. |
| `POST /{registration_id}/reminders` | W | RG-3 | Logs a reminder. |
| `POST /{registration_id}/discard`, `POST /{registration_id}/decline` | W | RG-3 | Closes it. |
| `POST /lookup`, `POST /submit` | S | RG-4 | The form's lookup and submit; from RG-4b (Q7) the lookup returns answers to a rotated token, from RG-4c (Q8) a replaced link answers `409 registration_submitted`. |
| `POST /{registration_id}/take-over` | W | RG-6 | Creates student, contact, payer, the payer's address, rate and billing mode; from RG-7 `prepaid`, from RG-11 the sevDesk contact, from RG-18 onto an existing student. |
| `POST /{registration_id}/sevdesk-contact`, `POST /{registration_id}/sevdesk-contact/reconcile` | W | RG-11 | Continues or reconciles the payer's sevDesk contact. |
| `POST /{registration_id}/confirmation` | W | RG-19 | Records that the contract confirmation was sent. |

Under `/api/v1/billing` (billing.md's route map points here): `GET /overview` (`billing:read`, RG-15) and
`GET /overview/students` (`billing:read`, RG-16). No route here passes a request through to sevDesk.

Under `/api/v1/crm` ([`crm-api.md`](crm-api.md) carries the change): `GET /subjects` (`crm:read`), `POST /subjects`
and `PATCH /subjects/{subject_id}` (`crm:write`) answer `SubjectDetail` with `aliases`, and the create and the update
take them (RG-20, [Subject aliases](#subject-aliases)). RG-21 adds `PUT` and `DELETE /parties/{party_id}/address`
(`crm:write`) and `address` on the party detail (`crm:read`, `crm:read:own`). _Amended 2026-12-13, round 3: was "No
CRM route is added."_

## Error catalog

Closed. The classes live in `app/services/registration/errors.py`. A slice that seems to need another class stops
and reports.

| Category | Classes |
|---|---|
| `NotFoundError` (404) | `RegistrationNotFoundError` - an unknown id, and an unknown, replaced or expired token |
| `ConflictError` (409) | `RegistrationClosedError` (a token of a closed registration), `RegistrationStateError` (an action its state does not allow), `RegistrationChangedError` (a submit after the read the take-over names), `RegistrationSubmitLimitError` (`MAX_SUBMITS` reached), `RegistrationSubmittedError` (a replaced link of a `submitted` registration; RG-4c, Q8) |
| `DomainValidationError` (422) | `RegistrationNotTakeableError` (its blockers' codes in `detail`), `RegistrationPartyInvalidError`, `RegistrationConfirmationInvalidError` (a confirmation time after the request or before `submitted_at`; RG-19), `RegistrationConsentMissingError` (RG-13, Q3) |

Reused: billing's `SevdeskContactAlreadyLinkedError`, `RateNotQuarterHourError`, `PrepaidAccountAlreadyOpenError` (mode
`manual` for a payer with an open credit account) and, from RG-7, `PayerBilledByHandError` (mode `prepaid` for a payer
billed by hand) on the take-over; the CRM's
`UnknownSubjectError` on the take-over, for a `subject_ids` entry that names no subject; from SF-PAY,
`SevdeskUnavailableError` and `SevdeskRefusedError` (`502`) on `POST /{registration_id}/sevdesk-contact` and
`.../sevdesk-contact/reconcile` only - the take-over never answers them (decision CC). No message names a person, a
value or a token.

RG-20 adds no class to the CRM's closed catalog: an alias that equals a stored title or another alias, case
ignored, is `SubjectAlreadyExistsError` (`409 subject_already_exists`), which `POST /crm/subjects` and
`PATCH /crm/subjects/{subject_id}` declare already; an alias equal to the title of its own request is the `422` of
the request model.

RG-21 adds one class to the CRM's catalog, amended in [`crm-api.md`](crm-api.md): `AddressNotFoundError`
(`404 address_not_found`) on `DELETE /crm/parties/{party_id}/address` for a party that holds no address, as
`role_not_found` answers removing a role a person does not hold. A party that does not exist is `party_not_found`.

## Configuration

| Setting | Slice | Meaning |
|---|---|---|
| `REGISTRATION__TOKEN_EXPIRE_DAYS` | RG-1 | Days a token works after it was issued; default 30, 1 to 90 (decision F; the default is Q14's). |
| `SEVDESK__CUSTOMER_CATEGORY_ID` | RG-9 | The category of a new contact ("Kunde"); account data, empty means unset - the contact step is then refused before sending and recorded `failed` (decision CC); `just sevdesk-doctor` checks it. |

`RegistrationSettings` joins `Settings` in `app/core/config.py` like `BillingSettings`; both keys get their line in
`.env.example`. The maintainer grants `registration:submit` in `application` mode to knotum Site's own client - only
after knotum Site's privacy-policy change (Q13, RG-4) - and `registration:read registration:write` in `delegated` mode
to the admin's client (`just bootstrap-client ... --application "registration:submit"`, `... --delegated
"registration:read registration:write"`) - without the delegated grants an admin's token lacks them and the admin routes
answer `403` (ADR 0008, point 3) - and sets the category id in production; agents never do any of it.

## knotum Site's asks

knotum Site's `registration-form.md` asked the following, revised after its reviews (knotum Site's draft PRs of
2026-12-09); its rule is that the knotum API's names win. The revised asks supersede the first ones. A-R10, A-R11
and the early-start request came on 2026-12-10, after knotum Site read this spec; A-R12 and A-R13 the same day, in its
third round; A-R14 and A-R15 on 2026-12-12, after the maintainer answered knotum Site's Q1 and Q2 in its session.

| Ask | Answer |
|---|---|
| A-R1 Lookup and submit by token (revised) | Adopted as revised: `POST /api/v1/registrations/lookup` `{token}` and `POST /api/v1/registrations/submit` `{token, form_id, form_version, answers, consents}`, the token never in a path (decision G); `registration:submit` in `CLIENT_ONLY_SCOPES`, in no role, not vouched (decision Y); a cap of `MAX_SUBMITS` changed submits per registration (decision M; its value, 20, is Q14's). |
| A-R2 Answers as an envelope (extended) | Adapted: the bounds of [The envelope](#the-envelope), published as `maxLength` and `maxItems` in `openapi.json`. E-mail and phone answers are checked at submit with `normalize_contact_value`. One difference: a refusal's `loc` names the answer's index (`["body", "answers", 3, "value"]`), not its key, because pydantic's `loc` is positional and every `422` of the knotum API comes from the shared `RequestValidationError` handler; knotum Site maps the index to the key it sent. A key is not personal data; the value is never named (decision AA). The postal code is not refused (decision BB; _amended 2026-12-13, round 4 (Q9): was "not refused for its country"_). |
| A-R3 Target vocabulary (revised) | Adapted: `RegistrationTarget` takes the CRM's names where a target is one field - `student.firstname`, `student.lastname`, `student.preferred_meeting_tool`, `contact.firstname`, `contact.lastname`, `contact.phone`, `contact.email`, `payer.invoice_email`, `payer.address.street`, `.postal_code`, `.city` (_amended 2026-12-13, round 4 (Q9): `.country`, added in round 3, is dropped - every address is German_) - and stays a statement of the answer where the take-over derives the field: `student.subjects` (titles, not ids; decision S), `contact.whatsapp` (a flag that sets the phone's label), `contact.relation` (`mother`, `father`, `other`; only the first two become `parent_of`). Also `registration.registrant` (`guardian`, `student`; for `student` the `contact.*` targets apply to the student), `student.grade`, `student.school_type`, `student.discord_name`, `lesson.minutes`, `payer.salutation` (Q6) and, from A-R15, `registration.declared_adult` and `registration.declared_guardian`. The address and the invoice e-mail feed the sevDesk contact at take-over: RG-11; the address through the payer's CRM address (RG-21, Q1; _amended 2026-12-13, round 3_); the invoice e-mail is also the invoice recipient of billing's M13 (approved 2026-12-13; A-R12, decision EE). |
| A-R4 Consents (revised) | Adapted: `consents[]` of `kind` (`accepted`, `acknowledged`, `requested_early_start`), `document` (`agb`, `datenschutz`, `widerruf`), `version` and `effective_date`, append-only per pair of kind and document, stamped by the knotum API, no IP (decision L). The lookup answers the current consents' versions; knotum Site compares them with its `documentVersions` and asks again, through a consents-only submit (A-R11). The knotum API does not know the current versions, so it does not reopen a take-over on a changed AGB: once taken over, a new AGB version is the contract's matter, not the registration's. Which are required: Q3 (RG-13). |
| A-R5 Prefill (revised) | Adopted: `prefill` as `{target, value}`, typed by the maintainer at the create or a `PATCH`; from a Cal.com booking is P2 (billing PD13 keeps no first-meeting data). |
| A-R6 Lifecycle (revised) | Adopted: `state` `open` or `submitted` on the lookup, `409 registration_closed` for the three closed states (so the lookup never answers `closed`), one `404 registration_not_found`; the five states map as [States](#states) shows. Closed wins over expired. Answers go back only to the rotated token (decision H, Q7, RG-4b); a retry with the link after a lost first answer reads `409 registration_submitted` (Q8, RG-4c). |
| A-R7 Token | Adopted: `rg_` and 32 bytes base64url (46 characters), a digest only, 30 days (`REGISTRATION__TOKEN_EXPIRE_DAYS`, Q14); a new link ends the live token and resets the submit count (decision M). A reminder only logs (decision I); to end the old link the maintainer asks for a new one. |
| A-R8 Subjects | Adapted: titles map ignoring case; an unknown title is a blocker the maintainer resolves with `subject_ids` (decision S). Its "no alias table" is superseded by A-R14. |
| A-R9 Deletion | Decided by Q4 (RG-14): PD13's pattern, which knotum Site's Q12 follows, A-R13's additions included. |
| A-R10 Contract confirmation | Adopted in part. Decided (decision DD, RG-19): `POST /{registration_id}/confirmation` (`registration:write`, `taken_over` only) records `confirmation_sent_at` and `confirmation_channel` (`whatsapp`, `email`, `other`) as the maintainer reports them, with who recorded it; a separate route, not a take-over field. Decided by Q15: the record holds when, over which channel and by whom it was recorded; the knotum API stores no copy, no content and no attachment. Open: what the confirmation holds, when it must go out and how (knotum Site's Q4, legal and family-facing); the knotum API sends no confirmation, and at launch neither the link nor the reminder - until RG-P1-1 (Q5; _amended 2026-12-13, round 3: was "sends neither it nor the link and the reminder"_). |
| A-R11 Confirming again without retyping | Adopted: a submit in `submitted` may carry only `consents`; the stored answers stay, no answers go back, it moves `submitted_at` and counts toward `MAX_SUBMITS` (decision M). Weighed: decisions F and H and Q7 stand, since nothing is returned; Q8 stands, since a replaced link stays refused. Before the take-over the registration is still `submitted`, so knotum Site's reopening means the maintainer's new link (`POST /{registration_id}/link`) - the link first sent died at the first submit. After the take-over nothing reopens (A-R4). |
| Taking back an early start | Decided by Q3. Because an omitted pair stays current (decision L), unticking the box takes nothing back; as knotum Site's Q3 has it, the box is shown ticked and fixed once the lookup reports a current `requested_early_start`, and to take it back the family writes to the maintainer, who declines and creates a new registration. _Amended 2026-12-13: the alternative, a revoking consent kind, is not chosen._ |
| A-R12 The invoice e-mail as recipient | Adopted (decision EE, RG-6): the payer's invoice e-mail is the CRM's e-mail contact info whose `label` is exactly `invoices` (`INVOICE_EMAIL_LABEL` in `app/services/billing/payers.py`); billing's M13 (approved 2026-12-13) takes as the recipient the payer's one e-mail contact info whose `label` is exactly `invoices` (`INVOICE_EMAIL_LABEL`, compared as stored, case included); without one, the payer's only e-mail; no e-mail, several labelled `invoices`, or several with none so labelled: no recipient. The take-over writes it only onto a payer from the registration - never onto a `payer_party_id` (decision P) - keeps one contact info when it equals `contact.email`, and refuses with the request code `invoice_email_conflict` a reused payer that holds it under another label or holds another e-mail labelled `invoices`. |
| A-R13 Retention gaps | Taken into Q4 and decided with it (data protection, `AGENTS.md`: ask first): a `submitted` registration nobody acts on is deleted 90 days after its last submit; the clearing keeps `student.grade` and `student.school_type` until RG-P1-2 has copied them onto the student; the declarations of age and of being a guardian become the P2 stored statement, and the clearing keeps their items until it is recorded from them - unconditionally since A-R15, which gives them targets of their own (decisions J, K). RG-14 and REG-12 name the cases. |
| A-R14 Subject aliases (knotum Site's Q1) | Adopted (decision S, RG-20; reversible, so decided here): the take-over maps each `student.subjects` title to a subject by its title, else by an alias, case ignored; a title that matches neither stays `subject_unknown`. The aliases are CRM reference data the maintainer keeps: `core.subject_alias` (`subject_id`, `alias`, unique on `lower(alias)`), `aliases` on `SubjectDetail` of `GET`, `POST` and `PATCH /api/v1/crm/subjects`, set as a whole by the create and the update; titles and aliases are one name space, a clash is `409 subject_already_exists` ([Subject aliases](#subject-aliases)). knotum Site's chips may send knotum Site's titles once RG-20 and RG-5 are in and the maintainer has entered the aliases. |
| A-R15 Declarations as proof (knotum Site's Q2) | Adopted: RG-1 adds the targets `registration.declared_adult` (knotum Site's `adult`) and `registration.declared_guardian` (its `guardian`), both of kind _flag_, answers only - before RG-4 goes live, so every family's registration carries them (knotum Site's R4). Q4 keeps their items until the P2 statement is recorded from them, unconditionally - the maintainer's yes to knotum Site's Q2 of 2026-12-12, confirmed here with Q4. |

## Data protection

- A registration holds a minor's name, a family's contact data and address: decision AA holds on every path.
- Retention is Q4's (RG-14). RG-4 may merge, but no family submits before knotum Site's privacy-policy change (Q13):
  the maintainer grants `registration:submit` to knotum Site's client only then. Until RG-14 lands no registration is
  deleted.
- A submitted registration's answers - a minor's data - go back to the family's rotated token only, from RG-4b (Q7).
  Until then the lookup returns no answers.
- The privacy policy does not mention the registration form, the knotum API as the place the answers go, the address
  or the school year (knotum Site's Q7). It is a legal text: knotum Site drafts the change as its own PR before its
  phase R4, on the maintainer's request (Q13), and RG-4 goes live only after it.
- Addresses in the CRM (RG-21, Q1) are a new category of stored personal data, decided by the maintainer: a party's
  postal address, written by the take-over for the payer and by the maintainer through the CRM, shown in the party
  detail to `crm:read` and to a `crm:read:own` reader within reach, as the party's contact infos are. It lives as long
  as the party; deleting the party deletes it, and billing's M10 sets the periods for parties billing keeps. The
  privacy policy must name addresses kept in the CRM as well - flagged for the maintainer's later revision of knotum
  Site's privacy policy; knotum Site's Q13 change, drafted before R4, already covers the address and is the natural
  place to say that the take-over (RG-6) keeps it in the CRM for as long as the party, not 90 days with the answers.
  This spec changes no legal text. _Added 2026-12-13, round 3._

## Success metrics

- A synthetic family goes from a sent registration to its first invoice draft without a value typed twice: the
  maintainer enters the prefill, the family the rest, and sevDesk's contact is never edited by hand (RG-11, on the
  trial in RG-SP1's run); its address is in the CRM (RG-21).
- The take-over is one request; its local part answers in under a second on the test database.
- A log scan of the DB test run finds none of the synthetic answers' values (REG-10).
- The overview's figures for a seeded month equal a hand count of the same lessons.

## Requirements

### Must-have (P0)

**Standing criteria** - they hold for every slice and are ticked with the last one:

- [ ] The boundary rows `registration-services` and `registration-api` of
      `test_each_layer_imports_nothing_of_app_but_what_its_boundary_allows` in `tests/test_architecture.py` pass: the
      registration's services import `app.core`, `app.services.crm`, `app.services.billing` and themselves; its API
      package `app.core`, `app.api.v1.common`, `app.services.registration` and the error classes and `sevdesk_connect`
      of billing and the CRM; the rows of the CRM and billing stay, so nothing under `app/services/crm`,
      `app/api/v1/crm`, `app/services/billing` or `app/api/v1/billing` imports `app.services.registration`; only the
      take-over and the two sevDesk-contact routes take the `Database`.
- [ ] The CRM's and billing's boundary rows pass unchanged; billing's architecture checks change only as RG-10, RG-15
      and RG-16 declare.
- [ ] Every route has its row in `ROUTES` of `tests/api/test_route_contract.py` (scope and error rows);
      `just openapi` is run and `openapi.json` committed; `just test-clients` is green after a change to it.
- [ ] Until the test-budget stack lands, the same rows go into the per-domain files it replaces
      ([Test contract](#test-contract)); no `tests/api/test_registration_*.py` architecture, auth or error-contract
      file is created.
- [ ] Decision AA: no value of a synthetic family in a log line or an error body (the slice's tests capture logs).
- [ ] Synthetic data only: families are "family A", students "student B", addresses end in `example.org`.
- [ ] `docs/ARCHITECTURE.md`, `docs/DATABASE_SCHEMA.md`, `.env.example` and `AGENTS.md` change in the slice that
      changes what they describe.
- [ ] `just check-all` is green.

**RG-1 - Store, vocabulary and scopes.**
- _Technique:_ the model package `app/core/db/models/registration/` (`Registration`, `Consent`, `RegistrationState`,
  `RegistrationChannel`, `RegistrationTokenKind`, `ConsentKind`, `ConsentDocument`); one revision;
  `app/services/registration/` with `targets.py` (`RegistrationTarget`, the kinds, `check_value(target, value)`; pure:
  no session, no network, no clock) and `errors.py`; `Scope.REGISTRATION_READ`, `REGISTRATION_WRITE`,
  `REGISTRATION_SUBMIT`; `CLIENT_ONLY_SCOPES` and `ROLE_SCOPES[Role.ADMIN]`; `RegistrationSettings` in
  `app/core/config.py`; the three party columns in `EXTERNAL_LINKS`; the REG rows and the changed CRM-9 and CRM-10 in
  `docs/testing.md` (unless `calendar-week.md`'s CW-5 changed them first; then RG-1 checks them); `registration:submit`
  added to the members of `CLIENT_ONLY_SCOPES` that [`user-authentication.md`](user-authentication.md) and AUTH-7 name
  (_amended 2026-12-15: billing's SF-PAY rewrote that description first_); the
  boundary rows `registration-services` and `registration-api` in `tests/test_architecture.py` (REG-11); the scope tests
  of REG-1 in `tests/auth/test_scopes.py`.
- _Tests that change:_ `tests/auth/test_scopes.py`
  (`test_client_only_scopes_are_exactly_the_pinned_ones`, renamed by SF-PAY on 2026-12-15, and the inventories),
  `tests/auth/test_roles.py`, `test_the_models_define_the_six_schemas` in `tests/db/models/test_schemata.py` (before
  the test-budget stack only),
  `_APPLICATION_SCHEMAS` in `tests/db/test_migration_apply.py`, the `schema` parameters of
  `test_every_party_reference_of_billing_and_ext_has_its_external_link` in `tests/db/models/test_billing_models.py`,
  the delete-guard registry of `tests/db/crm/test_crm_party_delete_api.py` (`LINKS`; before the test-budget stack,
  `BILLING_ROWS`).
- _Tests:_ REG-1, REG-11, CRM-9, CRM-10, MIG-1 to MIG-4, MIG-6.
- _Acceptance criteria:_
  - [ ] `ck_registration_state` refuses each forbidden combination of state and columns (one DB test per line).
  - [ ] A party named by a registration cannot be deleted: `409 party_in_use` with kind `registration_student`,
        `registration_contact` or `registration_payer`.
  - [ ] `check_value` accepts and refuses per kind of the vocabulary table, on synthetic values, and its message
        never repeats a value.
  - [ ] `RegistrationTarget` holds every target of the vocabulary table, `registration.declared_adult` and
        `registration.declared_guardian` included (A-R15: before RG-4 goes live). _Amended 2026-12-13, round 4
        (Q9): `payer.address.country`, added in round 3, is dropped._
  - [ ] A person's token never carries `registration:submit`; a `delegated` grant of it is refused.
  - [ ] `targets.py` imports no session, no network and no clock (architecture test).
  - [ ] The downgrade drops the tables and the five enum types.

**RG-2 - Sending a registration.** _Needs RG-1._
- _Technique:_ `app/services/registration/registrations.py` (`create_registration`, `list_registrations`,
  `registration_summary`, `get_registration`, `update_registration`, `issue_link`; the headline fields from answers
  or prefill); `app/api/v1/registration/` (`registrations.py`, `params.py`, `schemas.py`) with its tag in
  `OPENAPI_TAGS` and its router in `router.py`; the admin routes of the route map's RG-2 rows; their rows in
  `ROUTES` of `tests/api/test_route_contract.py`, and `app/api/v1/registration` in the package list of
  `test_the_endpoints_neither_catch_errors_nor_raise_http_exceptions_and_type_every_parameter_by_an_alias`. RG-3,
  RG-4, RG-6, RG-11 and RG-19 add their routes' `ROUTES` rows the same way.
- _Tests that change:_ in `tests/api/test_openapi_contract.py` `OPERATION_ID_PATTERN` (gains `registration`); before
  the test-budget stack also the path areas of `test_the_bot_api_is_gone` (gain `registrations`) and
  `PAGED_ENDPOINTS` (the list), which that stack removes.
- _Tests:_ REG-1, REG-2, REG-4, REG-6, REG-9, REG-10.
- _Acceptance criteria:_
  - [ ] The create answers a token matching `^rg_[A-Za-z0-9_-]{43}$` once; the row holds only its digest; a read
        never shows either.
  - [ ] A new link makes the earlier token unknown to the lookup's query in the same transaction and sets
        `submit_count` to 0.
  - [ ] `waiting_days` counts Berlin days across a clock change.
  - [ ] A prefill without the student's names, with a target twice or with a value off its kind is a `422` that
        stores nothing.
  - [ ] `PATCH` outside `sent` is `409 registration_state`.

**RG-3 - Reminder, discard, decline.** _Needs RG-2._
- _Technique:_ `remind`, `discard`, `decline` in `registrations.py`; the three routes.
- _Tests that change:_ none.
- _Tests:_ REG-6.
- _Acceptance criteria:_
  - [ ] A reminder in `sent` stamps `reminded_at` and counts; in every other state it is `409`.
  - [ ] Discard only from `sent`, decline only from `submitted`; each sets `closed_at`; a token of either then answers
        `409 registration_closed`.
  - [ ] Two concurrent actions on one registration: one wins, the other sees the new state.

**RG-4 - The form's routes.** _Needs RG-2. Goes live - `registration:submit` granted to knotum Site's client - only
after knotum Site's privacy-policy change (Q13)._ _Amended 2026-12-13: Q3's alternative, a `revoked_early_start` kind,
is not chosen._
- _Technique:_ `app/services/registration/submissions.py` (`look_up`, `submit`, `MAX_SUBMITS`): the row by
  `digest` of the body's token, locked for the submit; rotation (decision F); the consent sets (decision L);
  `RegistrationLookupRequest`, `RegistrationSubmitRequest` and their bounds in `schemas.py`; `SubmitClient` in
  `params.py`; `Cache-Control: no-store` on both `200` answers; decision B's note on `require_access` mirrored in
  `docs/ARCHITECTURE.md`'s auth section. The lookup returns no answers (RG-4b).
- _Tests that change:_ none.
- _Tests:_ REG-1, REG-3, REG-4, REG-5, REG-10.
- _Acceptance criteria:_
  - [ ] A person's token with every scope is refused; a client without `registration:submit` is `403`.
  - [ ] Unknown, replaced and expired tokens answer the same `404` body; a closed registration `409`, also expired.
  - [ ] Each row of the envelope table has a refusing test at its bound and an accepting one inside it.
  - [ ] The first submit with a link answers a rotated token; the link is then `404`; a resubmit with the rotated
        token rotates nothing.
  - [ ] An identical resubmit leaves `submitted_at`, `updated_at`, `submit_count` and the consents as they were; a
        changed consent adds a row for its pair and changes none; an omitted pair keeps its current row; an empty
        list adds nothing.
  - [ ] A consents-only submit in `submitted` keeps the stored answers, appends only the changed pairs, moves
        `submitted_at`, counts toward `MAX_SUBMITS`, rotates a link and answers no answer; in `sent` it is
        `409 registration_state` and stores nothing; with no consent, or with only one of `form_id`, `form_version`
        and `answers`, it is a `422` of the request model.
  - [ ] The lookup returns no answers, no label and no party id, whichever token it gets.
  - [ ] A postal code of any form within text(20) is accepted (decision BB).
  - [ ] The submit past `MAX_SUBMITS` is `409 registration_submit_limit` and stores nothing.
  - [ ] No token reaches a log line: the request log of both routes shows the bare path.
  - [ ] Mutation probe: without the expiry check, the expired-token test fails.

**RG-4b - Answers back to the rotated token.** _Needs RG-4 (Q7)._
- _Technique:_ `look_up` adds `form_id`, `form_version` and `answers` as `{key, value}` for a rotated token in
  `submitted` (decision H); the lookup's answer model gains the optional fields.
- _Tests that change:_ RG-4's "the lookup returns no answers" test, for the rotated token in `submitted`.
- _Tests:_ REG-3, REG-10.
- _Acceptance criteria:_
  - [ ] The lookup with a rotated token in `submitted` returns keys and values, no label and no party id; with a link
        token, in `sent`, it returns no answers.
  - [ ] A closed registration's token answers `409` and no answers, also before the token expired.
  - [ ] Mutation probe: answering a link token too fails a test.

**RG-4c - A lost first answer.** _Needs RG-4 (Q8)._
- _Technique:_ `replaced_link_digest` on `registration.registration` (one revision): the rotating submit keeps the
  link's digest there; a lookup or submit with that link while the registration is `submitted` is
  `409 registration_submitted` (`RegistrationSubmittedError`) with no data; a new link, a take-over, a decline or
  the token's expiry clears the column.
- _Tests that change:_ RG-4's "the link is then `404`" criterion, for a `submitted` registration.
- _Tests:_ REG-2, REG-3, MIG-1 to MIG-4.
- _Acceptance criteria:_
  - [ ] After the rotating submit the link answers `409 registration_submitted` and no data; after a new link, a
        closed state or its expiry it answers as before (`404` or `409 registration_closed`).
  - [ ] A submit with the replaced link stores nothing.

**RG-5 - Take-over checks.** _Needs RG-4, RG-20 and billing SF2-4 (the CRM's display names)._
- _Technique:_ `app/services/registration/checks.py` (`take_over_checks`), raising the read codes of the
  [blocker table](#checks); `subjects_by_title` in `app/services/crm/subjects.py`; `parties_by_contact_values` in
  `app/services/crm/contact_infos.py`; `checks` on the read.
- _Tests that change:_ `NOT_AGGREGATE_WRITES` in `tests/db/crm/test_crm_write_services.py` gains
  `subjects.subjects_by_title` and `contact_infos.parties_by_contact_values`.
- _Tests:_ REG-8, REG-9.
- _Acceptance criteria:_
  - [ ] Each read code of the blocker table has a test that raises it and one that clears it.
  - [ ] `billing_address_incomplete` is raised for a postal code that is not five digits.
  - [ ] A phone written nationally matches the same number stored in E.164; a name never matches.
  - [ ] `subjects_by_title` maps titles ignoring case, by a subject's title, else by its alias, in one statement,
        and names each title that matches neither.
  - [ ] The read costs a fixed number of statements, whatever the number of matches.

**RG-6 - Take-over: CRM and billing.** _Needs RG-5 and RG-21 (the CRM's address)._ _Amended 2026-12-13, round 3:
was "Pending Q10 (the rate's first day)"; Q10 is decided._
- _Technique:_ `take_over(database, ...)` in `app/services/registration/take_over.py` - steps 1 to 8 of
  [Request and result](#request-and-result) in one session of `Database.session()`, with `invoice` and `manual`; the
  payer's address through `put_address` (decision T); the rate from the Berlin day of `sent_at` (decision Q);
  `prepaid` is `422 registration_not_takeable` (`billing_mode_unavailable`) until RG-7; `sevdesk_contact` modes
  `link`, `keep` and `later` (`create` is `sevdesk_create_unavailable` until RG-11); the invoice e-mail of decision EE
  with `INVOICE_EMAIL_LABEL` in `app/services/billing/payers.py` (unless billing's SF6-8 added it first). The route
  takes the `Database` (`get_database`), and the check in `tests/test_architecture.py` names it as allowed to.
- _Tests that change:_ none.
- _Tests:_ REG-6, REG-7, REG-8, REG-10, BIL-7, BIL-8.
- _Acceptance criteria:_
  - [ ] Each request code of the blocker table that RG-6 knows (`payer_not_linked`, `invoice_email_conflict`,
        `billing_mode_unavailable`, `sevdesk_create_unavailable`) has a test that raises it and one that clears it.
  - [ ] An unknown id in `subject_ids` is `422 unknown_subject` and writes nothing.
  - [ ] `guardian` with a mother: two persons, `parent_of`, `pays_for`, phone with label `WhatsApp`, both e-mails;
        `student`: one person holding the contact data and no `pays_for` (`resolve_payer` answers the student).
  - [ ] Decision EE: an invoice e-mail other than `contact.email` gives the payer two e-mails, only it labelled
        exactly `invoices`; the same address gives one e-mail with that label; without the answer no label is
        written; with a `payer_party_id` the address is written onto no party; a reused payer holding it unlabelled
        gets the label and no second contact info.
  - [ ] A rate equal to the default writes no rate row; another writes one valid from the Berlin day of `sent_at`,
        also when that is the day before the take-over and `sent_at` lies late in the Berlin evening.
  - [ ] Decision T: the answered address becomes the payer's CRM address; with a `payer_party_id` or without
        street, postal code or city, no address is written; a reused payer's different address is replaced, an
        equal one is no write. _Amended 2026-12-13, round 4 (Q9): was "..., country `DE` without a country answer;
        with a `payer_party_id`, a country answer `other`, or without ..."._
  - [ ] `manual` marks the payer - the `payer_party_id` when given; for a payer with an open credit account it is `409
        prepaid_account_already_open`, writes nothing and leaves the registration `submitted`.
  - [ ] A failure in any step - an unknown `contact_party_id`, a conflicting link - leaves no party, relation, rate
        or mark, and the registration `submitted`.
  - [ ] A submit after the read named by `submitted_at` is `409 registration_changed`.
  - [ ] Mutation probe: dropping the row lock lets a concurrent second take-over create a second student; its test
        fails.

**RG-7 - Take-over: credit account.** _Needs RG-6 and billing SFP-1a._
- _Technique:_ `prepaid` reads the payer's open credit account and, when there is none, calls
  `open_prepaid_account(session, payer_party_id, opened_on=<the take-over's Berlin day>, charging=<the request's
  Charging>)` of `billing.md`'s SFP-1a, with the column's default top-up; an open account of the payer is kept.
  _Amended with SFP-1b: `charging` - the default rate and the principal - joined the signature, since opening an
  account charges the lessons in its window._
- _Tests that change:_ the `billing_mode_unavailable` test of RG-6.
- _Tests:_ REG-7.
- _Acceptance criteria:_
  - [ ] `prepaid` opens one account; a payer with an open account keeps it and gets no second.
  - [ ] `prepaid` for a payer billed by hand is `409 payer_billed_by_hand`, writes nothing and leaves the registration
        `submitted`.
  - [ ] No top-up invoice and no prepaid entry is written.

**RG-8 - Spike steps for contacts.** _Scripts only; run by RG-SP1._
- _Technique:_ steps of `scripts/sevdesk_spike.py` for the rows of [Spike rows](#spike-rows) (`contact-address`,
  `contact-email`, `contact-listing`, `contact-invoice`, `contact-salutation`, `contact-refused`), each on a contact of
  the run (`_new_contact`); the endpoint each calls named in its docstring as "documented, not yet recorded". The
  write rules of billing's SF1-3b hold: one request per write, the run id on every object, a write whose exchange
  could not be recorded stops the run.
- _Tests that change:_ in `tests/integrations/sevdesk/test_sevdesk_spike.py`, the trial fixture's routes and the
  write count of the full walk.
- _Tests:_ BIL-14, BIL-17, BIL-18.
- _Acceptance criteria:_
  - [ ] Every new write is sent once and carries the run id; every address and e-mail is synthetic (`example.org`).
  - [ ] The recorder keeps only structure of `ContactAddress` and `CommunicationWay` (a synthetic run's output).
  - [ ] The recipe refuses `SEVDESK__ACCOUNT=live`, CI and a `SEVDESK__*` variable in the shell, as before.
  - [ ] No new step sends a document or a mail; a later step that would takes its address only from the trial env
        file's `SPIKE_SEND_TO`, as billing's SF1-5 does, never from an argument.

**RG-SP1 - Contact spike.** _After RG-8. The maintainer gives the go in the session; an agent then runs
`just sevdesk-spike` on a trial and writes the answers here._ If RG-8 is merged before the maintainer creates
billing's SP-SD2 trial, both run on that trial.
- _Tests:_ none.
- _Acceptance criteria:_
  - [ ] RS1 to RS6 each have a scrubbed fixture or a written reason; the fixture scan is green.
  - [ ] RS5's greeting is read by the maintainer from the rendered PDFs, which stay outside the repository, and
        written here as a sentence without a name; its fixtures record only the request bodies' field set.
  - [ ] "Verified behavior" answers the open rows, naming their fixtures; decisions T and U are confirmed or
        amended with the maintainer.

**RG-9 - sevDesk client: contacts.** _Needs RG-SP1._
- _Technique:_ `app/integrations/sevdesk/contacts.py` (`ContactDraft`, `AddressDraft`, the payloads, as
  `invoices.py`); on `SevdeskClient` `create_contact`, `create_contact_address`, `create_communication_way` (each
  through `IntegrationHttp.write`, `PlannedRequest` in `dry_run`) and the reads RS3 settles (`find_contacts`,
  `contact_addresses`, `communication_ways`), whose names are read into a model of their own and never logged;
  `get_category` and a `Category` model as RS3 records them; `customer_category_id` on `SevdeskSettings`, checked
  by `_exists` in `app/cli/sevdesk_doctor.py`; the country's id as RS1 shows it (a constant if it is sevDesk's own
  list, else a setting).
- _Tests that change:_ the `SEVDESK__` inventory in `tests/integrations/sevdesk/test_sevdesk_settings.py`; the BIL-20
  test; the account-id checks in `tests/integrations/sevdesk/test_sevdesk_doctor.py`.
- _Tests:_ BIL-14, BIL-15, BIL-17, BIL-20.
- _Acceptance criteria:_
  - [ ] Against RG-SP1's fixtures each write sends the recorded body shape once; a transit error or a 5xx is
        `OutcomeUnknownError`, a 4xx is refused.
  - [ ] Without `SEVDESK__CUSTOMER_CATEGORY_ID` `create_contact` refuses before any call.
  - [ ] The doctor reports a missing or unknown category id as it reports the other account ids.
  - [ ] No name, address or e-mail in a log line, `repr` or error.

**RG-10 - Billing: creating a sevDesk contact.** _Needs RG-9, SF-PAY (`SevdeskConnect`, `sevdesk_connect` and
its errors, not on `main` yet) and RG-21, whose `core.address` the address step reads (amended 2026-12-13, round 3)._
- _Technique:_ `billing.sevdesk_contact_write` (`SevdeskContactWrite`, `SevdeskContactStep`,
  `SevdeskContactWriteState`), one revision, with the partial unique index `uq_sevdesk_contact_write_live`;
  `app/services/billing/sevdesk_contacts.py` (`create_sevdesk_contact`, `reconcile_sevdesk_contact`,
  `contact_creation`), taking the `Database` and a `SevdeskConnect` (SF-PAY), checking an existing link or open step
  before any write; `ExternalLink("sevdesk_contact_write", SevdeskContactWrite.party_id, true())` in
  `EXTERNAL_LINKS`; `test_only_the_payer_service_writes_sevdesk_contacts` keeps `link_sevdesk_contact` the one
  writer of `ext.sevdesk_contact`.
- _Tests that change:_ `test_the_billing_party_references_are_lesson_and_rate_and_restrict` in
  `tests/db/models/test_billing_models.py`; SF6-1's list of billing services that may take the `Database` (in
  `tests/test_architecture.py`; before the test-budget stack, `tests/api/test_billing_architecture.py`);
  `BILLING_ROWS` in `tests/db/crm/test_crm_party_delete_api.py` (gains `sevdesk_contact_write`; after the
  test-budget stack, `LINKS`).
- _Tests:_ BIL-6, BIL-8, BIL-14, BIL-17, BIL-38, MIG-3.
- _Acceptance criteria:_
  - [ ] Each step's pending row is committed before its call (a test that fails the call sees the row).
  - [ ] Unknown on the contact step stops the run; a reconcile with exactly one match links it; with none in a
        complete listing marks `failed`; with two leaves `unknown`. An `unknown` address step whose CRM address
        changed after its `requested_at` stays `unknown` in a complete read that finds nothing.
  - [ ] A second creation for a linked party is `SevdeskContactAlreadyLinkedError`, and for a party with a `pending`
        or `unknown` step it is refused, each before any row is written; the index refuses a row written past the
        check (a DB test inserts one directly).
  - [ ] A step refused before sending is `failed` with its `error_label`; nothing left the process.
  - [ ] Deleting a party with a `sevdesk_contact_write` row is `409 party_in_use` with kind `sevdesk_contact_write`.
  - [ ] `dry_run` stores no row and plans the contact step only.
  - [ ] Mutation probes: sending before the commit, and resolving `unknown` without a read, each fail a test.

**RG-11 - Take-over: the sevDesk contact.** _Needs RG-6 and RG-10._ _Amended 2026-12-13, round 3: was "Pending Q1
(the address's way to sevDesk)"; Q1 is decided - the address step reads the payer's CRM address (RG-21)._
- _Technique:_ `create` in `take_over` after the commit, in sessions of its own; the address step from the payer's
  `core.address`, the e-mail step from the answers; `continue_contact_creation` and
  `reconcile_contact_creation` in `take_over.py` and their two routes, which take the `Database`; the request codes
  `payer_not_from_registration` and `sevdesk_contact_in_progress`; `sevdesk_contact` on the read, `not_started`
  included (decision CC).
- _Tests that change:_ the `sevdesk_create_unavailable` test of RG-6.
- _Tests:_ REG-7, REG-10, BIL-38.
- _Acceptance criteria:_
  - [ ] The contact step's session reads the payer the take-over committed (a test with a real `Database`, not a
        shared session).
  - [ ] An `unknown` contact step answers `200` with the registration `taken_over` and the step `unknown`.
  - [ ] A failing connect or account check answers `200`, the registration `taken_over` and every step
        `not_started`; without `SEVDESK__CUSTOMER_CATEGORY_ID` it answers `200` with the contact step `failed`.
  - [ ] `POST .../sevdesk-contact` and `.../reconcile` answer `502 sevdesk_unavailable` or `502 sevdesk_refused`
        when the connect or the account check fails; the take-over never does.
  - [ ] Continuing sends only steps not yet `succeeded`; once `answers_cleared_at` is set it is
        `409 registration_state`.
  - [ ] `create` without street, city and a five-digit postal code is the blocker `billing_address_incomplete`.
  - [ ] The address step sends the payer's CRM address as stored, with the country Germany, also after the
        maintainer changed it in the CRM between the take-over and a continuation; a continuation for a payer whose
        address was removed or whose postal code is not five digits records the step `failed` before sending.
        _Amended 2026-12-13, round 4 (Q9): was "or with a country answer other than `DE`", "when it is German" and
        "removed or is not German"._
  - [ ] `create` with a `payer_party_id` is `payer_not_from_registration` and writes nothing; `link`, `keep` and
        `later` with it pass.
  - [ ] `create` for a payer with an open contact write is `sevdesk_contact_in_progress`.

**RG-12 - Salutation.** _Needs RG-11 (Q6). Pending RS5._
- _Technique:_ `payer.salutation` to the contact field RS5 names, in `ContactDraft`.
- _Tests that change:_ none.
- _Tests:_ BIL-38.
- _Acceptance criteria:_
  - [ ] A contact created with `female` or `male` carries the field as RS5 recorded it; `none` and a missing answer
        send nothing.

**RG-13 - Required consents.** _Needs RG-4 (Q3)._
- _Technique:_ `REQUIRED_CONSENTS` in `submissions.py`; a submit after which a required pair has no current row
  (the stored rows plus the ones it carries) is `422 registration_consent_missing`, naming the document.
- _Tests that change:_ none.
- _Tests:_ REG-4, REG-5.
- _Acceptance criteria:_
  - [ ] Each required document missing from a first submit refuses it and stores nothing; an optional one may be
        missing.
  - [ ] A consents-only submit carrying only a changed `accepted` `agb` passes when `acknowledged` `datenschutz` and
        `acknowledged` `widerruf` are current; so does a full resubmit that leaves out a current pair.

**RG-14 - Retention.** _Needs RG-6 (Q4)._
- _Technique:_ `app/services/registration/housekeeping.py` with the passes Q4 decides, in `PASSES`
  (`registrations_deleted`, `registration_answers_cleared`), in the manner of `delete_expired_action_tokens`.
- _Tests that change:_ `tests/workers/test_housekeeping_cycle.py` (the pass inventory).
- _Tests:_ REG-12, REG-13, JOB-15's pattern for a bounded batch.
- _Acceptance criteria:_
  - [ ] Each pass deletes or clears exactly the rows past their period, oldest first, skipping locked rows.
  - [ ] A cleared registration keeps state, dates (the contract confirmation's included), party ids, form id and
        version, its consents and the answer items Q4 keeps (those of `student.grade` and
        `student.school_type` until RG-P1-2 has copied them, and those of `registration.declared_adult` and
        `registration.declared_guardian` until the P2 statement is recorded from them).
  - [ ] A `submitted` registration nobody took over or declined is deleted, with its consents, once 90 days after
        `submitted_at` have passed (Q4).

**RG-15 - Overview figures.** _Billing code. Needs billing SF2-4, SF2-5 and SF5-5._
- _Technique:_ `app/services/billing/overview.py` (`overview`), one aggregate query per figure group; `OverviewParams`
  and `Overview` in `app/api/v1/billing/`; the route.
- _Tests that change:_ the route's row in `ROUTES` of `tests/api/test_route_contract.py` (`billing:read`, its
  error rows); before the test-budget stack, the endpoint list of `test_the_billing_endpoints_carry_no_boilerplate`
  in `tests/api/test_billing_architecture.py`, `ENDPOINTS` and `EXPECTATIONS` in
  `tests/api/test_billing_error_contract.py` and `PATH_VALUES` and `_required_scope` in
  `tests/api/test_billing_auth.py`.
- _Tests:_ BIL-1, BIL-21, BIL-39.
- _Acceptance criteria:_
  - [ ] Every field of the [Overview](#overview) table has a test on seeded synthetic lessons, a week across the
        October clock change and a month whose ISO weeks cross both its ends included.
  - [ ] A held lesson with `billable` false counts in `held_minutes` and adds nothing to `revenue_cents`.
  - [ ] A week period carries its `iso_week`; a month carries `null`.
  - [ ] The buckets add up to the period's figures.
  - [ ] A lesson with an active charge counts its frozen amount after a rate change.

**RG-16 - Overview per student.** _Billing code. Needs RG-15._
- _Technique:_ `overview_students` in `overview.py`; the paged route.
- _Tests that change:_ its `ROUTES` row, as RG-15 (before the test-budget stack, the same per-domain registries as
  RG-15 and `PAGED_ENDPOINTS` in `tests/api/test_openapi_contract.py`).
- _Tests:_ BIL-1, BIL-40.
- _Acceptance criteria:_
  - [ ] A student without lessons is listed with zeros; a party without the role but with a lesson in the period is
        listed.
  - [ ] The order and the page are stable across equal values.

**RG-18 - Take-over onto an existing student.** _Needs RG-6 (Q11)._ _Amended 2026-12-13, round 3: was "Pending
Q11"; Q11 is approved._
- _Technique:_ an optional `student_party_id` in the take-over request - a person party from `contact_matches` or
  one holding the student role; the take-over then adds the student role if it is missing, sets the subjects and the
  meeting tool through the CRM's write services, and adds only the contact infos the party lacks (decision R); a
  reused student who pays takes the invoice e-mail as decision EE says, `invoice_email_conflict` included, and the
  address as decision T says. Its rate follows decision Q: a rate that differs from the one the student has on the
  registration's sent day is written valid from that day, and the student's older rate stays before it (Q10, Q11).
- _Tests that change:_ none.
- _Tests:_ REG-7, REG-8.
- _Acceptance criteria:_
  - [ ] A reused student gets no second party; its lessons and rates stay; only missing contact infos are added.
  - [ ] A new rate is valid from the sent day and the older rate prices the days before it; a lesson of the reused
        student charged before the take-over keeps its charge's frozen amount (billing decision F).
  - [ ] A `student_party_id` outside the allowed set is `422 registration_party_invalid`.

**RG-19 - The contract confirmation.** _Needs RG-3._
- _Technique:_ `record_confirmation` in `registrations.py` (decision DD); `POST /{registration_id}/confirmation` with
  `RegistrationConfirmationRequest` (`channel`, optional `sent_at`) in `schemas.py`; `confirmation` on the read and
  `confirmation_sent_at` on the list item; `RegistrationConfirmationInvalidError` in `errors.py`; the route's `ROUTES`
  row. The columns come with RG-1; its tests seed a `taken_over` row, so it does not wait for RG-6.
- _Tests that change:_ none.
- _Tests:_ REG-1, REG-6, REG-13.
- _Acceptance criteria:_
  - [ ] In `taken_over` it stores `sent_at` (default the request's time), the channel and the principal's `subject`;
        in every other state it is `409 registration_state` and stores nothing.
  - [ ] A `sent_at` after the request's time or before `submitted_at` is `422 registration_confirmation_invalid`
        and stores nothing; one between `submitted_at` and `closed_at` is stored.
  - [ ] Recording again with `sent_at` replaces the three columns; without `sent_at` it keeps the stored
        `confirmation_sent_at`, so a second call with the same channel changes neither it nor `updated_at`; a record
        equal to the stored one leaves the columns and `updated_at` as they were.
  - [ ] Mutation probe: with the state check removed, a named test fails.
  - [ ] The read carries `confirmation` (`null` before a record); the token of the registration still answers
        `409 registration_closed`.

**RG-20 - Subject aliases in the CRM.** _CRM code. Needs no slice of this spec; waits for goal 3, since Q12's early
start covers only RG-1 to RG-4; lands before RG-5, which maps by alias._
- _Technique:_ [Subject aliases](#subject-aliases): `SubjectAlias` in `app/core/db/models/core/subject_alias.py` and
  `Subject.aliases`; one revision creating `core.subject_alias` with `uq_subject_alias_lower`; `SubjectDetail`,
  `MAX_SUBJECT_ALIASES` and `aliases` on `SubjectCreateRequest` and `SubjectUpdateRequest` in
  `app/api/v1/crm/schemas.py`; the three subject routes answering `SubjectDetail`; `create_subject`,
  `update_subject`, `list_subjects`, `get_subject` and `_unique_names` (formerly `_unique_title`) in
  `app/services/crm/subjects.py`; `core.subject_alias` in `docs/DATABASE_SCHEMA.md`; the "Uniqueness by constraint"
  and "Not in any feed" bullets of `docs/ARCHITECTURE.md`; CRM-5 in `docs/testing.md`; the two `_unique_title`
  mentions in `crm-api.md` (P0-1's and P0-5's deviations) become `_unique_names`; `just openapi`.
- _Tests that change:_ `tests/db/crm/test_crm_subjects_api.py` (the bodies of
  `test_create_subject_answers_201_with_the_stripped_title` and
  `test_update_subject_changes_the_title_and_may_recase_its_own` gain `aliases`;
  `test_a_title_conflict_leaves_the_surrounding_transaction_usable` gains the alias directions); the fake
  `create_subject` in `tests/api/test_error_envelope.py` (takes `aliases`). Unaffected: `NOT_AGGREGATE_WRITES` in
  `tests/db/crm/test_crm_write_services.py` (no new public coroutine), the subject rows of `ROUTES` in
  `tests/api/test_route_contract.py` (same scopes and error rows), `PARTY_GRAPH` and the role tests;
  `test_every_property_and_parameter_is_described` in `tests/api/test_openapi_contract.py` holds the new fields to a
  docstring each, and `aliases` on the create carries `examples` as the CRM's create models do.
- _Tests:_ CRM-5, MIG-1 to MIG-4.
- _Acceptance criteria:_
  - [ ] A create or update with `aliases` stores them and answers them sorted ignoring case; a `PATCH` without
        `aliases` keeps them; an empty list removes them; re-spelling an alias ("mathematik" to "Mathematik") in one
        `PATCH` passes.
  - [ ] `409 subject_already_exists`, nothing stored, for: a new alias equal, case ignored, to any subject's title
        (its own stored title included) or to another subject's alias; a new title equal to another subject's
        alias. Swapping a subject's title and its alias in one `PATCH` passes.
  - [ ] Two equal aliases ignoring case in one request, more than `MAX_SUBJECT_ALIASES`, or an alias equal to the
        title of the same request are a `422` of the request model.
  - [ ] Race: with two sessions, a create with the alias "Mathematik" holding its transaction open and a create
        titled "mathematik" in the other, the second waits and answers `subject_already_exists` once the first
        commits (and the other way round, title first).
  - [ ] Race: two `PATCH`es with different `aliases` on one subject in two sessions - the second waits and the
        subject ends with exactly its list; a subject deleted while a `PATCH` waits answers `404 subject_not_found`.
  - [ ] Deleting a subject deletes its aliases; `SubjectInUseError` still guards a subject a role references.
  - [ ] A party's detail shows the role's subjects as `id` and `title` only, at the same number of statements.
  - [ ] Mutation probes: with the check across titles and aliases removed, the direction tests fail; with the lock
        removed, the race test fails (the second create no longer waits and stores its title).

**RG-21 - Addresses in the CRM.** _CRM code (Q1). Needs no slice of this spec; waits for goal 3, as RG-20 does;
lands before RG-6, which writes the address, and RG-11, which reads it. Added 2026-12-13, round 3._
- _Technique:_ as amended in [`crm-api.md`](crm-api.md) (decision P): `Address` in `app/core/db/models/core/address.py`
  (`core.address`, keyed by `party_id`, `ON DELETE CASCADE`; _amended 2026-12-13, round 4 (Q9): was "...,
  `ck_address_country`"_), exported by `app.core.db.models`, and `Party.address` (one-to-one,
  `cascade="all, delete-orphan"`, `passive_deletes=True`); one revision;
  `selectinload(Party.address)` in `PARTY_GRAPH`; `put_address` and `remove_address` in `app/services/crm/addresses.py`
  (the party row locked first with `FOR NO KEY UPDATE`, as the roles service's `_load_person` does; an unchanged `PUT`
  no write; every write ending with `saved(...)`); `AddressRequest`, `AddressResponse` and `address` on `PersonDetail`
  and `CompanyDetail` in `app/api/v1/crm/schemas.py`; `PUT` and `DELETE /api/v1/crm/parties/{party_id}/address`
  (`crm:write`) in `app/api/v1/crm/addresses.py`, their rows in `ROUTES`; `AddressNotFoundError` in
  `app/services/crm/errors.py`; `core.address` in `docs/DATABASE_SCHEMA.md`; in the CRM section of
  `docs/ARCHITECTURE.md` the module list (`addresses.py`) and the catalog's size (16 classes, was 15); CRM-6, CRM-9
  and CRM-15 in `docs/testing.md` ([Test contract](#test-contract)); `just openapi`. The CRM imports nothing new:
  neither billing nor sevDesk.
- _Tests that change:_ `WRITES` in `tests/db/crm/test_crm_write_services.py` gains a scenario for `put_address` and
  `remove_address` (aggregate writes, so `NOT_AGGREGATE_WRITES` stays); the CRM's catalog inventory gains
  `address_not_found`; detail tests that compare whole bodies gain `address`.
- _Tests:_ CRM-3, CRM-6, CRM-9, CRM-11, CRM-14, CRM-15, CRM-16, MIG-1 to MIG-4.
- _Acceptance criteria:_
  - [ ] `PUT` creates or replaces the address and answers it; the same body again is no write (`updated_at` stays);
        a blank or oversize field is the validation `422`. _Amended 2026-12-13, round 4 (Q9): was "a country that is
        not two capital letters, or a blank or oversize field"._
  - [ ] The party detail shows `address` (`null` without one) at the same number of statements.
  - [ ] `DELETE` removes it; without one it is `404 address_not_found`; an unknown party is `404 party_not_found`;
        deleting the party deletes its address.
  - [ ] Two concurrent `PUT`s on a party without an address wait for each other and end with one row, never a
        `500`.

**RG-17 - Closing pass.**
- _Acceptance criteria:_
  - [ ] `docs/ARCHITECTURE.md`, `docs/DATABASE_SCHEMA.md` and `AGENTS.md` (schemas, test folders) describe the
        registration; every doc named in the standing criteria matches the code.
  - [ ] This spec's status is `Implemented`, with the date - once the pending slices are built or dropped.

#### Spike rows

Recorded by RG-SP1 through the recorder of billing's SF1-3b, under `tests/fixtures/sevdesk/<run id>/`; every object
carries the run id, every value is synthetic.

| Id | Recorded | Answers |
|---|---|---|
| RS1 | `POST /ContactAddress` for the run's contact (street, postal code, city, country Germany, the billing category if one is documented), then the contact's addresses | The body, the answer, the country's id and whether it is sevDesk's own list |
| RS2 | `POST /CommunicationWay` of type e-mail, `main`, then the contact's communication ways | The body and the answer |
| RS3 | The contact listing filtered by the run's name, with `countAll`; `GET /Category/{id}` of the customer category | The reconcile's read (decision U; the creation time `create` is recorded already); the doctor's category check |
| RS4 | A draft for the contact of RS1 with `takeDefaultAddress`, read back | Whether the new address is the one an invoice takes |
| RS5 | Contacts with each salutation field the description names, a draft each with `[%VOLLEANREDE%]` in the head text, rendered; the fixtures keep the request bodies' field set, the PDFs only their size | Which field greets "Sehr geehrte Frau ..." (Q6) - read by the maintainer from the rendered PDFs outside the repository |
| RS6 | An address for an unknown contact; an e-mail that sevDesk refuses | How a refused write reads: `failed` or `unknown` |

### Nice-to-have (P1)

- **RG-P1-2 - School year and school type on the student.** With goal 5, whose student page shows them (Q2).
  The take-over writes them onto the student from then on, and RG-14's clearing pass copies the kept
  `student.grade` and `student.school_type` answer items of every `taken_over` registration onto its student, where
  the student holds none, before it clears them. Acceptance: no kept value is cleared before it is on the student.
- **RG-P1-1 - The link and the reminder by e-mail** (Q5). A planned slice: the maintainer wants both mails from the
  knotum API; at launch the maintainer sends them by hand, to launch sooner. Technique: Microsoft Graph's `sendMail`
  from one mailbox under an Exchange "RBAC for Applications" role (`Application Mail.Send`) scoped to it (ADR 0010,
  point 9); the German text, approved by the maintainer word for word, in one module; each mail sent once and never
  repeated - a sent mail cannot be reconciled, so a lost answer stays `unknown`. Asked when the slice is planned: the
  new Exchange permission (`AGENTS.md`: ask first) and the family-visible text; until then decision I's reminder stays a
  log. _Amended 2026-12-13, round 3: was P2, "only if the maintainer asks for it (Q5); until then the maintainer sends
  both, and the knotum API sends no registration e-mail"; Q5 is amended._
- **RG-P1-3 - The sevDesk contact's address follows the CRM** (Q1). Billing code, owned by this spec as RG-10 is:
  billing keeps a linked contact's address in line with the payer's CRM address. Until it is built, the maintainer
  changes an address in sevDesk too after changing it in the CRM. The CRM imports neither billing nor sevDesk and
  does not know the contact (ADR 0007), so the trigger lives in billing: it compares the payer's
  `core.address.updated_at` with its last address write. Each write is ADR 0010's four steps on a row of
  `billing.sevdesk_contact_write`, never retried, and reconciled as the address step is
  ([The sevDesk contact](#the-sevdesk-contact)). It runs first in a person's request (ADR 0010, point 4); running it on
  its own as a job needs a new ADR, as billing's M17 did for scheduled reads - the maintainer's call when the slice is
  planned. The slice adds a spike row for updating a `ContactAddress`; its route, read field and index change are
  decided then. Acceptance: a changed CRM address reaches the linked contact; the CRM's boundary row is unchanged.
  _Added 2026-12-13, round 3._

### Future considerations (P2)

- A sevDesk contact for any payer, created from its CRM address (RG-21). _Amended 2026-12-13, round 3: was "An
  address model in the CRM, and with it a sevDesk contact for any payer (Q1)"; the address model is RG-21. RG-P1-1
  moved from here to P1._
- Joining a registration to its first-meeting appointment in the lesson calendar.
- Erasing a person's registrations with the person (the CRM's erasure spec).
- A guardian's declaration as a stored statement - the declarations of age and of being a guardian, kept like the
  consents, recorded from the answer items of `registration.declared_adult` and `registration.declared_guardian`
  (A-R13, A-R15). Until then RG-14's clearing (Q4) keeps those items.

## Test contract

The rows go into `docs/testing.md` with RG-1, before its first test; `$` marks a row whose tests get a mutation probe.

| Id | Contract | Layer | Slice |
|---|---|---|---|
| REG-1 $ | Every admin route needs `registration:read` or `registration:write`; the form's routes admit only an application principal with `registration:submit`, refused to a person's token whatever it carries; `submit` is grantable in `application` mode only and in no role. | Unit (API), unit | RG-1, RG-2, RG-4, RG-19 |
| REG-2 $ | A token is `rg_` and 32 random bytes, answered once, stored only as its digest; one token lives per registration: the first submit with a link rotates it, a new link replaces whatever lives, and the replaced one is unknown at once. | DB | RG-2, RG-4 |
| REG-3 $ | A token that is unknown, replaced or expired answers one `404`; a closed registration's `409`, also after expiry; otherwise the prefill and the current consents' versions; never party ids; every `200` is `no-store`. From RG-4b (Q7), only a rotated token in `submitted` gets the answers' keys and values; from RG-4c (Q8), a replaced link of a `submitted` registration answers `409 registration_submitted` with no data. | DB | RG-4, RG-4b, RG-4c |
| REG-4 $ | The envelope's bounds and each target's kind are refused as a `422` that stores nothing and repeats no value; a valid one is stored in full; an identical resubmit writes nothing; a different one replaces the answers; a consents-only submit keeps them and is `409 registration_state` in `sent`; past `MAX_SUBMITS` changed submits it is `409`, and a new link resets the count. | Unit, DB | RG-2, RG-4 |
| REG-5 $ | Consents are append-only per pair of kind and document: a changed pair is added with the server's time, an unchanged or omitted one adds nothing, no row is ever updated; no IP address or user agent is stored. | DB | RG-4 |
| REG-6 $ | Only the transitions of "States"; every other action is `409 registration_state`; concurrent actions on one registration wait for each other - never two take-overs. | DB | RG-2, RG-3, RG-6, RG-19 |
| REG-7 $ | A take-over writes exactly its plan - student with role and subjects, contact, `parent_of`, `pays_for`, contact infos, the invoice e-mail labelled `invoices` and the address on a payer from the registration only, a rate only where it differs from the student's rate on the sent day, valid from the Berlin day of `sent_at`, the manual mark - in one committed transaction before any sevDesk step; a blocker, a failing part or a later submit writes nothing; after its commit it answers `200` whatever sevDesk does; `create` for a payer the request names is refused. | DB | RG-6, RG-7, RG-11 |
| REG-8 $ | A reused party gets only the contact infos it lacks; no party is created for a match the maintainer chose; nothing is matched by name. | DB | RG-5, RG-6 |
| REG-9 | The list, the summary and the checks agree: counts equal the filtered list, `waiting_days` counts Berlin days, titles map ignoring case, by a subject's title, else its alias, matches are exact normalised values. | DB | RG-2, RG-5 |
| REG-10 $ | No answer, prefill value, name, address, contact value, token or digest appears in a log line, an error, a `repr` or an audit. | Unit, DB | RG-2, RG-4, RG-6 |
| REG-11 $ | The registration imports only the core, the CRM, billing and itself; the CRM and billing import nothing of it. | Unit | RG-1 |
| REG-12 $ | Retention (Q4) deletes or clears exactly what is due, `submitted` registrations included, and keeps the answer items Q4 keeps, in a bounded batch that skips locked rows. | DB, workers | RG-14 |
| REG-13 $ | The contract confirmation is recorded on a `taken_over` registration only, with a time neither after the request nor before `submitted_at`; recording again corrects it, a record without a time keeps the stored one, an equal record writes nothing; clearing the answers keeps it. | DB | RG-19, RG-14 |
| BIL-38 $ | A sevDesk contact is created as three writes of ADR 0010's four steps: a pending row committed before each, each sent once, `failed` only with proof (a refusal before sending included), `unknown` resolved only by a reconcile that finds exactly one object; linked only with the contact step's success; a second creation for a party already linked or with an open step is refused before any write; `dry_run` stores nothing. | Integrations, DB | RG-9, RG-10, RG-11 |
| BIL-39 $ | The overview's figures equal the lessons they count, by Berlin day and ISO week; the buckets add up to them; revenue equals the amounts of BIL-29 for lessons with `billable` true, and a held lesson with `billable` false adds no revenue. | DB | RG-15 |
| BIL-40 | The overview per student lists every student and every party with a lesson in the period, in its order, at a fixed number of statements per page. | DB | RG-16 |

- **BIL-20 changes with RG-9:** the sevDesk client's writes are `saveInvoice`, the send call of SF6-8 and the three
  contact creates; nothing cancels, reminds, books or deletes.
- **CRM-9 and CRM-10 change with RG-1** (unless `calendar-week.md`'s CW-5 landed first): "while a link outside the
  `core` and `auth` schemas holds it" and "Every column outside the `core` and `auth` schemas that references a party
  has its delete guard."
- **CRM-5 changes with RG-20:** "subject titles are unique ignoring case" becomes "subject titles and aliases are
  one name space, unique ignoring case - no name is another subject's title or alias, nor an alias its own
  subject's title, also under concurrent writes"; the rest of the row stays.
- **CRM-6, CRM-9 and CRM-15 change with RG-21**, no new row: CRM-6 "A role or address PUT creates or replaces and is
  idempotent; ...; removing a missing role is `role_not_found`, a missing address `address_not_found`"; CRM-9 "its
  roles, contacts, address and relations go with it"; CRM-15 "Concurrent writes on one person, one party's address or
  one relation pair wait for each other". CRM-3, CRM-11, CRM-14 and CRM-16 cover the address as they stand. _Added
  2026-12-13, round 3._
- **OPS-4** covers the registration's import boundary through REG-11.

Route and boundary tests follow the test-budget stack: a row per new route in `ROUTES` of
`tests/api/test_route_contract.py` (scope, error rows, no boilerplate), a `pytest.param` row per new boundary in
`test_each_layer_imports_nothing_of_app_but_what_its_boundary_allows` of `tests/test_architecture.py`, and the API
package in the parametrize list of
`test_the_endpoints_neither_catch_errors_nor_raise_http_exceptions_and_type_every_parameter_by_an_alias`; no
per-domain architecture, auth or error-contract file is created. Until that stack lands, the same rows go into the
per-domain files it replaces.

## Decided (formerly open questions)

Answered by the maintainer in the session on 2026-12-13: Q3, Q4, Q6 to Q9, Q13 and Q14 confirming the answers knotum
Site reported from its session of 2026-12-12; Q2, Q5, Q12 and Q15 in a second round the same day; Q1, Q10 and Q11 in
a third round the same day, which also amended Q5 and, as a consequence of Q1, Q9; Q9 again in a fourth round the
same day. Each keeps the id it had as an open question.

- **Q1 - The billing address** (data protection). Decided 2026-12-13, against the proposal: addresses go into the
  CRM. The maintainer will have and manage addresses in the portal later as well, and the target picture is the
  portal as the source of truth that syncs into every other system. RG-21 gives a party one postal address
  (`core.address`: `street` - street and house number in one line, as the sevDesk contact takes it - `postal_code`,
  `city`; _amended 2026-12-13, round 4 (Q9): was "`city`, `country` as ISO 3166-1 alpha-2"_), read in the party
  detail and written through the CRM's routes ([`crm-api.md`](crm-api.md), amended 2026-12-13). The take-over (RG-6)
  writes the answers' `payer.address.*` onto the payer's CRM address, on a payer from the registration only (decision
  T); RG-11 creates the sevDesk contact's address from it; Q4's clearing clears the address items 90 days after the
  take-over like every other item the take-over copied. When an address changes later, the knotum API updates the linked
  sevDesk contact: RG-P1-3, billing code triggered outside the CRM; until it is built the maintainer changes the address
  in sevDesk too. A new category of stored personal data, decided by the maintainer; it lives as long as the party
  ([Data protection](#data-protection)). _The proposal was: the address goes from the answers to the sevDesk contact
  only, the CRM gets no address model; not chosen._ Reason: the maintainer's answer - addresses belong where the portal
  will manage them, and one place keeps them for every system.
- **Q2 - School year and school type** (data protection, CRM). Approved 2026-12-13, as proposed: in the answers for
  goal 4; for goal 5 a nullable `grade` with the school year it holds for, and a `school_type`, on the student role,
  so the grade advances with the school year instead of going stale (RG-P1-2). Until RG-P1-2 has copied them onto the
  student, Q4's clearing keeps their answer items (decided there, A-R13). Reason: D1 reads them from the answers; C1
  needs them on the student, and that is goal 5's step.
- **Q3 - Which consents a submit must carry** (legal texts). Approved 2026-12-13, as proposed: `accepted` `agb`,
  `acknowledged` `datenschutz` and `acknowledged` `widerruf` are required, `requested_early_start` is optional; the
  knotum API only checks that each required pair is current after the submit (decision L keeps a pair a submit leaves
  out; RG-13). The wording is knotum Site's (its Q3) and the maintainer's. **Taking back an early start** (added
  2026-12-10): a pair left out stays current (decision L), so unticking the box in a resubmit takes a requested early
  start nothing back. As knotum Site's Q3 has it, once the lookup reports a current `requested_early_start` the form
  shows the box ticked and fixed and sends it no more, and again unticked after a change of the withdrawal notice; a
  family that wants it back before the take-over writes to the maintainer, who declines the registration and creates a
  new one. The knotum API stays as decision L. The alternative, a consent kind `revoked_early_start`, is not chosen.
  Reason: the AGB make the contract; the roadmap asks for all three texts; the early start is the family's choice and
  lets the maintainer begin within the withdrawal period; the withdrawal right's wording is a legal text, and a box the
  family can untick would suggest a withdrawal that the stored evidence would not show.
- **Q4 - Retention** (data protection). Approved 2026-12-13, as proposed: a `declined` or `discarded` registration is
  deleted 90 days after `closed_at`; a `sent` one 90 days after its link expired; a `submitted` one that nobody takes
  over or declines 90 days after its last submit (`submitted_at`; A-R13); a `taken_over` one has its answers and
  prefill cleared 90 days after the take-over and keeps dates (the contract confirmation's included, decision DD),
  party ids, form id and version and its consents as long as the student exists. The clearing keeps the answer items
  of `student.grade` and `student.school_type` until RG-P1-2 has copied them onto the student role of the
  registration's `student_party_id` (the grade with the school year it was submitted in, where the student holds
  none; Q2), and clears them in its first pass after that copy (A-R13). The declarations of age and of being a
  guardian (knotum Site's fields `adult` and `guardian`, the targets `registration.declared_adult` and
  `registration.declared_guardian` from RG-1) become the P2 "guardian's declaration as a stored statement", kept like
  the consents, and the clearing keeps their answer items, unconditionally, until the P2 statement is recorded from
  them (A-R15; the maintainer's yes to knotum Site's Q2). The targets come with RG-1, before RG-4 goes live, so every
  family's registration carries them. RG-14 builds the passes. Reason: keep what the next step needs, and no longer
  (billing PD13); a `submitted` registration nobody acts on would otherwise hold a minor's data without an end; grade
  and school type have no other home yet, so clearing them before the copy would lose them for good; the consents are
  the contract's evidence, and the declarations show who contracted. knotum Site's Q12 follows this, A-R13's
  additions included.
- **Q5 - Sending e-mail through Microsoft 365** (a new permission, families see the text). Answered 2026-12-13, amended
  the same day in round 3: both mails, the personal link and the reminder for a family that has not filled in the form,
  are wanted from the knotum API eventually; at launch the maintainer sends them by hand, to save coding effort and
  launch the portal sooner, and the feature stays on the list. RG-P1-1 is a planned P1 slice, through Graph's `sendMail`
  from one mailbox under an Exchange "RBAC for Applications" role scoped to it (ADR 0010, point 9), the German text
  approved word for word, each mail sent once and never repeated; the new Exchange permission and the family-visible
  text are asked when RG-P1-1 is planned. Until then the knotum API sends no registration e-mail and needs no Exchange
  permission for it, and decision I's reminder is a log. sevDesk sends invoices itself, which is billing's matter.
  _Amended 2026-12-13: the proposal was Graph's `sendMail` later, outside goal 4's P0, from one mailbox under an
  Exchange role scoped to it; not chosen._ _Amended 2026-12-13, round 3: was "Answered 2026-12-13: no. The knotum API
  sends no registration e-mail ... RG-P1-1 moves to P2, only if the maintainer asks for it." with the reason "sevDesk
  sends its mail itself, and the maintainer sees no need for the knotum API to send any"; the maintainer clarified that
  these two mails are wanted after all, sent by hand only at first; the first note's proposal is RG-P1-1's technique
  now, for after launch._ Reason: the maintainer's answer - the mails are
  wanted, and sending them by hand at first lets the portal launch sooner.
- **Q6 - The salutation on the sevDesk contact** (families see it). Approved 2026-12-13, as proposed: knotum Site's
  form asks an optional salutation of the payer (`payer.salutation`: `female`, `male`, `none`), sent only to sevDesk
  in the field RS5 identifies (RG-12; RS5 stays a spike row). Reason: every invoice greets with `[%VOLLEANREDE%]`;
  without a salutation it reads "Sehr geehrte Damen und Herren".
- **Q7 - Answers back to the family's browser** (data protection). Approved 2026-12-13, as proposed, on knotum Site's
  link rules (its `registration-form.md` Q5: the rotated token in the family's browser, the link valid 30 days):
  decision H as drafted - a rotated token in `submitted` gets the stored answers' keys and values, never labels or
  party ids; a link token never does, and nothing does after the take-over (RG-4b). Reason: the form can then show
  what the family sent for a change instead of asking everything again; the rotated token lives only in the family's
  browser (knotum Site's session cookie), while the link travels in a message that may be forwarded. A changed legal
  text alone still needs only a consents-only submit (decision M).
- **Q8 - A first submit whose answer is lost** (families see it). Approved 2026-12-13, as proposed, on the same link
  rules as Q7: keep the replaced link's digest (`replaced_link_digest`) while the registration is `submitted`, and
  answer that link with `409 registration_submitted` carrying no data, so the form can say "received; ask for a new
  link to change it" (RG-4c). Reason: the first submit commits and rotates the token; if its `200` never reaches
  knotum Site, the family's retry with the link would get the same `404` as an unknown link and could not tell
  whether its registration arrived. The `409` tells a link holder only that a registration was sent, nothing of its
  content.
- **Q9 - Addresses outside Germany** (families see it). Approved 2026-12-13, as proposed: knotum Site's form takes an
  optional `payer.address.country` (ISO 3166-1 alpha-2, default `DE`) as a new target; the sevDesk `create` stays
  German-only until RS1 shows sevDesk's country list, and the maintainer links a contact made by hand for any other.
  Until then the knotum API checks only for a five-digit postal code, which a foreign address can have too, so knotum
  Site's admin offers `create` only when the form's country answer (kept without a target) is Germany (decision T); the
  submit accepts any postal code (decision BB). The target joins the vocabulary once RS1 has shown sevDesk's country
  list, in a slice this spec adds then (decision K). Reason: lessons are online, so a family in Austria or Switzerland
  can register; nothing in the roadmap limits the form to Germany. _Amended 2026-12-13, round 3, as this spec's
  consequence of Q1, not part of the maintainer's answer (reversible): the CRM's address stores the country, so
  `payer.address.country` joins RG-1's vocabulary now (kind _country_, with `other` for knotum Site's "anderes Land",
  which writes no CRM address) instead of after RS1, and the knotum API itself refuses `create` for a country answer
  other than `DE` (`billing_address_incomplete`, decision T) instead of relying on knotum Site's admin; `create` stays
  German-only until RS1, and the default `DE` holds for a registration without a country answer. Was "the target
  joins the vocabulary once RS1 has shown sevDesk's country list" and "knotum Site's admin offers `create` only when
  the form's country answer (kept without a target) is Germany"._ _Amended 2026-12-13, round 4: offered to drop the
  country, the maintainer answered "always DE". Every address is German: knotum Site's form asks no country, RG-1's
  vocabulary has no `payer.address.country`, no country kind and no `other`, and the CRM's address stores no country
  (RG-21, `crm-api.md` decision P). The sevDesk contact's address always carries the country Germany (RS1), and
  `create` checks street, city and a five-digit postal code only (decision T); the submit still refuses no postal
  code (decision BB). A family abroad is outside the form: the maintainer handles such a case by hand outside the
  knotum API. The text above is history._
- **Q10 - The rate's first day** (money logic outside billing.md). Decided 2026-12-13: the rate the take-over writes
  is valid from the Berlin day of the registration's `sent_at` - the day the maintainer sent the link (decision Q);
  the take-over request has no field for it, and the proposed `rate_valid_from` is dropped. Every lesson after the
  link went out is priced at the agreed rate; a lesson before it - rare, since the first meeting is free and no
  lesson - keeps the default rate. On a student taken over by `student_party_id` (Q11, RG-18) the new rate applies
  from that registration's sent day, and the student's older rate before it. Effect on money already billed: none. A
  rate re-prices only lessons without an active charge (`resolve_rate`, billing decision AL's reads); billing
  decision F freezes the rate on each charge when it is made - an invoice position at the preview, a prepaid debit at
  the tick - and a later rate change touches no existing charge. A new student's party is created in the same
  transaction as its rate, so none of its lessons is charged before; a reused student's lesson charged or invoiced
  between the sent day and the take-over keeps its frozen amount. _The proposal was the take-over's Berlin day plus
  an optional `rate_valid_from`; not chosen._ Reason: the maintainer's answer - "when I take over a price with
  someone, that price was agreed before as well"; a date field is more than the case needs. The answer names no day;
  this spec takes `sent_at`, the earliest day the registration records, since the price was agreed before the link
  went out (reversible).
- **Q11 - Taking over onto an existing student** (CRM data). Approved 2026-12-13, as proposed: an optional
  `student_party_id` in the take-over request, limited to parties in `contact_matches` or holding the student role;
  without it a new person is created (RG-18, decision R). Reason: decision R reuses only the contact, so a returning
  former student, or an adult contact who registers for themself, would become a second party with split lessons and
  rates, and the CRM cannot merge parties ([`crm-api.md`](crm-api.md), non-goals).
- **Q12 - Starting RG-1 to RG-4 before goals 1 to 3** (the roadmap's order). Approved 2026-12-13, as proposed: yes, only
  RG-1 to RG-4, as a stack that waits for review, because knotum Site's form (its R2, R3) needs the lookup and the
  submit; every other slice waits for goal 3 ([Timeline](#timeline--phasing)). Reason: the roadmap says "Then the work
  runs goal by goal, each goal as a stack of draft PRs for review" (Next steps 5); starting goal 4's API early departs
  from the maintainer's order.
- **Q13 - The privacy policy for the registration form** (legal texts, data protection). Answered 2026-12-13: knotum
  Site drafts the privacy-policy change as its own PR before its phase R4, on the maintainer's request and in knotum
  Site - its Q7's section on the form, the knotum API as the place the answers go, the address and the school year.
  RG-4 goes live only after that change. Reason: a legal text changes only on an explicit request (`AGENTS.md`), and
  the form collects a minor's data.
- **Q14 - Limits a family meets** (families see it). Approved 2026-12-13, as proposed: a link works 30 days after it
  was issued (`REGISTRATION__TOKEN_EXPIRE_DAYS`), and a registration takes 20 changed submits before
  `409 registration_submit_limit` (`MAX_SUBMITS`); the maintainer's new link resets both. Reason: knotum Site's A-R7
  and A-R1 ask for an expiry and a cap; knotum Site shows the refusal, but the limits are the knotum API's, and a
  family that meets one cannot register without the maintainer.
- **Q15 - What the contract confirmation's record proves** (legal texts). Approved 2026-12-13, as proposed: the
  record holds when, over which channel and by whom it was recorded (decision DD). If the confirmation carries the
  stored AGB and withdrawal-notice versions and the early-start choice, as knotum Site's Q4 proposes, those are the
  consents current at the take-over, which a closed registration can no longer change; so the knotum API stores no
  copy, no content and no attachment, and nothing - no lesson, no invoice - waits for it. What it holds, its timing
  and its form (§ 312f BGB, a durable medium) are knotum Site's Q4. Reason: a legal duty's evidence is the
  maintainer's call; the sent message is the proof, and storing it would keep a family's data twice.

## Open questions

Each is open until the maintainer answers in the session; the answer moves to
[Decided](#decided-formerly-open-questions).

None since the third round of 2026-12-13.

## Timeline / phasing

No slice waits for a merge: dependent PRs form a stack (`AGENTS.md`). Goal 4 follows goals 1 to 3 in the roadmap
("goal by goal", Next steps 5). RG-1 to RG-4 may start before goals 1 to 3, as a stack that waits for review
(Q12); every other slice waits for goal 3 too, besides what its row names.

| Wave | Slices | Waits for |
|---|---|---|
| 1 | RG-1, RG-2, RG-3, RG-4 | no goal (Q12: they may start before goals 1 to 3); RG-4 going live knotum Site's privacy-policy change (Q13) |
| 1b | RG-8, then RG-SP1 | the maintainer's go; shares SP-SD2's trial if RG-8 is in before it |
| 1c | RG-4b, RG-4c, RG-13 | RG-4, and goal 3, which Q12's early start does not cover |
| 2 | RG-20, RG-21, RG-5, RG-6, RG-19 | RG-20 and RG-21 goal 3, which Q12's early start does not cover (RG-20 lands before RG-5, RG-21 before RG-6); RG-5 billing SF2-4 and RG-20; RG-6 also RG-21; RG-19 RG-3 |
| 2b | RG-15, RG-16 | billing SF2-4, SF2-5, SF5-5 |
| 2c | RG-14, RG-18 | RG-6 |
| 3 | RG-9, RG-10, RG-11 | RG-SP1; RG-10 also SF-PAY on `main` |
| 3b | RG-7 | billing SFP-1a |
| 3c | RG-12 | RG-11 and RS5 |
| Last | RG-17 | - |

_Amended 2026-12-13, round 3: RG-21 joins wave 2; RG-6 no longer waits for Q10, nor RG-11 for Q1; RG-18 left the
"Pending" row (Q11) for wave 2c. The P1 slices (RG-P1-1 to RG-P1-3) are in no wave._

Shared files: `app/core/auth/scopes.py` and `roles.py` (RG-1); `EXTERNAL_LINKS` and the delete-guard registry of
`tests/db/crm/test_crm_party_delete_api.py` (RG-1, RG-10); `ROUTES` in `tests/api/test_route_contract.py` and the
boundary table of `tests/test_architecture.py`; `app/core/config.py` (RG-1); `app/integrations/sevdesk/config.py`
(RG-9); `scripts/sevdesk_spike.py` (RG-8 beside billing's SF1-5); `app/services/crm/subjects.py` (RG-20, RG-5);
`app/api/v1/crm/schemas.py` (RG-20, RG-21); `PARTY_GRAPH` in `app/services/crm/parties.py` (RG-21);
`docs/testing.md`; `openapi.json` is regenerated, never merged by hand. Shared with
[`calendar-week.md`](calendar-week.md) and [`calendar-series.md`](calendar-series.md), which add the `scheduling`
schema, tag and scopes: `_APPLICATION_SCHEMAS` (and, before the test-budget stack,
`test_the_models_define_the_six_schemas`), `OPENAPI_TAGS`, `OPERATION_ID_PATTERN` (and, before the test-budget stack,
the path areas of `test_the_bot_api_is_gone`), `app/core/auth/scopes.py` and `roles.py`, the boundary table of
`tests/test_architecture.py`, and the CRM-9 and CRM-10 rows. Whoever merges second rebases onto the other. Each revision
takes the next free number in merge order.

## Rules for implementing agents

- [`AGENTS.md`](../../AGENTS.md) applies in full, and for RG-5, RG-6, RG-7, RG-8, RG-SP1, RG-9 to RG-12, RG-15,
  RG-16, RG-18 and RG-P1-3 also billing.md's money rules, "Never" list and "Stop and report". Those slices touch
  billing data, billing code or the sevDesk tooling and run only in Claude Code. RG-20 and RG-21 are CRM code: the
  rules for implementing agents of [`crm-api.md`](crm-api.md) hold for them too.
- Never call sevDesk or Microsoft Graph; tests use `httpx.MockTransport` and recorded fixtures. RG-SP1 is the
  maintainer's go, the trial only.
- Never put a real name, address, e-mail, phone number or Discord name anywhere; a fixture, an output or a file with
  real personal data means stop and report.
- Never write family-visible German text: labels, options and consent wording are knotum Site's; until RG-P1-1 the
  knotum API sends no registration e-mail, and RG-P1-1's text is the maintainer's, approved word for word (Q5).
- A requirement that seems to need another error class, scope, target, table, route or setting: stop and report. A
  new target is a change of this spec first.
- A slice that needs an open question: stop and report.
- Review level: `deep` for every slice - minors' data, consents, money and, for RG-20 and RG-21, a migration - but
  RG-17, which is `evidence`.
