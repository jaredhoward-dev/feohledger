// The sections of the guide `secure-your-account` (its id, title and summary are in ../setup.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Find your security settings',
		blocks: [
			{
				type: 'p',
				text: 'Click your name at the bottom of the sidebar and choose {ui:shell.profileAndSecurity}. The page has a section list on the left: {ui:profile.account.heading}, {ui:profile.password.heading}, {ui:profile.mfa.heading}, {ui:profile.passkeys.heading}, {ui:profile.sessions.heading}, {ui:profile.notifications.heading} and {ui:profile.language.heading}.'
			},
			{
				type: 'p',
				text: 'You can change your own name here, and your email address: we send a link to the new address, and nothing changes until you open it and confirm. If the page says your address or name is managed for you, ask your administrator. Only an administrator can change your roles.'
			}
		]
	},
	{
		heading: 'Change your password',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/profile|your profile]] and choose {ui:profile.password.heading}.',
					'Enter your {ui:profile.password.current}, then your {ui:profile.password.new} twice.',
					'Click {ui:profile.password.submit}.'
				]
			},
			{
				type: 'p',
				text: 'A password must be at least 12 characters and include an uppercase letter, a lowercase letter and a digit. Changing it signs you out on every other device, but keeps you signed in where you made the change. That is deliberate: people usually change a password because they think someone else has it.'
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'If your organization signs in through single sign-on, you may have no password here at all, or one that is not used to sign in. Your identity provider controls your sign-in instead.'
			}
		]
	},
	{
		heading: 'Turn on two-factor authentication or add a passkey',
		blocks: [
			{
				type: 'p',
				text: 'A second factor means a stolen password alone cannot get into your account. You can use an authenticator app, a passkey (Touch ID, Face ID, Windows Hello or a hardware security key), or both.'
			},
			{
				type: 'steps',
				items: [
					'Choose {ui:profile.mfa.heading} and click {ui:profile.mfa.setUp}.',
					'Scan the QR code with your authenticator app. If you cannot scan, open {ui:profile.mfa.manualSecret} and type the secret in.',
					'Enter the 6-digit code the app shows and click {ui:profile.mfa.verifyAndEnable}.',
					'To add a passkey, choose {ui:profile.passkeys.heading}, give it a name if you like, and click {ui:profile.passkeys.add}. Your browser or device asks you to confirm.'
				]
			},
			{
				type: 'p',
				text: 'At sign-in you then confirm with your passkey or a code from your app. If you lose access to your authenticator, the sign-in screen can email a one-time code to your account address instead.'
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'If any workspace you belong to requires two-factor authentication, you are asked to enroll at sign-in, whichever of your workspaces you are signing in to, and it cannot be turned off while that rule stands. In the workspace that set the rule, {ui:profile.mfa.heading} shows no option to turn it off; in your other workspaces the option is refused with a message saying a workspace you belong to requires it. The rule is set by that workspace\'s administrator.'
			}
		]
	},
	{
		heading: 'Why the app asks you to confirm it is you',
		blocks: [
			{
				type: 'p',
				text: 'Some changes ask you to prove again that you are the account holder before they go through. This is called a [[step-up]]. It protects you if someone gets hold of a signed-in browser: they still cannot quietly swap your security settings.'
			},
			{
				type: 'list',
				items: [
					'Turning two-factor off, removing a passkey, or adding a passkey when you already have a second factor asks for your password, a current authenticator code, or one of your existing passkeys.',
					'A few especially sensitive actions, such as an administrator exporting a supplier’s full bank details, open a {ui:stepUpPrompt.title} dialog that accepts only an authenticator code or a passkey. A password alone is not enough there, so set up a second factor first if you will need them.'
				]
			}
		]
	},
	{
		heading: 'Why you are signed out automatically',
		blocks: [
			{
				type: 'p',
				text: 'Your session stays alive while you work. If you stop using FeohLedger for a while, a few minutes before you are signed out a message asks {ui:common.session.idleTitle}: click {ui:common.session.stay} to carry on. Every session also has a fixed limit of some hours from when you signed in (shorter when you sign in through single sign-on). That limit cannot be extended, so you are warned shortly before it, to save your work.'
			},
			{
				type: 'p',
				text: 'When you sign in again, you come back to the page you were on. A session may also end early if your organization changes its sign-in rules, for example by requiring single sign-on.'
			}
		]
	},
	{
		heading: 'Sign out devices and choose your language',
		blocks: [
			{
				type: 'p',
				text: '{ui:profile.sessions.heading} lists every browser or app signed in to this workspace with your account. If you see one you do not recognize, or you left yourself signed in on a device you no longer have, click {ui:profile.sessions.signOut} next to it. {ui:profile.sessions.signOutOthers} ends every session in this workspace except the one you are using. A signed-out device stops working immediately.'
			},
			{
				type: 'p',
				text: 'If your account belongs to several workspaces, each one lists its own sessions. {ui:workspaces.sessions.everywhere} ends every other session in all of them at once. It works only from a session you signed in to with your own password, not through your company’s single sign-on.'
			},
			{
				type: 'p',
				text: 'Under {ui:workspaces.account.heading} on your profile, {ui:workspaces.account.export.button} gives you a copy of what FeohLedger holds about your account, and {ui:workspaces.account.erase.button} deletes the account for good. Both ask for your password, and deleting first tells you which workspaces you still have to leave, hand over or close. Records of your work stay with the workspace they were made in.'
			},
			{
				type: 'p',
				text: 'Under {ui:profile.notifications.heading} you choose which events reach you in the app and by email. Under {ui:profile.language.heading}, pick a {ui:profile.language.label}. The language choice is saved on that device, so set it on each computer you use.'
			}
		]
	}
];

export default sections;
