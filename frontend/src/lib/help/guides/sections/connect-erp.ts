// The sections of the guide `connect-erp` (its id, title and summary are in ../setup.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Set up the connection',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/organization]] and choose {ui:org.section.erp} in the section list.',
					'Pick your {ui:org.erp.system}. The list leads with the accounting systems most used in the United States and South Africa, such as QuickBooks Online, Xero, Sage, Oracle NetSuite and Business Central. For any other system, choose {ui:org.erp.provider.mergeDev} and then pick it from the second list. That route needs the Scale plan.',
					'Fill in the fields the form shows for that system. The form links to the accounting system’s own setup guide for where to find each value.',
					'Click {ui:org.erp.save}, then {ui:org.common.testConnection} to check that the details work.',
					'For QuickBooks Online, Xero, Sage Business Cloud Accounting and Blackbaud Financial Edge NXT there is no password to type: click the connect button, which saves your choice, then approve access in the accounting system. You come back to this section, which then shows the connection. If the connection later expires, the same button offers to reconnect.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'Those four connect through FeohLedger’s own app by default. If your administrator registered your organization’s own app with the accounting system instead, open {ui:org.erp.oauth.byoSummary}, enter its client ID and secret, and register the {ui:org.erp.oauth.redirectUri} shown there in that app. The section opens by itself when this server has no app of its own for that accounting system.'
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'Ask whoever administers your accounting system for the credentials. Once saved, a secret is stored encrypted and never shown again, to anyone. Its field says {ui:org.secret.configured} Leave it blank to keep it, or tick {ui:org.secret.clear} to clear it when you next save. Pointing the connection somewhere else (a new address, account, tenant, company or environment), or choosing a different accounting system, removes the stored secrets, so type them again.'
			}
		]
	},
	{
		heading: 'How invoices reach your accounting system',
		blocks: [
			{
				type: 'p',
				text: 'Once an invoice is {ui:invoices.status.approved}, the {ui:workflows.list.step.erpExport} step of your [[workflow]] sends it to your accounting system. You decide in the workflow builder whether that happens automatically on approval, or only when someone clicks {ui:invoices.modal.submit.toErp} on the invoice. See [[guide:design-workflows|Design approval workflows]].'
			},
			{
				type: 'p',
				text: 'The invoice then moves through {ui:invoices.status.sendingToErp}, {ui:invoices.status.sentToErp} and {ui:invoices.status.postedInErp} as your accounting system accepts and posts it. Once a payment for it settles, the accounting system is told and the invoice moves to {ui:invoices.status.paid}.'
			}
		]
	},
	{
		heading: 'When a send fails',
		blocks: [
			{
				type: 'p',
				text: 'Temporary problems such as a timeout are retried automatically. If the accounting system still refuses, the invoice shows {ui:invoices.status.failed}. Fix the cause, often expired credentials or a vendor or GL code the accounting system does not recognize, then open the invoice and click {ui:invoices.modal.erp.retrySend}.'
			},
			{
				type: 'p',
				text: 'If paid invoices are stuck at {ui:invoices.status.paymentScheduled} because the payment sync-back did not reach the accounting system, someone who can execute payments can use {ui:payments.runs.erpSync} on the payment run. It moves no money and is safe to run again.'
			}
		]
	},
	{
		heading: 'Disconnect or reconnect',
		blocks: [
			{
				type: 'p',
				text: 'For an accounting system you connected with a button (QuickBooks Online, Xero, Sage Business Cloud Accounting, Blackbaud Financial Edge NXT), the {ui:org.section.erp} section has a **Disconnect** button. It stops invoices going to it and payments syncing back; bills already sent stay in the accounting system. FeohLedger asks the accounting system to revoke its access too. If it does not confirm that, the section says so: remove FeohLedger from the connected apps in the accounting system yourself.'
			},
			{
				type: 'p',
				text: 'After QuickBooks Online is disconnected, here or inside QuickBooks, the vendors, accounts, purchase orders and bill details FeohLedger read from it can be deleted. The section says whether that happens automatically and on which date, and an admin can use {ui:org.erp.data.deleteNow} at any time. Connecting the same company again first keeps the data. Your invoices, payments, approvals and audit trail always stay, and so does anything your team typed; a vendor or account name that came only from QuickBooks is replaced by the name on the bill or by a neutral label. A vendor left with a neutral label cannot be paid until someone names it and unblocks it.'
			},
			{
				type: 'p',
				text: 'If the connection expires, or someone disconnects FeohLedger inside the accounting system, the section says so and offers **Reconnect**, and a connection that is about to expire is flagged ahead of time. Click it and approve access in the accounting system again. If you disconnected from inside QuickBooks, its page to connect again asks which workspace you use and brings you, signed in, to this section.'
			},
			{
				type: 'p',
				text: 'The section also shows how many calls to the accounting system have been made today. When it asks FeohLedger to slow down, or the day’s share is used up, calls pause until the time shown, and invoices refused meanwhile can be sent again after that.'
			}
		]
	},
	{
		heading: 'Keep master data in step',
		blocks: [
			{
				type: 'p',
				text: 'Vendors, purchase orders and the chart of accounts can be pulled from the accounting system. Each page has its own {ui:vendors.action.syncErp} button: [[page:/vendors]], [[page:/purchase-orders]] and [[page:/gl-accounts]]. The {ui:org.section.dataSync} section of the organization settings links to all three.'
			}
		]
	}
];

export default sections;
