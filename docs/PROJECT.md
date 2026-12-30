# knotum API - project sketch

What the knotum API is for, where its borders are, and the principles every change is measured against.
Kept short on purpose, so it can be reread before any larger piece of work. When the intent
changes, it changes here first; ADRs and specs follow.

## In one paragraph

The knotum API is the central service of the knotum platform. It keeps the data the whole tutoring
business relies on - who the people are and how they relate: students, guardians, payers, tutors,
companies, and which lessons took place and what is billed for them - and it decides who may do what
with that data. Showing that data to people is somebody else's job. The Discord bot (knotum Bot) and
the web portal (knotum Site) are frontends with their own backends and, where they need it, their own
storage; they come to the knotum API when they need central data or a decision. **The knotum API is the hub
for central data, not the backend of any single frontend.**

## The platform at a glance

```mermaid
flowchart LR
    people([Students, guardians,<br/>tutors, admins])
    bot["knotum Bot<br/>Discord commands"]
    botdb[(Bot database)]
    portal["Portal<br/>knotum Site, Next.js server"]
    operator([Operator])
    api["knotum API<br/>central data, identity,<br/>permissions, domain rules"]
    apidb[(knotum API database)]
    thirdparty["Third-party systems<br/>sevDesk, Microsoft 365"]

    people -- Discord --> bot
    people -- browser --> portal
    bot --- botdb
    bot -- "API: for a person<br/>or for itself" --> api
    portal -- "API: for a person" --> api
    operator -- Swagger UI --> api
    api --- apidb
    api -- "calls, for its<br/>own domain rules" --> thirdparty
```

This is the target picture. Parts of today's code still look different - see
[Where we are](#where-we-are).

## What the knotum API owns - and what it does not

| The knotum API owns                                                                                 | The frontends own                                                                                                     |
| ----------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| People and organisations, their roles and relations (the CRM)                                   | How things look and feel: pages, commands, messages                                                                   |
| Identities: user accounts, how people log in, links to outside accounts (Discord, sevDesk, ...) | Their sessions and screen state                                                                                       |
| Permissions: which client and which person may do what                                          | Their own picture of the data - for the bot: servers, channels, categories, workspaces, command setups, Discord roles |
| Domain rules and actions that mean something for the business                                   | Rules that only concern their own medium                                                                              |
| Lessons and billing: what took place, what it costs, who pays, invoices and their payment state, prepaid credit | The screens for it: knotum Site's admin app is UI and backend-for-frontend, with no billing data of its own           |
| Planned [WhatsApp inbox](specs/whatsapp-inbox.md): retained conversations, source links, reply status, deadlines and coverage | The inbox views, selection and local reading position in the portal |
| The calls to third-party systems its domain rules need (sevDesk, Microsoft 365)                 | No call to those systems, and no way through the knotum API to reach them                                                 |

The test for a rule: **would the other frontend need the same rule?** Then it belongs in the knotum API.
"Only a student's own tutor may act on the student" is a knotum API rule. "How many archive
categories a Discord server holds" is a bot rule.

## Principles

1. **The knotum API is the hub, not a backend.** Frontends ask the knotum API for central data and
   decisions. They may keep keys and derived or cached data - the bot has to know whose workspace a
   channel is - as long as it can be rebuilt from the knotum API and never flows back. The knotum API keeps
   nothing of theirs.
2. **Every service owns its data,** in its own database where it needs one - the bot on the same
   Postgres server as the knotum API. Central data is reached only through the knotum API, never by
   reading another service's tables.
3. **The knotum API pushes nothing.** It does not know who consumes its data. A frontend asks what
   changed since it last looked and brings its own state in line; its handlers are idempotent, so
   asking twice does no harm. Pushing (webhooks) stays an option for the day pulling is too slow.
   Calling a third-party system a domain rule needs - the accounting system, the calendar - is not
   pushing: the knotum API is that system's client, and no consumer of the knotum API's data is involved
   ([ADR 0010](decisions/0010-outbound-integrations.md)). Neither is that system telling the knotum API
   that something changed ([ADR 0011](decisions/0011-integration-jobs-and-graph-notifications.md)).
4. **The CRM is the system of record.** It holds the intended state of the business and knows
   nothing about Discord or logins. Everybody reads it; nobody writes around it
   ([ADR 0007](decisions/0007-crm-system-of-record.md)).
5. **One permission system.** Every endpoint declares once what it requires. There is no second,
   frontend-specific rights system, and what was not deliberately opened stays closed.
6. **Same person, same rights - everywhere.** Whether a tutor acts in the portal or through a
   Discord command, the knotum API decides by the same rules.
7. **The client is the ceiling.** A frontend can never do more for a person than it is allowed to do
   for people at all - and a person can never do more through a frontend than the person may do.
8. **The account is the door.** Only people with a user account use authenticated features. Admins
   create accounts - themselves or through a client they entrust with it - always for a person who
   exists in the CRM. Without one, the bot offers a person only what needs no identity.
9. **The API is a contract.** `openapi.json` is generated and versioned; the frontends build on it
   ([ADR 0001](decisions/0001-openapi-as-contract.md)).

## How permissions work, in plain words

Three questions decide every request.

1. **Which frontend is asking?** Every frontend is a registered _client_ with its own secret. Its
   _grants_ say what it may do, and each grant has a mode:
   - _for itself_ - work no person asked for, such as routine jobs;
   - _on behalf of people_ - the most it may ever do for any person.
2. **For whom?** A frontend that acts for a person presents a token for that person's account. The
   portal gets one when the person logs in with e-mail and password. The bot gets one by telling
   the knotum API which Discord user sent the command - something only clients explicitly allowed to do
   so may do.

   The two ways are not equally strong. With a password, the person proves who they are; with
   Discord, the bot vouches for them - so the bot's secret speaks for every person linked to
   Discord. That is acceptable for this platform, and it is why a token records how it was
   obtained: changes to an account, such as its e-mail address or password, can then demand a
   password login.
3. **What may that person do?** That follows from the person's _roles_. Student, guardian and tutor
   come from the CRM; admin is assigned to the account. Every person may manage their own account
   and read their own data.

A token carries the overlap of both sides:

```
what the frontend may do for people  ∩  what the person may do
```

A frontend may ask for less - the bot, say, only for what one command needs. It never gets more.

"Their own data" is precise: a person's _reach_ is their own party plus the parties they are parent
of or pay for. Tutors reaching their students follows later, together with rules for what a tutor
may see - who pays for a student, for example, is none of the tutor's business.

## Where we are

As of 2026-11.

| Topic           | Today                                                                                                                                                                                                | Target                                                                                                                                   |
| --------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| Bot state       | The knotum API holds no bot state: the `bot` schema, the bot API and the job queue are gone (ADR 0009); the bot's own database is knotum Bot's arc                                                         | The bot runs its Discord workflows itself and keeps their state in its own database; the knotum API provides central data and decisions only |
| Bot permissions | The bot exchanges the Discord user who sent a command for that person's token; the knotum API decides by the same scopes as for the portal, and a token without a password carries only `VOUCHED_SCOPES` | The bot acts on behalf of the Discord user; the knotum API decides by the same rules as for the portal                                       |
| People          | One account per person party, created by admins; people log in with e-mail and password (refresh, logout); the bot vouches for a linked Discord user; no portal yet                                  | One account per person, created by admins; e-mail and password for the portal, Discord for the bot                                       |
| Client grants   | Every grant has a mode: `application` for the client itself, `delegated` as the ceiling for the people it logs in                                                                                    | Every grant has a mode: for itself, or on behalf of people                                                                               |
| Own data        | `crm:read:own` limits a person to their reach on the party read routes; the other routes still need the unqualified scope                                                                            | `:own` scopes limit a person to their reach                                                                                              |
| Change signals  | Parties and Discord links carry `updated_at`, their lists filter by `updated_since`, and one pull contract says how to pull ("Change signals" in `ARCHITECTURE.md`)                                  | Frontends pull what changed and bring their state in line                                                                                |
| Portal          | Not started                                                                                                                                                                                          | A Next.js server backend that talks to the knotum API                                                                                        |
| Billing         | Not in the knotum API: lessons are tracked in a time tracker and invoiced in sevDesk by hand; `ext.sevdesk_contact` has no writer and no route reads a calendar or writes an invoice                     | The knotum API knows the lessons, prices them, creates invoices in sevDesk (drafts first, then sent), reads their payment state and keeps prepaid credit; the admin app only shows it |

## Roadmap

Coarse on purpose; the details live in the specs.

1. **Auth core** - done (2026-09, [spec](specs/user-authentication.md)). User accounts, client
   grants with modes, portal login (e-mail and password, refresh, logout) and "own data" on the
   party read routes. The portal can start.
2. **Bot arc** - the knotum API's part done (2026-10, [spec](specs/bot-decoupling.md),
   [ADR 0009](decisions/0009-bot-owns-its-discord-workflows.md)). The knotum API gave up the two-phase transitions and
   the job queue (ADRs [0003](decisions/0003-two-phase-transitions.md) and
   [0004](decisions/0004-forge-first-job-queue.md)); Discord links are identity, frontends pull what changed, and
   bot commands run on the person's token (Discord as a way to log in). The bot's rebuild - its workflows and their
   state in its own database, its grant system retired - continues in knotum Bot.
3. **Billing arc** - started (2026-11, [spec](specs/billing.md),
   [ADR 0010](decisions/0010-outbound-integrations.md)). Lessons become central data: the knotum API imports them from
   the calendar, prices them with a rate per student, creates invoices in sevDesk - drafts during a trial phase,
   then sent through sevDesk once the maintainer turns sending on - reads their payment state on a schedule and
   keeps prepaid credit as an account statement. It calls sevDesk and Microsoft 365 itself; knotum Site's hosted
   admin app is only the UI and its backend-for-frontend.
4. **Calendar arc** - started (2026-11, [spec](specs/calendar-categories.md),
   [ADR 0011](decisions/0011-integration-jobs-and-graph-notifications.md)). The knotum API keeps the lesson calendars
   tidy: an event gets its category by medium when it appears, in every lesson mailbox. It brings a job queue
   for the knotum API's own integration work.
5. **Reach arc.** Tutors reach their students, with rules for what a tutor may see - who pays for a student is none
   of the tutor's business - and people see and edit their own relations and subjects (#160, #161).
6. **Portal arc** in knotum Site: its backend and the first views; its first area is the admin app for billing.
   Can run alongside the bot arc.
7. **Later:** sending e-mail (invitations, password resets), self-service for people, a family's view of its
   lessons and credit.

## Words we use

- **Party**: a person or an organisation in the CRM. Everyone the knotum API knows is a party.
- **Client**: a registered application - knotum Bot, the portal, an operator tool - with its own
  secret.
- **Account**: a person's access to authenticated features. Belongs to exactly one person party.
- **Scope**: the name of a permission an endpoint requires, such as `crm:read`.
- **Grant**: a scope given to a client, for itself or on behalf of people.
- **Role**: what a person is - student, guardian, tutor, admin. Roles decide which scopes a person
  has.
- **Reach**: the parties a person may see through an `:own` scope such as `crm:read:own` -
  themselves, and those they are parent of or pay for.
- **Token**: short-lived proof a client sends with every request, saying who is asking and what they
  may do.
- **Lesson**: one tutoring appointment of a student. It is billed only after it was checked off as
  held - or, for a late cancellation, after it was marked billable.
- **Payer**: the party that receives a student's invoices - whoever pays for the student in the CRM,
  otherwise the student.
- **Draft**: an invoice the knotum API created in sevDesk and did not send. While sending is off, the
  maintainer sends it in sevDesk; once the maintainer turns sending on, the knotum API sends it on the
  maintainer's request.
- **Credit account**: a payer's prepaid money. Top-ups add to it, lessons are charged against it.

## How this sketch fits in

- **This sketch** - the intent: what the knotum API is for, its borders, its principles. Changes rarely.
- [`ARCHITECTURE.md`](ARCHITECTURE.md) - what exists now and how it is built.
- [`decisions/`](decisions/) - one record per decision, with the context it was made in. A record is
  never rewritten; a decision that no longer holds is superseded by a newer one.
- [`specs/`](specs/) - work orders for one arc each, detailed enough for an implementing agent.

When an ADR contradicts this sketch, a new ADR supersedes it; a spec that contradicts it is updated.
Or the sketch itself changes - on purpose, and here first.
