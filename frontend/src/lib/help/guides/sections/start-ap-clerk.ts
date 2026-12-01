// The sections of the guide `start-ap-clerk` (its id, title and summary are in ../start.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'What your role covers',
		blocks: [
			{
				type: 'p',
				text: 'As an AP clerk you bring invoices in and get them ready for approval. You upload, create or import [[invoice|invoices]], check and correct what was read, code them to GL accounts, and submit them for review. You can also see every invoice and the documents around it, prepare purchasing requests and expenses, and answer questions from suppliers. Approving and paying invoices belongs to AP managers, CFOs and admins.'
			},
			{
				type: 'p',
				text: 'The pages you will use most are [[page:/invoices]], [[page:/purchase-orders]], [[page:/goods-receipts]], [[page:/gl-accounts]], [[page:/requisitions]], [[page:/expenses]] and the [[page:/assistant]].'
			}
		]
	},
	{
		heading: 'A path through your first week',
		blocks: [
			{
				type: 'steps',
				items: [
					'Read [[guide:getting-around|Getting around FeohLedger]] and set up two-factor sign-in with [[guide:secure-your-account|Secure your account]].',
					'Learn the stages an invoice moves through in [[guide:invoice-lifecycle|The invoice lifecycle]], so a status like {ui:invoices.status.readyForReview} or {ui:invoices.status.approved} tells you who acts next.',
					'Open [[page:/invoices]] and practise finding an invoice by vendor, status or amount. Save the views you use as bookmarks.',
					'Bring invoices in with [[guide:capture-invoices|Capture invoices]], then check, correct and code each one before submitting it: [[guide:review-invoice|Review an invoice]].',
					'When an invoice is held on a match, look up its order and delivery on [[page:/purchase-orders]] and [[page:/goods-receipts]]. [[guide:how-matching-works|How matching works]] explains what is being compared.',
					'Look up GL codes on [[page:/gl-accounts]] when someone asks how a cost should be coded.',
					'Raise a purchase request with [[guide:raise-requisition|Raise a requisition]], and claim your own spending with [[guide:submit-expenses|Submit expenses]].',
					'Try the [[page:/assistant]] for quick questions such as which invoices are due this week. See [[guide:use-assistant|Use the AI assistant]].'
				]
			}
		]
	},
	{
		heading: 'What you can see but not change',
		blocks: [
			{
				type: 'p',
				text: 'Several pages open for you in read-only form, because seeing the data helps you answer questions while changing it is a controlled step: [[page:/purchase-orders]], [[page:/gl-accounts]], [[page:/credit-memos]], [[page:/recurring]], [[page:/vendor-statements]], [[page:/bank-reconciliation]] and the [[page:/vendors/screening]] queue.'
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'Once you submit an invoice for review you can no longer change it; if it needs fixing, the reviewer corrects it or rejects it back to you. An invoice you brought in always goes to someone else for approval. You cannot approve invoices, create payment runs or change vendor bank details, and [[page:/payments]], [[page:/vendors]] and [[page:/exceptions]] do not appear in your sidebar. This is [[segregation-of-duties]]: the people who prepare and look up AP work are kept apart from the people who sign it off and send money, so no single person can push a payment through alone.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'If your job needs one of these abilities, ask your admin. They can give you a different role, or a custom role that grants one specific [[permission]].'
			}
		]
	}
];

export default sections;
