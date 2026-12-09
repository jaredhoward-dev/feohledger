// The sections of the guide `review-screening` (its id, title and summary are in ../vendors.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'When vendors are screened',
		blocks: [
			{
				type: 'p',
				text: '[[sanctions-screening]] checks a vendor against sanctions lists, politically exposed person lists and negative news, so you don\'t pay a party you\'re legally barred from paying. FeohLedger screens a vendor:'
			},
			{
				type: 'list',
				items: [
					'when it is created;',
					'when its name, tax ID or bank country changes, including after an approved bank or tax ID change;',
					'before each payment to it;',
					'when someone selects {ui:vendors.screening.queue.action.rescreen}, or {ui:vendors.bulk.screen} for several vendors on [[page:/vendors]];',
					'on a regular schedule, if your organization has turned that on.'
				]
			}
		]
	},
	{
		heading: 'What each status means',
		blocks: [
			{
				type: 'list',
				items: [
					'{ui:vendors.screening.status.clear}: no hit. Nothing to do.',
					'{ui:vendors.screening.status.review}: a possible hit that a person needs to judge. Payments to the vendor aren\'t blocked outright, but a payment is held for compliance review instead of being sent.',
					'{ui:vendors.screening.status.match}: the vendor matched a sanctions list. Its payments are blocked automatically, and stay blocked until someone deliberately unblocks them.',
					'{ui:vendors.screening.status.unscreened}: the vendor hasn\'t been screened yet.',
					'{ui:vendors.screening.adverseMedia}: press coverage of fraud or corruption that isn\'t on a formal list. Treat it as a reason to review the relationship, not as an automatic stop.'
				]
			},
			{
				type: 'p',
				text: 'A {ui:vendors.screening.blocked} pill means payments to that vendor are refused, whatever its screening status.'
			}
		]
	},
	{
		heading: 'Work the review queue',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/vendors/screening]]. It lists every vendor whose status is {ui:vendors.screening.status.match} or {ui:vendors.screening.status.review}. The cards at the top count {ui:vendors.screening.queue.kpi.matches}, {ui:vendors.screening.queue.kpi.needsReview} and {ui:vendors.screening.queue.kpi.blocked} across all vendors.',
					'Select {ui:vendors.screening.queue.row.review} on a vendor to see its {ui:vendors.screening.queue.modal.categories}, risk level and full {ui:vendors.screening.queue.history.title}.',
					'If a hit is a false positive, for example a different company with a similar name, select {ui:vendors.screening.queue.adjudication.adjudicate} and give your reason. Only that exact result is cleared: a new or different hit holds the vendor again. Adjudicating doesn\'t lift a payment block, and whoever adjudicated can\'t also unblock the vendor. If the vendor\'s details were wrong instead, correct them and select {ui:vendors.screening.queue.action.rescreen}.',
					'If you shouldn\'t pay the vendor, select {ui:vendors.screening.queue.action.block} and give a reason. To lift a block once compliance has cleared it, select {ui:vendors.screening.queue.action.unblock}.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'A block stops every payment to the vendor, including payments already in a run, until someone unblocks it. That is the point: a sanctions hit has to be cleared by a person, never quietly bypassed.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Everyone can see the queue. Admins and AP managers can re-screen. Blocking and unblocking need the "block vendor" permission, which admins and AP managers have by default. Adjudicating a false positive needs the "adjudicate sanctions" permission, which admins and CFOs have by default. AP clerks see the queue read-only.'
			}
		]
	}
];

export default sections;
