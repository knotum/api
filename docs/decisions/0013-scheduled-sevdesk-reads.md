# ADR 0013 - The knotum API may read sevDesk on a schedule, as a job

Status: Accepted, 2026-12. Amends [0010](0010-outbound-integrations.md) (point 4), for scheduled reads of sevDesk only,
and records how the PDF route reads within point 1. Records [`billing.md`](../specs/billing.md)'s M17 and M24 (both
approved by the maintainer on 2026-12-13); first slice SF6-5.

## Context

Billing keeps a copy of each invoice's state in sevDesk - status, sums, what is paid and when it is due
([`billing.md`](../specs/billing.md), "Payment state", decision AG). The admin's screens show it without a click: an
overdue invoice should show as overdue without a person refreshing it first.

Two records frame such a read, and neither carries it:

- **[ADR 0010](0010-outbound-integrations.md), point 4:** "No job queue, no outbox, no background sync. A call happens
  in the request, or the command-line run, of the person who wants its result."
- **[ADR 0011](0011-integration-jobs-and-graph-notifications.md)** amends point 4: the knotum API may do its own
  integration work in the background, as jobs. It was written for Microsoft Graph, and its one sentence on sevDesk -
  "sevDesk stays as ADR 0010 decided" - closes its bullet on retrying writes. Whether its grant reaches a read of
  sevDesk is not said.

sevDesk updates payment states mostly once a day: on 2026-12-13 it showed its last bank sync at about 08:30 and
PayPal's at about 22:15. A read more often than daily would mostly read nothing new.

A second question belongs to the same arc. `GET /invoices/{invoice_id}/pdf` (SF6-7) answers sevDesk's PDF of an
invoice, and ADR 0010 point 1 rules out "a route that passes a request through" to a third-party system.

## Decision

1. **The knotum API may read sevDesk on a schedule, as a job** (ADR 0011, point 1). The first is
   `billing.refresh_invoices`: it does what `POST /invoices/{invoice_id}/refresh` does - reads an invoice and stores
   what sevDesk reports - for the invoices that can still change, once a day. This amends ADR 0010 point 4 for
   **reads of sevDesk only**.
2. **Every sevDesk write stays as ADR 0010 decided** (points 2 and 3): in the request of the person who wants it,
   never retried, never in a job. A scheduled job never reconciles, discards, marks cancelled or voids a charge: those
   change money and stay a person's action (billing's PD7). It writes sevDesk's answer into billing's own rows, as the
   route does; once billing posts a top-up's credit at issue, the job's refresh does so as any refresh does (M23).
3. **The daily time is the due time of a successor the handler stores.** The queue keeps no schedule (ADR 0011,
   point 1; "No cron and no scheduler"): a run stores its own successor, due at once while invoices it was due to read
   are left, else at the next `REFRESH_AT` - 09:00 Berlin wall time, a constant in `app/services/billing/jobs.py`. The
   worker's start stores one due at the next `REFRESH_AT` under the same key: a pending one due earlier keeps its
   time, one due later and not attempted yet is pulled forward to it (`enqueue` in `app/services/jobs/queue.py`), so a
   chain an outage ended starts again and a restart runs no read early.
4. **A scheduled read passes the same guards as any call** (ADR 0010, points 6, 7 and 11): the guarded transport,
   the identity check before the first read, `SEVDESK__*` configuration. Without a token, or in `SEVDESK__MODE=fake`,
   nothing is scheduled.
5. **The PDF route is within point 1** (decision AM, M24). `GET /invoices/{invoice_id}/pdf` takes billing's own
   invoice id, not a sevDesk request: the service builds the one read from the stored `sevdesk_invoice_id`, the caller
   passes nothing on to sevDesk, and the answer is never stored. If the read turns out to need a write (`render`,
   billing's Q24), the route is decided again.

Deliberately _not_:

- **No scheduled write to sevDesk,** and no job that retries one.
- **No read on a timer of its own** - a cron entry, a scheduler or a recurring queue row: the successor is the schedule.
- **No other third-party system** by this record: a scheduled read of another system gets its own decision.

## Consequences

- The screens show sevDesk's state at most about a day old without a click - longer after a failed run, which
  `GET /sync-status` shows and the alert reports once per outage. `POST /invoices/{invoice_id}/refresh` stays the way
  to a same-day state.
- The jobs worker now holds the sevDesk token as well as the Graph certificate, so it reads sevDesk whenever a token
  is configured: an agent never runs it against a database with real tokens (`AGENTS.md`).
- A failure of one invoice's read is counted and never stops the others; only a failed identity check, or a run in
  which every read failed, fails the run.
- Tuning the time or the batch is a code change, not configuration.

Implementation: [`billing.md`](../specs/billing.md), SF6-5 (the refresh job) and SF6-7 (the PDF route).
