# User Management

## Overview

Users are managed per-organization. There is no self-registration — an admin invites users into their organization. All user and role data lives in the control-plane database, shared across tenants.

## Roles

Four roles are available. Users can have multiple roles.

| Role | Description |
|---|---|
| **Admin** | Full access to all features and user management |
| **AP Manager** | Review and approve invoices |
| **AP Clerk** | Enters invoices — creates, uploads, codes, edits, extracts, imports open AP and submits for review — until the invoice is submitted; cannot approve, reject, delete, pay or push to the ERP |
| **CFO** | Approve high-value invoices and view reports |

Roles are enforced in the frontend UI. The `/api/auth/me` endpoint returns the user's roles, and the frontend restricts visibility and actions based on them.

### Role-Based UI Restrictions

The sidebar (driven by `frontend/src/lib/nav.ts`) keeps high-traffic routes as
direct rows and folds the rest into groups (Procurement / Treasury / Insights /
Automation / Governance / Settings) that open a sub-tabbed page. A group row
appears when the role can see ≥1 of its children and lands on the first of
them; the per-page section tabs are filtered by the same per-route `roles` gate
(and suppressed when only one is visible).

**Which role sees which nav row is not restated here.** It is pinned exactly
once, as the literal `NAV_GATES` table in `frontend/src/lib/nav.test.ts`, with
the backend reasoning beside each row in `nav.ts`; `tests-e2e/auth/rbac.spec.ts`
checks the rendered sidebar and section bars against it for each system role.
Earlier copies of that matrix — in this file and in the e2e spec — went stale
independently of the code, which is why there is only one now. The gates follow
each route's backend READ gate per item: Procurement is where that does the most
work — a clerk sees Purchase Orders, Goods Receipts, Requisitions, Intake,
Catalogs and **Chart of Accounts** (`GET /api/gl-accounts` is auth-gated but
role-open, because a clerk coding an invoice has to be able to look a GL code
up) but not Budgets, whose every read is `require_roles(ADMIN, AP_MANAGER,
CFO)`. On Chart of Accounts the write controls (New Account, Sync from ERP, and
the Edit / Retire / Reactivate row actions) are gated on `auth.isManager`,
matching `require_roles(ADMIN, AP_MANAGER)` on the write endpoints.

| Feature | Admin | AP Manager | AP Clerk | CFO |
|---|---|---|---|---|
| Invoice: create / upload / attach, replace or remove file | Yes | Yes | Yes¹ | Yes |
| Invoice: CSV import | Yes | Yes | Open AP only² | No |
| Invoice: edit fields + line items (Save) | Yes | Yes | Yes¹ | Yes |
| Invoice: extract / reset extraction | Yes | Yes | Yes¹ | Yes |
| Invoice: submit for review (new) / resubmit (rejected) | Yes | Yes | Yes | Yes |
| Invoice: mark complete / send to ERP (approved) | Yes | Yes | No | Yes |
| Invoice: approve/reject | Yes | Yes | No | Yes |
| Invoice: delete | Yes | Yes | No | Yes |
| Bulk: delete | Yes | Yes | No | Yes |
| Bulk: status change | Yes | Yes | Ready for Review / New only | Yes |
| Bulk: export | Yes | Yes | Yes | Yes |
| Vendor: adjudicate / revoke a sanctions false positive (`vendor.sanctions.adjudicate`) | Yes³ | No | No | Yes³ |
| Vendor: block / unblock payments (`vendor.block`) | Yes⁴ | Yes⁴ | No | No |

¹ Until the invoice is submitted for review, and never on one that was ever
approved. ² `new` / `rejected` rows; a historical `done` / `paid` row is
refused per row. ³ Not the vendor's onboarder, nor whoever requested,
provisioned the requester of, or approved its current bank details. AP manager
is deliberately excluded: it already onboards vendors, approves their bank
details and executes runs (decisions §477). ⁴ Not by the adjudicator of the
false positive covering a stored sanctions `match`
(`vendor_unblock_adjudicator`), whether the match is its own or came from a vendor
merged into it (decisions §988): clearing a match takes two people.

**The AP clerk enters invoices; segregation of duties sits at approval.** That
is standard AP practice — intake, validation and GL coding are the clerk's job,
and the duty that must be separated from them is approval and payment release.
The app enforces that half where it lives: `approval_chain.violates_segregation`
refuses the invoice's uploader (∪ `segregation_actor_ids`) as its approver,
every entry path stamps `uploaded_by_id` with whoever entered it, and a clerk
who edits an invoice someone else entered (or nobody did — email intake,
PEPPOL) is added to `segregation_actor_ids`, so a clerk later given approval
can still never approve figures they keyed. Receiving is separated the same
way: whoever hand-recorded a live goods receipt on the invoice's PO is refused
as its approver (`approval_segregation_receiver`; decisions §267), and a
receipt an approver records afterwards does not lift that invoice's payment
hold (decisions §389). Inspecting is separated the same way: whoever
hand-recorded a quality inspection of those goods is refused as its approver
(`approval_segregation_inspector`; decisions §404).

The gates live in `backend/app/api/invoice_entry.py`: `INVOICE_ENTRY_ROLES`
(admin, AP manager, AP clerk, CFO) on `POST /api/invoices`,
`POST /api/invoices/upload`, the `/{id}/file` routes, `PATCH /api/invoices/{id}`,
`PUT /{id}/line-items`, `/extract`, `/reset-extraction`, `/resubmit`,
`/complete` and `POST /api/invoices/bulk/status`; `import-csv` is
`INVOICE_IMPORT_ROLES` (admin, AP manager, AP clerk). Entry is a role list, not
a granular permission: the permission catalog is the fraud-sensitive set, and
were entry in it the baseline clerk role would carry a catalog permission that
a user-manager without it could no longer hand out. So a custom role cannot be
granted entry. A caller holding `ap_clerk` and none of admin / AP manager / CFO
is **entry-only**:

- those routes refuse them (403 `invoice_entry_window_closed`) once the
  invoice is **submitted for review** — the approver is reading it, and
  approval does not bind to a version, so a correction goes through reject →
  rework — and on any invoice that was **ever approved** (read off
  `approval_date` and `approved_by`, because an approved invoice whose ERP push
  failed sits at `failed`, and one approved then rejected at `rejected`);
- `/complete` and bulk status take only the entry transitions (submit `new` for
  review, resubmit, send a rejected invoice back to `new`; a bulk batch skips
  anything not `new` / `rejected`);
- their upload / re-extraction lands back in **draft** (`new`), not at review
  (decisions §667): `ready_for_review` is outside their window, so a read that
  ended there left them unable to fix a mis-read vendor, amount, PO or GL
  code. The upload and `/extract` doors dispatch the read with
  `land_in_draft` (and `suppress_auto_approve`); the completion audit row
  carries `landed_in_draft: true`. They correct the fields, then press
  **Submit for Review** (`/complete`), which opens the approval step — so the
  approvers are told, and the escalation clock starts, at the submit. A
  manager's upload, and email intake, PEPPOL and supplier-portal invoices
  (no employee uploader), still land at `ready_for_review`;
- nothing they do ends in an approval: their `/complete` never fires the
  workflow's `auto_approve_below` floor, and their upload / re-extraction runs
  with auto-approve suppressed — and a manager's later re-extraction of a
  document a clerk uploaded or swapped in lands at review, never approved
  (`run_extraction` reads the uploader and the segregation set off the row and
  records `auto_approve_suppressed` on the audit row);
- `import-csv` takes open AP only.

Approve / reject, and recalling an approval back to review
(`POST /recall-approval`, decisions §374), are gated on the `invoice.approve`
permission (`require_permission`), which admin, AP manager and CFO hold by
default and a clerk does not (`backend/app/api/permissions.py::ROLE_DEFAULT_PERMISSIONS`).
Replacing an invoice's unreadable approval steps (`POST /replace-approval-steps`,
decisions §945) is the admin role's alone, and whoever does it cannot approve
that invoice.
The detail modal mirrors this with `canWrite` (a manage role, or an entry role
inside the entry window) for Save, the line-item editor, the file controls,
Extract and Reset; an entry-only caller's Submit is offered on a `new` invoice
only, and Approve / Reject on `auth.can('invoice.approve')`. There is no
status picker for any role — the modal shows status read-only, because `PATCH`
does not accept `status`; a status moves only through the workflow actions
(Submit, Approve / Reject, Retry) or the list's bulk Change Status, whose
**Rejected** target asks for the reason the endpoint requires.

Backend API endpoints are role-gated via `Depends(require_roles(...))` in `backend/app/api/deps.py`. The frontend matrix above mirrors what the backend allows. A coverage gate in `backend/tests/test_rbac.py` fails CI if a new endpoint ships without an auth dependency. Full permission matrix in `authentication.md` § RBAC.

## Invite Flow

1. An admin navigates to **Admin > Users** and clicks **+ Invite User**
2. They enter the user's **full name**, **email**, and select **roles**
3. The account is created with **no password**, and the user is emailed a
   single-use **set-password link** to the tenant's own
   `/login/reset-password?…&mode=set` page (`docs/decisions.md` §283 — the same
   token, store and redemption as forgot-password)
4. A confirmation dialog says where the link went and when it expires — it
   shows **no credential**: whoever holds the link chooses the password, so the
   admin never sees it
5. The user opens the link, ticks the Terms of Service / Privacy Policy box,
   chooses their own password, and signs in. The box is required while the
   account has not accepted the versions in force: the server checks it before
   the link is spent, so a refusal (`422 legal_acceptance_required`) leaves the
   link usable, and records the acceptance (audited `auth.legal.accepted`,
   `docs/decisions.md` §495)

The link works once and expires after `FEOH_SET_PASSWORD_LINK_TTL_HOURS`
(default 72). If it expires or never arrives, **Reset password** on the user
sends a fresh one, and Forgot password works for the account too. The email is
the link's only channel, so a send failure is a `502
set_password_email_failed` and no account is created; with no tenant base URL to
point a link at, the invite is a `503 set_password_link_unavailable` before
anything is created (`backend/app/api/set_password_links.py`).

**Existing users are asked on the web, on mobile and in the supplier portal; API callers are not, and nothing gates.**
Signup and a set-password link take acceptance as part of the form. Everyone
else — users who existed before §495, SSO / SCIM-provisioned users (they never
redeem a set-password link), users after a version bump — is reported by
`GET /api/auth/me` (`legal_acceptance_required`) and, on signing in to the web
app, meets a blocking accept step before any page (decisions §497); the
mobile app shows the same blocking step after sign-in, on session restore and
on resume (§498). Supplier-portal users acknowledge the Privacy Policy only
(§499): when they redeem a set-password link, and after sign-in, when
`GET /api/portal/auth/me` reports `legal_acceptance_required` and the portal
layout draws the same blocking step (§500); a stale version there is the
coded 422 `privacy_acknowledgement_required`, the portal twin of
`legal_acceptance_required`. The server enforces it too (§505): until they
accept, every other request from that employee is a 403 coded
`legal_acceptance_required` (a supplier: `privacy_acknowledgement_required`),
except `/me`, the accept endpoint, change-password and logout. **So a user
with nothing on record cannot work, through any client or a script holding
their JWT, until they accept on the web or mobile.** `/api/v1` API keys are
not gated (no person to accept). Detail: `docs/authentication.md` § Terms and
Privacy acceptance.

### Adding someone who already has an account elsewhere (invitations)

One address is one **account**, and since #614 Phase 3 an account can belong
to several workspaces (an accounting firm's bookkeeper in each client's
workspace). A workspace admin cannot put someone else's account into their
workspace on their own say, so adding an address that already has an account
elsewhere sends an **invitation** ([`decisions.md`](decisions.md) §703):

1. **+ Invite User** with that address answers exactly as it does for a new
   address: `201`, the same body (the name you typed, the roles you chose, the
   link's expiry, same lifetime), the same "Invitation Sent" dialog. Nothing of
   the other workspace or the account is read into the answer, and the row
   appears in **Admin > Users** like any newly added person.
2. The invitation is emailed to the account's own address, with a link to a
   workspace that account **already belongs to** (where it can sign in) and the
   new workspace's sign-in address. It works once and expires after
   `FEOH_SET_PASSWORD_LINK_TTL_HOURS`, like a set-password link.
3. **Nothing is granted until the person accepts.** Signed in on their own
   workspace (every factor it requires), they open the link
   (`/invitations/accept`), see which workspace invites them, and press Accept.
   Only then is their membership written, with the roles you chose, in your
   workspace only. Their roles anywhere else never carry over.
4. They then sign in on **your** workspace's own page and land there. The
   session they accepted on stays in their own workspace.

While pending, the row behaves as the row of a newly added account does:
**Edit** changes the name you typed and the roles it will grant (same
authority and step-up rules as a member's role change); deactivating keeps it
on the roster, inactive, and it cannot be accepted until you reactivate it;
changing its address runs the same checks a rename does, and a free address
turns the row into that new account (same id, emailed its set-password link,
the invitation withdrawn); **Reset password** sends it again with a fresh
link; **Delete** withdraws it. The waiting invitation of a client's owner is
the exception: it is only re-sent (§ below, decisions §1003). An address with no account any more when you
add it again creates a new account and withdraws the old invitation. Every
change locks the invitation row, so one made while the person is accepting
waits, and an invitation accepted meanwhile is no longer there to change.

**On the roster** a new account that has never signed in and a pending
invitation both read **Invited**, with when the link expires, or
**Invitation expired**; rows that came through a partner say **Via partner
…**. "Send a new sign-in link" re-sends either kind. **Remove from workspace**
removes the person from this workspace only.

**The invited person** sees the roles and who invited them, and may accept or
**decline**. A member can later **leave** a workspace themselves (`POST
/api/auth/memberships/leave`, confirming their password and, if they have one,
their second factor: [`authentication.md`](authentication.md), the account
step-up), except their only one, as its last admin, or as its owner. In the
web app that is **Profile → Account → Leave this workspace**
(`components/profile/LeaveWorkspacePanel.svelte`, decisions §714): the panel says
what leaving means first; the owner sees "transfer ownership first" and no
button; everyone else gets the account step-up dialog, which states each
refusal (`membership_leave_only_workspace`, `membership_leave_last_admin`,
`membership_leave_unrecorded`, `workspace_owner_protected`) in the reader's
language and stays open. A leave ends this workspace's sessions, so the page
clears its token and lands on `/login?reason=left_workspace`, which says what
happened and links the workspace-address lookup.

### The workspace owner

Every workspace has one **owner** ([`decisions.md`](decisions.md) §703, Owner
model): whoever signed up for it, the CLI's first admin, the client a partner
created it for, or (for workspaces that predate it) its earliest active admin;
a workspace a partner created before the owner model has none until the
operator sets one. The roster marks the owner's row (`is_owner`), and
`/api/auth/me` tells the owner so (`is_owner`).

* **An owner a partner named confirms first.** A partner-created workspace's
  owner counts as one of its own admins only after confirming the workspace
  is theirs: the notice at the top of every page offers **Confirm ownership**
  (`owner_confirmation_needed` on `/api/auth/me`; `POST
  /api/organization/owner/confirm`, the account step-up, audited
  `workspace.owner_confirmed`). A partner's own staffer who is the interim
  owner cannot (`409 owner_confirm_partner_held`).
* **The owner's account is the owner's.** Another member cannot change the
  owner's email address, reset their password or end their sessions (`409
  workspace_owner_account_protected`; the roster shows the owner's email
  read-only to others and offers neither action). The owner changes their own
  address from their profile, confirmed from the new mailbox, like everyone
  else: the Users page refuses a change of one's own address (`409
  own_email_change_elsewhere`, decisions §973; `docs/authentication.md` §
  Changing the account's address). An identity provider's rename of the owner
  is ignored.
* **Only the owner closes the workspace** (`403 workspace_owner_only`).

* **Nothing removes the owner.** Another admin cannot deactivate or delete
  them (alone or in a bulk delete, which is then refused whole), an
  identity provider cannot deprovision them or drop their admin role (SCIM
  `400 mutability`), they cannot leave, a partner's offboarding or detach
  keeps them, and an erasure is refused: `409 workspace_owner_protected`
  ("Transfer ownership first. If the owner has left, an admin can claim
  ownership."). Once ownership has moved, by transfer or claim, none of that
  holds the old owner any more. The owner may drop their own admin role (the
  last-admin rule still applies); nobody else may take it away, an
  independent admin included (decisions §703: recovery refuses while an
  independent admin exists, so a demoted owner would be locked out). An
  owner who is a partner's staffer (the
  interim owner, or a staffer made owner by transfer) leaves with the
  partner's offboarding or detach, and the workspace has no owner until an
  independent admin claims it.
* **An owner a partner named.** A partner names the client's owner when it
  creates the workspace, or later for a workspace with none. The address is
  recorded in both audit trails, the partner's other admins are emailed on
  every naming, and the roster shows "Owner named by <partner>, not yet
  confirmed" on the owner's row (`owner_named_by` on `GET /api/admin/users`)
  until the owner confirms the workspace is theirs. A client's first check in
  a workspace a partner set up should be who the owner is.
* **Transfer.** The owner makes another active member the owner
  (`POST /api/organization/owner/transfer`, `{"user_id", "step_up"}`), with the
  account step-up. Roles stay as they are: the new owner is not made an admin,
  and the old one keeps theirs. Audited `workspace.owner_transferred`.
* **Claiming ownership when the owner has left.** Any active **independent**
  admin (below) who is not the owner can claim ownership from the owner's
  edit dialog (`POST /api/organization/owner/claim`, the account step-up),
  one claim at a time. Who may claim is one rule,
  `services/owner_claims.standing_refusal`: the route refuses on it,
  `start_claim` re-reads it under the lock, and `GET /api/auth/me` answers it
  as `can_claim_owner`, which is all the page reads (decisions §898). A
  workspace with **no owner** has no row to claim from, so the notice at the
  top of each page (`layout/NoAdminNotice`) offers **Claim ownership** there
  (`workspace_without_owner` on `/me`), and likewise to an admin of a
  workspace with no admin of its own whose handover went stale (below). A
  cooldown does not hide the offer: its refusal names the date. The owner is emailed at once and every day while it
  is open, sees it at the top of every page and on the roster, and cancels it
  in one action, confirmed with their account step-up
  (`POST /api/organization/owner/claim/cancel`, `{"step_up"}`); transferring
  ownership cancels it too. After a cancel, a new claim waits 7 days (24
  hours after a claim that had the short wait; `409 owner_claim_cooldown`).
  There is no cap on cancels: a lone admin never displaces an owner who
  answers. The workspace's other independent admins are emailed once when it
  starts. The claimant withdraws their own claim with
  one click on the roster's claim notice
  (`POST /api/organization/owner/claim/withdraw`, the claimant only,
  `workspace.owner_claim_withdrawn`; a withdrawal holds back the same claimant's next claim for the owner's cancel cooldown, `409 owner_claim_withdrawn_cooldown`). If nobody cancels, ownership moves to the
  claimant after 14 days, or after 24 hours when the workspace has no owner
  or the owner is not one of the workspace's own admins (partner-held, or
  made admin by a partner's team and never confirmed). While the workspace
  waits for an owner its partner named, a claim is refused
  (`409 workspace_owner_handover_pending`) until 7 days have passed with no
  re-send since the later of that invitation's expiry and the handover's own
  date (set when the owner is named and on each re-send; revoking or erasing
  the invitation does not move it); from then any active admin who is not
  the partner's own staff may claim, with the 14-day wait when they are not
  independent, the partner's admins are told, a re-send ends the claim, and
  an owner who gets it that way confirms it like any owner a partner's side
  produced. It lapses instead if the claimant is no longer an
  independent admin or the owner changed meanwhile. The old owner and the
  managing partner's admins are told. Audited `workspace.owner_claim_started`,
  `workspace.owner_claim_cancelled`, `workspace.owner_claim_withdrawn`,
  `workspace.owner_claimed`,
  `workspace.owner_claim_lapsed` (decisions §703).
* **Backing a claim** (decisions §709). A claim the owner can cancel settles
  nothing when the owner and an admin disagree, so a claim can be backed by
  evidence from outside the two people. A backed claim cannot be cancelled
  (`409 owner_claim_backed`) and completes 14 days after it was backed:
  * *Domain backing* (the claimant, account step-up,
    `POST /api/organization/owner/claim/back-domain`): only when the owner
    signs in with an address on a company domain (public mail providers,
    `backend/app/utils/public_mail_domains.py`, are excluded). The claimant
    publishes the claim's own TXT value (`feohledger-claim=<token>`, shown to
    them alone) at `_feohledger-claim.<domain>`. It is read when the backing
    is added (`409 owner_claim_domain_not_found` until it is there,
    `503 owner_claim_dns_unavailable` when DNS cannot answer) and again when
    the claim settles: a record taken down lapses the claim
    (`domain_proof_gone`). The backing holds the owner's money roles at once
    (the §703 role hold); a claim that ends without moving ownership
    releases it, one that completes leaves it for the new owner to confirm.
  * *Admin backing* (`POST /api/organization/owner/claim/cosign`, account
    step-up): the workspace's independent admins other than the owner and
    the claimant co-sign; once a majority of the independent admins other
    than the owner, and at least two people, have signed (the claimant
    counts), the claim is backed.
  While a backed claim runs the owner cannot transfer ownership, and nobody
  but the person themselves can remove the claimant or a co-signer, take
  their admin role, change their sign-in address, reset their password or
  erase them (`409 owner_claim_party_protected`; SCIM `400 mutability`). The owner keeps their access, is emailed at once and every
  day, and sees who backed it and how. Audited
  `workspace.owner_claim_backed`, `workspace.owner_claim_cosigned`.
* **The identity provider's word** (decisions §709). A SCIM deprovision of
  the owner is still refused, but when the workspace's SCIM token was minted
  by one of its own (independent) people, the owner is recorded as departed
  (`memberships.idp_deactivated_at`, `workspace.owner_idp_departed`) and can
  no longer cancel a claim (`409 owner_claim_owner_departed`). The IdP
  sending the owner `active: true` again clears it.
* **Asking support to decide** (decisions §709). When no backing is
  possible, an admin who could claim asks FeohLedger support from the
  claim on the Users page (`POST /api/organization/owner/dispute`, a
  statement and the account step-up, then up to five PDF / PNG / JPEG
  documents of 10 MB each, `POST .../dispute/documents`). One open dispute
  per workspace. The owner is emailed. Support answers within 5 business
  days on its own screen (`/admin/ownership-disputes`, for admins of the
  workspace `FEOH_PLATFORM_SUPPORT_ORG_SLUG` names), granting (the requester
  becomes the owner, an open claim ends) or denying, with a reason both
  sides are emailed; never by a script. The requester can withdraw it; a
  transfer or a completed claim closes it. Audited
  `workspace.ownership_dispute_filed`, `…_document_added`, `…_withdrawn`,
  `…_closed`, `…_decided` and, on a grant, `workspace.owner_set_by_support`.
* **Recovering admin access.** In a workspace with no **independent** active
  admin (below: none at all, or only admins a partner's team added; a
  partner's leaver was its last one, or the owner dropped their own), the
  owner can restore their admin access (`can_recover_admin` on
  `/api/auth/me`). It takes the account step-up
  (`POST /api/organization/owner/recover`, `202`), then a link mailed to the
  owner's own address (single-use, 30 minutes), opened while signed in on that
  workspace (`/owner-recovery`, `POST /api/organization/owner/recover/confirm`):
  the owner gets the system `admin` role. Refused while the workspace has an
  independent admin (`409 workspace_has_admin`); a used, expired or someone
  else's link is `410 owner_recovery_invalid`. Audited
  `workspace.admin_recovery_requested` and `workspace.admin_recovered`; the
  workspace's other user managers and its partner's admins are emailed that
  the owner restored their admin access.
* **The no-admin notice, on every page.** While no independent admin is left,
  `/api/auth/me` reports `workspace_without_admin` (with
  `no_admin_dependent_only` when admins remain but a partner's team added all
  of them) and every user sees a notice at the top of each page
  (`layout/NoAdminNotice`). It says the workspace has no admin (or none of its
  own) and names who can act: the **owner** by name (`no_admin_owner`), who
  can restore their admin access, and the managing **partner**
  (`no_admin_contact`), if there is one. While the workspace has no active
  owner it says why (`no_admin_owner_state`): a named client owner has not
  joined yet (`pending`, the partner can re-send their link), nobody has been
  named and the partner that created the workspace can name one
  (`partner_can_name`, Partner Admin's **Name the client's owner**), or
  neither (`none`), with FeohLedger support's address in each case. It never
  says an owner "has not joined" when nobody was named. The owner sees their own
  version, with **Restore admin access**. An admin `/me` says may claim
  ownership (`can_claim_owner`) is offered **Claim ownership** under it, the
  roster's claim with the same account step-up (decisions §898).
* **The no-admin emails.** When a partner's leaver leaves a client workspace
  with no independent admin (offboarding or detach), one email goes to each
  of: the owner, told how to restore their admin access (the notice's
  **Restore admin access**, then the mailed link); the workspace's remaining
  members who manage users, told they can give one of the workspace's own
  people the admin role and that the owner can restore their access; and the
  partner's admins, told the owner can restore it. With no owner yet, all of
  them are told the client owner gets that once they accept their invitation,
  and that support can set the owner if the invitation has expired; with
  nobody named, that the partner can name the client's owner (or, when it
  cannot, that support can set one)
  (`partner_staff.notify_left_without_admin`, best-effort after the change
  commits).
* **A partner names the owner of a client workspace it created that has
  none** (one from before owners existed): Partner Admin's **Name the
  client's owner** (`POST /api/partner/children/{id}/owner`, the sensitive
  step-up), the same new-account or owner-invitation paths as provisioning.
* **A partner's re-send leaves the owner's link alone for an hour.**
  **Send owner a new link** (`POST
  /api/partner/children/{id}/owner-invitation/resend`) for an owner whose
  account is new replaces the set-password link, and for an owner who already
  has an account replaces the owner invitation; the earlier ones stop
  working. If the owner's last mail went less than an hour ago, nothing is
  sent and nothing is ended: the partner is told a link is already out and
  when it stops working (`sent: false`). The hour is measured from the
  membership's `invite_expires_at`, which every send writes and a first mail
  that failed clears, or from the invitation's `mail_sent_at`, written only
  when a mail went (decisions §918). A held re-send leaves the handover's
  stale clock (`owner_handover_sent_at`) running. Each held request is
  recorded with the staffer who made it, `user.invitation_resend_held` in
  the client's trail and `partner.owner_invitation_resend_held` in the
  partner's, so the client can see repeated attempts (decisions §897).
  The workspace's own **Send a new sign-in link** on that owner invitation
  (`POST /api/admin/users/{id}/reset-password`) follows the same rule, for
  every caller: while the handover waits, the partner's staffer is the
  client's interim admin. It answers `sent: false` and writes the same
  `user.invitation_resend_held` row (decisions §986). No other invitation is
  held.
* **The operator** sets an owner when none of these can (no owner and no
  partner to name one, a lost account): `scripts/set_workspace_owner.py --slug --email --reason`,
  for an active member only, recorded `workspace.owner_set_by_operator` first.
  A member whose access came through a partner, or whose admin role a
  partner's people gave them, is refused unless `--force-dependent
  "<why>"` (recorded too).
* **While the workspace is attached, the owner's invitation is only
  re-sent.** Withdrawing it (one at a time, in bulk, or past open records),
  deactivating it, moving it to another address and changing its roles are all
  `409 workspace_owner_invitation_protected`, for every caller. A deactivated
  one would be outside the hour above, and one with edited roles would lapse
  when the editor leaves (decisions §1003). Its typed name can change, and one
  deactivated or given other roles before this rule can be activated and given
  **Admin** again. The Users page says it can only be sent again and offers
  nothing else (`owner_invitation_held` on the roster row). SCIM never reaches
  it: an invitation is not a member. The partner cannot replace it either: if
  the named owner joins the partner's own staff while the client waits,
  inviting them into that client as staff
  (`POST /api/partner/children/{id}/members`) is refused with the same code.
  A refusal writes no audit row, as a
  refused withdrawal never did.
* **After a partner detaches the workspace**, its owner or an independent
  admin may do all of these. Withdrawing or re-addressing it ends the
  handover; deactivating it or changing its roles does not.

**An invitation also stops working** when every role it named has been
deleted, or while the workspace is being closed (`410 invitation_invalid`).

**The grant is the inviter's, re-checked at acceptance.** If the person who
sent it is no longer an active member able to grant those roles, the
invitation can no longer be accepted (`410 invitation_invalid`); send a new
one.

**A re-send is refused when the person has left the invited address**
(`409 invitation_needs_replacing`, decisions §986), from the Users page and
from both of a partner's re-sends. The invitation names the old address and
could never be accepted, so nothing is mailed, replaced or recorded as sent.
The sentence is the same whatever happened, and says only that the invitation
can no longer be accepted and that the person needs a new one: not that an
account changed its address, nor what to. Ask the person which address they
use, and invite that one.

**Your workspace's records read alike too.** Adding, changing, re-sending and
removing a not-yet-joined person write the same audit rows either way
(`user.invited`, `user.updated`, `user.invitation_resent`, `user.deleted`);
which kind it was is kept in an operator-only part of the row that the audit
view and export never show ([`decisions.md`](decisions.md) §703). The email and
its timing still differ, so each invitation of an existing account still spends one unit of a
per-workspace budget of 20 per hour (`admin.EMAIL_COLLISION_LIMIT`), as the old
refusal did ([`decisions.md`](decisions.md) §291): once spent, **every** add and
email rename in the workspace gets the coded `429 email_check_throttled` (free
addresses too, so the 429 is not the oracle), lifting on its own within the
hour. It never says WHICH workspace. A request that is refused before the
address is looked up (no step-up proof, for one) spends nothing and can give
back nothing another request spent. Adding many people at the same instant
near the limit can be refused for a moment though none of them had an account:
each open request holds a place until it is answered (§884).

**Still refused.** An address that is already a member of **this** workspace
is `409 email_in_this_workspace` (edit them instead). **Renaming** someone onto
an address another account holds is `409 email_in_other_workspace`: an account
is never taken over by renaming another onto its address; add that address as
a new user instead. **SCIM** never adds an existing account (`409 uniqueness`,
saying an admin invites the person), and an **SSO/SAML** sign-in whose IdP
asserts the address of an account with no membership here is refused, even
when this workspace has invited it: only the person, signed in as that account,
accepts ([`authentication.md`](authentication.md) § JIT user provisioning).

**Removing someone who belongs to other workspaces too** (Delete, bulk delete,
SCIM deprovisioning) ends their membership here only: their account, their
other workspaces and their sessions there are untouched, and only this
workspace's sessions end. If this was the workspace the account was created
in, the account is re-homed to its oldest other workspace. Their address,
name and password are theirs, and a workspace admin's change is refused
`409 account_shared_with_other_workspaces` under one of two rules
(decisions §762):

- **Name** (`PATCH /api/admin/users/{id}`, `full_name`): refused while
  another workspace has the person as a member **in force**. A workspace that
  has ended the person does not hold this one to it, so the rename goes
  through once this is the only membership in force.
- **Address** (the same route, `email`) and **admin password reset**
  (`POST /api/admin/users/{id}/reset-password`): refused while the account
  has **any** other membership, an ended one included. Both change how the
  person signs in, and a workspace that ended the person can reinstate them
  under the address it knows; the person changes these themselves (Forgot
  password for the password).
- **A rename that goes through is stamped** (`users.email_changed_at`), which
  ends the approve / reject links already mailed to the old address, as the
  person's own change and a directory's rename do (decisions §973). It also
  ends the set-password link, reset link and emailed sign-in code sent there,
  and a change of address the person had asked for (§1004). Someone who has not
  joined yet then reads as *Invitation expired*: send them a new link from their
  row. If those cannot be ended, nothing is saved (`503
  member_email_change_unavailable`). **Nobody
  renames themselves here:** an administrator's own address answers `409
  own_email_change_elsewhere` and is changed from the profile.

### Independent admins and suspended settings

A client workspace that a partner's staff help run needs to know which of its
admins are its own (decisions §703, `services/admin_independence`). An admin is
**independent** when they are the owner (once confirmed, and not a partner's
staffer), were confirmed as the client's own person, or did not join through
the partner and were made admin by someone who was independent at the time
(through an IdP: whoever configured SSO or minted the SCIM token, as they
stood then). An admin made admin by a dependent admin is dependent too, however
far removed from the partner. A partner's own staffer never counts, and cannot
be confirmed (`409 partner_member_not_confirmable`), until the owner re-homes
them (below). Admin grants from before
this was recorded count as independent only in a workspace no partner ever
touched; elsewhere they are dependent, and the roster says "Not yet
confirmed as one of your own admins" with what confirming does
(`independence_unrecorded`), never that a partner added them, since nothing
records who did. The Users roster shows the flag (`independent`); an independent
admin can mark a partner-onboarded admin as the client's own with
"Confirm as the client's own admin" (`POST
/api/admin/users/{id}/confirm-independent`, `user.manage`, second-factor
step-up, audited `user.independence_confirmed`). A dependent admin is refused
`403 independent_admin_required`. The owner may restore their own admin access
whenever no independent admin is left, even while partner-granted admins
remain.

**A partner's former staffer the client keeps** (decisions §949,
`services/partner_rehoming`). When someone who joined through a partner leaves
it and stays on with the client, the workspace's owner makes them its own:
"Make them our own" on their row of the Users page (`can_rehome` on `GET
/api/admin/users`, true only for the owner and only when it would be allowed),
or `POST /api/organization/owner/rehome` (`{"user_id", "step_up"}`), with the
account step-up, audited `user.rehomed_from_partner`. From then they count as
any member the client added; an admin still needs the confirmation above, and
settings suspended because of them stay suspended. Refused:

- anyone but the owner (`403 workspace_owner_only`), and an owner who has not
  confirmed the workspace is theirs or whose own access is a partner's (`403
  rehome_owner_unconfirmed`);
- while the person still works for the partner that manages the workspace: an
  active member there, or active through it in another of its clients (`409
  rehome_partner_not_ended`). A workspace no partner manages has no such limit,
  even if the person still works for the firm, so the owner decides;
- while a backed ownership claim is open (`409 rehome_ownership_claimed`), and
  for someone who is not a partner's (`409 rehome_not_partner_member`) or not an
  active member (`404 member_not_found`).

It ends by itself, for good, when the person joins the managing partner again
or the workspace is linked to a partner they work for. They are then the
partner's staffer again: leaving the partner, or a detach, ends their access
here. The owner can do it again once the client has taken them back.

When a partner staffer leaves the partner or the partner detaches the
workspace, the settings that staffer, or anyone dependent, last wrote there
are **suspended**: the SSO configuration (with its callback override),
provider credentials, webhook subscriptions, custom domains and email intake
(`services/config_suspension`). When the workspace itself ends a membership
(removal, deactivation, SCIM, leaving), what that person wrote while
dependent is suspended too (`config.suspended`). A payment run, a card or an
ERP push whose provider credential is suspended is refused before anything
is sent (`409 credential_suspended`), and so is every dispatch with no
signed-in caller: the payment reconciler and the ERP status sync wait, an
ERP payment write-back is recorded and written once the credential is
confirmed, an ERP bill void or lookup is refused, a supplier's card reveal
shows no card details. `/resume`, `/retry-failed` and a compliance release
of a card payment refuse like `/execute`. A payment, card or per-tenant ERP
webhook for a suspended credential is answered 503 when its signature
verifies, so the sender redelivers it once the credential is confirmed;
nothing is applied meanwhile.

**Do not leave a suspension for weeks.** A sender redelivers a 503 only for
a while and may disable the endpoint after a long run of failures, and the
reconciler does not poll while the `payments` credential is suspended, so
payments stay in flight unconfirmed. Past a few days, the operator follows
up with the workspace's owner; after the confirmation, check in each
processor's (and ERP's) dashboard that the webhook endpoint is still
enabled, and re-enable it if not.

**Held roles.** The same offboarding lists everyone the leaver added
(`members_they_added` on `partner.members_ended`), and holds the money roles
(admin, AP manager, CFO, and custom roles granting an approval or payment
permission) of those not yet confirmed: they count for nothing until the owner
or an independent admin confirms the person on the roster ("Confirm and
release roles", the same confirm route). The person is told on every page
(`held_roles` on `/api/auth/me`). The hold applies wherever roles are read,
not only to the signed-in session: `User.roles` leaves held money roles out
(`models/membership.roles_in_force`), so an emailed approval link, approver
routing, delegation and role-addressed notices all skip the person, while the
roster, the role editor and the audit trail read the raw grant
(`User.granted_roles`). A held admin is no admin to any reader that asks who
the workspace's admins are (`admin_independence.admin_in_force`, which a
drift test holds every such query to). The owner's roles are never held: a
transfer to a member whose roles are held is refused (`409
owner_transfer_target_held`; confirm them first), a partner's handover does
not move ownership to one, and the operator's script releases the hold of
the member it makes owner (with `--force-dependent`). A suspended item works as if
it were not configured (no SSO sign-in, and SSO-only no longer closes the
password; credentials read as absent; no webhook deliveries; the domain does
not resolve and is no passkey host or sign-in link; intake mail is not
ingested). A webhook delivery that was already queued is dead-lettered with
nothing sent; it stays in the delivery log, and once the subscription is
re-confirmed an admin can send it with **Redeliver**. Admins see a banner with the count
(`/api/auth/me` `suspended_config_count`; while the ERP credential is one of
them, also `deferred_erp_writebacks`, the payments paid here still waiting to
be written to the ERP, whose bills stay open there until the confirmation)
and the list (`GET
/api/organization/suspended-config`); the owner or an independent admin
re-confirms or discards each item through a dialog naming its target, who last
changed it and why it was paused (`POST /api/organization/suspended-config/{id}/discard`
deletes it instead; discarding SSO also removes the SCIM group-to-role map); each settings page marks a paused item and links there, and
a save, by anyone, leaves it paused and says so. Re-confirming
(`POST /api/organization/suspended-config/{id}/confirm`,
step-up, audited `config.reconfirmed`; refused `403
config_reconfirm_requires_independent` for anyone else).

An item counts as the workspace's own only while every value in it was
written by the owner or an independent admin. A save that changes nothing
leaves its writer alone. A save by an independent admin that changes part of
an item a dependent person wrote (one SSO field, one secret of a credential
block) does not make the item independent; only a save that replaces every
value (a new webhook or domain, a fresh ERP connection, every secret of the
block) or the confirm route does. Such an item keeps working; the same page
lists it under "Working, not yet confirmed" (`suspended: false`), with
Confirm and no Discard.

**Controls are reviewed, not suspended** (`services/control_review`,
decisions §948). Some settings do not give access but weaken a payment
control: the CFO threshold, a workflow's or an experiment's approval steps,
the segregation opt-out for exceptions
(`settings.exceptions.require_segregation: false`) and the one for payment
runs (`settings.payments.require_run_segregation: false`), the payment and
card providers (with their environment, and whose credentials issue the
cards), the accounts payments are sent from, the remit-to change check
(`settings.fraud_rules.bank_change_enabled`), and a custom role that may
approve a vendor's bank change. Whoever last changed the value of one is
recorded in the same table (kind `control`); a save that changes no value
records nobody. When a dependent writer's membership ends, those controls are
**flagged**: listed under `controls_to_review` in `partner.members_ended` (or
in `config.review_flagged`, when the workspace itself ended the membership),
counted for admins in `/api/auth/me` `config_review_count`, and shown on the
same page under "Still in force, to review". They keep applying as set. The
owner or an independent admin confirms each one through the same route and
step-up; a save does not clear the flag, and there is no Discard: a wrong
value is changed where it is set.

The two segregation opt-outs alone are not honoured while they are flagged:
until each is confirmed, nobody can clear a payment-blocking exception on an
invoice they entered or approved, and whoever creates a payment run cannot
approve or send it. The flag is kept in the settings themselves
(`settings.control_review`, which `PATCH /api/organization` refuses to
change), so every reader sees the opt-out and its flag together.

Erasing a writer counts as the workspace ending their membership, whether the
account goes or only the membership. A workflow or an experiment that no
longer exists is not listed.

### Freeing an address held by an abandoned workspace

Adding an address that has an account elsewhere now invites that account
(above), but sometimes the person would rather have the address free: they
signed up for a trial with it, never used it, and are now being added to their
employer's workspace. Two things free the address, both on the **other**
workspace's side:

- **Another administrator there deletes the person's user** (Admin > Users >
  Delete). The row goes, so the address is free at once.
- **The person closes the workspace**, when they are its only active user:
  **Organization → Close workspace** (`/organization?section=close`, admin only).
  Closing deletes the workspace — its documents, its database and every
  membership in it — through the same code as the operator's
  `scripts/delete_tenant.py`. An account that belongs only to this workspace is
  deleted with it, so its address is free afterwards. An account that also
  belongs to another workspace (#614 Phase 3) is kept: the closure ends its
  place here the way leaving does, re-homing it to its oldest other membership,
  and its sign-in and other workspaces are untouched
  (`tenant_deletion.rehome_shared_accounts`, decisions §713). It is refused, with the reasons listed
  on the page, whenever the workspace holds anything that must be kept: other
  active users, an active supplier-portal login (a deactivated one does not
  count, decisions §715), approved invoices, payments, payment
  runs, virtual cards, applied credit memos, approved expense reports, card
  transactions, bank statements, tax filings or records, Positive Pay files,
  e-invoices, goods receipts, stock pushed to a commerce platform, contracts
  that have been in force, accepted discounts, approved supplier bank or tax
  changes, data-subject request records, supplier statement reconciliations,
  approved pre-approvals / requisitions / intake requests, received or closed
  purchase orders, a paid subscription, a partner relationship or a custom
  domain. Those go to support. Before anything is asked, the page also lists
  what a closure WOULD delete (counts of invoices, vendors, purchase orders and
  so on), so the decision is an informed one.

  **What the deployment must provide.** In a deployed environment the closure
  needs `FEOH_MFA_ENABLED` on (it takes a second factor, and the page says so
  instead of offering a close that cannot succeed), a real write-once audit
  archive (`FEOH_AUDIT_SHIPPING_ENABLED` with non-`mock` providers — the trail is
  shipped and sealed before the database is dropped), and `local` audit mode. A
  deployment missing any of these refuses every self-service closure with that
  reason, and support closes the workspace. Local dev needs none of them.
  The administrator types the workspace's slug back and, where MFA is on,
  confirms a code or a passkey (a password alone is not enough, and an account
  with no second factor enrolls one first). `POST /api/organization/close`;
  reasoning and the full guard list: [`decisions.md`](decisions.md) §306.

Neither one reveals anything about the other workspace to the inviter.

## Resetting a user's password

An admin never **chooses** — or sees — another user's password. They reset it,
and the user is emailed a set-password link exactly like an invite's
(`docs/decisions.md` §276, #566, §283):

1. **Admin > Users**, open the user's **Edit** dialog
2. Under **Password**, click **Reset password**, then **Confirm reset** (two
   clicks — a reset signs the user out everywhere)
3. `POST /api/admin/users/:id/reset-password` clears the password (the old one
   stops working at once), mints a single-use set-password token, emails the
   link to the user's own address, then revokes every session the user holds
4. The **Password Reset** dialog says where the link went and when it expires —
   no credential
5. The user opens the link and chooses a new password (a reset clears the
   password, so the link asks for Terms / Privacy acceptance too if the user
   has not accepted the versions in force)

A reset also supersedes every earlier link for the account (an unused invite,
a forgot-password link), and redeeming any link kills its siblings — a
generation counter beside the tokens in `services/password_reset.py` — so no
72-hour link outlives the password it was for.

The token is minted and the email sent before the change commits: if either
fails (`503 set_password_link_unavailable`, `502 set_password_email_failed`)
nothing changes and the old password still works.

Rules: `user.manage`; org-scoped (another tenant's user is a 404); the same
out-rank guard as every other mutation (a `user.manage`-only role cannot reset
an admin); not on your own account (`400 admin_password_reset_self` — use
**Change password** in your profile). Audited `user.password_reset` with no
credential in it.

The Edit dialog has **no password input**. It used to have one ("Reset
Password — leave blank to keep current"), and it set whatever the admin typed
with no forced change, so the admin kept knowing the password; worse, browsers
autofilled the admin's *own* saved password into it, so saving an unrelated
rename silently reset the user. `PATCH /api/admin/users/:id` now refuses a
`password` field with a coded `422 admin_password_field_removed` rather than
ignoring it, so an old client learns the reset did not happen.

## User Lifecycle

```
Invited (active) --> Deactivated --> Reactivated --> ...
                         |
                         +--> Deleted (permanent)
```

- **Active**: Can log in and use the system
- **Deactivated**: Cannot log in. Account preserved for audit trail. Can be reactivated.
- **Deleted**: Permanently removed. Use for users who were created by mistake. Prefer deactivation for users who have activity in the system.

**Their address leaves the scheduled reports.** Deactivating, deleting, leaving, SCIM and a partner's offboarding all take the person off this workspace's scheduled-report recipients, moments after the change. A report left with nobody is paused. Reactivating does not put them back: the audit log's `scheduled_report.updated` rows with reason `membership_ended` name the reports (`backend/docs/privacy.md` § Scheduled report recipients, decisions §947).

**A delete waits for open records.** `DELETE /api/admin/users/:id` and the bulk delete are refused (`409 user_delete_open_records`, `params.holds` = counts per kind) while a record still open names the person in a set a second person has to act against: an unpaid invoice they entered, changed or approved, a delivery or inspection they recorded for one, a payment hold their action raised, a payment run they created that is not finished, an expense report, requisition or vendor change of theirs awaiting a decision, a working supplier-portal login they provisioned (`services/segregation_holds`, decisions §754; the kinds are listed in `backend/docs/privacy.md`). Segregation of duties compares account ids, and deleting a person whose account only this workspace uses deletes the id: adding the same address again would make a new account, free to approve what the old one prepared. **Deactivate instead**: it ends their access and sessions at once and keeps the id and the history; delete them once those records are settled (paid, closed, decided or cancelled). The refusal is the same for an account other workspaces share, so it does not say which kind of account it is. The older refusal still applies as well: invoices or approval steps assigned to the person, or an active workflow that names them, are reassigned first (`references` in the same `409`). A privacy erasure of the person waits for the same records (`409 erasure_open_records`), and so does the person leaving the workspace themselves (`409 membership_leave_open_records`). **An erasure or a leave held only by approvals others put on the person** (invoices assigned to them, named approver seats, active workflows naming them) hands them to the workspace's owner and proceeds, if the owner can take every one; otherwise it refuses and moves nothing (`services/approval_handover`, decisions §868; the rules are in `backend/docs/privacy.md`). The delete does not: reassign first. **The owner and last-admin refusals are checked before this one**, on the single delete and per row on the bulk delete: the open-records refusal advises deactivating, and the owner and the last active admin cannot be deactivated either, so they are told what does apply (transfer ownership; make someone else an admin). The web shows the refusal in a dialog that stays open, lists every cause for each person (assignments and open records together), and offers **Deactivate instead** for anyone still active (decisions §766). **An admin can remove them anyway** (decisions §864): the dialog offers **Remove anyway** to an admin (not to a user-manager who is not one) for a person open records hold; it asks for a reason, kept on the audit trail, and a second factor (operation `user_delete_override`), and calls `POST /api/admin/users/:id/delete-override`. It passes the same records the erasure override passes and is refused by the same ones (`409 user_delete_override_blocked`): work still waiting on the person (an invoice assigned to them, an approval step, a workflow naming them) and a payment run of theirs that can still move money. The open records keep the deleted id, and that is the risk the admin accepts: segregation compares account ids, so if the same address is added again it is a new account that appears in none of those records' sets and could approve or pay what the old account prepared (keeping the id on re-add is the tracked fix, `docs/known-issues.md`). The dialog says so. The person cannot do this for themselves: their own leave refusal tells them to ask an admin. Where a list page can show a kind, the dialog also links to it, filtered with `held_by=<user id>` to the records of this workspace that the count counted, resolved by the same pass (`segregation_holds.open_record_ids`), so the list is exactly those records: **Show these invoices** (`/invoices`), **Show these exceptions** (`/exceptions`, every status), **Show these payment runs** (`/payments`, Runs tab), **Show these recurring templates** (`/recurring`), **Show these requisitions** (`/requisitions`), **Show these intake requests** (`/intake`) and **Show these workflows** (`/workflows`, the active definitions that name the person; decisions §820), **Show these goods receipts** (`/goods-receipts`) and **Show these inspections** (`/goods-receipts`, Inspections tab; decisions §843) and **Show these portal logins** (`/vendors/portal-logins`, every vendor's supplier-portal logins; decisions §847). Each list shows the filter as a chip that clears it. The filter is answered only to `user.manage` (403 otherwise) and reads only this workspace's database. The other kinds are stated with their count and are not linked yet (`docs/followups.md`; decisions §819).

**A delete is not a privacy erasure.** It ends the membership, or deletes the account when only this workspace uses it, and leaves what the workspace holds about the person: notifications sent to them, their name on chat messages, their assistant token counts, and the address on the `user.deleted` audit row, which the audit export shows beside their old rows until they are erased. An erasure request of theirs that was waiting on open records therefore stays open, with the same due date: **Admin > Privacy** shows it as **Still to be erased**, and **Try again** there erases what is left and closes it (decisions §876, `backend/docs/privacy.md`).

**What a workspace's records show of someone who has gone.** A workspace's rows name people by account id. The name and address shown beside a row are resolved only for an account that holds a membership in that workspace, in any state (`services/member_names`, decisions §734): a deactivated member is still named; a deleted member, and a person removed or erased from this workspace whose account other workspaces still use, are not, and their rows show the id alone. An erased account is also left off the member list, its total, every people picker, the access review and SCIM's user list (§738). "Erased" is `users.erased_at`, set by the erasure and nothing else, never the address: a switched-off member whose address has the tombstone shape stays on the roster, and no admin, SCIM, SSO, signup or invitation path accepts an address on `redacted.invalid` (§829). Its role grants go with the erasure, whether the account or only the membership is what goes, so a custom role nobody on the roster holds can be deleted: `DELETE /api/admin/roles/:id` counts holders as the roster does, and a grant left on a tombstone by an erasure from before this takes nothing and is removed with the role (§766).

**One account, several workspaces: nothing combines.** The roster and the access review of a workspace list the roles granted there. The last-admin rule counts admins by membership in that workspace, so an account that administers another workspace neither keeps this one administered nor can be removed as its last admin. Segregation of duties compares the acting account's id with rows in this workspace's own database (`uploaded_by_id`, `segregation_actor_ids`, the receipt and inspection recorders, an exception's raiser), so what the account did in another workspace neither refuses nor permits anything here, and leaving and re-joining a workspace does not shed what the account did in it (§736). Deleting a person whose account only this workspace uses deletes the account, so adding the same address again creates a new account with no history; that is why a delete or an erasure is refused while a record still open rests on the old id (above, §754). What that refusal does not reach is in `docs/known-issues.md`. Prefer deactivation for anyone with activity.

**Forced logout is not a lifecycle state.** A role change, a password reset and deactivation each drop the target's live sessions as a side effect. When you want *only* that — a stolen laptop, a shared credential you've just rotated — use **Sign out of this workspace** on the user's row in `/admin` (click, then **Confirm**; a toast reports how many sessions ended), which calls `POST /api/admin/users/:id/revoke-sessions` and ends the person's sessions in this workspace only: sessions the same account holds in another workspace are not this workspace's to end (decisions §698, §743) (`user.manage`, and the same out-rank guard as every other mutation). The action is not offered on your own row or on an inactive account, whose sessions deactivation already ended. Deactivating and reactivating to achieve it locks the user out for the duration and leaves a suspension in the audit trail that never happened. See [`authentication.md`](authentication.md) § Session management.

## Self-Service

Users can update their own profile via the sidebar profile popover:

- **Name**: Change display name
- **Password**: Change password (requires current password for verification). Every self-service change — this one, the forced first-login change at `/change-password`, and `PATCH /api/auth/me` — writes a PII-free `auth.password.changed` audit row (`{"via": "change_password" | "profile", "forced": bool}`; `forced` is true when it replaced a temporary password — only an account still carrying one from before the set-password links, or a CLI-provisioned tenant admin, has one)

Users cannot change their own email or roles.

## API Endpoints

### Admin Endpoints (require authentication)

| Method | Path | Description |
|---|---|---|
| GET | `/api/admin/users` | List all users in the organization (`user.manage`) |
| GET | `/api/admin/roles` | List all available roles — the picker `role_names` is chosen from (`user.manage`) |
| GET | `/api/admin/permissions` | The granular-permission catalog, key + label (`user.manage`) |
| POST | `/api/admin/users` | Create a user with no password and email them a set-password link; returns `set_password_link_expires_at`, never a credential (`user.manage`; at least one role, else `422 user_roles_required` — names that are not this workspace's roles count as none; `502` if the email fails, `503` with no tenant URL — nothing is created in any of these cases) |
| PATCH | `/api/admin/users/:id` | Update user name, email, roles or active status (`user.manage`). A field resent at its current value is not a change: it is not applied and not named in the `user.updated` audit row, which records each changed role list, active flag and address before and after. A `password` field is refused (`422 admin_password_field_removed`). `role_names` that leave the user (or a pending invitation) with no role are refused as on create (`422 user_roles_required`), so every member keeps a role. Removing the org's last active admin (demote or deactivate, self or not) is `409`, serialized on the organization row so two admins demoting each other cannot both pass |
| POST | `/api/admin/users/:id/reset-password` | Clear the password (the old one dies at once), revoke the user's sessions and email them a set-password link; returns `set_password_link_expires_at` and `sessions_revoked`, never a credential (`user.manage`, org-scoped, out-rank guarded, not self, audited `user.password_reset` with `delivery: set_password_link`; a failed email is a `502` that changes nothing) |
| POST | `/api/admin/users/:id/revoke-sessions` | Force-log-out a user without changing their account (`user.manage`, org-scoped, idempotent, audited) |
| DELETE | `/api/admin/users/:id` | Permanently delete a user (cannot delete yourself; never the last active admin — `409`; not while in-flight work is assigned to them or open records still name them — `409` with `references`, coded `user_delete_open_records` for the latter, §754) (`user.manage`). Audited `user.deleted` with the account's `email`, `role_names` and `was_active`, written before the delete commits: if the record cannot be written the delete is refused (`503`) |
| POST | `/api/admin/users/:id/delete-override` | An admin's delete past `user_delete_open_records` (admin only; `reason` 10–500 characters, trimmed; sensitive step-up `user_delete_override`). Refused `409 user_delete_override_blocked` (`params.blockers`) by work waiting on the person or a run of theirs that can still move money, the erasure override's rule (§859, §864). Audited `user.delete_override` (`reason`, `held_by`, `step_up`) beside `user.deleted` |
| POST | `/api/admin/users/bulk-delete` | The same delete per id, best-effort (`user.manage`). Each row's delete and its `user.deleted` record stand or fall together (a savepoint per row); per-row failure reasons: `not_found`, `self`, `forbidden`, `blocked` (still referenced; `references.open_records` when open records name them), `last_admin`, `audit_unavailable` |

**Pending invitations share these endpoints** (#614 Phase 3, decisions §703).
`GET /api/admin/users` lists them as rows in the same shape as members; `id`
is the invitation's. `PATCH` changes their typed name and roles (`is_active:
false` deactivates it on the roster; an address change runs the rename checks
and, for a free address, turns the row into that new account),
`reset-password` re-sends them (`sent: false` when an owner invitation went
within the hour, `409 invitation_needs_replacing` when the person can no longer
accept it, §986), `revoke-sessions` answers `revoked: 0`,
`DELETE` and bulk delete withdraw them (audited `user.updated`,
`user.invitation_resent`, `user.deleted`, as for a new account not yet
joined; the toast says "Withdrew N pending invitations"). `POST
/api/admin/users` with an address held by an account elsewhere writes one
(audited `user.invited`, as a new address is). For a member other workspaces share, `DELETE` and bulk delete
remove only this workspace's membership (`user.deleted` with `scope:
membership`) and end only this workspace's sessions.

`user.manage` defaults to `admin` only — identical to the four endpoints'
prior `require_roles(ROLE_ADMIN)` gate — but an org can grant it to a custom
role via the `/admin/roles` editor to split user administration out of full
`admin`. `POST`/`PATCH`/`DELETE /api/admin/roles` (defining what a role can
grant) stay admin-only; see [`authentication.md`](authentication.md) §
Granular permissions / segregation of duties.

A `user.manage` holder who is not an admin can grant `ap_clerk` and custom
roles within their own permissions, but never `admin`, `ap_manager` or `cfo`,
and cannot edit, reset, sign out or delete an account holding one of those
(`403`). Those three roles carry powers by name that no permission expresses
(the CFO payment-run sign-off, exception decisions), so only an admin hands
them out (decisions §661).

### Accepting an invitation (the invitee)

| Method | Path | Description |
|---|---|---|
| POST | `/api/auth/invitations/check` | `{token}` → the inviting workspace's name, for the signed-in account the invitation was sent to. Spends nothing |
| POST | `/api/auth/invitations/accept` | `{token}` → writes the membership with the invited roles and spends the invitation; returns the workspace's name and its sign-in page. Audited `user.invitation_accepted` in the workspace joined only |

Both need the invited account's own session (on any workspace it belongs to,
with the page's slug matching the session). Every unusable token (unknown,
expired, withdrawn, used, or sent to another address) is the same `410
invitation_invalid`. Rate-limited per IP.

### Self-Service Endpoints

| Method | Path | Description |
|---|---|---|
| GET | `/api/auth/me` | Get current user info |
| PATCH | `/api/auth/me` | Update own name or password. A password change needs `current_password`; that re-check is throttled per account (5/min, shared with the step-up) and a wrong one is audited `auth.mfa.step_up.failure` |
| POST | `/api/auth/legal-acceptance` | Accept the Terms / Privacy versions in force (`/me`'s `legal_acceptance_required`). Called by the web app's accept step and the mobile app's accept screen (decisions §497, §498) |
| GET | `/api/auth/sessions` | List your own live sessions (device / IP / method, current one marked) |
| DELETE | `/api/auth/sessions/:jti` | End one of your own sessions |
| POST | `/api/auth/sessions/revoke-others` | Sign out the caller's other sessions in this workspace; with `{"scope": "account"}`, in every workspace, for a session the account itself established (`403 account_proof_required` otherwise, decisions §721) |

### Request/Response Examples

**POST /api/admin/users** (Invite)

Request:
```json
{
  "email": "jane@acme.com",
  "full_name": "Jane Smith",
  "role_names": ["ap_manager", "ap_clerk"]
}
```

Response (201):
```json
{
  "id": "uuid",
  "email": "jane@acme.com",
  "full_name": "Jane Smith",
  "is_active": true,
  "roles": [
    { "id": "uuid", "name": "ap_manager", "description": "Review and approve invoices" },
    { "id": "uuid", "name": "ap_clerk", "description": "Enter and code invoices; prepare requisitions, intake and expenses" }
  ],
  "created_at": "2026-04-05T...",
  "set_password_link_expires_at": "2026-04-08T..."
}
```

**PATCH /api/auth/me** (Self-service password change)

Request:
```json
{
  "current_password": "old-password",
  "password": "new-password"
}
```

## Data Model

Users and roles are stored in the control-plane database (not per-tenant).

```
organizations
  |-- users (organization_id FK = the account's home workspace)
  |-- memberships (organization_id FK, user_id FK -> users)
        |-- user_roles (membership_id FK, role_id FK) --> roles
```

**Memberships (#614).** `memberships` records an account's place in a
workspace, unique per `(user_id, organization_id)`, so one person can belong to
several workspaces. Today every account has exactly one, in its home workspace
(`users.organization_id`): every path that creates an account (admin "add
user", SCIM, SSO/SAML JIT, tenant provisioning and so signup, the seed) writes
it in the same transaction through `services/memberships.py`, and migration
0169 backfilled the rest.

**Since Phase 2 the membership is what a person acts through**
([decisions.md](decisions.md) §698): roles are granted to a membership
(`user_roles(membership_id, role_id)`, migration 0170), a session names one
membership and gets that membership's roles and permissions only, and removing
someone from a workspace ends their membership there (`memberships.is_active`),
not their account. `users.is_active` is the account's own switch. Columns:
`is_active`, `accepted_at` (when it came into force), `invited_by_id` (the
admin who added the person, on the "add user" path only). Deleting an account
deletes its memberships, and deleting a membership deletes its role grants.

### User Fields

| Field | Type | Description |
|---|---|---|
| id | UUID | Primary key |
| email | String | Unique across all orgs, case-insensitively — stored lower-cased (`utils/emails.normalize_email`) |
| full_name | String | Display name |
| hashed_password | String | Bcrypt hash (nullable for SSO-only users) |
| is_active | Boolean | Account status |
| must_change_password | Boolean | Forces a password change on next login (set when an admin creates or resets a password; never on self-service signup, which sends a set-password link — decisions §283) |
| sso_provider | String | OIDC provider label (`okta`, `entra`, `oidc`) — set on first SSO login |
| sso_provider_id | String | Provider's `sub` claim — durable identifier for the user across email changes |
| mfa_secret | String | Base32-encoded TOTP secret. Populated during enrollment, "active" once `mfa_enabled` flips true. |
| mfa_enabled | Boolean | True after the user verifies a TOTP code during enrollment |
| mfa_enrolled_at | Timestamp | When `mfa_enabled` flipped true (audit + reporting) |
| organization_id | UUID | FK to organizations |
| created_at | Timestamp | Account creation time |

## Authentication

- **Method**: JWT Bearer tokens
- **Login**: `POST /api/auth/login` with email + password
- **Token lifetime**: 30 minutes of inactivity (`FEOH_ACCESS_TOKEN_EXPIRE_MINUTES`); an active session renews, up to 12 hours after sign-in (`FEOH_SESSION_ABSOLUTE_MAX_MINUTES`) — `docs/authentication.md` § Session renewal
- **Token revocation**: Redis-backed blocklist (tokens are blocklisted on logout)
- **Phone device session**: the mobile app stays signed in for weeks on a device credential; an admin can turn it off for the workspace or shorten its limits in Organization → Security — `docs/authentication.md` § The phone's device session (decisions §818)
- **Password hashing**: Bcrypt

## Users managed by an IdP (SCIM)

An org on a plan with SCIM can let its IdP (Okta, Entra, Authentik) create,
rename and deprovision users and map IdP groups onto roles —
[`authentication.md` § SCIM 2.0](authentication.md#scim-20-user-provisioning-from-okta--entra).
Those writes follow the admin rules above:

- **They are on the trail.** `user.created` / `user.updated` with
  `via: "scim"`, the same before-and-after shape as an admin edit, and a null
  actor (the IdP's token is not a user).
- **A deprovision signs the person out** — every session in THIS workspace
  revoked, as an admin deactivation does. It ends the membership here only:
  never the account, and never the person's membership or sessions in another
  workspace (#614 Phase 3).
- **The IdP never adds an existing account.** A `POST /Users` whose `userName`
  already has an account with no membership here is `409 uniqueness`; an admin
  invites the person instead (decisions §703). An account other workspaces
  share keeps its name, address and `externalId` whatever the IdP sends; only
  `active` applies.
- **The IdP cannot remove the last active admin.** A deprovision of that user,
  or a group change that would take `admin` from them, is refused with a SCIM
  `400 mutability` the IdP shows its admin, and audited. Make someone else an
  admin here first.
