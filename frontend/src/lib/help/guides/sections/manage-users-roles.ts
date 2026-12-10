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
				type: 'p',
				text: 'If the address already has a FeohLedger account in another workspace, the same steps send that person an invitation instead, and nothing is granted until they accept it while signed in. Until then their row reads {ui:admin.users.statusInvited}, with when the link expires. You can change the roles it will grant, send it again, or remove the row to withdraw it. You see nothing about their other workspaces, and their roles there never carry over. See [[guide:work-in-several-workspaces|Work in more than one workspace]].'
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
				text: 'System roles cannot be edited or deleted. When you change someone’s roles, their sessions in this workspace are ended so the new access takes effect at once. If they also work in another workspace, they stay signed in there.'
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
				text: 'If your organization uses single sign-on, a person’s first sign-in through your identity provider creates their account automatically, as an AP Clerk. An address that already has an account in another workspace is not added this way: invite it as above. Give them more access here when they need it. You can limit which email domains may create accounts this way in the organization’s {ui:orgSso.title} settings. See [[guide:configure-organization|Configure your organization]].'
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
				text: 'Prefer deactivating to removing. A deactivated person keeps their history in the [[audit-trail]] and can be reactivated later. {ui:admin.users.row.remove} takes them out of this workspace and ends their sessions here; if this is the only workspace their account belongs to, the account is deleted, otherwise they keep signing in to their other workspaces. Neither applies to the workspace’s [[workspace-owner|owner]].'
			},
			{
				type: 'p',
				text: 'Removing is refused while open records still rest on the person: an invoice they entered, changed or approved that is not yet paid, a delivery or inspection they recorded, an approval waiting on them, a payment run they created that is not finished, and similar work in progress. The check that stops someone approving their own work needs their account to stay as it is until those records are settled. The screen lists what is open, each with a count, and offers {ui:admin.users.notRemoved.deactivate}: deactivating ends their access at once and keeps everything else in place. Remove them once the list is clear. The workspace’s last active admin cannot be removed or deactivated until someone else is an admin.'
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'Every quarter or so, admins and CFOs should check [[page:/admin/access-review]] for people whose elevated access has gone unused. See [[guide:audit-and-compliance|Audit and compliance]].'
			}
		]
	},
	{
		heading: 'The workspace owner',
		blocks: [
			{
				type: 'p',
				text: 'One person on the list is marked {ui:admin.users.owner}: the person the workspace belongs to. Nobody else can deactivate or remove them, change their email address, reset their password or take away their admin role. The owner hands ownership on from the other person’s row, and if the owner has left, one of the workspace’s own admins can claim ownership. See [[guide:workspace-ownership|Workspace ownership]].'
			},
			{
				type: 'p',
				text: 'If an accounting firm helps run your workspace, some admins may be marked {ui:admin.users.dependentAdmin}: confirm the ones who are your own people with {ui:admin.users.row.confirmIndependent}. See [[guide:accounting-firms|Accounting firms and their clients]].'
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
