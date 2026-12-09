// The sections of the guide `workspace-ownership` (its id, title and summary are in ../setup.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Who the owner is',
		blocks: [
			{
				type: 'p',
				text: 'Every workspace has one [[workspace-owner|owner]], the person it belongs to: whoever signed up for it, or the client an accounting firm created it for. On the {ui:nav.users} tab of [[page:/admin?tab=users]], the owner’s row is marked {ui:admin.users.owner}.'
			},
			{
				type: 'list',
				items: [
					'Nobody else can deactivate or remove the owner, change their sign-in email address, reset their password, end their sessions or take away their admin role. The owner can give up their own admin role.',
					'Only the owner can close the workspace.',
					'Being the owner is not a role. It adds no powers in the app beyond these, and it does not change the owner’s roles.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'If an accounting firm set up your workspace, check who its owner is. When the firm named you, a notice at the top of every page asks you to confirm that the workspace is yours: click {ui:org.ownerConfirm.action}. Until you do, you do not count as one of the workspace’s own admins.'
			}
		]
	},
	{
		heading: 'Hand ownership to someone else',
		blocks: [
			{
				type: 'steps',
				items: [
					'As the owner, open [[page:/admin?tab=users]] and open the row of the person who should own the workspace. They must be an active member.',
					'Under {ui:admin.users.ownership.legend}, click {ui:admin.users.ownership.transfer}, read the confirmation and confirm it with your password or a second factor.'
				]
			},
			{
				type: 'p',
				text: 'Roles do not change: the new owner is not made an admin, and you keep the roles you have. Give them the admin role first if they will need it. A person whose roles are on hold must be confirmed before they can become the owner.'
			}
		]
	},
	{
		heading: 'When nobody can act as admin',
		blocks: [
			{
				type: 'p',
				text: 'If a workspace is left with no admin of its own, for example because the last one left or an accounting firm stopped managing it, everyone sees a notice at the top of each page saying who can fix it. The owner always can.'
			},
			{
				type: 'steps',
				items: [
					'As the owner, click {ui:org.noAdmin.restore} in the notice and confirm it is you.',
					'Open the link FeohLedger emails to your own address. It works once, for 30 minutes, and must be opened while you are signed in to that workspace.',
					'You are given the admin role. The workspace’s other user managers are told.'
				]
			}
		]
	},
	{
		heading: 'When the owner has left: claim ownership',
		blocks: [
			{
				type: 'p',
				text: 'If the owner has left and no longer answers, one of the workspace’s own admins can make an [[ownership-claim]]: open the owner’s row on the {ui:nav.users} tab, click {ui:admin.users.claim.action} and confirm it is you. Only one claim can run at a time.'
			},
			{
				type: 'list',
				items: [
					'The owner is emailed at once and every day, and sees a notice at the top of every page with {ui:admin.users.claim.cancel}. The workspace’s other admins are emailed once.',
					'If nobody cancels, ownership moves to you after 14 days, or after 24 hours when the workspace has no owner, or its owner is not one of its own admins.',
					'You can take your claim back with {ui:admin.users.claim.withdraw}.',
					'After the owner cancels, a new claim has to wait 7 days (24 hours if the cancelled claim had the 24-hour wait). There is no limit on how often the owner can cancel, so an owner who answers keeps the workspace.'
				]
			}
		]
	},
	{
		heading: 'Back a claim so it cannot be cancelled',
		blocks: [
			{
				type: 'p',
				text: 'A claim the owner can simply cancel cannot settle a real disagreement. Under {ui:admin.users.claim.backTitle}, a claim can be backed by evidence from outside the two of you. A backed claim cannot be cancelled, and ownership moves 14 days after it is backed.'
			},
			{
				type: 'list',
				items: [
					'**By the owner’s email domain.** When the owner signs in with an address on a company domain (not a public mail provider), the panel shows a TXT record. Publish it in that domain’s DNS and click {ui:admin.users.claim.domainCheck}. The record is read again before ownership moves, so leave it in place. While the claim runs, the owner’s approval and payment roles are on hold.',
					'**By the workspace’s own admins.** Each of the others opens the claim on the {ui:nav.users} tab and clicks {ui:admin.users.claim.cosign}. It is backed once a majority of the workspace’s own admins other than the owner, and at least two people (you count), have signed. A signature cannot be taken back.'
				]
			},
			{
				type: 'p',
				text: 'While a backed claim runs, the owner cannot transfer ownership, and nobody else can remove or demote you or the admins who co-signed. The owner keeps their access and sees who backed the claim and how. If your identity provider deactivates the owner, their cancel no longer stops a claim either.'
			}
		]
	},
	{
		heading: 'Ask FeohLedger support to decide',
		blocks: [
			{
				type: 'p',
				text: 'If neither backing is possible, for example the owner uses a personal email address and you are the only other admin, use {ui:admin.users.dispute.title} under your claim.'
			},
			{
				type: 'steps',
				items: [
					'Explain why you speak for the business and click {ui:admin.users.dispute.file}. The owner is emailed that you asked.',
					'Attach documents that support it, such as incorporation papers: up to five PDF, PNG or JPEG files of 10 MB each.',
					'Support decides within 5 business days, in the app. You and the owner are both told the decision and the reason. Nothing changes until then, and you can withdraw the request.'
				]
			},
			{
				type: 'note',
				tone: 'role',
				text: 'A claim can be made by the workspace’s own active admins: not the owner, and not admins an accounting firm’s team added until the workspace has confirmed them as its own.'
			}
		]
	}
];

export default sections;
