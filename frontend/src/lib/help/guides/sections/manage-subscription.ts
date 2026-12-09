// The sections of the guide `manage-subscription` (its id, title and summary are in ../setup.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'See your plan and usage',
		blocks: [
			{
				type: 'p',
				text: 'Open [[page:/billing]] under {ui:nav.group.settings}. It shows your current plan and billing period, what the plan includes, this period’s usage, the cards on file and your FeohLedger invoices and receipts under {ui:billing.invoices.heading}.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Admins and CFOs can open this page and change the plan. Only an admin can set the monthly spending cap.'
			}
		]
	},
	{
		heading: 'Change your plan',
		blocks: [
			{
				type: 'steps',
				items: [
					'Click {ui:billing.plan.changePlan} and pick a plan.',
					'Click {ui:billing.plan.changeModal.continue}. If the new plan needs a card and none is on file, add one when asked. Saving a card never changes the plan by itself.',
					'Read {ui:billing.plan.changeModal.reviewTitle}: it states exactly what you pay today, if anything, any credit for unused time, and what you pay each month from then on. Nothing is charged until you confirm.'
				]
			},
			{
				type: 'p',
				text: 'A move to a paid plan takes effect at once. A move to the Free plan waits until the end of the period you have paid for: you keep your current plan and everything in it until then, and the page shows the date. To stay where you are, click the **Keep** button in that notice.'
			}
		]
	},
	{
		heading: 'AI reading: the monthly allowance and the spending cap',
		blocks: [
			{
				type: 'p',
				text: 'Each plan includes a number of invoices read by FeohLedger’s AI ([[extraction]]) each month, shown under {ui:billing.ai.heading}. Invoices read with your own provider key, and structured e-invoices, do not count.'
			},
			{
				type: 'list',
				items: [
					'On the Free plan, AI reading pauses once the allowance is used.',
					'On a paid plan, each invoice past the allowance is billed at the price shown on the page. An admin can set a {ui:billing.ai.cap.label}: once this month’s extra charges reach it, AI reading pauses instead. Leave it empty for no cap; 0 means no extra charges at all.'
				]
			},
			{
				type: 'p',
				text: 'While AI reading is paused, nothing else stops. New invoices are still created, at {ui:invoices.status.new}, with a warning saying why; key in their details by hand and submit them as usual. Approvals, payments and everything else carry on. Reading resumes next month, or as soon as you change plan or raise the cap, and you can then open a waiting invoice and click {ui:invoices.modal.extract} to have it read.'
			}
		]
	}
];

export default sections;
