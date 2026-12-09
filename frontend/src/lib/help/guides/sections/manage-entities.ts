// The sections of the guide `manage-entities` (its id, title and summary are in ../setup.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Create an entity',
		blocks: [
			{
				type: 'p',
				text: 'An [[entity]] is a legal entity or subsidiary inside your organization. Every organization starts with one default entity. Add more when you need separate books for each company. Adding a second entity needs the Scale plan; entities you already have keep working after a downgrade.'
			},
			{
				type: 'steps',
				items: [
					'Open [[page:/admin/entities]] under {ui:nav.group.settings} and click {ui:admin.entities.createEntity}.',
					'Enter a {ui:admin.entities.field.name} and a {ui:admin.entities.field.slug}. The slug is permanent.',
					'Optionally set a {ui:admin.entities.field.currency}. Leave it blank to use the organization’s reporting currency.',
					'Click {ui:admin.entities.create.create}.'
				]
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Only administrators can create and edit entities.'
			}
		]
	},
	{
		heading: 'Work inside one entity',
		blocks: [
			{
				type: 'p',
				text: 'Once there are two or more entities, an entity switcher appears in the sidebar. Choose an entity to see only its invoices, vendors, payments and dashboards. Choose {ui:entity.all} to see everything at once.'
			},
			{
				type: 'p',
				text: 'Nothing moves when you create an entity. Only invoices, vendors and payments created while that entity is selected land in it. The chart of accounts can hold codes shared by every entity alongside codes that belong to one, and [[page:/gl-accounts]] shows which is which.'
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'Check the switcher before you create something. A new record goes to whichever entity is selected.'
			}
		]
	},
	{
		heading: 'Change the default or retire an entity',
		blocks: [
			{
				type: 'p',
				text: 'The default entity is the home for records that arrive without one, such as invoices sent to your email intake address. To change it, click {ui:admin.entities.row.makeDefault} on another entity’s row, then {ui:admin.entities.row.confirm}. To retire an entity, edit it and clear {ui:admin.entities.field.active}. The default entity cannot be deactivated.'
			}
		]
	},
	{
		heading: 'Inter-company invoices and consolidated reporting',
		blocks: [
			{
				type: 'p',
				text: 'When one of your entities bills another, open the invoice and use {ui:invoices.modal.intercompany.route} to create the matching payable under the other entity, so both sets of books reflect it. This is an [[intercompany]] invoice. It moves no money, and anyone involved in the original invoice cannot approve its mirror.'
			},
			{
				type: 'p',
				text: 'Admins and CFOs see a {ui:byEntity.heading} breakdown on [[page:/cfo]], with spend and outstanding amounts for each entity in the reporting currency.'
			}
		]
	}
];

export default sections;
