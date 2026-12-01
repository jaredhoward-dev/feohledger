// The sections of the guide `currencies-and-entities` (its id, title and summary are in ../concepts.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Every amount carries its own currency',
		blocks: [
			{
				type: 'p',
				text: 'An invoice, payment, credit memo or PO is always shown in its own currency, with that currency\'s code or symbol. A euro invoice reads in euros everywhere, even if your organization reports in dollars. FeohLedger never assumes a currency it does not know.'
			},
			{
				type: 'list',
				items: [
					'If a figure\'s currency genuinely is not known, it is shown as a plain number with no symbol. A missing symbol is a gap you can ask about; a wrong one would be a wrong number that looks right.',
					'Where amounts in several currencies are listed together, each is totalled separately and shown side by side, never added into one meaningless sum.',
					'Money is stored and calculated exactly, to the cent, with no rounding drift.'
				]
			}
		]
	},
	{
		heading: 'Reporting currency and exchange rates',
		blocks: [
			{
				type: 'p',
				text: 'Your organization has one [[reporting-currency]], set by your admin. Dashboards, analytics and other organization-wide totals are expressed in it, and they say which currency they are in.'
			},
			{
				type: 'list',
				items: [
					'When a foreign-currency invoice is saved, it is converted to the reporting currency and the [[fx-rate|exchange rate]] used is stored with it. Totals reuse that stored rate rather than looking up a new one each time, so the same report gives the same answer tomorrow.',
					'Approval limits and the CFO threshold for payment runs are amounts in the reporting currency. A foreign invoice is compared using its stored converted amount, so a GBP invoice cannot slip under a USD limit just because the number is smaller. If an amount cannot be converted, the control assumes it is over the limit and asks a person.',
					'When a foreign invoice is paid, the rate is fixed at the moment of payment, and the difference from the original rate is recorded as an exchange gain or loss.'
				]
			}
		]
	},
	{
		heading: 'Entities and the switcher',
		blocks: [
			{
				type: 'p',
				text: 'An [[entity]] is a legal entity or subsidiary inside your organization. Invoices, vendors, POs, payments, exceptions and other records each belong to one entity. Your admin adds entities on [[page:/admin/entities]], and each can have its own currency, chart of accounts and approval workflow.'
			},
			{
				type: 'list',
				items: [
					'Once there is more than one entity, a switcher appears in the sidebar. Pick an entity to see and create records for that subsidiary only, or {ui:entity.all} for the consolidated view.',
					'New records are created under the entity you have selected, or the default entity when you are in the consolidated view.',
					'Some general ledger accounts are shared by every entity; others belong to one. An invoice can only be coded to an account in its own entity\'s chart.'
				]
			}
		]
	},
	{
		heading: 'Inter-company invoices',
		blocks: [
			{
				type: 'p',
				text: 'When one of your entities bills another, open the invoice and use {ui:invoices.modal.intercompany.route}. FeohLedger creates a matching payable under the other entity, with the same amount, currency and vendor, so both sets of books show it. This records the [[intercompany]] charge; it does not move any money.'
			},
			{
				type: 'p',
				text: 'The mirror payable goes through its own review and approval. Anyone implicated in the original invoice cannot approve the mirror, so moving a payable between subsidiaries never becomes a way around [[segregation-of-duties]]. Admins and CFOs can compare entities side by side in the by-entity breakdown on [[page:/cfo]].'
			}
		]
	}
];

export default sections;
