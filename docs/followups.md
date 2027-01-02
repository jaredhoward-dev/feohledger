# Open follow-ups

**Open items only.** Completed items are pruned as they land — the code is in
git history and the reasoning belongs in [decisions.md](decisions.md). This file
should shrink as often as it grows.

Every item here is one of:

- **(a)** blocked on an external credential, account, vendor engagement, or
  hardware we don't have;
- **(b)** an operator step on code that is already merged;
- **(c)** a sized-but-unstarted piece of work, or a deferred-with-reason finding
  awaiting a product or architecture call.

This is the destination root `CLAUDE.md` guard rail 6 demands for a deferral —
"deferred / recommended" in a report is a staging area, not an end state. An
item lands here **with its category, the durable fix, and the trigger to do it**,
or it doesn't get deferred.

**What does not belong here:**

| That | Goes here |
|---|---|
| Diagnosed defects with a root cause | [known-issues.md](known-issues.md) |
| Scope + status of work still open | [roadmap.md](roadmap.md) |
| Scope of work already shipped | [roadmap_shipped.md](roadmap_shipped.md) |
| Why something was built the way it was | [decisions.md](decisions.md) |

Each open roadmap section carries an `**Open:**` line naming what's left; the
matching entry here carries the category, durable fix, and trigger. Keep the
pair consistent — if an item leaves this file, its roadmap section either loses
its `**Open:**` line or moves to the archive.

[#321](https://github.com/jaredhoward-dev/feohledger/issues/321) is the GitHub-side
entry point, but it is **a pointer to this file, not a mirror of it** — it holds
no item list to keep in sync. It was a transcribed checklist until 2026-09-22,
and an audit that re-derived both found the copy stale at nearly every sync
(`61` against an actual `51`, `46 (c)` against an actual `36`), which is why the
transcription was retired rather than corrected again. Add a follow-up here; add
a GitHub issue only when one warrants its own thread.

**Last reconciled:** 2026-12-27 (#916, decisions §999–§1029), 159 → 214. Closed 19 entries, rewrote 5 to what is left and opened 68 (c), 2 (a) and 4 (b), all under the work's heading; most of the new ones come from thirteen area audits.

**Before that:** 2026-12-26 (#916, decisions §984–§998), 168 → 159. Closed 19 (c) entries, rewrote 5 to what is left (the punch-out convert, undeclared refusals, the filed 1099 year, a restore of approval steps, the web shell) and opened 10 (c), all under the round's heading.

**Before that:** 2026-12-26 (#911–#915 merged onto one branch): 168 open. An entry any of the five closed stays closed; the remaining-callers entry was rewritten to what #914 and #915 leave between them, and the undeclared-refusals entry to 133 routes, the baselines’ common part.

**Before that:** 2026-12-26 (#915, decisions §980–§983), 156 → 158. Rewrote the `refresh_warnings` entry to the callers that are left. Opened two (c): an agent's approval audit sent and then taken back in `lambda` mode, and an edit to an invoice still being read. Before that, 2026-12-24 (#910, decisions §954–§961), 157 → 156. Closed four (c) entries: the origin-less change requests on a merged duplicate's erasure (§954), the review verdict's keyer (§955), the review round with no active workflow (§956) and the workflow handed to the owner alone (§957). Rewrote four to what is left: the ECS extraction smoke (§958), the web bundle total (§959), undeclared refusals (§960) and factors enrolled before a requirement (§961). Opened three (c): the privacy page's unattributed list, the phone's label for the handover notice, and that notice going out for a leave that then failed. Before that, 2026-12-24 (#909, decisions §944–§953), 159 → 157. Closed eleven entries (approval steps nobody enforces or can read, a merged vendor's screening, scheduled reports after a departure, the controls a partner's leaver set, a re-homed partner staffer, the privacy contact and its register line, passkey use per workspace, a change of address, the queue across a deploy) and opened nine. Before that, 2026-12-24 (#905, decisions §934–§938), 154 → 153. Closed two (c) entries: the first-customer rehearsal runs from an empty database to a bill paid in QuickBooks (§938), and a white-label product name is no link in mail (§937, which opened one about names outside ASCII through SES). Merged the exchange-rate entry into the narrowed `refresh_warnings` one: the header and line saves and recurring generation ask outside before they lock (§934). Narrowed two: an administrator still cannot test a supplier's punch-out returns (§935), and only the sanctions provider is still API-only (§936). Opened one (b): apply `infra/` for the punch-out alarms. Before that, 2026-12-24 (#903, decisions §914–§923), 159 → 154. Closed fourteen (c) entries: the two approval-chain silences (§922), the three workflow levels nobody could sign or open (§921), the three on change requests moved by a vendor merge (§917), the two on a workspace removal's locks and partner clients (§923), the partner's re-send of a handover invitation (§918), the per-workspace close-readiness threshold (§919), the live rate on every close-readiness read (§920), and the recorded US-dollar figure on the phone (§915). Narrowed one: a pending 1099 filing can be checked, except with `tax1099`, whose status API is unconfirmed (§914). Opened nine (c), listed under PR #903. Before that, 2026-12-23 (#902, decisions §911–§913), 160 → 159. Closed two (c) entries: a 1099 batch the partner rejected whole can be sent again under its key (§911), and no request-body date or boolean field is loose any more. Narrowed two: Payments History offers the US-dollar figure by a server verdict and filters to the payments without one, leaving the phone (§912); an unverified punch-out return writes nothing and a buyer who has waited is told what to check, leaving an alarm on the dropped-return log line and a test return for administrators (§913). Opened one (c): a 1099 filing stored `pending` is never reconciled with the partner. Before that, 2026-12-23 (#902, decisions §908–§910), 159 → 160. Closed one (c) entry: a run says how much of it the ERP has recorded, from an outcome kept on each payment (§909). Narrowed seven: a stated US-dollar figure is checked against the FX provider's rate, leaving the second person (§908); a vendor's payments that need one are listed from its `/tax` row, leaving the History filter and the phone (§910); `/tax` shows what changed after filing, leaving corrected returns; a refused punch-out cart is stated to the buyer, leaving the unverified one; the seven adapter keys have a settings panel, leaving the choice of provider; date and boolean fields are strict but for seven; and the gated web bundle was trimmed. Opened two (c): the sub-processor register does not say Open Exchange Rates receives a rate date, and a 1099 batch the partner rejected whole cannot be sent again. Before that, the same PR (§901–§907), 158 → 159. Closed three (c) entries: a completed payment's US-dollar figure can be recorded for the 1099 (§901), now from the payment's History row (§907); the punch-out start refusals are stated in all six locales; and the `page` maximum on `/api/v1/invoices` is in the public changelog (§903). Narrowed three: Sage Accounting v3.1 pages its chart and vendor syncs, leaving the persisted walk and the confirmations against live APIs (§902); the sign-in enrolment notice no longer names this workspace as the one requiring a second factor (§904); and a change to a filed 1099 year is marked on the report, leaving the `/tax` page and corrected returns (§905). Opened four (c): the payments that still need a US-dollar figure cannot be listed; a change to a filed 1099 year cannot be filed; the recorded figure has no plausibility check or second person; and a refused punch-out cart tells the buyer nothing. Before that, 2026-12-23 (#901, decisions §897–§900), 158 → 158. Closed four (c) entries: a partner's re-send leaves a new owner's link alone for an hour (§897), the claim is offered where no owner row exists (§898), the close-readiness threshold has a currency (§899), and the late-fee and off-contract checks have substantiation rows. Opened four (c): the Pillow upgrade that ends the ImageMath ignore (§900), the handover-invitation branch of the partner re-send, a per-organisation close-readiness threshold, and a live FX call on every close-readiness read. Before that, 2026-12-22 (#899, decisions §892–§896), 161 → 158. Closed four (c) entries: a client that has signed in to an address before keeps its own password budget (§892); the frontend missing-asset alarm counts 404s under `/_app/` only (§894); the punch-out shared secret is sent only to the supplier host it was entered for (§895); and uploaders seeing the email-intake address, which §770 had already resolved. Narrowed two: the main catalogue has room again, leaving the gated total (§893), and SYSPRO, Blackbaud FE NXT and Sage Accounting (ZA) page their listings, leaving Sage Accounting v3.1 (§896). Opened one (c): the punch-out start refusals are not yet translated. Before that, the same day (#898, decisions §887–§891), 152 → 161. Closed five (c) entries: admins hear of a bounced extension email (§887), personal data in neither the export nor the erasure (§888), which vendor a moved change request was raised for (§889), sessions that name no workspace (§890) and the loose ends of the open-records hold. Opened twelve (c) and two (b). Before that, the same day (#898, decisions §882–§886), 148 → 152. Closed five (c) entries: typed text in every mail (§882), one schema for stored approval levels (§883), the lock order of invitations (§884), a signature a later level needs (§885) and the recurring anomaly check under a lock (§886). Opened nine (c). Before that, the same day (#898, decisions §877–§881), 146 → 148. Closed five (c) entries: closure and leave lock order (§877), the conflict check before a chain starts (§878), privacy requests in an export (§879), a bounced extension email (§880) and links in email free text (§881). Opened six (c) and one (b). Before that, the same day (#889, decisions §872–§876), 147 → 146. Closed six (c) entries: every workspace row a leave, an erasure or a removal needs is locked at once (§872), switching a workflow on and recalling an approval ask who is left to approve (§873), a person is emailed about an extension (§874), `auth.account.erased` is queued with the deletion (§875), and a deleted member's waiting erasure says what remains (§876). Opened five (c): a bounced extension email reads as sent, an email's free text can carry a link in a non-Latin script, a chain's conflict check misreads a level needing two before it starts, closing a workspace can deadlock with a leave, and an export leaves out privacy requests. Before that, the same day (#889, decisions §867–§871), 139 → 147. Closed one (c) entry: a person whose own erasure is deferred is told each workspace's answer date and whom to ask, and an admin can record an Art. 12(3) extension (§867). Narrowed two: assignments and approver seats go to the workspace's owner on a leave or an erasure (§868) and a failed close in another workspace is retried by a sweep (§869), leaving the person's own deletion without an admin-side counterpart; Sage Intacct (§870) and Merge.dev (§871) page their listings, leaving three adapters. Opened nine (c): a leave or an erasure takes some control-plane locks after tenant ones, a recalled approval can name only people who cannot sign it, switching a workflow on does not check its approvers, an extension is not emailed to the person, a workflow handed to an owner who enters invoices can leave theirs with no approver, signing an unrestricted early level uses up a later seat, `auth.account.erased` can be lost, an admin's delete leaves a deferral standing, and Intacct's key comparison is unconfirmed. Before that, 2026-12-20 (#889, decisions §862–§866), 141 → 139. Closed two (c) entries: a run's creator can no longer release a held payment from their own run (§862), and the edit screens grey a paid invoice's money and payee while the phone localizes the three paid-invoice refusals (§863). Narrowed three: the admin's delete has the erasure override's rule and the person's leave sends them to an admin (§864), leaving the person's own account deletion; Business Central pages both listings (§865), leaving five adapters; and admins are told of a person's own deferred erasure with the date an answer is due (§866), leaving the person-facing notice and a recorded extension. Before that, 2026-12-20 (#889, decisions §857–§861), 142 → 141. Closed two (c) entries: a delegate's approval fills an `all`-mode seat (§858), and the supplier-portal sign-in keeps the business name hidden by the operator's decision (§861). Replaced one: amount edits on an invoice that has a payment are refused (§857), leaving the edit screens that do not grey the frozen fields. Narrowed two: a deferred erasure has an audited admin override (§859), leaving the delete, the leave and the person's own deletion, and its part (2) is gone since every held kind links to its list; NetSuite pages both listings and QuickBooks' "(deleted)" look-up ignores case and spacing (§860), leaving six adapters, the persisted cursor and a sandbox check. Opened one (c) from the money-path review: a run's creator can release a held payment from their own run. Before that, 2026-12-19 (#889, decisions §852–§856), 144 → 142. Closed three (c) entries: a refused removal links its approval steps to `/invoices?steps_on=` (§852), so every kind now has a list; a re-read of an invoice that has a payment writes nothing and lands at review (§853); and a refresh withdraws an open `billing_drift` or `price_variance` row its findings no longer support (§856). Narrowed the three-decimal entry: Business Central compares its own draft's lines before posting (§854), and the advanced-search amount range names its currency on web and mobile (§855), which removes the money-input bullet. Opened one (c) from the money-path review: a person can still change the amounts of an invoice that has a payment. Before that, 2026-12-17 (#889, decisions §843–§851), 144 → 144. Closed one (c) entry: a currency set later re-rounds the stored lines the flush does not hold (§849). Opened one (c) from the second review: a re-read of an invoice that has a payment still overwrites its header amounts. Narrowed two: a refused removal now links supplier-portal logins (§847), leaving approval steps; and the three-decimal entry's ERP bullet narrows to Business Central's line-level rounding on an unlisted currency (§848, §851) and its money-input bullet to the advanced-search range (§850). Earlier the same day, 144 → 144. Closed one (c) entry: an optimizer run reads its offers' invoice status and due date in two statements (§845). Opened one from the money-path review: an invoice whose currency is set later leaves its unloaded lines at three places. Narrowed two: a refused removal now links goods receipts and quality inspections (§843), and the three-decimal entry loses its flush-hook bullet (§846) while its ERP bullet narrows to the payment write-backs (§844). Before that, 2026-12-16 (#888, decisions §835–§842), 146 → 144. Closed three (c) entries: a supplier-portal login is marked erased by `vendor_users.erased_at` (§839), a list of discount offers proves its currencies in one grouped read (§841), and the card settings panel takes the webhook signing secret and shows the per-tenant URL (§842). Opened one (c): an optimizer run still reads per offer for settlement status and due date. The three-decimal entry also lost its reporting-rollup and request-body bullets (§840). Narrowed two: the refusal-links entry tracks three kinds with no workspace-wide list after §835 split the mixed ones, and the three-decimal entry tracks what §836–§838 and §840 leave (unchecked ERP precision, the flush hook's parentless rows, the advanced-search range, outbound e-invoices). Before that, 2026-12-14 (#887, decisions §834), 147 → 146. Closed one (b) entry: the lockfile workflow's credential whose pushes retrigger CI, now the organization's lockfile-sync GitHub App token (§834). Before that, 2026-12-14 (#879, decisions §824–§833), 147 → 147. Closed seven (c) entries: the control-plane account-leak check (§828), the erased-account marker (§829), the card webhook tenant scan (§830), contract PO lines over the total and unproven vendor-wide discount currency (§831), the untimestamped relay signature (§832), and the billing-drift queue label (§833). Opened two (c): the card panel has no webhook secret or URL, and platform-program card routing (§830). Opened two (b): move card tenants to per-tenant webhook URLs (§830), and retire the v1 relay signature (§832). Opened three (c) from the round's review: a billing-drift row that outlives its findings, a query per discount offer, and portal logins still marked erased by address. Narrowed two: the three-decimal entry tracks what §824–§826 leave, and the refusal-links entry tracks four kinds after §827. Before that, 2026-12-13 (#874 round 5, decisions §820–§823), 150 → 147. Closed three (c) entries: a post-commit job cannot outlive a rollback or a close without commit (§821); the held ERP figure read is durable in Lambda extraction mode (§822); three-decimal currencies are stored to the fils (§823). Narrowed three: a refused delete or erasure now links seven of its kinds, and the entry tracks the four mixed ones (§820); the older three-decimal entry tracks what migration 0183 leaves (§823); the #864 test backfill leaves only the conftest account-leak check. Before that, 2026-12-13 (#873 round 4, decisions §815–§819), 152 → 150. Closed four (c) entries: a push that raises after adopting its bill is unwound and retried, not committed half-landed (§815); a cleared blocker's ERP figure read runs after the decision commits and the one-click reads before its locks (§816); the e-invoice buyer's city, postal code, country and email are validated company-profile fields (§817); a workspace can turn off or shorten the phone's device session (§818). Narrowed one: a refused delete or erasure now links four of its kinds to their lists, and the entry tracks the seven still count-only (§819). Opened one (c) from the round's money-path review: in Lambda extraction mode the post-commit ERP figure read may be cancelled with the handler's loop, leaving its hold's pending mark (§816); and from the round's test pass: a post-commit job queued before its session began a transaction survives that session's rollback. Before that, 2026-12-12 (#873 round 3, decisions §810–§814), 155 → 152. Closed six (c) entries: a late clearing on a cancelled card survives the invoice delete (§810); `settings.company.name` is neither read nor stored (§811); a local re-drive cannot post beside its own living job (§812); the ERP payment re-attempt reads the bill before its own locks, and `/retry-failed` decides under the invoice lock (§813); the Home exceptions-holding-a-payment figure counts only flags on a payable invoice (§814). Opened three (c): a cleared blocker's ERP re-attempt still reads under its caller's locks (§813); the e-invoice buyer reads company keys no screen writes (§811); a push that keeps its claim and then raises in its own transitions commits a half-landed success (pre-existing, found in §812's review). Before that, 2026-12-12 (#873 after merging #871, decisions §796, §807), 156 → 155. Closed one (c) entry: an idle phone gets no push (§796's device session keeps the session, and so the push registration §807 ties to it, alive for 30 days between uses). Before that, 2026-12-12 (merged main's #871 into #873, decisions §796), 155 → 156: #871 opened one (c) entry (a workspace cannot shorten or turn off device sessions). Before that, 2026-12-12 (#873 round 2 continued, decisions §805–§809), 156 → 155. Opened two more (c) from the money-path review: the ERP-reported re-attempt reads the ERP under its locks; `/retry-failed` decides its gates without the invoice lock. Closed six (c) entries: the auto-send re-drive is claimed in the transaction that decides it; the escalation sweep opens one chain conflict; notification recipients load only for a named workspace; a push registration lives only as long as its session; the phone's Home names the billed total and lists the web's to-dos; a workspace's name reaches a mail only through the filter. Opened three (c): a local-mode re-drive beside its own still-living job; an idle phone gets no push; `settings.company.name` is an unchecked second name. Before that, 2026-12-12 (#873 round 2, decisions §802–§804), 159 → 156. Closed three (c) entries: a card run no longer converges onto a card naming a voided payment; record-outside, invoice delete and the ERP payment records lock payment before invoice; the billing-drift thresholds have their own audited writer. Extended the late-clearing entry with the sized design. Before that, 2026-12-12 (#873, decisions §798–§801), 158 → 159. Closed four (c) entries: the billing-drift thresholds now have a settings panel; fake-erp's reset is scoped to a QuickBooks realm; the card webhook locks payment, invoice, card like every other card path; catalogs code GL through the one shared resolver. Opened five: four (c) (a converge onto a card still naming a voided payment; a late clearing dropped after its invoice is deleted; record-outside and invoice delete still lock invoice before payment; the thresholds save can still lose a concurrent enrichment change) and one (a) (each card processor's endpoint-disable policy). Before that, 2026-12-11 (#866 round 2, decisions §776), 171 → 172. Opened one (a) entry: the nightly live Claude contract check waits on its repository secret, and its QuickBooks half on a sandbox company. Before that, 2026-12-10 (#864, decisions §767–§768), 168 → 172. Opened four (c) entries: a second factor enrolled before a workspace began requiring one is accepted as it stands; a person can leave or delete their account as soon as what they approved is paid, and the workspace then shows no name for their rows; wrong passwords for an address stop it signing in on every workspace it belongs to; some mails still print a workspace's name as typed. Extended the deferred-erasure entry (holds another person puts on someone; finding the records behind a count), restated the first-factor entry for §768, and pruned the router-import loose end of the open-records hold (the gate now lives in `services/vendor_change_controls`). Before that, 2026-12-10 (#864, decisions §763–§766), 167 → 168. Opened one (c) entry: a shared account's e-mail address has no change route. Narrowed three (c) entries, closing none: the profile form no longer offers a rename it would be refused, so what is left is the person nobody can rename; the deferred-erasure entry names the hold no admin action clears and the best-effort close in another workspace; and the API docs now list the open-records refusals. Before that, 2026-12-10 (#864, decisions §754), 161 → 166. Closed one (c) entry: an erasure now clears delegations and ends the out-of-office alike for a sole and a shared member. Opened five (c) entries (a deferred erasure has no lapse or override; nobody is notified of a person's own deferred request; the legal pages and RoPA do not mention the deferral; loose ends of the open-records hold; the Home figure counts exceptions where the run gate counts invoices) and one (b) entry (check delegations once the release carrying migration 0178 has rolled). Before that, 2026-12-10 (#864, decisions §757–§761), 157 → 161. Opened four (c) entries: session records with no workspace are still visible to every workspace (remove the branch after the release); a first second factor is still enrolled from any session on a sole account; a passkey under the shared platform host shows its label and last use in every workspace; and someone who signs in only through an identity provider cannot rename themselves. Before that, 2026-12-10 (#864, decisions §755, §756), 157 → 157. Narrowed two (c) entries, closing neither: a push registration now outlives its session only on a phone that never registers again, and an erased sole member differs from an erased shared one only in what the erasure does with delegations. Before that, 2026-12-10 (#864, decisions §753), 158 → 157. Closed one (c) entry: a password set through a reset link is now audited in the workspace that issued the link. Before that, 2026-12-10 (#864, multi-workspace membership phases 4 and 5, decisions §717–§752), 147 → 158. Closed one (c) entry: multi-workspace membership (the switcher, the picker and the per-account vs per-membership audit are built; what each left open is its own entry now). Opened eleven (c) entries: a push registration can outlive its session; the workspace lookup cannot be sent from the phone; three-decimal currencies are stored to two decimals; an erased account is marked only by its address; the notification dispatcher's unscoped branch; a later export by id still tells an erased sole member from a shared one; personal data in neither the export nor the erasure; a forced sign-out writes a second `auth.logout` row; the end-to-end helpers' hardcoded database port; paths #864 left without a test of their own; and a password set through a reset link audited in the account's oldest workspace. Opened one (b) entry: drop the four `users` columns migration 0178 left behind. Corrected one (c) entry: the gated web bundle total has about 2.4 KB left, measured on #864 with `main` merged in. Before that, 2026-12-09 (the landing pages in all six locales, decisions §716), 147 → 147. Narrowed one (c) entry: the landing pages' copy is now catalogued in every locale, so what stays open is that the prerendered public website is English to a crawler (no locale-prefixed pages or `hreflang`), and that no native speaker has reviewed the translations. Before that, 2026-12-09 (the bundle margin after #860's trim), 147 → 147. Corrected one (c) entry: the gated web bundle total has about 2 KB left, not under 100 bytes, since #860 made /payments' run detail dialog its own chunk. Before that, 2026-12-09 (#861 portal-login deactivation, decisions §715), 147 → 147. Closed one (c) entry: a supplier-portal login could not be removed from the vendors page (removing one now deactivates it, from Portal users). Opened one (c) entry: the gated web bundle total has under 100 bytes of its budget left. Before that, 2026-12-09 (#860 the help-audit defects, decisions §712–§714), 145 → 147. Opened two (c) entries: a supplier-portal login cannot be removed from the vendors page, and the card webhook and the void / run card leg lock in opposite orders. Before that, 2026-12-09 (#858 the public website for search engines, decisions §711), 143 → 145. Closed one (b) entry: Approve / Reject from the approval email in production (the signing key shipped with v0.11.0 on 2026-12-08 and a live approval email was checked). Opened two (c) entries: the public website is English to a crawler (and the landing pages are English to everyone), and the frontend 404 alarm now counts unknown paths on the apex. Opened one (b) entry: apply the CloudFront router after the release that ships the prerendered pages, then register the site with Google and Bing. Before that, 2026-12-08 (#855 the api rolled side by side, decisions §710), 140 → 143. Opened three (c) entries: two sweep paths that are not safe on two replicas at once (the auto-send re-drive, the approval-chain conflict exception), which a deploy now runs for a minute, and in-process extraction jobs past the shutdown drain. The third such path, the ERP connection-health notices (on in production), was fixed in the same PR rather than deferred. Before that, 2026-12-08 (#852 backed ownership claims, decisions §709), 141 → 140. Closed two (c) entries: the largest main locale catalogue at its 100 KB ceiling (the /adaptive and /experiments copy moved to the settings slice; the largest main chunk is 97 KB) and an owner who keeps the `admin` role being displaceable only by their own transfer (claims can now be backed). Opened one (b) entry: set the DNS resolver and the platform-support workspace in production. Before that, 2026-12-08 (#839 round-6 fixes, decisions §703), 140 → 141. Opened one (c) entry: the largest main locale catalogue has about 130 bytes left under its 100 KB per-chunk ceiling. Before that, 2026-12-08 (#839 round-5 fixes, decisions §703), 140 → 140. Closed one (c) entry: card and ERP webhooks dropping deliveries for a suspended credential, which now defer a delivery that verifies (503) as the payment webhook does. Opened one (c) entry: an owner who keeps the `admin` role cannot be displaced except by their own transfer (#852); the single-admin partner firm's missing notice joined the out-of-band proof entry. Before that, 2026-12-08 (#839 final verification, decisions §703), 135 → 140. Opened five (c) entries: no proof that a partner-named owner is the client, a partner's re-send replacing the link a new owner is about to use (fraud round-4 N7), a former partner-path person who becomes the client's employee, card and ERP webhooks dropping deliveries for a suspended credential, and no button for a claim with no owner or a stale handover. Before that, 2026-12-07 (#839 round-3 reviews, decisions §703), 134 → 135. Opened one (c) entry: control-weakening settings are not suspended when their writer leaves. Before that, 2026-12-07 (the Android release from our API, decisions §708), 135 → 134. Closed one (c) entry: the Privacy Policy not naming GitHub for the download page and the update check, which no longer contact GitHub (the API reads the manifest), so there is nothing to name. Before that, 2026-12-07 (the Android website download, decisions §707), 134 → 135. Opened one (c) entry: the Privacy Policy does not yet name GitHub for the download page and the update check. Before that, 2026-12-07 (customer journey J01, decisions §705), 135 → 134. Closed one (c) entry: journey step 4g (J01), whose `fixme` this change lifts. Before that, 2026-12-06 (the #797 re-check, PR #824, decisions §700), 132 → 135. Opened one (c) entry, the paid date missing from Payment History, and two (b) operator steps: the production email-approval signing key and switching on mobile push (FCM). Before that, 2026-12-06 (post-deploy extraction smoke, decisions §699), 131 → 132. Opened one (c) entry: the ECS pipeline has no extraction smoke. Before that, 2026-12-06 (PR #827 merged with the customer journey suite, decisions §697), 131 → 131. Opened two (c) entries: a re-uploaded file not recognised until it is read (F05), and the amount floor approving an intake draft for the manager who edited it; closed two: journey steps 3b (F02) and 6b (F05), whose `fixme` this change lifts. Before that, 2026-12-06 (the customer journey suite, PR #831), 124 → 131. Opened seven (c) entries, one per journey step left as `test.fixme` until its fix lands (F02, F05, F06, F07, F08, F12, and J01, which the suite found). Before that, 2026-12-05 (issue #808, decisions §681), 127 → 129. Opened two (c) entries: renewal for supplier-portal sessions and for the mobile app. Before that, 2026-12-04 (rounds 64–65, PR #798, decisions §668–§677), 108 → 127. Opened 19 (c) entries for what those rounds left: Browser Back and the search hint on invoices, the uploaders' intake address and the supplier DSAR note (both security calls), verified chat identity, mobile payments and CFO notices, a run deep link, the email money fragment, a queue currency filter, remittance render concurrency, the default rail, loose request fields, undeclared refusals, the scan's 402s, mobile zero-role invites and the fallback refusal wording. Before that, 2026-12-04 (round 63, PR #798, decisions §664–§667, §678), 104 → 109. Opened five (c) entries: a mobile step-up prompt, an unaudited TOTP outage, a timestamped email-intake relay signature, the browser-binding helpers' shared home, and the unbuilt `specific` round-robin; the custom-role step-up and the shared processed-events table were opened and closed in the same round (§678, §666). Before that, 2026-12-04 (round 62, PR #798, decisions §658–§662), 100 → 104. Opened four (c) entries: the punch-out shared secret's catalog-set destination, no settings panel for the seven newly sealed keys, the ERP webhooks' own copy of the unseal budget, and `PATCH /organization` replacing a nested `compliance.sanctions` block whole. Before that, 2026-12-04 (v0.9.0 deploy), 101 → 100. Closed the (b) duplicate-pending check before migration 0160: production held one tenant with no duplicate pending vendor change requests, and 0160 applied. Before that, 2026-12-04 (round 61, PR #794, decisions §653–§657), 91 → 101. Closed the punch-out session's USD default (§657, migration 0161); opened eleven (c) entries, five from the lanes and six from the review (recording a payment's USD figure for the 1099, a failure-paused template dropping its period on resume, `generate-now`'s 500, a contract PO's lines exceeding its total, one person raising and drawing a contract cap, the unvalidated contract owner). The five from the lanes: the international-tax report's missing writer and entity scope, the recurring anomaly check's LLM call under lock, `last_period_key` moving backwards, contract create's USD default, and vendor-wide discount offers' unproven currency. Before that, 2026-12-03 (round 60, PR #794, decisions §647–§652), 84 → 91. Opened six (c) entries from the audit lanes and their review (a report mixing entities in the consolidated view, a product call; a deleted expense's receipt left in storage; the two GL-account resolvers' NULL-entity rule; a punch-out session's USD column default; a merged duplicate's bank-change request losing its origin; one close-readiness threshold read in every run's currency) and one (b), the duplicate-pending check before deploying migration 0160. Before that, 2026-12-03 (round 59, PR #794, decisions §642–§646), 89 → 84. Closed: the void holding rows' borrowed sentence (§642), an AP user's lone vendor-email change, ERP vendor sync included (§643), dunning's lost audit row (§644, migration 0158), `po_number` / `payment_method` editable after approval (§645) and the unheld void of a settled payment (§646). Before that, 2026-11-28 (round 54, PR #777, decisions §611–§617), 82 → 80. Closed: the commerce store-claim unique index (migration 0154, §613) and the conflict sentence's level quoting (§612). The invoice-door void's crash window (§611) was replaced by an entry for the sentence its holding rows borrow, and the over-bound listing entry narrowed (§614, §615). Before that, 2026-11-28 (rounds 52–53, PR #777, decisions §593–§610), 82 → 82. Closed: the orphan-bill lookup for the remaining adapters (§597–§601), an unflagged pushed bill's void (§595), the OAuth-only commerce platform (§596), the sub-processor notice that reaches nobody (§594), the commerce panel's consent outcome (§605), and the `lambda`-mode workspace closure (§609). Opened: the `/adaptive` view tabs (needs a mockup, §593), the commerce store-claim unique index (§605), the sweep-alert owner steps, moved from (c) to (b) (§604), and two from the money-path review: an invoice-door void interrupted by a crash, and the conflict sentence's level-name quoting (§595, §606). Narrowed in place: the rename-script hang (§602), the unrecorded provider subscription (§608) and the over-bound listing sync (§610). Before that, 2026-11-25 (round 51, PR #773): the viewport floor and breakpoint scale (§590, #432) closed the ad-hoc-breakpoints entry, and the absent-bucket-file fallback in `feoh_fetch_secrets` (§591, #735) opened one (c) entry (make the fetch mandatory once every VM fetches), and the stored-document cleanup (§592) closed the deleted-invoice documents entry, taking the file from 83 → 82. Before that, 2026-11-25 (round 50, PR #772): the write-back reservation and the not-ours credit void (§584), the pending-credit flag (§585) and inbound PEPPOL records (§586) closed four (c) entries; the inbound-records lane opened one (stored documents left in object storage after an invoice delete), taking the file from 86 → 83. Before that, 2026-11-25 (round 49, PR #772): the recall of a sent or routed invoice (§573), the partner capability (§574) and the discount vendor credit (§575) closed their (c) entries; the Xero shared-key adoption (§572) and the Sage orphan lookup (§576) narrowed theirs; the gate opened four (c) entries (the balance-open flag while our discount credit is pending; inbound PEPPOL records on delete; a void racing the payment write-back; an ERP-edited discount credit blocking its void), taking the file from 85 → 86. Before that, 2026-11-25 (round 48, PR #772): the pre-approval draw-down (§563), the approver rule (§564) and the overdue readings (§565) closed their (c) entries; the Xero/NetSuite orphan lookup (§566) and the Merge deleted-bill read (§567) narrowed theirs; the round-48 gate opened one (c) entry (the Xero push adopting a shared-key bill), taking the file from 87 → 85. Before that, 2026-11-25 (round 47, PR #771): the out-of-order card lapse and clearings after settlement (§554) closed their (c) entries and the orphan-bill lookup (§556) narrowed the flag-after-posting entry; the Cookie Notice review opened one (c) entry for counsel (hCaptcha and the strictly-necessary exemption), taking the file from 88 → 87. Before that, 2026-11-25 (round 46, PR #771): the lapsed card authorization (§544) and the ERP void's held row locks (§545) closed their (c) entries; Business Central (§546) narrowed the sync-back entry; the card gate opened two (c) entries (out-of-order lapse, clearings after settlement), keeping the file at 88. Before that, 2026-11-25 (round 45, PR #771): the card-leg coverage rule (§537) closed its (c) entry; NetSuite status sync (§536), the flagged-bill ERP void (§539) and the Merge read-back sweep (§540) narrowed theirs; the ERP void gate opened one (c) entry (row locks held across the ERP calls) and the card gate one (a lapsed authorization leaves the card `charged`), taking the file from 87 → 88. Before that, 2026-11-25 (round 44, PR #771): the DEK-cache exemption (§527) and the generic-route status poll (§528) narrowed the ERP webhook entry to Merge's read-back sweep; the money-path gate opened one (c) entry (an unspent run card leg counts as paid), taking the file from 86 → 87. Before that, 2026-11-25 (round 43, PR #771): the merged QuickBooks row (§524) and the /organization panel extraction (§526) closed their (c) entries; the ERP webhook limiter (§525) narrowed its entry to the recovery sweeps, taking the file from 88 → 86. Before that, 2026-11-25 (round 42, PR #771): the per-line receipt valuation (§519), the memo-offer link (§520), the call-budget re-send sweep (§521), the workspace lookup (§518), the supplier help search (§517) and the shared radio-card class (§516) closed their (c) entries; the memo-offer link opened one (b) operator check before its first run, taking the file from 93 → 88. Before that, 2026-11-25 (round 41, PR #768): the SCIM token (§510), out-of-office delegation (§511) and PO match rules (§512) panels closed the "settings with no screen" (c) entry; the delegation gate review opened one (c) entry for the operator (delegation on `parallel_mode: "all"` levels), keeping the file at 93. Before that, 2026-11-24 (round 40, PR #768): the server-side Terms / Privacy gate (§505) closed the re-prompt entry; the /vendors row re-read (§506) and the corporate-card counts endpoint closed their (c) entries; the portal help section (§508) narrowed the help entry, taking the file from 96 → 93. Before that, 2026-11-24 (round 39, PR #768): /admin/partner joined the layout-shift budget, closing that (c) entry; the portal re-prompt (§500) narrowed the acceptance entry to the server-side gate; the /organization panels (§502), the mobile Help row (§503) and the Merge.dev read side (§504) narrowed theirs, taking the file from 97 → 96. Before that, 2026-11-24 (the UI/UX round folded in from #769, PR #768): its /vendors lane opened one (c) entry (a row Verify / Reject reloads only page 1) and its gate one (a counts endpoint for corporate-card transactions), +2. Before that, 2026-11-24 (round 38, PR #768): the web and mobile accept steps (§497, §498) and the supplier-portal Privacy Policy acknowledgement (§499) narrowed the re-prompt entry; /discounts, /tax, /admin?tab=roles and /adaptive joined the layout-shift budget, narrowing that entry to /admin/partner; the portal lane opened one (c) entry for counsel (supplier terms of use) and the gate review one for the CISO (blanking a supplier's IP in retained audit rows on erasure), taking the file from 93 → 95 (97 with the UI round). Before that, 2026-11-24 (round 37, PR #768): stamping no-realm links `"mock"` (§496) closed the mock-sync (c) entry; keying Blackbaud FE NXT GL links by `account_id` (§494) narrowed the vendor-linking entry to one Sage Intacct sandbox push; signup acceptance (§495) narrowed its entry to the in-app re-prompt screen, the supplier portal and mobile; the /audit and /admin/webhooks layout work narrowed the layout-stability entry; the gate review re-opened the post-0115 mock NULL-link risk §496 had closed and added one entry for the acceptance records' retention period, taking the file from 92 → 93. Before that, 2026-11-24 (round 36, PR #768): translating the virtual-card statuses and the inspections tab's `LoadError` + Retry closed their two (c) entries; refusing a CSV vendor code more than one vendor claims (§491) and keying Sage Intacct GL links by record key (§492) narrowed the vendor-linking entry to Blackbaud FE NXT; reading ten platforms' developer terms narrowed the breach-runbook entry to the Intuit and Merge.dev channels and Sage Intacct's non-public agreement, taking the file from 94 → 92. Before that, 2026-11-22 (round 35, PR #748): the mobile suggestion Dismiss verdict closed the restated-predicates (c) entry and sizing every /payments table closed the payment-queue entry; the connected-platform breach step and the /goods-receipts layout budget narrowed their entries (the CSV vendor-code change was reverted out of the round after its money-path review); the round opened two (c) entries (virtual-card statuses untranslated, the inspections tab's toast-only load error), keeping the file at 94. Before that, 2026-11-21 (round 34, PR #748): dropping the deepmerge patch, its ignores and its guard after the advisory's withdrawal (§484) closed its (c) entry; stating the overdue population once (§485) closed the dashboard-predicate entry and opened one narrower (c) entry, the surfaces that still time "overdue" differently; the vendor ERP-link index (§486), the remaining action verdicts (§487) and the locale-sized tables each narrowed their entry, taking the file from 95 → 94 (merged after main's billing and Xero follow-up changes). Before that, 2026-11-21 (branch clean-up): two (c) entries the Xero developer terms add (a 24-hour breach notice to Xero; no record of Terms acceptance at signup), written 2026-10-20 on a branch that was never pushed, are now tracked, taking the file from 93 → 95. Before that, 2026-11-21 (plan-change price confirmation, §482): the (a) Stripe entry now also names the restricted key's Invoices: Write grant the preview needs and checking each test-mode first invoice against the confirmed figure, keeping the file at 93. Before that, 2026-11-21 (billing go-live fixes, PR #751): reworking the plan picker's radio cards found other modal dialogs that probably inherit the same stacked-label style, opening one (c) entry and taking the file from 92 → 93. Before that, 2026-11-21 (live Stripe subscriptions, §480): creating, amending and canceling the customer's Stripe subscription on a plan change closed the (c) entry for live billing having no subscription to invoice against, and the (a) Stripe entry now lists the operator configuration that remains, taking the file from 92 → 91; the money-path review of the same change opened the (c) entry for a Stripe subscription a crashed plan change left unrecorded, taking it back to 92. Before that, 2026-11-21 (v0.4.0 release): running the 0138 email-collision queries against the control plane and every production tenant (none found) and setting the repository variable `SIGNUP_ENABLED` before the release closed two (b) entries, taking the file from 95 → 93; applying the certificate canary the same day (its first run passed) closed a third, taking it to 92. Before that, 2026-11-20 (PR #738 hand-off): tracking what the round left for the operator and the next round opened two (b) entries (run the 0138 email-collision queries before deploying; apply the certificate canary) and one (c) entry (the dashboard overdue predicate written twice), taking the file from 92 → 95. Before that, 2026-11-20 (round 33, sanctions false positives): an audited adjudication of one screen result under `vendor.sanctions.adjudicate` (§477, migration 0139) closed the (c) entry for a vendor whose screen keeps returning `match` or `review`, taking the file from 93 → 92. Before that, 2026-11-20 (round 32 gate, fixed tables sized per locale): sizing the ten newer `fixed` tables to their longest locale opened the (c) entry for the six older ones still sized to English, taking the file from 92 → 93. Before that, 2026-11-20 (round 33, white-label accent per theme): deriving the brand accent shown in each theme, darkened or lightened until it clears 4.5:1 as text, and reporting both themes on `/organization` (§478) closed the (c) entry for a white-label accent that is one colour for both themes and checked as text in neither, taking the file from 93 → 92. Before that, 2026-11-20 (round 33, certificate canary): the hourly CloudWatch Synthetics canary on `api.`'s Let's Encrypt certificate (`infra/canary.tf`, paging under 14 days to expiry; built, applying it is an owner step) closed the (c) entry for nothing watching the certificates Caddy holds on the VM, taking the file from 94 → 93. Before that, 2026-11-20 (round 33, Postgres healthchecks): probing every Postgres healthcheck over TCP (`pg_isready -h 127.0.0.1` in `backend/docker-compose.yml` and CI's service containers, guarded by `backend/tests/test_postgres_healthchecks.py`) closed the (c) entry for the socket-form probe reporting the initdb server as ready, taking the file from 95 → 94. Before that, 2026-11-20 (round 32, invoice currency default): naming the currency at every fixture and seed `Invoice(...)` and dropping the model's USD constructor fallback (§476) closed the (c) entry for an omitted currency still read as USD, taking the file from 96 → 95. Before that, 2026-11-20 (round 32, mobile overdue tap-through): `GET /api/invoices?overdue=true`, filtered on `services/open_ap_due.overdue_invoice_ids`, and the mobile Overdue card opening the Invoices tab on it closed the (c) entry for the card's missing tap-through, taking the file from 97 → 96. Before that, 2026-11-20 (round 32, email case): migration 0138's unique index on `lower(email)` for `users` and `vendor_users`, refusing on a collision for the operator to resolve (§475), closed the (c) entry for addresses not case-insensitively unique in the database, taking the file from 98 → 97. Before that, 2026-11-20 (round 32, invoice PO-number index): `ix_invoices_po_number` (migration 0137) closed the (c) entry for the budget PO-relief join reading an unindexed `invoices.po_number`, taking the file from 99 → 98; its plan test pins the index shape, and no latency was measured. Before that, 2026-11-19 (round 31, currency fail-closed): requiring `currency` on `POST /api/invoices` (§473, amended) closed the (c) entry for an omitted currency booked as USD, taking the file from 100 → 99. Before that, 2026-11-19 (round 28 gate, currency unknown): the gate review of §473 closed the (c) entry for a PO flip booking USD on a currency-less PO and the (c) entry for `invoice_warning_catalog._coerce` printing USD for an unknown currency, and opened one, `POST /api/invoices` still defaulting an omitted currency to USD, taking the file from 101 → 100. Before that, 2026-11-19 (round 28, currency unknown): NULL as the unknown invoice currency (§473, migration 0136) closed the two (c) entries for a missing code read as USD and for rows already holding `""`, and opened two (the `Invoice` constructor's USD fallback kept for test fixtures, and `invoice_warning_catalog._coerce` still printing USD for an unknown currency), keeping the file at 101. Before that, 2026-11-19 (round 28): the contract currency finding `contract_currency_mismatch` (decisions §472) closed the (c) entry for a contract limit that says nothing about an invoice in another currency, or in none, taking the file from 102 → 101. Before that, 2026-11-19 (round 28, public-DNS smoke): `vm-deploy.yml`'s new `smoke` job, `deploy/smoke.sh` from the runner through public DNS, closed the (c) entry for the VM release never asking `api.` from outside and opened one (b) entry, confirming the repository variable `SIGNUP_ENABLED` it reads, keeping the file at 102. Before that, 2026-11-19 (round 27, mobile overdue): `overdue_*` / `due_soon_*` on `GET /api/dashboard`, counted by `services/open_ap_due` with the cash forecast's predicate, and the mobile Overdue card closed the missing-overdue-count (c) entry and opened its narrower residual, the card's missing tap-through, keeping the file at 102. Before that, 2026-11-19 (round 27, #728): GitHub withdrew the deepmerge advisory §352 patches around, which opened one (c) entry, deciding whether the patch, both ignores and the guard go, taking the file from 101 → 102. Before that, 2026-11-19 (round 26): the cumulative receipt-leg warning `po_billed_beyond_receipt` (§470) narrowed the pro-rata receipt-leg (c) entry to per-line valuation, keeping the file at 101. Before that, 2026-11-19 (round 26, Label in Name): rewording the seven aria-labels so each begins with, or contains, its button's visible text in every locale emptied the Label-in-Name guard's gap list and closed its (c) entry, taking the file from 102 → 101. Before that, 2026-11-19 (round 25, UI fixes): the Label-in-Name guard (`frontend/src/lib/a11y/labelInName.test.ts`) opened one (c) entry, the seven aria-labels that do not contain their button's visible text in some locale, taking the file from 101 → 102. Before that, 2026-11-19 (round 25): the cross-invoice over-billing warning `po_billed_beyond_total` (§469) closed the (c) entry for a PO flip billed again by an ordinary invoice, taking the file from 102 → 101. Before that, 2026-11-18 (round PR #736, round 24): refusing a PO flip the vendor has already invoiced (§468) opened one (c) entry, the reverse order (flip, then an ordinary invoice for the same PO), taking the file from 101 → 102. Before that, 2026-11-18 (v0.3.0 deploy, #733): the payee fingerprint key was provisioned and v0.3.0 deployed with it, closing one (b) entry and taking the file from 102 → 101. Before that, 2026-11-18 (round 21, mobile dashboard): moving `admin_users`, `inspections`, `workflows`, `vendors`, `org_settings` and `adaptive` onto the shared `LoadErrorState` closed one (c) entry, taking the file from 103 → 102. Before that, 2026-11-18 (round PR #732, round 20, UI/UX): fixed column widths on /payments, /purchase-orders and /gl-accounts closed one (c) entry and the table-driven layout-shift budget narrowed another to the unmeasured pages; the dashboard greeting and the above-the-fold spec closed two; the mobile dashboard pass opened two (the six hand-rolled mobile error blocks, the missing overdue count), taking the file from 104 → 103. Before that, 2026-11-18 (round PR #732, round 19): coded bulk-status skips and the email-OTP miss (§465), the in-app reset for an unopenable credential block and the mobile goods-receipt screen closed three (c) entries; the approval-currency fix (§466) opened one (a contract cap that raises no warning on a currency-less or other-currency invoice), taking the file from 106 → 104. Before that, 2026-11-18 (round PR #732, round 18): dropping a payment or card key on a provider switch (§464) closed one (c) entry and narrowed the unopenable-credentials entry to its missing button; the pre-paint white-label accent (§463) closed one; the admin "sign out everywhere" action narrowed the settings-without-a-screen entry, taking the file from 108 → 106. Before that, 2026-11-18 (round PR #732, round 17): the e2e teardown of payment runs and vendors closed one (c) entry; the coded payment-run and MFA refusals (§461) narrowed the English-refusals entry to the bulk-status skips, and the PATCH currency refusal (§460) narrowed the blank-currency entry to rows already blank; the ERP currency gate (§462) and the dedicated card skip closed findings of the round-16 review, taking the file from 109 → 108. Before that, 2026-11-18 (round PR #732, round 16): the run builder's `currency_unknown` refusal (§457), the detached employee forgot-password and the closure's supplier links and the TOTP test secrets (§456), `--resend-link` (§454), the recurring skip badge (§455) and the split warning's unknown invoice currency (§458) closed seven (c) entries; the run refusal opened one (the invoice PATCH still writing `""` for no currency), taking the file from 115 → 109. Before that, 2026-11-18 (round PR #731, round 15): the backfill's matching-only re-check (§446), mobile ERP prefill and split one-click (§448), supplier forgot-password (§451) and the tenant tooling's set-password link (§452) closed four (c) entries; the round opened seven (a blank currency read as USD by the run builder, the employee forgot-password timing, supplier links left at closure, no `--resend-link`, the recurring skip badge, the pyotp test secret, the blank currency in the split warning), taking the file from 112 → 115. Before that, 2026-11-17 (round PR #731, round 14): the latest payment schedule (§435), the PO currency backfill (§436), the split matched against its legs (§437), the browser OAuth connect (§438), mobile record-only (§439), overdue AP in the forecast (§440), the requisition budget picker (§441), the recurring GL re-check (§442), set-password links (§443) and sealed BYOK keys and OIDC secret (§444) closed eleven (c) entries; they opened four (a supplier forgot-password, mobile record-only's remaining gaps, the backfill's full warning refresh, the tenant tooling's temporary password), taking the file from 119 → 112. Before that, 2026-11-15 (round PR #717, round 13): the queue record booking a kept split only through its row (§426), invoice webhooks sent after commit (§427), the stranded and spent ERP push plus the `configured_at` fence (§428), mobile approve on the server verdict and bulk skip reasons (§429), the mobile ERP refusal, portable deploy scripts, the balanced NACHA offset (§432), the split PO links (§433) and the expense creator (§434) closed twelve (c) entries; the split links opened one (a warning refresh re-raising a split's `no_po` hold), taking the file from 130 → 119. Before that, 2026-11-15 (round PR #716, round 12) — the ERP push re-checking `sending_to_erp` (§410), the auto-send recovery sweep (§411), Intacct's location in the link realm (§412), the exception dialog's ERP amount and split (§413), the recall webhook event (§414, amended by §421), Xero's scope gap and contact search (§415), a new vendor opening its detail (§416), the ERP webhook matching by document id (§417), bulk approve held to review (§418), the outbound-host guard resolving imports (§419) and the approver refused on the queue (§420) closed thirteen (c) entries; they opened five (c) entries (invoice webhooks emitted before commit, "Record as paid" dropping a kept split, a push stuck with its retries spent, mobile bulk skips without a reason, the auto-send sweep unable to fence a directly configured ERP) and one (b) step (turn the auto-send sweep on), taking the file from 136 → 129; the round gate's code review then opened one (c) entry (an invoice stuck at `sending_to_erp` when its process dies before dispatch), taking it to 130. Before that, 2026-11-15 (round PR #715, round 11) — the inspector at the approval door (§404), Merge.dev's delete-account and `/sync-status` wait (§405), NetSuite's pinned client and TBA revoke (§406) and Business Central and SYSPRO's named steps (§407) closed three (c) entries (an inspector approving afterwards, a lost-response Merge push re-created, the stored-credential ERPs silent at deletion), and the per-tenant ERP webhook order (§408) opened one (a genuine delivery acknowledged and lost while the credential store is down), taking the file from 138 → 136. Before that, 2026-11-15 (round 10) — re-matching a hand-entered inspection in its own request (§401), making the pasted vendor statement's currency required (§402) and refusing a Business Central bill that pays another vendor (§403) closed their (c) entries; §401 opened one (an inspector approving afterwards with no door refusing them) and the OAuth revoke work (§400: Sage's revoke checked against Sage's own guide, Intacct's tokens revoked at tenant deletion) opened one (the four stored-credential ERPs still silent at deletion), taking the file from 138 → 137, and the Merge.dev audit fixes (§399: the `Idempotency-Key` header and pre-create lookup, line `total_amount`, coded refusals, region, the per-tenant webhook) opened one (a lost-response Merge push re-created before Merge lists it), taking it to 138. Before that, 2026-11-15 (round PR #713, round 9) — the PO status gate (§394), Sage Intacct (§395), the two-rail split (§396), BC's own lost-read draft (§397) and NetSuite (§398) closed their entries (unissued POs, BC orphan draft, two-rail split, NetSuite PO lines) and opened the next ones (Intacct's link realm ignoring `location_id`, a found BC draft posted without its `payToVendorId` checked, the exception dialog's rail picker beside a split), taking the file from 139 → 138. Before that, 2026-11-14 (round PR #712, round 8) — Sage UK (§390), Business Central (§391), the Xero webhook and check-now button (§392, amended for the QuickBooks webhook), QuickBooks' stated cash (§393) and the bulk toasts closed their entries; they opened a (b) step (register the Xero webhook) and two (c) entries (a BC orphan draft after a lost create response, a bill paid on two rails), taking the file from 143 → 139. Before that, 2026-11-13 (round PR #709, round 7) — the currency inputs, bulk-status skip codes (§387), Sage SA port (§385), receipt SoD (§389) and Xero status sync (§386) closed their entries and opened the next ones (the expense bulk toast's English count, an approver clearing their own held row in the queue, QuickBooks recording the owed amount, no Xero webhook or on-demand button, the exception dialog without the ERP amount, old Xero connections without the payments scope, a customer who becomes a supplier), taking the file from 138 → 143. Before that, 2026-11-13 (round PR #707, payee fingerprint key) — the dedicated `FEOH_PAYEE_FINGERPRINT_KEY` (§383, amended) opened one (b) entry, adding that key to production before the first deploy of this PR, taking the file from 137 → 138. Before that, 2026-11-13 (round PR #707, round 6, payee stamp) — the payee stamp (§383, migration 0128) closed the merged-then-voided re-payment entry and opened its residual, keeping the file at 137. Before that, 2026-11-13 (round PR #707, round 6) — the bank-file panel (§382) and the coded engine refusals (§380) closed their entries; the money-path gate fixes (§379) opened two (a merged-then-voided payee re-pay, the uncoded merge and engine refusals, the latter since closed) and §380 opened one (the bulk endpoint's own skip sentences), taking the file from 136 → 137. Before that, 2026-11-13 (round PR #707, gate fixes) — the round-wide gate's fix lanes opened one (c) entry, the bank-file panel hiding Verify after a switch to processor mode, taking the file from 135 → 136. Before that, 2026-11-13 (round PR #707, rounds 4–5) — the cleared-finding fingerprint (§366), DSAR complete bundle (§369), failed-push financial lock (§370), ERP grant revoke (§371), CSV import scope and currency (§372), approval recall (§374), vendor ERP unlink (§375), GL kept links (§376), card and statement currency (§377) and coded expense submit lists (§378) closed their entries and opened the next ones (a hand-entered inspection never re-matches, the pasted vendor-statement USD default, the recall's webhook / PEPPOL / mirror / redelivery edges), taking the file from 139 → 135. Before that, 2026-11-13 (round PR #707, rounds 2–4) — the deep link (§354), company picker (§355), per-ERP vendor links (§356), bulk-done gate (§357), keyed exception descriptions (§358), SAML bridge (§359), hardcoded pages (§360), expense refusals (§361), NACHA void and verify (§362, its review moved to (b)), document lock (§363), SPA off the VM (§364), zizmor lows (§365), the uploader backfill (§367), the legacy intake claim (§368) and the vendor-merge links (§373) closed their entries and opened five (GL single-slot link, the vendor-merge residual then its unlink action, expense submit's list 422s, the failed-push financial lock), taking the file from 152 → 139. Before that, 2026-11-12 (ERP names) — storing an over-long ERP name shortened and marked, and matching vendor names case and spacing aside (decisions §353), closed two (c) entries, taking the file from 154 → 152. Before that, 2026-11-11 (python-jose → joserfc) — moving the backend's own tokens to joserfc (decisions §351) closed the (c) entry for python-jose's unpatched advisory, taking the file from 155 → 154. Before that, 2026-11-11 (supply-chain scan baseline) — fixing the zizmor and osv-scanner baseline (decisions §350) opened two (c) entries, python-jose's unpatched advisory and the `$/` local-action syntax, and one (b) entry, making the scans blocking after sign-off, taking the file from 152 → 155. Before that, 2026-10-31 (round 4, test harness) — guarding mock-DB tests against the real engine (known-issues, struck) opened two (c) entries, the deploy-script tests failing on macOS and the rename script hanging across local slots, taking the file from 149 → 151. Before that, 2026-10-31 (round 4) — the follow-ups batch closed four (c) entries (the per-org host sweep, decisions §345; the missing Generate card action, §346; `/adaptive`'s Retry; two stale payment texts), narrowed the restated-predicates entry by the invoice (§347) and expense (§348) controls, and opened four (bulk `done` with no live-claim check, mobile approve, English expense refusals, two guard gaps), keeping the file at 149. Before that, 2026-10-31 (round 3) — the follow-ups batch closed six (c) entries (the resume in-doubt retry, decisions §343; the PEPPOL / Ollama hosts, §339; localhost CORS, §338; zero-total POs, §340; the CSV near-duplicate, §341; card-generate skips, §342), narrowed the restated-predicates entry by six payments controls (§344), and opened four (the exported-run void, no Generate card action, the per-org host sweep, two stale payment-path texts), taking the file from 151 → 149. Before that, 2026-10-31 (round 2) — the follow-ups batch closed six (c) entries (the last three PO listings and the write-back sentences, decisions §332; the ERP push ignoring vendor status, §333; the SSRF re-resolution, §334; the OAuth login-CSRF, §336; the unconfirmed QuickBooks realm, §337) and opened six (zero-total POs on three adapters, sanctions false-positive adjudication, two unguarded configurable hosts, localhost CORS in production, the mobile ERP refusal, `/adaptive`'s missing Retry), keeping the file at 151; the resume/retry in-doubt entry's trigger fired (§335). Before that, 2026-10-31 — the follow-ups batch closed six (c) entries (four PO listings reading a failed read as complete, decisions §329; the unlocked run builder, §330; the hand-rolled load-error blocks; the three copied buttons; the assistant stream's 429; the English ERP reconciliation sentences, §331) and opened two (c) entries (three adapters still reading a failed PO listing as empty, and the uncatalogued QuickBooks write-back sentences), taking the file from 155 → 151. Before that, 2026-10-26 — re-keying old Merge.dev PO rows in the sync (decisions §328, later in PR #670) replaced its (c) entry with a (b) one, running that sync per Merge.dev tenant after deploy, keeping the file at 155. Before that, 2026-10-26 — refreshing a synced PO's lines (decisions §327, later in PR #670) closed its (c) entry, taking the file from 156 → 155. Before that, 2026-10-26 — refusing a cancelled PO in the matcher (decisions §326, later in PR #670) closed its (c) entry, taking the file from 157 → 156. Before that, 2026-10-26 — scoping the PO sync's re-match to the synced entity and skipping paid / done invoices (later in PR #670) closed its (c) entry, taking the file from 158 → 157. Before that, 2026-10-26 — the PR #670 branch-wide money-path review opened five (c) entries (old Merge.dev PO rows, the re-match's scope, no exit for a never-priceable PO, PO lines never refreshed, the matcher ignoring PO status), taking the file from 153 → 158. Before that, 2026-10-26 — the branch review's skipped-PO wiring for NetSuite, Business Central, Sage (ZA) and Intacct (decisions §325, later in PR #670) opened one (c) entry, their PO listings still reading a failed or capped read as complete, taking the file from 152 → 153. Before that, 2026-10-26 — showing the "re-check now matches" note on `/exceptions` and the mobile exception detail (later in PR #670) closed its (c) entry, taking the file from 153 → 152. Before that, 2026-10-26 — letting a failed received-goods read fail `/api/analytics/cfo` instead of reporting a zero GR/IR leg (later in PR #670) closed its (c) entry, taking the file from 154 → 153. Before that, 2026-10-26 — withholding a marked PO's stale total on every surface and leaving it out of budgets and accruals (decisions §323, later in PR #670) closed the (c) entry for it and its review opened one, the received-goods accrual swallowing every error into zeros, keeping the file at 153. Before that, 2026-10-26 — wiring Blackbaud FE NXT into the skipped-PO report (decisions §324) closed its (c) entry, taking the file from 155 → 154. Before that, 2026-10-26 — making the ERP PO sync's re-match hold-only (decisions §323, amended) opened two (c) entries, rendering its "re-check now matches" note and the CISO question on the next-edit auto-close, taking the file from 153 → 155. Before that, 2026-10-26 — reporting the POs an ERP adapter skips (decisions §323) opened two (c) entries, wiring Blackbaud FE NXT into that report and the stale total still shown and summed outside the match, taking the file from 151 → 153. Before that, 2026-10-26 — review of the sub-processor change notice opened one (c) entry, a notice that reaches nobody (no active administrator, or administrators the provider refused) with no procedure behind the counters, taking the file from 149 → 150. Before that, 2026-10-26 — the sub-processor change notice (decisions §321, #427) replaced its (c) entry with a narrower one, the missing privacy/DPO contact, and opened one (b) entry, turning the sweep on in production, taking the file from 148 → 149. Before that, 2026-10-22 — keeping the ERP's reported payment (decisions §319) opened one (c) entry, the ERP reconciliation sentences still English-only, taking the file from 147 → 148. Before that, 2026-10-22 — recording real QuickBooks payment shapes (decisions §318) opened three (c) entries for the walkthrough's user-visible testing gaps (fields in view, the layout-shift budget, a scripted first-customer rehearsal) and one (b) entry, the first recording, taking the file from 143 → 147. Before that, 2026-10-22 — fixing the page-change layout shifts on /invoices, /payments and /exceptions opened two (c) entries, the brand-accent flash on a cold load and the auto-layout tables re-flowing their columns, and fixing the QuickBooks bill-payment reader (decisions §317) opened one (b) entry, clearing up what the wrong reader left in production — together taking the file from 140 → 143. Before that, 2026-10-22 — closing #575, which narrowed its day-one entry to the one gap left (no public-DNS API smoke check in `vm-deploy.yml`) and kept the file at 140. Before that, 2026-10-21 — merging main (#634, #636, #638, #640) into the live-claim ERP refusal branch (§309); both sides kept, taking the file to 140. Before that, 2026-10-21 — merging main (the uptime checks, #634: one (b) and one (c) entry) into the first-client UX branch; both sides kept, taking the file to 139. Before that, 2026-10-21 — merging main (the bundle-metric change, #640, which closed the bundle-total (c) entry) into the first-client UX branch, taking the file to 137. Before that, 2026-10-21 — merging main (the `feoh_app` cutover prune, #638) into the first-client UX branch (issue #635); both sides kept, taking the file to 138. Before that, 2026-10-21 — fixing the payments-spec data leak (issue #635) opened one

**Before that:** 2026-12-26 (#914, decisions §975–§979), 156 → 156. Closed two (c) entries: the review step dated to an earlier round (§978) and the vendors merged with an undecided sanctions hit (§979), whose production run is a new (b). Narrowed the `refresh_warnings` callers to the loops, the agents, extraction, CSV import and approve-with-corrections (§975–§977). Opened one (c): a restore of approval steps audited on an attempt that is rolled back. Before that, 2026-12-24 (#910, decisions §954–§961), 157 → 156. Closed four (c) entries: the origin-less change requests on a merged duplicate's erasure (§954), the review verdict's keyer (§955), the review round with no active workflow (§956) and the workflow handed to the owner alone (§957). Rewrote four to what is left: the ECS extraction smoke (§958), the web bundle total (§959), undeclared refusals (§960) and factors enrolled before a requirement (§961). Opened three (c): the privacy page's unattributed list, the phone's label for the handover notice, and that notice going out for a leave that then failed. Before that, 2026-12-24 (#909, decisions §944–§953), 159 → 157. Closed eleven entries (approval steps nobody enforces or can read, a merged vendor's screening, scheduled reports after a departure, the controls a partner's leaver set, a re-homed partner staffer, the privacy contact and its register line, passkey use per workspace, a change of address, the queue across a deploy) and opened nine. Before that, 2026-12-24 (#905, decisions §934–§938), 154 → 153. Closed two (c) entries: the first-customer rehearsal runs from an empty database to a bill paid in QuickBooks (§938), and a white-label product name is no link in mail (§937, which opened one about names outside ASCII through SES). Merged the exchange-rate entry into the narrowed `refresh_warnings` one: the header and line saves and recurring generation ask outside before they lock (§934). Narrowed two: an administrator still cannot test a supplier's punch-out returns (§935), and only the sanctions provider is still API-only (§936). Opened one (b): apply `infra/` for the punch-out alarms. Before that, 2026-12-24 (#903, decisions §914–§923), 159 → 154. Closed fourteen (c) entries: the two approval-chain silences (§922), the three workflow levels nobody could sign or open (§921), the three on change requests moved by a vendor merge (§917), the two on a workspace removal's locks and partner clients (§923), the partner's re-send of a handover invitation (§918), the per-workspace close-readiness threshold (§919), the live rate on every close-readiness read (§920), and the recorded US-dollar figure on the phone (§915). Narrowed one: a pending 1099 filing can be checked, except with `tax1099`, whose status API is unconfirmed (§914). Opened nine (c), listed under PR #903. Before that, 2026-12-23 (#902, decisions §911–§913), 160 → 159. Closed two (c) entries: a 1099 batch the partner rejected whole can be sent again under its key (§911), and no request-body date or boolean field is loose any more. Narrowed two: Payments History offers the US-dollar figure by a server verdict and filters to the payments without one, leaving the phone (§912); an unverified punch-out return writes nothing and a buyer who has waited is told what to check, leaving an alarm on the dropped-return log line and a test return for administrators (§913). Opened one (c): a 1099 filing stored `pending` is never reconciled with the partner. Before that, 2026-12-23 (#902, decisions §908–§910), 159 → 160. Closed one (c) entry: a run says how much of it the ERP has recorded, from an outcome kept on each payment (§909). Narrowed seven: a stated US-dollar figure is checked against the FX provider's rate, leaving the second person (§908); a vendor's payments that need one are listed from its `/tax` row, leaving the History filter and the phone (§910); `/tax` shows what changed after filing, leaving corrected returns; a refused punch-out cart is stated to the buyer, leaving the unverified one; the seven adapter keys have a settings panel, leaving the choice of provider; date and boolean fields are strict but for seven; and the gated web bundle was trimmed. Opened two (c): the sub-processor register does not say Open Exchange Rates receives a rate date, and a 1099 batch the partner rejected whole cannot be sent again. Before that, the same PR (§901–§907), 158 → 159. Closed three (c) entries: a completed payment's US-dollar figure can be recorded for the 1099 (§901), now from the payment's History row (§907); the punch-out start refusals are stated in all six locales; and the `page` maximum on `/api/v1/invoices` is in the public changelog (§903). Narrowed three: Sage Accounting v3.1 pages its chart and vendor syncs, leaving the persisted walk and the confirmations against live APIs (§902); the sign-in enrolment notice no longer names this workspace as the one requiring a second factor (§904); and a change to a filed 1099 year is marked on the report, leaving the `/tax` page and corrected returns (§905). Opened four (c): the payments that still need a US-dollar figure cannot be listed; a change to a filed 1099 year cannot be filed; the recorded figure has no plausibility check or second person; and a refused punch-out cart tells the buyer nothing. Before that, 2026-12-23 (#901, decisions §897–§900), 158 → 158. Closed four (c) entries: a partner's re-send leaves a new owner's link alone for an hour (§897), the claim is offered where no owner row exists (§898), the close-readiness threshold has a currency (§899), and the late-fee and off-contract checks have substantiation rows. Opened four (c): the Pillow upgrade that ends the ImageMath ignore (§900), the handover-invitation branch of the partner re-send, a per-organisation close-readiness threshold, and a live FX call on every close-readiness read. Before that, 2026-12-22 (#899, decisions §892–§896), 161 → 158. Closed four (c) entries: a client that has signed in to an address before keeps its own password budget (§892); the frontend missing-asset alarm counts 404s under `/_app/` only (§894); the punch-out shared secret is sent only to the supplier host it was entered for (§895); and uploaders seeing the email-intake address, which §770 had already resolved. Narrowed two: the main catalogue has room again, leaving the gated total (§893), and SYSPRO, Blackbaud FE NXT and Sage Accounting (ZA) page their listings, leaving Sage Accounting v3.1 (§896). Opened one (c): the punch-out start refusals are not yet translated. Before that, the same day (#898, decisions §887–§891), 152 → 161. Closed five (c) entries: admins hear of a bounced extension email (§887), personal data in neither the export nor the erasure (§888), which vendor a moved change request was raised for (§889), sessions that name no workspace (§890) and the loose ends of the open-records hold. Opened twelve (c) and two (b). Before that, the same day (#898, decisions §882–§886), 148 → 152. Closed five (c) entries: typed text in every mail (§882), one schema for stored approval levels (§883), the lock order of invitations (§884), a signature a later level needs (§885) and the recurring anomaly check under a lock (§886). Opened nine (c). Before that, the same day (#898, decisions §877–§881), 146 → 148. Closed five (c) entries: closure and leave lock order (§877), the conflict check before a chain starts (§878), privacy requests in an export (§879), a bounced extension email (§880) and links in email free text (§881). Opened six (c) and one (b). Before that, the same day (#889, decisions §872–§876), 147 → 146. Closed six (c) entries: every workspace row a leave, an erasure or a removal needs is locked at once (§872), switching a workflow on and recalling an approval ask who is left to approve (§873), a person is emailed about an extension (§874), `auth.account.erased` is queued with the deletion (§875), and a deleted member's waiting erasure says what remains (§876). Opened five (c): a bounced extension email reads as sent, an email's free text can carry a link in a non-Latin script, a chain's conflict check misreads a level needing two before it starts, closing a workspace can deadlock with a leave, and an export leaves out privacy requests. Before that, the same day (#889, decisions §867–§871), 139 → 147. Closed one (c) entry: a person whose own erasure is deferred is told each workspace's answer date and whom to ask, and an admin can record an Art. 12(3) extension (§867). Narrowed two: assignments and approver seats go to the workspace's owner on a leave or an erasure (§868) and a failed close in another workspace is retried by a sweep (§869), leaving the person's own deletion without an admin-side counterpart; Sage Intacct (§870) and Merge.dev (§871) page their listings, leaving three adapters. Opened nine (c): a leave or an erasure takes some control-plane locks after tenant ones, a recalled approval can name only people who cannot sign it, switching a workflow on does not check its approvers, an extension is not emailed to the person, a workflow handed to an owner who enters invoices can leave theirs with no approver, signing an unrestricted early level uses up a later seat, `auth.account.erased` can be lost, an admin's delete leaves a deferral standing, and Intacct's key comparison is unconfirmed. Before that, 2026-12-20 (#889, decisions §862–§866), 141 → 139. Closed two (c) entries: a run's creator can no longer release a held payment from their own run (§862), and the edit screens grey a paid invoice's money and payee while the phone localizes the three paid-invoice refusals (§863). Narrowed three: the admin's delete has the erasure override's rule and the person's leave sends them to an admin (§864), leaving the person's own account deletion; Business Central pages both listings (§865), leaving five adapters; and admins are told of a person's own deferred erasure with the date an answer is due (§866), leaving the person-facing notice and a recorded extension. Before that, 2026-12-20 (#889, decisions §857–§861), 142 → 141. Closed two (c) entries: a delegate's approval fills an `all`-mode seat (§858), and the supplier-portal sign-in keeps the business name hidden by the operator's decision (§861). Replaced one: amount edits on an invoice that has a payment are refused (§857), leaving the edit screens that do not grey the frozen fields. Narrowed two: a deferred erasure has an audited admin override (§859), leaving the delete, the leave and the person's own deletion, and its part (2) is gone since every held kind links to its list; NetSuite pages both listings and QuickBooks' "(deleted)" look-up ignores case and spacing (§860), leaving six adapters, the persisted cursor and a sandbox check. Opened one (c) from the money-path review: a run's creator can release a held payment from their own run. Before that, 2026-12-19 (#889, decisions §852–§856), 144 → 142. Closed three (c) entries: a refused removal links its approval steps to `/invoices?steps_on=` (§852), so every kind now has a list; a re-read of an invoice that has a payment writes nothing and lands at review (§853); and a refresh withdraws an open `billing_drift` or `price_variance` row its findings no longer support (§856). Narrowed the three-decimal entry: Business Central compares its own draft's lines before posting (§854), and the advanced-search amount range names its currency on web and mobile (§855), which removes the money-input bullet. Opened one (c) from the money-path review: a person can still change the amounts of an invoice that has a payment. Before that, 2026-12-17 (#889, decisions §843–§851), 144 → 144. Closed one (c) entry: a currency set later re-rounds the stored lines the flush does not hold (§849). Opened one (c) from the second review: a re-read of an invoice that has a payment still overwrites its header amounts. Narrowed two: a refused removal now links supplier-portal logins (§847), leaving approval steps; and the three-decimal entry's ERP bullet narrows to Business Central's line-level rounding on an unlisted currency (§848, §851) and its money-input bullet to the advanced-search range (§850). Earlier the same day, 144 → 144. Closed one (c) entry: an optimizer run reads its offers' invoice status and due date in two statements (§845). Opened one from the money-path review: an invoice whose currency is set later leaves its unloaded lines at three places. Narrowed two: a refused removal now links goods receipts and quality inspections (§843), and the three-decimal entry loses its flush-hook bullet (§846) while its ERP bullet narrows to the payment write-backs (§844). Before that, 2026-12-16 (#888, decisions §835–§842), 146 → 144. Closed three (c) entries: a supplier-portal login is marked erased by `vendor_users.erased_at` (§839), a list of discount offers proves its currencies in one grouped read (§841), and the card settings panel takes the webhook signing secret and shows the per-tenant URL (§842). Opened one (c): an optimizer run still reads per offer for settlement status and due date. The three-decimal entry also lost its reporting-rollup and request-body bullets (§840). Narrowed two: the refusal-links entry tracks three kinds with no workspace-wide list after §835 split the mixed ones, and the three-decimal entry tracks what §836–§838 and §840 leave (unchecked ERP precision, the flush hook's parentless rows, the advanced-search range, outbound e-invoices). Before that, 2026-12-14 (#887, decisions §834), 147 → 146. Closed one (b) entry: the lockfile workflow's credential whose pushes retrigger CI, now the organization's lockfile-sync GitHub App token (§834). Before that, 2026-12-14 (#879, decisions §824–§833), 147 → 147. Closed seven (c) entries: the control-plane account-leak check (§828), the erased-account marker (§829), the card webhook tenant scan (§830), contract PO lines over the total and unproven vendor-wide discount currency (§831), the untimestamped relay signature (§832), and the billing-drift queue label (§833). Opened two (c): the card panel has no webhook secret or URL, and platform-program card routing (§830). Opened two (b): move card tenants to per-tenant webhook URLs (§830), and retire the v1 relay signature (§832). Opened three (c) from the round's review: a billing-drift row that outlives its findings, a query per discount offer, and portal logins still marked erased by address. Narrowed two: the three-decimal entry tracks what §824–§826 leave, and the refusal-links entry tracks four kinds after §827. Before that, 2026-12-13 (#874 round 5, decisions §820–§823), 150 → 147. Closed three (c) entries: a post-commit job cannot outlive a rollback or a close without commit (§821); the held ERP figure read is durable in Lambda extraction mode (§822); three-decimal currencies are stored to the fils (§823). Narrowed three: a refused delete or erasure now links seven of its kinds, and the entry tracks the four mixed ones (§820); the older three-decimal entry tracks what migration 0183 leaves (§823); the #864 test backfill leaves only the conftest account-leak check. Before that, 2026-12-13 (#873 round 4, decisions §815–§819), 152 → 150. Closed four (c) entries: a push that raises after adopting its bill is unwound and retried, not committed half-landed (§815); a cleared blocker's ERP figure read runs after the decision commits and the one-click reads before its locks (§816); the e-invoice buyer's city, postal code, country and email are validated company-profile fields (§817); a workspace can turn off or shorten the phone's device session (§818). Narrowed one: a refused delete or erasure now links four of its kinds to their lists, and the entry tracks the seven still count-only (§819). Opened one (c) from the round's money-path review: in Lambda extraction mode the post-commit ERP figure read may be cancelled with the handler's loop, leaving its hold's pending mark (§816); and from the round's test pass: a post-commit job queued before its session began a transaction survives that session's rollback. Before that, 2026-12-12 (#873 round 3, decisions §810–§814), 155 → 152. Closed six (c) entries: a late clearing on a cancelled card survives the invoice delete (§810); `settings.company.name` is neither read nor stored (§811); a local re-drive cannot post beside its own living job (§812); the ERP payment re-attempt reads the bill before its own locks, and `/retry-failed` decides under the invoice lock (§813); the Home exceptions-holding-a-payment figure counts only flags on a payable invoice (§814). Opened three (c): a cleared blocker's ERP re-attempt still reads under its caller's locks (§813); the e-invoice buyer reads company keys no screen writes (§811); a push that keeps its claim and then raises in its own transitions commits a half-landed success (pre-existing, found in §812's review). Before that, 2026-12-12 (#873 after merging #871, decisions §796, §807), 156 → 155. Closed one (c) entry: an idle phone gets no push (§796's device session keeps the session, and so the push registration §807 ties to it, alive for 30 days between uses). Before that, 2026-12-12 (merged main's #871 into #873, decisions §796), 155 → 156: #871 opened one (c) entry (a workspace cannot shorten or turn off device sessions). Before that, 2026-12-12 (#873 round 2 continued, decisions §805–§809), 156 → 155. Opened two more (c) from the money-path review: the ERP-reported re-attempt reads the ERP under its locks; `/retry-failed` decides its gates without the invoice lock. Closed six (c) entries: the auto-send re-drive is claimed in the transaction that decides it; the escalation sweep opens one chain conflict; notification recipients load only for a named workspace; a push registration lives only as long as its session; the phone's Home names the billed total and lists the web's to-dos; a workspace's name reaches a mail only through the filter. Opened three (c): a local-mode re-drive beside its own still-living job; an idle phone gets no push; `settings.company.name` is an unchecked second name. Before that, 2026-12-12 (#873 round 2, decisions §802–§804), 159 → 156. Closed three (c) entries: a card run no longer converges onto a card naming a voided payment; record-outside, invoice delete and the ERP payment records lock payment before invoice; the billing-drift thresholds have their own audited writer. Extended the late-clearing entry with the sized design. Before that, 2026-12-12 (#873, decisions §798–§801), 158 → 159. Closed four (c) entries: the billing-drift thresholds now have a settings panel; fake-erp's reset is scoped to a QuickBooks realm; the card webhook locks payment, invoice, card like every other card path; catalogs code GL through the one shared resolver. Opened five: four (c) (a converge onto a card still naming a voided payment; a late clearing dropped after its invoice is deleted; record-outside and invoice delete still lock invoice before payment; the thresholds save can still lose a concurrent enrichment change) and one (a) (each card processor's endpoint-disable policy). Before that, 2026-12-11 (#866 round 2, decisions §776), 171 → 172. Opened one (a) entry: the nightly live Claude contract check waits on its repository secret, and its QuickBooks half on a sandbox company. Before that, 2026-12-10 (#864, decisions §767–§768), 168 → 172. Opened four (c) entries: a second factor enrolled before a workspace began requiring one is accepted as it stands; a person can leave or delete their account as soon as what they approved is paid, and the workspace then shows no name for their rows; wrong passwords for an address stop it signing in on every workspace it belongs to; some mails still print a workspace's name as typed. Extended the deferred-erasure entry (holds another person puts on someone; finding the records behind a count), restated the first-factor entry for §768, and pruned the router-import loose end of the open-records hold (the gate now lives in `services/vendor_change_controls`). Before that, 2026-12-10 (#864, decisions §763–§766), 167 → 168. Opened one (c) entry: a shared account's e-mail address has no change route. Narrowed three (c) entries, closing none: the profile form no longer offers a rename it would be refused, so what is left is the person nobody can rename; the deferred-erasure entry names the hold no admin action clears and the best-effort close in another workspace; and the API docs now list the open-records refusals. Before that, 2026-12-10 (#864, decisions §754), 161 → 166. Closed one (c) entry: an erasure now clears delegations and ends the out-of-office alike for a sole and a shared member. Opened five (c) entries (a deferred erasure has no lapse or override; nobody is notified of a person's own deferred request; the legal pages and RoPA do not mention the deferral; loose ends of the open-records hold; the Home figure counts exceptions where the run gate counts invoices) and one (b) entry (check delegations once the release carrying migration 0178 has rolled). Before that, 2026-12-10 (#864, decisions §757–§761), 157 → 161. Opened four (c) entries: session records with no workspace are still visible to every workspace (remove the branch after the release); a first second factor is still enrolled from any session on a sole account; a passkey under the shared platform host shows its label and last use in every workspace; and someone who signs in only through an identity provider cannot rename themselves. Before that, 2026-12-10 (#864, decisions §755, §756), 157 → 157. Narrowed two (c) entries, closing neither: a push registration now outlives its session only on a phone that never registers again, and an erased sole member differs from an erased shared one only in what the erasure does with delegations. Before that, 2026-12-10 (#864, decisions §753), 158 → 157. Closed one (c) entry: a password set through a reset link is now audited in the workspace that issued the link. Before that, 2026-12-10 (#864, multi-workspace membership phases 4 and 5, decisions §717–§752), 147 → 158. Closed one (c) entry: multi-workspace membership (the switcher, the picker and the per-account vs per-membership audit are built; what each left open is its own entry now). Opened eleven (c) entries: a push registration can outlive its session; the workspace lookup cannot be sent from the phone; three-decimal currencies are stored to two decimals; an erased account is marked only by its address; the notification dispatcher's unscoped branch; a later export by id still tells an erased sole member from a shared one; personal data in neither the export nor the erasure; a forced sign-out writes a second `auth.logout` row; the end-to-end helpers' hardcoded database port; paths #864 left without a test of their own; and a password set through a reset link audited in the account's oldest workspace. Opened one (b) entry: drop the four `users` columns migration 0178 left behind. Corrected one (c) entry: the gated web bundle total has about 2.4 KB left, measured on #864 with `main` merged in. Before that, 2026-12-09 (the landing pages in all six locales, decisions §716), 147 → 147. Narrowed one (c) entry: the landing pages' copy is now catalogued in every locale, so what stays open is that the prerendered public website is English to a crawler (no locale-prefixed pages or `hreflang`), and that no native speaker has reviewed the translations. Before that, 2026-12-09 (the bundle margin after #860's trim), 147 → 147. Corrected one (c) entry: the gated web bundle total has about 2 KB left, not under 100 bytes, since #860 made /payments' run detail dialog its own chunk. Before that, 2026-12-09 (#861 portal-login deactivation, decisions §715), 147 → 147. Closed one (c) entry: a supplier-portal login could not be removed from the vendors page (removing one now deactivates it, from Portal users). Opened one (c) entry: the gated web bundle total has under 100 bytes of its budget left. Before that, 2026-12-09 (#860 the help-audit defects, decisions §712–§714), 145 → 147. Opened two (c) entries: a supplier-portal login cannot be removed from the vendors page, and the card webhook and the void / run card leg lock in opposite orders. Before that, 2026-12-09 (#858 the public website for search engines, decisions §711), 143 → 145. Closed one (b) entry: Approve / Reject from the approval email in production (the signing key shipped with v0.11.0 on 2026-12-08 and a live approval email was checked). Opened two (c) entries: the public website is English to a crawler (and the landing pages are English to everyone), and the frontend 404 alarm now counts unknown paths on the apex. Opened one (b) entry: apply the CloudFront router after the release that ships the prerendered pages, then register the site with Google and Bing. Before that, 2026-12-08 (#855 the api rolled side by side, decisions §710), 140 → 143. Opened three (c) entries: two sweep paths that are not safe on two replicas at once (the auto-send re-drive, the approval-chain conflict exception), which a deploy now runs for a minute, and in-process extraction jobs past the shutdown drain. The third such path, the ERP connection-health notices (on in production), was fixed in the same PR rather than deferred. Before that, 2026-12-08 (#852 backed ownership claims, decisions §709), 141 → 140. Closed two (c) entries: the largest main locale catalogue at its 100 KB ceiling (the /adaptive and /experiments copy moved to the settings slice; the largest main chunk is 97 KB) and an owner who keeps the `admin` role being displaceable only by their own transfer (claims can now be backed). Opened one (b) entry: set the DNS resolver and the platform-support workspace in production. Before that, 2026-12-08 (#839 round-6 fixes, decisions §703), 140 → 141. Opened one (c) entry: the largest main locale catalogue has about 130 bytes left under its 100 KB per-chunk ceiling. Before that, 2026-12-08 (#839 round-5 fixes, decisions §703), 140 → 140. Closed one (c) entry: card and ERP webhooks dropping deliveries for a suspended credential, which now defer a delivery that verifies (503) as the payment webhook does. Opened one (c) entry: an owner who keeps the `admin` role cannot be displaced except by their own transfer (#852); the single-admin partner firm's missing notice joined the out-of-band proof entry. Before that, 2026-12-08 (#839 final verification, decisions §703), 135 → 140. Opened five (c) entries: no proof that a partner-named owner is the client, a partner's re-send replacing the link a new owner is about to use (fraud round-4 N7), a former partner-path person who becomes the client's employee, card and ERP webhooks dropping deliveries for a suspended credential, and no button for a claim with no owner or a stale handover. Before that, 2026-12-07 (#839 round-3 reviews, decisions §703), 134 → 135. Opened one (c) entry: control-weakening settings are not suspended when their writer leaves. Before that, 2026-12-07 (the Android release from our API, decisions §708), 135 → 134. Closed one (c) entry: the Privacy Policy not naming GitHub for the download page and the update check, which no longer contact GitHub (the API reads the manifest), so there is nothing to name. Before that, 2026-12-07 (the Android website download, decisions §707), 134 → 135. Opened one (c) entry: the Privacy Policy does not yet name GitHub for the download page and the update check. Before that, 2026-12-07 (customer journey J01, decisions §705), 135 → 134. Closed one (c) entry: journey step 4g (J01), whose `fixme` this change lifts. Before that, 2026-12-06 (the #797 re-check, PR #824, decisions §700), 132 → 135. Opened one (c) entry, the paid date missing from Payment History, and two (b) operator steps: the production email-approval signing key and switching on mobile push (FCM). Before that, 2026-12-06 (post-deploy extraction smoke, decisions §699), 131 → 132. Opened one (c) entry: the ECS pipeline has no extraction smoke. Before that, 2026-12-06 (PR #827 merged with the customer journey suite, decisions §697), 131 → 131. Opened two (c) entries: a re-uploaded file not recognised until it is read (F05), and the amount floor approving an intake draft for the manager who edited it; closed two: journey steps 3b (F02) and 6b (F05), whose `fixme` this change lifts. Before that, 2026-12-06 (the customer journey suite, PR #831), 124 → 131. Opened seven (c) entries, one per journey step left as `test.fixme` until its fix lands (F02, F05, F06, F07, F08, F12, and J01, which the suite found). Before that, 2026-12-05 (issue #808, decisions §681), 127 → 129. Opened two (c) entries: renewal for supplier-portal sessions and for the mobile app. Before that, 2026-12-04 (rounds 64–65, PR #798, decisions §668–§677), 108 → 127. Opened 19 (c) entries for what those rounds left: Browser Back and the search hint on invoices, the uploaders' intake address and the supplier DSAR note (both security calls), verified chat identity, mobile payments and CFO notices, a run deep link, the email money fragment, a queue currency filter, remittance render concurrency, the default rail, loose request fields, undeclared refusals, the scan's 402s, mobile zero-role invites and the fallback refusal wording. Before that, 2026-12-04 (round 63, PR #798, decisions §664–§667, §678), 104 → 109. Opened five (c) entries: a mobile step-up prompt, an unaudited TOTP outage, a timestamped email-intake relay signature, the browser-binding helpers' shared home, and the unbuilt `specific` round-robin; the custom-role step-up and the shared processed-events table were opened and closed in the same round (§678, §666). Before that, 2026-12-04 (round 62, PR #798, decisions §658–§662), 100 → 104. Opened four (c) entries: the punch-out shared secret's catalog-set destination, no settings panel for the seven newly sealed keys, the ERP webhooks' own copy of the unseal budget, and `PATCH /organization` replacing a nested `compliance.sanctions` block whole. Before that, 2026-12-04 (v0.9.0 deploy), 101 → 100. Closed the (b) duplicate-pending check before migration 0160: production held one tenant with no duplicate pending vendor change requests, and 0160 applied. Before that, 2026-12-04 (round 61, PR #794, decisions §653–§657), 91 → 101. Closed the punch-out session's USD default (§657, migration 0161); opened eleven (c) entries, five from the lanes and six from the review (recording a payment's USD figure for the 1099, a failure-paused template dropping its period on resume, `generate-now`'s 500, a contract PO's lines exceeding its total, one person raising and drawing a contract cap, the unvalidated contract owner). The five from the lanes: the international-tax report's missing writer and entity scope, the recurring anomaly check's LLM call under lock, `last_period_key` moving backwards, contract create's USD default, and vendor-wide discount offers' unproven currency. Before that, 2026-12-03 (round 60, PR #794, decisions §647–§652), 84 → 91. Opened six (c) entries from the audit lanes and their review (a report mixing entities in the consolidated view, a product call; a deleted expense's receipt left in storage; the two GL-account resolvers' NULL-entity rule; a punch-out session's USD column default; a merged duplicate's bank-change request losing its origin; one close-readiness threshold read in every run's currency) and one (b), the duplicate-pending check before deploying migration 0160. Before that, 2026-12-03 (round 59, PR #794, decisions §642–§646), 89 → 84. Closed: the void holding rows' borrowed sentence (§642), an AP user's lone vendor-email change, ERP vendor sync included (§643), dunning's lost audit row (§644, migration 0158), `po_number` / `payment_method` editable after approval (§645) and the unheld void of a settled payment (§646). Before that, 2026-11-28 (round 54, PR #777, decisions §611–§617), 82 → 80. Closed: the commerce store-claim unique index (migration 0154, §613) and the conflict sentence's level quoting (§612). The invoice-door void's crash window (§611) was replaced by an entry for the sentence its holding rows borrow, and the over-bound listing entry narrowed (§614, §615). Before that, 2026-11-28 (rounds 52–53, PR #777, decisions §593–§610), 82 → 82. Closed: the orphan-bill lookup for the remaining adapters (§597–§601), an unflagged pushed bill's void (§595), the OAuth-only commerce platform (§596), the sub-processor notice that reaches nobody (§594), the commerce panel's consent outcome (§605), and the `lambda`-mode workspace closure (§609). Opened: the `/adaptive` view tabs (needs a mockup, §593), the commerce store-claim unique index (§605), the sweep-alert owner steps, moved from (c) to (b) (§604), and two from the money-path review: an invoice-door void interrupted by a crash, and the conflict sentence's level-name quoting (§595, §606). Narrowed in place: the rename-script hang (§602), the unrecorded provider subscription (§608) and the over-bound listing sync (§610). Before that, 2026-11-25 (round 51, PR #773): the viewport floor and breakpoint scale (§590, #432) closed the ad-hoc-breakpoints entry, and the absent-bucket-file fallback in `feoh_fetch_secrets` (§591, #735) opened one (c) entry (make the fetch mandatory once every VM fetches), and the stored-document cleanup (§592) closed the deleted-invoice documents entry, taking the file from 83 → 82. Before that, 2026-11-25 (round 50, PR #772): the write-back reservation and the not-ours credit void (§584), the pending-credit flag (§585) and inbound PEPPOL records (§586) closed four (c) entries; the inbound-records lane opened one (stored documents left in object storage after an invoice delete), taking the file from 86 → 83. Before that, 2026-11-25 (round 49, PR #772): the recall of a sent or routed invoice (§573), the partner capability (§574) and the discount vendor credit (§575) closed their (c) entries; the Xero shared-key adoption (§572) and the Sage orphan lookup (§576) narrowed theirs; the gate opened four (c) entries (the balance-open flag while our discount credit is pending; inbound PEPPOL records on delete; a void racing the payment write-back; an ERP-edited discount credit blocking its void), taking the file from 85 → 86. Before that, 2026-11-25 (round 48, PR #772): the pre-approval draw-down (§563), the approver rule (§564) and the overdue readings (§565) closed their (c) entries; the Xero/NetSuite orphan lookup (§566) and the Merge deleted-bill read (§567) narrowed theirs; the round-48 gate opened one (c) entry (the Xero push adopting a shared-key bill), taking the file from 87 → 85. Before that, 2026-11-25 (round 47, PR #771): the out-of-order card lapse and clearings after settlement (§554) closed their (c) entries and the orphan-bill lookup (§556) narrowed the flag-after-posting entry; the Cookie Notice review opened one (c) entry for counsel (hCaptcha and the strictly-necessary exemption), taking the file from 88 → 87. Before that, 2026-11-25 (round 46, PR #771): the lapsed card authorization (§544) and the ERP void's held row locks (§545) closed their (c) entries; Business Central (§546) narrowed the sync-back entry; the card gate opened two (c) entries (out-of-order lapse, clearings after settlement), keeping the file at 88. Before that, 2026-11-25 (round 45, PR #771): the card-leg coverage rule (§537) closed its (c) entry; NetSuite status sync (§536), the flagged-bill ERP void (§539) and the Merge read-back sweep (§540) narrowed theirs; the ERP void gate opened one (c) entry (row locks held across the ERP calls) and the card gate one (a lapsed authorization leaves the card `charged`), taking the file from 87 → 88. Before that, 2026-11-25 (round 44, PR #771): the DEK-cache exemption (§527) and the generic-route status poll (§528) narrowed the ERP webhook entry to Merge's read-back sweep; the money-path gate opened one (c) entry (an unspent run card leg counts as paid), taking the file from 86 → 87. Before that, 2026-11-25 (round 43, PR #771): the merged QuickBooks row (§524) and the /organization panel extraction (§526) closed their (c) entries; the ERP webhook limiter (§525) narrowed its entry to the recovery sweeps, taking the file from 88 → 86. Before that, 2026-11-25 (round 42, PR #771): the per-line receipt valuation (§519), the memo-offer link (§520), the call-budget re-send sweep (§521), the workspace lookup (§518), the supplier help search (§517) and the shared radio-card class (§516) closed their (c) entries; the memo-offer link opened one (b) operator check before its first run, taking the file from 93 → 88. Before that, 2026-11-25 (round 41, PR #768): the SCIM token (§510), out-of-office delegation (§511) and PO match rules (§512) panels closed the "settings with no screen" (c) entry; the delegation gate review opened one (c) entry for the operator (delegation on `parallel_mode: "all"` levels), keeping the file at 93. Before that, 2026-11-24 (round 40, PR #768): the server-side Terms / Privacy gate (§505) closed the re-prompt entry; the /vendors row re-read (§506) and the corporate-card counts endpoint closed their (c) entries; the portal help section (§508) narrowed the help entry, taking the file from 96 → 93. Before that, 2026-11-24 (round 39, PR #768): /admin/partner joined the layout-shift budget, closing that (c) entry; the portal re-prompt (§500) narrowed the acceptance entry to the server-side gate; the /organization panels (§502), the mobile Help row (§503) and the Merge.dev read side (§504) narrowed theirs, taking the file from 97 → 96. Before that, 2026-11-24 (the UI/UX round folded in from #769, PR #768): its /vendors lane opened one (c) entry (a row Verify / Reject reloads only page 1) and its gate one (a counts endpoint for corporate-card transactions), +2. Before that, 2026-11-24 (round 38, PR #768): the web and mobile accept steps (§497, §498) and the supplier-portal Privacy Policy acknowledgement (§499) narrowed the re-prompt entry; /discounts, /tax, /admin?tab=roles and /adaptive joined the layout-shift budget, narrowing that entry to /admin/partner; the portal lane opened one (c) entry for counsel (supplier terms of use) and the gate review one for the CISO (blanking a supplier's IP in retained audit rows on erasure), taking the file from 93 → 95 (97 with the UI round). Before that, 2026-11-24 (round 37, PR #768): stamping no-realm links `"mock"` (§496) closed the mock-sync (c) entry; keying Blackbaud FE NXT GL links by `account_id` (§494) narrowed the vendor-linking entry to one Sage Intacct sandbox push; signup acceptance (§495) narrowed its entry to the in-app re-prompt screen, the supplier portal and mobile; the /audit and /admin/webhooks layout work narrowed the layout-stability entry; the gate review re-opened the post-0115 mock NULL-link risk §496 had closed and added one entry for the acceptance records' retention period, taking the file from 92 → 93. Before that, 2026-11-24 (round 36, PR #768): translating the virtual-card statuses and the inspections tab's `LoadError` + Retry closed their two (c) entries; refusing a CSV vendor code more than one vendor claims (§491) and keying Sage Intacct GL links by record key (§492) narrowed the vendor-linking entry to Blackbaud FE NXT; reading ten platforms' developer terms narrowed the breach-runbook entry to the Intuit and Merge.dev channels and Sage Intacct's non-public agreement, taking the file from 94 → 92. Before that, 2026-11-22 (round 35, PR #748): the mobile suggestion Dismiss verdict closed the restated-predicates (c) entry and sizing every /payments table closed the payment-queue entry; the connected-platform breach step and the /goods-receipts layout budget narrowed their entries (the CSV vendor-code change was reverted out of the round after its money-path review); the round opened two (c) entries (virtual-card statuses untranslated, the inspections tab's toast-only load error), keeping the file at 94. Before that, 2026-11-21 (round 34, PR #748): dropping the deepmerge patch, its ignores and its guard after the advisory's withdrawal (§484) closed its (c) entry; stating the overdue population once (§485) closed the dashboard-predicate entry and opened one narrower (c) entry, the surfaces that still time "overdue" differently; the vendor ERP-link index (§486), the remaining action verdicts (§487) and the locale-sized tables each narrowed their entry, taking the file from 95 → 94 (merged after main's billing and Xero follow-up changes). Before that, 2026-11-21 (branch clean-up): two (c) entries the Xero developer terms add (a 24-hour breach notice to Xero; no record of Terms acceptance at signup), written 2026-10-20 on a branch that was never pushed, are now tracked, taking the file from 93 → 95. Before that, 2026-11-21 (plan-change price confirmation, §482): the (a) Stripe entry now also names the restricted key's Invoices: Write grant the preview needs and checking each test-mode first invoice against the confirmed figure, keeping the file at 93. Before that, 2026-11-21 (billing go-live fixes, PR #751): reworking the plan picker's radio cards found other modal dialogs that probably inherit the same stacked-label style, opening one (c) entry and taking the file from 92 → 93. Before that, 2026-11-21 (live Stripe subscriptions, §480): creating, amending and canceling the customer's Stripe subscription on a plan change closed the (c) entry for live billing having no subscription to invoice against, and the (a) Stripe entry now lists the operator configuration that remains, taking the file from 92 → 91; the money-path review of the same change opened the (c) entry for a Stripe subscription a crashed plan change left unrecorded, taking it back to 92. Before that, 2026-11-21 (v0.4.0 release): running the 0138 email-collision queries against the control plane and every production tenant (none found) and setting the repository variable `SIGNUP_ENABLED` before the release closed two (b) entries, taking the file from 95 → 93; applying the certificate canary the same day (its first run passed) closed a third, taking it to 92. Before that, 2026-11-20 (PR #738 hand-off): tracking what the round left for the operator and the next round opened two (b) entries (run the 0138 email-collision queries before deploying; apply the certificate canary) and one (c) entry (the dashboard overdue predicate written twice), taking the file from 92 → 95. Before that, 2026-11-20 (round 33, sanctions false positives): an audited adjudication of one screen result under `vendor.sanctions.adjudicate` (§477, migration 0139) closed the (c) entry for a vendor whose screen keeps returning `match` or `review`, taking the file from 93 → 92. Before that, 2026-11-20 (round 32 gate, fixed tables sized per locale): sizing the ten newer `fixed` tables to their longest locale opened the (c) entry for the six older ones still sized to English, taking the file from 92 → 93. Before that, 2026-11-20 (round 33, white-label accent per theme): deriving the brand accent shown in each theme, darkened or lightened until it clears 4.5:1 as text, and reporting both themes on `/organization` (§478) closed the (c) entry for a white-label accent that is one colour for both themes and checked as text in neither, taking the file from 93 → 92. Before that, 2026-11-20 (round 33, certificate canary): the hourly CloudWatch Synthetics canary on `api.`'s Let's Encrypt certificate (`infra/canary.tf`, paging under 14 days to expiry; built, applying it is an owner step) closed the (c) entry for nothing watching the certificates Caddy holds on the VM, taking the file from 94 → 93. Before that, 2026-11-20 (round 33, Postgres healthchecks): probing every Postgres healthcheck over TCP (`pg_isready -h 127.0.0.1` in `backend/docker-compose.yml` and CI's service containers, guarded by `backend/tests/test_postgres_healthchecks.py`) closed the (c) entry for the socket-form probe reporting the initdb server as ready, taking the file from 95 → 94. Before that, 2026-11-20 (round 32, invoice currency default): naming the currency at every fixture and seed `Invoice(...)` and dropping the model's USD constructor fallback (§476) closed the (c) entry for an omitted currency still read as USD, taking the file from 96 → 95. Before that, 2026-11-20 (round 32, mobile overdue tap-through): `GET /api/invoices?overdue=true`, filtered on `services/open_ap_due.overdue_invoice_ids`, and the mobile Overdue card opening the Invoices tab on it closed the (c) entry for the card's missing tap-through, taking the file from 97 → 96. Before that, 2026-11-20 (round 32, email case): migration 0138's unique index on `lower(email)` for `users` and `vendor_users`, refusing on a collision for the operator to resolve (§475), closed the (c) entry for addresses not case-insensitively unique in the database, taking the file from 98 → 97. Before that, 2026-11-20 (round 32, invoice PO-number index): `ix_invoices_po_number` (migration 0137) closed the (c) entry for the budget PO-relief join reading an unindexed `invoices.po_number`, taking the file from 99 → 98; its plan test pins the index shape, and no latency was measured. Before that, 2026-11-19 (round 31, currency fail-closed): requiring `currency` on `POST /api/invoices` (§473, amended) closed the (c) entry for an omitted currency booked as USD, taking the file from 100 → 99. Before that, 2026-11-19 (round 28 gate, currency unknown): the gate review of §473 closed the (c) entry for a PO flip booking USD on a currency-less PO and the (c) entry for `invoice_warning_catalog._coerce` printing USD for an unknown currency, and opened one, `POST /api/invoices` still defaulting an omitted currency to USD, taking the file from 101 → 100. Before that, 2026-11-19 (round 28, currency unknown): NULL as the unknown invoice currency (§473, migration 0136) closed the two (c) entries for a missing code read as USD and for rows already holding `""`, and opened two (the `Invoice` constructor's USD fallback kept for test fixtures, and `invoice_warning_catalog._coerce` still printing USD for an unknown currency), keeping the file at 101. Before that, 2026-11-19 (round 28): the contract currency finding `contract_currency_mismatch` (decisions §472) closed the (c) entry for a contract limit that says nothing about an invoice in another currency, or in none, taking the file from 102 → 101. Before that, 2026-11-19 (round 28, public-DNS smoke): `vm-deploy.yml`'s new `smoke` job, `deploy/smoke.sh` from the runner through public DNS, closed the (c) entry for the VM release never asking `api.` from outside and opened one (b) entry, confirming the repository variable `SIGNUP_ENABLED` it reads, keeping the file at 102. Before that, 2026-11-19 (round 27, mobile overdue): `overdue_*` / `due_soon_*` on `GET /api/dashboard`, counted by `services/open_ap_due` with the cash forecast's predicate, and the mobile Overdue card closed the missing-overdue-count (c) entry and opened its narrower residual, the card's missing tap-through, keeping the file at 102. Before that, 2026-11-19 (round 27, #728): GitHub withdrew the deepmerge advisory §352 patches around, which opened one (c) entry, deciding whether the patch, both ignores and the guard go, taking the file from 101 → 102. Before that, 2026-11-19 (round 26): the cumulative receipt-leg warning `po_billed_beyond_receipt` (§470) narrowed the pro-rata receipt-leg (c) entry to per-line valuation, keeping the file at 101. Before that, 2026-11-19 (round 26, Label in Name): rewording the seven aria-labels so each begins with, or contains, its button's visible text in every locale emptied the Label-in-Name guard's gap list and closed its (c) entry, taking the file from 102 → 101. Before that, 2026-11-19 (round 25, UI fixes): the Label-in-Name guard (`frontend/src/lib/a11y/labelInName.test.ts`) opened one (c) entry, the seven aria-labels that do not contain their button's visible text in some locale, taking the file from 101 → 102. Before that, 2026-11-19 (round 25): the cross-invoice over-billing warning `po_billed_beyond_total` (§469) closed the (c) entry for a PO flip billed again by an ordinary invoice, taking the file from 102 → 101. Before that, 2026-11-18 (round PR #736, round 24): refusing a PO flip the vendor has already invoiced (§468) opened one (c) entry, the reverse order (flip, then an ordinary invoice for the same PO), taking the file from 101 → 102. Before that, 2026-11-18 (v0.3.0 deploy, #733): the payee fingerprint key was provisioned and v0.3.0 deployed with it, closing one (b) entry and taking the file from 102 → 101. Before that, 2026-11-18 (round 21, mobile dashboard): moving `admin_users`, `inspections`, `workflows`, `vendors`, `org_settings` and `adaptive` onto the shared `LoadErrorState` closed one (c) entry, taking the file from 103 → 102. Before that, 2026-11-18 (round PR #732, round 20, UI/UX): fixed column widths on /payments, /purchase-orders and /gl-accounts closed one (c) entry and the table-driven layout-shift budget narrowed another to the unmeasured pages; the dashboard greeting and the above-the-fold spec closed two; the mobile dashboard pass opened two (the six hand-rolled mobile error blocks, the missing overdue count), taking the file from 104 → 103. Before that, 2026-11-18 (round PR #732, round 19): coded bulk-status skips and the email-OTP miss (§465), the in-app reset for an unopenable credential block and the mobile goods-receipt screen closed three (c) entries; the approval-currency fix (§466) opened one (a contract cap that raises no warning on a currency-less or other-currency invoice), taking the file from 106 → 104. Before that, 2026-11-18 (round PR #732, round 18): dropping a payment or card key on a provider switch (§464) closed one (c) entry and narrowed the unopenable-credentials entry to its missing button; the pre-paint white-label accent (§463) closed one; the admin "sign out everywhere" action narrowed the settings-without-a-screen entry, taking the file from 108 → 106. Before that, 2026-11-18 (round PR #732, round 17): the e2e teardown of payment runs and vendors closed one (c) entry; the coded payment-run and MFA refusals (§461) narrowed the English-refusals entry to the bulk-status skips, and the PATCH currency refusal (§460) narrowed the blank-currency entry to rows already blank; the ERP currency gate (§462) and the dedicated card skip closed findings of the round-16 review, taking the file from 109 → 108. Before that, 2026-11-18 (round PR #732, round 16): the run builder's `currency_unknown` refusal (§457), the detached employee forgot-password and the closure's supplier links and the TOTP test secrets (§456), `--resend-link` (§454), the recurring skip badge (§455) and the split warning's unknown invoice currency (§458) closed seven (c) entries; the run refusal opened one (the invoice PATCH still writing `""` for no currency), taking the file from 115 → 109. Before that, 2026-11-18 (round PR #731, round 15): the backfill's matching-only re-check (§446), mobile ERP prefill and split one-click (§448), supplier forgot-password (§451) and the tenant tooling's set-password link (§452) closed four (c) entries; the round opened seven (a blank currency read as USD by the run builder, the employee forgot-password timing, supplier links left at closure, no `--resend-link`, the recurring skip badge, the pyotp test secret, the blank currency in the split warning), taking the file from 112 → 115. Before that, 2026-11-17 (round PR #731, round 14): the latest payment schedule (§435), the PO currency backfill (§436), the split matched against its legs (§437), the browser OAuth connect (§438), mobile record-only (§439), overdue AP in the forecast (§440), the requisition budget picker (§441), the recurring GL re-check (§442), set-password links (§443) and sealed BYOK keys and OIDC secret (§444) closed eleven (c) entries; they opened four (a supplier forgot-password, mobile record-only's remaining gaps, the backfill's full warning refresh, the tenant tooling's temporary password), taking the file from 119 → 112. Before that, 2026-11-15 (round PR #717, round 13): the queue record booking a kept split only through its row (§426), invoice webhooks sent after commit (§427), the stranded and spent ERP push plus the `configured_at` fence (§428), mobile approve on the server verdict and bulk skip reasons (§429), the mobile ERP refusal, portable deploy scripts, the balanced NACHA offset (§432), the split PO links (§433) and the expense creator (§434) closed twelve (c) entries; the split links opened one (a warning refresh re-raising a split's `no_po` hold), taking the file from 130 → 119. Before that, 2026-11-15 (round PR #716, round 12) — the ERP push re-checking `sending_to_erp` (§410), the auto-send recovery sweep (§411), Intacct's location in the link realm (§412), the exception dialog's ERP amount and split (§413), the recall webhook event (§414, amended by §421), Xero's scope gap and contact search (§415), a new vendor opening its detail (§416), the ERP webhook matching by document id (§417), bulk approve held to review (§418), the outbound-host guard resolving imports (§419) and the approver refused on the queue (§420) closed thirteen (c) entries; they opened five (c) entries (invoice webhooks emitted before commit, "Record as paid" dropping a kept split, a push stuck with its retries spent, mobile bulk skips without a reason, the auto-send sweep unable to fence a directly configured ERP) and one (b) step (turn the auto-send sweep on), taking the file from 136 → 129; the round gate's code review then opened one (c) entry (an invoice stuck at `sending_to_erp` when its process dies before dispatch), taking it to 130. Before that, 2026-11-15 (round PR #715, round 11) — the inspector at the approval door (§404), Merge.dev's delete-account and `/sync-status` wait (§405), NetSuite's pinned client and TBA revoke (§406) and Business Central and SYSPRO's named steps (§407) closed three (c) entries (an inspector approving afterwards, a lost-response Merge push re-created, the stored-credential ERPs silent at deletion), and the per-tenant ERP webhook order (§408) opened one (a genuine delivery acknowledged and lost while the credential store is down), taking the file from 138 → 136. Before that, 2026-11-15 (round 10) — re-matching a hand-entered inspection in its own request (§401), making the pasted vendor statement's currency required (§402) and refusing a Business Central bill that pays another vendor (§403) closed their (c) entries; §401 opened one (an inspector approving afterwards with no door refusing them) and the OAuth revoke work (§400: Sage's revoke checked against Sage's own guide, Intacct's tokens revoked at tenant deletion) opened one (the four stored-credential ERPs still silent at deletion), taking the file from 138 → 137, and the Merge.dev audit fixes (§399: the `Idempotency-Key` header and pre-create lookup, line `total_amount`, coded refusals, region, the per-tenant webhook) opened one (a lost-response Merge push re-created before Merge lists it), taking it to 138. Before that, 2026-11-15 (round PR #713, round 9) — the PO status gate (§394), Sage Intacct (§395), the two-rail split (§396), BC's own lost-read draft (§397) and NetSuite (§398) closed their entries (unissued POs, BC orphan draft, two-rail split, NetSuite PO lines) and opened the next ones (Intacct's link realm ignoring `location_id`, a found BC draft posted without its `payToVendorId` checked, the exception dialog's rail picker beside a split), taking the file from 139 → 138. Before that, 2026-11-14 (round PR #712, round 8) — Sage UK (§390), Business Central (§391), the Xero webhook and check-now button (§392, amended for the QuickBooks webhook), QuickBooks' stated cash (§393) and the bulk toasts closed their entries; they opened a (b) step (register the Xero webhook) and two (c) entries (a BC orphan draft after a lost create response, a bill paid on two rails), taking the file from 143 → 139. Before that, 2026-11-13 (round PR #709, round 7) — the currency inputs, bulk-status skip codes (§387), Sage SA port (§385), receipt SoD (§389) and Xero status sync (§386) closed their entries and opened the next ones (the expense bulk toast's English count, an approver clearing their own held row in the queue, QuickBooks recording the owed amount, no Xero webhook or on-demand button, the exception dialog without the ERP amount, old Xero connections without the payments scope, a customer who becomes a supplier), taking the file from 138 → 143. Before that, 2026-11-13 (round PR #707, payee fingerprint key) — the dedicated `FEOH_PAYEE_FINGERPRINT_KEY` (§383, amended) opened one (b) entry, adding that key to production before the first deploy of this PR, taking the file from 137 → 138. Before that, 2026-11-13 (round PR #707, round 6, payee stamp) — the payee stamp (§383, migration 0128) closed the merged-then-voided re-payment entry and opened its residual, keeping the file at 137. Before that, 2026-11-13 (round PR #707, round 6) — the bank-file panel (§382) and the coded engine refusals (§380) closed their entries; the money-path gate fixes (§379) opened two (a merged-then-voided payee re-pay, the uncoded merge and engine refusals, the latter since closed) and §380 opened one (the bulk endpoint's own skip sentences), taking the file from 136 → 137. Before that, 2026-11-13 (round PR #707, gate fixes) — the round-wide gate's fix lanes opened one (c) entry, the bank-file panel hiding Verify after a switch to processor mode, taking the file from 135 → 136. Before that, 2026-11-13 (round PR #707, rounds 4–5) — the cleared-finding fingerprint (§366), DSAR complete bundle (§369), failed-push financial lock (§370), ERP grant revoke (§371), CSV import scope and currency (§372), approval recall (§374), vendor ERP unlink (§375), GL kept links (§376), card and statement currency (§377) and coded expense submit lists (§378) closed their entries and opened the next ones (a hand-entered inspection never re-matches, the pasted vendor-statement USD default, the recall's webhook / PEPPOL / mirror / redelivery edges), taking the file from 139 → 135. Before that, 2026-11-13 (round PR #707, rounds 2–4) — the deep link (§354), company picker (§355), per-ERP vendor links (§356), bulk-done gate (§357), keyed exception descriptions (§358), SAML bridge (§359), hardcoded pages (§360), expense refusals (§361), NACHA void and verify (§362, its review moved to (b)), document lock (§363), SPA off the VM (§364), zizmor lows (§365), the uploader backfill (§367), the legacy intake claim (§368) and the vendor-merge links (§373) closed their entries and opened five (GL single-slot link, the vendor-merge residual then its unlink action, expense submit's list 422s, the failed-push financial lock), taking the file from 152 → 139. Before that, 2026-11-12 (ERP names) — storing an over-long ERP name shortened and marked, and matching vendor names case and spacing aside (decisions §353), closed two (c) entries, taking the file from 154 → 152. Before that, 2026-11-11 (python-jose → joserfc) — moving the backend's own tokens to joserfc (decisions §351) closed the (c) entry for python-jose's unpatched advisory, taking the file from 155 → 154. Before that, 2026-11-11 (supply-chain scan baseline) — fixing the zizmor and osv-scanner baseline (decisions §350) opened two (c) entries, python-jose's unpatched advisory and the `$/` local-action syntax, and one (b) entry, making the scans blocking after sign-off, taking the file from 152 → 155. Before that, 2026-10-31 (round 4, test harness) — guarding mock-DB tests against the real engine (known-issues, struck) opened two (c) entries, the deploy-script tests failing on macOS and the rename script hanging across local slots, taking the file from 149 → 151. Before that, 2026-10-31 (round 4) — the follow-ups batch closed four (c) entries (the per-org host sweep, decisions §345; the missing Generate card action, §346; `/adaptive`'s Retry; two stale payment texts), narrowed the restated-predicates entry by the invoice (§347) and expense (§348) controls, and opened four (bulk `done` with no live-claim check, mobile approve, English expense refusals, two guard gaps), keeping the file at 149. Before that, 2026-10-31 (round 3) — the follow-ups batch closed six (c) entries (the resume in-doubt retry, decisions §343; the PEPPOL / Ollama hosts, §339; localhost CORS, §338; zero-total POs, §340; the CSV near-duplicate, §341; card-generate skips, §342), narrowed the restated-predicates entry by six payments controls (§344), and opened four (the exported-run void, no Generate card action, the per-org host sweep, two stale payment-path texts), taking the file from 151 → 149. Before that, 2026-10-31 (round 2) — the follow-ups batch closed six (c) entries (the last three PO listings and the write-back sentences, decisions §332; the ERP push ignoring vendor status, §333; the SSRF re-resolution, §334; the OAuth login-CSRF, §336; the unconfirmed QuickBooks realm, §337) and opened six (zero-total POs on three adapters, sanctions false-positive adjudication, two unguarded configurable hosts, localhost CORS in production, the mobile ERP refusal, `/adaptive`'s missing Retry), keeping the file at 151; the resume/retry in-doubt entry's trigger fired (§335). Before that, 2026-10-31 — the follow-ups batch closed six (c) entries (four PO listings reading a failed read as complete, decisions §329; the unlocked run builder, §330; the hand-rolled load-error blocks; the three copied buttons; the assistant stream's 429; the English ERP reconciliation sentences, §331) and opened two (c) entries (three adapters still reading a failed PO listing as empty, and the uncatalogued QuickBooks write-back sentences), taking the file from 155 → 151. Before that, 2026-10-26 — re-keying old Merge.dev PO rows in the sync (decisions §328, later in PR #670) replaced its (c) entry with a (b) one, running that sync per Merge.dev tenant after deploy, keeping the file at 155. Before that, 2026-10-26 — refreshing a synced PO's lines (decisions §327, later in PR #670) closed its (c) entry, taking the file from 156 → 155. Before that, 2026-10-26 — refusing a cancelled PO in the matcher (decisions §326, later in PR #670) closed its (c) entry, taking the file from 157 → 156. Before that, 2026-10-26 — scoping the PO sync's re-match to the synced entity and skipping paid / done invoices (later in PR #670) closed its (c) entry, taking the file from 158 → 157. Before that, 2026-10-26 — the PR #670 branch-wide money-path review opened five (c) entries (old Merge.dev PO rows, the re-match's scope, no exit for a never-priceable PO, PO lines never refreshed, the matcher ignoring PO status), taking the file from 153 → 158. Before that, 2026-10-26 — the branch review's skipped-PO wiring for NetSuite, Business Central, Sage (ZA) and Intacct (decisions §325, later in PR #670) opened one (c) entry, their PO listings still reading a failed or capped read as complete, taking the file from 152 → 153. Before that, 2026-10-26 — showing the "re-check now matches" note on `/exceptions` and the mobile exception detail (later in PR #670) closed its (c) entry, taking the file from 153 → 152. Before that, 2026-10-26 — letting a failed received-goods read fail `/api/analytics/cfo` instead of reporting a zero GR/IR leg (later in PR #670) closed its (c) entry, taking the file from 154 → 153. Before that, 2026-10-26 — withholding a marked PO's stale total on every surface and leaving it out of budgets and accruals (decisions §323, later in PR #670) closed the (c) entry for it and its review opened one, the received-goods accrual swallowing every error into zeros, keeping the file at 153. Before that, 2026-10-26 — wiring Blackbaud FE NXT into the skipped-PO report (decisions §324) closed its (c) entry, taking the file from 155 → 154. Before that, 2026-10-26 — making the ERP PO sync's re-match hold-only (decisions §323, amended) opened two (c) entries, rendering its "re-check now matches" note and the CISO question on the next-edit auto-close, taking the file from 153 → 155. Before that, 2026-10-26 — reporting the POs an ERP adapter skips (decisions §323) opened two (c) entries, wiring Blackbaud FE NXT into that report and the stale total still shown and summed outside the match, taking the file from 151 → 153. Before that, 2026-10-26 — review of the sub-processor change notice opened one (c) entry, a notice that reaches nobody (no active administrator, or administrators the provider refused) with no procedure behind the counters, taking the file from 149 → 150. Before that, 2026-10-26 — the sub-processor change notice (decisions §321, #427) replaced its (c) entry with a narrower one, the missing privacy/DPO contact, and opened one (b) entry, turning the sweep on in production, taking the file from 148 → 149. Before that, 2026-10-22 — keeping the ERP's reported payment (decisions §319) opened one (c) entry, the ERP reconciliation sentences still English-only, taking the file from 147 → 148. Before that, 2026-10-22 — recording real QuickBooks payment shapes (decisions §318) opened three (c) entries for the walkthrough's user-visible testing gaps (fields in view, the layout-shift budget, a scripted first-customer rehearsal) and one (b) entry, the first recording, taking the file from 143 → 147. Before that, 2026-10-22 — fixing the page-change layout shifts on /invoices, /payments and /exceptions opened two (c) entries, the brand-accent flash on a cold load and the auto-layout tables re-flowing their columns, and fixing the QuickBooks bill-payment reader (decisions §317) opened one (b) entry, clearing up what the wrong reader left in production — together taking the file from 140 → 143. Before that, 2026-10-22 — closing #575, which narrowed its day-one entry to the one gap left (no public-DNS API smoke check in `vm-deploy.yml`) and kept the file at 140. Before that, 2026-10-21 — merging main (#634, #636, #638, #640) into the live-claim ERP refusal branch (§309); both sides kept, taking the file to 140. Before that, 2026-10-21 — merging main (the uptime checks, #634: one (b) and one (c) entry) into the first-client UX branch; both sides kept, taking the file to 139. Before that, 2026-10-21 — merging main (the bundle-metric change, #640, which closed the bundle-total (c) entry) into the first-client UX branch, taking the file to 137. Before that, 2026-10-21 — merging main (the `feoh_app` cutover prune, #638) into the first-client UX branch (issue #635); both sides kept, taking the file to 138. Before that, 2026-10-21 — fixing the payments-spec data leak (issue #635) opened one

**Before that:** 2026-12-25 (#912, decisions §967–§969), 158 → 157. Closed three (c) entries this same PR had opened: the import's vendor rows (§967), the phone's offline list footer and the payment tests' list shape (§968). Narrowed one to what is left: an address SES cannot take is still accepted when saved (§969). Opened two (c): other loops that send an audit message per row, and the phone's list parser reading a list under any name. Before that, 2026-12-25 (#912, decisions §964–§966), 156 → 158. Closed four (c) entries: a sender name outside ASCII through SES (§964), the phone's payment history past its first page (§965), an import's audit messages sent one at a time (§966) and the requisition guide's silence on resuming a punch-out. Opened one (b), a real send through SES, and five (c): addresses outside ASCII through SES, the import's vendor rows, a queued audit message outliving its change, the phone payment tests' list shape, and the phone's offline list footer. Before that, 2026-12-24 (#910, decisions §954–§961), 157 → 156. Closed four (c) entries: the origin-less change requests on a merged duplicate's erasure (§954), the review verdict's keyer (§955), the review round with no active workflow (§956) and the workflow handed to the owner alone (§957). Rewrote four to what is left: the ECS extraction smoke (§958), the web bundle total (§959), undeclared refusals (§960) and factors enrolled before a requirement (§961). Opened three (c): the privacy page's unattributed list, the phone's label for the handover notice, and that notice going out for a leave that then failed. Before that, 2026-12-24 (#909, decisions §944–§953), 159 → 157. Closed eleven entries (approval steps nobody enforces or can read, a merged vendor's screening, scheduled reports after a departure, the controls a partner's leaver set, a re-homed partner staffer, the privacy contact and its register line, passkey use per workspace, a change of address, the queue across a deploy) and opened nine. Before that, 2026-12-24 (#905, decisions §934–§938), 154 → 153. Closed two (c) entries: the first-customer rehearsal runs from an empty database to a bill paid in QuickBooks (§938), and a white-label product name is no link in mail (§937, which opened one about names outside ASCII through SES). Merged the exchange-rate entry into the narrowed `refresh_warnings` one: the header and line saves and recurring generation ask outside before they lock (§934). Narrowed two: an administrator still cannot test a supplier's punch-out returns (§935), and only the sanctions provider is still API-only (§936). Opened one (b): apply `infra/` for the punch-out alarms. Before that, 2026-12-24 (#903, decisions §914–§923), 159 → 154. Closed fourteen (c) entries: the two approval-chain silences (§922), the three workflow levels nobody could sign or open (§921), the three on change requests moved by a vendor merge (§917), the two on a workspace removal's locks and partner clients (§923), the partner's re-send of a handover invitation (§918), the per-workspace close-readiness threshold (§919), the live rate on every close-readiness read (§920), and the recorded US-dollar figure on the phone (§915). Narrowed one: a pending 1099 filing can be checked, except with `tax1099`, whose status API is unconfirmed (§914). Opened nine (c), listed under PR #903. Before that, 2026-12-23 (#902, decisions §911–§913), 160 → 159. Closed two (c) entries: a 1099 batch the partner rejected whole can be sent again under its key (§911), and no request-body date or boolean field is loose any more. Narrowed two: Payments History offers the US-dollar figure by a server verdict and filters to the payments without one, leaving the phone (§912); an unverified punch-out return writes nothing and a buyer who has waited is told what to check, leaving an alarm on the dropped-return log line and a test return for administrators (§913). Opened one (c): a 1099 filing stored `pending` is never reconciled with the partner. Before that, 2026-12-23 (#902, decisions §908–§910), 159 → 160. Closed one (c) entry: a run says how much of it the ERP has recorded, from an outcome kept on each payment (§909). Narrowed seven: a stated US-dollar figure is checked against the FX provider's rate, leaving the second person (§908); a vendor's payments that need one are listed from its `/tax` row, leaving the History filter and the phone (§910); `/tax` shows what changed after filing, leaving corrected returns; a refused punch-out cart is stated to the buyer, leaving the unverified one; the seven adapter keys have a settings panel, leaving the choice of provider; date and boolean fields are strict but for seven; and the gated web bundle was trimmed. Opened two (c): the sub-processor register does not say Open Exchange Rates receives a rate date, and a 1099 batch the partner rejected whole cannot be sent again. Before that, the same PR (§901–§907), 158 → 159. Closed three (c) entries: a completed payment's US-dollar figure can be recorded for the 1099 (§901), now from the payment's History row (§907); the punch-out start refusals are stated in all six locales; and the `page` maximum on `/api/v1/invoices` is in the public changelog (§903). Narrowed three: Sage Accounting v3.1 pages its chart and vendor syncs, leaving the persisted walk and the confirmations against live APIs (§902); the sign-in enrolment notice no longer names this workspace as the one requiring a second factor (§904); and a change to a filed 1099 year is marked on the report, leaving the `/tax` page and corrected returns (§905). Opened four (c): the payments that still need a US-dollar figure cannot be listed; a change to a filed 1099 year cannot be filed; the recorded figure has no plausibility check or second person; and a refused punch-out cart tells the buyer nothing. Before that, 2026-12-23 (#901, decisions §897–§900), 158 → 158. Closed four (c) entries: a partner's re-send leaves a new owner's link alone for an hour (§897), the claim is offered where no owner row exists (§898), the close-readiness threshold has a currency (§899), and the late-fee and off-contract checks have substantiation rows. Opened four (c): the Pillow upgrade that ends the ImageMath ignore (§900), the handover-invitation branch of the partner re-send, a per-organisation close-readiness threshold, and a live FX call on every close-readiness read. Before that, 2026-12-22 (#899, decisions §892–§896), 161 → 158. Closed four (c) entries: a client that has signed in to an address before keeps its own password budget (§892); the frontend missing-asset alarm counts 404s under `/_app/` only (§894); the punch-out shared secret is sent only to the supplier host it was entered for (§895); and uploaders seeing the email-intake address, which §770 had already resolved. Narrowed two: the main catalogue has room again, leaving the gated total (§893), and SYSPRO, Blackbaud FE NXT and Sage Accounting (ZA) page their listings, leaving Sage Accounting v3.1 (§896). Opened one (c): the punch-out start refusals are not yet translated. Before that, the same day (#898, decisions §887–§891), 152 → 161. Closed five (c) entries: admins hear of a bounced extension email (§887), personal data in neither the export nor the erasure (§888), which vendor a moved change request was raised for (§889), sessions that name no workspace (§890) and the loose ends of the open-records hold. Opened twelve (c) and two (b). Before that, the same day (#898, decisions §882–§886), 148 → 152. Closed five (c) entries: typed text in every mail (§882), one schema for stored approval levels (§883), the lock order of invitations (§884), a signature a later level needs (§885) and the recurring anomaly check under a lock (§886). Opened nine (c). Before that, the same day (#898, decisions §877–§881), 146 → 148. Closed five (c) entries: closure and leave lock order (§877), the conflict check before a chain starts (§878), privacy requests in an export (§879), a bounced extension email (§880) and links in email free text (§881). Opened six (c) and one (b). Before that, the same day (#889, decisions §872–§876), 147 → 146. Closed six (c) entries: every workspace row a leave, an erasure or a removal needs is locked at once (§872), switching a workflow on and recalling an approval ask who is left to approve (§873), a person is emailed about an extension (§874), `auth.account.erased` is queued with the deletion (§875), and a deleted member's waiting erasure says what remains (§876). Opened five (c): a bounced extension email reads as sent, an email's free text can carry a link in a non-Latin script, a chain's conflict check misreads a level needing two before it starts, closing a workspace can deadlock with a leave, and an export leaves out privacy requests. Before that, the same day (#889, decisions §867–§871), 139 → 147. Closed one (c) entry: a person whose own erasure is deferred is told each workspace's answer date and whom to ask, and an admin can record an Art. 12(3) extension (§867). Narrowed two: assignments and approver seats go to the workspace's owner on a leave or an erasure (§868) and a failed close in another workspace is retried by a sweep (§869), leaving the person's own deletion without an admin-side counterpart; Sage Intacct (§870) and Merge.dev (§871) page their listings, leaving three adapters. Opened nine (c): a leave or an erasure takes some control-plane locks after tenant ones, a recalled approval can name only people who cannot sign it, switching a workflow on does not check its approvers, an extension is not emailed to the person, a workflow handed to an owner who enters invoices can leave theirs with no approver, signing an unrestricted early level uses up a later seat, `auth.account.erased` can be lost, an admin's delete leaves a deferral standing, and Intacct's key comparison is unconfirmed. Before that, 2026-12-20 (#889, decisions §862–§866), 141 → 139. Closed two (c) entries: a run's creator can no longer release a held payment from their own run (§862), and the edit screens grey a paid invoice's money and payee while the phone localizes the three paid-invoice refusals (§863). Narrowed three: the admin's delete has the erasure override's rule and the person's leave sends them to an admin (§864), leaving the person's own account deletion; Business Central pages both listings (§865), leaving five adapters; and admins are told of a person's own deferred erasure with the date an answer is due (§866), leaving the person-facing notice and a recorded extension. Before that, 2026-12-20 (#889, decisions §857–§861), 142 → 141. Closed two (c) entries: a delegate's approval fills an `all`-mode seat (§858), and the supplier-portal sign-in keeps the business name hidden by the operator's decision (§861). Replaced one: amount edits on an invoice that has a payment are refused (§857), leaving the edit screens that do not grey the frozen fields. Narrowed two: a deferred erasure has an audited admin override (§859), leaving the delete, the leave and the person's own deletion, and its part (2) is gone since every held kind links to its list; NetSuite pages both listings and QuickBooks' "(deleted)" look-up ignores case and spacing (§860), leaving six adapters, the persisted cursor and a sandbox check. Opened one (c) from the money-path review: a run's creator can release a held payment from their own run. Before that, 2026-12-19 (#889, decisions §852–§856), 144 → 142. Closed three (c) entries: a refused removal links its approval steps to `/invoices?steps_on=` (§852), so every kind now has a list; a re-read of an invoice that has a payment writes nothing and lands at review (§853); and a refresh withdraws an open `billing_drift` or `price_variance` row its findings no longer support (§856). Narrowed the three-decimal entry: Business Central compares its own draft's lines before posting (§854), and the advanced-search amount range names its currency on web and mobile (§855), which removes the money-input bullet. Opened one (c) from the money-path review: a person can still change the amounts of an invoice that has a payment. Before that, 2026-12-17 (#889, decisions §843–§851), 144 → 144. Closed one (c) entry: a currency set later re-rounds the stored lines the flush does not hold (§849). Opened one (c) from the second review: a re-read of an invoice that has a payment still overwrites its header amounts. Narrowed two: a refused removal now links supplier-portal logins (§847), leaving approval steps; and the three-decimal entry's ERP bullet narrows to Business Central's line-level rounding on an unlisted currency (§848, §851) and its money-input bullet to the advanced-search range (§850). Earlier the same day, 144 → 144. Closed one (c) entry: an optimizer run reads its offers' invoice status and due date in two statements (§845). Opened one from the money-path review: an invoice whose currency is set later leaves its unloaded lines at three places. Narrowed two: a refused removal now links goods receipts and quality inspections (§843), and the three-decimal entry loses its flush-hook bullet (§846) while its ERP bullet narrows to the payment write-backs (§844). Before that, 2026-12-16 (#888, decisions §835–§842), 146 → 144. Closed three (c) entries: a supplier-portal login is marked erased by `vendor_users.erased_at` (§839), a list of discount offers proves its currencies in one grouped read (§841), and the card settings panel takes the webhook signing secret and shows the per-tenant URL (§842). Opened one (c): an optimizer run still reads per offer for settlement status and due date. The three-decimal entry also lost its reporting-rollup and request-body bullets (§840). Narrowed two: the refusal-links entry tracks three kinds with no workspace-wide list after §835 split the mixed ones, and the three-decimal entry tracks what §836–§838 and §840 leave (unchecked ERP precision, the flush hook's parentless rows, the advanced-search range, outbound e-invoices). Before that, 2026-12-14 (#887, decisions §834), 147 → 146. Closed one (b) entry: the lockfile workflow's credential whose pushes retrigger CI, now the organization's lockfile-sync GitHub App token (§834). Before that, 2026-12-14 (#879, decisions §824–§833), 147 → 147. Closed seven (c) entries: the control-plane account-leak check (§828), the erased-account marker (§829), the card webhook tenant scan (§830), contract PO lines over the total and unproven vendor-wide discount currency (§831), the untimestamped relay signature (§832), and the billing-drift queue label (§833). Opened two (c): the card panel has no webhook secret or URL, and platform-program card routing (§830). Opened two (b): move card tenants to per-tenant webhook URLs (§830), and retire the v1 relay signature (§832). Opened three (c) from the round's review: a billing-drift row that outlives its findings, a query per discount offer, and portal logins still marked erased by address. Narrowed two: the three-decimal entry tracks what §824–§826 leave, and the refusal-links entry tracks four kinds after §827. Before that, 2026-12-13 (#874 round 5, decisions §820–§823), 150 → 147. Closed three (c) entries: a post-commit job cannot outlive a rollback or a close without commit (§821); the held ERP figure read is durable in Lambda extraction mode (§822); three-decimal currencies are stored to the fils (§823). Narrowed three: a refused delete or erasure now links seven of its kinds, and the entry tracks the four mixed ones (§820); the older three-decimal entry tracks what migration 0183 leaves (§823); the #864 test backfill leaves only the conftest account-leak check. Before that, 2026-12-13 (#873 round 4, decisions §815–§819), 152 → 150. Closed four (c) entries: a push that raises after adopting its bill is unwound and retried, not committed half-landed (§815); a cleared blocker's ERP figure read runs after the decision commits and the one-click reads before its locks (§816); the e-invoice buyer's city, postal code, country and email are validated company-profile fields (§817); a workspace can turn off or shorten the phone's device session (§818). Narrowed one: a refused delete or erasure now links four of its kinds to their lists, and the entry tracks the seven still count-only (§819). Opened one (c) from the round's money-path review: in Lambda extraction mode the post-commit ERP figure read may be cancelled with the handler's loop, leaving its hold's pending mark (§816); and from the round's test pass: a post-commit job queued before its session began a transaction survives that session's rollback. Before that, 2026-12-12 (#873 round 3, decisions §810–§814), 155 → 152. Closed six (c) entries: a late clearing on a cancelled card survives the invoice delete (§810); `settings.company.name` is neither read nor stored (§811); a local re-drive cannot post beside its own living job (§812); the ERP payment re-attempt reads the bill before its own locks, and `/retry-failed` decides under the invoice lock (§813); the Home exceptions-holding-a-payment figure counts only flags on a payable invoice (§814). Opened three (c): a cleared blocker's ERP re-attempt still reads under its caller's locks (§813); the e-invoice buyer reads company keys no screen writes (§811); a push that keeps its claim and then raises in its own transitions commits a half-landed success (pre-existing, found in §812's review). Before that, 2026-12-12 (#873 after merging #871, decisions §796, §807), 156 → 155. Closed one (c) entry: an idle phone gets no push (§796's device session keeps the session, and so the push registration §807 ties to it, alive for 30 days between uses). Before that, 2026-12-12 (merged main's #871 into #873, decisions §796), 155 → 156: #871 opened one (c) entry (a workspace cannot shorten or turn off device sessions). Before that, 2026-12-12 (#873 round 2 continued, decisions §805–§809), 156 → 155. Opened two more (c) from the money-path review: the ERP-reported re-attempt reads the ERP under its locks; `/retry-failed` decides its gates without the invoice lock. Closed six (c) entries: the auto-send re-drive is claimed in the transaction that decides it; the escalation sweep opens one chain conflict; notification recipients load only for a named workspace; a push registration lives only as long as its session; the phone's Home names the billed total and lists the web's to-dos; a workspace's name reaches a mail only through the filter. Opened three (c): a local-mode re-drive beside its own still-living job; an idle phone gets no push; `settings.company.name` is an unchecked second name. Before that, 2026-12-12 (#873 round 2, decisions §802–§804), 159 → 156. Closed three (c) entries: a card run no longer converges onto a card naming a voided payment; record-outside, invoice delete and the ERP payment records lock payment before invoice; the billing-drift thresholds have their own audited writer. Extended the late-clearing entry with the sized design. Before that, 2026-12-12 (#873, decisions §798–§801), 158 → 159. Closed four (c) entries: the billing-drift thresholds now have a settings panel; fake-erp's reset is scoped to a QuickBooks realm; the card webhook locks payment, invoice, card like every other card path; catalogs code GL through the one shared resolver. Opened five: four (c) (a converge onto a card still naming a voided payment; a late clearing dropped after its invoice is deleted; record-outside and invoice delete still lock invoice before payment; the thresholds save can still lose a concurrent enrichment change) and one (a) (each card processor's endpoint-disable policy). Before that, 2026-12-11 (#866 round 2, decisions §776), 171 → 172. Opened one (a) entry: the nightly live Claude contract check waits on its repository secret, and its QuickBooks half on a sandbox company. Before that, 2026-12-10 (#864, decisions §767–§768), 168 → 172. Opened four (c) entries: a second factor enrolled before a workspace began requiring one is accepted as it stands; a person can leave or delete their account as soon as what they approved is paid, and the workspace then shows no name for their rows; wrong passwords for an address stop it signing in on every workspace it belongs to; some mails still print a workspace's name as typed. Extended the deferred-erasure entry (holds another person puts on someone; finding the records behind a count), restated the first-factor entry for §768, and pruned the router-import loose end of the open-records hold (the gate now lives in `services/vendor_change_controls`). Before that, 2026-12-10 (#864, decisions §763–§766), 167 → 168. Opened one (c) entry: a shared account's e-mail address has no change route. Narrowed three (c) entries, closing none: the profile form no longer offers a rename it would be refused, so what is left is the person nobody can rename; the deferred-erasure entry names the hold no admin action clears and the best-effort close in another workspace; and the API docs now list the open-records refusals. Before that, 2026-12-10 (#864, decisions §754), 161 → 166. Closed one (c) entry: an erasure now clears delegations and ends the out-of-office alike for a sole and a shared member. Opened five (c) entries (a deferred erasure has no lapse or override; nobody is notified of a person's own deferred request; the legal pages and RoPA do not mention the deferral; loose ends of the open-records hold; the Home figure counts exceptions where the run gate counts invoices) and one (b) entry (check delegations once the release carrying migration 0178 has rolled). Before that, 2026-12-10 (#864, decisions §757–§761), 157 → 161. Opened four (c) entries: session records with no workspace are still visible to every workspace (remove the branch after the release); a first second factor is still enrolled from any session on a sole account; a passkey under the shared platform host shows its label and last use in every workspace; and someone who signs in only through an identity provider cannot rename themselves. Before that, 2026-12-10 (#864, decisions §755, §756), 157 → 157. Narrowed two (c) entries, closing neither: a push registration now outlives its session only on a phone that never registers again, and an erased sole member differs from an erased shared one only in what the erasure does with delegations. Before that, 2026-12-10 (#864, decisions §753), 158 → 157. Closed one (c) entry: a password set through a reset link is now audited in the workspace that issued the link. Before that, 2026-12-10 (#864, multi-workspace membership phases 4 and 5, decisions §717–§752), 147 → 158. Closed one (c) entry: multi-workspace membership (the switcher, the picker and the per-account vs per-membership audit are built; what each left open is its own entry now). Opened eleven (c) entries: a push registration can outlive its session; the workspace lookup cannot be sent from the phone; three-decimal currencies are stored to two decimals; an erased account is marked only by its address; the notification dispatcher's unscoped branch; a later export by id still tells an erased sole member from a shared one; personal data in neither the export nor the erasure; a forced sign-out writes a second `auth.logout` row; the end-to-end helpers' hardcoded database port; paths #864 left without a test of their own; and a password set through a reset link audited in the account's oldest workspace. Opened one (b) entry: drop the four `users` columns migration 0178 left behind. Corrected one (c) entry: the gated web bundle total has about 2.4 KB left, measured on #864 with `main` merged in. Before that, 2026-12-09 (the landing pages in all six locales, decisions §716), 147 → 147. Narrowed one (c) entry: the landing pages' copy is now catalogued in every locale, so what stays open is that the prerendered public website is English to a crawler (no locale-prefixed pages or `hreflang`), and that no native speaker has reviewed the translations. Before that, 2026-12-09 (the bundle margin after #860's trim), 147 → 147. Corrected one (c) entry: the gated web bundle total has about 2 KB left, not under 100 bytes, since #860 made /payments' run detail dialog its own chunk. Before that, 2026-12-09 (#861 portal-login deactivation, decisions §715), 147 → 147. Closed one (c) entry: a supplier-portal login could not be removed from the vendors page (removing one now deactivates it, from Portal users). Opened one (c) entry: the gated web bundle total has under 100 bytes of its budget left. Before that, 2026-12-09 (#860 the help-audit defects, decisions §712–§714), 145 → 147. Opened two (c) entries: a supplier-portal login cannot be removed from the vendors page, and the card webhook and the void / run card leg lock in opposite orders. Before that, 2026-12-09 (#858 the public website for search engines, decisions §711), 143 → 145. Closed one (b) entry: Approve / Reject from the approval email in production (the signing key shipped with v0.11.0 on 2026-12-08 and a live approval email was checked). Opened two (c) entries: the public website is English to a crawler (and the landing pages are English to everyone), and the frontend 404 alarm now counts unknown paths on the apex. Opened one (b) entry: apply the CloudFront router after the release that ships the prerendered pages, then register the site with Google and Bing. Before that, 2026-12-08 (#855 the api rolled side by side, decisions §710), 140 → 143. Opened three (c) entries: two sweep paths that are not safe on two replicas at once (the auto-send re-drive, the approval-chain conflict exception), which a deploy now runs for a minute, and in-process extraction jobs past the shutdown drain. The third such path, the ERP connection-health notices (on in production), was fixed in the same PR rather than deferred. Before that, 2026-12-08 (#852 backed ownership claims, decisions §709), 141 → 140. Closed two (c) entries: the largest main locale catalogue at its 100 KB ceiling (the /adaptive and /experiments copy moved to the settings slice; the largest main chunk is 97 KB) and an owner who keeps the `admin` role being displaceable only by their own transfer (claims can now be backed). Opened one (b) entry: set the DNS resolver and the platform-support workspace in production. Before that, 2026-12-08 (#839 round-6 fixes, decisions §703), 140 → 141. Opened one (c) entry: the largest main locale catalogue has about 130 bytes left under its 100 KB per-chunk ceiling. Before that, 2026-12-08 (#839 round-5 fixes, decisions §703), 140 → 140. Closed one (c) entry: card and ERP webhooks dropping deliveries for a suspended credential, which now defer a delivery that verifies (503) as the payment webhook does. Opened one (c) entry: an owner who keeps the `admin` role cannot be displaced except by their own transfer (#852); the single-admin partner firm's missing notice joined the out-of-band proof entry. Before that, 2026-12-08 (#839 final verification, decisions §703), 135 → 140. Opened five (c) entries: no proof that a partner-named owner is the client, a partner's re-send replacing the link a new owner is about to use (fraud round-4 N7), a former partner-path person who becomes the client's employee, card and ERP webhooks dropping deliveries for a suspended credential, and no button for a claim with no owner or a stale handover. Before that, 2026-12-07 (#839 round-3 reviews, decisions §703), 134 → 135. Opened one (c) entry: control-weakening settings are not suspended when their writer leaves. Before that, 2026-12-07 (the Android release from our API, decisions §708), 135 → 134. Closed one (c) entry: the Privacy Policy not naming GitHub for the download page and the update check, which no longer contact GitHub (the API reads the manifest), so there is nothing to name. Before that, 2026-12-07 (the Android website download, decisions §707), 134 → 135. Opened one (c) entry: the Privacy Policy does not yet name GitHub for the download page and the update check. Before that, 2026-12-07 (customer journey J01, decisions §705), 135 → 134. Closed one (c) entry: journey step 4g (J01), whose `fixme` this change lifts. Before that, 2026-12-06 (the #797 re-check, PR #824, decisions §700), 132 → 135. Opened one (c) entry, the paid date missing from Payment History, and two (b) operator steps: the production email-approval signing key and switching on mobile push (FCM). Before that, 2026-12-06 (post-deploy extraction smoke, decisions §699), 131 → 132. Opened one (c) entry: the ECS pipeline has no extraction smoke. Before that, 2026-12-06 (PR #827 merged with the customer journey suite, decisions §697), 131 → 131. Opened two (c) entries: a re-uploaded file not recognised until it is read (F05), and the amount floor approving an intake draft for the manager who edited it; closed two: journey steps 3b (F02) and 6b (F05), whose `fixme` this change lifts. Before that, 2026-12-06 (the customer journey suite, PR #831), 124 → 131. Opened seven (c) entries, one per journey step left as `test.fixme` until its fix lands (F02, F05, F06, F07, F08, F12, and J01, which the suite found). Before that, 2026-12-05 (issue #808, decisions §681), 127 → 129. Opened two (c) entries: renewal for supplier-portal sessions and for the mobile app. Before that, 2026-12-04 (rounds 64–65, PR #798, decisions §668–§677), 108 → 127. Opened 19 (c) entries for what those rounds left: Browser Back and the search hint on invoices, the uploaders' intake address and the supplier DSAR note (both security calls), verified chat identity, mobile payments and CFO notices, a run deep link, the email money fragment, a queue currency filter, remittance render concurrency, the default rail, loose request fields, undeclared refusals, the scan's 402s, mobile zero-role invites and the fallback refusal wording. Before that, 2026-12-04 (round 63, PR #798, decisions §664–§667, §678), 104 → 109. Opened five (c) entries: a mobile step-up prompt, an unaudited TOTP outage, a timestamped email-intake relay signature, the browser-binding helpers' shared home, and the unbuilt `specific` round-robin; the custom-role step-up and the shared processed-events table were opened and closed in the same round (§678, §666). Before that, 2026-12-04 (round 62, PR #798, decisions §658–§662), 100 → 104. Opened four (c) entries: the punch-out shared secret's catalog-set destination, no settings panel for the seven newly sealed keys, the ERP webhooks' own copy of the unseal budget, and `PATCH /organization` replacing a nested `compliance.sanctions` block whole. Before that, 2026-12-04 (v0.9.0 deploy), 101 → 100. Closed the (b) duplicate-pending check before migration 0160: production held one tenant with no duplicate pending vendor change requests, and 0160 applied. Before that, 2026-12-04 (round 61, PR #794, decisions §653–§657), 91 → 101. Closed the punch-out session's USD default (§657, migration 0161); opened eleven (c) entries, five from the lanes and six from the review (recording a payment's USD figure for the 1099, a failure-paused template dropping its period on resume, `generate-now`'s 500, a contract PO's lines exceeding its total, one person raising and drawing a contract cap, the unvalidated contract owner). The five from the lanes: the international-tax report's missing writer and entity scope, the recurring anomaly check's LLM call under lock, `last_period_key` moving backwards, contract create's USD default, and vendor-wide discount offers' unproven currency. Before that, 2026-12-03 (round 60, PR #794, decisions §647–§652), 84 → 91. Opened six (c) entries from the audit lanes and their review (a report mixing entities in the consolidated view, a product call; a deleted expense's receipt left in storage; the two GL-account resolvers' NULL-entity rule; a punch-out session's USD column default; a merged duplicate's bank-change request losing its origin; one close-readiness threshold read in every run's currency) and one (b), the duplicate-pending check before deploying migration 0160. Before that, 2026-12-03 (round 59, PR #794, decisions §642–§646), 89 → 84. Closed: the void holding rows' borrowed sentence (§642), an AP user's lone vendor-email change, ERP vendor sync included (§643), dunning's lost audit row (§644, migration 0158), `po_number` / `payment_method` editable after approval (§645) and the unheld void of a settled payment (§646). Before that, 2026-11-28 (round 54, PR #777, decisions §611–§617), 82 → 80. Closed: the commerce store-claim unique index (migration 0154, §613) and the conflict sentence's level quoting (§612). The invoice-door void's crash window (§611) was replaced by an entry for the sentence its holding rows borrow, and the over-bound listing entry narrowed (§614, §615). Before that, 2026-11-28 (rounds 52–53, PR #777, decisions §593–§610), 82 → 82. Closed: the orphan-bill lookup for the remaining adapters (§597–§601), an unflagged pushed bill's void (§595), the OAuth-only commerce platform (§596), the sub-processor notice that reaches nobody (§594), the commerce panel's consent outcome (§605), and the `lambda`-mode workspace closure (§609). Opened: the `/adaptive` view tabs (needs a mockup, §593), the commerce store-claim unique index (§605), the sweep-alert owner steps, moved from (c) to (b) (§604), and two from the money-path review: an invoice-door void interrupted by a crash, and the conflict sentence's level-name quoting (§595, §606). Narrowed in place: the rename-script hang (§602), the unrecorded provider subscription (§608) and the over-bound listing sync (§610). Before that, 2026-11-25 (round 51, PR #773): the viewport floor and breakpoint scale (§590, #432) closed the ad-hoc-breakpoints entry, and the absent-bucket-file fallback in `feoh_fetch_secrets` (§591, #735) opened one (c) entry (make the fetch mandatory once every VM fetches), and the stored-document cleanup (§592) closed the deleted-invoice documents entry, taking the file from 83 → 82. Before that, 2026-11-25 (round 50, PR #772): the write-back reservation and the not-ours credit void (§584), the pending-credit flag (§585) and inbound PEPPOL records (§586) closed four (c) entries; the inbound-records lane opened one (stored documents left in object storage after an invoice delete), taking the file from 86 → 83. Before that, 2026-11-25 (round 49, PR #772): the recall of a sent or routed invoice (§573), the partner capability (§574) and the discount vendor credit (§575) closed their (c) entries; the Xero shared-key adoption (§572) and the Sage orphan lookup (§576) narrowed theirs; the gate opened four (c) entries (the balance-open flag while our discount credit is pending; inbound PEPPOL records on delete; a void racing the payment write-back; an ERP-edited discount credit blocking its void), taking the file from 85 → 86. Before that, 2026-11-25 (round 48, PR #772): the pre-approval draw-down (§563), the approver rule (§564) and the overdue readings (§565) closed their (c) entries; the Xero/NetSuite orphan lookup (§566) and the Merge deleted-bill read (§567) narrowed theirs; the round-48 gate opened one (c) entry (the Xero push adopting a shared-key bill), taking the file from 87 → 85. Before that, 2026-11-25 (round 47, PR #771): the out-of-order card lapse and clearings after settlement (§554) closed their (c) entries and the orphan-bill lookup (§556) narrowed the flag-after-posting entry; the Cookie Notice review opened one (c) entry for counsel (hCaptcha and the strictly-necessary exemption), taking the file from 88 → 87. Before that, 2026-11-25 (round 46, PR #771): the lapsed card authorization (§544) and the ERP void's held row locks (§545) closed their (c) entries; Business Central (§546) narrowed the sync-back entry; the card gate opened two (c) entries (out-of-order lapse, clearings after settlement), keeping the file at 88. Before that, 2026-11-25 (round 45, PR #771): the card-leg coverage rule (§537) closed its (c) entry; NetSuite status sync (§536), the flagged-bill ERP void (§539) and the Merge read-back sweep (§540) narrowed theirs; the ERP void gate opened one (c) entry (row locks held across the ERP calls) and the card gate one (a lapsed authorization leaves the card `charged`), taking the file from 87 → 88. Before that, 2026-11-25 (round 44, PR #771): the DEK-cache exemption (§527) and the generic-route status poll (§528) narrowed the ERP webhook entry to Merge's read-back sweep; the money-path gate opened one (c) entry (an unspent run card leg counts as paid), taking the file from 86 → 87. Before that, 2026-11-25 (round 43, PR #771): the merged QuickBooks row (§524) and the /organization panel extraction (§526) closed their (c) entries; the ERP webhook limiter (§525) narrowed its entry to the recovery sweeps, taking the file from 88 → 86. Before that, 2026-11-25 (round 42, PR #771): the per-line receipt valuation (§519), the memo-offer link (§520), the call-budget re-send sweep (§521), the workspace lookup (§518), the supplier help search (§517) and the shared radio-card class (§516) closed their (c) entries; the memo-offer link opened one (b) operator check before its first run, taking the file from 93 → 88. Before that, 2026-11-25 (round 41, PR #768): the SCIM token (§510), out-of-office delegation (§511) and PO match rules (§512) panels closed the "settings with no screen" (c) entry; the delegation gate review opened one (c) entry for the operator (delegation on `parallel_mode: "all"` levels), keeping the file at 93. Before that, 2026-11-24 (round 40, PR #768): the server-side Terms / Privacy gate (§505) closed the re-prompt entry; the /vendors row re-read (§506) and the corporate-card counts endpoint closed their (c) entries; the portal help section (§508) narrowed the help entry, taking the file from 96 → 93. Before that, 2026-11-24 (round 39, PR #768): /admin/partner joined the layout-shift budget, closing that (c) entry; the portal re-prompt (§500) narrowed the acceptance entry to the server-side gate; the /organization panels (§502), the mobile Help row (§503) and the Merge.dev read side (§504) narrowed theirs, taking the file from 97 → 96. Before that, 2026-11-24 (the UI/UX round folded in from #769, PR #768): its /vendors lane opened one (c) entry (a row Verify / Reject reloads only page 1) and its gate one (a counts endpoint for corporate-card transactions), +2. Before that, 2026-11-24 (round 38, PR #768): the web and mobile accept steps (§497, §498) and the supplier-portal Privacy Policy acknowledgement (§499) narrowed the re-prompt entry; /discounts, /tax, /admin?tab=roles and /adaptive joined the layout-shift budget, narrowing that entry to /admin/partner; the portal lane opened one (c) entry for counsel (supplier terms of use) and the gate review one for the CISO (blanking a supplier's IP in retained audit rows on erasure), taking the file from 93 → 95 (97 with the UI round). Before that, 2026-11-24 (round 37, PR #768): stamping no-realm links `"mock"` (§496) closed the mock-sync (c) entry; keying Blackbaud FE NXT GL links by `account_id` (§494) narrowed the vendor-linking entry to one Sage Intacct sandbox push; signup acceptance (§495) narrowed its entry to the in-app re-prompt screen, the supplier portal and mobile; the /audit and /admin/webhooks layout work narrowed the layout-stability entry; the gate review re-opened the post-0115 mock NULL-link risk §496 had closed and added one entry for the acceptance records' retention period, taking the file from 92 → 93. Before that, 2026-11-24 (round 36, PR #768): translating the virtual-card statuses and the inspections tab's `LoadError` + Retry closed their two (c) entries; refusing a CSV vendor code more than one vendor claims (§491) and keying Sage Intacct GL links by record key (§492) narrowed the vendor-linking entry to Blackbaud FE NXT; reading ten platforms' developer terms narrowed the breach-runbook entry to the Intuit and Merge.dev channels and Sage Intacct's non-public agreement, taking the file from 94 → 92. Before that, 2026-11-22 (round 35, PR #748): the mobile suggestion Dismiss verdict closed the restated-predicates (c) entry and sizing every /payments table closed the payment-queue entry; the connected-platform breach step and the /goods-receipts layout budget narrowed their entries (the CSV vendor-code change was reverted out of the round after its money-path review); the round opened two (c) entries (virtual-card statuses untranslated, the inspections tab's toast-only load error), keeping the file at 94. Before that, 2026-11-21 (round 34, PR #748): dropping the deepmerge patch, its ignores and its guard after the advisory's withdrawal (§484) closed its (c) entry; stating the overdue population once (§485) closed the dashboard-predicate entry and opened one narrower (c) entry, the surfaces that still time "overdue" differently; the vendor ERP-link index (§486), the remaining action verdicts (§487) and the locale-sized tables each narrowed their entry, taking the file from 95 → 94 (merged after main's billing and Xero follow-up changes). Before that, 2026-11-21 (branch clean-up): two (c) entries the Xero developer terms add (a 24-hour breach notice to Xero; no record of Terms acceptance at signup), written 2026-10-20 on a branch that was never pushed, are now tracked, taking the file from 93 → 95. Before that, 2026-11-21 (plan-change price confirmation, §482): the (a) Stripe entry now also names the restricted key's Invoices: Write grant the preview needs and checking each test-mode first invoice against the confirmed figure, keeping the file at 93. Before that, 2026-11-21 (billing go-live fixes, PR #751): reworking the plan picker's radio cards found other modal dialogs that probably inherit the same stacked-label style, opening one (c) entry and taking the file from 92 → 93. Before that, 2026-11-21 (live Stripe subscriptions, §480): creating, amending and canceling the customer's Stripe subscription on a plan change closed the (c) entry for live billing having no subscription to invoice against, and the (a) Stripe entry now lists the operator configuration that remains, taking the file from 92 → 91; the money-path review of the same change opened the (c) entry for a Stripe subscription a crashed plan change left unrecorded, taking it back to 92. Before that, 2026-11-21 (v0.4.0 release): running the 0138 email-collision queries against the control plane and every production tenant (none found) and setting the repository variable `SIGNUP_ENABLED` before the release closed two (b) entries, taking the file from 95 → 93; applying the certificate canary the same day (its first run passed) closed a third, taking it to 92. Before that, 2026-11-20 (PR #738 hand-off): tracking what the round left for the operator and the next round opened two (b) entries (run the 0138 email-collision queries before deploying; apply the certificate canary) and one (c) entry (the dashboard overdue predicate written twice), taking the file from 92 → 95. Before that, 2026-11-20 (round 33, sanctions false positives): an audited adjudication of one screen result under `vendor.sanctions.adjudicate` (§477, migration 0139) closed the (c) entry for a vendor whose screen keeps returning `match` or `review`, taking the file from 93 → 92. Before that, 2026-11-20 (round 32 gate, fixed tables sized per locale): sizing the ten newer `fixed` tables to their longest locale opened the (c) entry for the six older ones still sized to English, taking the file from 92 → 93. Before that, 2026-11-20 (round 33, white-label accent per theme): deriving the brand accent shown in each theme, darkened or lightened until it clears 4.5:1 as text, and reporting both themes on `/organization` (§478) closed the (c) entry for a white-label accent that is one colour for both themes and checked as text in neither, taking the file from 93 → 92. Before that, 2026-11-20 (round 33, certificate canary): the hourly CloudWatch Synthetics canary on `api.`'s Let's Encrypt certificate (`infra/canary.tf`, paging under 14 days to expiry; built, applying it is an owner step) closed the (c) entry for nothing watching the certificates Caddy holds on the VM, taking the file from 94 → 93. Before that, 2026-11-20 (round 33, Postgres healthchecks): probing every Postgres healthcheck over TCP (`pg_isready -h 127.0.0.1` in `backend/docker-compose.yml` and CI's service containers, guarded by `backend/tests/test_postgres_healthchecks.py`) closed the (c) entry for the socket-form probe reporting the initdb server as ready, taking the file from 95 → 94. Before that, 2026-11-20 (round 32, invoice currency default): naming the currency at every fixture and seed `Invoice(...)` and dropping the model's USD constructor fallback (§476) closed the (c) entry for an omitted currency still read as USD, taking the file from 96 → 95. Before that, 2026-11-20 (round 32, mobile overdue tap-through): `GET /api/invoices?overdue=true`, filtered on `services/open_ap_due.overdue_invoice_ids`, and the mobile Overdue card opening the Invoices tab on it closed the (c) entry for the card's missing tap-through, taking the file from 97 → 96. Before that, 2026-11-20 (round 32, email case): migration 0138's unique index on `lower(email)` for `users` and `vendor_users`, refusing on a collision for the operator to resolve (§475), closed the (c) entry for addresses not case-insensitively unique in the database, taking the file from 98 → 97. Before that, 2026-11-20 (round 32, invoice PO-number index): `ix_invoices_po_number` (migration 0137) closed the (c) entry for the budget PO-relief join reading an unindexed `invoices.po_number`, taking the file from 99 → 98; its plan test pins the index shape, and no latency was measured. Before that, 2026-11-19 (round 31, currency fail-closed): requiring `currency` on `POST /api/invoices` (§473, amended) closed the (c) entry for an omitted currency booked as USD, taking the file from 100 → 99. Before that, 2026-11-19 (round 28 gate, currency unknown): the gate review of §473 closed the (c) entry for a PO flip booking USD on a currency-less PO and the (c) entry for `invoice_warning_catalog._coerce` printing USD for an unknown currency, and opened one, `POST /api/invoices` still defaulting an omitted currency to USD, taking the file from 101 → 100. Before that, 2026-11-19 (round 28, currency unknown): NULL as the unknown invoice currency (§473, migration 0136) closed the two (c) entries for a missing code read as USD and for rows already holding `""`, and opened two (the `Invoice` constructor's USD fallback kept for test fixtures, and `invoice_warning_catalog._coerce` still printing USD for an unknown currency), keeping the file at 101. Before that, 2026-11-19 (round 28): the contract currency finding `contract_currency_mismatch` (decisions §472) closed the (c) entry for a contract limit that says nothing about an invoice in another currency, or in none, taking the file from 102 → 101. Before that, 2026-11-19 (round 28, public-DNS smoke): `vm-deploy.yml`'s new `smoke` job, `deploy/smoke.sh` from the runner through public DNS, closed the (c) entry for the VM release never asking `api.` from outside and opened one (b) entry, confirming the repository variable `SIGNUP_ENABLED` it reads, keeping the file at 102. Before that, 2026-11-19 (round 27, mobile overdue): `overdue_*` / `due_soon_*` on `GET /api/dashboard`, counted by `services/open_ap_due` with the cash forecast's predicate, and the mobile Overdue card closed the missing-overdue-count (c) entry and opened its narrower residual, the card's missing tap-through, keeping the file at 102. Before that, 2026-11-19 (round 27, #728): GitHub withdrew the deepmerge advisory §352 patches around, which opened one (c) entry, deciding whether the patch, both ignores and the guard go, taking the file from 101 → 102. Before that, 2026-11-19 (round 26): the cumulative receipt-leg warning `po_billed_beyond_receipt` (§470) narrowed the pro-rata receipt-leg (c) entry to per-line valuation, keeping the file at 101. Before that, 2026-11-19 (round 26, Label in Name): rewording the seven aria-labels so each begins with, or contains, its button's visible text in every locale emptied the Label-in-Name guard's gap list and closed its (c) entry, taking the file from 102 → 101. Before that, 2026-11-19 (round 25, UI fixes): the Label-in-Name guard (`frontend/src/lib/a11y/labelInName.test.ts`) opened one (c) entry, the seven aria-labels that do not contain their button's visible text in some locale, taking the file from 101 → 102. Before that, 2026-11-19 (round 25): the cross-invoice over-billing warning `po_billed_beyond_total` (§469) closed the (c) entry for a PO flip billed again by an ordinary invoice, taking the file from 102 → 101. Before that, 2026-11-18 (round PR #736, round 24): refusing a PO flip the vendor has already invoiced (§468) opened one (c) entry, the reverse order (flip, then an ordinary invoice for the same PO), taking the file from 101 → 102. Before that, 2026-11-18 (v0.3.0 deploy, #733): the payee fingerprint key was provisioned and v0.3.0 deployed with it, closing one (b) entry and taking the file from 102 → 101. Before that, 2026-11-18 (round 21, mobile dashboard): moving `admin_users`, `inspections`, `workflows`, `vendors`, `org_settings` and `adaptive` onto the shared `LoadErrorState` closed one (c) entry, taking the file from 103 → 102. Before that, 2026-11-18 (round PR #732, round 20, UI/UX): fixed column widths on /payments, /purchase-orders and /gl-accounts closed one (c) entry and the table-driven layout-shift budget narrowed another to the unmeasured pages; the dashboard greeting and the above-the-fold spec closed two; the mobile dashboard pass opened two (the six hand-rolled mobile error blocks, the missing overdue count), taking the file from 104 → 103. Before that, 2026-11-18 (round PR #732, round 19): coded bulk-status skips and the email-OTP miss (§465), the in-app reset for an unopenable credential block and the mobile goods-receipt screen closed three (c) entries; the approval-currency fix (§466) opened one (a contract cap that raises no warning on a currency-less or other-currency invoice), taking the file from 106 → 104. Before that, 2026-11-18 (round PR #732, round 18): dropping a payment or card key on a provider switch (§464) closed one (c) entry and narrowed the unopenable-credentials entry to its missing button; the pre-paint white-label accent (§463) closed one; the admin "sign out everywhere" action narrowed the settings-without-a-screen entry, taking the file from 108 → 106. Before that, 2026-11-18 (round PR #732, round 17): the e2e teardown of payment runs and vendors closed one (c) entry; the coded payment-run and MFA refusals (§461) narrowed the English-refusals entry to the bulk-status skips, and the PATCH currency refusal (§460) narrowed the blank-currency entry to rows already blank; the ERP currency gate (§462) and the dedicated card skip closed findings of the round-16 review, taking the file from 109 → 108. Before that, 2026-11-18 (round PR #732, round 16): the run builder's `currency_unknown` refusal (§457), the detached employee forgot-password and the closure's supplier links and the TOTP test secrets (§456), `--resend-link` (§454), the recurring skip badge (§455) and the split warning's unknown invoice currency (§458) closed seven (c) entries; the run refusal opened one (the invoice PATCH still writing `""` for no currency), taking the file from 115 → 109. Before that, 2026-11-18 (round PR #731, round 15): the backfill's matching-only re-check (§446), mobile ERP prefill and split one-click (§448), supplier forgot-password (§451) and the tenant tooling's set-password link (§452) closed four (c) entries; the round opened seven (a blank currency read as USD by the run builder, the employee forgot-password timing, supplier links left at closure, no `--resend-link`, the recurring skip badge, the pyotp test secret, the blank currency in the split warning), taking the file from 112 → 115. Before that, 2026-11-17 (round PR #731, round 14): the latest payment schedule (§435), the PO currency backfill (§436), the split matched against its legs (§437), the browser OAuth connect (§438), mobile record-only (§439), overdue AP in the forecast (§440), the requisition budget picker (§441), the recurring GL re-check (§442), set-password links (§443) and sealed BYOK keys and OIDC secret (§444) closed eleven (c) entries; they opened four (a supplier forgot-password, mobile record-only's remaining gaps, the backfill's full warning refresh, the tenant tooling's temporary password), taking the file from 119 → 112. Before that, 2026-11-15 (round PR #717, round 13): the queue record booking a kept split only through its row (§426), invoice webhooks sent after commit (§427), the stranded and spent ERP push plus the `configured_at` fence (§428), mobile approve on the server verdict and bulk skip reasons (§429), the mobile ERP refusal, portable deploy scripts, the balanced NACHA offset (§432), the split PO links (§433) and the expense creator (§434) closed twelve (c) entries; the split links opened one (a warning refresh re-raising a split's `no_po` hold), taking the file from 130 → 119. Before that, 2026-11-15 (round PR #716, round 12) — the ERP push re-checking `sending_to_erp` (§410), the auto-send recovery sweep (§411), Intacct's location in the link realm (§412), the exception dialog's ERP amount and split (§413), the recall webhook event (§414, amended by §421), Xero's scope gap and contact search (§415), a new vendor opening its detail (§416), the ERP webhook matching by document id (§417), bulk approve held to review (§418), the outbound-host guard resolving imports (§419) and the approver refused on the queue (§420) closed thirteen (c) entries; they opened five (c) entries (invoice webhooks emitted before commit, "Record as paid" dropping a kept split, a push stuck with its retries spent, mobile bulk skips without a reason, the auto-send sweep unable to fence a directly configured ERP) and one (b) step (turn the auto-send sweep on), taking the file from 136 → 129; the round gate's code review then opened one (c) entry (an invoice stuck at `sending_to_erp` when its process dies before dispatch), taking it to 130. Before that, 2026-11-15 (round PR #715, round 11) — the inspector at the approval door (§404), Merge.dev's delete-account and `/sync-status` wait (§405), NetSuite's pinned client and TBA revoke (§406) and Business Central and SYSPRO's named steps (§407) closed three (c) entries (an inspector approving afterwards, a lost-response Merge push re-created, the stored-credential ERPs silent at deletion), and the per-tenant ERP webhook order (§408) opened one (a genuine delivery acknowledged and lost while the credential store is down), taking the file from 138 → 136. Before that, 2026-11-15 (round 10) — re-matching a hand-entered inspection in its own request (§401), making the pasted vendor statement's currency required (§402) and refusing a Business Central bill that pays another vendor (§403) closed their (c) entries; §401 opened one (an inspector approving afterwards with no door refusing them) and the OAuth revoke work (§400: Sage's revoke checked against Sage's own guide, Intacct's tokens revoked at tenant deletion) opened one (the four stored-credential ERPs still silent at deletion), taking the file from 138 → 137, and the Merge.dev audit fixes (§399: the `Idempotency-Key` header and pre-create lookup, line `total_amount`, coded refusals, region, the per-tenant webhook) opened one (a lost-response Merge push re-created before Merge lists it), taking it to 138. Before that, 2026-11-15 (round PR #713, round 9) — the PO status gate (§394), Sage Intacct (§395), the two-rail split (§396), BC's own lost-read draft (§397) and NetSuite (§398) closed their entries (unissued POs, BC orphan draft, two-rail split, NetSuite PO lines) and opened the next ones (Intacct's link realm ignoring `location_id`, a found BC draft posted without its `payToVendorId` checked, the exception dialog's rail picker beside a split), taking the file from 139 → 138. Before that, 2026-11-14 (round PR #712, round 8) — Sage UK (§390), Business Central (§391), the Xero webhook and check-now button (§392, amended for the QuickBooks webhook), QuickBooks' stated cash (§393) and the bulk toasts closed their entries; they opened a (b) step (register the Xero webhook) and two (c) entries (a BC orphan draft after a lost create response, a bill paid on two rails), taking the file from 143 → 139. Before that, 2026-11-13 (round PR #709, round 7) — the currency inputs, bulk-status skip codes (§387), Sage SA port (§385), receipt SoD (§389) and Xero status sync (§386) closed their entries and opened the next ones (the expense bulk toast's English count, an approver clearing their own held row in the queue, QuickBooks recording the owed amount, no Xero webhook or on-demand button, the exception dialog without the ERP amount, old Xero connections without the payments scope, a customer who becomes a supplier), taking the file from 138 → 143. Before that, 2026-11-13 (round PR #707, payee fingerprint key) — the dedicated `FEOH_PAYEE_FINGERPRINT_KEY` (§383, amended) opened one (b) entry, adding that key to production before the first deploy of this PR, taking the file from 137 → 138. Before that, 2026-11-13 (round PR #707, round 6, payee stamp) — the payee stamp (§383, migration 0128) closed the merged-then-voided re-payment entry and opened its residual, keeping the file at 137. Before that, 2026-11-13 (round PR #707, round 6) — the bank-file panel (§382) and the coded engine refusals (§380) closed their entries; the money-path gate fixes (§379) opened two (a merged-then-voided payee re-pay, the uncoded merge and engine refusals, the latter since closed) and §380 opened one (the bulk endpoint's own skip sentences), taking the file from 136 → 137. Before that, 2026-11-13 (round PR #707, gate fixes) — the round-wide gate's fix lanes opened one (c) entry, the bank-file panel hiding Verify after a switch to processor mode, taking the file from 135 → 136. Before that, 2026-11-13 (round PR #707, rounds 4–5) — the cleared-finding fingerprint (§366), DSAR complete bundle (§369), failed-push financial lock (§370), ERP grant revoke (§371), CSV import scope and currency (§372), approval recall (§374), vendor ERP unlink (§375), GL kept links (§376), card and statement currency (§377) and coded expense submit lists (§378) closed their entries and opened the next ones (a hand-entered inspection never re-matches, the pasted vendor-statement USD default, the recall's webhook / PEPPOL / mirror / redelivery edges), taking the file from 139 → 135. Before that, 2026-11-13 (round PR #707, rounds 2–4) — the deep link (§354), company picker (§355), per-ERP vendor links (§356), bulk-done gate (§357), keyed exception descriptions (§358), SAML bridge (§359), hardcoded pages (§360), expense refusals (§361), NACHA void and verify (§362, its review moved to (b)), document lock (§363), SPA off the VM (§364), zizmor lows (§365), the uploader backfill (§367), the legacy intake claim (§368) and the vendor-merge links (§373) closed their entries and opened five (GL single-slot link, the vendor-merge residual then its unlink action, expense submit's list 422s, the failed-push financial lock), taking the file from 152 → 139. Before that, 2026-11-12 (ERP names) — storing an over-long ERP name shortened and marked, and matching vendor names case and spacing aside (decisions §353), closed two (c) entries, taking the file from 154 → 152. Before that, 2026-11-11 (python-jose → joserfc) — moving the backend's own tokens to joserfc (decisions §351) closed the (c) entry for python-jose's unpatched advisory, taking the file from 155 → 154. Before that, 2026-11-11 (supply-chain scan baseline) — fixing the zizmor and osv-scanner baseline (decisions §350) opened two (c) entries, python-jose's unpatched advisory and the `$/` local-action syntax, and one (b) entry, making the scans blocking after sign-off, taking the file from 152 → 155. Before that, 2026-10-31 (round 4, test harness) — guarding mock-DB tests against the real engine (known-issues, struck) opened two (c) entries, the deploy-script tests failing on macOS and the rename script hanging across local slots, taking the file from 149 → 151. Before that, 2026-10-31 (round 4) — the follow-ups batch closed four (c) entries (the per-org host sweep, decisions §345; the missing Generate card action, §346; `/adaptive`'s Retry; two stale payment texts), narrowed the restated-predicates entry by the invoice (§347) and expense (§348) controls, and opened four (bulk `done` with no live-claim check, mobile approve, English expense refusals, two guard gaps), keeping the file at 149. Before that, 2026-10-31 (round 3) — the follow-ups batch closed six (c) entries (the resume in-doubt retry, decisions §343; the PEPPOL / Ollama hosts, §339; localhost CORS, §338; zero-total POs, §340; the CSV near-duplicate, §341; card-generate skips, §342), narrowed the restated-predicates entry by six payments controls (§344), and opened four (the exported-run void, no Generate card action, the per-org host sweep, two stale payment-path texts), taking the file from 151 → 149. Before that, 2026-10-31 (round 2) — the follow-ups batch closed six (c) entries (the last three PO listings and the write-back sentences, decisions §332; the ERP push ignoring vendor status, §333; the SSRF re-resolution, §334; the OAuth login-CSRF, §336; the unconfirmed QuickBooks realm, §337) and opened six (zero-total POs on three adapters, sanctions false-positive adjudication, two unguarded configurable hosts, localhost CORS in production, the mobile ERP refusal, `/adaptive`'s missing Retry), keeping the file at 151; the resume/retry in-doubt entry's trigger fired (§335). Before that, 2026-10-31 — the follow-ups batch closed six (c) entries (four PO listings reading a failed read as complete, decisions §329; the unlocked run builder, §330; the hand-rolled load-error blocks; the three copied buttons; the assistant stream's 429; the English ERP reconciliation sentences, §331) and opened two (c) entries (three adapters still reading a failed PO listing as empty, and the uncatalogued QuickBooks write-back sentences), taking the file from 155 → 151. Before that, 2026-10-26 — re-keying old Merge.dev PO rows in the sync (decisions §328, later in PR #670) replaced its (c) entry with a (b) one, running that sync per Merge.dev tenant after deploy, keeping the file at 155. Before that, 2026-10-26 — refreshing a synced PO's lines (decisions §327, later in PR #670) closed its (c) entry, taking the file from 156 → 155. Before that, 2026-10-26 — refusing a cancelled PO in the matcher (decisions §326, later in PR #670) closed its (c) entry, taking the file from 157 → 156. Before that, 2026-10-26 — scoping the PO sync's re-match to the synced entity and skipping paid / done invoices (later in PR #670) closed its (c) entry, taking the file from 158 → 157. Before that, 2026-10-26 — the PR #670 branch-wide money-path review opened five (c) entries (old Merge.dev PO rows, the re-match's scope, no exit for a never-priceable PO, PO lines never refreshed, the matcher ignoring PO status), taking the file from 153 → 158. Before that, 2026-10-26 — the branch review's skipped-PO wiring for NetSuite, Business Central, Sage (ZA) and Intacct (decisions §325, later in PR #670) opened one (c) entry, their PO listings still reading a failed or capped read as complete, taking the file from 152 → 153. Before that, 2026-10-26 — showing the "re-check now matches" note on `/exceptions` and the mobile exception detail (later in PR #670) closed its (c) entry, taking the file from 153 → 152. Before that, 2026-10-26 — letting a failed received-goods read fail `/api/analytics/cfo` instead of reporting a zero GR/IR leg (later in PR #670) closed its (c) entry, taking the file from 154 → 153. Before that, 2026-10-26 — withholding a marked PO's stale total on every surface and leaving it out of budgets and accruals (decisions §323, later in PR #670) closed the (c) entry for it and its review opened one, the received-goods accrual swallowing every error into zeros, keeping the file at 153. Before that, 2026-10-26 — wiring Blackbaud FE NXT into the skipped-PO report (decisions §324) closed its (c) entry, taking the file from 155 → 154. Before that, 2026-10-26 — making the ERP PO sync's re-match hold-only (decisions §323, amended) opened two (c) entries, rendering its "re-check now matches" note and the CISO question on the next-edit auto-close, taking the file from 153 → 155. Before that, 2026-10-26 — reporting the POs an ERP adapter skips (decisions §323) opened two (c) entries, wiring Blackbaud FE NXT into that report and the stale total still shown and summed outside the match, taking the file from 151 → 153. Before that, 2026-10-26 — review of the sub-processor change notice opened one (c) entry, a notice that reaches nobody (no active administrator, or administrators the provider refused) with no procedure behind the counters, taking the file from 149 → 150. Before that, 2026-10-26 — the sub-processor change notice (decisions §321, #427) replaced its (c) entry with a narrower one, the missing privacy/DPO contact, and opened one (b) entry, turning the sweep on in production, taking the file from 148 → 149. Before that, 2026-10-22 — keeping the ERP's reported payment (decisions §319) opened one (c) entry, the ERP reconciliation sentences still English-only, taking the file from 147 → 148. Before that, 2026-10-22 — recording real QuickBooks payment shapes (decisions §318) opened three (c) entries for the walkthrough's user-visible testing gaps (fields in view, the layout-shift budget, a scripted first-customer rehearsal) and one (b) entry, the first recording, taking the file from 143 → 147. Before that, 2026-10-22 — fixing the page-change layout shifts on /invoices, /payments and /exceptions opened two (c) entries, the brand-accent flash on a cold load and the auto-layout tables re-flowing their columns, and fixing the QuickBooks bill-payment reader (decisions §317) opened one (b) entry, clearing up what the wrong reader left in production — together taking the file from 140 → 143. Before that, 2026-10-22 — closing #575, which narrowed its day-one entry to the one gap left (no public-DNS API smoke check in `vm-deploy.yml`) and kept the file at 140. Before that, 2026-10-21 — merging main (#634, #636, #638, #640) into the live-claim ERP refusal branch (§309); both sides kept, taking the file to 140. Before that, 2026-10-21 — merging main (the uptime checks, #634: one (b) and one (c) entry) into the first-client UX branch; both sides kept, taking the file to 139. Before that, 2026-10-21 — merging main (the bundle-metric change, #640, which closed the bundle-total (c) entry) into the first-client UX branch, taking the file to 137. Before that, 2026-10-21 — merging main (the `feoh_app` cutover prune, #638) into the first-client UX branch (issue #635); both sides kept, taking the file to 138. Before that, 2026-10-21 — fixing the payments-spec data leak (issue #635) opened one

**Before that:** 2026-12-25 (decisions §962–§963), 156 → 155. Closed three (c) entries: the unattributed change requests on the erasure's history row (§963), the handover notice for a leave that then failed (§962) and the phone's labels for notification events. Updated the undeclared-refusals entry to 139 routes. Opened two (c): the same early handover email on the erasure path, and notification taps on the phone that go nowhere.

**Before that:** 2026-12-24 (#910, decisions §954–§961), 157 → 156. Closed four (c) entries: the origin-less change requests on a merged duplicate's erasure (§954), the review verdict's keyer (§955), the review round with no active workflow (§956) and the workflow handed to the owner alone (§957). Rewrote four to what is left: the ECS extraction smoke (§958), the web bundle total (§959), undeclared refusals (§960) and factors enrolled before a requirement (§961). Opened three (c): the privacy page's unattributed list, the phone's label for the handover notice, and that notice going out for a leave that then failed. Before that, 2026-12-24 (#909, decisions §944–§953), 159 → 157. Closed eleven entries (approval steps nobody enforces or can read, a merged vendor's screening, scheduled reports after a departure, the controls a partner's leaver set, a re-homed partner staffer, the privacy contact and its register line, passkey use per workspace, a change of address, the queue across a deploy) and opened nine. Before that, 2026-12-24 (#905, decisions §934–§938), 154 → 153. Closed two (c) entries: the first-customer rehearsal runs from an empty database to a bill paid in QuickBooks (§938), and a white-label product name is no link in mail (§937, which opened one about names outside ASCII through SES). Merged the exchange-rate entry into the narrowed `refresh_warnings` one: the header and line saves and recurring generation ask outside before they lock (§934). Narrowed two: an administrator still cannot test a supplier's punch-out returns (§935), and only the sanctions provider is still API-only (§936). Opened one (b): apply `infra/` for the punch-out alarms. Before that, 2026-12-24 (#903, decisions §914–§923), 159 → 154. Closed fourteen (c) entries: the two approval-chain silences (§922), the three workflow levels nobody could sign or open (§921), the three on change requests moved by a vendor merge (§917), the two on a workspace removal's locks and partner clients (§923), the partner's re-send of a handover invitation (§918), the per-workspace close-readiness threshold (§919), the live rate on every close-readiness read (§920), and the recorded US-dollar figure on the phone (§915). Narrowed one: a pending 1099 filing can be checked, except with `tax1099`, whose status API is unconfirmed (§914). Opened nine (c), listed under PR #903. Before that, 2026-12-23 (#902, decisions §911–§913), 160 → 159. Closed two (c) entries: a 1099 batch the partner rejected whole can be sent again under its key (§911), and no request-body date or boolean field is loose any more. Narrowed two: Payments History offers the US-dollar figure by a server verdict and filters to the payments without one, leaving the phone (§912); an unverified punch-out return writes nothing and a buyer who has waited is told what to check, leaving an alarm on the dropped-return log line and a test return for administrators (§913). Opened one (c): a 1099 filing stored `pending` is never reconciled with the partner. Before that, 2026-12-23 (#902, decisions §908–§910), 159 → 160. Closed one (c) entry: a run says how much of it the ERP has recorded, from an outcome kept on each payment (§909). Narrowed seven: a stated US-dollar figure is checked against the FX provider's rate, leaving the second person (§908); a vendor's payments that need one are listed from its `/tax` row, leaving the History filter and the phone (§910); `/tax` shows what changed after filing, leaving corrected returns; a refused punch-out cart is stated to the buyer, leaving the unverified one; the seven adapter keys have a settings panel, leaving the choice of provider; date and boolean fields are strict but for seven; and the gated web bundle was trimmed. Opened two (c): the sub-processor register does not say Open Exchange Rates receives a rate date, and a 1099 batch the partner rejected whole cannot be sent again. Before that, the same PR (§901–§907), 158 → 159. Closed three (c) entries: a completed payment's US-dollar figure can be recorded for the 1099 (§901), now from the payment's History row (§907); the punch-out start refusals are stated in all six locales; and the `page` maximum on `/api/v1/invoices` is in the public changelog (§903). Narrowed three: Sage Accounting v3.1 pages its chart and vendor syncs, leaving the persisted walk and the confirmations against live APIs (§902); the sign-in enrolment notice no longer names this workspace as the one requiring a second factor (§904); and a change to a filed 1099 year is marked on the report, leaving the `/tax` page and corrected returns (§905). Opened four (c): the payments that still need a US-dollar figure cannot be listed; a change to a filed 1099 year cannot be filed; the recorded figure has no plausibility check or second person; and a refused punch-out cart tells the buyer nothing. Before that, 2026-12-23 (#901, decisions §897–§900), 158 → 158. Closed four (c) entries: a partner's re-send leaves a new owner's link alone for an hour (§897), the claim is offered where no owner row exists (§898), the close-readiness threshold has a currency (§899), and the late-fee and off-contract checks have substantiation rows. Opened four (c): the Pillow upgrade that ends the ImageMath ignore (§900), the handover-invitation branch of the partner re-send, a per-organisation close-readiness threshold, and a live FX call on every close-readiness read. Before that, 2026-12-22 (#899, decisions §892–§896), 161 → 158. Closed four (c) entries: a client that has signed in to an address before keeps its own password budget (§892); the frontend missing-asset alarm counts 404s under `/_app/` only (§894); the punch-out shared secret is sent only to the supplier host it was entered for (§895); and uploaders seeing the email-intake address, which §770 had already resolved. Narrowed two: the main catalogue has room again, leaving the gated total (§893), and SYSPRO, Blackbaud FE NXT and Sage Accounting (ZA) page their listings, leaving Sage Accounting v3.1 (§896). Opened one (c): the punch-out start refusals are not yet translated. Before that, the same day (#898, decisions §887–§891), 152 → 161. Closed five (c) entries: admins hear of a bounced extension email (§887), personal data in neither the export nor the erasure (§888), which vendor a moved change request was raised for (§889), sessions that name no workspace (§890) and the loose ends of the open-records hold. Opened twelve (c) and two (b). Before that, the same day (#898, decisions §882–§886), 148 → 152. Closed five (c) entries: typed text in every mail (§882), one schema for stored approval levels (§883), the lock order of invitations (§884), a signature a later level needs (§885) and the recurring anomaly check under a lock (§886). Opened nine (c). Before that, the same day (#898, decisions §877–§881), 146 → 148. Closed five (c) entries: closure and leave lock order (§877), the conflict check before a chain starts (§878), privacy requests in an export (§879), a bounced extension email (§880) and links in email free text (§881). Opened six (c) and one (b). Before that, the same day (#889, decisions §872–§876), 147 → 146. Closed six (c) entries: every workspace row a leave, an erasure or a removal needs is locked at once (§872), switching a workflow on and recalling an approval ask who is left to approve (§873), a person is emailed about an extension (§874), `auth.account.erased` is queued with the deletion (§875), and a deleted member's waiting erasure says what remains (§876). Opened five (c): a bounced extension email reads as sent, an email's free text can carry a link in a non-Latin script, a chain's conflict check misreads a level needing two before it starts, closing a workspace can deadlock with a leave, and an export leaves out privacy requests. Before that, the same day (#889, decisions §867–§871), 139 → 147. Closed one (c) entry: a person whose own erasure is deferred is told each workspace's answer date and whom to ask, and an admin can record an Art. 12(3) extension (§867). Narrowed two: assignments and approver seats go to the workspace's owner on a leave or an erasure (§868) and a failed close in another workspace is retried by a sweep (§869), leaving the person's own deletion without an admin-side counterpart; Sage Intacct (§870) and Merge.dev (§871) page their listings, leaving three adapters. Opened nine (c): a leave or an erasure takes some control-plane locks after tenant ones, a recalled approval can name only people who cannot sign it, switching a workflow on does not check its approvers, an extension is not emailed to the person, a workflow handed to an owner who enters invoices can leave theirs with no approver, signing an unrestricted early level uses up a later seat, `auth.account.erased` can be lost, an admin's delete leaves a deferral standing, and Intacct's key comparison is unconfirmed. Before that, 2026-12-20 (#889, decisions §862–§866), 141 → 139. Closed two (c) entries: a run's creator can no longer release a held payment from their own run (§862), and the edit screens grey a paid invoice's money and payee while the phone localizes the three paid-invoice refusals (§863). Narrowed three: the admin's delete has the erasure override's rule and the person's leave sends them to an admin (§864), leaving the person's own account deletion; Business Central pages both listings (§865), leaving five adapters; and admins are told of a person's own deferred erasure with the date an answer is due (§866), leaving the person-facing notice and a recorded extension. Before that, 2026-12-20 (#889, decisions §857–§861), 142 → 141. Closed two (c) entries: a delegate's approval fills an `all`-mode seat (§858), and the supplier-portal sign-in keeps the business name hidden by the operator's decision (§861). Replaced one: amount edits on an invoice that has a payment are refused (§857), leaving the edit screens that do not grey the frozen fields. Narrowed two: a deferred erasure has an audited admin override (§859), leaving the delete, the leave and the person's own deletion, and its part (2) is gone since every held kind links to its list; NetSuite pages both listings and QuickBooks' "(deleted)" look-up ignores case and spacing (§860), leaving six adapters, the persisted cursor and a sandbox check. Opened one (c) from the money-path review: a run's creator can release a held payment from their own run. Before that, 2026-12-19 (#889, decisions §852–§856), 144 → 142. Closed three (c) entries: a refused removal links its approval steps to `/invoices?steps_on=` (§852), so every kind now has a list; a re-read of an invoice that has a payment writes nothing and lands at review (§853); and a refresh withdraws an open `billing_drift` or `price_variance` row its findings no longer support (§856). Narrowed the three-decimal entry: Business Central compares its own draft's lines before posting (§854), and the advanced-search amount range names its currency on web and mobile (§855), which removes the money-input bullet. Opened one (c) from the money-path review: a person can still change the amounts of an invoice that has a payment. Before that, 2026-12-17 (#889, decisions §843–§851), 144 → 144. Closed one (c) entry: a currency set later re-rounds the stored lines the flush does not hold (§849). Opened one (c) from the second review: a re-read of an invoice that has a payment still overwrites its header amounts. Narrowed two: a refused removal now links supplier-portal logins (§847), leaving approval steps; and the three-decimal entry's ERP bullet narrows to Business Central's line-level rounding on an unlisted currency (§848, §851) and its money-input bullet to the advanced-search range (§850). Earlier the same day, 144 → 144. Closed one (c) entry: an optimizer run reads its offers' invoice status and due date in two statements (§845). Opened one from the money-path review: an invoice whose currency is set later leaves its unloaded lines at three places. Narrowed two: a refused removal now links goods receipts and quality inspections (§843), and the three-decimal entry loses its flush-hook bullet (§846) while its ERP bullet narrows to the payment write-backs (§844). Before that, 2026-12-16 (#888, decisions §835–§842), 146 → 144. Closed three (c) entries: a supplier-portal login is marked erased by `vendor_users.erased_at` (§839), a list of discount offers proves its currencies in one grouped read (§841), and the card settings panel takes the webhook signing secret and shows the per-tenant URL (§842). Opened one (c): an optimizer run still reads per offer for settlement status and due date. The three-decimal entry also lost its reporting-rollup and request-body bullets (§840). Narrowed two: the refusal-links entry tracks three kinds with no workspace-wide list after §835 split the mixed ones, and the three-decimal entry tracks what §836–§838 and §840 leave (unchecked ERP precision, the flush hook's parentless rows, the advanced-search range, outbound e-invoices). Before that, 2026-12-14 (#887, decisions §834), 147 → 146. Closed one (b) entry: the lockfile workflow's credential whose pushes retrigger CI, now the organization's lockfile-sync GitHub App token (§834). Before that, 2026-12-14 (#879, decisions §824–§833), 147 → 147. Closed seven (c) entries: the control-plane account-leak check (§828), the erased-account marker (§829), the card webhook tenant scan (§830), contract PO lines over the total and unproven vendor-wide discount currency (§831), the untimestamped relay signature (§832), and the billing-drift queue label (§833). Opened two (c): the card panel has no webhook secret or URL, and platform-program card routing (§830). Opened two (b): move card tenants to per-tenant webhook URLs (§830), and retire the v1 relay signature (§832). Opened three (c) from the round's review: a billing-drift row that outlives its findings, a query per discount offer, and portal logins still marked erased by address. Narrowed two: the three-decimal entry tracks what §824–§826 leave, and the refusal-links entry tracks four kinds after §827. Before that, 2026-12-13 (#874 round 5, decisions §820–§823), 150 → 147. Closed three (c) entries: a post-commit job cannot outlive a rollback or a close without commit (§821); the held ERP figure read is durable in Lambda extraction mode (§822); three-decimal currencies are stored to the fils (§823). Narrowed three: a refused delete or erasure now links seven of its kinds, and the entry tracks the four mixed ones (§820); the older three-decimal entry tracks what migration 0183 leaves (§823); the #864 test backfill leaves only the conftest account-leak check. Before that, 2026-12-13 (#873 round 4, decisions §815–§819), 152 → 150. Closed four (c) entries: a push that raises after adopting its bill is unwound and retried, not committed half-landed (§815); a cleared blocker's ERP figure read runs after the decision commits and the one-click reads before its locks (§816); the e-invoice buyer's city, postal code, country and email are validated company-profile fields (§817); a workspace can turn off or shorten the phone's device session (§818). Narrowed one: a refused delete or erasure now links four of its kinds to their lists, and the entry tracks the seven still count-only (§819). Opened one (c) from the round's money-path review: in Lambda extraction mode the post-commit ERP figure read may be cancelled with the handler's loop, leaving its hold's pending mark (§816); and from the round's test pass: a post-commit job queued before its session began a transaction survives that session's rollback. Before that, 2026-12-12 (#873 round 3, decisions §810–§814), 155 → 152. Closed six (c) entries: a late clearing on a cancelled card survives the invoice delete (§810); `settings.company.name` is neither read nor stored (§811); a local re-drive cannot post beside its own living job (§812); the ERP payment re-attempt reads the bill before its own locks, and `/retry-failed` decides under the invoice lock (§813); the Home exceptions-holding-a-payment figure counts only flags on a payable invoice (§814). Opened three (c): a cleared blocker's ERP re-attempt still reads under its caller's locks (§813); the e-invoice buyer reads company keys no screen writes (§811); a push that keeps its claim and then raises in its own transitions commits a half-landed success (pre-existing, found in §812's review). Before that, 2026-12-12 (#873 after merging #871, decisions §796, §807), 156 → 155. Closed one (c) entry: an idle phone gets no push (§796's device session keeps the session, and so the push registration §807 ties to it, alive for 30 days between uses). Before that, 2026-12-12 (merged main's #871 into #873, decisions §796), 155 → 156: #871 opened one (c) entry (a workspace cannot shorten or turn off device sessions). Before that, 2026-12-12 (#873 round 2 continued, decisions §805–§809), 156 → 155. Opened two more (c) from the money-path review: the ERP-reported re-attempt reads the ERP under its locks; `/retry-failed` decides its gates without the invoice lock. Closed six (c) entries: the auto-send re-drive is claimed in the transaction that decides it; the escalation sweep opens one chain conflict; notification recipients load only for a named workspace; a push registration lives only as long as its session; the phone's Home names the billed total and lists the web's to-dos; a workspace's name reaches a mail only through the filter. Opened three (c): a local-mode re-drive beside its own still-living job; an idle phone gets no push; `settings.company.name` is an unchecked second name. Before that, 2026-12-12 (#873 round 2, decisions §802–§804), 159 → 156. Closed three (c) entries: a card run no longer converges onto a card naming a voided payment; record-outside, invoice delete and the ERP payment records lock payment before invoice; the billing-drift thresholds have their own audited writer. Extended the late-clearing entry with the sized design. Before that, 2026-12-12 (#873, decisions §798–§801), 158 → 159. Closed four (c) entries: the billing-drift thresholds now have a settings panel; fake-erp's reset is scoped to a QuickBooks realm; the card webhook locks payment, invoice, card like every other card path; catalogs code GL through the one shared resolver. Opened five: four (c) (a converge onto a card still naming a voided payment; a late clearing dropped after its invoice is deleted; record-outside and invoice delete still lock invoice before payment; the thresholds save can still lose a concurrent enrichment change) and one (a) (each card processor's endpoint-disable policy). Before that, 2026-12-11 (#866 round 2, decisions §776), 171 → 172. Opened one (a) entry: the nightly live Claude contract check waits on its repository secret, and its QuickBooks half on a sandbox company. Before that, 2026-12-10 (#864, decisions §767–§768), 168 → 172. Opened four (c) entries: a second factor enrolled before a workspace began requiring one is accepted as it stands; a person can leave or delete their account as soon as what they approved is paid, and the workspace then shows no name for their rows; wrong passwords for an address stop it signing in on every workspace it belongs to; some mails still print a workspace's name as typed. Extended the deferred-erasure entry (holds another person puts on someone; finding the records behind a count), restated the first-factor entry for §768, and pruned the router-import loose end of the open-records hold (the gate now lives in `services/vendor_change_controls`). Before that, 2026-12-10 (#864, decisions §763–§766), 167 → 168. Opened one (c) entry: a shared account's e-mail address has no change route. Narrowed three (c) entries, closing none: the profile form no longer offers a rename it would be refused, so what is left is the person nobody can rename; the deferred-erasure entry names the hold no admin action clears and the best-effort close in another workspace; and the API docs now list the open-records refusals. Before that, 2026-12-10 (#864, decisions §754), 161 → 166. Closed one (c) entry: an erasure now clears delegations and ends the out-of-office alike for a sole and a shared member. Opened five (c) entries (a deferred erasure has no lapse or override; nobody is notified of a person's own deferred request; the legal pages and RoPA do not mention the deferral; loose ends of the open-records hold; the Home figure counts exceptions where the run gate counts invoices) and one (b) entry (check delegations once the release carrying migration 0178 has rolled). Before that, 2026-12-10 (#864, decisions §757–§761), 157 → 161. Opened four (c) entries: session records with no workspace are still visible to every workspace (remove the branch after the release); a first second factor is still enrolled from any session on a sole account; a passkey under the shared platform host shows its label and last use in every workspace; and someone who signs in only through an identity provider cannot rename themselves. Before that, 2026-12-10 (#864, decisions §755, §756), 157 → 157. Narrowed two (c) entries, closing neither: a push registration now outlives its session only on a phone that never registers again, and an erased sole member differs from an erased shared one only in what the erasure does with delegations. Before that, 2026-12-10 (#864, decisions §753), 158 → 157. Closed one (c) entry: a password set through a reset link is now audited in the workspace that issued the link. Before that, 2026-12-10 (#864, multi-workspace membership phases 4 and 5, decisions §717–§752), 147 → 158. Closed one (c) entry: multi-workspace membership (the switcher, the picker and the per-account vs per-membership audit are built; what each left open is its own entry now). Opened eleven (c) entries: a push registration can outlive its session; the workspace lookup cannot be sent from the phone; three-decimal currencies are stored to two decimals; an erased account is marked only by its address; the notification dispatcher's unscoped branch; a later export by id still tells an erased sole member from a shared one; personal data in neither the export nor the erasure; a forced sign-out writes a second `auth.logout` row; the end-to-end helpers' hardcoded database port; paths #864 left without a test of their own; and a password set through a reset link audited in the account's oldest workspace. Opened one (b) entry: drop the four `users` columns migration 0178 left behind. Corrected one (c) entry: the gated web bundle total has about 2.4 KB left, measured on #864 with `main` merged in. Before that, 2026-12-09 (the landing pages in all six locales, decisions §716), 147 → 147. Narrowed one (c) entry: the landing pages' copy is now catalogued in every locale, so what stays open is that the prerendered public website is English to a crawler (no locale-prefixed pages or `hreflang`), and that no native speaker has reviewed the translations. Before that, 2026-12-09 (the bundle margin after #860's trim), 147 → 147. Corrected one (c) entry: the gated web bundle total has about 2 KB left, not under 100 bytes, since #860 made /payments' run detail dialog its own chunk. Before that, 2026-12-09 (#861 portal-login deactivation, decisions §715), 147 → 147. Closed one (c) entry: a supplier-portal login could not be removed from the vendors page (removing one now deactivates it, from Portal users). Opened one (c) entry: the gated web bundle total has under 100 bytes of its budget left. Before that, 2026-12-09 (#860 the help-audit defects, decisions §712–§714), 145 → 147. Opened two (c) entries: a supplier-portal login cannot be removed from the vendors page, and the card webhook and the void / run card leg lock in opposite orders. Before that, 2026-12-09 (#858 the public website for search engines, decisions §711), 143 → 145. Closed one (b) entry: Approve / Reject from the approval email in production (the signing key shipped with v0.11.0 on 2026-12-08 and a live approval email was checked). Opened two (c) entries: the public website is English to a crawler (and the landing pages are English to everyone), and the frontend 404 alarm now counts unknown paths on the apex. Opened one (b) entry: apply the CloudFront router after the release that ships the prerendered pages, then register the site with Google and Bing. Before that, 2026-12-08 (#855 the api rolled side by side, decisions §710), 140 → 143. Opened three (c) entries: two sweep paths that are not safe on two replicas at once (the auto-send re-drive, the approval-chain conflict exception), which a deploy now runs for a minute, and in-process extraction jobs past the shutdown drain. The third such path, the ERP connection-health notices (on in production), was fixed in the same PR rather than deferred. Before that, 2026-12-08 (#852 backed ownership claims, decisions §709), 141 → 140. Closed two (c) entries: the largest main locale catalogue at its 100 KB ceiling (the /adaptive and /experiments copy moved to the settings slice; the largest main chunk is 97 KB) and an owner who keeps the `admin` role being displaceable only by their own transfer (claims can now be backed). Opened one (b) entry: set the DNS resolver and the platform-support workspace in production. Before that, 2026-12-08 (#839 round-6 fixes, decisions §703), 140 → 141. Opened one (c) entry: the largest main locale catalogue has about 130 bytes left under its 100 KB per-chunk ceiling. Before that, 2026-12-08 (#839 round-5 fixes, decisions §703), 140 → 140. Closed one (c) entry: card and ERP webhooks dropping deliveries for a suspended credential, which now defer a delivery that verifies (503) as the payment webhook does. Opened one (c) entry: an owner who keeps the `admin` role cannot be displaced except by their own transfer (#852); the single-admin partner firm's missing notice joined the out-of-band proof entry. Before that, 2026-12-08 (#839 final verification, decisions §703), 135 → 140. Opened five (c) entries: no proof that a partner-named owner is the client, a partner's re-send replacing the link a new owner is about to use (fraud round-4 N7), a former partner-path person who becomes the client's employee, card and ERP webhooks dropping deliveries for a suspended credential, and no button for a claim with no owner or a stale handover. Before that, 2026-12-07 (#839 round-3 reviews, decisions §703), 134 → 135. Opened one (c) entry: control-weakening settings are not suspended when their writer leaves. Before that, 2026-12-07 (the Android release from our API, decisions §708), 135 → 134. Closed one (c) entry: the Privacy Policy not naming GitHub for the download page and the update check, which no longer contact GitHub (the API reads the manifest), so there is nothing to name. Before that, 2026-12-07 (the Android website download, decisions §707), 134 → 135. Opened one (c) entry: the Privacy Policy does not yet name GitHub for the download page and the update check. Before that, 2026-12-07 (customer journey J01, decisions §705), 135 → 134. Closed one (c) entry: journey step 4g (J01), whose `fixme` this change lifts. Before that, 2026-12-06 (the #797 re-check, PR #824, decisions §700), 132 → 135. Opened one (c) entry, the paid date missing from Payment History, and two (b) operator steps: the production email-approval signing key and switching on mobile push (FCM). Before that, 2026-12-06 (post-deploy extraction smoke, decisions §699), 131 → 132. Opened one (c) entry: the ECS pipeline has no extraction smoke. Before that, 2026-12-06 (PR #827 merged with the customer journey suite, decisions §697), 131 → 131. Opened two (c) entries: a re-uploaded file not recognised until it is read (F05), and the amount floor approving an intake draft for the manager who edited it; closed two: journey steps 3b (F02) and 6b (F05), whose `fixme` this change lifts. Before that, 2026-12-06 (the customer journey suite, PR #831), 124 → 131. Opened seven (c) entries, one per journey step left as `test.fixme` until its fix lands (F02, F05, F06, F07, F08, F12, and J01, which the suite found). Before that, 2026-12-05 (issue #808, decisions §681), 127 → 129. Opened two (c) entries: renewal for supplier-portal sessions and for the mobile app. Before that, 2026-12-04 (rounds 64–65, PR #798, decisions §668–§677), 108 → 127. Opened 19 (c) entries for what those rounds left: Browser Back and the search hint on invoices, the uploaders' intake address and the supplier DSAR note (both security calls), verified chat identity, mobile payments and CFO notices, a run deep link, the email money fragment, a queue currency filter, remittance render concurrency, the default rail, loose request fields, undeclared refusals, the scan's 402s, mobile zero-role invites and the fallback refusal wording. Before that, 2026-12-04 (round 63, PR #798, decisions §664–§667, §678), 104 → 109. Opened five (c) entries: a mobile step-up prompt, an unaudited TOTP outage, a timestamped email-intake relay signature, the browser-binding helpers' shared home, and the unbuilt `specific` round-robin; the custom-role step-up and the shared processed-events table were opened and closed in the same round (§678, §666). Before that, 2026-12-04 (round 62, PR #798, decisions §658–§662), 100 → 104. Opened four (c) entries: the punch-out shared secret's catalog-set destination, no settings panel for the seven newly sealed keys, the ERP webhooks' own copy of the unseal budget, and `PATCH /organization` replacing a nested `compliance.sanctions` block whole. Before that, 2026-12-04 (v0.9.0 deploy), 101 → 100. Closed the (b) duplicate-pending check before migration 0160: production held one tenant with no duplicate pending vendor change requests, and 0160 applied. Before that, 2026-12-04 (round 61, PR #794, decisions §653–§657), 91 → 101. Closed the punch-out session's USD default (§657, migration 0161); opened eleven (c) entries, five from the lanes and six from the review (recording a payment's USD figure for the 1099, a failure-paused template dropping its period on resume, `generate-now`'s 500, a contract PO's lines exceeding its total, one person raising and drawing a contract cap, the unvalidated contract owner). The five from the lanes: the international-tax report's missing writer and entity scope, the recurring anomaly check's LLM call under lock, `last_period_key` moving backwards, contract create's USD default, and vendor-wide discount offers' unproven currency. Before that, 2026-12-03 (round 60, PR #794, decisions §647–§652), 84 → 91. Opened six (c) entries from the audit lanes and their review (a report mixing entities in the consolidated view, a product call; a deleted expense's receipt left in storage; the two GL-account resolvers' NULL-entity rule; a punch-out session's USD column default; a merged duplicate's bank-change request losing its origin; one close-readiness threshold read in every run's currency) and one (b), the duplicate-pending check before deploying migration 0160. Before that, 2026-12-03 (round 59, PR #794, decisions §642–§646), 89 → 84. Closed: the void holding rows' borrowed sentence (§642), an AP user's lone vendor-email change, ERP vendor sync included (§643), dunning's lost audit row (§644, migration 0158), `po_number` / `payment_method` editable after approval (§645) and the unheld void of a settled payment (§646). Before that, 2026-11-28 (round 54, PR #777, decisions §611–§617), 82 → 80. Closed: the commerce store-claim unique index (migration 0154, §613) and the conflict sentence's level quoting (§612). The invoice-door void's crash window (§611) was replaced by an entry for the sentence its holding rows borrow, and the over-bound listing entry narrowed (§614, §615). Before that, 2026-11-28 (rounds 52–53, PR #777, decisions §593–§610), 82 → 82. Closed: the orphan-bill lookup for the remaining adapters (§597–§601), an unflagged pushed bill's void (§595), the OAuth-only commerce platform (§596), the sub-processor notice that reaches nobody (§594), the commerce panel's consent outcome (§605), and the `lambda`-mode workspace closure (§609). Opened: the `/adaptive` view tabs (needs a mockup, §593), the commerce store-claim unique index (§605), the sweep-alert owner steps, moved from (c) to (b) (§604), and two from the money-path review: an invoice-door void interrupted by a crash, and the conflict sentence's level-name quoting (§595, §606). Narrowed in place: the rename-script hang (§602), the unrecorded provider subscription (§608) and the over-bound listing sync (§610). Before that, 2026-11-25 (round 51, PR #773): the viewport floor and breakpoint scale (§590, #432) closed the ad-hoc-breakpoints entry, and the absent-bucket-file fallback in `feoh_fetch_secrets` (§591, #735) opened one (c) entry (make the fetch mandatory once every VM fetches), and the stored-document cleanup (§592) closed the deleted-invoice documents entry, taking the file from 83 → 82. Before that, 2026-11-25 (round 50, PR #772): the write-back reservation and the not-ours credit void (§584), the pending-credit flag (§585) and inbound PEPPOL records (§586) closed four (c) entries; the inbound-records lane opened one (stored documents left in object storage after an invoice delete), taking the file from 86 → 83. Before that, 2026-11-25 (round 49, PR #772): the recall of a sent or routed invoice (§573), the partner capability (§574) and the discount vendor credit (§575) closed their (c) entries; the Xero shared-key adoption (§572) and the Sage orphan lookup (§576) narrowed theirs; the gate opened four (c) entries (the balance-open flag while our discount credit is pending; inbound PEPPOL records on delete; a void racing the payment write-back; an ERP-edited discount credit blocking its void), taking the file from 85 → 86. Before that, 2026-11-25 (round 48, PR #772): the pre-approval draw-down (§563), the approver rule (§564) and the overdue readings (§565) closed their (c) entries; the Xero/NetSuite orphan lookup (§566) and the Merge deleted-bill read (§567) narrowed theirs; the round-48 gate opened one (c) entry (the Xero push adopting a shared-key bill), taking the file from 87 → 85. Before that, 2026-11-25 (round 47, PR #771): the out-of-order card lapse and clearings after settlement (§554) closed their (c) entries and the orphan-bill lookup (§556) narrowed the flag-after-posting entry; the Cookie Notice review opened one (c) entry for counsel (hCaptcha and the strictly-necessary exemption), taking the file from 88 → 87. Before that, 2026-11-25 (round 46, PR #771): the lapsed card authorization (§544) and the ERP void's held row locks (§545) closed their (c) entries; Business Central (§546) narrowed the sync-back entry; the card gate opened two (c) entries (out-of-order lapse, clearings after settlement), keeping the file at 88. Before that, 2026-11-25 (round 45, PR #771): the card-leg coverage rule (§537) closed its (c) entry; NetSuite status sync (§536), the flagged-bill ERP void (§539) and the Merge read-back sweep (§540) narrowed theirs; the ERP void gate opened one (c) entry (row locks held across the ERP calls) and the card gate one (a lapsed authorization leaves the card `charged`), taking the file from 87 → 88. Before that, 2026-11-25 (round 44, PR #771): the DEK-cache exemption (§527) and the generic-route status poll (§528) narrowed the ERP webhook entry to Merge's read-back sweep; the money-path gate opened one (c) entry (an unspent run card leg counts as paid), taking the file from 86 → 87. Before that, 2026-11-25 (round 43, PR #771): the merged QuickBooks row (§524) and the /organization panel extraction (§526) closed their (c) entries; the ERP webhook limiter (§525) narrowed its entry to the recovery sweeps, taking the file from 88 → 86. Before that, 2026-11-25 (round 42, PR #771): the per-line receipt valuation (§519), the memo-offer link (§520), the call-budget re-send sweep (§521), the workspace lookup (§518), the supplier help search (§517) and the shared radio-card class (§516) closed their (c) entries; the memo-offer link opened one (b) operator check before its first run, taking the file from 93 → 88. Before that, 2026-11-25 (round 41, PR #768): the SCIM token (§510), out-of-office delegation (§511) and PO match rules (§512) panels closed the "settings with no screen" (c) entry; the delegation gate review opened one (c) entry for the operator (delegation on `parallel_mode: "all"` levels), keeping the file at 93. Before that, 2026-11-24 (round 40, PR #768): the server-side Terms / Privacy gate (§505) closed the re-prompt entry; the /vendors row re-read (§506) and the corporate-card counts endpoint closed their (c) entries; the portal help section (§508) narrowed the help entry, taking the file from 96 → 93. Before that, 2026-11-24 (round 39, PR #768): /admin/partner joined the layout-shift budget, closing that (c) entry; the portal re-prompt (§500) narrowed the acceptance entry to the server-side gate; the /organization panels (§502), the mobile Help row (§503) and the Merge.dev read side (§504) narrowed theirs, taking the file from 97 → 96. Before that, 2026-11-24 (the UI/UX round folded in from #769, PR #768): its /vendors lane opened one (c) entry (a row Verify / Reject reloads only page 1) and its gate one (a counts endpoint for corporate-card transactions), +2. Before that, 2026-11-24 (round 38, PR #768): the web and mobile accept steps (§497, §498) and the supplier-portal Privacy Policy acknowledgement (§499) narrowed the re-prompt entry; /discounts, /tax, /admin?tab=roles and /adaptive joined the layout-shift budget, narrowing that entry to /admin/partner; the portal lane opened one (c) entry for counsel (supplier terms of use) and the gate review one for the CISO (blanking a supplier's IP in retained audit rows on erasure), taking the file from 93 → 95 (97 with the UI round). Before that, 2026-11-24 (round 37, PR #768): stamping no-realm links `"mock"` (§496) closed the mock-sync (c) entry; keying Blackbaud FE NXT GL links by `account_id` (§494) narrowed the vendor-linking entry to one Sage Intacct sandbox push; signup acceptance (§495) narrowed its entry to the in-app re-prompt screen, the supplier portal and mobile; the /audit and /admin/webhooks layout work narrowed the layout-stability entry; the gate review re-opened the post-0115 mock NULL-link risk §496 had closed and added one entry for the acceptance records' retention period, taking the file from 92 → 93. Before that, 2026-11-24 (round 36, PR #768): translating the virtual-card statuses and the inspections tab's `LoadError` + Retry closed their two (c) entries; refusing a CSV vendor code more than one vendor claims (§491) and keying Sage Intacct GL links by record key (§492) narrowed the vendor-linking entry to Blackbaud FE NXT; reading ten platforms' developer terms narrowed the breach-runbook entry to the Intuit and Merge.dev channels and Sage Intacct's non-public agreement, taking the file from 94 → 92. Before that, 2026-11-22 (round 35, PR #748): the mobile suggestion Dismiss verdict closed the restated-predicates (c) entry and sizing every /payments table closed the payment-queue entry; the connected-platform breach step and the /goods-receipts layout budget narrowed their entries (the CSV vendor-code change was reverted out of the round after its money-path review); the round opened two (c) entries (virtual-card statuses untranslated, the inspections tab's toast-only load error), keeping the file at 94. Before that, 2026-11-21 (round 34, PR #748): dropping the deepmerge patch, its ignores and its guard after the advisory's withdrawal (§484) closed its (c) entry; stating the overdue population once (§485) closed the dashboard-predicate entry and opened one narrower (c) entry, the surfaces that still time "overdue" differently; the vendor ERP-link index (§486), the remaining action verdicts (§487) and the locale-sized tables each narrowed their entry, taking the file from 95 → 94 (merged after main's billing and Xero follow-up changes). Before that, 2026-11-21 (branch clean-up): two (c) entries the Xero developer terms add (a 24-hour breach notice to Xero; no record of Terms acceptance at signup), written 2026-10-20 on a branch that was never pushed, are now tracked, taking the file from 93 → 95. Before that, 2026-11-21 (plan-change price confirmation, §482): the (a) Stripe entry now also names the restricted key's Invoices: Write grant the preview needs and checking each test-mode first invoice against the confirmed figure, keeping the file at 93. Before that, 2026-11-21 (billing go-live fixes, PR #751): reworking the plan picker's radio cards found other modal dialogs that probably inherit the same stacked-label style, opening one (c) entry and taking the file from 92 → 93. Before that, 2026-11-21 (live Stripe subscriptions, §480): creating, amending and canceling the customer's Stripe subscription on a plan change closed the (c) entry for live billing having no subscription to invoice against, and the (a) Stripe entry now lists the operator configuration that remains, taking the file from 92 → 91; the money-path review of the same change opened the (c) entry for a Stripe subscription a crashed plan change left unrecorded, taking it back to 92. Before that, 2026-11-21 (v0.4.0 release): running the 0138 email-collision queries against the control plane and every production tenant (none found) and setting the repository variable `SIGNUP_ENABLED` before the release closed two (b) entries, taking the file from 95 → 93; applying the certificate canary the same day (its first run passed) closed a third, taking it to 92. Before that, 2026-11-20 (PR #738 hand-off): tracking what the round left for the operator and the next round opened two (b) entries (run the 0138 email-collision queries before deploying; apply the certificate canary) and one (c) entry (the dashboard overdue predicate written twice), taking the file from 92 → 95. Before that, 2026-11-20 (round 33, sanctions false positives): an audited adjudication of one screen result under `vendor.sanctions.adjudicate` (§477, migration 0139) closed the (c) entry for a vendor whose screen keeps returning `match` or `review`, taking the file from 93 → 92. Before that, 2026-11-20 (round 32 gate, fixed tables sized per locale): sizing the ten newer `fixed` tables to their longest locale opened the (c) entry for the six older ones still sized to English, taking the file from 92 → 93. Before that, 2026-11-20 (round 33, white-label accent per theme): deriving the brand accent shown in each theme, darkened or lightened until it clears 4.5:1 as text, and reporting both themes on `/organization` (§478) closed the (c) entry for a white-label accent that is one colour for both themes and checked as text in neither, taking the file from 93 → 92. Before that, 2026-11-20 (round 33, certificate canary): the hourly CloudWatch Synthetics canary on `api.`'s Let's Encrypt certificate (`infra/canary.tf`, paging under 14 days to expiry; built, applying it is an owner step) closed the (c) entry for nothing watching the certificates Caddy holds on the VM, taking the file from 94 → 93. Before that, 2026-11-20 (round 33, Postgres healthchecks): probing every Postgres healthcheck over TCP (`pg_isready -h 127.0.0.1` in `backend/docker-compose.yml` and CI's service containers, guarded by `backend/tests/test_postgres_healthchecks.py`) closed the (c) entry for the socket-form probe reporting the initdb server as ready, taking the file from 95 → 94. Before that, 2026-11-20 (round 32, invoice currency default): naming the currency at every fixture and seed `Invoice(...)` and dropping the model's USD constructor fallback (§476) closed the (c) entry for an omitted currency still read as USD, taking the file from 96 → 95. Before that, 2026-11-20 (round 32, mobile overdue tap-through): `GET /api/invoices?overdue=true`, filtered on `services/open_ap_due.overdue_invoice_ids`, and the mobile Overdue card opening the Invoices tab on it closed the (c) entry for the card's missing tap-through, taking the file from 97 → 96. Before that, 2026-11-20 (round 32, email case): migration 0138's unique index on `lower(email)` for `users` and `vendor_users`, refusing on a collision for the operator to resolve (§475), closed the (c) entry for addresses not case-insensitively unique in the database, taking the file from 98 → 97. Before that, 2026-11-20 (round 32, invoice PO-number index): `ix_invoices_po_number` (migration 0137) closed the (c) entry for the budget PO-relief join reading an unindexed `invoices.po_number`, taking the file from 99 → 98; its plan test pins the index shape, and no latency was measured. Before that, 2026-11-19 (round 31, currency fail-closed): requiring `currency` on `POST /api/invoices` (§473, amended) closed the (c) entry for an omitted currency booked as USD, taking the file from 100 → 99. Before that, 2026-11-19 (round 28 gate, currency unknown): the gate review of §473 closed the (c) entry for a PO flip booking USD on a currency-less PO and the (c) entry for `invoice_warning_catalog._coerce` printing USD for an unknown currency, and opened one, `POST /api/invoices` still defaulting an omitted currency to USD, taking the file from 101 → 100. Before that, 2026-11-19 (round 28, currency unknown): NULL as the unknown invoice currency (§473, migration 0136) closed the two (c) entries for a missing code read as USD and for rows already holding `""`, and opened two (the `Invoice` constructor's USD fallback kept for test fixtures, and `invoice_warning_catalog._coerce` still printing USD for an unknown currency), keeping the file at 101. Before that, 2026-11-19 (round 28): the contract currency finding `contract_currency_mismatch` (decisions §472) closed the (c) entry for a contract limit that says nothing about an invoice in another currency, or in none, taking the file from 102 → 101. Before that, 2026-11-19 (round 28, public-DNS smoke): `vm-deploy.yml`'s new `smoke` job, `deploy/smoke.sh` from the runner through public DNS, closed the (c) entry for the VM release never asking `api.` from outside and opened one (b) entry, confirming the repository variable `SIGNUP_ENABLED` it reads, keeping the file at 102. Before that, 2026-11-19 (round 27, mobile overdue): `overdue_*` / `due_soon_*` on `GET /api/dashboard`, counted by `services/open_ap_due` with the cash forecast's predicate, and the mobile Overdue card closed the missing-overdue-count (c) entry and opened its narrower residual, the card's missing tap-through, keeping the file at 102. Before that, 2026-11-19 (round 27, #728): GitHub withdrew the deepmerge advisory §352 patches around, which opened one (c) entry, deciding whether the patch, both ignores and the guard go, taking the file from 101 → 102. Before that, 2026-11-19 (round 26): the cumulative receipt-leg warning `po_billed_beyond_receipt` (§470) narrowed the pro-rata receipt-leg (c) entry to per-line valuation, keeping the file at 101. Before that, 2026-11-19 (round 26, Label in Name): rewording the seven aria-labels so each begins with, or contains, its button's visible text in every locale emptied the Label-in-Name guard's gap list and closed its (c) entry, taking the file from 102 → 101. Before that, 2026-11-19 (round 25, UI fixes): the Label-in-Name guard (`frontend/src/lib/a11y/labelInName.test.ts`) opened one (c) entry, the seven aria-labels that do not contain their button's visible text in some locale, taking the file from 101 → 102. Before that, 2026-11-19 (round 25): the cross-invoice over-billing warning `po_billed_beyond_total` (§469) closed the (c) entry for a PO flip billed again by an ordinary invoice, taking the file from 102 → 101. Before that, 2026-11-18 (round PR #736, round 24): refusing a PO flip the vendor has already invoiced (§468) opened one (c) entry, the reverse order (flip, then an ordinary invoice for the same PO), taking the file from 101 → 102. Before that, 2026-11-18 (v0.3.0 deploy, #733): the payee fingerprint key was provisioned and v0.3.0 deployed with it, closing one (b) entry and taking the file from 102 → 101. Before that, 2026-11-18 (round 21, mobile dashboard): moving `admin_users`, `inspections`, `workflows`, `vendors`, `org_settings` and `adaptive` onto the shared `LoadErrorState` closed one (c) entry, taking the file from 103 → 102. Before that, 2026-11-18 (round PR #732, round 20, UI/UX): fixed column widths on /payments, /purchase-orders and /gl-accounts closed one (c) entry and the table-driven layout-shift budget narrowed another to the unmeasured pages; the dashboard greeting and the above-the-fold spec closed two; the mobile dashboard pass opened two (the six hand-rolled mobile error blocks, the missing overdue count), taking the file from 104 → 103. Before that, 2026-11-18 (round PR #732, round 19): coded bulk-status skips and the email-OTP miss (§465), the in-app reset for an unopenable credential block and the mobile goods-receipt screen closed three (c) entries; the approval-currency fix (§466) opened one (a contract cap that raises no warning on a currency-less or other-currency invoice), taking the file from 106 → 104. Before that, 2026-11-18 (round PR #732, round 18): dropping a payment or card key on a provider switch (§464) closed one (c) entry and narrowed the unopenable-credentials entry to its missing button; the pre-paint white-label accent (§463) closed one; the admin "sign out everywhere" action narrowed the settings-without-a-screen entry, taking the file from 108 → 106. Before that, 2026-11-18 (round PR #732, round 17): the e2e teardown of payment runs and vendors closed one (c) entry; the coded payment-run and MFA refusals (§461) narrowed the English-refusals entry to the bulk-status skips, and the PATCH currency refusal (§460) narrowed the blank-currency entry to rows already blank; the ERP currency gate (§462) and the dedicated card skip closed findings of the round-16 review, taking the file from 109 → 108. Before that, 2026-11-18 (round PR #732, round 16): the run builder's `currency_unknown` refusal (§457), the detached employee forgot-password and the closure's supplier links and the TOTP test secrets (§456), `--resend-link` (§454), the recurring skip badge (§455) and the split warning's unknown invoice currency (§458) closed seven (c) entries; the run refusal opened one (the invoice PATCH still writing `""` for no currency), taking the file from 115 → 109. Before that, 2026-11-18 (round PR #731, round 15): the backfill's matching-only re-check (§446), mobile ERP prefill and split one-click (§448), supplier forgot-password (§451) and the tenant tooling's set-password link (§452) closed four (c) entries; the round opened seven (a blank currency read as USD by the run builder, the employee forgot-password timing, supplier links left at closure, no `--resend-link`, the recurring skip badge, the pyotp test secret, the blank currency in the split warning), taking the file from 112 → 115. Before that, 2026-11-17 (round PR #731, round 14): the latest payment schedule (§435), the PO currency backfill (§436), the split matched against its legs (§437), the browser OAuth connect (§438), mobile record-only (§439), overdue AP in the forecast (§440), the requisition budget picker (§441), the recurring GL re-check (§442), set-password links (§443) and sealed BYOK keys and OIDC secret (§444) closed eleven (c) entries; they opened four (a supplier forgot-password, mobile record-only's remaining gaps, the backfill's full warning refresh, the tenant tooling's temporary password), taking the file from 119 → 112. Before that, 2026-11-15 (round PR #717, round 13): the queue record booking a kept split only through its row (§426), invoice webhooks sent after commit (§427), the stranded and spent ERP push plus the `configured_at` fence (§428), mobile approve on the server verdict and bulk skip reasons (§429), the mobile ERP refusal, portable deploy scripts, the balanced NACHA offset (§432), the split PO links (§433) and the expense creator (§434) closed twelve (c) entries; the split links opened one (a warning refresh re-raising a split's `no_po` hold), taking the file from 130 → 119. Before that, 2026-11-15 (round PR #716, round 12) — the ERP push re-checking `sending_to_erp` (§410), the auto-send recovery sweep (§411), Intacct's location in the link realm (§412), the exception dialog's ERP amount and split (§413), the recall webhook event (§414, amended by §421), Xero's scope gap and contact search (§415), a new vendor opening its detail (§416), the ERP webhook matching by document id (§417), bulk approve held to review (§418), the outbound-host guard resolving imports (§419) and the approver refused on the queue (§420) closed thirteen (c) entries; they opened five (c) entries (invoice webhooks emitted before commit, "Record as paid" dropping a kept split, a push stuck with its retries spent, mobile bulk skips without a reason, the auto-send sweep unable to fence a directly configured ERP) and one (b) step (turn the auto-send sweep on), taking the file from 136 → 129; the round gate's code review then opened one (c) entry (an invoice stuck at `sending_to_erp` when its process dies before dispatch), taking it to 130. Before that, 2026-11-15 (round PR #715, round 11) — the inspector at the approval door (§404), Merge.dev's delete-account and `/sync-status` wait (§405), NetSuite's pinned client and TBA revoke (§406) and Business Central and SYSPRO's named steps (§407) closed three (c) entries (an inspector approving afterwards, a lost-response Merge push re-created, the stored-credential ERPs silent at deletion), and the per-tenant ERP webhook order (§408) opened one (a genuine delivery acknowledged and lost while the credential store is down), taking the file from 138 → 136. Before that, 2026-11-15 (round 10) — re-matching a hand-entered inspection in its own request (§401), making the pasted vendor statement's currency required (§402) and refusing a Business Central bill that pays another vendor (§403) closed their (c) entries; §401 opened one (an inspector approving afterwards with no door refusing them) and the OAuth revoke work (§400: Sage's revoke checked against Sage's own guide, Intacct's tokens revoked at tenant deletion) opened one (the four stored-credential ERPs still silent at deletion), taking the file from 138 → 137, and the Merge.dev audit fixes (§399: the `Idempotency-Key` header and pre-create lookup, line `total_amount`, coded refusals, region, the per-tenant webhook) opened one (a lost-response Merge push re-created before Merge lists it), taking it to 138. Before that, 2026-11-15 (round PR #713, round 9) — the PO status gate (§394), Sage Intacct (§395), the two-rail split (§396), BC's own lost-read draft (§397) and NetSuite (§398) closed their entries (unissued POs, BC orphan draft, two-rail split, NetSuite PO lines) and opened the next ones (Intacct's link realm ignoring `location_id`, a found BC draft posted without its `payToVendorId` checked, the exception dialog's rail picker beside a split), taking the file from 139 → 138. Before that, 2026-11-14 (round PR #712, round 8) — Sage UK (§390), Business Central (§391), the Xero webhook and check-now button (§392, amended for the QuickBooks webhook), QuickBooks' stated cash (§393) and the bulk toasts closed their entries; they opened a (b) step (register the Xero webhook) and two (c) entries (a BC orphan draft after a lost create response, a bill paid on two rails), taking the file from 143 → 139. Before that, 2026-11-13 (round PR #709, round 7) — the currency inputs, bulk-status skip codes (§387), Sage SA port (§385), receipt SoD (§389) and Xero status sync (§386) closed their entries and opened the next ones (the expense bulk toast's English count, an approver clearing their own held row in the queue, QuickBooks recording the owed amount, no Xero webhook or on-demand button, the exception dialog without the ERP amount, old Xero connections without the payments scope, a customer who becomes a supplier), taking the file from 138 → 143. Before that, 2026-11-13 (round PR #707, payee fingerprint key) — the dedicated `FEOH_PAYEE_FINGERPRINT_KEY` (§383, amended) opened one (b) entry, adding that key to production before the first deploy of this PR, taking the file from 137 → 138. Before that, 2026-11-13 (round PR #707, round 6, payee stamp) — the payee stamp (§383, migration 0128) closed the merged-then-voided re-payment entry and opened its residual, keeping the file at 137. Before that, 2026-11-13 (round PR #707, round 6) — the bank-file panel (§382) and the coded engine refusals (§380) closed their entries; the money-path gate fixes (§379) opened two (a merged-then-voided payee re-pay, the uncoded merge and engine refusals, the latter since closed) and §380 opened one (the bulk endpoint's own skip sentences), taking the file from 136 → 137. Before that, 2026-11-13 (round PR #707, gate fixes) — the round-wide gate's fix lanes opened one (c) entry, the bank-file panel hiding Verify after a switch to processor mode, taking the file from 135 → 136. Before that, 2026-11-13 (round PR #707, rounds 4–5) — the cleared-finding fingerprint (§366), DSAR complete bundle (§369), failed-push financial lock (§370), ERP grant revoke (§371), CSV import scope and currency (§372), approval recall (§374), vendor ERP unlink (§375), GL kept links (§376), card and statement currency (§377) and coded expense submit lists (§378) closed their entries and opened the next ones (a hand-entered inspection never re-matches, the pasted vendor-statement USD default, the recall's webhook / PEPPOL / mirror / redelivery edges), taking the file from 139 → 135. Before that, 2026-11-13 (round PR #707, rounds 2–4) — the deep link (§354), company picker (§355), per-ERP vendor links (§356), bulk-done gate (§357), keyed exception descriptions (§358), SAML bridge (§359), hardcoded pages (§360), expense refusals (§361), NACHA void and verify (§362, its review moved to (b)), document lock (§363), SPA off the VM (§364), zizmor lows (§365), the uploader backfill (§367), the legacy intake claim (§368) and the vendor-merge links (§373) closed their entries and opened five (GL single-slot link, the vendor-merge residual then its unlink action, expense submit's list 422s, the failed-push financial lock), taking the file from 152 → 139. Before that, 2026-11-12 (ERP names) — storing an over-long ERP name shortened and marked, and matching vendor names case and spacing aside (decisions §353), closed two (c) entries, taking the file from 154 → 152. Before that, 2026-11-11 (python-jose → joserfc) — moving the backend's own tokens to joserfc (decisions §351) closed the (c) entry for python-jose's unpatched advisory, taking the file from 155 → 154. Before that, 2026-11-11 (supply-chain scan baseline) — fixing the zizmor and osv-scanner baseline (decisions §350) opened two (c) entries, python-jose's unpatched advisory and the `$/` local-action syntax, and one (b) entry, making the scans blocking after sign-off, taking the file from 152 → 155. Before that, 2026-10-31 (round 4, test harness) — guarding mock-DB tests against the real engine (known-issues, struck) opened two (c) entries, the deploy-script tests failing on macOS and the rename script hanging across local slots, taking the file from 149 → 151. Before that, 2026-10-31 (round 4) — the follow-ups batch closed four (c) entries (the per-org host sweep, decisions §345; the missing Generate card action, §346; `/adaptive`'s Retry; two stale payment texts), narrowed the restated-predicates entry by the invoice (§347) and expense (§348) controls, and opened four (bulk `done` with no live-claim check, mobile approve, English expense refusals, two guard gaps), keeping the file at 149. Before that, 2026-10-31 (round 3) — the follow-ups batch closed six (c) entries (the resume in-doubt retry, decisions §343; the PEPPOL / Ollama hosts, §339; localhost CORS, §338; zero-total POs, §340; the CSV near-duplicate, §341; card-generate skips, §342), narrowed the restated-predicates entry by six payments controls (§344), and opened four (the exported-run void, no Generate card action, the per-org host sweep, two stale payment-path texts), taking the file from 151 → 149. Before that, 2026-10-31 (round 2) — the follow-ups batch closed six (c) entries (the last three PO listings and the write-back sentences, decisions §332; the ERP push ignoring vendor status, §333; the SSRF re-resolution, §334; the OAuth login-CSRF, §336; the unconfirmed QuickBooks realm, §337) and opened six (zero-total POs on three adapters, sanctions false-positive adjudication, two unguarded configurable hosts, localhost CORS in production, the mobile ERP refusal, `/adaptive`'s missing Retry), keeping the file at 151; the resume/retry in-doubt entry's trigger fired (§335). Before that, 2026-10-31 — the follow-ups batch closed six (c) entries (four PO listings reading a failed read as complete, decisions §329; the unlocked run builder, §330; the hand-rolled load-error blocks; the three copied buttons; the assistant stream's 429; the English ERP reconciliation sentences, §331) and opened two (c) entries (three adapters still reading a failed PO listing as empty, and the uncatalogued QuickBooks write-back sentences), taking the file from 155 → 151. Before that, 2026-10-26 — re-keying old Merge.dev PO rows in the sync (decisions §328, later in PR #670) replaced its (c) entry with a (b) one, running that sync per Merge.dev tenant after deploy, keeping the file at 155. Before that, 2026-10-26 — refreshing a synced PO's lines (decisions §327, later in PR #670) closed its (c) entry, taking the file from 156 → 155. Before that, 2026-10-26 — refusing a cancelled PO in the matcher (decisions §326, later in PR #670) closed its (c) entry, taking the file from 157 → 156. Before that, 2026-10-26 — scoping the PO sync's re-match to the synced entity and skipping paid / done invoices (later in PR #670) closed its (c) entry, taking the file from 158 → 157. Before that, 2026-10-26 — the PR #670 branch-wide money-path review opened five (c) entries (old Merge.dev PO rows, the re-match's scope, no exit for a never-priceable PO, PO lines never refreshed, the matcher ignoring PO status), taking the file from 153 → 158. Before that, 2026-10-26 — the branch review's skipped-PO wiring for NetSuite, Business Central, Sage (ZA) and Intacct (decisions §325, later in PR #670) opened one (c) entry, their PO listings still reading a failed or capped read as complete, taking the file from 152 → 153. Before that, 2026-10-26 — showing the "re-check now matches" note on `/exceptions` and the mobile exception detail (later in PR #670) closed its (c) entry, taking the file from 153 → 152. Before that, 2026-10-26 — letting a failed received-goods read fail `/api/analytics/cfo` instead of reporting a zero GR/IR leg (later in PR #670) closed its (c) entry, taking the file from 154 → 153. Before that, 2026-10-26 — withholding a marked PO's stale total on every surface and leaving it out of budgets and accruals (decisions §323, later in PR #670) closed the (c) entry for it and its review opened one, the received-goods accrual swallowing every error into zeros, keeping the file at 153. Before that, 2026-10-26 — wiring Blackbaud FE NXT into the skipped-PO report (decisions §324) closed its (c) entry, taking the file from 155 → 154. Before that, 2026-10-26 — making the ERP PO sync's re-match hold-only (decisions §323, amended) opened two (c) entries, rendering its "re-check now matches" note and the CISO question on the next-edit auto-close, taking the file from 153 → 155. Before that, 2026-10-26 — reporting the POs an ERP adapter skips (decisions §323) opened two (c) entries, wiring Blackbaud FE NXT into that report and the stale total still shown and summed outside the match, taking the file from 151 → 153. Before that, 2026-10-26 — review of the sub-processor change notice opened one (c) entry, a notice that reaches nobody (no active administrator, or administrators the provider refused) with no procedure behind the counters, taking the file from 149 → 150. Before that, 2026-10-26 — the sub-processor change notice (decisions §321, #427) replaced its (c) entry with a narrower one, the missing privacy/DPO contact, and opened one (b) entry, turning the sweep on in production, taking the file from 148 → 149. Before that, 2026-10-22 — keeping the ERP's reported payment (decisions §319) opened one (c) entry, the ERP reconciliation sentences still English-only, taking the file from 147 → 148. Before that, 2026-10-22 — recording real QuickBooks payment shapes (decisions §318) opened three (c) entries for the walkthrough's user-visible testing gaps (fields in view, the layout-shift budget, a scripted first-customer rehearsal) and one (b) entry, the first recording, taking the file from 143 → 147. Before that, 2026-10-22 — fixing the page-change layout shifts on /invoices, /payments and /exceptions opened two (c) entries, the brand-accent flash on a cold load and the auto-layout tables re-flowing their columns, and fixing the QuickBooks bill-payment reader (decisions §317) opened one (b) entry, clearing up what the wrong reader left in production — together taking the file from 140 → 143. Before that, 2026-10-22 — closing #575, which narrowed its day-one entry to the one gap left (no public-DNS API smoke check in `vm-deploy.yml`) and kept the file at 140. Before that, 2026-10-21 — merging main (#634, #636, #638, #640) into the live-claim ERP refusal branch (§309); both sides kept, taking the file to 140. Before that, 2026-10-21 — merging main (the uptime checks, #634: one (b) and one (c) entry) into the first-client UX branch; both sides kept, taking the file to 139. Before that, 2026-10-21 — merging main (the bundle-metric change, #640, which closed the bundle-total (c) entry) into the first-client UX branch, taking the file to 137. Before that, 2026-10-21 — merging main (the `feoh_app` cutover prune, #638) into the first-client UX branch (issue #635); both sides kept, taking the file to 138. Before that, 2026-10-21 — fixing the payments-spec data leak (issue #635) opened one
(c) entry, leaked draft payment runs and a leaked vendor, taking the file from 138 → 139. Before
that, 2026-10-21 — removing `transition: all` (issue #635) opened one (c)
entry, three pages hand-rolling a shared button, taking the file from 137 → 138. Before that,
2026-10-21 — merging main (§306 workspace closure, #624, #632) into the
first-client UX branch (issue #635); both sides' entries kept, this branch's decisions renumbered
§312–§315, taking the file to 137. Before that, 2026-10-21 — coding the shared rate limiter's 429 (issue
#635) opened one (c) entry, the assistant stream reading every 429 as a budget
error, taking the file from 131 → 132. Before that, 2026-10-21 — the sidebar renames (issue #635 #23,
decisions §314) opened one (c) entry, hiding Partner Admin from non-partners,
taking the file from 130 → 131. Before that, 2026-10-21 — extracting `ui/LoadError` (issue #635) opened
one (c) entry, the pages still hand-rolling a load-error + Retry block, taking
the file from 129 → 130. Before that, 2026-10-21 — merging main (§305, §306) into the #575 round-1 branch, both sides' entries kept, taking the file to 134. Before that, 2026-10-21 — merging main (the UI action-verdict pass, §305) into the workspace-closure branch; both sides' entries kept, taking the file to 131. Before that, 2026-10-21 — the UI action-verdict pass (issue #575,
decisions §305) opened three (c) entries — the modal's assignee clause, bulk
status approving a draft past review, and the pages still restating server
predicates — taking the file from 126 → 129. Before that, 2026-10-21 — storing the ERP document id on the invoice
(decisions §302) opened two (c) entries, the deep link not choosing the ERP
organisation/company and the ERP webhook's id-only path, taking the file from
124 → 126. Before that, 2026-10-21 — auto-sending an approved invoice to the ERP
(decisions §304) opened one (c) entry, an approval whose post-commit push never
ran, and one (b) entry, confirming each tenant's stored `auto_send_on_approval:
true` before deploying it, taking the file from 122 → 124. Before that, 2026-10-21 — the adapters' honest paid read (decisions
§303) split the "ERP status polling and void are unwired" (c) entry into the
non-QuickBooks status sync-back gap and the void/recall gap, taking the file
from 121 → 122. Before that, on this branch, 2026-10-21 — merging main (QuickBooks status sync and
payment write-back, Xero Disconnect, PO vendor link by supplier id) into the
#575 round-1 branch; both sides' entries kept, taking the file to 124. Before
that, 2026-10-20 — the #575 money-path review (decisions §308)
opened one (c) entry, the invoice currency that cannot be unknown, taking the
file from 119 → 120. Before that, 2026-10-20 — giving backend rules a single owner (issue #575 §3)
opened two (c) entries, the payment-schedule readers that join every row and the CSV
importer's byte-exact duplicate skip, taking the file from 117 → 119. Before that,
2026-10-21 — merging main (QuickBooks status sync, Xero
Disconnect) into the PO vendor-link branch; both sides' entries kept, taking
the file to 121. Before that, 2026-10-20 — the live Xero Demo Company test opened two
(c) entries (unapproved ERP POs syncing as open, and the adapters that still
link a PO's vendor by name only), taking the file from 117 → 119. Before that,
2026-10-21 — merging main's Xero Disconnect fix into the QuickBooks status-sync
branch kept both sides' entries. Before that, 2026-10-20 — fixing Xero's Disconnect so it revokes the
grant opened one (c) entry (Sage Accounting and Blackbaud still don't), taking
the file from 117 → 118. Before that, 2026-10-20 — QuickBooks Phases 3–5 (decisions §295)
narrowed the QuickBooks entry to the header-only-tax product call, closed the
"ERP-reported payment is dated the day the webhook arrives" (c) entry, and
opened one (c) (a bill paid in QuickBooks while a run is already executing) and
one (b) (turning status sync on in production), taking the file from 117 → 118;
the dispatch-time ERP check (decisions §296) then closed that (c) and opened
one for a NACHA file's bills being read only at export, 118 → 118.
Before that, 2026-10-20 — the admin persona's user-management fixes
(decisions §293) closed the (c) entry "A SCIM deactivation writes no audit
row", taking the file from 118 → 117. Before that, 2026-10-20 — the workspace-closure review (decisions
§306) opened one (c) entry, `lambda` audit mode refusing a self-service close,
taking the file from 119 → 120. Before that, 2026-10-20 — self-service workspace
closure (decisions §306) opened one (c) entry, abandoned workspaces kept forever
unless someone closes them, taking the file from 118 → 119. Before that, 2026-10-20 — fixing signup's dead ends (decisions §292)
opened one (c) entry, the missing self-service "find my workspace" recovery,
taking the file from 117 → 118. Before that, 2026-10-20 — the cross-workspace identity fixes (decisions
§291) opened two (c) entries, multi-workspace membership and the SAML ACS's
other refusals still landing as raw JSON, taking the file from 115 → 117.
Before that, 2026-10-20 — the light theme (decisions §289) opened one
(c) entry, a white-label accent left unchecked as text on the light surfaces,
taking the file from 114 → 115. Before that, 2026-10-20 — the live QuickBooks re-test (#598) reached
the sync screens' entry, which landed (coded `erp_listing_incomplete` /
`erp_not_connected` answers, parent and too-long values reported), and narrowed
the posted-bill entry to the other adapters' pre-flight refusals, taking the
file from 115 → 114.
Before that, 2026-10-19 — reviewing the QuickBooks live-test fixes
(decisions §284–§287) opened eight (c) entries (listings over the sync bound,
the collapsed row §284 accepts, the sync UI's reporting, over-long names, the
exact-name ambiguity rule, adapters that still drop or mislabel records, vendor
linking gaps, and mock syncs judging pre-0115 links), and extended the
posted-bill entry with `possibly_posted`, taking the file from 107 → 115.
Before that, 2026-10-19 — refusing the ERP push for an open duplicate or
fraud flag (decisions §286) opened three (c) entries (a flag raised after the
bill is already in the ERP, human-cleared findings of the other types
re-opening, and the push not checking the vendor's status), taking the file
from 104 → 107. Before that, 2026-10-19 — giving Free the direct ERP adapters
(decisions §281) built the Scale-only `erp_merge` gate, closing its (c) entry and
taking the file from 106 → 105. Before that, 2026-10-19 — the first production deploy (#566) opened one
(c) entry, the day-one test gap tracked in #575, taking the file from 103 → 104. Before that, 2026-10-12 — evaluating Baidu's Unlimited OCR opened
one (c) entry, a scanned-invoice benchmark before any self-hosted OCR
adapter, taking the file from 102 → 103. Before that, the commerce inventory sync (decisions §273)
landed with its five providers (WooCommerce, Shopify, Square, Lightspeed
X-Series, Cin7 Core): the Priority 14 commerce entry closes, and five (c)
entries open — the OAuth-consent connection, WooCommerce's read → write race,
Lightspeed R-Series, the Cin7 Core push's limits and Cin7 Omni — taking the
file from 98 → 102. Before that, 2026-10-11 — PR #544 opened and closed two (c) entries in the
same change (the OAuth-adapter e2e coverage gap, and only QuickBooks refreshing after
a 401 — now shared as `oauth_base.RefreshOnUnauthorized`), so the file stays at 98. Before that, 2026-10-09 — enabling IAM database authentication on RDS
(#542) opened one (c) entry (the app still signs in with the master password),
taking the file from 97 → 98. Before that, 2026-10-09 — the US + South Africa ERP connections
(decisions §269–§272), merged onto the provider-credential store, opened
eleven (c) entries, one (a) (sandbox verification) and one (b) (registering
the platform OAuth apps) under their own heading, and rewrote two (c)
entries: QuickBooks Online now tracks only phases 3–5, and the Priority 14
adapter entry now tracks the receipt pull and the enterprise ERPs. The
branch's "payment and card secrets still plaintext" entry is not carried,
since §266 sealed them, and the "switching provider keeps the old sealed
secret" entry is narrowed to payments and cards: §271 drops an ERP's sealed
secrets on a new ERP or destination. Review of the merge added two more (c) entries (tenant deletion not revoking
an OAuth grant; QuickBooks' realm id taken from the callback query). That takes
the file from 82 → 97.
Before that, 2026-10-08 — the cards / receiving-SoD /
provider-credentials batch closed **five** (c) entries — a vendor leaving
`active` keeping its live cards (decisions §264), `/cards/generate`'s unlocked
checks (§265), ERP / payment / card credentials in plain JSONB (§266), the
goods-receipt recorder approving the invoice (§267), and a manager's
re-extraction auto-approving a clerk's swapped file (§268) — and opened seven
under their own heading, taking the file from 80 → 82. Before that, 2026-10-07 — a re-validation pass checked all 82 open
entries against the code on `main` (`02f7387b`) rather than against their own
text. One had landed without being pruned — the void reversing a captured
discount by elimination, fixed by `discount_offers.captured_by_payment_id`
(migration 0104) — and is removed, taking the file from 81 → 80. Six described
the code wrongly and are corrected inline (marked *corrected* or *re-measured
2026-10-07*): the USD-only pricing page, the deploy role's target and sops
step, the breakpoint count, the `/organization` size, where pre-approval
cover is computed, and SOC 2's "all engineering prereqs are complete". Every
other entry was confirmed still open. Before that, 2026-10-07 — binding approval to the version the
approver saw (decisions §263) closed **three** (c) entries — approval not tied
to the loaded version (in-app, bulk, and the email / Slack / Teams links),
`bulk/delete` with no entity scope or row lock, and bulk `new →
ready_for_review` skipping `/complete`'s required-field check — taking the
file from 84 → 81. Before that, 2026-10-07 — enforcing the plan feature gates (decisions
§258) opened one (c) entry — the per-tenant audit-log SIEM export the Scale plan
lists but nothing implements. Before that, 2026-10-07 — moving the database onto RDS (docs/minimal-deployment.md
§ Database) opened two (c) entries — the published sub-processor register and
DPA still placing the databases on the VM's disk, and the socket-form
`pg_isready` left in dev and CI — taking the file from
74 → 76. Before that, 2026-10-07 — the public pricing page now renders the plan
catalogue it is generated from (`pnpm gen:pricing` / `check:pricing`, decisions
§253, issue #426) and every remaining public figure has a derivation in
[marketing-substantiation.md](marketing-substantiation.md), closing **two** (c)
entries — the pricing page describing a different product than the billing
code, and the missing substantiation file — taking the file from 76 → 74. Before
that, 2026-10-06 — the no-rail pilot (issue #517, decisions §251)
opened three (c) entries — mobile record-only parity, the balanced NACHA file and
the ERP-reported payment date — taking the file from 72 → 75. Before that, 2026-10-06 — the round-2 issues batch (PR #514) closed
**twelve** (c) entries and opened five, taking the file from 59 → 52: the unmasked
DSAR export's step-up, the stale `/legal/privacy` §12 and the 1099 headline total
(decisions §237), the English-only money-path refusals in both entries that
tracked them (§238), the unaudited `settings.sso` writer and the missing
break-glass (§239), exception descriptions and PO-match issues in server English
(§240), report SoD naming only the owner (§241), the dispatch session a database
error aborted (§242), and the pytest-split baseline nothing regenerated (§243).
Before that, 2026-10-05 (evening) — a five-agent issues batch closed
**ten** (c) entries and opened three, taking the file from 66 → 59: the legal
table scrollers' names and the consent banner over the contents rail (decisions
§230), step-up refusals on `/profile` plus its hand-rolled shell (§231), the
English-only GL-chart refusal and the recurring form's free-text GL field
(§232), the unbounded invoice-lock wait in payment dispatch (§233), the
exception `amount` on the wire (§234), requisition material editors (§235) and
the budget-delete race (§236). Before that, 2026-10-05 — the bug-hunt, UX, a11y and perf PRs of that
day (#484–#509) landed together and took the file from 53 → 66: sixteen (c)
entries opened across them and three closed (#508 the mobile multi-select entry
#487 opened, #505 the two by-id entity-scope entries #500 opened). Merging #484
and #487 back to back left `main` claiming 54 over a file of 55 until the rest
landed: each PR re-derived the headline against its own base, and the guard
only sees one branch at a time. Before that,
2026-09-23 — a five-agent batch closed **five** (c)
entries and opened none, taking the file from 58 → 53: `gl_recode`'s org-wide
empty-chart read (decisions §207), the missing per-test timeout on the backend
suite (§208), the dead Change-password card for a password-less account (§209),
the public SSO / SAML routes' 500 on an unresolvable IdP block (§210), and the
reporting currency `GET /api/organization` knew but did not serve (§211).
Before that, 2026-09-22 — the follow-up batch, eight agents each in its
own worktree, closing what the #321 / #443 batch had opened earlier the same
day. **Ten entries closed**, one narrowed, **fourteen opened**, so the file went
50 → 54; the new ones are grouped under their own heading below. All eight
entries the #321 / #443 group held are now closed, so that heading is gone, and
with it round 31's mobile-currency and CI-run sub-headings.
Earlier on 2026-09-22 the #321 / #443 batch itself — five agents, each in its own
worktree — closed **nineteen**, narrowed two and opened eight, taking the file
from 61 → 50. Before that, 2026-09-17 (round 26) closed eleven plus the
engineering half of
[#432](https://github.com/jaredhoward-dev/feohledger/issues/432) and opened nine, and
a housekeeping pass the same day pruned 54 checked entries, 21 emptied sections
and two prose-only CLOSED narratives, taking the file from 2570 lines to 1215;
nothing open was removed by it.

**This file had stopped obeying its own first rule.** "Open items only" is the
line at the top, and 54 `[x]` entries plus their surrounding CLOSED narrative
had accumulated beneath it — more than half the file describing work already in
git history, with its reasoning already in [decisions.md](decisions.md). A
reader looking for what is open was reading mostly what is not. Every pruned
section carried its own `decisions.md` § reference, so nothing was lost by
deleting it; that cross-reference is what makes the pruning safe, and writing
one is what earns a future entry the right to be deleted.

**214 open: 161 (c) · 16 (a) · 37 (b)** — re-derived from the file, never carried
forward. The section heading is authoritative; where an entry also carries a
`(c)`/`(a)`/`(b)` marker, the two agree.
`grep -c '^- \[ \]' docs/followups.md`.

That line said `52 open: 37 (c)` while the file held 59, because "re-derived,
never carried forward" describes an intention and nothing enforced it: the seven
`/polish-ui` entries were appended without it being touched. Two shapes made the
drift invisible and are worth not repeating — an entry written as prose under a
heading with **no `- [ ]` checkbox** is an open item the count command cannot
see, and an entry whose `(c)`/`(a)`/`(b)` marker disagrees with the section it
physically sits under (the shard-baseline entry was labelled `(c)` beneath
`## (b)`) breaks the "section heading is authoritative" rule that makes one
count possible. Re-derive with the command above, per section, and check the
three sum to the total.

**It drifted again after that was written, the same way.** #455 appended the
dashboard-greeting entry without touching the header, so `main` carried
`50 open: 35 (c)` over a file holding 51 / 36 (c), and the batch after it
inherited the off-by-one (`54` over an actual 55). Neither shape above explains
this one — the entry is a well-formed checkbox under the right heading. The
lesson is simply that a count stored beside the thing it counts has no way to
notice, so re-deriving it is the last step of any change that adds or prunes an
entry, not a periodic clean-up.

**Then a third time, which is what finally bought a guard.** #467's three
settings-panelisation entries left `55 open: 40 (c)` over a file holding
58 / 43. At that point the paragraphs above had documented the failure twice
and stated the lesson once, and it happened anyway — so the discipline was not
the fix. `pnpm check:followups`
([`scripts/check_followups_count.mjs`](../scripts/check_followups_count.mjs))
now re-derives the total and each category and **fails CI** when the header
disagrees, in the same Frontend job as the sub-processor register check. It
also asks the two questions the shapes above describe: whether the three
categories sum to the total (which catches an item stranded outside every
`## (x)` heading), and it counts by section heading only, never by an entry's
own marker. Re-deriving by hand is still the right habit — the guard just means
forgetting is now a red check rather than a number nobody can trust.

Round 26 closed eleven and opened nine, so the file shrank by two. **Three of
the eleven were wrong about their own code**, and twice in the direction that
would have caused damage if implemented as written: the GL-picker entry
prescribed binding the uuid `id` in `InvoiceModal`, which would have written
UUIDs into a `String(100)` column that eight services parse as a code; and the
money entry prescribed a fix contradicting its own helper's contract
(`MoneyAmount` emits a JSON number, not the string the entry asked clients to
parse) while undercounting the defect 51 sites to one. The habit that caught
both was verifying the entry against the code before implementing it.

The previous line said 53 · 40 · 9 · 4. The total moved by one, and both halves
of that are worth stating: one entry **closed** — the Dependabot pip-grouping
hypothesis, whose own confirm condition was met by PR #410 grouping three
backend bumps onto one `backend-minor-patch` branch — and two were **added**,
the untracked consent-banner i18n gap and the lockfile-credential step that had
been sitting in this file as an unboxed paragraph the count could not see. The
category split moved further: three entries marked `(b)` sat under the `(c)`
heading, so the file disagreed with itself about what an operator step was.
They are in the `(b)` section now. A follow-up file that miscounts itself is the
same failure `known-issues.md` fixed in its own header.

The legal-set entries are worth reading as a group rather than as separate
chores: several are the same shape — a document now makes a **published
commitment** (a monitored mailbox, 30 days' sub-processor notice, a minimised
screening payload) that the code does not yet fully back. That is a deliberate
trade, not an oversight: the alternative was to publish nothing, or to publish
something weaker than what we intend to do. It does mean each one is now a
promise with a reader, which is a higher bar than an internal TODO. Two of them
are now backed by a CI guard rather than by intent — see the sanctions and
register entries' replacements in the same commits that closed them.

**The total went up, and the reason is the same one round 30 recorded.** All six
entries turned out to be wrong about their own work rather than merely
incomplete, and in three cases implementing the entry as written would have
shipped a defect. Each slice's corrections are findings in their own right, and
the honest destination for one that cannot be fixed where it was found is a new
entry.

**A docstring asserting a mechanism is not evidence of one, and neither is a
follow-up entry.** Round 30 recorded the first half on the login path. Round 31
found the second: the `needs_update` entry's own durable fix ("re-hash the
just-verified plaintext and assign it") was a lost update and a 500-on-correct-
password waiting to happen, the mobile entry skipped a rung of the
reporting-currency chain it claimed to mirror, and the GL entry instructed a nav
row be gated on a write when gating it on the write is what had hidden the page.
All three were caught by writing the test before trusting the prescription
(§160, §161, §164).

**An entry's file list and its counts are the least reliable part of it, for the
seventh round running.** "four screens" was eleven call sites across ten files.
"both surfaces that render it" was three. "three assertions move with it" was
two — and two of the tree's four status assertions turned out to be
case-insensitive regexes that passed against the raw value either way, i.e. not
assertions about this at all. `po_mismatch` carries five sentences, not four,
and `quality_hold` five, not three. The durable habit is to re-derive the site
list from the column or the vocabulary, never from the note (§157, §158).

**A deferral conditioned on "whenever someone owns that file" belongs in this
file, not in `decisions.md`.** §155 deferred widening the exception type-label
map to `/exceptions` on exactly that condition and recorded it only in
append-only history, where the person who eventually owned the file would never
look. It shipped `po mismatch` beside the server's `PO Mismatch` for a further
round as a result. Owning the file is what closed it (§158).

**A guard that cannot fail reads as coverage.** Two tightened e2e assertions and
one vacuous inset check, on top of round 26's finding of the same shape. Where a
tolerant accessor is safe *because* of a guarantee elsewhere — `api/admin.py`
refusing a custom role named after a built-in, which is the only thing keeping
`ROLE_LABEL_KEYS` from translating tenant data — the guard belongs on the
guarantee, not on the accessor (§159).

**A maintenance write riding a user-facing request must be unable to change that
request's outcome.** The credential upgrade may fail, and it then has to be
silent, contained in a SAVEPOINT, and honest in a log line — never a 401, never
a 500, and never a rollback reaching past the statement it was cleaning up after
(§164).

**Where nothing can be proven, render nothing rather than a default.** A missing
currency symbol is a visible gap a reader can ask about; a substituted `$` is a
wrong number that looks right. The same call §79/§82 made for
`PaymentResponse.currency`, now general on mobile — and it immediately surfaced
that the web still substituted USD. §196 and §200 have since taken that out of
`formatMoney`, the per-currency grouping helpers and the `orgCurrency` store, so
both surfaces now render an unprovable code bare (§160, §196, §200).

**A held item is still an open item, and the hold has to be re-checked.** The
header claimed for eight rounds that exception resolution "stays held" as the
file's only segregation-of-duties entry. It had in fact shipped — `#408`,
`services/exception_lifecycle.segregation_refusal`, migration `0098`
([decisions.md](decisions.md) §169–§170) — and the inter-company mirror entry that
replaced it closed in the 2026-09-22 batch (§192), with the data backfill for
mirrors routed before it following as migration 0100 (§198). A standing note
nobody re-reads outlives the thing it describes.

## (c) Feature work — sized and unstarted

### Surfaced by the work of 2026-12-26/27 (PR #916, decisions §999–§1029)

- [ ] **(c) A catalog item that can't be removed can't be made inactive in the app.** `DELETE /api/catalogs/items/{id}` is a 409 `catalog_item_in_use` once a purchase document names the item (decisions §999). `PATCH` takes `is_active`, which leaves an item out of guided buying, but `CatalogModal` has only Add and Remove, so the sentence offers no way forward. **Durable fix:** an Active switch on the item row (six locales), and the refusal's sentence offering it. **Trigger:** the first person who meets that refusal, or the next change to `CatalogModal`'s item table.
- [ ] **(c) A requisition line saved while its catalog item is being deleted answers 500.** `requisitions._validate_line_links` reads the item without a lock, so a delete committed between that read and the insert fails on the foreign key. Nothing is saved and a retry gets the right 404. Found by reading, not reproduced. **Durable fix:** read the items `FOR KEY SHARE` there, as a punch-out start reads its catalog (decisions §999). **Trigger:** the next change to `_validate_line_links`.
- [ ] **(c) Sixteen currencies are shown to the whole unit, on the web and the phone, while the ledger keeps their decimals.** `Intl` (CLDR 49) and `intl` write AFN, ALL, COP, HUF, IDR, IQD, IRR, KPW, LAK, LBP, MGA, MMK, SLL, SOS, SYP and YER with no decimal places; `backend/app/utils/minor_units.py` keeps two (IQD three). A HUF 12,345.60 invoice reads `HUF 12,346` on both, so an approver does not see the exact amount. Found by comparing the three tables (decisions §1000). **Durable fix:** decide how such an amount reads (always the ledger's places, or only when it has a fraction), then change `frontend/src/lib/utils/money.ts` and `mobile/lib/utils/money.dart` together, pinned against `minor_units.py`. **Trigger:** the owner's answer, or the first workspace holding invoices in one of them.
- [ ] **(c) The phone does not say that a stored parallel step, or a second approval step, asks nobody.** The web's builder warns about both (`unenforcedGates`, decisions §944); `workflow_detail_screen.dart` lists them like any other step and reads no `approval_warnings`. Read-only, but it can read as an approval that exists. Found by reading (decisions §1000). **Durable fix:** show the definition's `approval_warnings` on that screen through the coded-refusal texts. **Trigger:** the next change to that screen.
- [ ] **(c) A CFO is sent the "flag on a bill already in the accounting system"
      notice and cannot open the flag, on the web or the phone.**
      `erp_bill_flagged` goes to everyone holding `payment.void` (admin and
      CFO by default), but `GET /api/exceptions/{id}` and the web's Exceptions
      page are admin / AP manager only, so the notice's link leads a CFO to a
      page that refuses them. The phone now says "Your role can't open this"
      (decisions §1001); the web still links it. **Durable fix:** a product
      decision: let a `payment.void` holder read the one exception they may
      act on (its ERP void already accepts them), or send a CFO to the
      invoice, whose own ERP void they can use (§595). Then update both route
      maps. **Trigger:** the next change to exception access or to this notice.
- [ ] **(c) Adding a named owner again after they declined can give them ownership with a lesser role.**
      Declining withdraws the owner invitation but leaves the handover
      waiting (`membership_invitations.decline`). The client's interim admin
      can then add that address as `ap_clerk`; `issue` marks the new
      invitation `makes_owner`, so accepting it makes the person the owner
      without the admin role. Decisions §1003 protects a waiting invitation,
      and here there is none. Found by reading, not run. **Durable fix:**
      while a handover waits, an invitation to that address grants exactly
      `admin`, or is refused with the partner's re-send as the way on.
      **Trigger:** before the first partner firm onboards real clients, or
      the next change to `membership_invitations.issue`.
- [ ] **(c) A member's sessions outlive an administrator's or a directory's change of their address.** The person's own change ends every other session (decisions §952); these two end the mailed links and codes only (§1004). **Owner's / CISO's question:** should they end the member's sessions too? Recommended: yes, on both, after the commit, with the count on the `user.updated` row; the cost is that a directory's bulk change of domain signs everyone out once. **Durable fix:** `revoke_membership_sessions` (a renamed account has only this membership) beside `end_links_minted_meanwhile`. **Trigger:** that answer.
- [ ] **(c) A directory's deactivation is still refused with a rename it carries that can never succeed.** SCIM `PUT` / `PATCH` with `active: false` and a new `userName` that is taken (409) or meets a spent address budget (429) changes nothing, so the leaver stays active; a directory does not retry a 409. Older than §1004, which covers only an unreachable store. Found by reading, not run. **Durable fix:** the same second run without the address (`api/scim._without_the_rename_if_held`), then answer the 409 / 429. **Owner's question:** may a refused SCIM write be half applied for access removal? Recommended: yes. **Trigger:** that answer.
- [ ] **(c) An administrator's password reset sent while the address is changing can still go to the old mailbox.** `reset_user_password` reads the member's address, then mints and mails. One that read the old address before a change committed and mints after the change's second ending (decisions §952, §1004) mails a live link there. Forgot-password asks again after minting and is not affected. Found by reading, not run. **Durable fix:** take the account's row lock and re-read the address before minting, as the rename does. **Trigger:** the next change to `reset_user_password`.
- [ ] **(c) A recall refused for steps that cannot be read does not say what would open it.** Since §1006 `recall-approval` lets such an invoice through when the active workflow could take over. Where it could not, the 409 `workflow_approval_invalid` still says to delete the invoice and enter it again (`way_out: "reenter"`), though switching on or correcting a workflow, or giving someone approval access, would open the recall and keep the invoice's history. **Durable fix:** a `way_out` of its own that carries the replacement's reason (`missing`, `no_approval`, `unreadable`, `no_approver`), with its sentence in all six languages on the web and the phone. **Trigger:** the first recall refused this way.
- [ ] **(c) Long loops outside §1009's list still send one audit message per row in `lambda` audit mode.** `NOT_MOVED_YET` in `backend/tests/test_audit_loops_declared.py` is the list: the ERP vendor sync (`vendor_sync.sync_vendors_from_erp` and `_apply_linked_page`, one row per vendor created or changed, the longest), the bulk expense coding, invoice delete and workflow delete routes, the discounts applied by a payment run, `verify-nacha`, retry-failed, the copilot's discount capture, a receipt's skipped commerce lines, and SCIM group reconciliation (`dispatch_auth_audit`, which has no batch form and swallows a failed write). Each is one workspace and one transaction, so each lookup and queue round trip is made with that transaction open. Read, not timed. **Durable fix:** collect `AuditEvent`s and call `dispatch_audit_batch`, the vendor sync first, taking each line out of `NOT_MOVED_YET`; for the payment routes check the order against the other rows they write. **Trigger:** the first deployment with `FEOH_AUDIT_MODE=lambda`.
- [ ] **A structured credit note is refused, not recorded.** Since decisions
      §1010 a received credit note (UBL or CII, by upload, email or PEPPOL) is
      no longer booked as a bill. An upload fails and says to record it under
      Credit Memos; a PEPPOL delivery leaves only a log line, so nobody in the
      workspace learns that a supplier credited them.
      **Durable fix:** create an open `CreditMemo` from the document once its
      supplier, entity and currency resolve, and otherwise show the refused
      delivery to the workspace. Also decide whether credit notes booked as
      invoices before §1010 need finding (their type code was never stored; the
      source file has it).
      **Trigger:** the first customer receiving credit notes electronically, or
      the PEPPOL `as4_gateway` slice.
- [ ] **(c) An AI read's usage row does not say it ran at the US price.**
      `extraction_usage` stores tokens and model, not the location, so the cost
      query in `backend/docs/ai-extraction.md` asks the operator to multiply a
      US tenant by 1.1 from the date of its choice (decisions §1011).
      **Durable fix:** a nullable `inference_geo` column filled from the
      response's `usage.inference_geo`, and the multiplier in the query.
      **Trigger:** the next migration on `extraction_usage`, or the first tenant
      that saves `us`.
- [ ] **(c) The vendor list does not say that renamed vendors are still to be
      screened after an ERP sync.** `POST /api/vendors/sync-erp` returns
      `rescreens_pending` and says it in its English `message` (decisions
      §1012), but the page builds its own toast lines from the fields
      (`frontend/src/lib/utils/erpSyncReport.ts`) and does not read this one, so
      a sync during a provider outage looks complete. The vendors read
      "unscreened". **Durable fix:** a warning line in `vendorSyncReportLines`
      with a string in six locales, and its case in `erpSyncReport.test.ts`.
      **Trigger:** the next change to that report, or the first workspace on a
      live sanctions provider syncing an ERP.
- [ ] **(c) A loose expense line can still be edited, deleted or attached twice
      while another request submits it.** `PATCH` / `DELETE /api/expenses/{id}`
      and `POST /api/expense-reports/{id}/expenses` read the line without a lock,
      and lock only the report that read names. A line attached and submitted in
      between is then changed on a locked report. Reproduced for PATCH: the edit
      waited on the submit's row lock, then answered 200 and left a 9,000.00 line
      on a submitted report totalling 100.00. Delete and attach share the shape
      (found by reading, not run). The window is a few milliseconds, longer for
      an attach that waits on a rate provider.
      **Durable fix:** after the report locks, take each line `FOR UPDATE` in id
      order with `populate_existing`, and answer 409 when its `report_id` is not
      the one that was locked, as the receipt upload does
      (`expense_moved_during_upload`). **Trigger:** the next change to those
      three handlers.
- [ ] **(c) A pre-approval request with no category can never cover anything.**
      Cover needs the line's category or `expense_report_id`
      (`expense_preapproval_cover._candidates_query`), no route sets the second,
      and the request form leaves the category optional. So a request can be
      approved and every submit still answers `preapproval_required`, with
      nothing on screen saying why. Found by reading, not run.
      **Durable fix:** decide whether an uncategorised request covers any line of
      its requester (wider) or the category becomes required (narrower), then
      hold the form, the schema and the cover query to it.
      **Trigger:** the product call, or the first report of it.
- [ ] **(c) An expense minted from a card charge is marked reimbursable.**
      `/create-expense` leaves `reimbursable` at its default, true, on a charge
      the company card already paid. Nothing pays on the flag today, but it is on
      the line and in the edit dialog. Found by reading, not run.
      **Durable fix:** default it to false for a card-funded line, if a company
      card is always company-paid. **Trigger:** the product call, or building
      the reimbursement step.
- [ ] **(c) A contract with a linked invoice or requisition can't be deleted: the API answers 500.** `invoices.contract_id` and `purchase_requisitions.contract_id` reference `contracts` with no `ON DELETE`, and an invoice may be linked in any status, so a draft or cancelled contract can hold one. Its `actions.delete` verdict says the delete is allowed, then `DELETE /api/contracts/{id}` fails with an `IntegrityError` nothing catches. The invoice half was seen by running it; the requisition half was found by reading, not run. No screen offers the delete, so only an API caller meets it. **Durable fix:** a coded 409 saying the contract has linked records, decided by the same gate the verdict is read from (one grouped query for the list, as `compute_spend_summaries` does), checked under the contract's row lock, with the six `refusal.*` strings. **Trigger:** the first screen that offers the delete, or the next change to `delete_contract`.
- [ ] **(c) A contract accepts an end date before its start date, and a renewal accepts one already past.** `POST /contracts` with a start of 2027-01-01 and an end of 2026-01-01 answers 201, and renewing a contract that ended in 2020 to 2021 answers 200 `active`; the renewal sweep then expires it again. Both seen by running them. No money moves on either; the invoice checks flag every invoice against the inverted term. `PATCH` has the same gap, found by reading, not run. **Durable fix:** a coded 422 for an inverted term on create, `PATCH` (judged on the dates the contract will have) and renew; whether a back-dated renewal is ever wanted is a product call. **Trigger:** the next change to the contract schemas.
- [ ] **(c) A contract's replaced or deleted document is not handled as an invoice's is.** Found by reading, not run. `storage.upload_contract_file` keys the object by filename alone, so a second upload with the same name overwrites the first, where an invoice's superseded document is kept as evidence (§363). A second upload with another name leaves the first in the bucket with nothing naming it, and `delete_contract` queues no folder for deletion, so the document outlives its contract (§592 did this for invoices, §793 for expense lines). **Durable fix:** a versioned key for contract uploads, and a `contract` owner type on the `pending_object_deletions` outbox (`services/invoice_objects.py`), queued by `delete_contract`. **Trigger:** the next change to contract uploads, or an erasure review that covers contract documents.
- [ ] **(c) ⚠️ PRODUCT REVIEW NEEDED: the discount capture rate leaves out
      accepted offers nobody paid in time.** An offer accepted and then paid
      late, in full, stays `accepted` for good and lands in neither `captured`
      nor `missed`, so `GET /api/discounts/dashboard` answered a 100% capture
      rate for one captured and one accepted-then-lost (run as a test,
      2026-12-26). The reverse case also misleads: of two offers on one invoice,
      the one not taken lapses into `missed` although the invoice's discount was
      captured (found by reading, not run). **Durable fix:** decide what
      "missed" means for an accepted offer, then derive it on read as §112 does
      for expiry, leaving out one that a live payment or a linked credit memo
      still holds, and count an invoice once. **Trigger:** the first customer
      using the capture rate, or the next change to that dashboard.
- [ ] **(c) An offer whose base is not its invoice's amount is still offered,
      ranked and accepted, though a run never takes it.** `POST
      /api/discounts/offers` stores any `base_amount` on an invoice-scoped offer
      (50,000.00 on a 1,000.00 invoice was a 201), and an invoice corrected after
      its offer was made keeps the old base: the dashboard still projected 30.00
      of savings after the invoice fell to 400.00 (both run as tests,
      2026-12-26). `applicable_discounts` pays such an invoice in full, so no
      money is wrong, but the supplier's portal shows a saving they agreed to
      and nobody takes. **Durable fix:** refuse a mismatched base at create, as
      §656 does the currency; drop the offer from the optimizer; and add one
      coded refusal to every accept path (the AP and portal endpoints, the
      copilot, the sweep). Several test fixtures price an offer on another base
      and need correcting. **Trigger:** the next change to an accept path, or a
      `/discounts` create screen (issue #328).
- [ ] **(c) The per-invoice discount ROI quotes a term that has passed.** `GET
      /api/discounts/invoices/{id}/roi` falls back to the payment schedule's
      static term without checking `discount_date`, so a term that ended 15 days
      ago still read `worthwhile: true` (run as a test, 2026-12-26). It also
      reads only the newest open offer, so a lapsed re-sent one hides an older
      open one, and it answers for a paid invoice (found by reading, not run).
      The web client has the function but no page calls it. **Durable fix:**
      build it from `build_opportunity` over all of the invoice's open offers,
      and skip a static term past its date. **Trigger:** the first screen that
      shows it.
- [ ] **An explicit `null` in a recurring template PATCH answers 500.** `{"start_date": null}`, `cadence`, `day_of_period`, `name` and `currency` are all accepted by `RecurringTemplateUpdate` and fail later (`TypeError` or a NOT NULL violation). Run: each of the five raised. The web form never sends them. Fix: refuse `null` for those fields in the schema (422), leaving the nullable ones alone. Trigger: the next change to `schemas/recurring_invoice.py`.
- [ ] **A recurring template that has run out still counts in the monthly recurring total.** `GET /api/recurring/summary` sums every `active` template with an amount, and one past its `end_date` stays `active` with no next run. Run: a template with `next_run_on` null added its 1,000.00 to `monthly_equivalent`. Creating one whose `end_date` is before its `start_date` is also accepted (201) and never runs. Fix: count only templates with a `next_run_on`, and refuse an end before the start on create and PATCH. Trigger: the next change to the recurring summary or form.
- [ ] **The recurring variance warning compares amounts in different currencies.** `flag_template_variance` never compares the codes. Run: a 900 EUR invoice against a 1,000 USD template says "-10.0% under … expected amount 1000.00 EUR". `_refresh_recurring_variance` also takes the vendor's newest active template in any entity, so a vendor with two templates is judged against the wrong one, a generated invoice included (found by reading, not run). Fix: skip a different currency; judge a generated invoice against its own template, and others against templates of their entity. Trigger: a tenant with a foreign-currency or second template for one vendor.
- [ ] **A generated recurring invoice has payment terms but no due date.** `generate_one` sets `payment_terms` and never `due_date`, so without a payment schedule the invoice is never overdue or due soon and the cash forecast cannot date it (`services/open_ap_due`). Nothing in the app turns terms into a date. Found by reading, not run. Owner question: should a template carry its own "due N days after the invoice date", or should terms be parsed everywhere? Trigger: the answer.
- [ ] **Changing a recurring template's cadence can bill the same time twice.** Idempotency is per period key, and `2026-06` and `2026-Q2` differ: a template that raised June and turns quarterly before its new June run day raises Q2 as well, and `generate-now` does the same. Found by reading, not run. Owner question: should the new cadence start after the last period raised? Trigger: the answer, or the first report of a double bill.
- [ ] **A paused recurring template's upcoming schedule lists runs that will not happen.** `project_schedule` starts from the stored cursor, which a pause leaves in place, while `resume` starts from today. Found by reading, not run. Fix: project a paused template from today, as resume would. Trigger: the next change to the recurring dialog.
- [ ] **(c) The "rows skipped" count of a PDF vendor statement never reaches the page.** The reader counts the rows it refused to read and the run stores `meta.extraction.skipped_ambiguous`, but `api/vendor_statement_recon._extraction_meta` does not copy it, so the response always says 0 and the detail panel never warns that supplier rows are missing. Found by reading, not run (decisions §1018 audit). **Durable fix:** pass the stored count through, with a test on the route. **Trigger:** the next change to `/vendor-statements`, or the first tenant using the offline PDF reader.
- [ ] **(c) Two reconciliation writes read and rewrite a row without locking it.** `resolve_line` recomputes the run's status from the lines it can see, so two people clearing the last two lines at once can both leave the run `open` with nothing left to clear. `process_return` rewrites `positive_pay_files.meta` whole, so two returns processed at once can lose one from `return_history` and both raise the same `fraud_flag`. Found by reading, not run (decisions §1018 audit). **Durable fix:** lock the run / file row first, as `bank_reconciliation._get_scoped(for_update=True)` does (§647), delete included, with a concurrency test each. **Trigger:** the next change to either handler.
- [ ] **(c) An over-long or malformed value in a statement upload is likely a 500.** `/vendor-statements/upload` parses `vendor_id` with a bare `uuid.UUID()` and does not bound `statement_reference` (120); neither CSV importer bounds text cells to their columns (vendor: number 100, status 40; bank: account 80, description 500, counterparty and reference 255). Found by reading, not run (decisions §1018 audit). **Durable fix:** type or bound the form fields (422), and refuse or truncate a long cell by an explicit rule; never truncate a reference or invoice number, which are matched on. **Trigger:** the first bank export with long narratives, or the next change to either importer.
- [ ] **(c) A cheque released from compliance after the check-issue file was generated is missing from it.** The file is one per run and format, so asking again returns the old one, and the bank's return then reads the cheque as never issued. The way on is to delete the file and generate it again (decisions §1018). Found by reading, not run. **Durable fix:** an owner decision: a supplementary file for cheques issued since, or a warning on the file that the run has issued more. **Trigger:** the first tenant sending Positive Pay files with compliance holds on.
- [ ] **(c) A second bank return hides the first in the Positive Pay count, and a cheque presented twice raises nothing.** `returns_flagged` reads only each file's latest `return_summary`, so a clean return after one with two flagged cheques shows 0. A cheque presented twice at the right amount is `matched_ok` both times. Found by reading, not run (decisions §1018 audit). **Durable fix:** count distinct flagged cheques across `return_history` (it must store them; a redelivery must not count twice), and flag a repeated presentment. **Trigger:** the first tenant processing returns.
- [ ] **(c) The fixed-width Positive Pay file writes a dinar cheque in cents.** `_amount_cents` rounds every amount to two places, so a KWD 1.234 cheque is written as 123 and the third place is lost. Found by reading, not run (decisions §1018 audit). **Durable fix:** refuse a three-decimal currency in this layout, or write it in its own minor unit if a bank's specification says so. **Trigger:** the first cheque run in a three-decimal currency.
- [ ] **(c) A bank line keeps its verdict when the payment's status changes later.** `match_method` is stored at import, so voiding a payment whose debit already cleared leaves the line reconciled instead of `status_conflict`, and a conflict on a payment that has since completed stays one. Found by reading, not run (decisions §1018 audit). **Durable fix:** classify linked lines on read, or re-classify on void and completion. **Trigger:** the next change to `/bank-reconciliation/outstanding`.
- [ ] **(c) An older open statement run blocks close after a newer one reconciled clean.** Close readiness looks only at open runs, so last month's stays blocking until its lines are cleared or it is deleted, though this month's statement agrees. **Durable fix:** an owner decision: let a later `resolved` run of the same vendor, currency and entity supersede it. It loosens the close gate, and a run with no lines is `resolved` at creation, so that case has to be excluded (decisions §1018). **Trigger:** the first month-end close where it happens.
- [ ] **(c) A malformed card webhook body answers 500.** A JSON body that is not
      an object (`[]`, `3`), or a Lithic body whose `merchant` or `card` is
      `null`, raises in `api/cards._read_card_delivery` before any signature
      check, on both webhook routes, so an unauthenticated caller gets a 500
      and an error report instead of the silent 204. Run: a probe against
      `/api/cards/webhook/lithic` raised `AttributeError` for all four bodies.
      **Durable fix:** refuse a body that is not an object, and read the nested
      fields only from objects, with the probe's bodies as the test.
      **Trigger:** the next change to the card webhook's parsing.
- [ ] **(c) `POST /api/cards/generate` answers 500 for an id that is not a
      UUID.** `GenerateCardsRequest.invoice_ids` is `list[str]` and the handler
      calls `uuid.UUID` on each. Run: `{"invoice_ids": ["nope"]}` raised
      `ValueError`; nothing is minted. **Durable fix:** type the field
      `list[uuid.UUID]` so the request is a 422, with a test. **Trigger:** the
      next change to that schema.
- [ ] **(c) A rebate confirmed while a further clearing lands can change after
      its confirmation.** `api/cards._record_further_clearing` reads the card's
      rebate without a lock and re-bases it when it reads `pending`; a confirm
      that commits in between leaves a `confirmed` rebate at another amount
      than its `card_rebate.confirmed` row states. Found by reading, not run.
      **Durable fix:** read the rebate `FOR UPDATE` there (after payment,
      invoice and card), with a two-session test. **Trigger:** the next change
      to either path.
- [ ] **(c) A card whose issuer account changed, not its issuer, can still be
      marked cancelled while live.** Decisions §1019 compares the issuer's name.
      A workspace that moves to another account of the same issuer (another
      key, sandbox to live, platform to its own keys) still gets a 404 for the
      old account's card, which the Lithic and Nium adapters read as "already
      closed". Found by reading, not run. **Durable fix:** record on the card
      which program and environment made it (a migration), and ask only that
      one; or refuse a 404 as proof unless we sent a close before.
      **Trigger:** the first workspace that changes its card account with live
      cards.
- [ ] **(c) Changing the card provider does not mention the live cards left at
      the old one.** The save drops the old provider's key and webhook secret
      (§464), so those cards can no longer be closed from here and their
      settlements arrive unverifiable and are dropped with a 204. Found by
      reading, not run. **Durable fix:** a product call: refuse or confirm the
      change while the workspace holds live cards from the old issuer, naming
      how many. **Trigger:** with the entry above.
- [ ] **(c) Changing only the currency of a draft requisition can leave its total different from its lines.** `update_requisition` (`backend/app/api/requisitions.py`) recomputes the total only when the lines change, and `line_items_differ` ignores the currency, so a KWD draft re-coded to USD has each line total and the header rounded separately by the flush hook. Seen by running it: four lines of 0.5 x 1.25 KWD (2.500) re-coded to USD read 0.63 a line, 2.52 together, under a total of 2.50, and conversion copies that total onto the PO. Only a change between a two-decimal and a three-decimal currency is affected. **Durable fix:** when the currency changes, rebuild each line total with `line_total` and call `recompute_total`. **Trigger:** the next change to `update_requisition`, or the first workspace using both kinds of currency.
- [ ] **(c) The budget pre-check does not say when it left rows out for their currency.** `GET /budgets/{id}/spend` and `/rollup` carry `excluded_row_count`; `GET /budgets/check` carries only `unverifiable_po_count`, so its "fits" can rest on a partial figure. Found by reading, not run. New links are refused across currencies, so this needs an older link, or a foreign-currency invoice on the same dimension. **Durable fix:** the count on `BudgetCheckResponse`, printed beside the advisory in the requisition form. **Trigger:** the next change to `/budgets/check`.
- [ ] **(c) A converted punch-out cart's requisition number can repeat.** `convert` in `backend/app/api/catalogs.py` numbers it `REQ-<year>-<count + 1>`, so deleting a requisition hands a number out again. Found by reading, not run. The purchase orders no longer share a number (decisions §1020), so only the requisition list is ambiguous. **Durable fix:** one past the highest used, as `intake_service.generate_request_number` does. **Trigger:** the next change to the punch-out conversion.
- [ ] **(c) A commerce sync row does not record which store it was sent to.**
      Found by reading, not run. A row keeps its provider, not its destination,
      so when an admin points the same platform at another store (a new
      `store_url`, `shop_domain`, `account_id` or `environment`), a reversal or
      a retry of an older row sends the old store's item and location ids to
      the new one. Most platforms refuse unknown ids, but WooCommerce ids are
      small integers and its location is always `store`, so cancelling an old
      receipt can take stock off an unrelated product. **Durable fix:** a
      migration adding a destination fingerprint to
      `commerce_inventory_syncs`, stamped with the pinned target (decisions
      §1021), and a push that finds another one fails `provider_changed`.
      **Trigger:** the next migration in this area, or the first tenant that
      moves a connected platform to another store.
- [ ] **(c) A half-built Lightspeed stock order can keep a line for the wrong
      product.** Found by reading, not run. If the final status call is refused
      outright (a 4xx) after the product line was added, the row's target is
      cleared, and a retry after the SKU override changed resumes the same
      order and adds the new product beside the old one
      (`lightspeed._ensure_product`). **Durable fix:** on resume, delete any
      line on our order that is not the product being sent. **Trigger:** the
      first Lightspeed tenant, or a report of an unexpected line.
- [ ] **(c) The AP balance, the aging and the overdue totals ignore applied credit memos: an accounting call.** Since §1022 the cash projections are net of the credits applied to an invoice. `/cfo`'s AP balance, by-entity Outstanding, DPO, the aging (screen, CSV, email) and the dashboard's overdue, due-soon and upcoming totals still add face amounts, so an invoice credited in full, which no run will pay, sits in them for good and ages into 90+. Shown by a probe test: USD 1,000 fully credited and 100 days late read 1,000 in the balance and in 90+. **Durable fix, if the owner agrees:** read `applied_credit_integrity.applied_credit_sum_sql` in all of them in one change, since the aging must equal the AP balance, and show the net beside the face amount in the lists they open. **Trigger:** the owner's answer, or the first ledger that does not tie out over a credit.
- [ ] **(c) The DPO trend understates every past month.** `_monthly_dpo_snapshots` (`backend/app/api/analytics.py`) takes a month-end balance from invoices that are open TODAY and dated by that month, so whatever has been paid since is missing, and older months read lower for that reason alone. The chart and `/drill/dpo` share it. Shown by a probe test: a USD 1,000 invoice dated last month and paid since gives last month a balance of 0 and a DPO of 0.0. **Durable fix:** the balance as it stood at month end: approved by then (`approval_date`) and not yet discharged (completed payment date, `erp_paid` history), stating which invoices cannot be placed. **Trigger:** the next change to DPO, or a CFO asking why it climbs.
- [ ] **(c) Accruals count received goods that were invoiced long ago, and count them beside their open PO.** `_received_amounts` values every `received` goods receipt, whatever its PO's status and whether or not an invoice has since been paid against it, although the field is documented as received and not yet invoiced; `total_accrual` then adds the open PO in full as well. Only invoices still unposted are netted off. Found by reading, not run. **Durable fix:** per PO, the received value less what has been billed on it, never below zero, and only the unreceived part of the open PO; the definition needs an accountant's yes. **Trigger:** the owner's answer on the definition.
- [ ] **(c) A custom report's pages have no total order.** `report_builder.run_report` pages with `OFFSET` and orders only by the columns the user sorted on, or by nothing, so groups that tie can repeat or go missing between pages, and a saved row limit with no sort returns arbitrary groups (the shape of §108). Found by reading, not run. **Durable fix:** append every group-by expression to `order_by` in `compile_spec`, and pin it on the compiled plan as §108 does. **Trigger:** the next change to the report builder.
- [ ] **(c) The cash-flow forecast CSV names no currency and does not say when it mixes them.** The period rows carry `unconverted_count` and the exporter drops it, for the download and the emailed report alike; `vendor_spend` and `aging_snapshot` export both facts. Found by reading, not run. **Durable fix:** append `reporting_currency` and `unconverted_count` at the end of the row and update the header pin. **Trigger:** the next change to that exporter.
- [ ] **(c) The dashboard's `approval_bottleneck` ignores the selected entity.** Every other figure of `GET /api/dashboard` is scoped by `X-Entity-ID`; this one reads all pending steps. No web or mobile screen shows it today. Found by reading, not run. **Durable fix:** join the step's instance and invoice and apply the entity scope. **Trigger:** the first screen that shows it.
- [ ] **(c) Three malformed analytics inputs are answered 500.** Each shown by a probe test: `POST /api/analytics/forecast_variance` with a `forecast` that is no number, or with a month that is not an object, and a report filter such as `created_at <= 9999-12-31`, which adds a day past the last date. **Durable fix:** a 422 naming the field, as the month check beside it does, and the date refused in `report_builder._coerce_scalar`. **Trigger:** the next change to either.
- [ ] **(c) A NUL byte in a JSON string is a 500, not a 422.** Run: `POST /api/api-keys` and `POST /api/webhooks` with `"name": "a\u0000b"` both raise from Postgres, which cannot store it. No route has a general check, so other free-text fields are likely the same (found by reading, not run). **Durable fix:** one refusal for the whole app (a body and query check that answers 422), not a validator per field. **Trigger:** the next change to the app's request handling, or a 500 from one in production.
- [ ] **(c) One tenant's slow webhook receiver delays the other tenants' retries.** Found by reading, not run. `delivery.deliver_due` takes 100 due rows in time order and sends them one at a time, so with the 10 s deadline (decisions §1023) a tenant with 100 due deliveries to a dead host holds the sweep for about 17 minutes. First attempts are not affected: they run on their own tasks. **Durable fix:** a per-subscription share of each page, or a small bounded number of sends at once, each on its own session. **Trigger:** `FEOH_WEBHOOKS_ENABLED` with more than a few subscribing tenants.
- [ ] **(c) `webhook_deliveries` is kept for ever and no erasure reaches it.** Found by reading, not run. Each row's payload carries a vendor name and invoice number; the retention sweep and the erasure code do not name the table, and only closing the workspace clears it. **Durable fix:** a retention period for finished deliveries, and an answer for a sole trader's name in a stored payload (a delivery is signed over its exact bytes, so it is deleted, not edited). **Trigger:** the owner's or CISO's answer on the period; needed before the first erasure request from a sole trader at a tenant with webhooks.
- [ ] **(c) The published text for `invoice.erp_bill_voided` describes only one of its two doors.** Found by reading, not run. `schemas/webhook_events.py` and `public-api.md` say the bill was voided "from a duplicate or fraud flag" and that the flag stays open. Since decisions §595 the same event is sent for `POST /api/invoices/{id}/void-erp`, where there is no flag and the bill may be corrected and posted again. **Durable fix:** reword both, and add a dated entry to `v1_changelog` so integrators hear of it. The payload does not change. **Trigger:** the next `v1` changelog entry.
- [ ] **(c) A vendor's DSAR export carries another supplier's chat.** Found by
      reading, not run. `services/privacy_export.py`'s `chat_messages` section
      selects every message on the vendor's current invoices, so an invoice AP
      moved from one supplier to another puts the first one's messages in the
      second one's bundle (and leaves them out of the first one's). **Durable
      fix:** place each message by supplier as
      `supplier_chat.list_supplier_messages` does, in both directions.
      **Trigger:** the next change to the vendor export, or a request for a
      vendor whose invoices were re-linked.
- [ ] **(c) A chat message does not store the vendor it was exchanged with.**
      §1024 derives it from the audit trail. **Durable fix:** a nullable
      `supplier_chat_messages.vendor_id` stamped on post and moved by a vendor
      merge (`vendor_merge.VENDOR_FK_CHILDREN`), backfilled with §1024's
      derivation, which then goes. **Trigger:** the next migration that touches
      supplier chat, or the export entry above.
- [ ] **(c) Two first messages on one invoice at the same moment: one is a
      500.** Found by reading, not run. `supplier_chat.get_or_create_thread`
      reads, then inserts under a unique index, with no recovery; the refused
      message is not saved, and an attachment already uploaded is left in
      storage. **Durable fix:** `INSERT … ON CONFLICT DO NOTHING`, then read the
      row. **Trigger:** a report of a failed first message, or the next change
      to that function.
- [ ] **(c) The portal's "waiting N days" restarts on any edit.** Found by
      reading, not run. `api/portal._portal_invoice_item` counts from
      `invoices.updated_at`, which any save moves, so a supplier is told "0
      days" for an invoice that has been in review for weeks. **Durable fix:**
      count from `entered_review_at` (§978) for review, and from the status
      change for the other buckets. **Trigger:** the next change to the portal's
      invoice list.
- [ ] **(c) A workspace whose paid subscription was canceled for non-payment
      cannot subscribe again by itself.** When the provider's retries run out,
      the row goes to `canceled` and the workspace reads as Free. The billing
      page then shows "This workspace isn't on a billing plan yet" with only a
      "Contact sales" link, and `change-plan` and its preview answer 404
      (`no_live_subscription`, pinned by
      `test_plan_change_no_live_subscription_raises`). No script restores a
      row either. The UI half was found by reading, not run. **Needs the
      owner's call:** may such a workspace choose a plan again at once, or
      must it settle the unpaid invoice first? **Durable fix:** give it a live
      Free row (`plan_catalog.ensure_subscription`, audited) when it is
      canceled or when it next prices a plan, with the unpaid-invoice rule in
      front if the owner wants one, and page text that says the subscription
      ended. **Trigger:** the first paid workspace canceled by the provider,
      or before more than a handful of paid customers.
- [ ] **(c) A saved card can become the default with no audit row.**
      `POST /api/billing/payment-method/default` adopts the card, then lists
      the saved cards, then writes `billing.payment_method_updated`. If the
      list call fails, the route answers 502 with the default already changed
      and nothing on the trail. Found by reading, not run. **Durable fix:**
      write the audit row straight after the adoption, before the list.
      **Trigger:** the next change to that route, or the first
      `list_payment_methods` failure in production.
- [ ] **(c) A subscription that ends before its scheduled date starts its Free
      period in the future.** `apply_scheduled_downgrade` starts the Free row's
      window at `pending_plan_effective_at`. If the provider ends the
      subscription earlier (canceled by hand in its dashboard, or its retries
      ran out), the row and the `billing.plan_changed` audit row carry a date
      that has not come yet, and the page shows a period that has not begun.
      Found by reading, not run. **Durable fix:** use the earlier of that date
      and now. **Trigger:** the first such early end, or the next change to
      `scheduled_downgrade`.
- [ ] **(c) Deleting an invoice deletes the credit memos applied to it.**
      `api/invoices._delete_invoice_cascade` treats `CreditMemo` as owned by the
      invoice, but a supplier's credit is a record of its own, and an applied one
      cannot even be voided. Deleting a rejected invoice (single or bulk) removes
      the credit (shown by a throwaway test: apply, delete, no memo left), so the
      supplier's next invoice is paid in full; the invoice's
      delete audit row does not name it. **Durable fix:** choose one: refuse the
      delete while an applied credit names the invoice (as
      `_delete_refusals` does for a live payment), or put the memo back to `open`
      with an audit row (`credit_memo.reopened`) in the same transaction. The
      second changes "an applied memo is never undone" (decisions §189, §214), so
      it is the owner's call. **Trigger:** the owner's choice, or the first
      deleted invoice that carried a credit.
- [ ] **(c) At a 200% text size, a fixed table's headers and row-action buttons still overrun their columns.**
      Widths are px and text is rem, so raising the browser's text size (not
      its zoom, which scales both) doubles the text alone. Found by measuring
      strings, not in a browser (decisions §1028, which fixed the pills): fr
      "Relancer l’enregistrement dans le système comptable" is about 635px in
      the 410px actions column, because `RowAction` is `nowrap`, and de
      "Rechnungen" about 179px in /vendors' 120px header. **Durable fix:** let
      a fixed table's `<th>` break a word (`SortableHeader`'s button included)
      and let `RowAction` wrap inside a fixed `td.actions`, with
      `layout-stability.spec.ts` still measuring both at 100% with the break
      switched off, plus one 200% case. **Trigger:** the next change to
      `RowAction` or `SortableHeader`, or an accessibility review of the
      VPAT's 1.4.4 row, whose "text scales to 200%" holds for zoom only here.
- [ ] **(c) Tapping a notice that arrived while the app was open does nothing.**
      Firebase shows no notice for a push that arrives in the foreground, so
      `PushService._handleForegroundMessage` draws a local one, with no
      `payload` and no tap handler on `_localNotifications.initialize`. A tap
      brings the app forward and opens nothing, while the same push in the
      background opens its record. Not live: push is off (§700). Found by
      reading, not run. **Durable fix:** pass `message.data` as the local
      notice's JSON payload and send its tap (and the launch details, for a
      tap after the app was closed) through `openFromNotification`, so the
      workspace check (§1029) covers it. **Trigger:** before push is switched
      on.

### Surfaced by the round of 2026-12-26 (PR #916, decisions §984–§998)

- [ ] **(c) A handover whose named owner has left the address has no way on for the partner.**
      The address can change once the owner invitation has expired (§952
      refuses it only while one is live). The partner's re-send then answers
      `409 invitation_needs_replacing`, the invitation cannot be withdrawn or
      re-addressed while the workspace is attached, and naming an owner is
      refused while the handover waits. An independent admin's claim, support
      or a detach are the ways on. Found by reading, not run. **Durable fix:**
      an owner decision: let the partner name the owner again, with the
      step-up, once the invitation can no longer be accepted. **Trigger:** the
      first report of it, or the next change to naming an owner.
- [ ] **(c) A large import with the anomaly rule on has to be uploaded more than
      once.** The import asks for at most 60 seconds per request, five calls at
      a time (`BATCH_ASK_SECONDS`, `BATCH_ASK_CONCURRENCY`, §980, §995). Each
      live row from a vendor with approved history is its own model call, so
      the rows not reached are left out as `invoice_checks_unsettled` and land
      only when the file is imported again. Nothing is lost or unchecked, and
      each upload makes progress. **Durable fix:** run the import as a
      background job that keeps its answers and reports progress. **Trigger:**
      the first tenant with `llm_anomaly_enabled` on that imports more than
      about a hundred open invoices at once.

### Surfaced by the round of 2026-12-25 (PR #913, decisions §970–§974)

- [ ] **(c) Rows opened before §971 for a level naming nobody keep the delegate sentence.** They carry `exception.approval_chain_cfo_shortfall`; the dedupe key matches today's, so no corrected row replaces them. **Durable fix:** none planned; a data migration would have to work out which stored rows were for open levels, which the row does not record. **Trigger:** only if such a row is asked about before it closes.
- [ ] **(c) The mailed address-change link does not open in the phone app.**
      §974 put the ask, the waiting request and Cancel on the phone's Settings,
      but the link mailed to the new address still opens
      `/profile/confirm-email` in the browser, which asks for a web sign-in as
      the same account. A person who only uses the app has to sign in on the
      web to finish. **Durable fix:** serve the platform association files from
      the platform host (`/.well-known/assetlinks.json` with the release
      signing certificate's fingerprint, and `apple-app-site-association` with
      the team and bundle id), add the Android intent filter
      (`android:autoVerify`) and the iOS associated-domains entitlement for
      `/profile/confirm-email` only, and a phone confirm screen that shows the
      change and calls `POST /api/auth/account/email/confirm` on a button
      press (never on open, §952 item 2), handling `email_change_invalid`,
      `email_changed_not_signed_out` and a signed-out or different-account
      session the way the web page does (`utils/emailChange.ts::confirmFailure`).
      A custom-domain workspace is not affected: the account's mail links to
      the platform's own host (§703). **Trigger:** the next change that hosts
      files under `/.well-known/` on the platform host, or the first person
      who cannot finish a change from the phone.
- [ ] **(c) In `lambda` audit mode the punch-out expiry sweep queues its audit messages before its batch commits.** Since decisions §1009 `catalog_service.expire_abandoned_sessions` writes the batch's new status first, then sends its rows together (one lookup, one request per ten), so a failed write sends nothing and the locks are held for at most 20 requests, not 200. What is left: a commit that fails after the send, or a later group of ten that is refused, leaves `punchout.session_expired` messages for sessions still `pending`, queued again at the next tick. Read, not run. **Durable fix:** the outbox or the send after commit in "In `lambda` audit mode a message can outlive the change it describes"; there is nothing left to do in the sweep alone. **Trigger:** that decision, or the first deployment with `FEOH_AUDIT_MODE=lambda` and a punch-out catalog.

### Surfaced by the round of 2026-12-25 (PR #912, decisions §964–§969)

- [ ] **(c) An address SES cannot take is still accepted when it is saved.** Since §969 the SES adapter sends an internationalised domain as Punycode and refuses, by name and before the call, a local part outside ASCII (`address_not_ascii`) or a domain it cannot encode (`address_domain_not_encodable`). Nothing refuses such an address earlier: `app/utils/emails.py::looks_like_email` admits both on purpose (`tests/test_email_shape.py` pins `ap@例え.jp`), and it is the one shape rule for signup, an account's change of address, vendor and portal contacts, the privacy contact and report recipients; `FEOH_EMAIL_FROM` has no validator at all. So the person learns at the first failed send, from the log. A sender value the adapter cannot split into a name and an address (an unquoted comma in a configured `FEOH_EMAIL_FROM` name) is refused as `address_not_ascii` although its address is ASCII, so the reason misleads there. The `smtp` adapter converts no domain either, and fails on a relay without SMTPUTF8 where Punycode would have delivered (read, not run). **Durable fix:** a second predicate beside `looks_like_email` for "an address our mail provider can reach", with a refuse-or-warn choice per caller and localised refusal codes; a boot check of the from-address when the provider is `ses`; Punycode in the `smtp` adapter; and a look at rows already stored. A product call, since it turns away addresses that are valid elsewhere. **Trigger:** the first customer or supplier with such an address, or the next change to `looks_like_email`.
- [ ] **(c) In `lambda` audit mode a message can outlive the change it describes.** An audit row is sent to the queue inside the caller's transaction, so a transaction that then rolls back leaves its messages behind, and since §966 so does a batch whose later group fails after an earlier one was accepted (more than ten rows). Every `lambda`-mode send, not only the import. A batch is also quicker to fail than single sends were: one entry SQS reports as failed in an otherwise accepted request (a transient `InternalError`) ends the import, where a single `send_message` meeting the same fault is retried by the client library; a failed entry is not re-sent because re-sending alone would put it after its successors (§966). **Durable fix:** an outbox row in the tenant transaction drained after commit, or a send after commit through `services/post_commit.py`; either changes what every `lambda`-mode audit send means, so it needs its own decision. **Trigger:** the first deployment with `FEOH_AUDIT_MODE=lambda`.

### Surfaced by the round of 2026-12-24 (PR #907, decisions §939–§943)

- [ ] **(c) Any buyer role can convert another buyer's punch-out cart, by id.**
      The session read and convert are open to every buyer role in the entity;
      the list is own-sessions only, so ids are not handed out. The BuyerCookie,
      and the start URL that carries it, are now read by the buyer who started
      the session only (decisions §991). Found by reading, not run. **Owner's
      question:** may a manager convert another buyer's cart? If not, hold both
      routes to `requested_by_user_id`. **Trigger:** that answer, or the first
      tenant with a live supplier.
- [ ] **(c) Level 0's waiting time starts again at the first approval when the sweep had not started the chain.** `review.approve_invoice` starts a chain through `init_chain_for_invoice` with no `entered_at`, so the level is dated to that approval, not to the open approval step the sweep reads (`approval_escalation._review_entered_at`). It matters only on a first level that needs more than one signature and has `escalation_hours`: the rest of the level is passed on that many hours after the first signature, not after the invoice entered review. Every invoice, not only those of §941. Found by reading, not run; it may be intended, and no decision says so. **Durable fix:** pass the step's time at the first approval too, or record that the first signature restarts the clock. **Trigger:** the next change to how a chain is started in `review.py`.
- [ ] **(c) An import still holds the workflow's share lock, and a running experiment's row, from its last step to its commit.** §943 made the work under them one read and one write of the experiment and one flush, whatever the file's length; the locks themselves have to reach the commit (§868, §891). Saving that workflow, and creating invoices under the experiment, wait that long. Not timed. **Durable fix:** none without a design change; if the wait is ever felt, measure the flush first (instances and audit rows for the whole file), then consider importing in the background with the freeze as its own final short transaction per file. **Trigger:** a measured wait of more than a second or two on a workflow save or an upload during an import.

### Surfaced by the round of 2026-12-24 (PR #909, decisions §944–§953)

- [ ] **(c) Check the scheduled reports once for people who already left.**
      Since §947 a workspace that ends a membership takes the person's address
      off its reports. Left: people who left, were removed or deactivated,
      or were erased before §947 (before §888 for an erasure) may still be
      listed, and the workspace may hold nothing to match them by. **Fix:** an
      admin of each workspace reads its recipient lists once and removes anyone
      who should not be there; no code can tell a former employee from an outside accountant.
      The CISO should confirm §947's first point: a person's own account
      deletion does not edit another workspace's lists. **Trigger:** the release
      that carries §947.
- [ ] **The published DPA and register still say there is no privacy contact to
      record.** ⚠️ COUNSEL FIRST.
      ([#427](https://github.com/jaredhoward-dev/feohledger/issues/427)) The
      contact is built (decisions §950): an administrator records one address at
      `/organization?section=privacy-contact`, and the notice goes to it as well
      as every active administrator. `/legal/dpa` § 8 item 1 and
      `/legal/sub-processors` § 9 still say none can be recorded and offer to copy
      the notice by hand. The offer is honest but the first half is now untrue.
      **Counsel decides:** whether "as well as the administrators" is right, or a
      customer may name the contact *instead*; and whether § 9's "a change to what
      an existing provider receives" reaches a provider that receives no personal
      data (Open Exchange Rates now also gets a rate date, corrected in § 3 with no
      notice and no change-log row).
      DPA § 11 already promises breach notices to "the security or privacy
      contact you have designated in your tenant"; the panel names sub-processor
      notices only, so decide whether it should name breaches too (the breach
      runbook now says to use it).
      **Durable fix, once approved.** In `/legal/dpa` § 8 item 1, replace from "It
      goes to your administrators because" to the end of the item with: "It goes to
      your administrators because they are the contact the Service holds for you.
      An administrator can also record one privacy contact in your organisation
      settings, for example your data protection officer, and each notice sent after
      that goes to that address as well as to your administrators." In
      `/legal/sub-processors` § 9, replace from "It goes to your organisation's
      administrators because" to "copy the notice there by hand." with: "It goes to
      your organisation's administrators because they are the contact the service
      holds for your organisation. An administrator can also record one privacy
      contact in the organisation settings, and each notice sent after that goes to
      that address as well." Then drop the by-hand instruction from
      `docs/sub-processors.md` § Maintenance and bump `LAST_UPDATED`. Neither page
      has an acceptance version, so nobody is asked to accept again.
      **Trigger:** the release that ships §950, or before the DPA is countersigned
      by a customer with a DPO, whichever is first.

### Surfaced by the rounds of 2026-12-24 and 2026-12-25 (PR #910, decisions §954–§963)

### Surfaced by the round of 2026-12-24 (PR #903, decisions §914–§923)

### Surfaced by the round of 2026-12-23 (PR #901, decisions §897–§900)

- [ ] **(c) Pillow's ImageMath overflow is ignored, not fixed, until a release
      carries the fix.** GHSA-rr9w-vmjp-9cg9 has no patched release, so
      `osv-scanner.toml` ignores it until 2027-01-31 (decisions §900). Nothing
      here runs `ImageMath`. **Durable fix:** raise the Pillow floor in
      `backend/pyproject.toml` to the first fixed release, recompile both
      locks, and delete the `osv-scanner.toml` entry. **Trigger:** the first
      Pillow release after 13.0.0, or the entry's expiry.
### Surfaced by the round of 2026-12-22 (PR #898, decisions §877–§891)

- [ ] **(c) Ownership disputes are exported and never erased: a decision for
      the operator, with counsel or the CISO.** An erasure leaves the
      statement, the decision note and the uploaded documents. They may be
      evidence the platform must keep. Nothing was changed (§888). Options:
      **(A) Keep everything, and say so.** Strongest record if a decision is
      challenged. It needs a stated ground (GDPR Art. 17(3)(e), legal claims),
      and "for ever" is hard to defend; documents may show identity papers or
      other people. **(B) Keep everything for a fixed time after the decision,
      then purge.** The usual middle course. Someone must choose the period
      (limitation periods differ by country), and it needs a sweep and a hold
      for a live case. **(C) On erasure, delete the documents and the
      statement, keep the outcome, dates and ids.** Least data held. The
      platform can no longer show why it moved a workspace, and a losing
      claimant could erase the evidence against them. **(D) On erasure,
      replace names and addresses and keep the rest.** Looks balanced, but
      free text and scans cannot be reliably cleaned, so it promises more than
      it does. Engineering suggestion, not legal advice: B, with an open
      dispute never purged. **Trigger:** before the first erasure request from
      someone with a dispute, or the next compliance review.
- [ ] **(c) Check the published legal pages against §888.** Not edited there.
      Proposed for the Privacy Policy's retention section, for counsel:
      "What you type to sign up is deleted a day after the link we email you
      expires." and "Your conversations with the assistant are included when
      your data is exported, and deleted when it is erased." The export also
      does not say which scheduled reports a person is a recipient of; add it
      if counsel reads that as part of access. **Trigger:** the next edit of
      the legal pages.
- [ ] **(c) In `lambda` audit mode a refused attempt can still leave audit rows
      behind.** `dispatch_audit` sends at once, so a rollback does not recall it.
      An agent run is the worst case: after `resolver.apply` has approved, and so
      audited, the coordinator still checks for a finding that persists, an
      implicated receipt, PO over-billing and a passed contract cap. Each unwinds
      the approval, but `invoice.approved` is already on the queue, so the trail
      records an approval that never happened. Also: the `invoice.approval_chain_reset`
      of a correction the level gate then refuses, the findings
      `refresh_warnings` audits before `/approve`'s money gates, and the restore or chain
      reset the `missing_po` and `multi_po_split` agents make before an approval
      that is refused. (A restore made by `/approve` or `/complete` itself is
      sent last since §1008.) Found by reading, not run.
      **Durable fix:** send audit messages after the commit
      (an outbox), which covers every audited door; or, for the agents alone,
      judge the four before the approval. **Trigger:** setting
      `FEOH_AUDIT_MODE=lambda` on a deployment, first of all one where agents may
      auto-resolve.
- [ ] **(c) Whether a staff note on a privacy request may be withheld from the
      person's export has had no legal read.** §879 marks the note
      (an erasure's note, an override's reason, an unmasked export's
      justification) instead of quoting it, and claims no legal basis for it.
      The note is likely the person's personal data, and an override's reason
      explains a decision about them. The unmasked export's note is also the
      only place the export could say that their bank details were disclosed
      unmasked. **Durable fix:** counsel or the CISO decides, per kind of note,
      whether to disclose it, withhold it on a named basis, or say "unmasked"
      as a field of its own. **Trigger:** the next legal review of the
      privacy set, or the first person who asks for a withheld note.
### Surfaced by the round of 2026-12-12 (PR #869)

- [ ] **(c) Counsel: confirm the basis for withholding AP's fraud-control
      notes from a supplier's DSAR export.** §794 withholds the bank-change
      review note and a manual payment-block reason under GDPR Art.
      23(1)(d) (in the UK, DPA 2018 Sch. 2 para 2). That reading is ours,
      not counsel's, and the restriction is not absolute. **Durable fix:**
      counsel confirms the basis (or names the right one) for each market
      we serve, and `backend/docs/privacy.md` § Internal fraud-control
      notes records their answer. **Trigger:** the first supplier DSAR in
      production, or the next counsel review of the privacy pages.

### Surfaced by multi-workspace membership, phases 4 and 5 (2026-12-10, #614, PR #864, decisions §717–§752)

- [ ] **(c) "Email me my workspaces" cannot be sent from the phone.**
      `POST /api/workspace-lookup` requires hCaptcha in every deployed
      environment (§553) and the app has none, so the phone's link opens the
      website's `/find-workspace` and the person retypes their address
      (§747). **Durable fix:** a captcha-free path the app can use (app
      attestation, or the lookup accepted from a signed-in session for its
      own address), with the same answer for every address. **Trigger:** a
      partner firm's staff asking for it, or the first phone-only user of a
      shared account.
- [ ] **(c) The override covers the workspace's erasure and the admin's
      delete, not the person's own requests.** Since §859 an admin can
      override a deferred erasure, and since §864 a refused delete
      (`POST /api/admin/users/{id}/delete-override`), each with a reason and
      a second factor, past every open record except work waiting on the
      person and a run that can still move money, by one rule
      (`privacy_erasure.override_blockers_holding`). The person's leave has
      no override by design (they are implicated in the records; the
      refusal sends them to an admin, §864). A deferral the person's own
      deletion could not close in another workspace is closed by a sweep
      (§869). Still open: the person's own account deletion has no
      admin-side counterpart beyond the workspace's erasure. There is
      no lapse. **Durable fix:** keep the id on re-add
      (`docs/known-issues.md`), which would let every hold but the stranded
      approvals go, and with it the overrides' reason to exist.
      **Trigger:** the first deferral of a person's own account deletion a
      customer cannot clear, or the keep-the-id work.
- [ ] **(c) The published legal pages and the RoPA do not mention that an
      erasure can be deferred.** The compliance read of §754 named the
      places: the DPA's "Two limits on erasure" and its erasure paragraph
      (`frontend/src/routes/legal/dpa/`), the Privacy Policy's rights list
      and its "What the automated tools do" paragraph
      (`frontend/src/routes/legal/privacy/`), and `docs/ropa.md`'s
      data-subject-requests line. Each needs one sentence: an employee
      user's erasure waits while records in the workspace that are still
      open rest on that person's account id; the customer, as controller,
      decides this and tells the person why. **Durable fix:** add the
      sentences, with counsel's wording for the legal pages (a change to a
      published page bumps its version and re-prompts acceptance,
      §495). **Trigger:** the next revision of the legal set, and before
      the first deferral reaches a real data subject.
- [ ] **(c) A first second factor enrolled from an identity-provider
      session on an account one workspace uses stays the account's.**
      Since §768 a session the account's own password opened enrols a
      first factor with nothing more asked, sole or shared, and where a
      second factor is required of the account it must have passed the
      sign-in challenge. A session a workspace's identity provider opened
      is still answered by §703's rule: free on an account with one
      membership, the account's password on a shared one. Three things
      follow. The two answers differ, so on an account with no factor they
      say whether it is shared (the question §757 and §758 keep such a
      session from asking elsewhere). A factor enrolled from such a session
      on a sole account stays on the account when another workspace later
      comes to use it. And a member who signs in only through an identity
      provider, on a shared account with no password, cannot enrol a first
      factor until they set a password (`docs/authentication.md` § A shared
      account without a password and a first second factor). **Durable
      fix:** decide between (1) a first factor needs the account's own
      session everywhere, with a passkey-first path for single-sign-on
      members that a workspace cannot complete for them, and (2) a factor
      enrolled from an identity-provider session is recorded as that
      workspace's and counts only there. **Trigger:** before the first
      customer runs SSO on a workspace whose members also belong to
      another.

- [ ] **(c) Someone who signs in only through an identity provider, on an
      account two workspaces use, has nobody who can rename them.** §757
      refuses their own session, and §762 refuses each workspace's admin
      while the other has them in force. The profile form now says so
      instead of offering a Save (§764); for a person only one workspace
      has, the admin's rename works. **Durable fix:** a display name and a
      mail language on the membership, so a workspace-managed name never
      has to be the account's. **Trigger:** the first SSO customer who
      asks, or the next change to the profile page.
- [ ] **(c) A second factor enrolled before a workspace began requiring
      one is accepted as it stands.** §768 asks, where a second factor is
      required of an account, that a FIRST factor be enrolled from a
      session that proved the account's mailbox. A factor already on the
      account when a workspace turns the requirement on (or when the
      account joins one that has it) was enrolled under the earlier rule,
      and nothing records how: it satisfies the requirement from then on.
      Turning the requirement on now ends the workspace's password-only
      sessions at once, except the acting admin's own (§961); the same
      people's password-only sessions in their other workspaces still stop
      at their next renewal (30 minutes idle at most). **Durable fix:**
      record on each factor when and from what kind of session it was
      enrolled; show the workspace's admin which members' factors predate
      the switch, with a "ask them to enrol again" action that the person
      completes from a mailed-code session. **Trigger:** the first
      workspace that turns the requirement on with members who also belong
      to another, or the next change to the Security panel.

- [ ] **(c) A person can leave, or delete their own account, as soon as
      what they approved is paid, and the workspace's screens then show no
      name for their rows.** The open-records hold (§754) ends when an
      invoice is paid. From that moment the person's own leave
      (`POST /api/auth/memberships/leave`) or account deletion goes
      through with no waiting period, and the workspace learns of it from
      the audit row written afterwards. The account id stays on every row,
      and the auditor export keeps the address the workspace recorded for a
      former member, but an erased account's address is the tombstone, and
      the roster, the invoice trail and the audit console resolve no name
      for it (`services/member_names`). **Durable fix:** (1) a waiting
      period on leave and self-erasure for someone who approved, executed
      or created a payment run in the last N days, as a retention ground
      the controller states; (2) tell the workspace's admins when the
      request is made, not only when it completes (with the notification
      entry above); (3) write the actor's display name into the audit row
      at the time of the act, so a later removal cannot blank it.
      **Trigger:** the first customer audit that asks who approved a
      payment made by a former member, or the keep-the-id work
      (`docs/known-issues.md`).

### Surfaced by the public website for search engines (2026-12-09, #858, decisions §711)

- [ ] **(c) The public website is English to a crawler.** Every prerendered
      page is rendered in English (the visitor's locale applies after
      hydration), and there are no per-locale URLs or `hreflang` alternates,
      so a search engine indexes and lists English only: the landing pages'
      `<title>` and description included, although their copy is catalogued
      in all six locales since decisions §716. No native speaker has checked
      those five translations. **Durable fix:** when a non-English market is
      targeted, have a native speaker review that locale's
      `marketing.landing.*` strings, prerender locale-prefixed public pages
      with `hreflang` links between them, and list them in the sitemap.
      **Trigger:** marketing starts in a non-English market.

### Surfaced by the portal-login deactivation (2026-12-09, decisions §715)

- [ ] **(c) Most of the web app shell is the English main catalogue.**
      Measured locally 2026-12-26: gated total 468,736 bytes of 491,520
      (22,784 left, from 10,631); shell 186,670; heaviest route /payments
      56,378 (from 66,738), then /organization 55,913, /expenses 53,913;
      largest main catalogue 82,046 (ja). The /expenses copy (218
      `expenses.*` keys) is now a route-loaded slice, and six of /payments'
      dialogs are fetched when they are opened (decisions §998).
      **What is left in the shell:** the English main catalogue is still a
      static import, so a reader in any other language downloads English and
      their own. 95 `payments.*` and 21 `expenses.*` keys stay in it because
      shared code renders them on other routes.
      **Durable fix:** load English main lazily and have the root layout
      await the reader's catalogue (needs a decision: the prerendered public
      pages hydrate in English, and `m()` must have text before the first
      render). Smaller steps: move more route copy into slices
      (`workflows.*`, `exceptions.*`, `expenseModal.*`, `policyModal.*`;
      check each prefix's shared renderers with `slices.test.ts` first), at
      a small net gain each, since the total counts one catalogue of every
      kind (the `expenses` slice netted about 1.8 KB); or fetch the dialogs
      of the next three routes on open. /payments alone is no longer worth
      trimming: /organization is 465 bytes behind it. Raise the ceiling only
      with a dated entry in `.github/workflows/web-bundle-budget.yml`'s log.
      **Trigger:** the next red `bundle-budget` run, or before a feature
      that adds weight to the shell or the heaviest route.

### Surfaced by the #839 final verification (2026-12-08, decisions §703)

- [ ] **(c) Nothing proves the owner a partner names is the client.** A
      partner names a client workspace's owner by address, at provisioning
      or later, and whoever holds that address controls the workspace. The
      naming is recorded in both audit trails, the partner's other admins
      are emailed and the roster says who named the owner until they
      confirm, but all of that detects a wrong address after the fact.
      **Durable fix:** an out-of-band proof of client ownership before a
      partner-named owner counts: for example a code sent to a contact the
      client registered independently of the partner, or a check against the
      client's verified domain. The same proof closes a smaller gap: a
      partner firm with a single admin has no other admin to email when the
      owner is named, so nobody but the namer hears of it. **Trigger:**
      before the first partner firm onboards real clients.
### Surfaced by the post-deploy extraction smoke (2026-12-06, decisions §699)

- [ ] **(c) The ECS extraction smoke is unproven until `aws-deploy.yml` is armed.**
      `deploy/aws-extraction-smoke.sh` (decisions §958) is tested only against
      an `aws` stub. **Operator steps on merged code:** set the
      `EXTRACTION_LAMBDA_FUNCTION` environment variable; grant the deploy role
      `lambda:InvokeFunction` on that function (and `logs:GetLogEvents` on the
      task's log group so the task's output reaches the run log); give the
      extraction Lambda a timeout that covers two reads. **Trigger:** arming
      `aws-deploy.yml`; the first armed release's `lambdas` job shows the
      smoke's lines from both the Fargate task and the Lambda.

### Surfaced by the production sandbox journey (2026-12-06, decisions §701)

### The customer journey suite (2026-12-06, PR #831)

`frontend/tests-e2e/journeys/bookkeeper-owner.spec.ts` walks the target
customer's whole path. Each step the 2026-12-06 production sandbox run found
broken is a `test.fixme` naming its finding and the PR fixing it. **The trigger
for every entry here is that PR merging: delete the step's `fixme`, see it pass
(`pnpm test:journey`, or CI's `erp-e2e` job), and delete the entry.** If the
step still fails once the fix is on `main`, the fix missed the customer's path,
and that is the bug to chase, not the assertion.

### Surfaced by the PR #827 money-path review (2026-12-06, decisions §697)

- [ ] **(c) The amount floor approves an intake draft for the manager who
      edited it.** An invoice nobody uploaded (email intake, PEPPOL) whose AI
      read *worked* lands in draft with an empty segregation set. A manager
      who changes its vendor or amount and then presses Submit (`/complete`)
      has it auto-approved below `auto_approve_below`, recorded as approved by
      them: a manage-role edit is not stamped (`stamp_entry_editor`,
      approve-with-corrections), so the floor's segregation degrade cannot
      bind. It is the same act a manager may already do by hand at review
      (correct, then approve), so this is a policy call, not a broken gate;
      a failed read keyed by hand is closed (§697: every keyer stamped, and
      the floor never fires for a keyed bill). **Durable fix:** in
      `/complete`'s `floor_fires`, refuse the floor when the caller made a
      material edit (vendor, amount, currency, number, lines) to this draft,
      read from a per-invoice "editors in draft" list stamped by `PATCH` and
      `PUT /line-items` beside `record_hand_keying` (no audit-log read: audit
      may ship to SQS), so the floor approves only figures the caller did not
      shape; review approve-with-corrections stays as it is. **Trigger:** a
      product decision that the floor must never stand in for an editor's own
      sign-off, a SOC 2 auditor question on floor approvals of edited intake
      bills, or the next change to `/complete`'s floor.

### Surfaced by the production sandbox journey (2026-12-06, decisions §702)

- [ ] **(c) Invoice Aging leaves out bills still in review — a product call.**
      The sandbox read "No open invoices with due dates" while a bill due Jan 4
      sat in review. Aging bands the open-AP population (`approved` →
      `payment_scheduled`) so it reconciles with the CFO AP balance
      (decisions §565, F-4); §702 changed only the empty-state wording to say
      so. **Durable fix, if wanted:** a second band set (or a toggle) for
      bills in review, kept out of the AP-balance reconciliation, rather than
      widening the population both figures share. **Trigger:** an operator
      decision that an owner wants pre-approval exposure on the dashboard.
### The published legal set has loose ends

- [ ] **An erased subject's legal-acceptance evidence still carries their IP.**
      ⚠️ CISO DECISION NEEDED. (decisions §495, §499) Erasure keeps the
      `legal_acceptances` / `vendor_user_legal_acceptances` rows (contract
      evidence, GDPR Art. 17(3)(e)) and never touches `audit_log`. The rows
      hold no IP, but the audit row for the same event —
      `auth.legal.accepted` / `portal.legal.accepted` — keeps `actor_id` and
      the raw client IP in `details`, so the evidence stays linkable to a
      person after erasure (the docs used to claim it "identifies no one";
      corrected in `backend/docs/privacy.md` § Audit trail). Whether the IP
      is part of the evidence worth keeping, or should be nulled on erasure,
      is the decision. **Durable fix, if nulled:** a narrowly-scoped
      exception in the migration-0022 audit immutability trigger for
      `details->'ip'` on those two actions, applied by
      `services/privacy_erasure` for the subject's own rows, with a test that
      the rest of the row is untouched — or stop writing the raw IP there and
      record a truncated / hashed form instead. **Trigger:** the CISO's call,
      or the first erasure request from a subject who accepted through either
      control.

### A Stripe subscription our row never recorded is detected but not resolved

- [ ] **Nobody has decided whether an unrecorded provider subscription is
      adopted or refunded.** A live plan change creates the Stripe
      subscription before our locked write (decisions §480); if that write
      fails the subscription bills while our row stays on the old plan.
      Detection and the alert exist (decisions §608): the
      `customer.subscription.created` webhook records it on
      `settings.billing.unrecorded_provider_subscriptions` with an audit row
      and an ERROR log, and the `billing-subscription-reconcile` sweep counts
      it as an attention counter, so `/api/health/sweeps` goes degraded. What
      is missing is the remedy: today an operator cancels it in the Stripe
      dashboard or the org's next plan change adopts it.
      **Durable fix:** a product call between adopting it onto the org's live
      row (repointing to `metadata[plan_code]`, audited, telling the customer)
      and canceling it with a refund; then build that action off the existing
      record, in the sweep or behind an operator button.
      **Trigger:** the first `unrecorded_subscriptions` alert in production,
      or before more than a handful of paid customers.
      Ref: [billing.md](../backend/docs/billing.md) § A subscription no row
      names is detected, not acted on.

### One adapter family still ships code no caller reaches

- [ ] **`services/financing_adapters` has no production caller.** The
      supply-chain-finance family (`mock` + the `c2fo` skeleton) is built,
      registered and tested, but nothing in `app/` selects a financing provider
      or requests funding. The Protocol violation that used to sit here is
      **fixed** — `C2FOAdapter.quote` / `.request_funding` return an ineligible
      `FinancingQuote` / unfunded `FinancingFundingResult` with
      `reason="provider_not_implemented"` rather than raising
      `NotImplementedError`, pinned by three tests in
      `tests/test_financing_adapters.py`.
      **Why still deferred:** unlike the corridor auction (now wired as an
      advisory read — [decisions.md](decisions.md) §42), financing has **no safe
      read-only half**. A financing quote is only meaningful if it can be
      accepted, and accepting it moves money to a supplier from a third-party
      financier — so wiring it up *is* the product decision about whether the
      platform offers supply-chain financing at all, not a step toward it.
      **Durable fix:** a product call, then the accept path with its own
      approval + audit story.
      **Trigger:** a decision to offer supplier financing.
      Ref: `backend/docs/dynamic-discounting.md`.

- [ ] **`modern_treasury` publishes no fee table, so it is skipped by the
      corridor auction.** `compare_quotes` now has a production caller —
      `POST /api/payments/corridor-quotes`, advisory and read-only — but an
      adapter with no fee schedule correctly reports `no_quote_endpoint` and
      drops out of the ranking, so a tenant on Modern Treasury sees an auction
      its own rail never enters.
      **Durable fix:** its real pricing, transcribed into the adapter's fee
      table. This is data, not code.
      **Trigger:** obtaining Modern Treasury's contracted pricing.
      Ref: `backend/docs/international-payments.md` § Multi-route quote
      optimization.

### E-invoice conformance is checked by our own code, not the official validators

Both generators were corrected this round to meet their standards
([decisions.md](decisions.md) §44, §45), and both are pinned by structural tests.
Neither is validated against the authority that will actually judge it.

- [ ] **BIS Billing 3.0 conformance is our own re-implementation, not the
      official Schematron.** NARROWED (round 21). The calculation rules
      (BR-CO-*) and code-list membership this entry named are now implemented
      (`services/e_invoice/{en16931_rules,codelists}.py`) and CI-tested, each
      rule with a satisfying and a violating document. Adding them immediately
      earned its keep: the generator mapped `Invoice.subtotal` into **both**
      BT-106 and BT-109, so every invoice carrying a discount or a shipping
      charge went out contradicting itself on BR-CO-13/15/17 with our
      conformance claim on it — fixed at the source in `mapper.py`
      ([decisions.md](decisions.md) §90).
      **What is still open:** (a) rules whose inputs the normalized model has no
      slot for — allowance/charge detail, invoicing periods, VAT point dates
      (tabulated in `en16931_rules`' docstring); (b) the fact that a pass still
      means "nothing we can compute objects", not conformance. The three long
      code lists (units, payment means, EAS) are held whole since
      [decisions.md](decisions.md) §1010. The asymmetry that makes the
      conditional declaration sound is unchanged: a **failure** provably does
      not conform.
      **Durable fix:** vendor the official EN 16931 + PEPPOL Schematron into
      `backend/tests/fixtures/` and assert generated documents validate in CI.
      Not done this round on purpose — this is a public repo and vendoring
      externally-licensed validation assets is a call to make deliberately.
      **Trigger:** the PEPPOL `as4_gateway` slice.

- [ ] **No FatturaPA XSD in the repo, so the generator is validated by
      inspection.** The root-only namespace-qualification fix cites the v1.2
      schema's `elementFormDefault` default and is pinned by a structural test,
      but nothing validates a generated instance against the real XSD.
      **Durable fix:** vendor the v1.2 XSD into `backend/tests/fixtures/` and
      assert the document validates.
      **Trigger:** the SdI clearance slice.

### Surfaced by the round-18 parallel sweep (2026-09-05)

One item remains of the four the round-18 agents traced to a file and line but
correctly did not fold into their own slice. It is not a defect that can bite
today.

- [ ] **(c) No live payment adapter consumes the wire ABA yet.**
      `resolve_routing_number` picks the right routing number per rail, but every
      shipped adapter identifies the payee by a processor **counterparty token**
      and transmits no raw bank coordinates — so today the resolver's only live
      consumers are the `mock` adapter and Positive Pay's ACH file (which reads
      the ACH number and is correct unchanged). The wire number is stored,
      staged under dual control, and surfaced; it is not yet transmitted.
      **Why it is not a defect:** the field had to exist before a counterparty
      provisioning path could send it, and the resolver is what makes the rail
      distinction unambiguous when one arrives.
      **Durable fix:** counterparty provisioning at the processor, which this
      codebase does not model at all.
      **Trigger:** wiring a payment adapter that hands a bank raw coordinates.
      See [decisions.md](decisions.md) §74.

### Surfaced by the issue #328 checklist reconciliation (2026-08-27)

Reconciling all 56 persona-panel findings and 8 acknowledged gaps against `main`
parked what was genuinely open here, so issue #328 could close — the checklist
itself is not a destination (guard rail 6). **Two of those findings remain**,
plus two product-fit gaps in the section below. Both are category **(c)**.

**Progress — PR #343** (`feat/portal-invoice-search-filter`):

| #328 finding | Status in #343 |
|---|---|
| Portal invoice list — no status/number filter | **done** — repeatable `status=` + `search=`, vendor-facing phase chips |
| Portal payment list — no status/number filter | **done** — same, via shared `PortalListFilters.svelte` |
| Vendor can't see why an invoice was rejected | **done** — `rejection_reason` on the portal API + rendered under the status pill |
| No resubmit path for a rejected portal invoice | **done** — `POST /portal/invoices/{id}/resubmit` + "Revise & resubmit" row control |
| URL filter/search persistence partial on `/invoices` `/payments` `/vendors` | **done** — `search` + status chip + (payments) tab now in the query string |
| No onboarding empty-state / CTA for a zero-data tenant | **done** — shared `ui/EmptyState.svelte`, adopted on the dashboard, `/invoices`, and `/portal/invoices` |
| No UI to create a vendor / invite one to the supplier portal | **done** — `+ New Vendor` header action (`CreateVendorModal`) + `Invite` row action (`InviteVendorPortalUserModal` → `SecretReveal`) |
| `/payments/queue` has no pagination | **done** — `?page=` on `GET /queue`, a `GET /queue/ids` select-all resolver, Load-More + whole-set select-all on the Queue tab |
| GBP→GB domestic payment falls through to `international_wire` | **done** — `bacs`/`faster_payments`/`chaps` rails + a GBP/GB branch in `pick_corridor` (Faster Payments, no SWIFT/FX/IBAN) |
| [Low] Org Settings has no first-time-admin prioritization | **done** — a "Getting started" wayfinding strip at the top of `/organization` |
| Portal lists have no date-range filter | **done** — `date_from`/`date_to` on both portal list endpoints + a From/To pair in `PortalListFilters` |
| Vendor can't see why an invoice is *stuck* | **done** — `waiting_on` bucket (`review`/`processing`/`erp`) + `waiting_on_days` on the portal invoice API, rendered under the status pill |
| _remainders_ | constrained re-extract on resubmit (scoped, deferred — its own slice) — entry below |

**Frontend gaps — built on the backend, unreachable in the product:**

- [ ] **[Low] The marketing pricing page (`Pricing.svelte`) is USD-only.**
      The figures are no longer hardcoded `$`: `lib/marketing/pricing.ts`
      formats every one through `formatMoney` with the generated
      `PLAN_CURRENCY`. But the catalogue carries a single currency
      (`plans.generated.ts` → `PLAN_CURRENCY = 'USD'`), so the page can
      only ever show USD. *Corrected 2026-10-07.*
      **Durable fix:** a product call on whether to localise pricing at all, then
      per-currency prices in `plan_catalog.py` (the page already renders
      whatever currency it is handed).
      **Trigger:** an international pricing decision.

**Supplier portal — the loop-closing steps are missing:**

**Volume surfaces:**

- [ ] **The invoice tax model has no rate category or reverse-charge flag, and
      UK domestic (same-country) VAT reverse charge is structurally
      impossible.** `Invoice`/`InvoiceLineItem` carry one flat
      `tax_amount`/`tax_rate`; `international_tax/vat.py` hardcodes domestic
      reverse charge to `False` and models GB as non-EU, so the UK CIS domestic
      reverse charge can never be expressed, and the `/api/international-tax`
      calculator is never wired to a real invoice.
      **Durable fix:** a tax-treatment design session — per-line rate category +
      a reverse-charge flag on the line, the calculator wired into the invoice
      lifecycle, and a real frontend for it. Explicitly scoped out of the
      parallel bug-fix rounds as architecture, not a fix.
      **Trigger:** a decision to support UK/EU VAT properly (a prerequisite for
      the UK-business go-to-market).

**Investigated, deliberately not changed (recorded so it isn't re-litigated):**

- `approve_payment_run` stays on `require_roles(ROLE_CFO)` rather than
  `require_permission(PERM_PAYMENT_RUN_APPROVE)`. Migrating it was tried and
  reverted during #330 — it let non-CFO admin/ap_manager bypass the
  CFO-approval-threshold control (a real regression caught by CI). The inline
  comment in `backend/app/api/payments.py` is the durable record.

### Persona-panel acknowledged gaps — ⚠️ PRODUCT REVIEW NEEDED (issue #328)

Two capabilities (of an original eight) the personas confirmed absent and classified as *product-fit
gaps* (the app never claimed them), not defects. **None is a bug — each is a
deliberate scope decision waiting to be made.** For each: **keep** it (→ add to
`docs/roadmap.md`, size it) or **drop** it (→ record as a documented non-goal in
the competitive analysis (kept in the private companion repo) / the relevant doc so it isn't re-filed every
persona round). The `[ ]` is checked when the keep/drop call is recorded, not
when the feature ships.

A suggested lean is given per gap — **`lean: keep`** / **`lean: drop`** /
**`lean: ?`** (genuine toss-up) — to make the review a yes/no rather than an
open discussion. Owner: a product/founder call; nothing here is Claude's to
decide.

- [ ] **No US sales/use-tax self-assessment** — no self-assessed use tax on
      out-of-state purchases, no nexus tracking, no resale/exemption
      certificates. `Invoice.tax_rate` only records what the vendor charged. US
      AP table stakes above a certain company size. **`lean: keep`** (real US
      mid-market requirement; large, own epic).
- [ ] **No saved views / per-list default view, and no keyboard shortcuts or
      command palette** anywhere in the app. **`lean: ?`** (power-user polish;
      high effort, diffuse payoff — defer unless a design partner asks).

### Surfaced by the round-29 batch (2026-09-10)

One entry remains of what round 29 could not close in the slice that found it.

- [ ] **(c) ⚠️ PRODUCT REVIEW NEEDED (issue #328) — does AP create early-pay
      offers by hand?** `POST /api/discounts/offers` has no frontend caller. Unlike
      `bulk-negotiate`, that may be *correct*: an offer normally arrives **from**
      the supplier — the portal's own accept/decline surface, or the
      `financing_adapters` marketplace — so a manual AP-side create may be a
      deliberate absence rather than an unwired feature. Re-filed on its own
      because §150 closed the schema half beside it and a closed entry is the wrong
      place to keep a live question.
      **Durable fix:** the product call, then either a `/discounts` create surface
      or the endpoint's removal.
      **Trigger:** the #328 product review.

### Surfaced by the round-30 batch (2026-09-11)

One of the eight entries this round opened remains — a finding that could not
honestly be folded into the slice that surfaced it.

- [ ] **(c) The adaptive APPLY paths and the Feedback tab have no mobile
      counterpart, by design — but "by design" is a decision with an expiry.**
      `POST /adaptive/routing-suggestion/apply` and
      `POST /adaptive/threshold-recommendation/apply` were deliberately left off
      the mobile screen (decisions §156): the first reassigns a live approval,
      the second raises the org-wide `auto_approve_below`, and the second's
      `expected_recommended_threshold` 409 needs a persistent surface naming
      both figures plus the recomputed recommendation. `GET /feedback` is out
      separately because it writes an `adaptive_feedback.viewed` access-audit
      row and therefore needs an explicit "only when asked" load rather than
      riding along with two eager tabs.
      **Durable fix:** if an operator asks for either on a phone, design the
      stale-guard state and the audited-read trigger FIRST — a phone-sized copy
      of the web control with the explanation cut off is worse than its absence.
      Routing-apply is the cheaper of the two (no optimistic guard); the
      threshold apply should stay web-only until its refusal has somewhere to
      live. **Trigger:** a request for either control on mobile.

### Surfaced by wiring the FeohLedger AWS account (2026-09-14)

- [ ] **(c) The GitHub deploy role can deploy the VM, but not the ECS pipeline.** The estate
      account bootstrap created `feohledger-deploy` in the FeohLedger account,
      trusted only from this repo's `production` environment, and attached no
      policy — on purpose. *Corrected 2026-10-07:* `infra/` now defines a
      single-VM workload (`compute.tf`'s EC2 instance + `database.tf`'s RDS,
      `docs/minimal-deployment.md`), while `aws-deploy.yml` still targets
      ECS/Fargate — so the first call is which deploy target the pipeline
      serves, and the policy is scoped to that. *Updated 2026-10-18:* the VM half
      is done — `infra/deploy.tf` grants the role SSM Run Command of one
      document on the app VM, and `vm-deploy.yml` deploys on a release
      (`docs/decisions.md` §275). *Updated 2026-10-19:* the SPA half is done
      too — `infra/frontend.tf` grants the S3 publish and CloudFront
      invalidation on the one bucket and distribution, and the frontend job left
      `aws-deploy.yml` (§278). What remains is the ECS half. As written, `aws-deploy.yml` needs ECR push, ECS
      register/update + `run-task`/`describe-tasks`, `iam:PassRole` on the task
      and execution roles and `lambda:UpdateFunctionCode`
      (`docs/production-deployment.md` § Credentials), and every
      one of those targets a resource `infra/` does not define yet. A policy
      written today would either be `*`-wide or name ARNs that do not exist, so
      nothing was written. **Durable fix:** an `aws_iam_role_policy` on the
      bootstrap role — looked up with `data "aws_iam_role"`, never managed from
      here — in the same change that adds the ECR repository, ECS service
      and worker Lambdas, scoped to exactly those
      ARNs. (The RDS master password is already handled — a write-only
      attribute fed at apply time, `infra/README.md` § Secrets; the
      `carlpett/sops` data source this entry used to name was dropped because
      it would put the value in state.)
      `AWS_DEPLOY_ENABLED` stays unset until both land. **Trigger:** the
      workload-stack build-out — step 1 of `docs/production-deployment.md`
      § Arming the AWS pipeline. **See also #449**, which is the same role from
      the other side: its *trust* policy named a subject GitHub no longer issues
      (this repo is on immutable subject claims). That half is fixed; what is
      left there is dispatching `AWS OIDC preflight` to prove the assume, which
      does not need this policy.

### Surfaced by the round-26 parallel batch (2026-09-17)

Five agents, each in its own worktree, closed eleven entries and issue #432's
engineering half. Every one of these was found by doing the work rather than by
reading the entry — and **three entries were materially wrong about their own
code**, twice in the direction that would have caused damage. That is now the
seventh round running where an entry's own account of its scope was the least
reliable part of it.

- [ ] **(c) `Invoice.gl_account` stores a code, so a renamed or retired account cannot be traced.**
      Round 26 confirmed the shape while auditing the picker: `Invoice.gl_account` and
      `InvoiceLineItem.gl_account` are `String(100)` **codes**, while `Expense`,
      `RequisitionLine` and `CatalogItem` hold real `ForeignKey("gl_accounts.id")`. Eight
      services read the invoice column as a code (`budget_service`, `matching_rules`,
      `tax_1099` glob patterns, `gl_recode`, workflow `RoutingField`, `report_builder`,
      `vendor_enrichment`, the extraction prompt catalog), plus `RecurringInvoiceTemplate`,
      `ContractLineItem` and the org default. `api/gl_accounts._code_in_effective_chart`
      states the consequence itself: *"an invoice records the code as a STRING, so which
      account it was coded to becomes unanswerable."* It is also why the new PATCH refuses
      to make `code` mutable, and why hard-deleting an account orphans posted lines
      **silently** — no constraint fires.
      **Durable fix:** a real FK alongside the string, backfilled by code within each
      entity's chart, with the string kept as the historical record. Large: a tenant
      migration, a backfill with an unresolvable-code policy, and eight read sites.
      **Do NOT** meanwhile "fix" the pickers by binding the uuid — round 26's entry
      prescribed exactly that and it would have written UUIDs into a column eight services
      parse as a code.
      *2026-10-19 (§284):* the ERP chart sync now meets renames — it matches by
      `erp_account_id` and keeps our code, reporting the drift (`code_drift`) — and
      repairs a pre-§284 QuickBooks row that merged two accounts by unlinking it, so
      its invoices are refused until they are recoded or a person confirms which
      account the row meant (`POST /api/gl-accounts/{id}/erp-link`). Both are the string column's
      limits showing; neither needed the FK yet.
      **Trigger:** the first request to rename or merge a GL account, or any work on
      cross-entity coding.

### Surfaced by the follow-up batch (2026-09-22)

Eight agents, each in its own worktree, closed ten entries — all eight the
[#321](https://github.com/jaredhoward-dev/feohledger/issues/321) /
[#443](https://github.com/jaredhoward-dev/feohledger/issues/443) batch had opened earlier the
same day, plus the two round 31 had left narrowed (PO currency, CI service images) — and
narrowed one more (§197–§204). These fourteen are what that work found and could not
honestly fold in: each is a product call, needs a tenant migration or an operator script,
or is a sibling of a fix that needs its own pass.

### Surfaced by the PR #670 money-path review (2026-10-26, decisions §323)

- [ ] **(c) A PO the ERP can never price has no documented way out.** A SYSPRO
      PO with a line discount, say, stays marked unverifiable for good, and
      `po_mismatch` has no fingerprint suppression, so the next refresh after
      a person resolves the hold (Send to ERP, approve-with-corrections)
      raises it again.
      **Durable fix:** decide the exit (a person-recorded "verified total" on
      the PO, audited, or a per-row suppression a person sets) and document it
      in `backend/docs/po-matching.md`.
      **Trigger:** the first customer report of a hold that keeps coming back,
      or the next change to the unverifiable-PO rules.
- [ ] **(c) ⚠️ CISO REVIEW — an ERP-side PO increase can still lift a hold at
      the invoice's next FeohLedger refresh.** The product owner ruled that the
      sync's own re-match is hold-only (decisions §323, amended, pending CISO
      review). Every other refresh kept its pre-§323 auto-close
      (`invoice_warnings._close_cleared_po_exceptions`). So after the ERP raises
      a total, the next refresh that passes org settings closes the
      `po_mismatch` with no named actor: an invoice save, approve-with-
      corrections (`services/review.py`), **Send to ERP / `/complete`**
      (`api/workflow.py`), re-running extraction, CSV import, a goods receipt or
      QMS sync on the PO, or the missing-PO agent's apply step. Its limits
      (past-approval, segregation, hand-recorded receipts) are about a
      different PO or FeohLedger-side evidence; a same-PO row on an approved
      invoice still closes, and none of them see who edited the PO in the ERP.
      Example: INV-9 is 1,200.00 against PO-9 at 1,000.00, held. PO-9 is raised
      to 1,200.00 in the ERP and synced; a clerk clicks Send to ERP; the hold
      closes and the next run pays 1,200.00.
      **Durable fix (if the review wants it):** one guard in
      `_close_cleared_po_exceptions`: skip a row whose `erp_report.kind` is
      `po_rematch_clears`, so only a person clears it. That covers the case the
      sync already saw; a row whose clearing total changed in the ERP between
      syncs would also need the PO to record when the sync last changed its
      total. Or accept the residual and record that in decisions §323.
      **Trigger:** the CISO / Security Analyst review §323 asks for.

### Surfaced by the report-builder currency pass (2026-10-05, decisions §228)

### Surfaced by the round-2 issues batch (2026-10-06, PR #514, decisions §237–§243)

### Surfaced by writing the help centre (2026-10-06, decisions §244)

Writing the in-app guides against the code turned these up. The guides
describe what the code does today; each item says what changes in help when it
lands. Pure doc drift was corrected in the same PR. The two diagnosed defects
(the assistant's forecast gate, expense Attach) are in
[known-issues.md](known-issues.md).

- [ ] **(c) Translate the help centre's guide prose.** Guide bodies, glossary
      long text and page-directory lines are English, rendered `lang="en"`
      under a translated notice. The chrome, term names, tooltips and diagram
      labels are already in all six locales (`frontend/docs/help-centre.md`
      § Translation). **Durable fix:** a per-locale overlay keyed by guide id
      that carries a hash of the English source it was translated from, so a
      guide edited after translation falls back to English rather than
      showing a stale translation, plus a test that fails on a stale hash.
      Reviewed by a fluent finance reader per locale, not machine output.
      **Trigger:** the first customer contract in a non-English market, or a
      locale's tenants passing a share of active users worth the review cost.
      **Durable fix:** a panel each in `/organization`, each with its own help
      guide step. **Trigger:** the first customer asking to change
      one, or SCIM onboarding for an enterprise tenant.
- [ ] **(c) A custom role can't be granted invoice entry.** Entry is a role
      list by design (decisions §248). **Durable fix:** if a customer needs a
      non-clerk preparer role, add a non-sensitive permission tier the
      role-grant guards exempt, and move entry onto it. **Trigger:** the first
      customer asking for a custom preparer role.
### Surfaced by the no-rail pilot (2026-10-06, issue #517, decisions §251)

### Surfaced by the QuickBooks production app assessment (2026-12-06, decisions §692)

- [ ] **(c) Intuit's "Connect to QuickBooks" button, if we list on the
      QuickBooks App Store.** Intuit's App Store technical review (requirements
      1.1 and 1.3) wants its own button graphics, unaltered, in place of our
      text Connect button; production keys for an unlisted app do not. The
      graphics come from Intuit under the Intuit Developer Terms, which this
      public repo's licence cannot pass on, so they are not committed.
      **Durable fix:** fetch the assets at build time from Intuit (or keep them
      in the private companion repo and copy them into the build), render them
      for QuickBooks only in `ErpConnectionPanel`, keep the accessible name
      "Connect to QuickBooks Online", and add the disconnected-state check of
      requirement 4.4 to `quickbooks-entry-pages.spec.ts`. **Trigger:** a
      decision to list FeohLedger on the QuickBooks App Store.

### Surfaced by scoping the QuickBooks Online adapter (2026-10-07)

- [ ] **(c) QuickBooks Online: bills whose tax is stated only on the header.**
      Phases 0–5 of `backend/docs/quickbooks-online-adapter.md` are built
      (decisions §269–§270, §284–§287, §295). What is left is the product call
      on several tax-exclusive lines with header-only tax, refused today as
      `tax_not_itemised` / `amount_mismatch` (open question 2 of that doc,
      alongside non-US `TxnTaxDetail`). **Durable fix:** decide whether to
      apportion header tax across lines or keep refusing, then build it in the
      shared `bill_lines` rules so every adapter follows. **Trigger:** the first
      pilot customer on QuickBooks whose bills carry header-only tax.

### Surfaced by moving the database onto RDS (2026-10-07, docs/minimal-deployment.md § Database)

- [ ] **(c) The DPA does not name RDS's own backups.** `/legal/sub-processors`
      § 2 and `docs/sub-processors.md` § 20 now carry the RDS row (2026-10-07,
      § 10 change-log row; no customers yet, so no notice was owed). What is
      left is the recovery wording, which undersells rather than misstates:
      `/legal/dpa` Annex II *Availability and restoration* and
      `docs/backup-disaster-recovery.md` § Targets describe nightly dumps and a
      24-hour RPO (still true, and still the published floor), and DPA § 13
      covers RDS's 7-day automated backups only through its conditional
      "volume-level snapshot … coarse fallback" sentence, without naming them
      or their retention. **Durable fix:** a deliberate call on the published
      RPO/RTO for the RDS path (counsel / the #428 review), then DPA Annex II
      and § 13 name RDS automated backups and their retention as a residue that
      ages out, and `remove-tenant.sh`'s confirmation follows if the wording
      moves. **Trigger:** the #428 counsel review, or before the first customer
      signs the DPA, whichever comes first.

### Surfaced by enforcing the plan feature gates (2026-10-07, decisions §258)

- [ ] **(c) The Scale plan sells an audit-log SIEM export that does not exist
      per tenant.** `plan_catalog.FEATURE_AUDIT_SIEM_EXPORT` is granted by
      `scale` and listed on the pricing page, but there is nothing to gate: the
      only audit shipping is the platform shipper
      (`services/audit_log_shipper.py`), configured by the OPERATOR through
      `FEOH_AUDIT_SHIPPING_PROVIDERS` and shipping every tenant's trail to the
      operator's WORM sinks. A tenant cannot point its own trail at its own SIEM.
      The SOX auditor export (`GET /api/audit/export`) is a different, ungated
      surface and stays that way. **Durable fix:** a per-tenant destination in
      `Organization.settings` (one audited writer, like `PUT
      /api/organization/sso`) — e.g. an HTTPS/HEC or syslog-over-TLS target with
      a write-only token, SSRF-guarded like webhook targets — shipped by a
      per-tenant leg of the shipper that reuses its poison-row isolation, with
      `require_entitlement(FEATURE_AUDIT_SIEM_EXPORT)` on the config writer and
      the leg skipped for an org whose plan lacks it. **Trigger:** the first
      Scale customer who asks for it, or before the pricing page next lists it
      — whichever is first; until then the listing should be qualified or
      dropped (owned by the pricing-page work, issue #426).

### Receiving, ERP depth and commerce sync (2026-10-07, roadmap Priority 14, decisions §260)

Three separate PRs, in this order. Inventory tracking and selling are out of
scope (§260) — do not fold them into any of these.

- [ ] **(c) No adapter pulls goods receipts, and the enterprise ERPs still
      ride Merge.dev.** The US + South Africa set is now direct (QuickBooks
      Online, Xero, Sage Accounting and its SA API, Sage Intacct, SYSPRO,
      NetSuite, Business Central, Blackbaud; decisions §269). **Durable fix:**
      add a receipt pull to the `erp_adapters` interface (Business Central and
      NetSuite first), then one direct adapter per PR for SAP S/4HANA, Oracle
      Fusion, Dynamics 365 F&O, Infor and Epicor, each with fake-erp routes and
      an e2e spec. **Trigger:** the first customer on one of those ERPs who
      won't use Merge.dev, or the first customer who receives goods in their
      ERP rather than in FeohLedger.
- [ ] **(c) The Cin7 Core push is read-then-set, its retry check pages the
      whole adjustment list, and it refuses batch / bin stock.** Cin7 Core v2
      has no delta write outside its purchase flow. The adapter reads on-hand
      and posts a completed stock adjustment to `on_hand + delta`, so a sale
      that Cin7 records between the read and the write is overwritten.
      `/stockadjustmentList` cannot search by reference, so every retry
      (`attempt > 1`) pages the list, and refuses past 25,000 adjustments. A
      batch- or serial-tracked product, or stock kept in bins, is refused
      because the receipt names neither (`backend/docs/commerce-integration.md`
      § Cin7 Core). **Durable fix:** move to a delta write and a reference
      search as soon as Cin7 Core's API offers either. Until then, carry the
      batch / bin on the PO line (an optional `commerce_batch` / bin per
      line), add it to the adjustment, and sum availability per batch.
      **Trigger:** a Cin7 tenant reporting a drifted on-hand count, the scan
      cap being hit, or the first Cin7 tenant that receives batch-tracked or
      binned stock.
- [ ] **(c) Cin7 Omni has no adapter.** The `cin7` provider targets Cin7 Core.
      Omni is the older, separate product, with its own API at `api.cin7.com`
      (basic auth, `Adjustments` with a `where` filter). **Durable fix:** a
      separate `cin7_omni` module, following § How to add a provider. Omni
      can filter adjustments by reference, so its retry check would not need
      the full-list scan. **Trigger:** the first customer still on Cin7 Omni.
- [ ] **(c) A WooCommerce stock push can overwrite a concurrent storefront
      sale.** The REST API has no relative stock change and no compare-and-set,
      so the adapter reads `stock_quantity`, adds the receipt's delta and writes
      the absolute result; a sale landing between the read and the write is
      lost from the shelf count (`backend/docs/commerce-integration.md`
      § WooCommerce, the decision note). **Durable fix:** a small companion
      WordPress plugin exposing a REST route that calls
      `wc_update_product_stock($product, $n, 'increase'|'decrease')` — an
      atomic SQL increment — with the `_feoh_inventory_syncs` idempotency check
      beside it; the adapter uses that route when the plugin answers and keeps
      today's read → write path otherwise. **Trigger:** the first WooCommerce
      merchant who reports a shelf count drifting after receipts, or one whose
      order volume makes a sale inside a two-request window routine.
- [ ] **(c) Lightspeed Retail R-Series cannot be connected.** The `lightspeed`
      adapter targets X-Series (the former Vend), Lightspeed's current global
      retail POS. R-Series (the former Lightspeed Retail / "Onsite" line, still
      sold mainly in North America) is a different API on a different host
      (`api.lightspeedapp.com/API/V3/Account/{accountID}`), with integer ids,
      its own inventory model and **OAuth-only** access — there is no personal
      token to paste. **Durable fix:** commerce OAuth now exists (decisions
      §596, `commerce-integration.md` § How to add a provider → OAuth): a
      separate `lightspeed_r` module registering a commerce `OAuthProviderSpec`, whose push writes a received
      purchase order (or an inventory count with a reason) rather than
      overwriting `ItemShop.qoh`, with its own fake-commerce module and contract
      test. **Trigger:** the first customer on R-Series.

### Surfaced by the US + South Africa ERP connections (2026-10-08, decisions §269–§272)

- [ ] **(c) Business Central approval workflows are not handled.** A post step
      that fails after the draft is created is now a retryable failure, and a
      retry finishes the draft. But a BC company with purchase-approval
      workflows leaves the invoice "In Review", which the adapter refuses
      (`existing_invoice_not_open`). **Durable fix:** decide whether we submit
      for approval and poll, or post only to companies without workflows, and
      document it. **Trigger:** the first BC customer with approval workflows.
- [ ] **(c) A bill paid in an ERP other than QuickBooks or Xero never reaches
      FeohLedger.** Status sync-back (§295) covers adapters with
      `supports_status_sync`: QuickBooks, Xero since §386, and NetSuite since
      §536 (a SuiteQL keyset poll; its REST shapes are not yet verified
      against an account, #654, and it has no webhook or on-request pass; so
      since §541 it applies only to a tenant that opted in with
      `settings.erp.netsuite_status_sync`, off by default — a sandbox pass
      under #654 is what makes switching it on safe).
      Sage Accounting (and its ZA edition), Sage Intacct, SYSPRO and
      Blackbaud remain; the sweep now selects an OAuth tenant by its
      connection and a credentials-based one by `settings.erp.type`, so each
      needs only its adapter. **Business Central** is read since §1027 (its bills are paid in BC only),
      behind a per-tenant opt-in; what is left for it is the two Business
      Central entries below. For every other
      ERP a push still closes at `done`, and `done` is terminal, so the ERP's
      later payment cannot be recorded. The webhook's `Paid` and "record
      payment made outside" both skip a `done` invoice. The adapter reads are
      honest about paid versus credited (§303). **Merge.dev** is part-way
      (§504): its webhook maps a bill into `apply_bill_report` (§399) and
      `changed_bills` / `bills_for_payment` read its change feed, but a Merge
      Payment has no memo or reference field and no `DELETE`, so a write-back
      can be neither found again, told from a person's payment, nor reversed.
      Merge stays without status sync until it can carry a marker (a Merge
      payment reference, or a `remote_fields` memo verified per integration on
      a linked account, #654); then the sweep's tenant selection
      (`settings.erp.oauth.provider`, which a Merge tenant lacks) and a
      `paid_amount` from `expand=applied_payments` are the remaining pieces.
      **Durable fix:** extend §295 per adapter as §386 did for Xero: implement
      `bill_report` (and `changed_bills`, or a keyset poll where the ERP has no
      change feed) plus `post_payment` / `void_payment`, so
      `supports_status_sync` can be true and the push lands at
      `posted_in_erp` under §296's dispatch-time read. `post_payment` posts the
      exact `Decimal` that reached the supplier and never more than is open;
      an early-payment discount is left open and flagged, as for QuickBooks and
      Xero. Where the ERP states a bill's cash exactly, the report carries it
      (`ErpBillReport.paid_amount`). A design that instead rests a pushed bill
      at the non-payable `sent_to_erp` was built and is kept on the
      `feat/erp-status-sync` branch. It contradicts §295's "either place may
      pay" decision and needs a product call before reuse. **Trigger:** the
      first tenant on one of those ERPs who pays bills in the ERP.
### Surfaced by evaluating Baidu's Unlimited OCR (2026-10-11)

- [ ] **(c) No self-hosted extraction path is benchmarked for scanned invoices.**
      The only local option for a scan with no text layer is a general vision
      model through the `ollama` adapter, and nothing measures how it compares
      with `claude_vision` / `aws_textract`. Baidu's Unlimited OCR (MIT, 3B
      params / ~0.5B active, arXiv 2606.23050, June 2026) is a candidate OCR
      stage: it returns text and layout, not fields, so it would run in front of
      the existing Ollama text-mode prompt rather than replace an adapter. It is
      **not** worth building an adapter on spec: digital PDFs already skip OCR
      (PyMuPDF text mode), invoices are 1–3 pages so its long-document strength
      mostly goes unused, a two-step read has no honest per-field confidence for
      the 0.95 auto-approve gate, it likely needs a GPU plus vLLM / Transformers
      rather than Ollama (a new local service under guard rail 7), and its
      provenance needs a CISO / Security Analyst call before it touches
      customer data. **Durable fix:** a bounded benchmark first — ~30 scanned
      or photographed invoices plus a few multi-page vendor statements
      (`statement_extraction.py`), comparing Unlimited OCR → Ollama text model
      against `ollama` vision, `claude_vision` and `aws_textract` on per-field
      accuracy and latency — and only if it clearly beats the current local
      path on scans, an OCR pre-stage for the `ollama` adapter with a
      confidence story, a Compose profile and `pnpm` script, and
      `docs/sub-processors.md` unchanged (self-hosted). **Trigger:** a customer
      or prospect asks for on-prem / no-third-party extraction of scanned
      invoices, or the next change to the `ollama` adapter's image mode.

### Surfaced by replacing signup's temporary password (2026-10-19, decisions §283)

### Surfaced by reviewing the QuickBooks live-test fixes (2026-10-19, decisions §284–§287)

- [ ] **(c) A chart or vendor walk too long for one request still never
      completes.** Since decisions §287 a one-shot listing past
      `SYNC_LISTING_MAX_ROWS` (10,000; QuickBooks 50,000) raises
      `ErpListingIncomplete`. Decisions §610 and §615 made both syncs walk
      `base.read_listing_pages` over `list_vendor_page` /
      `list_gl_account_page`. Pages before the last update only rows already
      linked by id, committed per page, and the absence rules run only on a
      whole walk. The adapters that page are QuickBooks Online (both listings),
      Xero (vendors; its chart is unpaged), NetSuite (both listings,
      SuiteQL by id, 1,000 a page, decisions §860), Business Central
      (both listings, by `@odata.nextLink` on the configured API origin,
      1,000 a page, decisions §865), Sage Intacct (both listings past 10,000
      rows, by record key, 1,000 a page, decisions §870) and Merge.dev (both
      listings, by Merge's `next` cursor, 100 a page, so 100,000 records,
      decisions §871), Sage Accounting (ZA) (both listings, by
      `ID gt <last ID>`, 100 a page), Blackbaud FE NXT (both listings, by
      offset, each page proven against SKY's `count`, 100 a page), SYSPRO
      (both listings, COMFND by key with `GT`, 1,000 a page; all three
      decisions §896) and Sage Accounting (the global v3.1 adapter; both
      listings, by `page`, each page proven against Sage's `$total`, 200 a
      page, decisions §902). QuickBooks' "(deleted)" look-up now ignores
      case and spacing (§860).
      What remains:
      (1) A walk resumes only by re-running it in a later request (pages
      already applied are harmless to re-apply), with no persisted cursor or
      seen-id set. A listing too long for one request (`SYNC_STREAM_MAX_PAGES`
      pages, or the request's own time) never completes.
      (2) That QuickBooks' `LIKE` ignores case is our reading (fake-erp models
      it), unconfirmed against a sandbox. If it is case-sensitive, an active
      vendor holding a freed name in another case on another page is still
      missed.
      (3) A Merge.dev walk past 100 pages (10,000 records) can pass the Launch
      plan's 100 requests a minute per linked account; the 429 fails the walk
      and the next run starts again from the first page. Merge documents no
      `Retry-After` for this API. Durable fix: the persisted run of (1),
      or pacing the walk to the plan's limit. Trigger: the first Merge
      tenant past 10,000 accounts or contacts. Confirm on the same account the
      row order and cursor lifetime, which Merge does not document (§871).
      (4) That Sage Accounting's `$total` counts the rows matching the
      request's filters is unconfirmed against Sage's reference or a live
      business (§902). If it is absent or counts something else, a chart or
      supplier list over 200 rows fails `fetch_failed` (never a silent gap).
      **Durable fix:** persist a run (cursor + seen ids + name/code counts)
      so a walk survives across requests; confirm (2) with one sandbox
      query, e.g. `select * from Vendor where DisplayName LIKE
      '<lower-cased name>'`; confirm (4) with one `GET
      /contacts?items_per_page=1` against a connected business.
      **Trigger:** a walk that times out; (2) at the next QuickBooks
      sandbox session; (4) at the next Sage sandbox session (#654), or the
      first Sage Accounting sync answering 502 `fetch_failed` on a list over
      200 rows.
- [ ] **(c) That Sage Intacct compares a record `key` as a number is
      unconfirmed.** Past `SYNC_LISTING_MAX_ROWS` (10,000) the chart and
      vendor syncs (decisions §870) page with `$gt` on `key`, a digit string,
      and Sage's reference does not say how it compares. If it compares as
      text, a listing over the bound fails `fetch_failed` (never a silent gap).
      Up to the bound the one-shot `start` walk is still served, which refuses
      a listing whose count falls but can still miss a live row when at least as
      many rows are created as deleted between two requests. **Durable fix:** on a sandbox
      company with keys of different lengths, run one query with `$gt` on `key`
      and `orderBy` `key`; if it is text, compare as text in `_keyset_page`;
      then drop the one-shot fallback, so every listing over one page is walked
      by key. **Trigger:** the
      first Intacct sandbox session.
- [ ] **(c) Sage Intacct's key-referenced bill line is unconfirmed against
      Intacct.** (Two vendors sharing one `erp_vendor_id` is closed by
      `uq_vendors_erp_link`, migration 0141, decisions §486; a CSV vendor code
      colliding with an ERP-written code is refused, decisions §491; Sage
      Intacct links by record key and SYSPRO has no surrogate key, decisions
      §492; Blackbaud FE NXT links by `account_id`, resolved to the current
      number at post time, decisions §494.) Intacct's
      `{"glAccount": {"key": …}}` bill line is checked against the fake ERP
      only. **Durable fix:** one sandbox Intacct push by key. **Trigger:** the
      first Intacct sandbox session.
- [ ] **(c) A NULL link a mock sync made after 0115 can still be posted to a
      real company.** §496 stamps every link a no-realm pull makes from now on
      `"mock"`, but links a mock sync made between migration 0115 and that
      change are NULL, indistinguishable from pre-0115 links, and were not
      backfilled. The push trusts a NULL link via `legacy_links_trusted`
      whenever the tenant is back on the company `legacy_link_realm`
      snapshotted, so such a tenant reconnecting its real ERP can post a
      fixture id (a GL account `"5000"`, a vendor `"57"`) to the real company
      until the next named sync re-judges the row. Left as is on purpose: it is
      an operator call. **Durable fix:** when an org's audit trail shows any
      no-realm sync after 0115, drop its `legacy_link_realm` snapshot, so its
      NULL links need a named sync's evidence before they post or pay; that
      withdraws trust without inventing per-row provenance (§141).
      **Trigger:** an operator decision, and in any case before any tenant
      that ran on `mock` after 0115 reconnects a real ERP.

### Surfaced by self-service workspace closure (2026-10-20, decisions §306)

- [ ] **(c) An abandoned workspace is kept forever unless someone closes it.**
      §306 lets an administrator close an unused workspace (which releases its
      addresses), and rejected an unattended sweep, because nothing in the code
      records a trial as ended: signup binds the free plan as `active` with no
      `trial_end`, and "idle" is not a customer's instruction. So a workspace
      its owner simply walks away from — personal data of its users, uploaded
      documents, a tenant database — is retained indefinitely, which a
      storage-limitation review (GDPR Art. 5(1)(e)) will ask about. **Durable
      fix:** an explicit end state, not a guess — a trial (or free-plan
      inactivity) term the Terms state, recorded on the subscription; notice
      emails to the workspace's administrators before it lapses; and only then
      a sweep that runs the same fail-closed guards as
      `services/workspace_closure` and deletes through `tenant_deletion`,
      leaving the same control-plane record. **Trigger:** billing goes live
      with a trial period, the Terms gain a free-plan inactivity clause, or
      the first storage-limitation question from a customer or auditor.
### Surfaced by self-service partner access (2026-12-05, issue #805, decisions §679)

- [ ] **(c) A partner firm is not billed for the client workspaces it runs.**
      §679 made partner access self-service so accounting and bookkeeping
      firms can create and adopt client workspaces themselves, and kept every
      child on its own plan (Free unless the client upgrades). Nothing charges
      the firm for the workspaces it administers, so the only bound on cost is
      the per-partner cap on created children
      (`organizations.partner_child_limit`, default
      `FEOH_PARTNER_CHILD_LIMIT_DEFAULT` 5, raised per firm by the
      operator). **Durable fix:** a partner plan
      or per-client-workspace price in `services/billing/plan_catalog.py`,
      billed to the partner org's own subscription for each linked child
      (attached or provisioned), with the child's own plan entitlements
      resolved from the partner's arrangement; the cap then becomes a plan
      limit rather than an operator override. **Trigger:** three paying firms
      using Partner Admin, or a firm asking to raise its cap past the default.

### Surfaced by the 2026-10-31 follow-ups batch, round 4 (decisions §345–§348)

- [ ] **(c) `test_rename_databases_script.py` can hang with several local
      pytest slots running.** Seen once with four concurrent groups (passed when
      run alone). The suspected cause, the script reaching another slot's
      databases, is ruled out by reading (decisions §602): every name in the
      test is per-run unique, and the script now renames only the tenants its
      own control DB records, pinned by a database-free test. What the test
      still shares with every other process is cluster-wide by Postgres design:
      `CREATE DATABASE` copies `template1`, and `DROP DATABASE` waits for every
      backend on the server to absorb a barrier and forces a checkpoint. Which
      of those it waited on was never captured. **Durable fix:** when it next
      hangs, run `SELECT pid, datname, state, wait_event_type, wait_event,
      left(query, 80) FROM pg_stat_activity WHERE wait_event IS NOT NULL` and
      `SELECT * FROM pg_locks WHERE NOT granted` before killing anything, and
      fix the holder that query names. **Trigger:** the next time it hangs.

### Surfaced by the Python 3.15 Dependabot bumps (2026-11-06)

- [ ] **Move the backend image to Python 3.15 once onnxruntime ships a cp315
      wheel.** Dependabot's `python:3.14-slim` → `3.15-slim` bump for
      `backend/Dockerfile` (PR #683, closed 2026-11-06) cannot build:
      `onnxruntime` (pulled in by `pymupdf`, pinned 1.31.1 in
      `backend/requirements.lock`) publishes wheels only up to cp314, and the
      `--require-hashes` install has no sdist to fall back on, so the Trivy
      and day-one jobs fail at `uv pip install`. fake-erp (#684) and
      fake-commerce (#687) are already on 3.15; their dependency sets had
      cp315 wheels.
      **Why deferred:** it waits on an upstream release we do not control.
      **Durable fix:** when an onnxruntime release lists cp315 on PyPI,
      move the backend as one change: bump the `FROM` digest in
      `backend/Dockerfile`, every `python-version: '3.14'` in
      `.github/workflows/ci.yml` (so CI tests the interpreter the image
      runs), and recompile `backend/requirements{,-dev}.lock` with
      `--python-version 3.15`. Or comment `@dependabot reopen` on #683 for
      the Dockerfile half.
      **Trigger:** `curl -s https://pypi.org/pypi/onnxruntime/json` lists a
      `cp315` wheel for the latest release.

### Surfaced by ordering the per-tenant ERP webhooks' unseal (2026-11-15, decisions §408)

- [ ] **(c) A per-tenant ERP webhook delivery that arrives while the tenant's
      credentials cannot be opened is acknowledged and lost.** The generic
      `/api/erp/webhook/{erp_type}` and `/api/erp/webhook/merge_dev/{slug}`
      routes answer a `CredentialCryptoError` with the same silent 204 as a
      bad signature (logged as an error), because the key that failed to open
      is the key the signature needed and a 503 before verifying is a slug
      oracle. A KMS outage beyond the five-minute DEK cache, or a corrupted
      `provider_credentials` row, therefore drops genuine status events: for
      the generic route a transition never applied (it has no polling
      backstop), for Merge a void / deletion never flagged. The limiter on
      unseals for unverified deliveries has landed (decisions §525) as a
      per-source budget of distinct tenants in Redis, which cuts off one
      address cycling tenants past the DEK cache; a per-tenant budget was
      rejected (it would let anyone who knows a slug drop the tenant's genuine
      deliveries, for no KMS saving). A distributed caller with many addresses
      cycling tenants is still bounded only by KMS's own quota. A spent
      budget no longer gates an unseal the DEK cache would serve (no KMS
      cost, decisions §527), so a provider that sends every tenant's events
      from a few shared addresses and fails to verify at ten tenants in a
      window (stale secrets after a rotation, say) loses only the genuine
      deliveries of tenants whose data key is cold in that process (not
      opened there in the last five minutes) until the window rolls. For the
      generic route, the `erp-status-poll` sweep has landed (decisions §528,
      `backend/docs/erp-integration.md` § Polling job): with
      `FEOH_ERP_STATUS_POLL_SWEEP_ENABLED` on, it reads each bill at
      `sent_to_erp` / `posted_in_erp` / `payment_scheduled` from the tenant's
      ERP and applies a changed status through the webhook's own transition,
      so a dropped delivery is recovered on the next tick (a void reported for
      a `done` invoice still arrives only by webhook). For Merge, the
      `merge-readback` sweep has landed (decisions §540, `backend/docs/
      erp-integration.md` § Merge.dev: idempotency, refusals, region and
      webhook): with `FEOH_MERGE_READBACK_SWEEP_ENABLED` on, it lists each Merge
      tenant's bills changed since a cursor (`settings.erp_merge_readback`),
      reads back the ones we pushed and applies each through the webhook's own
      `apply_bill_report`, so a missed `VOID` or `remote_was_deleted` bill is
      flagged on the next tick. The sweep takes a deletion from the listing's
      `remote_was_deleted` when the single read answers 404, and reads a feed
      too long to list whole in narrowing `modified_before` windows (decisions
      §567); neither is yet run against a real Merge sandbox. **What
      remains:** a distributed caller cycling tenants is still bounded only by
      KMS's quota (§525). **Durable fix:** revisit the per-source unseal
      budget (§525) against the KMS quota when it bites. **Trigger:** a KMS
      throttling alarm on the credential key; for §567, the first Merge
      sandbox run of the sweep against a bill deleted in the ERP.

### Surfaced by round 44 (2026-11-25, round PR #771, decisions §527–§535)

### Surfaced by round 45 (2026-11-25, round PR #771, decisions §536–§543)

### Surfaced by round 46 (2026-11-25, round PR #771, decisions §544–§549)

### Surfaced by round 47 (2026-11-25, round PR #771, decisions §553–§562)

- [ ] **(c) Counsel / CISO: can hCaptcha on `/signup` and `/find-workspace`
      rely on the strictly-necessary exemption everywhere we serve?** Since
      §553 hCaptcha's script runs on both forms on every deployment, whatever
      the consent banner says, and it reads browser and device signals
      (decisions §559; the Cookie Notice now says so). The Cookie Notice and
      Privacy §5 treat it as strictly necessary to the form, on legitimate
      interests. Some regulators read device-signal fingerprinting by a third
      party as needing consent even for security. **Durable fix (if the answer
      is no):** a consent step on those two forms before the widget loads, or
      a non-captcha path (e.g. a per-address email challenge) for anyone who
      declines — not more wording. **Trigger:** counsel's review of the
      published legal pages, a regulator or customer question, or the first
      EU/UK tenant onboarding through self-service signup.

### Surfaced by rounds 48–49 (2026-11-25, round PR #772, decisions §563–§583)

- [ ] **(c) Xero adoption still keys on a supplier + number, not on a mark of
      ours.** §572 refuses adoption on a key another invoice shares, and §587
      added the in-app exit: a `payment.void` holder who may retry the push
      confirms the found bill as this invoice's (`POST
      /api/invoices/{id}/confirm-erp-bill`), and the push adopts that bill
      only. What remains is that a person has to decide it, and that an
      unshared key still adopts a bill keyed by hand in Xero (§566).
      **Durable fix:** carry a FeohLedger marker Xero preserves on ACCPAY
      bills so adoption keys on something unique. Xero's OpenAPI
      (`XeroAPI/Xero-OpenAPI` `xero_accounting.yaml`, read 2026-11-25) marks
      `Reference` "ACCREC only" and describes `Url` only as a source-document
      link, with no statement that it is kept on bills or filterable.
      **Trigger:** the live Xero contract test (`pnpm test:erp:xero-live`)
      showing a marker field survives a round trip on an ACCPAY bill.

### Surfaced by round 12 (2026-11-15, round PR #716, decisions §410–§421)

### Surfaced by round 13 (2026-11-15, round PR #717, decisions §425–§434)

### Surfaced by round 14 (2026-11-17, round PR #731, decisions §435–§444)

### Surfaced by round 15 (2026-11-18, round PR #731, decisions §445–§453)

### Surfaced by registering the Xero developer app (2026-10-20; tracked 2026-11-21)

Accepting the Xero Developer Platform Terms (updated 2025-12-04) puts two duties
on the platform. The breach-notice one is now in the runbook (§ 3a), with
the other platforms' rows that remain to be checked below; the acceptance
record is still unmet. These entries were written
when the app was registered and sat on an unpushed local branch until the
2026-11-21 branch clean-up; re-checked against `main` that day (no Xero notice in
the runbook, no acceptance record on signup).

- [ ] **(c) The breach runbook's connected-platform table has open
      channels and one unread agreement.** § 3a of
      [founder-runbooks/breach-notification.md](founder-runbooks/breach-notification.md)
      now has a row per connected platform, filled from the platform's own
      terms on 2026-11-22 and 2026-11-24. Three gaps remain:
      Intuit § 9.3 names no reporting channel; Merge.dev's MSA § 3.2 ("promptly
      notify") names none either, and its formal notices go by courier or
      certified mail; and Sage Intacct's developer terms are not publicly
      reachable (the Web Services licence comes through Sage's partner
      programme, and the Sage Developer Services Licence Agreement PDF
      answered 403, so whether it covers Intacct is unconfirmed — the row
      falls back to the Sage row as a precaution). **Durable fix:** ask Intuit
      developer support and Merge which channel each accepts for those
      reports, and get the Intacct developer agreement from Sage, then record
      each in its row (duty, clock, channel, source, date). **Trigger:** before
      the first tenant connects a live company on that platform through our
      app (the Intuit channel first: its 24-hour clock already applies), and
      every six months for the rows already filled in.

- [ ] **(c) Counsel: are supplier-portal users bound by any terms of use, and is a Privacy Policy acknowledgement the right record?**
      The published Terms bind only the customer organisation ("a Supplier User
      is not our customer", `/legal/terms` §2; the customer answers for them,
      §3.4), and §1 makes an individual who accepts with no organisation named
      the Customer — so the portal does not present the Terms, and a supplier
      only acknowledges the Privacy Policy, whose section 3 is written for them
      (decisions §499). Two questions are left to counsel, not decided in code:
      whether the portal needs its own short terms of use binding Supplier
      Users directly (the acceptable-use and fraud clauses of Terms §6,
      credential sharing), and whether the acknowledgement wording ("I have read the
      Privacy Policy") and the kept-through-erasure posture fit a processor
      that is not the supplier's controller (Privacy Policy §2). **Durable fix:**
      if counsel wants portal terms, publish them under `/legal/`, add a
      `portal_terms` version to `CURRENT_LEGAL_VERSIONS`, and add it to
      `portal_legal_acceptance.PORTAL_LEGAL_DOCUMENTS` (the table already keys
      on `document`); record counsel's answer in decisions. **Trigger:** the
      counsel review of the legal set, or the first customer onboarding
      suppliers to the portal in production, whichever comes first.
- [ ] **(c) No retention horizon is set for `legal_acceptances`.** The rows are
      kept through a DSAR erasure and a workspace deletion as the evidence a
      contract was formed (decisions §495, GDPR Art. 17(3)(e)), but nothing
      ever removes them, so "kept for the establishment or defence of legal
      claims" currently means forever. The security review suggests the
      contract limitation period after the customer relationship ends.
      **Durable fix:** the CISO / Security Analyst set the horizon (and what
      starts its clock: workspace deletion, or the user's erasure); then a
      sweep deletes rows past it, the retention schedule in
      `backend/docs/privacy.md` and `docs/ropa.md` names it, and a test pins
      it. **Trigger:** that decision; before the first workspace deletion in
      production at the latest.

### Surfaced by the secrets-delivery review (2026-11-25, round 51, decisions §591)

- [ ] **(c) A VM without `deploy/secrets-bucket` still deploys on the secrets file it already has.**
      ([#735](https://github.com/jaredhoward-dev/feohledger/issues/735))
      `deploy/lib.sh` `feoh_fetch_secrets` returns success with a log line
      (`delivery is not set up on this VM`) when the bucket file is absent, so
      merging delivery never stopped a release on infrastructure nobody had
      applied. Once the owner steps are done it is only a way to skip the fetch
      — and with it the replay guard — by deleting one gitignored file on the
      VM. **Durable fix:** remove the absent-file branch so a missing
      `deploy/secrets-bucket` aborts like an empty one, flip
      `test_a_vm_without_delivery_set_up_keeps_its_own_copy_and_says_so` and
      `test_without_delivery_decrypt_env_reads_the_file_already_here`
      (`backend/tests/test_deploy_release.py`) to expect the refusal, and drop
      the "until that file exists" paragraph from `deploy/README.md`
      § Secrets delivery. **Trigger:** the first release log showing
      `==> secrets: S3 version` (owner step 7 there).

### Surfaced by the segmented view switcher (2026-11-28, issue #776, decisions §593)

- [ ] **(c) `/adaptive`'s six views need a mockup before they move beside the
      title.** Every other `ui/Tabs` page now renders its segmented control in
      `PageHeader`'s `views` snippet; `/adaptive`'s six long labels
      ("Auto-approve threshold", "Approval patterns", "Smart routing", …) do not
      fit beside a title, so it still renders the control in its body under the
      lede (allow-listed with that reason in `src/lib/a11y/tabBar.test.ts`
      `BODY_PLACEMENT`). The issue's rule is that such a page gets a mockup
      before a different treatment. **Durable fix:** draw two or three
      phone-and-desktop directions (shorter labels, fewer views, a different
      control), pick one, then move it and drop the allow-list row.
      **Trigger:** the next UI round that touches `/adaptive`.

### Surfaced by the round-55 audits (2026-12-01, decisions §618–§624)

- [ ] **(c) Three-decimal currencies are not yet exact everywhere.** Migration
      0183 stores and reconciles them to the fils (decisions §823). Since then,
      money request bodies take their currency's places (§824, §836), computed
      rollups round on the currency's grid (§825), the statement columns
      and the reconcilers' bands moved to the fils with 0184 (§826), the
      discount tile, the cash-flow plan, the assistant tools and csv_import's
      range check followed (§837), and the web and mobile money inputs take
      their step and decimal places from the amount's currency (§838).
      The reporting rollups round on the reporting currency's grid, and the
      cash-flow plan save body and the international-tax calculators take
      their currency's minor units (§840). The flush hook rounds every money
      row on its currency's grid, looking a parent's code up when the session
      does not hold it, and puts card rebates and payment-run totals on their
      card's and their payments' currency (§846). The payment and discount-credit write-backs refuse a finer
      amount than their ERP stores, as the bill push does (§848), and Business
      Central holds a bill to the company's own rounding precision (§851), and
      every web money field is `<MoneyInput currency=…>` (§850).
      **What is left:**
      - An expense policy with no `threshold_currency` is held to two places
        by design, so a fils threshold names its code (§836).
      - ERP precision: every bill push and every payment and discount-credit
        write-back states the places its ERP stores and refuses a finer
        amount `line_amount_precision` before any create (§844, §848; only
        Business Central and the mock take a fils bill, the rest fail closed
        at 2). Business Central reads the company's Amount Rounding Precision
        for a fils bill's currency when BC lists it (§851), and before posting
        a draft of its own (made by this push, or an earlier attempt's it
        recognises) compares each line's booked amount with what it sent, so
        roundings that cancel in the total are refused (§854). Left: a draft
        the lookup finds and cannot prove ours is checked on its total only,
        since its lines may be a person's (§391).
      - An outbound e-invoice (UBL, CII, the national formats, the portal
        download, the PEPPOL send) whose amounts carry fils is refused, not
        exported. EN 16931 allows two decimals on every document,
        VAT-breakdown and line net amount (BR-DEC-*), whatever the currency,
        so a three-decimal amount has no conformant form, and rounding it would
        misstate the money. Such an invoice is settled outside the e-invoice
        channel until a standard or CIUS admits three decimals.
      **Durable fix:** widen an adapter that fails closed at 2 only when its
      vendor's reference (or a sandbox recording) shows a third place kept, cited beside the attribute; if Sage (ZA) is shown to store
      three places, split its VAT on the company currency's grid.
      **Trigger:** the first tenant or vendor invoicing in a three-decimal
      currency, or a Gulf-state payment rail.
- [ ] **(c) A platform-program card tenant cannot have its own URL.** Under
      `program_type: platform` every tenant's cards live in the operator's one
      Lithic / Nium account, which delivers to the URLs registered on that
      account, not per tenant; the per-tenant URL fits BYOK tenants (and a
      platform account with one subscription per tenant only if the provider
      filters by card program). **Durable fix:** decide whether platform-mode
      deliveries carry a per-tenant program / account reference we can route
      on (Lithic `card_program_token`, Nium `customerHashId`), and map that to
      the tenant on the control plane instead of scanning. **Trigger:** the
      first platform-program card tenant going live.
### Surfaced by round 60 (2026-12-03, round PR #794, decisions §647–§652)

- [ ] **(c) An expense report can mix entities in the consolidated view.**
      §651 scopes a report-composition id to the *selected* entity, and since
      §652 a line created with `report_id` takes the report's entity; but with
      no entity selected an existing line from subsidiary B can still be
      attached, or PATCH-moved, onto A's report. `submit_report` handles a
      mixed report on purpose (one policy pass per entity), so this may be
      intended. **Durable fix (if a report is single-entity):** a same-entity
      check on the two paths that remain (attach and a PATCH move), with the
      refusal localised.
      **Trigger:** the product call on whether a report is single-entity, or
      the first customer whose reimbursement run splits by entity.

### Surfaced by round 61 (2026-12-04, round PR #794, decisions §653–§657)

- [ ] **(c) The international-tax period report has no writer and no entity
      scope.** Nothing in `app/` writes an `IntlTaxRecord`; only
      `/international-tax/report` reads `intl_tax_records`, and the table has
      no `entity_id`, so once rows exist the report will mix subsidiaries.
      **Durable fix:** a writer on invoice posting (or on the calculator's
      persisted result) and a tenant migration adding `entity_id`, with
      entity-scoped reads, before the report is offered. **Trigger:** the
      first tenant using international tax reporting, or the next change to
      `/international-tax`.
- [ ] **(c) A pending 1099 filing cannot be checked with the `tax1099`
      partner.** `POST /api/tax/1099/filings/{id}/check-status` and `/tax`'s
      *Check status* settle a pending batch for an adapter that can read a
      status (decisions §914). `tax1099` cannot: its API reference
      (developer.tax1099.com) needs a developer sign-in, so the adapter
      refuses (409 `tax_1099_status_unsupported`) and its batches stay
      `pending`. Its submission endpoint and reply mapping are unconfirmed for
      the same reason. **Durable fix:** with a developer account, confirm the
      submit and status endpoints and reply shapes against the sandbox,
      implement `read_status`, and decide from real answer times whether a
      sweep (off by default) or the partner's webhook is needed. Store a non-secret id of the
      account each batch was sent from first: the check compares the provider's
      name only, so after a change of account the new one would be asked about
      a batch it never held. **Trigger:**
      before the first live filing partner. The account is an owner step (#446
      § 5), opened from the owner identity.
- [ ] **(c) A change to a filed 1099 year is shown on `/tax` but cannot be
      filed.** A first recorded dollar figure (decisions §901), or a payment
      recorded afterwards with a date inside the filed year, can take a vendor
      over a threshold or change a filed form. Each form is stored as it was
      sent (type, total, boxes; decisions §984) and `/tax` shows it filed and
      now (§905). What remains: there are no corrected returns, so the
      difference cannot be filed; a correction of a recorded figure is still
      refused once a filing exists; a vendor owed a form can only be filed
      under a new idempotency key, which re-sends every vendor on that form;
      a form left unresolved by a rejection that names nobody has no way to
      record what the partner then says (`check-status` reads only a `pending`
      batch); and a merged vendor's filed form stays under the retired vendor's id, so
      the surviving vendor can be marked as owed a form for money already
      filed. **Durable fix:** build corrected and late-original returns per
      vendor from `tax_1099_filed_forms`, following a merge to the surviving
      vendor, and route the refused figure correction there. A filing made
      before migration 0210 has no stored forms: its original amounts must
      come from the filing partner's record, not from `result`. **Trigger:**
      the first filing season with a back-dated payment or a late figure;
      before corrected returns are sold.
- [ ] **(c) One person can record a US-dollar figure and confirm it past the
      plausibility check.** A figure more than 10% from the FX provider's rate
      for its date is refused until the same person sends
      `acknowledge_implausible: true` (decisions §908), and the payer may
      record it (§901). The payment names who stated it and the audit row says
      it was confirmed over the check, but nobody else has to agree. With no FX
      provider configured (the `mock` default) or no rate for the date, no
      comparison is made at all; the audit row says so. **Owner's call:**
      (1) confirm or change the 10% band (`payment_usd_figure.PLAUSIBLE_SHARE`);
      (2) whether a second person approves a figure, every one or only one
      confirmed over the check. **Durable fix (if wanted):** a pending figure
      the 1099 does not count until someone other than
      `usd_reported_by_user_id` approves it, with a way through for a
      one-person workspace. **Trigger:** the first non-USD-home tenant filing,
      or a SOC 2 review of who may change what a 1099 reports.
- [ ] **(c) One person can raise a contract's cap and then draw past the old
      one.** An `ap_manager` may PATCH `not_to_exceed` off or raise
      `spend_limit` on an active contract and then create a PO against it; both
      steps are audited but not split between people. **Durable fix (if the
      operator wants it):** cap changes on an active contract go through a
      second approver, or the person who raised a cap is refused as the drawer
      against the raise. **Trigger:** the operator's call, or a SOC 2 review of
      contract controls.

### Surfaced by round 62 (2026-12-04, round PR #798, decisions §658–§662)

- [ ] **(c) The sanctions provider is still set only through the API.**
      Enrichment, FX, PEPPOL and punch-out are chosen on Organization →
      Provider keys (decisions §936); `settings.compliance.sanctions.provider`
      is still a `PATCH /api/organization` key, shown there and not set. Left
      out on purpose: the three live adapters have never run against a live
      account (they refuse a reply they cannot read). **Durable fix:** check
      one adapter against a live account, then add `sanctions` to
      `EDITABLE_KEYS` (its block is nested, `BLOCK_LOCATIONS`) and give its
      entry in `adapterKeys.ts` a `config`. **Trigger:** the first tenant
      with a sanctions-provider account.

### Surfaced by round 63 (2026-12-04, round PR #798, decisions §664–§667, §678)

- [ ] **(c) The `specific` strategy's documented round-robin was never
      built.** `workflow-design.md` describes it; §667 notifies every named
      approver instead. **Durable fix:** build the round-robin, or drop it from
      the design doc. **Trigger:** an operator call on which is wanted.

### Surfaced by rounds 64–65 (2026-12-04, round PR #798, decisions §668–§677)

- [ ] **(c) Approving or rejecting from Slack / Teams needs a verified chat
      identity.** §668 made chat messages read-only alerts because no verified
      chat-user-to-user mapping exists. **Durable fix:** a signed-in "Link my
      Slack" flow (per-user Slack id, unlinked on deactivation and erasure)
      and a Bot Framework app with JWT validation for Teams; only then can
      chat buttons decide. **Trigger:** a customer asking for chat approvals.
- [ ] **(c) The default rail prefers ACH over a card the vendor accepts.**
      `payee_rails` picks ACH, wire, virtual card, check in that order (§675).
      **Durable fix:** a product call on preferring the card (rebates), and a
      vendor `preferred_rail` field if the data model should hold one.
      **Trigger:** that decision.
- [ ] **(c) The refusals of the shared tenant and entity dependencies are not
      in the OpenAPI schema.** `get_tenant_slug` (400, about 500 operations),
      `get_tenant` (404, about 250), `get_entity_id` (400, about 330) and
      `get_write_entity_id` (409, 20) refuse before the handler runs, and the
      guard reads only dependencies the route's own module defines (decisions
      §1007). **Durable fix:** add them once, in
      `openapi_refusals.annotate_refusals`, for each operation whose
      dependencies include the function, merging with a status the route
      already declares; then have `route_statuses` read every dependency.
      **Trigger:** the schema-fuzzing scan's first run, or a client generated
      from the internal schema.
- [ ] **(c) The live-app scan needs 402 accepted or a fully entitled tenant.**
      Plan-gated routes answer 402 before validating the body (§676), so the
      scan reads them as accepting bad input. **Durable fix:** add 402 to the
      scan's expected statuses or seed the scan tenant on a plan with every
      feature. **Trigger:** adopting the scan standard (blocked on the
      templates repo's live-app scan PR).
### Surfaced by the #797 re-check (2026-12-06, PR #824)

### Surfaced by round 66 (2026-12-05, round PR #811, decisions §683–§691)

- [ ] **(c) A workspace admin's edit of a member's name and address
      follows a rule that depends on the member's other workspaces.** §703
      and §762: the name is editable unless another workspace has the person
      in force, the address and the admin password reset only on an account
      with no other membership. **Durable fix,** one of: a display name on
      the membership, so a workspace edits its own and never the account's;
      or no account-level edit (name, address) by any workspace admin once
      the member has signed in, so one rule holds for every member.
      **Trigger:** before accounts shared between two customers' workspaces
      are in production use.

## (a) Blocked on external credentials, accounts, or hardware

### Surfaced by the work of 2026-12-26/27 (PR #916, decisions §999–§1029)

- [ ] **Business Central status sync has never run against a real company.**
      `bill_report` / `changed_bills` (decisions §1027) follow Microsoft's
      reference and BC's AL source, tested against `tools/fake-erp` only.
      **Do:** in a sandbox (#654), with the Power BI Reports app and its
      permission set on the Entra application, push a bill and read it back
      open, part-paid, paid by one and by two payments, closed by a credit memo,
      paid with a discount, unapplied, applied from the invoice, in a foreign
      currency, and cancelled. Record the enum spellings, how far the ledger
      lags the invoice, and what a 403 looks like. **Trigger:** a sandbox, or
      the first Business Central tenant asking to turn the opt-in on.
- [ ] **FeohLedger cannot pay a Business Central bill.** No documented API posts
      a vendor payment, so the dispatch check refuses these bills
      (`erp_bill_pay_in_erp`, decisions §1027); they are still offered when a
      run is built. **Durable fix:** prove in a sandbox (#654) whether
      `journals({paymentJournalId})/Microsoft.NAV.post` posts a vendor payment
      batch, and how one is reversed. If it does, implement `post_payment` /
      `void_payment` and drop `accepts_payment_writeback = False`. If not, a
      per-tenant BC extension with a bound post action. Until then, refuse the
      bill when the run is built, so nobody approves a run that cannot pay it.
      **Trigger:** the first Business Central tenant who opts in.

Categories (a) and (b) are operator work, not engineering work. Both are
mirrored — alongside the founder critical path — as GitHub issue
[#446](https://github.com/jaredhoward-dev/feohledger/issues/446), the running
checklist for everything only the operator can do; the in-repo half of that pair
is the founder status checklist, kept in the private companion repo. Keep all three
reconciled when an item closes.

- [ ] **Confirm each card processor's endpoint-disable policy against a
      repeating 503.** A verified card event that can never apply answers
      503 until the processor's retry schedule ends (§800). Unverified for
      Lithic and Nium whether repeated failures disable the shared endpoint.
      **Durable fix if so:** a per-delivery attempt count that, past a bound,
      opens a payment-blocking reconciliation flag and answers 204.
      **Trigger:** wiring a live card credential.
- [ ] **The nightly live Claude contract check has no key yet, and no QuickBooks half.**
      `.github/workflows/live-contracts.yml` reads a synthetic invoice through
      the real Claude API every night (decisions §776) and fails closed until
      the repository secret `LIVE_CONTRACTS_ANTHROPIC_API_KEY` exists; the
      QuickBooks contract check (`pnpm test:erp:qbo-live`) still runs only on a
      laptop, since it needs a tenant connected to a sandbox company whose
      Intuit refresh token rotates on every use.
      **Why blocked:** the secret is a separate key in the platform's Anthropic
      workspace, which only the operator can issue; the QuickBooks half needs a
      sandbox company and a writable token store in CI.
      **Durable fix:** the operator creates the secret and runs the workflow
      once by hand (#446); the next round decides between a service job with
      Postgres, a seeded tenant and a token store, or a recorded-replay check
      (`backend/docs/ai-extraction.md` § Nightly live contract check).
      **Trigger:** the secret, for the Claude half; a sandbox company the
      operator has connected, for the QuickBooks half.
- [ ] **Appoint EU and UK Art 27 representatives.** ([#428](https://github.com/jaredhoward-dev/feohledger/issues/428)) A controller established
      outside the EU/UK that offers services to people there must appoint a
      representative in each, named and addressable in the privacy notice. The
      product targets both (PEPPOL e-invoicing, EU VAT, UK VAT/HMRC features,
      and six shipped locales), so this is not hypothetical. `operator.ts`
      models both as pending and the Privacy Policy renders all branches, so
      filling them is a one-line edit per representative.
      **Why blocked:** it needs a paid engagement with a representative firm in
      each jurisdiction. No longer waits on incorporation — the operator
      contracts as a sole proprietor ([decisions.md](decisions.md) §252).
      **Durable fix:** engage both, then set `euRepresentative` and
      `ukRepresentative`.
      **Trigger:** before marketing to, or onboarding, an EU or UK customer.
      Ref: [decisions.md](decisions.md) §175.

- [ ] **Execute the transfer safeguards the Privacy Policy and the DPA name.**
      `/legal/privacy` §9 now names the SCCs (Decision 2021/914), the UK
      Addendum and the Swiss amendments, **and** tells a reader to write to the
      privacy address for a copy — which means we have to be able to produce
      one. Naming a safeguard is the drafting half; the contractual half is
      signing the Clauses with each sub-processor that receives personal data
      outside the EEA/UK (`/legal/sub-processors` is the list) and completing
      their annexes, plus the transfer-impact assessment *Schrems II* requires.
      **Why blocked:** operator work with each provider; no longer waits on
      incorporation — the sole proprietor is the party ([decisions.md](decisions.md) §252).
      **Durable fix:** execute the Clauses provider by provider,
      and keep the signed set where the privacy mailbox can answer from it.
      **Trigger:** before the first EEA or UK customer, and before anyone acts
      on the copy offer in §9.
      Ref: [decisions.md](decisions.md) §175.

None of these are startable from the editor. They are listed so they don't read
as oversights.

- [ ] **SOC 2** — vendor selection (Vanta / Drata / Secureframe / Sprinto),
      policy library, onboarding/offboarding checklist with evidence collection,
      incident-response runbook + on-call rotation, Type I audit, then the Type II
      observation window. This is mostly process work behind a founder
      decision and a vendor contract, but **not all engineering prereqs are
      complete** (*corrected 2026-10-07*): `soc2-readiness.md` still lists
      moving the existing S3 buckets onto Object Lock as pending code work,
      and 5xx/RBAC-denial alerting as pending. (Uptime monitoring is built,
      `infra/uptime.tf`, decisions §311, and waits on the SMS-paging (b)
      entry below.)
      Ref: [soc2-readiness.md](soc2-readiness.md).
- [ ] **Live government e-invoice clearance** — SdI (IT), SAT-PAC (MX), SEFAZ
      (BR), DIAN (CO). The generators and national validation ship as pure
      local-first code; only live authorization remains, and each needs its own
      country registration. Ref: [peppol.md](../backend/docs/peppol.md).
- [ ] **Live sanctions-provider wiring** — the ComplyAdvantage / Dow Jones /
      Refinitiv adapters are fail-closed skeletons awaiting keys. `mock` is the
      local-first default and the screening path itself is shipped and tested.
      Ref: [vendor-risk-screening.md](../backend/docs/vendor-risk-screening.md).
- [ ] **Stripe Billing: the live checks left.** Production bills through
      live Stripe since 2026-11-22 (v0.6.0): account, restricted keys, webhook
      endpoint and the env switches are done, and the test-mode run of the
      plan moves passed. Two checks remain: a real-card upgrade on a fresh
      signup, refunded in the Dashboard and moved back to Free, and a local
      Stripe test-clock run of the scheduled move to Free at period end
      (`backend/docs/billing.md`, #756), which needs the Stripe sandbox key in
      `backend/.env`. Also open: whether swapping a meter-backed price
      mid-period invoices the accrued usage at the old price.
      **Trigger:** before the first real customer reaches checkout. Steps:
      #446 § Live Stripe billing.
      Ref: [billing.md](../backend/docs/billing.md) § What the operator
      configures in Stripe.
- [ ] **Mobile push (FCM + APNs)** — a Firebase project,
      `google-services.json` / `GoogleService-Info.plist`, and an APNs auth key.
      Device-token registration + notification-tap deep-linking are shipped
      (`push_service.dart`); what's blocked is the push-*sending* adapter
      itself, which needs these credentials to build against.
- [ ] **Manual screen-reader device pass** — VoiceOver / NVDA / TalkBack. The
      procedure is documented and repeatable; it needs real AT hardware, so it
      cannot run in CI. The automated axe-core + `meetsGuideline` guards ship.
      Ref: [accessibility-screen-reader-checklist.md](accessibility-screen-reader-checklist.md).
- [ ] **Banking-aggregator (Plaid-style) balance feed** — the bring-your-own and
      provider-`get_balance` paths ship; a real aggregator needs an account.

---

- [ ] **Verify the SYSPRO, Sage Intacct, Sage SA and Blackbaud adapters
      against a live system.** Each was built from published docs and tested
      against fake-erp only (decisions §269). Unverified:
      **SYSPRO** (issue #650's sandbox list; column names are corroborated by a
      third-party schema dump): the APSTIN element names
      (copy `APSTIN.XSD` / `APSTINDOC.XSD` / `COMFND.XSD` and an e.net
      Diagnostics sample into `tools/fake-erp/fixtures/syspro/`); the exact
      APSTIN and Logon error wording `classify_apstin_error` /
      `classify_logon_error` match on (duplicate, supplier / ledger on hold,
      control account, closed period, session expired, licence busy); whether
      COMFND takes the `GT` condition the PO walk pages with; the
      `ApInvoicePay.TrnType` code for a payment (assumed `P`), the sign
      convention of `TrnValue` (the paid rule compares `abs(sum)` with
      `abs(OrigInvValue)`, so +150 and a −250 refund would read as 100 paid)
      and whether `TrnValue` is in the invoice's currency or local (if local, a
      foreign invoice never reads `paid` — closed, but wrong); whether the
      `ApInvoicePay` read (`return_rows=1000`) can truncate, which it does not
      check today; whether
      `GetLogonProfile` / `LocalCurrencyCode` is served on the REST host as
      the syspro-ruby client reads it; `MForeignPrice`
      being the PO-currency price, the currency of a foreign PO's
      `NMscChargeValue`, and the line-discount and price-UOM arithmetic (POs
      with any of those are skipped today, never synced at a guessed total).
      Still open and higher risk: **tax** — APSTIN sends no tax code and
      distributes the gross, so an exclusive-tax supplier may post at 115 %
      or be refused; **success detection** — a post with no error element is
      read as posted, so a read-back of `ApInvoice` requiring `OrigInvValue ==
      amount` (`posted_total_unconfirmed` when it fails) is the durable fix,
      once **`OrigInvValue`'s currency and tax basis** are known (the
      idempotency compare depends on them too); the `ApInvoice.Invoice` width
      (a `doc_number_too_long` preflight); the GET query-string length for a
      long bill; `posting_period` / `IgnoreWarnings` behaviour for a closed or
      future period; `ApInvoice.InvoiceStatus` for reversed invoices;
      whether `GenMaster.Company` scopes a COMFND read; the e.net licence a
      logon takes (and a `runtime_product_code` for ISV Managed Run Time);
      and the TLS binding a customer has to publish.
      **Intacct** (the documented mismatches are fixed, decisions §395;
      the rest is #654): whether a `state: "posted"` create is honoured or
      refused in a company with bill approvals, the `errorId`s for a closed
      period / inactive vendor or account / duplicate bill number (to map
      `period_closed` and `duplicate_document_number`), whether a bill
      settled by a debit memo reads `paid`, the purchasing-document `state`
      strings for a draft or unapproved PO (the sync reads draft / submitted /
      partially approved / analyzing as `unissued`, §394), multi-currency without an
      exchange rate, a top-level create in a multi-entity company, whether a
      vendor id can name different vendors in two entities of one company
      (a kept link made in an entity posts at the top level before any sync,
      decisions §412), whether the
      token endpoint takes the form-encoded body, the reverse-workflow
      answer in a reversal-enabled company, and whether `POST /oauth2/revoke`
      on a client-credentials token ends every token for the Web Services user
      and company as documented (decisions §400).
      **Merge.dev** (decisions §399, §405): whether `GET /invoices` lags a
      write through Merge at all (the premise of the `merge_sync_pending`
      wait), the `model_name` `GET /sync-status` gives invoices, whether Merge
      can finish a create after our client gave up on it, and how long after
      (it sizes `merge_dev.SYNC_SETTLE_MARGIN`, 10 minutes until known), whether
      a 429 is ever answered after the write reached the integration (until it
      is known never to be, a 429 stays possibly posted, decisions §409), and
      what `POST /delete-account` does to the ERP credentials Merge holds.
      **Sage SA** (decisions §385; the docs-level defects are fixed): whether a
      string `$filter` 400s or is ignored, the `datetime'…'` literal the
      lookup's date window uses, the 400 body for a locked period / inactive
      supplier or account / duplicate number, whether `Paid` turns true on a
      credit (SupplierReturn) allocation, `CurrencyId` for home-currency
      suppliers, account categories and PO status strings (read by word
      today; a draft or awaiting-approval one is `unissued`, decisions §394),
      and the Resellers (Sandbox) host (#654).
      **Blackbaud:** whether a purchase order carries an approval state the
      PO sync should map to `unissued` (none of `PurchaseOrderStatus` is
      mapped to it today, decisions §394); an empty `transaction_code_values`, the description
      length, and job latency; which date ListInvoices' `from_date` /
      `to_date` filter on and whether they are inclusive (the adapter
      queries a day either side, `#651` B5); whether a closed period, an
      inactive vendor or a missing project fails the create (400) or the
      background job (status 7), and whether `PreClosed` years take
      postings (B4, B7); and whether the cohort sandbox can read
      `/generalledger/v1/fiscalyears` (a 403 is treated as "cannot
      check").
      **Business Central** (decisions §403; the rest of BC is #654 too):
      whether API v2.0 fills a created purchaseInvoice's `payToVendorId` from
      the vendor card's `Pay-to Vendor No.`, whether an unset one reads blank
      or as the empty GUID, and the GUID casing and bracing BC answers with
      (a braced one is refused today, fail-closed).
      **Why blocked:** each needs a sandbox or developer-programme account.
      **Durable fix:** run each adapter's post / status / sync / void against
      its sandbox, then correct the adapter and fake-erp together.
      **Trigger:** the first customer on each ERP, or sandbox access, whichever
      comes first.

- [ ] **Verify NetSuite's OAuth 2.0 client-credentials sign-in against a real
      account** ([#654](https://github.com/jaredhoward-dev/feohledger/issues/654); built under #653).
      The grant is built from Oracle's documentation and proven against
      fake-erp, whose token endpoint verifies the assertion's signature and
      claims (`tools/fake-erp/netsuite_oauth2.py`). Unverified against Oracle:
      that `rest_webservices` alone covers SuiteQL, the exact `aud` NetSuite
      compares (its doc pages differ in the domain they show), the token
      endpoint's real error bodies, and whether `expires_in` arrives as a
      number or a string (both are read). The same pass checks what decisions
      §398 read from docs and integrators' reports: the `eid:` lookup's 404
      `NONEXISTENT_ID` miss, `refName` being display-only on a reference, the
      sign of a PO's `foreigntotal` and line amounts, the `currency`,
      `accountingperiod`, `transactionline` and `NextTransactionLineLink`
      columns, the vendorBill `status` / `approvalStatus` shapes, and that an
      applied vendor credit sets Paid In Full.
      **Why blocked:** needs a NetSuite account with an integration record and
      a mapped certificate — a design partner's sandbox or the SuiteCloud
      Developer Network.
      **Durable fix:** map a certificate, run test-connection, the three syncs,
      a push and a void through `auth_method: oauth2_m2m`, then correct the
      adapter and fake-erp together.
      **Trigger:** before the first NetSuite customer, and in any case before a
      customer must onboard on NetSuite 2027.1, where TBA is closed to new
      integrations.

- [ ] **Whether Blackbaud sells a higher-volume SKY product for a
      multi-tenant app, and what the platform key's tier really is.** The
      per-org call budget is in (decisions §322): each tenant on the platform
      key gets `FEOH_ERP_BLACKBAUD_TENANT_DAILY_CALL_BUDGET` (2,500) of
      `FEOH_ERP_BLACKBAUD_DAILY_CALL_QUOTA` (25,000, "Standard APIs") a day,
      and admins are warned at 80%. Both figures are assumptions about a
      subscription we have not bought. Blackbaud's community posts mention
      Partner subscriptions metered per application *per customer* and paid
      tiers of 100K and 250K calls a day. Those would change the right
      defaults, or make the per-tenant share unnecessary. **Durable fix:** ask
      Blackbaud (developer support / Partner Program) which product a
      commercial multi-tenant FE NXT integration is meant to use and its
      limits. Set both settings in `infra-secrets` to match, and if no
      higher tier exists, document that a tenant past its share stores its own
      `subscription_key`. **Trigger:** before a second production tenant
      connects through the platform key, or the first `erp_call_quota` notice
      in production.

## (b) Operator steps on merged code

### Surfaced by the work of 2026-12-26/27 (PR #916, decisions §999–§1029)

- [ ] **Refresh the published e-invoice code lists.** `official_code_lists.py`
      holds versions 18.0 / EAS 17.0, in force from 2026-11-15. A code added in
      the next release and missing here refuses a conforming PEPPOL send.
      **Durable fix:** the steps in `backend/docs/e-invoicing.md` § Refreshing
      the published code lists.
      **Trigger:** the Commission's spring 2027 release, before 15 May 2027.
- [ ] **(b) The published pages and the sub-processor register do not match
      where Claude runs.** `/legal/sub-processors` and `docs/sub-processors.md`
      give Anthropic's location as the United States, but a request without
      `inference_geo` runs wherever the Anthropic workspace's default allows,
      and Anthropic's own default is `global`. The same page, `/legal/dpa` § 14
      and `/legal/privacy` § 9 say nothing routes on the residency setting,
      which a saved `us` now does for Claude (decisions §1011). **Durable fix:**
      the owner and CISO read the platform workspace's `default_inference_geo`
      in the Anthropic Console, then either set it to `us` (1.1 times the token
      price for every tenant) or correct the location, and approve the wording
      about the setting. **Trigger:** the next edit of a legal page, or before a
      customer relies on either statement.
- [ ] **(b) Check each tenant for expenses minted from card refunds.** Before
      §1014, `/create-expense` turned a refund line into a negative expense that
      could net a report under the CFO threshold.
      **Step:** in each tenant database run
      `SELECT id, report_id, status, amount, currency FROM expenses WHERE amount <= 0;`.
      A draft one: unmatch its card transaction, delete the expense, ignore the
      transaction. One on a submitted or approved report: have the CFO review
      that report. **Trigger:** the deploy that carries §1014.
- [ ] **Look for credits already lost or taken twice before §1026.** The guards
      (decisions §1026) stop new cases only. **Durable fix:** per tenant, a
      read-only check for (1) `applied` credit memos whose `applied_at` is later
      than the `submitted_at` of a live payment on the same invoice, or later than
      the creation of a non-cancelled card on it, and (2) non-void memos sharing
      vendor, `lower(memo_number)`, amount and currency. A credit in (1) is still
      owed by the supplier; a pair in (2) may mean the supplier was paid short.
      A NACHA-exported payment has no `submitted_at`: compare its run's
      `payment_run.nacha_exported` audit row. A person settles each with the
      supplier; an applied memo cannot be voided. Then prune this entry.
      **Trigger:** the deploy that carries §1026.

- [ ] **(b) Send one real message through SES from a sender name outside ASCII.** §964 encodes the display name as RFC 2047 words, pinned against the `Source` the adapter sends; no message has gone through SES itself. **Fix:** from the SES sandbox, send one message with a product name such as `Müller` and read the From line in the mailbox. **Trigger:** the release that carries §964, or the first customer whose product name is not plain ASCII.
- [ ] **(b) List the vendors merged with an undecided sanctions hit, once, on
      production (decisions §979).** Read-only, from `backend/` against the
      production control plane:
      `python scripts/list_merged_unresolved_screens.py`. Exit 0 means none; 1
      lists them; 3 means a tenant could not be read, so run it again. Have each
      listed canonical vendor reviewed
      (`backend/docs/vendor-management.md` § Vendors merged with an unresolved
      screen). **Trigger:** the release that carries §979.
- [ ] **(b) Apply `infra/` for the punch-out return alarms.** Until it is
      applied, dropped returns are only in the API's log (decisions §935).
      **Durable fix:** plan and apply the stack; expect 8 metric filters and 5
      alarms added and `api-log-silent` changed in place (`infra/README.md` §
      Punch-out return alarms). **Trigger:** this change merging.
- [ ] **(b) Find bills keyed by hand that were approved before §891, per tenant.** Read-only, on each tenant database:

  ```sql
  SELECT i.id, i.status, i.approved_by, i.approved_by_user_id, i.approval_date
  FROM invoices i
  LEFT JOIN workflow_instances w ON w.invoice_id = i.id
  WHERE i.approved_by IS NOT NULL
    AND NOT coalesce((w.state_data ->> 'keyed_by_hand')::boolean, false)
    AND EXISTS (
      SELECT 1 FROM audit_log a
      WHERE a.entity_id = i.id AND a.action = 'invoice.manual_entry_started'
    )
  ORDER BY i.approval_date DESC;
  ```

  Compare each approver with who edited it as a draft (its audit trail). Where they are the same person, recall and approve again if it is not paid; for one that is, record the review. Bills not yet approved need nothing. **Trigger:** the deploy that carries §891.
- [ ] **(b) Count the invoices stored without a workflow instance, per tenant (§891).** Read-only; run it on each tenant database (`feoh_<slug>`), not the control plane:

  ```sql
  SELECT i.status,
         coalesce(i.meta ? 'imported', false) AS imported,
         count(*) AS invoices,
         count(*) FILTER (WHERE i.approved_by IS NOT NULL) AS approved_here,
         min(i.created_at) AS oldest,
         max(i.created_at) AS newest
  FROM invoices i
  LEFT JOIN workflow_instances w ON w.invoice_id = i.id
  WHERE w.id IS NULL
    AND (i.status NOT IN ('paid', 'done') OR i.approved_by IS NOT NULL)
  GROUP BY 1, 2
  ORDER BY 1, 2;
  ```

  Rows still at `new`, `rejected` or `ready_for_review` need nothing: they get their workflow from the next write. For rows with `approved_here`, compare the approver with the workspace's chain; where it was not followed, recall the approval and approve it again if the invoice is not paid; for one that is, record the review. History imported at `paid` / `done` is left out, since nobody approved it here. **Trigger:** the deploy that carries §891.
- [ ] **(b) SES bounce and complaint events are built but off (decisions §880).** Until they are on, an extension email that bounces still reads as sent. **Steps:** CISO / Security Analyst sign-off, then `docs/founder-runbooks/ses-bounce-events.md` (a configuration set, the VM role's permission to use it, an EventBridge connection, API destination and two rules, two settings). **Trigger:** the sign-off, or the first bounced extension email.

- [ ] **(b) Move each card tenant onto its per-tenant webhook URL (decisions
      §830).** The per-tenant route `POST /api/cards/webhook/{tenant_slug}/{provider}`
      is live, but a tenant registered at Lithic / Nium on the old
      `/api/cards/webhook/{provider}` still reaches the deprecated route,
      which scans every tenant. **Step:** for each tenant with real cards,
      register `https://<api host>/api/cards/webhook/<workspace sub-domain>/<lithic|nium>`
      in the provider's dashboard (Lithic: Webhooks → event subscription;
      Nium: the client's webhook URL, set with Nium support), confirm one
      delivery lands, then remove the old URL. A tenant whose provider
      account the operator holds is the operator's step. **Then:** once no
      tenant is registered on the old URL, delete the legacy route
      (`api/cards.card_webhook`) and its docs row. **Trigger:** now for any
      live card tenant; deleting the route when the last one has moved.

- [ ] **(b) Retire the v1 email-intake relay signature.** §832 refuses the
      body-only v1 digest unless `FEOH_EMAIL_INTAKE_ACCEPT_V1_SIGNATURE=true`.
      **Operator step:** before deploying the release carrying §832, check
      whether production has `FEOH_EMAIL_INTAKE_DOMAIN` set and a live relay
      (SES / Postmark forwarder) posting to `/api/email-intake/inbound/*`. If
      it does, set `FEOH_EMAIL_INTAKE_ACCEPT_V1_SIGNATURE=true` in the VM env
      first, re-sign the relay with v2 (`backend/docs/email-intake.md`
      § The relay signature), confirm a test email lands as an invoice, then
      remove the variable (back to `false`) and confirm again. If no relay is
      live, do nothing: the default is already v2-only. **Trigger:** the
      next production deploy.

- [ ] **(b) Check delegations after the release that ships migration 0178
      has fully rolled.** The deploy migrates before it replaces the old
      containers. In that window an old container clearing an out-of-office
      (`DELETE /api/auth/delegation`) clears only the legacy
      `users.delegate_to_id`, so the copy the backfill put on the
      membership stays live and keeps routing to a delegate the person just
      revoked; and an old container ending a membership runs no flush
      listener, so delegations naming that member survive it. The window is
      minutes and the delegate still passes every segregation gate.
      **Durable fix (one-off check, through the read-only psql path, on the
      control plane, once the old containers are gone):** (1) home
      memberships whose out-of-office outlived its legacy copy: `SELECT
      m.id FROM memberships m JOIN users u ON u.id = m.user_id AND
      u.organization_id = m.organization_id WHERE m.delegate_to_id IS NOT
      NULL AND u.delegate_to_id IS NULL;` (2) delegations naming someone
      who is not an active member of that workspace: `SELECT d.id FROM
      memberships d LEFT JOIN memberships t ON t.user_id = d.delegate_to_id
      AND t.organization_id = d.organization_id WHERE d.delegate_to_id IS
      NOT NULL AND (t.id IS NULL OR NOT t.is_active);` Each row returned is
      confirmed with the person or cleared (`delegate_to_id` and
      `delegate_until` to NULL). **Trigger:** the deploy of the release
      that carries 0178.
- [ ] **Drop the four `users` columns migration 0178 left behind.**
      `users.notification_prefs`, `device_tokens`, `delegate_to_id` and
      `delegate_until` are legacy since 0178 moved them onto `memberships`
      (decisions §724, §725, §727); they are mapped as `User.legacy_*` and
      nothing reads them. They are kept for one release so an application
      rollback can run the 0178 downgrade. Until they go, stale device
      tokens sit at rest in `users.device_tokens`, and only an erasure
      clears them. **Durable fix:** a contract migration dropping the four
      columns, with the `legacy_*` attributes, the erasure's blanking of
      them and the guard's allow-list removed in the same change.
      **Trigger:** the release after the one that ships 0178 is live and
      no rollback to the release before it is still on the table.
- [ ] **Apply the CloudFront router that serves the public website, then
      register the site with search engines.** Built (decisions §711): the
      router serves the prerendered pages on the apex, answers unknown apex
      paths with a 404 and gives workspace hosts a disallow-everything
      `robots.txt`. It needs the release that ships `home.html` to be live
      first, or the apex's `/` is a 404. **Durable fix:** publish the
      release, then `terraform apply` in `infra/` (it changes only
      `aws_cloudfront_function.spa_router`), then check `https://<apex>/`,
      `/pricing`, `/robots.txt`, `/sitemap.xml` and an unknown path (404),
      and a workspace's `/` and `/robots.txt`; then add the apex as a Domain
      property in Google Search Console, put its token in
      `google_site_verification_token` in the prod tfvars (it joins the apex
      TXT record Terraform owns), apply, verify, and submit
      `https://<apex>/sitemap.xml`; then import the site into Bing Webmaster
      Tools from Search Console (PR #859 lists the exact steps).
      **Trigger:** the release that ships #858.

- [ ] **Turn on domain-backed ownership claims and support's dispute screen
      in production.** Built (decisions §709): a claim is backed by a DNS
      TXT record read through `services/dns_resolver_adapters`, which is the
      `mock` resolver (no network) until configured, and ownership disputes
      are decided by the admins of the workspace
      `FEOH_PLATFORM_SUPPORT_ORG_SLUG` names, which is empty until set, so
      admins cannot file one. **Durable fix:** add
      `FEOH_DNS_RESOLVER_PROVIDER: "dnspython"` and
      `FEOH_PLATFORM_SUPPORT_ORG_SLUG: "<the operator's own workspace slug>"`
      to `feohledger/prod.sops.yaml` in the private secrets repo
      (`deploy/prod.sops.yaml.example` shows both), redeploy, and check that
      `/admin/ownership-disputes` appears for that workspace's admin.
      **Trigger:** the release that ships #852.
- [ ] **Switch on mobile push (FCM).** Built (decisions §700): the backend
      sends through `services/push_adapters/fcm_adapter.py` once configured,
      and sends nothing until then. **Durable fix:** a Firebase project for
      the app; its service-account JSON in the private secrets repo, written to
      the API host and named by `FEOH_PUSH_FCM_CREDENTIALS_FILE`
      (`FEOH_PUSH_FCM_PROJECT_ID` unless the file carries it); Google's Firebase
      data-processing terms accepted; a `notice=True` change-log entry moving
      Google (FCM) to § 2 of `/legal/sub-processors` at least 30 days before
      `FEOH_PUSH_PROVIDER=fcm`; then a mobile build with
      `--dart-define=FEOH_PUSH_LIVE=true`, which also retires the app's "not
      live yet" row. A security review (CISO / Security Analyst) of the new
      sub-processor before the notice. **Trigger:** a customer whose approvers
      work from the mobile app.
- [ ] **Submit the QuickBooks production App Details and assessment.**
      Built (decisions §692): the Disconnect page
      (`/erp/quickbooks/disconnected`) and the Connect/Reconnect entry
      (`/erp/quickbooks/connect`) Intuit's App Details ask for, and the
      requirement-by-requirement map in `backend/docs/erp-integration.md` §
      QuickBooks production app assessment. **Durable fix:** after the release
      carrying them deploys, follow
      `docs/founder-runbooks/quickbooks-production-app.md` (App URLs, redirect
      URI, legal URLs, the regulated-industry call, the sandbox
      connect/disconnect/reconnect check, the questionnaire with the CISO), then
      put the production keys in `prod.sops.yaml` and prune this entry.
      **Trigger:** before the first customer connects a real QuickBooks company
      through the platform app (#446).
- [ ] **Apply the sweep alerts, then deploy the api's CloudWatch log driver.**
      Built (decisions §604): `infra/api_logs.tf` creates the API's log group
      (14 days, app key), a metric filter and an emailing alarm per sweep
      alert line (`NOT MAKING PROGRESS`, `NEEDS ATTENTION`) and an
      `api-log-silent` alarm; `deploy/compose.prod.yml` now sends the api
      container's log there through Docker's `awslogs` driver. Until both are
      live, those lines still reach no one. **Durable fix:** plan and apply
      infra/ (the plan should add the log group, two filters, three alarms,
      and change only the VM role's policy and the app key's policy), confirm
      every `alert_emails` address's SNS subscription, then deploy a release
      carrying the driver. Expect one `api-log-silent` email between apply and
      deploy; it clears once lines arrive. Check with a test line:
      `infra/README.md` § Sweep alerts. Then prune this entry. **Trigger:**
      the next infra apply, and in any case before the first `notice=True`
      change-log entry or the first paying customer.
- [ ] **Before the first payment run after deploying migration 0145, look
      for discounts a pre-0145 memo already took.** Built (decisions §520): a
      credit memo counts as an early-payment discount only when it names the
      offer, and nothing was backfilled. So an invoice on which someone recorded
      the discount as a memo before 0145 (against the help text since §250)
      and whose accepted offer is still in its window will have the discount
      deducted again, short-paying the supplier by the savings. The exposure was
      judged small but has not been measured. **Durable fix:** per tenant, a
      read-only check for invoices with an `accepted`, invoice-scoped
      `discount_offers` row still inside `valid_until`, an `applied`
      `credit_memos` row on the same invoice with `discount_offer_id IS NULL`
      whose amount equals that offer's savings
      (`services/discount_capture.applicable_discounts` computes them), and no
      live payment. Void or re-run what it finds before the run, then prune
      this entry. **Trigger:** the deploy that carries migration 0145.
- [ ] **⚠️ SECURITY ANALYST REVIEW — fix landed, review pending: "Bank
      rejected the file" on a run exported before a switch to processor mode.**
      Built (decisions §362): `/nacha/void` is now refused
      (`nacha_void_requires_record_only`) unless the tenant resolves
      record-only, so a file the bank may have taken keeps its `exported` claim
      and cannot be executed, or cancelled and restaged, on the rail; §344's
      parity test pins the refusal. **Durable fix:** a Security Analyst reviews
      that the claim closes every path (and the accepted residual §362 names: a
      record-only void is an attestation, and the tenant may switch modes
      after it), then this entry is pruned. **Trigger:** the Security Analyst's
      review, or the first tenant switching modes with an exported run.
- [ ] **Make the supply-chain scans blocking once they are signed off.**
      Built (decisions §349, §350): `supply-chain-scan.yml` runs zizmor and
      osv-scanner advisory, and the baseline is fixed (0 high, 0 medium; no
      open osv finding). Nothing blocks a merge on them yet. **Durable fix:**
      after a CISO / Security Analyst sign-off, add `zizmor` to the "Code
      scanning gate" ruleset beside CodeQL at the errors threshold, then
      `osv-scanner` once its ignores are reviewed. A ruleset change, not a
      `needs:` in `ci.yml`. **Trigger:** the sign-off.
- [ ] **Run one PO sync on each Merge.dev tenant after deploying PR #670.**
      Built (decisions §328): the sync re-keys POs an earlier build stored under
      their Merge id and marks the old `"UNKNOWN"` row, but only when it runs.
      Until then `/cfo` open-PO accruals can count such a PO twice. Run
      `POST /api/purchase-orders/sync-erp` per Merge.dev tenant and check the
      audit row's `rekeyed` / `retired` counts.
      **Trigger:** the deploy that ships PR #670, if any tenant has synced
      Merge.dev POs.

- [ ] **Confirm the sub-processor notice sweep runs in production.** Built
      (decisions §321): the published DPA says every sub-processor change that
      needs the 30-day notice is emailed to each customer's administrators,
      and `FEOH_SUBPROCESSOR_NOTICES_ENABLED` sends it. The switch was set in
      `infra-secrets/feohledger/prod.sops.yaml` on 2026-10-26; what is left is
      to confirm `subprocessor-notices` shows as running on
      `GET /api/health/sweeps` (`/admin/health`). SES must be out of its
      sandbox for the email to reach a customer.
      **Trigger:** before customer #1 (#446 § 3).

- [ ] **Make the first recording of real QuickBooks payment shapes.** Built
      (decisions §318): `backend/tests/test_qbo_recorded_replay.py` replays
      `tools/fake-erp/fixtures/qbo_recorded/`, and until those files exist its
      replay and fake-comparison tests skip with the command that records
      them. Steps: real Intuit development app keys in `backend/.env` with the
      fake-erp `FEOH_ERP_QBO_*` overrides blanked; `pnpm dev`; connect `acme`
      to a sandbox company (Environment = Sandbox); `pnpm gen:qbo-recordings`;
      for the webhook, a tunnel to `/api/erp/webhook/quickbooks` and
      `pnpm gen:qbo-recordings --only webhook --webhook-from-ngrok`; review the
      diff and commit it. Then `pnpm test:erp:qbo-live`. Every step is
      `backend/docs/quickbooks-online-adapter.md` § Recorded payment shapes.
      **Trigger:** once #646 (§317) is on `main`, before the next release.

- [ ] **Turn on SMS paging for the uptime checks.** Built (decisions §311,
      `infra/uptime.tf`): with no phone number set the checks only email. In
      us-east-1, lease a toll-free number in AWS End User Messaging SMS and
      complete its registration (sole proprietor, ~15 days), give SNS the
      resource policy on the number, verify the operator's phone in the SNS
      SMS sandbox, then set `alert_phone_number` and `uptime_tenant_slug` in
      `infra-secrets/feohledger/prod.tfvars.sops` (never in this repo), apply, and
      ring the phone with `aws cloudwatch set-alarm-state`. Every step is
      `infra/README.md` § Uptime checks and paging. **Trigger:** before
      customer #1 (#446 § Support + status).

- [ ] **Register the platform OAuth apps for QuickBooks Online, Xero, Sage
      Accounting and Blackbaud.** Until then those ERPs connect only when a
      tenant brings its own app (decisions §270). Steps: register each app
      with the redirect URI `FEOH_API_PUBLIC_URL/api/erp/oauth/callback`. For
      Intuit, also pass the production app assessment and publish real
      Disconnect / Reconnect pages; for Blackbaud, subscribe the SKY developer
      account to the "Standard APIs" product (free, no approval: 10
      calls/s and 25,000/day per subscription), and check whether the
      Blackbaud Partner Program terms apply to a commercial multi-tenant app.
      For Sage, connect a sandbox business once and Disconnect: the answer
      must read `revocation: "revoked"` and the app must leave the business's
      connected apps. The revoke shape (`POST oauth.accounting.sage.com/revoke`,
      form `token` + `client_id` / `client_secret`, `200 {"success": "ok"}`)
      now matches Sage's own guide (decisions §400, checked 2026-11-13), but
      has not been sent to Sage.
      Then put `FEOH_ERP_QBO_*`, `FEOH_ERP_XERO_*`,
      `FEOH_ERP_SAGE_ACCOUNTING_*` and `FEOH_ERP_BLACKBAUD_*` (client id,
      secret, subscription key) in `infra-secrets/feohledger/prod.sops.yaml`.
      **Trigger:** before selling ERP sync (on any plan, Free included since
      decisions §281) to customers on those ERPs. For Xero, the registration form
      makes us attest to Xero's minimum security requirements
      (developer.xero.com/partner/security-requirements-for-developer-partners):
      check the deployment against them before switching the production app on. The login-CSRF binding it depended on landed (decisions §336); have the Security Analyst review that design before the production apps are configured.

- [ ] **Turn on QuickBooks status sync in production.** Built and off by
      default (decisions §295). In the Intuit developer portal, on the
      production app: Webhooks → endpoint
      `FEOH_API_PUBLIC_URL/api/erp/webhook/quickbooks`, CloudEvents format,
      the Bill and BillPayment entities; copy the app's verifier token into
      `infra-secrets/feohledger/prod.sops.yaml` as
      `FEOH_ERP_QBO_WEBHOOK_VERIFIER_TOKEN` (never into this repo). Then set
      `FEOH_ERP_STATUS_SYNC_ENABLED=true` and
      `FEOH_ERP_CONNECTION_HEALTH_ENABLED=true` in the deployed env, after
      migration 0117 has run (the deploy's own migration step). **Trigger:**
      before the first pilot customer on QuickBooks pays a bill through
      FeohLedger.

- [ ] **Register the Xero webhook and store its key.** Built and off until
      the key is set (decisions §392). In the Xero developer portal, on the
      production app: Webhooks → delivery URL
      `<FEOH_API_PUBLIC_URL>/api/erp/webhook/xero`, the **Invoices** category.
      Copy the app's webhook key into
      `infra-secrets/feohledger/prod.sops.yaml` as
      `FEOH_ERP_XERO_WEBHOOK_KEY=<webhook key>` (never into this repo), deploy,
      and only then let the portal run its intent-to-receive check: with no
      key every delivery answers 401 and the check fails. Status sync must be
      on as well (`FEOH_ERP_STATUS_SYNC_ENABLED=true`, the step above), or the
      events are accepted and change nothing. Then, against the Demo Company,
      confirm what §392 could not: that paying a bill in Xero raises an
      INVOICE UPDATE for it (a bill payment has no category of its own), that
      `eventDateUtc` repeats exactly on Xero's retry (the dedup key), and that
      a delivery carries `tenantType` `ORGANISATION`. Also confirm what §415
      could not: that applying or deleting a payment moves the bill's
      `UpdatedDateUTC` (a connection with the payments scope gap recorded
      reads the `Invoices` listing alone), that a `Payments` listing under a
      consent without `accounting.payments` answers 403 (not 401), and that
      `Contacts?searchTerm=` and `?where=TaxNumber==` find a customer-only
      contact. **Trigger:** before the first pilot customer on Xero pays a
      bill in Xero.

- [ ] **Clear up what the wrong QuickBooks bill-payment reader left behind.**
      Until decisions §317 the adapter saw no payments on any real QuickBooks
      bill. On every tenant connected to QuickBooks Online, look for three
      leftovers.
      1. Open `payment_reconciliation` exceptions reading "settled, at least
         in part by a vendor credit" on a bill that was really paid in cash.
         Dismiss each one, then record the invoice paid outside FeohLedger
         with QuickBooks' date and rail. The open exception refuses the
         automatic record, and an unchanged bill is not re-read.
      2. False "paid twice" `erp_reconciliation` and "FeohLedger is paying it
         too" exceptions on bills that only our own write-back paid. Dismiss
         them.
      3. Payment voids audited `payment.erp_void_not_needed` for a payment
         that has an earlier `payment.erp_posted` carrying an
         `erp_document_id`. That BillPayment is still live in QuickBooks, and
         voiding it there by hand is the only way to clear it. The payment is
         already `voided` here, so `POST /api/payments/{id}/void` answers 409,
         and nothing re-queues an ERP void. Until it is voided, the bill reads
         as paid by us, and the invoice's next payment is held at dispatch.
         Query each tenant's `audit_log` for `action =
         'payment.erp_void_not_needed'` and compare `entity_id` against the
         `payment.erp_posted` rows.
      The known case is TEST-0002 on the production sandbox tenant (#598).
      **Trigger:** the first
      deploy carrying §317.

- [ ] **Create the five published contact aliases.** ([#428](https://github.com/jaredhoward-dev/feohledger/issues/428)) `/legal/*` tells readers to
      write to `privacy@`, `security@`, `legal@`, `support@` and `sales@` on
      `feohledger.com` (`frontend/src/lib/legal/operator.ts` → `CONTACT`).
      **All five now exist.** `infra/email.tf` — merged as **#417** (`98fd5ff0`)
      and unapplied until then — was applied 2026-09-17: 17 mail records, SES
      reporting `sending`/`dkim`/`mailFrom` all verified, and the five created in
      Migadu as aliases onto the `ops@` mailbox. (The stale
      `origin/feat/infra-email-dns` remote branch can go; #417 superseded it.)
      **What is still open is proof of delivery**, and no check from the
      workstation can supply it: Migadu refuses SMTP from an IP with no reverse
      DNS, so a probe returns the same refusal for a real alias as for an invented
      one — it reads as a pass to anyone who does not compare the two. A published
      `mailto:` that bounces is worse than none at all, because a data subject who
      writes to it reasonably believes the request is made and the Art 12(3)
      one-month clock has started.
      **Durable fix:** send a real message to each of the five from an outside
      provider and confirm all five land in `ops@`, before the pages are linked
      from anywhere public.
      **Trigger:** before `feohledger.com` serves the app to anyone outside the
      project.
      Ref: [decisions.md](decisions.md) §175. Tracker:
      [#446](https://github.com/jaredhoward-dev/feohledger/issues/446) § 3.

- [ ] **Fill the operator facts and get counsel to review the legal set.** ([#428](https://github.com/jaredhoward-dev/feohledger/issues/428)) Two
      facts in `frontend/src/lib/legal/operator.ts` are still `null` and render
      as `[… to be confirmed]`: the EU and UK Art 27 representatives (tracked
      separately above). The rest were set 2026-10-07
      ([decisions.md](decisions.md) §252): no separate registered entity, no
      published postal address (location Virginia, contact by email), no DPO,
      Virginia governing law and courts, hosting in AWS `us-east-1`, and no
      lead supervisory authority (no EU establishment). Counsel should confirm
      the email-only contact position. **Before the pages are served
      publicly, the workload stack must actually run in `us-east-1`** — the
      pages now say it does. The documents are complete and operative as written — these are
      the facts only the operator can supply.
      **Durable fix:** set each value in that one file (the pending notice and
      every inline marker disappear with no other edit), then have a lawyer read
      the set. The liability cap figure, the arbitration-vs-courts call, and the
      SCC module and governing-law selections in the DPA are the ones that
      genuinely need advice rather than a decision.
      **Corrected 2026-09-17, and the correction was itself half wrong — see
      below.** This entry and #446 §4 cite `reviews/saas-legal-review-legal-pages.md`
      and `reviews/us-legal-review-legal-pages.md`. `/reviews/*` is gitignored
      (`.gitignore:211`), so neither is in the repo for anyone but their author,
      and the **us-legal one was never written at all** — #428's own pointer,
      which names only the saas file, is the accurate one.
      **Re-corrected 2026-09-18.** The first correction went on to claim neither
      file "exists on the working machine today — the directory holds only its
      `README.md`". That is false in the primary checkout, where `reviews/` holds
      43 files including the saas review (72 KB, written 2026-09-15 against HEAD
      `4a8048fb`). It was written from inside a worktree, where `/reviews/*`
      being gitignored and `.worktreeinclude` copying only the `.env` overrides
      means every worktree sees exactly one file there — a worktree artifact
      generalised to the machine. Worth remembering as a shape: **"I looked and
      it wasn't there" is not portable evidence from inside a worktree.**
      The load-bearing point survives both corrections: a pointer into an
      ignored directory is a pointer to nothing for anyone but its author, so
      questions worth citing belong in a tracked file.
      **Trigger:** before the first customer who is not the operator signs up.
      Ref: [decisions.md](decisions.md) §175.

**Two CLOSED narratives stood here** — the custom-domain provisioning runbook
and the restoration of `.github/workflows/dependabot-lockfile.yml` — and were
pruned on 2026-09-17. Both shipped in round 20. The runbook is
[`docs/founder-runbooks/custom-domain-provisioning.md`](founder-runbooks/custom-domain-provisioning.md);
the workflow's design and privilege split are in the workflow file itself. Its
last open entry, a credential whose pushes retrigger CI, closed in #887: the
workflow pushes with the organization's lockfile-sync GitHub App token
(decisions §834).

- [ ] **(b) Confirm the retention sweep expires the first production Positive
      Pay file.** `positive_pay` is a retention record class and the sweep
      deletes the stored file past the window (default 1 month, per-org
      configurable), which is what closes issue #425. Production turned the
      sweep on 2026-12-02 (`FEOH_RETENTION_ENABLED=true`; the API logs
      `[retention] started`), but no Positive Pay file has been generated
      there yet, so the expiry itself is unobserved. **Durable fix:** once a
      file passes its window, confirm the next `retention.archived` manifest
      reports `positive_pay_files_expired` and no `positive_pay_files_failed`.
      **Trigger:** the first production Positive Pay file, one window later;
      or the SOC 2 records-management evidence request, whichever comes first.
- [ ] **(b) Confirm every stored `auto_send_on_approval: true` before deploying
      decisions §304.** The flag did nothing until §304, and every workflow save
      used to store `true` through the schema default, so a stored `true` may be
      a choice or an accident. Once deployed, a tenant with one and a live ERP
      sends each approved invoice to the ERP on approval, and it leaves the
      payment queue. **Durable fix:** before the deploy, list the default and
      active workflow definitions (`steps_config`) holding
      `erp_export.config.auto_send_on_approval = true` in every tenant with a
      live ERP, confirm each with the tenant's admin, and set the rest to
      `false` through `PATCH /api/workflows/{id}`. Invoices already created
      keep the snapshot they froze, so the same check covers the unapproved
      invoices under such a definition. **Trigger:** the first deploy carrying
      decisions §304 to an environment with a tenant on a live ERP.
- [ ] **(b) Turn on the auto-send recovery sweep in production.** Built and
      off by default (decisions §411, `services/erp_auto_send_sweep`, sweep
      `erp-auto-send`): an approval whose auto-send never ran because the
      process died between the approval's commit and the push is found and
      sent through the approval's own path. **Durable fix:** after the
      §304 check above, set `FEOH_ERP_AUTO_SEND_SWEEP_ENABLED=true` in the
      deployed env (the delay, lookback and batch defaults are meant for
      production: 5 min, 24 h, 100 per tenant a tick) and confirm
      `GET /api/health/sweeps` shows `erp-auto-send` running. Turning it on
      pushes any approval from the last 24 hours whose snapshot says
      "send" and that nothing answered, so do it after the stored flags are
      confirmed, not before. It also re-drives any push stranded at
      `sending_to_erp` from the last 24 hours with no attempt made, and fails
      older stranded pushes (and any with no audit row recording its entry)
      as `erp_push_interrupted` (decisions §428), so
      list `sending_to_erp` invoices first and expect those. **Trigger:** the first tenant that relies on
      auto-send in production, or the first report of an approved invoice
      that did not reach the ERP.
- [ ] **(b) Turn on partial-batch failure reporting for the Lambda SQS
      triggers.** The extraction, ERP and audit Lambda functions and their SQS
      triggers are not in Terraform, so `services/lambda_runtime.run_sqs_batch`
      returns per-message failures only when the function sets
      `SQS_REPORT_BATCH_ITEM_FAILURES=true` (decisions §632). Until then one bad
      message redelivers its whole batch, and for the audit worker that
      duplicates rows already committed. **Step, in this order:** enable
      `ReportBatchItemFailures` on each of the three event source mappings, then
      set the variable on each function (`docs/production-deployment.md`
      § Lambda workers: SQS trigger settings). **Durable fix:** bring the Lambda
      functions and their triggers into `infra/`. **Trigger:** before any
      `FEOH_*_MODE=lambda` goes live.
- [ ] **(b) Confirm FeohLedger's Anthropic key is its own (issue #787,
      decisions §638).** The estate standard gives each project its own
      workspace in the owner's Anthropic organization, with its own key and a
      monthly spend limit, never shared with another project. In the Anthropic
      Console: check the key in `prod.sops.yaml` (`FEOH_ANTHROPIC_API_KEY`)
      belongs to a FeohLedger-only workspace and that workspace has a monthly
      spend limit; if it is shared, create the workspace and key, put the new
      key in `prod.sops.yaml`, deploy, then revoke the old one. **Trigger:**
      now; tracked in #446.
