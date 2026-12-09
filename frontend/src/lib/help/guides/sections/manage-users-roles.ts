// The sections of the guide `manage-users-roles` (its id, title and summary are in ../setup.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Invite a user',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/admin?tab=users]] under {ui:nav.group.settings} and click {ui:admin.usersRoles.inviteUser}.',
					'Enter their {ui:admin.users.field.fullName} and {ui:admin.users.field.email}, and tick one or more roles.',
					'Click {ui:admin.users.modal.invite.create}. The person is emailed a link to choose their own password; nobody else ever sees it.',
					'The link works once and expires after a few days. If it expires or never arrives, open the user and use {ui:admin.users.reset.action} to send a new one.'
				]
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Administrators manage users. Your organization can also give the user-management permission to a custom role, which then sees the {ui:nav.users} tab too. Only administrators can create or edit roles.'
			}
		]
	},
	{
		heading: 'Know what each system role can do',
		blocks: [
			{
				type: 'p',
				text: 'There are four built-in [[role|roles]]. A person can hold more than one, and gets everything each of them allows.'
			},
			{
				type: 'diagram',
				id: 'roles-overview',
				caption:
					'What each built-in role is mainly for. The sensitive steps (approving, paying, changing bank details) sit with the roles that do not prepare the work, which is [[segregation-of-duties]] built into the defaults.'
			},
			{
				type: 'list',
				items: [
					'Admin: everything, including users, roles, organization settings, workflows and every sensitive permission.',
					'AP Manager: approves invoices, approves and executes payment runs, manages vendors, approves vendor bank changes and works the exception queue. Voiding a payment is not included by default.',
					'CFO: approves invoices, including those above the CFO thresholds, approves, executes and voids payments, and sees the finance dashboards and governance pages.',
					'AP Clerk: enters and prepares invoices (upload, create, import open invoices, correct and code them, submit for review) and sees the work around them. A clerk can change an invoice only until it is submitted, can never approve or pay, and holds none of the sensitive permissions.'
				]
			},
			{
				type: 'p',
				text: 'System roles cannot be edited or deleted. When you change someone’s roles, they are signed out everywhere so the new access takes effect at once.'
			}
		]
	},
	{
		heading: 'Split sensitive duties with a custom role',
		blocks: [
			{
				type: 'p',
				text: 'Some duties should never sit with one person. For example, the person who approves a change to a vendor’s bank account should not also be the person who sends the money. A custom role lets you grant just the [[permission|permissions]] you choose, so you can split those duties between people. This is [[segregation-of-duties]].'
			},
			{
				type: 'steps',
				items: [
					'Open [[page:/admin?tab=roles]] and click {ui:admin.usersRoles.createRole}.',
					'Give the role a {ui:admin.roles.field.name} and an optional {ui:admin.roles.field.description}.',
					'Tick the {ui:admin.roles.field.permissions} it grants: approve invoices, approve payment runs, execute payment runs, void payments, approve vendor bank or tax changes, block vendor payments, manage vendors, or manage users and roles.',
					'Click {ui:admin.roles.modal.create.create}, then assign the role to people on the {ui:nav.users} tab.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'A custom role with no permissions ticked grants no access. It is only a label. A role’s name cannot be changed later, but its description and permissions can.'
			}
		]
	},
	{
		heading: 'People who sign in through SSO',
		blocks: [
			{
				type: 'p',
				text: 'If your organization uses single sign-on, a person’s first sign-in through your identity provider creates their account automatically, as an AP Clerk. Give them more access here when they need it. You can limit which email domains may create accounts this way in the organization’s {ui:orgSso.title} settings. See [[guide:configure-organization|Configure your organization]].'
			},
			{
				type: 'p',
				text: 'If your identity provider also creates and deactivates users for you automatically, those changes show up in this list as well.'
			}
		]
	},
	{
		heading: 'When someone leaves or changes jobs',
		blocks: [
			{
				type: 'steps',
				items: [
					'Find the person on the {ui:nav.users} tab.',
					'Click {ui:admin.users.row.deactivate} on their row: it takes effect at once, with no confirm step. They are signed out and can no longer sign in by any method, including SSO.',
					'If they only changed jobs, open their row and change their roles instead.'
				]
			},
			{
				type: 'p',
				text: 'Prefer deactivating to deleting. A deactivated account keeps its history in the [[audit-trail]] and can be reactivated later. {ui:admin.users.row.delete} is for accounts created by mistake, and it is refused while the person still has open invoices, pending approvals or active workflows.'
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'Every quarter or so, admins and CFOs should check [[page:/admin/access-review]] for people whose elevated access has gone unused. See [[guide:audit-and-compliance|Audit and compliance]].'
			}
		]
	},
	{
		heading: 'When the owner has left: claim ownership',
		blocks: [
			{
				type: 'p',
				text: 'Every workspace has one owner, whom nobody else can remove. If the owner has left and no longer answers, one of the workspace’s own admins can claim ownership: open the owner’s row on the {ui:nav.users} tab and click {ui:admin.users.claim.action}. The owner is emailed at once and every day, and can cancel the claim. If nobody cancels it, ownership moves to you after 14 days.'
			},
			{
				type: 'p',
				text: 'A claim the owner could simply cancel cannot settle a real disagreement, so a claim can be backed by evidence from outside the two of you. A backed claim cannot be cancelled, and ownership moves 14 days after it is backed.'
			},
			{
				type: 'list',
				items: [
					'By the owner’s email domain: when the owner signs in on a company domain, publish the TXT record shown under {ui:admin.users.claim.backTitle} in that domain’s DNS and click {ui:admin.users.claim.domainCheck}. The record is read again before ownership moves, so leave it in place. While the claim runs, the owner’s approval and payment roles are on hold.',
					'By the workspace’s own admins: each of them clicks {ui:admin.users.claim.cosign} on the claim. A majority of the workspace’s own admins other than the owner, and at least two people (you count), back it.'
				]
			},
			{
				type: 'p',
				text: 'While a backed claim runs, the owner cannot transfer ownership to someone else, and nobody else can remove or demote you or the admins who co-signed. The owner keeps access and sees who backed the claim and how. If your identity provider deactivates the owner, their cancel no longer stops a claim either.'
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'If neither backing is possible, for example the owner uses a personal email address and you are the only admin, use {ui:admin.users.dispute.title} under your claim. Explain why you speak for the business and attach documents such as incorporation papers; FeohLedger support decides within 5 business days and tells you and the owner why.'
			}
		]
	},
	{
		heading: 'Sign someone out without removing access',
		blocks: [
			{
				type: 'p',
				text: 'When a laptop is lost or a shared password has just been changed, you can end every session a person holds and leave their account as it is. They keep their roles and can sign straight back in.'
			},
			{
				type: 'steps',
				items: [
					'Find the person on the {ui:nav.users} tab.',
					'Click {ui:admin.users.row.revokeSessions}, then {ui:admin.users.row.confirm}. A message says how many sessions were ended.'
				]
			},
			{
				type: 'p',
				text: 'Deactivating, resetting a password and changing roles already sign the person out, so you only need this when nothing else about the account should change. The sign-out is recorded in the [[audit-trail]].'
			}
		]
	}
];

export default sections;
