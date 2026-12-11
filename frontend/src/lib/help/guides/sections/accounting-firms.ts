// The sections of the guide `accounting-firms` (its id, title and summary are in ../setup.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'How it works',
		blocks: [
			{
				type: 'p',
				text: 'A bookkeeping or accounting firm (a [[partner]]) runs its own FeohLedger workspace, and each client has a workspace of their own. The client owns their workspace and its books. The firm’s people work in it through a [[membership]] there, with the role the firm chose, signing in on the client’s own page. See [[guide:work-in-several-workspaces|Work in more than one workspace]].'
			},
			{
				type: 'steps',
				items: [
					'In your firm’s workspace, an admin opens [[page:/organization]] and turns on {ui:org.partnerAccess.heading}. It asks for a code from your authenticator app or a passkey, so set up a second factor first.',
					'That adds [[page:/admin/partner]] under {ui:nav.group.settings}, where you manage your client workspaces.'
				]
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Only admins can turn partner access on and use {ui:nav.partner}. To turn partner access off, contact support. A workspace that a partner created or manages cannot become a partner itself.'
			}
		]
	},
	{
		heading: 'Create a workspace for a client',
		blocks: [
			{
				type: 'steps',
				items: [
					'On [[page:/admin/partner]], click {ui:admin.partner.createChild}.',
					'Enter the client’s company name and the workspace address, and the name and email address of the client’s owner.',
					'Click {ui:admin.partner.provision.create}. The first time, you also confirm with a code from your authenticator app or a passkey.'
				]
			},
			{
				type: 'p',
				text: 'The client’s owner is emailed a link to set their password and becomes the workspace’s first admin and its [[workspace-owner|owner]]. If their address already has a FeohLedger account, they get an invitation instead, and you hold the workspace for them until they accept. The owner must be the client’s person, not someone from your firm. Your firm never holds a password for a client.'
			},
			{
				type: 'p',
				text: 'A new partner can create a small number of client workspaces at first; contact support to raise the limit. If a client workspace has no owner yet, its row offers {ui:admin.partner.row.nameOwner}, and if the owner’s link has expired, {ui:admin.partner.row.resendOwner}.'
			}
		]
	},
	{
		heading: 'Manage a client’s existing workspace',
		blocks: [
			{
				type: 'steps',
				items: [
					'The client’s admin opens {ui:org.partnerLink.heading} in their own organization settings, enters your workspace address and generates a link code. Only your workspace can use it, and it expires after a short time.',
					'On [[page:/admin/partner]], click {ui:admin.partner.attachChild}, paste the code and click {ui:admin.partner.attach.attach}.'
				]
			},
			{
				type: 'p',
				text: 'The client’s admins are told, and their settings show that you manage the workspace. Linking a workspace does not count toward your limit.'
			}
		]
	},
	{
		heading: 'Give your team access to a client',
		blocks: [
			{
				type: 'steps',
				items: [
					'On [[page:/admin/partner]], click {ui:admin.partner.row.addMember} on the client’s row.',
					'Choose the person from your firm and the role they will have in that client’s workspace, and click {ui:admin.partner.member.send}.',
					'They get an invitation by email and join when they accept it while signed in. The invitation waits under {ui:admin.partner.invitations.title}, where you can re-send or withdraw it.'
				]
			},
			{
				type: 'list',
				items: [
					'In a workspace your firm created, you can give your people any role.',
					'In a workspace you linked by code, your people join as AP clerks. The client’s own admin decides whether they get more.'
				]
			}
		]
	},
	{
		heading: 'When someone leaves your firm, or you stop managing a client',
		blocks: [
			{
				type: 'p',
				text: 'Removing or deactivating a person in your firm’s workspace ends their access to every client workspace they reached through the firm, at once. {ui:admin.partner.row.detach} on a client’s row stops managing that client: everyone from your firm loses access there, and pending invitations are withdrawn. Before you confirm, it lists who will lose access. The client keeps all their data and their own people.'
			}
		]
	},
	{
		heading: 'For the client: what you see',
		blocks: [
			{
				type: 'list',
				items: [
					'If the firm named you as owner, a notice asks you to confirm the workspace is yours: click {ui:org.ownerConfirm.action}.',
					'On the {ui:nav.users} tab, admins the firm’s team added are marked {ui:admin.users.dependentAdmin}. The owner, or one of your own admins, clicks {ui:admin.users.row.confirmIndependent} to count them as one of yours.',
					'When someone from the firm leaves, the people they added keep their accounts, but their approval and payment roles are on hold until you click {ui:admin.users.row.confirmHeld} on their row.',
					'Settings that person last changed, such as single sign-on, provider credentials, webhooks, custom domains or email intake, are switched off until you confirm or discard each one on [[page:/organization/suspended-config|the suspended settings page]]. Admins see a notice with the count. Payments and sends to the accounting system that need a paused credential wait until it is confirmed, so do not leave them for long.',
					'If the workspace is left with no admin of your own, a notice says so, and the owner can restore their admin access. See [[guide:workspace-ownership|Workspace ownership]].'
				]
			}
		]
	}
];

export default sections;
