// The sections of the guide `getting-around` (its id, title and summary are in ../start.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Use the sidebar',
		blocks: [
			{
				type: 'p',
				text: 'The sidebar on the left is how you move between pages. It only shows what your role can open, so two colleagues can see different sidebars. That is deliberate: a page you cannot use is hidden rather than left as a dead end.'
			},
			{
				type: 'diagram',
				id: 'roles-overview',
				caption:
					'The four built-in [[role|roles]]. Your sidebar shows the pages your roles can open, so it follows from which of these you hold.'
			},
			{
				type: 'list',
				items: [
					'The busiest pages have their own row: [[page:/]], [[page:/invoices]], [[page:/payments]], [[page:/vendors]], [[page:/vendors/screening]], [[page:/vendors/change-requests]] and [[page:/exceptions]].',
					'Everything else is folded into a group row: {ui:nav.group.procurement}, {ui:nav.group.treasury}, {ui:nav.group.insights}, {ui:nav.group.automation}, {ui:nav.group.governance} and {ui:nav.group.settings}. Clicking a group opens its first page you can see.',
					'Inside a group, the pages appear as section tabs across the top of the page. When the tabs do not fit, the rest sit behind {ui:shell.sectionMore}.',
					'Click {ui:shell.collapse} at the bottom of the sidebar to shrink it to icons and give the page more room. Hover an icon to see its name; click the arrow again to expand it.'
				]
			}
		]
	},
	{
		heading: 'Pick an entity, if your organization has several',
		blocks: [
			{
				type: 'p',
				text: 'If your organization runs more than one legal [[entity]] (for example, subsidiaries in different countries), an entity switcher appears under the logo. With a single entity it stays hidden, because there is nothing to choose.'
			},
			{
				type: 'list',
				items: [
					'{ui:entity.all} shows the consolidated view across every entity.',
					'Choosing one entity reloads the page and narrows lists, totals and reports to that entity. New records you create are filed under it.',
					'Your choice is remembered in this browser, so check the switcher if numbers look smaller than you expect.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'Only an admin can add or retire entities, on [[page:/admin/entities]]. A retired entity disappears from the switcher.'
			}
		]
	},
	{
		heading: 'Keep up with notifications',
		blocks: [
			{
				type: 'p',
				text: 'The bell next to the logo shows a badge with your unread count. Click it to see your six most recent notifications.'
			},
			{
				type: 'list',
				items: [
					'Click a notification about an invoice to open that invoice directly.',
					'{ui:notifications.markAllRead} clears the badge.',
					'**View all** opens the full [[page:/notifications|notifications page]], where you can page back through older items.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'You choose which events reach you, in the app and by email, under {ui:profile.notifications.heading} on [[page:/profile|Profile & Security]].'
			}
		]
	},
	{
		heading: 'Your profile menu',
		blocks: [
			{
				type: 'p',
				text: 'Your name sits at the bottom of the sidebar. Click it to open the profile menu.'
			},
			{
				type: 'list',
				items: [
					'{ui:shell.profileAndSecurity} is where you change your name, password and display {ui:profile.language.heading}, set up {ui:profile.mfa.heading} and {ui:profile.passkeys.heading}, see your {ui:profile.sessions.heading}, hand your approvals to a colleague while you are {ui:profile.delegation.heading}, and choose your notifications. See [[guide:secure-your-account|Secure your account]].',
					'{ui:shell.legalAndPrivacy} opens the published privacy policy, terms and related documents.',
					'**Help** opens this help centre.',
					'{ui:shell.logOut} ends your session on this device.'
				]
			}
		]
	},
	{
		heading: 'Bookmark and share links, and work on the go',
		blocks: [
			{
				type: 'p',
				text: 'Most lists keep their filters, sort order and selected record in the page address. Bookmark a filtered view you use every day, or paste the link to a colleague so they land on exactly the same invoice or list. They still only see what their own role allows.'
			},
			{
				type: 'p',
				text: 'The FeohLedger mobile app is for work away from your desk. Its tabs are Home, Invoices, Approvals (invoices waiting for you, and the exception queue), Pay (the payment queue, runs and history) and More (vendors, contracts and other pages your role can use); a tab your role cannot use is left out. Setup, configuration and most reporting stay on the web.'
			},
			{
				type: 'p',
				text: 'The Android app is installed from the [[page:/download|download page]] on the FeohLedger website until it is listed on Google Play, and it tells you when a newer version is out. The iPhone app is coming to the App Store.'
			}
		]
	},
	{
		heading: 'If you work in more than one workspace',
		blocks: [
			{
				type: 'p',
				text: 'Everything above happens inside one workspace, the one whose address you signed in at. If you also belong to other workspaces, such as a bookkeeper serving several clients, each has its own address and sign-in, and your roles can differ in each. See [[guide:work-in-several-workspaces|Work in more than one workspace]].'
			}
		]
	}
];

export default sections;
