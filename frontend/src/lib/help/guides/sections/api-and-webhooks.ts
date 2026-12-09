// The sections of the guide `api-and-webhooks` (its id, title and summary are in ../setup.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Create an API key',
		blocks: [
			{
				type: 'p',
				text: 'An [[api-key]] lets another system read your data through the Developer API without anyone signing in. Each key belongs to your organization and has read access only.'
			},
			{
				type: 'steps',
				items: [
					'Open [[page:/admin/api-keys]] under {ui:nav.group.settings} and click {ui:admin.apiKeys.createKey}.',
					'Give the key a name that says what uses it, such as the reporting tool, and click {ui:admin.apiKeys.create.create}.',
					'Confirm with a code from your authenticator app or a passkey. Set one up on your profile first if you have none.',
					'Copy the key straight away and store it somewhere safe. It is shown only once.'
				]
			},
			{
				type: 'p',
				text: 'Click a key’s name to see how much it has been used. If a key leaks or is no longer needed, click {ui:admin.apiKeys.row.revoke}. It stops working at once.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Only administrators can create and revoke API keys and webhooks. Creating keys and webhooks needs the Growth or Scale plan; revoking a key and rotating a secret work on any plan.'
			}
		]
	},
	{
		heading: 'Send events to your systems with a webhook',
		blocks: [
			{
				type: 'p',
				text: 'A [[webhook]] posts a message to a web address you choose whenever an event happens: an invoice is approved, a payment settles, or an exception is raised.'
			},
			{
				type: 'steps',
				items: [
					'Open [[page:/admin/webhooks]] and click {ui:admin.webhooks.createWebhook}.',
					'Enter a {ui:admin.webhooks.field.name}, the {ui:admin.webhooks.field.targetUrl} and the {ui:admin.webhooks.field.events} to send.',
					'Click {ui:admin.webhooks.create.create} and copy the signing secret. It is shown only once. Your receiving system uses it to check each message really came from FeohLedger.'
				]
			}
		]
	},
	{
		heading: 'Watch deliveries and rotate secrets',
		blocks: [
			{
				type: 'p',
				text: '{ui:admin.webhooks.deliveries} lists every attempt, filtered by {ui:admin.webhooks.filter.pending}, {ui:admin.webhooks.filter.delivered}, {ui:admin.webhooks.filter.failed} or {ui:admin.webhooks.filter.dead}. Once your endpoint is fixed, click {ui:admin.webhooks.row.redeliver} on a failed delivery to send it again.'
			},
			{
				type: 'p',
				text: 'To replace a signing secret, click {ui:admin.webhooks.row.rotate}. Choose an overlap window so the old secret keeps working while your team installs the new one. If the secret has been exposed, choose to cut over immediately instead.'
			}
		]
	}
];

export default sections;
