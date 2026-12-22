// The sections of the guide `work-in-several-workspaces` (its id, title and summary are in ../setup.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'What a workspace is',
		blocks: [
			{
				type: 'p',
				text: 'A workspace is one company’s FeohLedger: its invoices, vendors, payments, settings and people, kept apart from every other company’s. In the settings and the glossary it is also called your [[organization]]. Each workspace has its own web address, such as a company name followed by the FeohLedger domain, and that is where you sign in to it.'
			},
			{
				type: 'p',
				text: 'Your email address is one FeohLedger account, and that account can belong to more than one workspace, through a [[membership]] in each. A bookkeeper can work in each client’s workspace, and someone at two companies that keep separate books can have both, all with the same sign-in.'
			}
		]
	},
	{
		heading: 'Roles are per workspace',
		blocks: [
			{
				type: 'list',
				items: [
					'Your [[role|roles]] are set separately in each workspace. You can be an admin in one and an AP clerk in another, and being an admin in one gives you nothing in the other.',
					'Each workspace’s own sign-in rules apply when you sign in there, such as single sign-on or a required second factor.',
					'If an admin of one workspace deactivates you or removes you from it, only your access there ends. You keep signing in to your other workspaces as before.'
				]
			}
		]
	},
	{
		heading: 'Sign in and move between workspaces',
		blocks: [
			{
				type: 'list',
				items: [
					'Sign in on the page of the workspace you want to work in. Bookmark each workspace’s address.',
					'A signed-in session works in one workspace only, with your roles there. To work in another workspace you sign in to it, on its own page.',
					'When your account belongs to more than one workspace, the sidebar names the one you are in, above the word {ui:workspaces.hint}. Select it to see {ui:workspaces.heading} and follow a link to another. The link opens that workspace’s own sign-in page; if that browser is already signed in there, you go straight in.',
					'The same list is on your profile, under {ui:shell.profileAndSecurity}, with your roles in the workspace you are in and {ui:workspaces.card.open} beside each of the others.',
					'The list can leave a workspace out. If you signed in through your company’s single sign-on, it shows only that workspace. {ui:workspaces.lookup} sends every workspace your address belongs to, to your mailbox.',
					'Because each workspace has its own address, you can keep several open side by side in separate browser tabs. Signing out of one does not sign you out of the others.',
					'Signing in on the page of a workspace you do not belong to is refused, with a link to a workspace you do belong to.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'Forgotten a workspace’s address? The **Sign in** link on the FeohLedger website asks for your workspace address; below it, **Forgot your workspace address?** takes your email address and emails your sign-in page to you. For privacy it gives the same answer whether or not the address has an account.'
			}
		]
	},
	{
		heading: 'Accept an invitation to another workspace',
		blocks: [
			{
				type: 'p',
				text: 'When an admin adds your address to their workspace and you already have an account, you are sent an invitation instead of a new account. Nothing is granted until you accept it, and no admin, identity provider or accounting firm can add your existing account to a workspace without you.'
			},
			{
				type: 'steps',
				items: [
					'Open the link in the invitation email. It takes you to a workspace you already belong to; sign in there if you are asked to.',
					'The page names the workspace that invites you, who invited you and the roles you will have there. Click {ui:org.invitation.accept}, or {ui:org.invitation.decline} if you do not want to join.',
					'Once you have joined, click the button to go to the new workspace, and sign in on its own page.'
				]
			},
			{
				type: 'p',
				text: 'The link works once and expires after a few days. If it has expired, or it was sent to an address you do not sign in with, ask whoever invited you to send a new one.'
			}
		]
	},
	{
		heading: 'Create another workspace with the same account',
		blocks: [
			{
				type: 'p',
				text: 'If you sign up for a new workspace with an address that already has an account, the verification link asks you to sign in to your existing account first. Then click {ui:org.signupContinue.create}: you become the new workspace’s admin and its [[workspace-owner|owner]], and you sign in to it on its own page.'
			}
		]
	},
	{
		heading: 'Leave a workspace',
		blocks: [
			{
				type: 'p',
				text: 'Open {ui:shell.profileAndSecurity} in that workspace and select {ui:profile.leave.button} under {ui:profile.leave.heading}. That ends your access and your sessions there only; your account and your other workspaces stay as they are. You cannot leave a workspace you own (hand ownership to another admin first), one where you are the last active admin, or the only workspace your account belongs to. An admin can also remove you on the workspace’s {ui:nav.users} tab; if it was the only workspace your account belonged to, the account is then deleted.'
			},
			{
				type: 'p',
				text: 'When you leave, invoices waiting for your approval and your approver seats in workflows go to the [[workspace-owner|owner]] of that workspace. If the owner cannot take them all, for example because they entered one of the invoices, you stay until an admin reassigns them. The same happens when an admin erases your data under {ui:nav.privacy}, and in each of your workspaces when you delete your account.'
			}
		]
	},
	{
		heading: 'For admins: adding someone who already uses FeohLedger',
		blocks: [
			{
				type: 'p',
				text: 'Add them on the {ui:nav.users} tab exactly as you would anyone else. If the address already has an account in another workspace, FeohLedger sends them an invitation, and their row reads {ui:admin.users.statusInvited} until they accept. You see nothing about their other workspaces, and their roles elsewhere never carry over. See [[guide:manage-users-roles|Manage users and roles]].'
			}
		]
	}
];

export default sections;
