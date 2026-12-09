// The sections of the guide `use-assistant` (its id, title and summary are in ../payments.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Ask a question',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/assistant]].',
					'Type a question and click {ui:assistant.send}, or click one of the example questions.',
					'Answers stream in, often with a table or chart beside the text. Start a fresh thread with {ui:assistant.newChat}. Earlier threads are listed under {ui:assistant.recent}.'
				]
			},
			{
				type: 'p',
				text: 'Questions it handles well:'
			},
			{
				type: 'list',
				items: [
					'Finding invoices by status, vendor, amount or date, or by describing them ("the cloud hosting invoice from March").',
					'Which approvals are waiting, including the ones waiting on you.',
					'Which vendors you are spending the most with.',
					'What is due to go out in the coming weeks.'
				]
			}
		]
	},
	{
		heading: 'What the assistant can see',
		blocks: [
			{
				type: 'list',
				items: [
					'**Read-only.** The assistant can only run a fixed set of lookups. It can\'t approve, edit, pay or change anything.',
					'**Your organization only,** and only the [[entity]] selected in the sidebar, if you have chosen one.',
					'**Your conversations are private.** Other users can\'t open your threads.',
					'Every lookup it runs is recorded on the [[audit-trail]]. The record names the lookup but doesn\'t include the text of your question.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'Answers are summaries of your data, written by AI. Before you act on a figure, check it on the page that owns it, such as the invoice or the payment.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Everyone can use the assistant. Its cash questions (upcoming-payment forecasts, cash position, payment what-ifs, discount and payment plans) are limited to admins, AP managers and CFOs, and it declines them for anyone else.'
			}
		]
	},
	{
		heading: 'The monthly AI budget',
		blocks: [
			{
				type: 'p',
				text: 'Your organization has a monthly AI usage allowance, shared by everyone using the assistant and the Cash-Flow Copilot. The usage meter on both pages shows how much has been used this period. Once it runs out, new questions are refused until the next period starts. Nothing you already have is affected. So that one person can\'t use it all, each person can use only part of the allowance (half, unless your organization has changed it) when they have colleagues, and can ask up to 60 questions an hour. If you are refused while the meter still shows some left, you have reached your own share or the hourly limit.'
			}
		]
	},
	{
		heading: 'Plan payments with the Cash-Flow Copilot',
		blocks: [
			{
				type: 'p',
				text: '[[page:/cash-flow]] is a version of the assistant for treasury questions: "When are we going to run low on cash?", "Which discounts should I capture?", "Propose a payment plan for the next quarter." It charts your projected cash position. Switch on {ui:cashFlow.consolidated.label} to answer for the whole group rather than the selected entity.'
			},
			{
				type: 'steps',
				items: [
					'Ask for a payment plan. The copilot shows a {ui:cashFlow.plan.title}: what to pay in each period, which discounts to take, and the resulting cash curve.',
					'{ui:cashFlow.plan.actions.savePlan} keeps a snapshot, so you can later compare the plan with what was actually paid.',
					'{ui:cashFlow.plan.actions.createDraftRun} turns the plan\'s payable invoices into a draft payment run. It still needs the usual review, CFO sign-off and execution.',
					'The capture-discounts button accepts the plan\'s chosen discount offers. You click it twice to confirm.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'The copilot never moves money. The most it can do is create a draft run, and only when you click the button. The AI itself can\'t press it.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'The Cash-Flow Copilot is for admins, AP managers and CFOs.'
			}
		]
	}
];

export default sections;
