# ADR 0014 - The link from a subject to its sevDesk part is data, kept per account

Status: Accepted, 2026-12. Amends [0010](0010-outbound-integrations.md) (point 11), for the parts of the subjects only,
and records how listing the parts reads within its point 1. Records [`billing.md`](../specs/billing.md)'s amended PD4,
which the maintainer chose on 2026-12-30; slice SF5-7.

## Context

An invoice position names a sevDesk part, chosen by the lesson's subject. [ADR 0010](0010-outbound-integrations.md),
point 11, makes account-specific ids configuration, so `SEVDESK__PART_IDS` maps each subject label to a part.

- A new subject needs a changed deployment setting and a restart before a lesson with it can be billed.
- The CRM holds the subjects ([ADR 0007](0007-crm-system-of-record.md)), the setting a second list of them. Nothing
  compares the two, and an empty setting leaves the admin portal without a subject to choose.
- The other ids of point 11 - contact person, hour unit, the expected account - change with the account, not with the
  work. The subjects change with the work.

A part id means something in one sevDesk account only. In the setting, it changed together with the token and the
expected account; a row in the database outlives such a change.

## Decision

1. **The link from a CRM subject to a sevDesk part is a row of billing** (`billing.subject_part`), managed through the
   billing API by a person with `billing:write`. `SEVDESK__PART_IDS` is no longer read. This amends ADR 0010 point 11
   for these links only: credentials, the expected account, the contact person and the hour unit stay configuration.
2. **Every row names its sevDesk account.** A read takes only the links of the account the configuration expects
   (`SEVDESK__EXPECTED_ACCOUNT_ID`), and the identity check confirms that account before any other call (ADR 0010,
   point 7). Another account's links are never used, and pointing the knotum API at another account starts with none.
3. **A link is stored only after sevDesk listed the part** in the confirmed account, in the same request. No link is
   guessed from a name.
4. **The CRM knows nothing of it.** Billing's table references `core.subject`; no CRM code reads or writes a link
   (ADR 0007). Deleting a subject deletes its links, and its lessons can then not be billed.
5. **Listing the parts is within ADR 0010 point 1.** `GET /billing/sevdesk-parts` answers the id and the name of the
   account's parts, for the choice of a link: the service builds the one read, the caller passes nothing on to
   sevDesk, and the answer is not stored - as [ADR 0013](0013-scheduled-sevdesk-reads.md), point 5, decided for the PDF.

Deliberately _not_:

- **No fallback to the setting.** Two sources could name two parts for one subject, and nobody would see which one
  billed.
- **No migration that reads the setting.** A migration has no confirmed account; the maintainer's own command does the
  step ([`billing.md`](../specs/billing.md#subjects-and-their-parts)).
- **No part created, renamed or changed in sevDesk.**

## Consequences

- A subject is billable as soon as it is linked, without a restart.
- Between the release and the maintainer's step no subject has a link: every invoice preview is blocked by
  `subject_without_part`. Nothing is billed to a wrong part, and nothing is billed at all.
- A link is a money decision anyone with `billing:write` can change. A create repeats the preview in its own
  transaction, so a link changed after the preview is `preview_outdated`.
- Issued invoices and charges keep the part's name they were sent with; no link change reaches them.
