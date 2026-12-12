# Support Desk — shared issue tracking for Vocaloom, Dreamwake and future apps

Status: design draft (2026-12-12). Lives in its own repository and service once
started; every app talks to it over one API.

## Goals
1. Customers report problems from inside any app or by email; agents answer from one
   inbox.
2. Typical questions get fast, consistent answers (canned replies, AI-drafted replies).
3. Issues are tracked **per account** and **per problem type**, so recurring problems
   can be found and fixed in the product.
4. A **monthly report** in an admin-only interface.

## Model
- **App** (vocaloom, dreamwake, …): its own API key, categories, email address and
  branding. Every record carries `app_id`.
- **Account / Contact**: the customer (email, name, app user id, plan). One contact
  can use several apps; history is shown across them.
- **Ticket**: subject, status (new → open → waiting on customer → solved → closed),
  priority, category + tags, assignee, channel (in-app, email, web form), app version,
  device/OS, attached logs/audio, first-response and resolution times.
- **Message**: the thread: customer, agent, internal note, automated reply. Email
  messages keep Message-ID / In-Reply-To so replies thread correctly.
- **Category tree per app** (e.g. Vocaloom › Voice likeness › Sounds robotic). Required
  on solve, so reports are reliable. AI suggests it; the agent confirms.
- **Macro (canned response)**: text with placeholders ({{first_name}}, {{app}}), plus
  actions (set category, status, tags).
- **Automation rule**: when (new ticket / no reply in N hours / category = X) → do
  (auto-reply, assign, escalate, close after 7 days waiting).

## Automated replies (safe by default)
- On arrival: instant acknowledgement email with ticket number, plus the 1–3 most
  relevant help articles.
- AI triage: classify category, priority and sentiment; draft a reply from macros and
  the help-center articles. **An agent approves drafts**; only categories the admin
  marks "auto-send" (e.g. password reset, download links) go out without review.
- Every automated message is labelled and logged; customers can always reach a human.

## Email
- Each app gets an address (support@vocaloom…, support@dreamwake…).
- Inbound: an email provider's inbound webhook (Postmark, SendGrid or Mailgun) posts
  parsed messages to the desk, which creates or threads tickets.
- Outbound: the same provider, with SPF/DKIM on the app's domain; replies by email
  thread back into the ticket.

## Integration for apps (Vocaloom, Dreamwake, …)
- REST API + small SDK (TypeScript; a C#/Unity or Godot snippet for Dreamwake):
  `createTicket`, `listMyTickets`, `addMessage`, attachment upload.
- An in-app "Help / Report a problem" panel that auto-attaches app version, OS, logs
  and (Vocaloom) the generation settings, after the user agrees.
- Webhooks back to the app (ticket solved → in-app notice).

## Admin interface (staff only, never shown to customers)
- Inbox with views (mine, unassigned, by app, by category, overdue), ticket page with
  full customer history, macros, internal notes, merge duplicates.
- **Monthly report** (on-screen, export CSV/PDF), per app and overall:
  - volume opened / solved, backlog, by channel
  - top categories and their trend vs last month (what to fix next)
  - first-response and resolution times (median and 90th percentile)
  - automated vs human answers, reopen rate, satisfaction (1-click rating in emails)
  - accounts with the most tickets
  - Emailed to admins on the 1st of each month.
- Roles: owner, admin, agent, read-only. Sign-in with 2FA. Audit log.

## Privacy
Customer data is personal data: encryption at rest, retention policy (e.g. delete
closed tickets' attachments after 12 months), export/delete on request (GDPR/CCPA),
no customer data sent to AI without a data-processing agreement in place.

## Build vs buy
Zendesk, Help Scout, Freshdesk and Zammad (open source, self-hostable, AGPL) already
do most of this. Building our own makes sense for: one desk across all our apps with
our own data model, AI triage tuned to our products, and no per-agent fees. A middle
path: start with a hosted desk's API for a few months while building, then migrate.

## Suggested stack and phases
- FastAPI + PostgreSQL + a React admin app (same skills as Vocaloom), hosted on a
  small cloud server; background jobs for email and the monthly report.
1. Tickets, contacts, apps, categories; email in/out; admin inbox; API keys.
2. Macros, automation rules, acknowledgement emails, in-app SDK for Vocaloom.
3. AI triage + drafted replies with approval; help-center articles.
4. Monthly report + dashboards; satisfaction ratings.
5. Dreamwake SDK, webhooks, multi-agent roles.
