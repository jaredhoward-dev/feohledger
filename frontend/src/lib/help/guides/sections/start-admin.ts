// The sections of the guide `start-admin` (its id, title and summary are in ../start.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'What your role covers',
		blocks: [
			{
				type: 'p',
				text: 'As an admin you configure the [[organization]] for everyone else: who it is, who works in it, how invoices are approved and which systems it connects to. Admins can also do the day-to-day AP work, but the setup below comes first.'
			},
			{
				type: 'p',
				text: 'If you signed up for the workspace, you are also its [[workspace-owner|owner]]: nobody else can remove you, and only you can close it or hand ownership on. See [[guide:workspace-ownership|Workspace ownership]]. Most settings live under {ui:nav.group.settings} in the sidebar. [[page:/organization]] opens on {ui:org.gettingStarted.title}, which links to the panels most organizations fill in first.'
			},
			{
				type: 'p',
				text: 'Until your organization has its first invoice, the [[page:/]] shows {ui:dashboard.setup.heading}: the steps below, in this order, ending with {ui:dashboard.setup.step.firstInvoice}. A step is ticked only once the setting it names is saved, for example when a second person has an account or a real accounting system is selected, and the list goes away when the first invoice arrives. {ui:org.gettingStarted.title} ticks the same steps.'
			}
		]
	},
	{
		heading: 'Set up the basics',
		blocks: [
			{
				type: 'steps',
				items: [
					'On [[page:/organization]], fill in {ui:org.section.company} and {ui:org.section.defaults} (currency, payment terms, default GL account). Add {ui:org.section.branding} if you want your own look. See [[guide:configure-organization|Configure your organization]].',
					'If you run more than one legal entity, add them on [[page:/admin/entities]] with {ui:admin.entities.createEntity}. The entity switcher appears for everyone once there are two. See [[guide:manage-entities|Manage entities]].',
					'Invite your team on [[page:/admin?tab=users]] with {ui:admin.usersRoles.inviteUser}, and if you need to split sensitive duties, define custom roles on [[page:/admin?tab=roles]]. See [[guide:manage-users-roles|Manage users and roles]].',
					'Under {ui:org.section.security}, turn on {ui:org.security.requireMfa}. If you sign in through an identity provider, configure {ui:orgSso.title} too.'
				]
			}
		]
	},
	{
		heading: 'Connect your systems',
		blocks: [
			{
				type: 'steps',
				items: [
					'Connect your accounting system under {ui:org.section.erp}: [[guide:connect-erp|Connect your accounting system]].',
					'Bring in reference data: use {ui:glAccounts.action.syncErp} on [[page:/gl-accounts]], then load suppliers on [[page:/vendors]] with {ui:vendors.action.syncErp} or {ui:vendors.action.importCsv}. See [[guide:add-vendor|Add a vendor]].',
					'Choose how payments go out under {ui:org.rail.payments}, including the CFO sign-off threshold for large payment runs.',
					'Optionally set up {ui:org.section.emailIntake} so suppliers can email invoices straight in, and review {ui:org.section.extraction} and {ui:org.section.fraud}.'
				]
			}
		]
	},
	{
		heading: 'Decide how invoices get approved',
		blocks: [
			{
				type: 'steps',
				items: [
					'On [[page:/workflows]], start from {ui:workflows.list.newFromTemplate} or {ui:workflows.list.newWorkflow}.',
					'In the approval step, set who approves and the {ui:workflows.builder.approval.thresholdsTitle}: an auto-approve amount, the amount above which a CFO must approve, and a maximum invoice amount.',
					'Leave {ui:workflows.builder.approval.requireSegregation} on unless you have a deliberate reason not to.',
					'See [[guide:design-workflows|Design workflows]] for the full builder.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'Editing a workflow does not change invoices already in progress. Each invoice keeps the workflow it started with, so a rule change cannot rewrite an approval that is already under way.'
			}
		]
	},
	{
		heading: 'Keep it healthy',
		blocks: [
			{
				type: 'list',
				items: [
					'Set record retention and handle data-subject requests under {ui:nav.group.governance}: [[guide:audit-and-compliance|Audit and compliance]].',
					'Issue API keys and webhooks only when an integration needs them: [[guide:api-and-webhooks|API keys and webhooks]].',
					'Check [[page:/admin/health]] now and then to confirm background jobs are running.'
				]
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Most of these pages are admin-only. Even as an admin you cannot approve an invoice you uploaded or execute a payment run you created when segregation of duties is on.'
			}
		]
	}
];

export default sections;
