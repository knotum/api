# ADR 0012 - Writes to the lesson calendar of `GRAPH__MAILBOX` use ADR 0011's group grant

Status: Proposed, 2026-12. Amends [0010](0010-outbound-integrations.md) (point 9), for writes to the lesson mailbox
only. Records [`billing.md`](../specs/billing.md)'s M27 (approved by the maintainer on 2026-12-13).

## Context

Billing writes to the lesson calendar of `GRAPH__MAILBOX` - the calendar named `GRAPH__CALENDAR_NAME` its import
reads: it adds the category `Abgesagt` to the appointment of a lesson whose late cancellation or no-show the maintainer
records ([`billing.md`](../specs/billing.md), decision AD, SF2-7). [`calendar-week.md`](../specs/calendar-week.md)'s
offers and [`calendar-series.md`](../specs/calendar-series.md)'s series will create, change and delete events in the
same calendar.

Two records name the grant such a write runs under, and they do not agree:

- **[ADR 0010](0010-outbound-integrations.md), point 9:** every feature adds its own Exchange "RBAC for Applications"
  role assignment, restricted by its own management scope; the first is `Application Calendars.Read` on the one lesson
  mailbox.
- **[ADR 0011](0011-integration-jobs-and-graph-notifications.md), point 5:** the app holds
  `Application Calendars.ReadWrite` on the direct members of one mail-enabled security group - written for the category
  of an event in a lesson mailbox.

A role assignment of its own would give the write nothing the group's does not: Exchange has no role for an event's
categories alone, or for creating events alone. It would be the same role, `Application Calendars.ReadWrite`, on a
second scope holding a mailbox the group can hold.

## Decision

1. **A write to the lesson calendar of `GRAPH__MAILBOX` runs under ADR 0011 point 5's grant.** `GRAPH__MAILBOX` is a
   direct member of that group, and `Application Calendars.ReadWrite` on the group scope covers it. No new role
   assignment, no new management scope, and still no Entra application permission.
2. **This amends ADR 0010 point 9 for writes to a lesson mailbox only.** A feature that writes to a lesson mailbox's
   calendar reuses the group's grant. A feature that needs another role, another resource or another mailbox still
   adds its own assignment with its own scope.
3. **The code narrows what the role cannot.** Billing's lesson-calendar client reaches an event only on the
   calendar-scoped path of the calendar it confirmed (`CALENDAR_EVENT_TEMPLATE`, `_require_lesson_calendar` in
   `app/integrations/graph/client.py`), and billing calls only its categories read and write. A later slice that
   writes there brings its methods under the same guard, in its own spec.
4. **The writes keep ADR 0011 point 4.** Each reads first and finds its own effect; `GRAPH__MODE` defaults to
   `dry_run`. Whether the grant reaches that calendar, and what a category write on an occurrence of a series does
   there, is answered by the maintainer's probe before `live` (`billing.md`, Q29 and Q30, SP-CAL2).

Deliberately _not_:

- **No Entra application permission,** as ADR 0010 point 9 and ADR 0011 point 5 hold: Entra and Exchange grants are a
  union, so one Entra grant would lift every scope.
- **No second scope for one mailbox.** The same role on a second scope would only be a second place to keep in step.

## Consequences

- The app may change any event of any calendar in `GRAPH__MAILBOX`, as in every mailbox of the group: the role cannot
  be narrowed to one calendar or to categories. Only the client's guard and the specs keep the writes to the lesson
  calendar's events, so a bug or a leaked certificate reaches more than one feature needs.
- `Application MailboxSettings.ReadWrite` of ADR 0011 point 5 reaches `GRAPH__MAILBOX`'s settings too, once it is a
  member of the group.
- Before the write leaves (`GRAPH__MODE=live`), the maintainer adds `GRAPH__MAILBOX` to the group if it is not a member
  and runs SP-CAL2; the write is built and tested with `httpx.MockTransport` and `dry_run` only.
- `calendar-week.md`'s and `calendar-series.md`'s event writes need no record of their own for the grant; their writes
  still need their own spec decisions.

Implementation: [`billing.md`](../specs/billing.md), SF2-7.
