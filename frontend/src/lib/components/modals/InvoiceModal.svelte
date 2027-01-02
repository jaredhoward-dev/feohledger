<script lang="ts">
	import { formatPercent, formatRatioPercent } from '#lib/utils/percent.ts';
	import Modal from '#lib/components/ui/Modal.svelte';
	import MoneyInput from '#lib/components/ui/MoneyInput.svelte';
	import MenuButton from '#lib/components/ui/MenuButton.svelte';
	import type { Invoice, AuditSummary } from '#lib/types/invoice.ts';
	import {
		INVOICE_ENTRY_ROLES,
		INVOICE_MANAGE_ROLES,
		INVOICE_STATUS_LABEL_KEYS,
		invoiceStatusLabelKey,
		inInvoiceEntryWindow,
		extractionAllowed
	} from '#lib/types/invoice.ts';
	import { formatMoney, isNegativeAmount, isPositiveAmount, moneyInputText, type MoneyAmount } from '#lib/utils/money.ts';
	import { INVOICE_FILE_ACCEPT } from '#lib/utils/invoiceFiles.ts';
	import { fieldConfidences, type FieldConfidence } from '#lib/utils/extractionConfidence.ts';
	import { invoiceStore } from '#lib/stores/invoices.svelte.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import ErpOrphanBill from '#lib/components/erp/ErpOrphanBill.svelte';
	import ErpBillConfirm from '#lib/components/erp/ErpBillConfirm.svelte';
	import { adminStore, type AssignableReviewer } from '#lib/stores/admin.svelte.ts';
	import { api, ApiError } from '#lib/api.ts';
	import {
		INVOICE_REQUIRED_FIELDS_MISSING,
		INVOICE_STALE_APPROVAL,
		INVOICE_ENTRY_WINDOW_CLOSED,
		INVOICE_STALE_EDIT
	} from '#lib/api/refusalCodes.ts';
	import { createRequestSequencer } from '#lib/utils/requestSequence.ts';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import Money from '#lib/components/ui/Money.svelte';
	import CurrencyInput from '#lib/components/ui/CurrencyInput.svelte';
	import { withEditedFigure } from '#lib/utils/invoiceLineTotal.ts';
	import { invoiceFieldFreeze } from '#lib/utils/invoicePaidFreeze.ts';
	import VendorNameInput from '#lib/components/ui/VendorNameInput.svelte';
	import { orgCurrency } from '#lib/stores/orgSettings.svelte.ts';
	import { DEFAULT_CURRENCY } from '#lib/utils/money.ts';
	import Badge from '#lib/components/ui/Badge.svelte';
	import type { BadgeTone } from '#lib/components/ui/badgeTone.ts';
	import { ensureSlices, m } from '#lib/i18n/store.svelte.ts';
	import {
		activityTimelineView,
		invoiceTimelineActionLabel,
	} from '#lib/types/invoiceTimelineActions.ts';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import { erpRefusalText } from '#lib/api/erpRefusals.ts';
	import { invoiceWarningText, poMatchIssueText } from '#lib/api/invoiceWarnings.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import { formatList } from '#lib/utils/list.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import type { ActiveSteps } from '#lib/stores/workflows.svelte.ts';

	import type { AuditEntry, AuditFieldChange } from '#lib/types/audit.ts';
	import { getInvoiceAuditLog } from '#lib/api/audit.ts';
	import {
		getInvoiceSuggestions,
		type FieldSuggestion,
	} from '#lib/api/enrichment.ts';
	import {
		getReviewActions,
		INVOICE_NOT_COMPLETABLE,
		INVOICE_DOCUMENT_LOCKED,
		INVOICE_FINANCIALLY_LOCKED,
		INVOICE_STILL_EXTRACTING,
		INVOICE_NOT_ERP_RETRYABLE,
		INVOICE_NOT_RESUBMITTABLE,
		INVOICE_NOT_RECALLABLE,
		ERP_VOID_NO_BILL,
		routeIntercompany,
		type InvoiceActionVerdicts
	} from '#lib/api/invoices.ts';
	import {
		isAllowed,
		isOffered,
		isSoleUserSegregation,
		refusalText,
		verdictWait
	} from '#lib/api/actionVerdicts.ts';
	import { PERM_USER_MANAGE } from '#lib/types/admin.ts';
	import RefusalNote from '#lib/components/ui/RefusalNote.svelte';
	import { assignedElsewhere } from '#lib/utils/reviewAssignment.ts';
	import { invoiceChangeFieldLabel, invoiceChangeValue } from '#lib/utils/invoiceChangeLabels.ts';
	import LazyDialog from '#lib/components/ui/LazyDialog.svelte';
	import RecallApprovalModal from '#lib/components/modals/RecallApprovalModal.svelte';
	import VoidErpBillModal from '#lib/components/modals/VoidErpBillModal.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import { listInvoiceChart } from '#lib/api/glAccounts.ts';
	import { glAccountOptionLabel, type GlAccountOption } from '#lib/types/glAccount.ts';
	import { entityStore } from '#lib/stores/entity.svelte.ts';
	import { extractionWatchDelays } from '#lib/utils/extractionWatch.ts';
	import {
		extractionFailureReasonKey,
		isExtractionFailure,
		latestExtractionFailure
	} from '#lib/utils/extractionFailure.ts';
	import { revealElement } from '#lib/utils/revealElement.ts';
	import { untrack } from 'svelte';
	import { askBeforeDiscarding, guardUnsavedChanges } from '#lib/stores/unsavedChanges.svelte.ts';

	/**
	 * Badge tone per quality-inspection verdict (the 4-way match's gate).
	 *
	 * `missing` is not an `inspection_result` — it is the "required but never
	 * recorded" case the markup renders separately — and it shares `danger`
	 * with `fail` because it has the same consequence: the 4-way match cannot
	 * be satisfied. That was already true of the CSS these tones replace (one
	 * rule covered `.fail, .missing`), so no distinction collapses here.
	 */
	const INSPECTION_TONES: Record<'pass' | 'fail' | 'partial', BadgeTone> = {
		pass: 'success',
		fail: 'danger',
		partial: 'warning'
	};
	import type { WorkflowInstanceDetail } from '#lib/types/workflowInstance.ts';
	import { chainIsComplete, chainLevelRemaining } from '#lib/types/workflowInstance.ts';
	import { getInvoiceWorkflowInstance } from '#lib/api/workflowInstance.ts';
	import ApprovalChainProgress from '#lib/components/ui/ApprovalChainProgress.svelte';

	import SupplierChatThread from '#lib/components/chat/SupplierChatThread.svelte';
	import type { ChatThread, ChatTemplate } from '#lib/types/supplierChat.ts';
	import {
		getChatThread,
		postChatMessage,
		uploadChatAttachment,
		resolveChatThread,
		reopenChatThread,
		getChatTemplates,
		getChatMentionableUsers,
		type ChatMentionCandidate,
	} from '#lib/api/supplierChat.ts';

	import {
		E_INVOICE_FORMATS,
		downloadEInvoice,
		einvoiceFilename,
		listPeppolTransmissions,
		livePeppolTransmission,
		parseEInvoiceIssues,
		sendInvoiceOverPeppol,
		type EInvoiceFormat,
		type EInvoiceValidationIssue,
		type PeppolSendResult,
		type PeppolTransmissionSummary,
	} from '#lib/api/einvoice.ts';
	import EInvoiceIssueList from '#lib/components/EInvoiceIssueList.svelte';
	import ApprovalRefusal from '#lib/components/ApprovalRefusal.svelte';
	import HelpTip from '#lib/components/help/HelpTip.svelte';

	/*
	 * There is still no HAND-WRITTEN code→prose map here, and there never will
	 * be: the one §95 deleted covered 4 codes out of dozens and drifted. The
	 * refusal rows are localized again, through a map GENERATED from the
	 * backend's own rule set — see `EInvoiceIssueList.svelte` and
	 * `api/einvoiceRuleMessages.generated.ts`. The wording lives in the locale
	 * catalogues, the mapping is derived, and CI fails when the validator gains
	 * a code the catalogue has no key for.
	 */

	/** PEPPOL failure codes the send route returns as a bare token (everything
	 *  else — a malformed participant id, an unconfigured sender — arrives as
	 *  the backend's own prose and is rendered verbatim). */
	const PEPPOL_ERROR_KEYS: Record<string, MessageKey> = {
		invoice_not_approved: 'invoices.modal.peppol.error.notApproved',
		receiver_not_registered: 'invoices.modal.peppol.error.receiverNotRegistered',
		receiver_doctype_unsupported: 'invoices.modal.peppol.error.receiverDoctypeUnsupported',
		peppol_provider_not_configured: 'invoices.modal.peppol.error.providerNotConfigured',
	};

	/** Mirrors `_PEPPOL_SENDABLE_STATUSES` in `backend/app/api/invoices.py`:
	 *  `approved` plus every post-approval state. Transmission is a
	 *  compliance-significant outbound, gated exactly like the ERP send — so
	 *  offering the control before approval could only ever 422. */
	const PEPPOL_SENDABLE_STATUSES = new Set([
		'approved',
		'sending_to_erp',
		'sent_to_erp',
		'posted_in_erp',
		'payment_scheduled',
		'paid',
		'done',
	]);

	// Render-side helper: extract the per-field before/after diff (SOX change
	// history) the backend writes onto details.changes for edit/approve events,
	// each side already in the words the list prints: an id field reads
	// "linked" / "not linked", never the id (sandbox finding F18,
	// `utils/invoiceChangeLabels.ts`).
	function fieldChanges(entry: AuditEntry): [string, AuditFieldChange][] {
		const changes = entry.details?.changes;
		if (!changes || typeof changes !== 'object') return [];
		return Object.entries(changes as Record<string, AuditFieldChange>).map(([field, change]) => [
			field,
			{
				old: invoiceChangeValue(field, change?.old, m),
				new: invoiceChangeValue(field, change?.new, m)
			}
		]);
	}

	// Field labels are looked up reactively (via m()) so they switch with the
	// active locale; every column the backend diffs has one
	// (`utils/invoiceChangeLabels.ts`, held complete by its test).
	function fieldLabel(field: string): string {
		return invoiceChangeFieldLabel(field, m);
	}

	// An assignment row's detail: who it went to and whether they were told
	// (sandbox finding F08 — the list said "Assigned for review" and nothing
	// else). The name comes from the reviewer lists the modal already holds;
	// an id it cannot name is left out rather than printed.
	function assignmentDetail(entry: AuditEntry): string | null {
		if (entry.action !== 'invoice.assigned_for_review') return null;
		const details = entry.details ?? {};
		const id = typeof details.reviewer_id === 'string' ? details.reviewer_id : null;
		const name = id
			? id === liveAssignedToId && liveAssignedTo
				? liveAssignedTo
				: [...(invoiceReviewers ?? []), ...adminStore.assignableReviewers].find((u) => u.id === id)
						?.full_name
			: undefined;
		const parts: string[] = [];
		if (name) parts.push(m('invoices.modal.activity.assignedTo', { name }));
		if (typeof details.notified === 'boolean') {
			parts.push(
				m(details.notified ? 'invoices.modal.activity.notified' : 'invoices.modal.activity.notNotified')
			);
		}
		return parts.length > 0 ? parts.join(' · ') : null;
	}

	// Timeline labels: invoice-voice overrides, then the /audit console's
	// catalogue, which covers every token the backend writes
	// (`types/invoiceTimelineActions.ts`, decisions §522). That catalogue is
	// a lazy slice the modal loads itself, since it opens on several routes.
	// The rows are stored as soon as they arrive (the ERP panel reads them), but
	// the Activity list draws none until that slice has landed
	// (`activityTimelineView`), so no row shows its raw token first
	// (decisions §529, §534).
	function actionLabel(action: string): string {
		return invoiceTimelineActionLabel(action, m);
	}

	let {
		invoice,
		onclose,
		onrefresh,
		activeSteps,
		onnext,
	}: {
		invoice: Invoice;
		onclose: () => void;
		/** "Approve and next" / "Reject and next": open the next invoice in the
		 *  host's list (its filters and sort) instead of closing. Absent when
		 *  the host has no next row, and the two buttons are not offered. */
		onnext?: () => void;
		/** Refresh the host's invoice list. Required, not optional: the host
		 *  owns the active filters, and the store's own list loader takes no
		 *  params — calling it from here replaces the host's filtered page with
		 *  an unfiltered one and resets `lastParams`, so Load-more then
		 *  paginates a different set. See `refreshList` below. */
		onrefresh: () => void | Promise<void>;
		activeSteps: ActiveSteps;
	} = $props();

	/**
	 * Ask the host to refresh its list — with ITS filters.
	 *
	 * Nothing in this modal may reload the list through `invoiceStore` directly.
	 * The store's loader takes no params, so it silently widens the host's
	 * filtered list to every status while the status chips still claim a filter
	 * (the hazard `handleApprove` already documents), and it resets the store's
	 * `lastParams` so the next Load-more pages through the wrong result set.
	 */
	async function refreshList() {
		await onrefresh();
	}

	/* eslint-disable svelte/state-referenced-locally -- modal receives a snapshot, intentional */
	// The version of the invoice this modal is showing — sent as
	// `expected_updated_at` by Save and Approve, so neither lands on a version
	// someone else changed meanwhile (`backend/app/api/invoice_version.py`).
	// Moved forward only by this modal's OWN writes that return the new version
	// (a file attach / replace, a line-items save), since after those the user
	// is looking at the result; any other change is a stale-version refusal.
	let loadedVersion = $state(invoice.updated_at);
	// `invoice` is the host's static snapshot; these are the parts of it the
	// server rewrites behind the modal's back (an extraction or its reset), so
	// they are held here and re-read when that happens (`adoptServerInvoice`).
	let liveWarnings = $state(invoice.warnings);
	let livePoMatch = $state(invoice.po_match);
	// The vendor link and the name it was resolved from, for the matched /
	// match-on-save hint beside the Vendor field.
	let liveVendorId = $state(invoice.vendor_id);
	let savedVendor = $state(invoice.vendor);
	// Who the invoice is assigned to for review: the footer's assign control
	// changes it without the host refetching (`assignReviewer`).
	let liveAssignedToId = $state(invoice.assigned_to_id);
	let liveAssignedTo = $state(invoice.assigned_to);

	/** Take the server's copy after a change this modal did not write field by
	 *  field (an extraction finishing, an extraction reset): its version, so the
	 *  next save or approve is not refused as stale, and the warnings and PO
	 *  match it recomputed. */
	function adoptServerInvoice(updated: Invoice) {
		loadedVersion = updated.updated_at;
		liveAssignedToId = updated.assigned_to_id;
		liveAssignedTo = updated.assigned_to;
		liveWarnings = updated.warnings;
		livePoMatch = updated.po_match;
		liveVendorId = updated.vendor_id;
		savedVendor = updated.vendor;
	}
	let vendor = $state(invoice.vendor);
	let invoice_number = $state(invoice.invoice_number);
	// At the currency's precision: the wire's JSON number reads `77.1` for
	// 77.10 (`utils/money.ts::moneyInputText`).
	let amount = $state<MoneyAmount>(moneyInputText(invoice.amount, invoice.currency));
	let due_date = $state(invoice.due_date);
	let invoice_date = $state(invoice.invoice_date ?? '');
	// An invoice nothing has read yet holds no currency (NULL = unknown, which
	// every money path refuses, decisions §473). The field then starts blank
	// with the organization's code as the first suggestion, never filled in:
	// a guessed currency saved as fact is the wrong-currency payment §473
	// exists to stop. Whatever is typed is saved (sandbox journey F03).
	let currency = $state(invoice.currency ?? '');
	let currencyTouched = $state(true);
	// The header totals behind the amount: a bookkeeper keying a bill in by
	// hand needs them, and correcting one is how a header the read got wrong
	// stops saying "Amounts don't add up" (`invoice_warnings`).
	let subtotal = $state<MoneyAmount>(moneyInputText(invoice.subtotal, invoice.currency));
	let tax_amount = $state<MoneyAmount>(moneyInputText(invoice.tax_amount, invoice.currency));
	let shipping_amount = $state<MoneyAmount>(moneyInputText(invoice.shipping_amount, invoice.currency));
	let discount_amount = $state<MoneyAmount>(moneyInputText(invoice.discount_amount, invoice.currency));
	let vendorExisting = $state(false);
	let status = $state(invoice.status);
	let currentFileUrl = $state(invoice.file_url);
	let po_number = $state(invoice.po_number);
	let description = $state(invoice.description);
	let vendor_address = $state(invoice.vendor_address ?? '');
	let vendor_tax_id = $state(invoice.vendor_tax_id ?? '');
	let ship_to_address = $state(invoice.ship_to_address ?? '');
	let tax_rate = $state(invoice.tax_rate);
	let payment_method = $state(invoice.payment_method ?? '');
	let gl_account = $state(invoice.gl_account ?? '');
	let cost_center = $state(invoice.cost_center ?? '');
	let payment_terms = $state(invoice.payment_terms ?? '');
	let department = $state(invoice.department ?? '');
	let project = $state(invoice.project ?? '');

	let glAccounts = $state<GlAccountOption[]>([]);

	$effect(() => {
		loadGLAccounts();
		// The entity names behind each option's `entity_id`, for the scope
		// suffix `glAccountOptionLabel` appends in the consolidated view.
		entityStore.ensureLoaded();
	});

	/**
	 * The chart THIS invoice's code resolves in — shared ∪ its own entity's —
	 * never the sidebar's view of it. The consolidated view returns every
	 * subsidiary's chart, and offering subsidiary B's `6000` on an A invoice is
	 * the write the backend now refuses (`services/gl_chart`).
	 */
	async function loadGLAccounts() {
		try {
			glAccounts = await listInvoiceChart(invoice.entity_id);
		} catch { /* non-critical */ }
	}

	/**
	 * One option's label. The bound VALUE stays `acct.code` at both GL sites
	 * below, and must: `Invoice.gl_account` / `InvoiceLineItem.gl_account` are
	 * `String(100)` columns holding the code, not FKs — unlike
	 * `Expense.gl_account_id` and the two procurement `gl_account_id` columns,
	 * which is why the expense / requisition / catalog pickers bind `g.id` and
	 * these two do not. Budget matching, the report builder, the PO-match
	 * commodity resolver, approval routing, the 1099 box map and the vendor GL
	 * priors all read that string as the code (`types/glAccount.ts` has the
	 * list). What the code cannot say on its own is WHICH subsidiary's `6000`
	 * it is when the consolidated view offers several — so the label says it.
	 */
	function glLabel(acct: GlAccountOption, withName: boolean): string {
		return glAccountOptionLabel(acct, entityStore, {
			withName,
			unknownEntity: m('glAccounts.scope.unknownEntity')
		});
	}

	/* ---------------------------------------------------------------------
	 * Advisory coding suggestions (GET /api/enrichment/invoices/{id}/suggestions)
	 *
	 * Deterministic auto-fill derived from THIS vendor's approved history — the
	 * dominant historical GL account / cost center / payment terms. Advisory
	 * means the user applies it: nothing here writes to the invoice, and even
	 * "Apply" only fills the form field, leaving the existing Save (and its
	 * audit row + optimistic-concurrency check) as the only writer.
	 *
	 * The backend suppresses a suggestion for any field the invoice already
	 * populates, so an applied suggestion can never overwrite a human's coding
	 * — but we drop the row locally on apply anyway, because the response is a
	 * snapshot and re-offering a value already sitting in the field is noise.
	 * ------------------------------------------------------------------- */
	let codingSuggestions = $state<FieldSuggestion[]>([]);
	let appliedSuggestionFields = $state<string[]>([]);

	/** Form fields a suggestion can be applied into. `payment_terms` is on this
	 *  list because the modal now edits it — a suggestion with nowhere to land
	 *  would be advice the user cannot take. */
	const SUGGESTION_FIELD_LABEL_KEYS: Record<string, MessageKey> = {
		gl_account: 'invoices.modal.field.glAccount',
		cost_center: 'invoices.modal.field.costCenter',
		payment_terms: 'invoices.modal.field.paymentTerms',
	};
	function suggestionFieldLabel(field: string): string {
		const key = SUGGESTION_FIELD_LABEL_KEYS[field];
		return key ? m(key) : field;
	}

	function applySuggestion(s: FieldSuggestion) {
		if (s.field === 'gl_account') gl_account = s.value;
		else if (s.field === 'cost_center') cost_center = s.value;
		else if (s.field === 'payment_terms') payment_terms = s.value;
		else return; // Unknown field — nothing to fill; leave the row in place.
		appliedSuggestionFields = [...appliedSuggestionFields, s.field];
		codingSuggestions = codingSuggestions.filter((x) => x.field !== s.field);
	}

	$effect(() => {
		const id = invoice.id;
		getInvoiceSuggestions(id)
			.then((res) => {
				// Only fields this form can actually fill. A suggestion for a
				// field with no input would be advice with no way to act on it.
				codingSuggestions = res.field_suggestions.filter(
					(x) => x.field in SUGGESTION_FIELD_LABEL_KEYS
				);
			})
			.catch(() => {
				// Advisory: a failed read is simply no panel, never an error the
				// user has to dismiss on top of the invoice they came to work on.
				codingSuggestions = [];
			});
	});

	/* ---------------------------------------------------------------------
	 * Inter-company routing (POST /api/invoices/{id}/route-intercompany)
	 *
	 * Generates the mirror PAYABLE under another entity of this same tenant, so
	 * it is a two-step confirm whose second label names the counterparty — the
	 * action creates a liability under books the user may not be looking at.
	 *
	 * Gated three ways, all of them real:
	 *   - role: admin / ap_manager, exactly what the router's require_roles says;
	 *   - tenancy: `entityStore.multiEntity` (>1 entity), the SAME signal the
	 *     sidebar switcher renders on — a single-entity tenant has no possible
	 *     counterparty, and the endpoint could only ever 400 ("an entity cannot
	 *     bill itself");
	 *   - state: once `intercompany_mirror_id` is set the pairing is settled.
	 *     The backend stamps a counterparty only while unrouted and returns the
	 *     SAME mirror on a repeat call, so re-offering the action would be a
	 *     control that cannot change anything. Show the routed state instead.
	 * ------------------------------------------------------------------- */
	const canRouteIntercompany = $derived(auth.isManager);
	let mirrorInvoiceId = $state<string | null>(invoice.intercompany_mirror_id);
	let counterpartyEntityId = $state<string | null>(invoice.counterparty_entity_id);
	let selectedCounterparty = $state('');
	let icArmed = $state(false);
	let icBusy = $state(false);
	let icError = $state('');

	$effect(() => {
		if (canRouteIntercompany) entityStore.ensureLoaded();
	});

	/**
	 * Candidate counterparties: this tenant's other ACTIVE entities.
	 *
	 * When the entity switcher has a specific entity selected, that IS this
	 * invoice's entity (the list it was opened from was scoped by the same
	 * `X-Entity-ID`), so it is excluded — a subsidiary cannot bill itself. Under
	 * the consolidated "All entities" view the invoice's own entity is not
	 * knowable client-side (`InvoiceResponse` carries no `entity_id`), so every
	 * active entity is offered and the backend's own 400 is surfaced verbatim
	 * rather than guessed at here.
	 */
	let counterpartyOptions = $derived(
		entityStore.entities.filter(
			(e) => e.is_active && e.id !== entityStore.selected?.id
		)
	);
	function entityName(id: string | null): string {
		if (!id) return '';
		return entityStore.entities.find((e) => e.id === id)?.name ?? id;
	}

	async function handleRouteIntercompany() {
		if (!selectedCounterparty) return;
		if (!icArmed) {
			icArmed = true;
			return;
		}
		icBusy = true;
		icError = '';
		try {
			// The response is the MIRROR, not the origin — the origin's own
			// `intercompany_mirror_id` was set by the same call, so the routed
			// state is recorded from the mirror's id and the host list refreshed.
			const mirror = await routeIntercompany(invoice.id, selectedCounterparty);
			mirrorInvoiceId = mirror.id;
			counterpartyEntityId = selectedCounterparty;
			icArmed = false;
			toast(
				m('invoices.modal.intercompany.routedToast', {
					entity: entityName(selectedCounterparty),
				}),
				'success'
			);
			await refreshList();
			await loadAuditLog();
		} catch (e) {
			// The backend's detail is PII-free and specific (self-billing,
			// unknown entity, already routed) — render it rather than inventing
			// copy that would be less accurate.
			icError = e instanceof ApiError ? e.message : m('invoices.modal.intercompany.failed');
			icArmed = false;
		} finally {
			icBusy = false;
		}
	}
	let reference_number = $state(invoice.reference_number ?? '');

	/**
	 * The header form as one comparable value, for "are there unsaved
	 * changes?". Compared as text on purpose: it is an equality check, never
	 * arithmetic, so the amount is not parsed.
	 */
	function headerSnapshot(): string {
		return JSON.stringify([
			vendor, invoice_number, String(amount ?? ''), due_date, po_number, description,
			vendor_address, vendor_tax_id, ship_to_address, String(tax_rate ?? ''),
			payment_method, reference_number, gl_account, cost_center, payment_terms,
			department, project, invoice_date, currency, String(subtotal ?? ''),
			String(tax_amount ?? ''), String(shipping_amount ?? ''), String(discount_amount ?? '')
		]);
	}
	// What the server holds, as last loaded into the form: the open snapshot,
	// moved only when an extraction refills the fields.
	let headerBaseline = $state(headerSnapshot());
	/* eslint-enable svelte/state-referenced-locally */

	let fullscreen = $state(false);
	let formPaneWidth = $state(480);
	let resizing = $state(false);

	function toggleFullscreen() {
		fullscreen = !fullscreen;
		formPaneWidth = fullscreen ? 480 : 600;
	}

	let resizeOverlay: HTMLDivElement | undefined;

	function startResize(e: MouseEvent) {
		if (e.button !== 0) return;
		e.preventDefault();
		e.stopPropagation();
		resizing = true;
		const startX = e.clientX;
		const startWidth = formPaneWidth;

		// Create a full-screen transparent overlay to capture all mouse events
		// This prevents the PDF iframe from stealing them
		const overlay = document.createElement('div');
		overlay.style.cssText = 'position:fixed;inset:0;z-index:9999;cursor:col-resize;';
		document.body.appendChild(overlay);
		resizeOverlay = overlay;

		function onMove(ev: MouseEvent) {
			const delta = startX - ev.clientX;
			formPaneWidth = Math.max(300, Math.min(1200, startWidth + delta));
		}

		function onUp() {
			resizing = false;
			overlay.remove();
			resizeOverlay = undefined;
			window.removeEventListener('mousemove', onMove);
			window.removeEventListener('mouseup', onUp);
		}

		window.addEventListener('mousemove', onMove);
		window.addEventListener('mouseup', onUp);
	}

	let saving = $state(false);
	let submitting = $state(false);
	let reviewing = $state(false);
	let uploadingFile = $state(false);
	let confirmDeleteFile = $state(false);
	let deletingFile = $state(false);
	let fileInput: HTMLInputElement | undefined = $state();
	let showRejectForm = $state(false);
	let rejectReason = $state('');
	let selectedApproverId = $state('');

	// Whether to show the approver picker on submit
	let needsApproverSelect = $derived(
		// `POST /{id}/assign` is admin/ap_manager; an entry-only caller (a clerk,
		// or a custom role holding only entry) submits unassigned. Keyed on the
		// manage roles like the server's `is_entry_only`, not on `isClerkOnly`,
		// which a clerk with any second role fails.
		auth.hasAnyRole(...INVOICE_MANAGE_ROLES) &&
		status === 'new' &&
		activeSteps.approval &&
		activeSteps.approval_config?.approver_strategy === 'manual'
	);

	/**
	 * Load the people this invoice can be assigned to for review.
	 *
	 * `GET /api/invoices/assignable-reviewers` is the ONLY source. The picker
	 * used to fall back to `GET /api/admin/users`, which is admin-only: for
	 * every other role that call 403'd, the list stayed empty with nothing
	 * catching the rejection, and Submit was disabled forever — so an
	 * ap_manager or cfo (both of whom the backend lets submit, and the manager
	 * assign) could not advance a single invoice on a workflow whose approval
	 * step is `approver_strategy: "manual"`. That is the seeded default.
	 *
	 * The reviewer endpoint gates on exactly what `POST /invoices/{id}/assign`
	 * gates on, so a CFO gets a 403 from it too — deliberately, since a CFO
	 * cannot call assign either. That is why the fallback's removal costs
	 * nothing and why the submit-UNASSIGNED path below is load-bearing rather
	 * than a nicety: an empty picker is a normal outcome, not a failure.
	 *
	 * `fetchAssignableReviewers` resolves `false` rather than throwing — a
	 * failure is state the picker renders (see `approverNote`). The `.catch` is
	 * there for the fire-and-forget rule (`utils/storeLoadRejection.test.ts`),
	 * which is textual and blunt on purpose, not because this can reject.
	 *
	 * The approval-chain stepper below (`chainLevels`) reuses this same
	 * directory to resolve a named approver's id to a display name — it's the
	 * correct source (active users holding `invoice.approve`), not a
	 * coincidence of reuse.
	 */
	$effect(() => {
		if (needsApproverSelect || chainLevels.length > 0 || canAssignReviewer) {
			adminStore.fetchAssignableReviewers().catch(() => {});
		}
	});

	/**
	 * Who can be assigned THIS invoice: the same directory, less whoever
	 * segregation of duties refuses as its approver (the uploader, anyone who
	 * shaped its figures, a receiver or inspector of its goods), which
	 * `POST /{id}/assign` refuses too (issue #804). Read into the modal, not
	 * the shared store, because the invoice list's "Assigned to" filter reads
	 * the store and must keep naming everyone. `null` until it lands; a failed
	 * read leaves the unscoped list to the picker and draws no "nobody else"
	 * note, since an unknown is never shown as nobody.
	 */
	let invoiceReviewers = $state<AssignableReviewer[] | null>(null);
	$effect(() => {
		if (!(needsApproverSelect || canAssignReviewer) || !invoice.id) return;
		const id = invoice.id;
		api
			.get<AssignableReviewer[]>(
				`/api/invoices/assignable-reviewers?invoice_id=${encodeURIComponent(id)}`
			)
			.then(
				(rows) => {
					if (invoice.id === id) invoiceReviewers = rows;
				},
				() => {
					if (invoice.id === id) invoiceReviewers = null;
				}
			);
	});

	/**
	 * Assign (or reassign) an invoice already in review.
	 *
	 * The picker above lives on Submit, at `new`. An invoice that reaches
	 * `ready_for_review` any other way never passes it: an extraction run by
	 * a manager advances straight to review, as do CSV import, email intake,
	 * the supplier portal and a resubmit. Those used to sit with "Assigned
	 * To: —" and no control anywhere to route them, even with an eligible
	 * approver in the workspace (issue #804). `POST /{id}/assign` takes
	 * exactly this status and these roles (`api/workflow.py::assign_reviewer`,
	 * `GET /assignable-reviewers`), so the control is offered on the same
	 * terms.
	 */
	const REVIEW_ASSIGN_ROLES = ['admin', 'ap_manager'] as const;
	let canAssignReviewer = $derived(
		status === 'ready_for_review' && auth.hasAnyRole(...REVIEW_ASSIGN_ROLES)
	);
	let assignChoice = $state('');
	let assigning = $state(false);
	async function assignReviewer() {
		if (!assignChoice) return;
		assigning = true;
		try {
			const updated = await api.post<Invoice & { reviewer_notified: boolean }>(
				`/api/invoices/${invoice.id}/assign`,
				{ user_id: assignChoice }
			);
			adoptServerInvoice(updated);
			assignChoice = '';
			// Says whether the reviewer was told, from the server's own answer
			// (sandbox finding F08): "assigned" alone let the assigner assume
			// they knew.
			const name = updated.assigned_to ?? '';
			if (updated.reviewer_notified) {
				toast(m('invoices.modal.review.assigned', { name }), 'success');
			} else {
				toast(m('invoices.modal.review.assignedNotNotified', { name }), 'warning');
			}
			void loadVerdicts();
			// The assignment is an audit row: show it now, not on the next open.
			void loadAuditLog();
		} catch (err) {
			toast(err instanceof Error ? err.message : m('invoices.modal.review.assignFailed'), 'error');
		} finally {
			assigning = false;
		}
	}

	/**
	 * Multi-level approval-chain progress (`state_data.approval_levels` on the
	 * invoice's `WorkflowInstance` — backend/app/services/approval_chain.py) —
	 * which levels are done, who's approved, who's still pending. `null` for
	 * an invoice with no chain (manual/specific/auto strategy) or no workflow
	 * instance yet (`new`).
	 */
	let workflowInstance = $state<WorkflowInstanceDetail | null>(null);
	let chainState = $derived(workflowInstance?.state_data?.approval_levels ?? null);
	let chainLevels = $derived(chainState?.levels ?? []);
	let chainCurrentLevel = $derived(chainState?.current_level ?? 0);

	async function loadWorkflowInstance() {
		try {
			workflowInstance = await getInvoiceWorkflowInstance(invoice.id);
		} catch {
			// non-critical — modal still works without the chain-progress stepper
			workflowInstance = null;
		}
	}

	function resolveApproverName(userId: string): string {
		const match = adminStore.assignableReviewers.find((u) => u.id === userId);
		return match?.full_name ?? m('invoices.modal.chain.unknownApprover');
	}

	function chainStatusLabel(chainStepStatus: 'done' | 'current' | 'pending'): string {
		if (chainStepStatus === 'done') return m('invoices.modal.chain.statusDone');
		if (chainStepStatus === 'current') return m('invoices.modal.chain.statusCurrent');
		return m('invoices.modal.chain.statusPending');
	}

	function chainProgressLabel(approved: number, required: number): string {
		return m('invoices.modal.chain.progress', { approved, required });
	}

	/** Who the picker offers: active assignable reviewers other than the
	 *  submitter. */
	let reviewerOptions = $derived(
		(invoiceReviewers ?? adminStore.assignableReviewers).filter(
			(u) => u.is_active && u.id !== auth.user?.id
		)
	);
	// The in-review assign control's choices: the same people, less whoever
	// already holds the invoice.
	let assignOptions = $derived(reviewerOptions.filter((u) => u.id !== liveAssignedToId));

	/** Only block Submit while there is genuinely someone to pick. An empty
	 *  list — because the lookup failed, or because this tenant has no other
	 *  active user — must not be a dead end: `POST /invoices/{id}/complete`
	 *  moves the invoice to `ready_for_review` with no assignee, and an
	 *  unassigned invoice is reviewable by any approver. */
	let approverRequired = $derived(needsApproverSelect && reviewerOptions.length > 0);
	// Submit is held back ONLY because no approver is picked yet — the case the
	// footer explains in words next to the disabled button.
	let awaitingApprover = $derived(approverRequired && !selectedApproverId);

	/** Explain the missing picker — but only once the lookup has settled, so a
	 *  slow response doesn't flash a "no reviewers" note that is then wrong. */
	let approverNote = $derived.by(() => {
		if (!needsApproverSelect || !adminStore.reviewersLoaded || reviewerOptions.length > 0) {
			return '';
		}
		return adminStore.reviewersErrored
			? m('invoices.modal.approverUnavailable')
			: m('invoices.modal.approverNone');
	});

	// The role gates every invoice WRITE behind this modal carries on the
	// server (`backend/app/api/invoice_entry.py`). `PATCH /api/invoices/{id}`
	// (Save, and the pre-save inside Submit), `PUT /{id}/line-items`, the file
	// routes, `POST /{id}/extract` and `/reset-extraction` take any ENTRY role
	// — `ap_clerk` included — but hold an entry-only caller (no manage role)
	// to the entry window, which closes at submit. Mirror the server's own
	// any-of lists rather than their complement, so a custom-role user holding
	// none of them is offered nothing that 403s.
	let canManageInvoice = $derived(auth.hasAnyRole(...INVOICE_MANAGE_ROLES));
	let canEnterInvoice = $derived(auth.hasAnyRole(...INVOICE_ENTRY_ROLES));
	let inEntryWindow = $derived(
		inInvoiceEntryWindow(status, invoice.approved_by, invoice.approval_date)
	);
	let canWrite = $derived(
		canEnterInvoice && (canManageInvoice || inEntryWindow)
	);
	// A document the AI could not read, never approved: keying it in and saving
	// takes it to draft (decisions §697). A failed ERP push carries an approval.
	let failedRead = $derived(status === 'failed' && !invoice.approved_by && !invoice.approval_date);
	let tookOverFailedRead = $state(false);
	// The save just made this bill a duplicate of an earlier one: the dialog
	// stays open on the warning that names it (sandbox journey F05).
	let savedAsNewDuplicate = $state(false);
	function isFlaggedDuplicate(warnings: Invoice['warnings']): boolean {
		return (warnings ?? []).some((w) => w.code === 'duplicate_invoice_number');
	}
	let isDone = $derived(status === 'done' || status === 'sent_to_erp');
	let isExtracting = $derived(status === 'pending');
	let resettingExtraction = $state(false);

	async function handleResetExtraction() {
		resettingExtraction = true;
		try {
			await api.post(`/api/invoices/${invoice.id}/reset-extraction`, {});
			adoptServerInvoice(await api.get<Invoice>(`/api/invoices/${invoice.id}`));
			await refreshList();
			status = 'failed' as typeof status;
			extracting = false;
			extractionStatus = '';
			toast(m('invoices.modal.toast.extractionReset'), 'success');
		} catch (err) {
			toast(err instanceof Error ? err.message : m('invoices.modal.toast.resetFailed'), 'error');
		} finally {
			resettingExtraction = false;
		}
	}
	let isErpStatus = $derived(
		status === 'sending_to_erp' || status === 'sent_to_erp' || status === 'posted_in_erp' ||
		status === 'payment_scheduled' || status === 'paid'
	);
	let retryingErp = $state(false);
	let canExtract = $derived(
		canWrite &&
			extractionAllowed(status, invoice.approved_by, invoice.approval_date) &&
			currentFileUrl
	);
	let extracting = $state(false);
	// Upload / Replace / Delete: the server's `manage_file` verdict (the entry
	// roles, a clerk's entry window, and the document lock from `approved` on —
	// decisions §363), declared below with the other verdicts. Which button
	// shows is whether there is a file, not a rule.
	let isReadyForReview = $derived(status === 'ready_for_review');
	// Whether to offer Approve / Reject / Submit / Retry ERP is the SERVER's
	// verdict (`GET /api/invoices/{id}/review-actions`, run from the very gates
	// `/approve`, `/reject`, `/complete` and `/retry-erp` enforce), never a rule
	// restated here. The page used to check only the status and a role, so the
	// uploader, a non-named approver and an ap_manager over the CFO limit were
	// all shown an Approve that could only 403 (issue #575), and a manager was
	// offered "Send to ERP" / "Retry" on an invoice the ERP export gate refuses
	// (an open duplicate, a live payment, a held vendor) and learned why only
	// from the 409. `undefined` = not yet answered = offer nothing.
	let verdicts = $state<InvoiceActionVerdicts | undefined>(undefined);
	// The verdict read failed: stated above the form with a Retry (`ui/LoadError`)
	// rather than leaving every money field, file control and workflow action
	// silently disabled. Still fail closed — `verdicts` is `undefined` here.
	let verdictsFailed = $state(false);
	// The invoice + status the held `verdicts` judged. Not reactive: it only
	// decides whether a re-ask may keep the previous answer on screen.
	let verdictsJudged: { id: string; status: string } | null = null;
	const verdictsSequence = createRequestSequencer();
	async function loadVerdicts() {
		const ticket = verdictsSequence.start();
		const judging = { id: invoice.id, status };
		verdictsFailed = false;
		// A re-ask for the SAME invoice at the SAME status (a save moved only
		// `loadedVersion`) keeps the previous verdict until the new one lands:
		// resetting it would disable, mid-edit, the very input the reader is
		// focused in, and re-enable it a round trip later. A new status is a
		// different question (approval freezes the money fields), so that drops
		// the old answer and fails closed until the server says otherwise.
		if (verdictsJudged?.id !== judging.id || verdictsJudged.status !== judging.status) {
			verdicts = undefined;
		}
		try {
			const verdict = await getReviewActions(invoice.id);
			if (!verdictsSequence.canCommit(ticket)) return;
			verdicts = verdict;
			verdictsJudged = judging;
			// A read began after the copy this modal opened with: show it as one
			// opened on an Extracting row, fields held until it lands.
			if (verdict.edit_financials?.code === INVOICE_STILL_EXTRACTING && status !== 'pending') {
				status = 'pending' as typeof status;
				void pollForCompletion();
			}
		} catch {
			if (!verdictsSequence.canCommit(ticket)) return;
			// Unknown stays unknown: no decision is offered on a verdict the
			// server never gave — and a stale one is not carried past a failed
			// re-ask either.
			verdicts = undefined;
			verdictsJudged = null;
			verdictsFailed = true;
		}
	}
	// Re-asked whenever the version this modal holds moves (`loadedVersion`
	// advances on every save here) or its status does: a corrected amount or PO
	// can change the approval gates' answer, and the approve POST carries no
	// corrections of its own — it signs the saved version.
	$effect(() => {
		void loadedVersion;
		void status;
		if (invoice.id) void loadVerdicts();
		else {
			verdicts = undefined;
			verdictsJudged = null;
			verdictsFailed = false;
		}
	});
	// Assignment is routing, not authority (decisions §564): the verdict alone
	// decides whether Approve / Reject are offered. When the invoice is someone
	// else's, the footer says so beside the buttons instead of hiding them.
	let assignedTo = $derived(
		assignedElsewhere(
			{ assigned_to_id: liveAssignedToId, assigned_to: liveAssignedTo },
			auth.user?.id
		)
	);
	let canReview = $derived(
		isReadyForReview && (isOffered(verdicts?.approve) || isOffered(verdicts?.reject))
	);
	// The reason to show beside a DISABLED Approve — never for
	// `role_not_permitted`, where the button is not rendered at all.
	let approveRefusal = $derived(
		isOffered(verdicts?.approve) ? (verdicts?.approve ?? null) : null
	);
	// Nobody but the reader holds `invoice.approve`, and the reader may not
	// approve this one (segregation, a limit): a second person has to. The
	// one-person workspace already says so through its refusal
	// (`ApprovalRefusal`, `params.sole_user`, decisions §672), so this covers
	// a workspace whose other members cannot approve. Only once the reviewer
	// list settled cleanly: an unknown is never drawn as "nobody".
	let noOtherApprover = $derived(
		canAssignReviewer &&
			invoiceReviewers !== null &&
			reviewerOptions.length === 0 &&
			approveRefusal !== null &&
			!isSoleUserSegregation(approveRefusal ?? undefined)
	);
	let canInviteUsers = $derived(auth.isAdmin || auth.can(PERM_USER_MANAGE));
	// What each decision button's `aria-describedby` names: the assignee note
	// (so a screen-reader user hears whose invoice it is before acting), and
	// for Approve its refusal when disabled.
	// The note renders unless the reader is refused AND the assignee has no
	// name to give (then there is nothing true to add beside the refusal).
	let assignedNoteShown = $derived(!!assignedTo && (!approveRefusal || !!assignedTo.name));
	let approveDescribedBy = $derived(
		[approveRefusal ? 'approve-refusal' : null, assignedNoteShown ? 'review-assigned-elsewhere' : null]
			.filter(Boolean)
			.join(' ') || undefined
	);
	let rejectDescribedBy = $derived(assignedNoteShown ? 'review-assigned-elsewhere' : undefined);
	// The verdict for an invoice in review is still on its way: the footer's
	// review region shows that, rather than the "Assigned to X for review."
	// line it would swap for the buttons a moment later. Fail closed: nothing
	// is offered until the answer lands, and a failed read falls back to the
	// line (the form's LoadError says why).
	let verdictsLoading = $derived(
		isReadyForReview && !!invoice.id && verdicts === undefined && !verdictsFailed
	);
	// `POST /{id}/complete` (Submit / Send to ERP / Mark Complete). Hidden for
	// a status it does not advance — not something the reader can act on, like
	// `role_not_permitted` — and otherwise rendered, disabled with the reason
	// when refused (a clerk past the entry window, an ERP export refusal).
	let completeVerdict = $derived(verdicts?.complete);
	let submitOffered = $derived(
		isOffered(completeVerdict) && completeVerdict?.code !== INVOICE_NOT_COMPLETABLE
	);
	let submitRefusal = $derived(submitOffered ? (completeVerdict ?? null) : null);
	// `POST /{id}/retry-erp`, the same way: hidden unless this is an approved
	// invoice's failed push.
	let retryVerdict = $derived(verdicts?.retry_erp);
	let retryOffered = $derived(
		isOffered(retryVerdict) && retryVerdict?.code !== INVOICE_NOT_ERP_RETRYABLE
	);
	let retryRefusal = $derived(retryOffered ? (retryVerdict ?? null) : null);
	// `POST /{id}/resubmit` ("Resubmit for review"): only on a rejected invoice
	// — the status refusal hides it — and disabled with the reason otherwise
	// (a clerk on an invoice that was approved before it was rejected).
	let resubmitVerdict = $derived(verdicts?.resubmit);
	let resubmitOffered = $derived(
		isOffered(resubmitVerdict) && resubmitVerdict?.code !== INVOICE_NOT_RESUBMITTABLE
	);
	let resubmitRefusal = $derived(resubmitOffered ? (resubmitVerdict ?? null) : null);
	let resubmitting = $state(false);
	// `POST /{id}/recall-approval` ("Recall Approval", decisions §374): only on
	// an approved invoice or an approved invoice's failed push — the status
	// refusal hides it — and disabled with the reason otherwise (a bill the
	// ERP may hold, a live payment or card). Opens the shared reason dialog.
	let recallVerdict = $derived(verdicts?.recall_approval);
	let recallOffered = $derived(
		isOffered(recallVerdict) && recallVerdict?.code !== INVOICE_NOT_RECALLABLE
	);
	let recallRefusal = $derived(recallOffered ? (recallVerdict ?? null) : null);
	let showRecallDialog = $state(false);

	// `POST /{id}/replace-approval-steps` (decisions §945): the verdict is there
	// only while the invoice's own steps are what stops its approval.
	let replaceStepsVerdict = $derived(verdicts?.replace_steps);
	let replaceStepsOffered = $derived(isOffered(replaceStepsVerdict));
	let showReplaceStepsDialog = $state(false);
	const replaceStepsModal = () => import('#lib/components/modals/ReplaceApprovalStepsModal.svelte');
	// `POST /{id}/void-erp` ("Void Bill in ERP", decisions §595): only while the
	// invoice holds a bill in the ERP — `erp_void_no_bill` hides it — and
	// disabled with the reason otherwise (a draft-only ERP, a void already
	// running, a role). Opens its own reason dialog.
	let voidErpVerdict = $derived(verdicts?.void_erp);
	let voidErpOffered = $derived(
		!!invoice.erp_document_id &&
			isOffered(voidErpVerdict) &&
			voidErpVerdict?.code !== ERP_VOID_NO_BILL
	);
	let voidErpRefusal = $derived(voidErpOffered ? (voidErpVerdict ?? null) : null);
	let showVoidErpDialog = $state(false);
	let canManageFile = $derived(isAllowed(verdicts?.manage_file));
	// The one refusal worth stating where the file controls were: the frozen
	// document. A role or a clerk's closed window just hides them.
	let documentLocked = $derived(verdicts?.manage_file?.code === INVOICE_DOCUMENT_LOCKED);

	let submitLabel = $derived.by(() => {
		if (status === 'new' && activeSteps.approval) return m('invoices.modal.submit.forReview');
		if (status === 'approved' && activeSteps.erp_export) return m('invoices.modal.submit.toErp');
		return m('invoices.modal.submit.markComplete');
	});

	let missingFields = $derived.by(() => {
		const missing: string[] = [];
		if (!vendor.trim()) missing.push(m('invoices.modal.field.vendor'));
		if (!invoice_number.trim()) missing.push(m('invoices.modal.field.invoiceNumber'));
		// `amount` is money, so "is there a usable figure here?" is a predicate —
		// `isPositiveAmount`, not `<= 0` on a value that may be an exact string.
		if (!isPositiveAmount(amount)) missing.push(m('invoices.modal.field.amount'));
		return missing;
	});

	let canSubmit = $derived(submitOffered && missingFields.length === 0);

	// The amount, payee, invoice number, PO number, payment method and line items
	// freeze once the invoice is approved —
	// and stay frozen at a failed ERP push after approval, which `/retry-erp`
	// re-pushes with no new approval (decisions §370). Whether they are frozen
	// for this reader right now is the SERVER's `edit_financials` verdict
	// (`api/invoice_entry.edit_financials_refusal`, the very check `PATCH` and
	// `PUT /line-items` refuse with), never a status list restated here: the
	// copy this replaced missed the failed push, so the modal would have sent
	// the frozen fields and 409'd every save. `vendor` is frozen too: re-saving
	// it re-runs the vendor matcher and re-points `Invoice.vendor_id`, where the
	// payment run reads the payee's bank details.
	// Both Save and the workflow-submit button ("Send to ERP" / Mark Complete)
	// reuse this field write, so once locked we send only the non-financial
	// metadata (GL coding, addresses, notes) — otherwise every write to an
	// approved invoice fails and, in particular, "Send to ERP" never fires.
	// Fail closed: until the verdict arrives the fields are locked — rendered
	// disabled, so nothing typed is silently dropped from a save.
	let financialsVerdict = $derived(verdicts?.edit_financials);
	let financiallyLocked = $derived(!isAllowed(financialsVerdict));
	// The one refusal worth stating beside the fields: the lock itself. A role
	// or a clerk's closed window is already why nothing here can be saved.
	// The way out is named only when the server says it is open: "recall the
	// approval" while `recall_approval` is allowed, otherwise the plain freeze
	// sentence — from `sent_to_erp` on the recall is always refused, and a
	// refused-but-offered recall (a bill the ERP may hold, a live payment or
	// card) states its own reason beside the Recall Approval button.
	let financialsLockedNote = $derived(
		financialsVerdict?.code !== INVOICE_FINANCIALLY_LOCKED
			? ''
			: isAllowed(recallVerdict)
				? m('invoices.modal.financialsLocked.recall')
				: refusalText(financialsVerdict, m)
	);
	// The payment freeze (decisions §857, §863): an invoice with a payment row,
	// in any status, keeps its money (header amounts, tax rate, currency, line
	// figures) and its payee (vendor, payment method) — the server's
	// `edit_amounts` / `edit_payee` verdicts, read beside the approval lock
	// above. GL coding, notes and descriptions stay open, so a recalled,
	// paid-then-voided invoice can still be re-coded. Fails closed like the
	// lock: until the verdicts land those fields are disabled.
	let fieldFreeze = $derived(invoiceFieldFreeze(verdicts, financiallyLocked));
	let paidFrozenNote = $derived(fieldFreeze.paidNote ? m('invoices.modal.paidFrozen') : '');
	// Whether ANY header field can be saved from here: the role and the
	// clerk's entry window (`canWrite`), a status Save is still offered on, and
	// no extraction about to overwrite the form. Otherwise every field is
	// disabled — it used to stay typeable with nothing that could save it —
	// and `readOnlyNote` says why.
	let extractionRunning = $derived(isExtracting || extracting);
	let fieldsEditable = $derived(canWrite && !isDone && !extractionRunning);
	// `PUT /{id}/line-items`: the same verdict — its door is the same check.
	let canEditLines = $derived(fieldsEditable && !financiallyLocked);
	// On a paid invoice the lines' descriptions and GL coding stay editable,
	// their figures do not, and no line is added or removed (decisions §863).
	let lineFiguresFrozen = $derived(fieldFreeze.amounts);
	// Save's payload is shaped by that verdict (the money fields go only while
	// `edit_financials` allows them), so Save waits for it: disabled and busy
	// until it lands, and still disabled after a failed read — the LoadError
	// above the form says why and offers Retry. It used to be pressable in that
	// window and PATCH without the amount while reading as ready.
	let saveWait = $derived(verdictWait(verdicts, verdictsFailed, !!invoice.id));

	// Why the form is read-only, when it is and nothing else on screen says so
	// (the extraction banner and the financial-lock note speak for themselves).
	// The entry window is the server's own refusal, read off the
	// `edit_financials` verdict, so the sentence matches what PATCH would say.
	let readOnlyNote = $derived.by(() => {
		if (extractionRunning || fieldsEditable) return '';
		if (!canEnterInvoice) return m('invoices.modal.readOnly.role');
		if (verdicts?.edit_financials?.code === INVOICE_ENTRY_WINDOW_CLOSED || (!canManageInvoice && !inEntryWindow)) {
			return m('invoices.modal.readOnly.entryWindow');
		}
		if (isDone) return m('invoices.modal.readOnly.closed');
		return '';
	});

	// The vendor hint (no picker: `/api/vendors` is closed to `ap_clerk`, the
	// role that keys most invoices). Linked = the name on screen is the one the
	// server resolved to a vendor record; otherwise saving runs the matcher,
	// which creates an unverified vendor when nothing matches
	// (`services/vendor_matching.match_and_link_vendor`).
	let vendorLinked = $derived(!!liveVendorId && vendor.trim() === (savedVendor ?? '').trim());
	// "Matched on save" only where a save can send the vendor.
	let vendorHint = $derived(
		!vendor.trim()
			? ''
			: vendorLinked
				? m('invoices.modal.vendor.linked')
				: !(fieldsEditable && !fieldFreeze.payee)
					? ''
					: vendorExisting
						? m('invoices.modal.vendor.existing')
						: m('invoices.modal.vendor.matchOnSave')
	);

	function blankToNull(value: MoneyAmount): MoneyAmount {
		return value === '' || value === undefined ? null : value;
	}

	function invoiceFieldPayload(): Record<string, unknown> {
		const payload: Record<string, unknown> = {
			due_date,
			invoice_date: invoice_date || null,
			description: description || null,
			vendor_address: vendor_address || null,
			vendor_tax_id: vendor_tax_id || null,
			ship_to_address: ship_to_address || null,
			reference_number: reference_number || null,
			gl_account: gl_account || null,
			cost_center: cost_center || null,
			payment_terms: payment_terms || null,
			department: department || null,
			project: project || null,
			// Optimistic-concurrency token: the `updated_at` this modal loaded
			// alongside `invoice` (a static snapshot — see the `$props()` doc
			// above). Sent back VERBATIM as captured, never round-tripped
			// through a JS `Date` (see the field's own doc in `types/invoice.ts`
			// for why that would false-positive every save).
			expected_updated_at: loadedVersion,
		};
		if (!financiallyLocked) {
			// The invoice number, PO number and payment method freeze with the
			// figures (`_FINANCIAL_FIELDS`): the duplicate check and the ERP bill
			// key on the number, PO matching on the PO, and the rail is what the
			// approver signed for. A blank input is NULL, as for the fields
			// above: an untouched empty input sent as "" used to write a phantom
			// `null -> ""` edit row.
			payload.invoice_number = invoice_number;
			payload.po_number = po_number || null;
		}
		// A paid invoice's payee and money are disabled on screen and left out
		// of the save (decisions §863), as the approval lock leaves them out.
		if (!fieldFreeze.payee) {
			payload.payment_method = payment_method || null;
			payload.vendor = vendor;
		}
		if (!fieldFreeze.amounts) {
			payload.amount = amount;
			payload.tax_rate = tax_rate;
			// Blank is NULL, never `0`: an unstated subtotal is not a zero one.
			payload.subtotal = blankToNull(subtotal);
			payload.tax_amount = blankToNull(tax_amount);
			payload.shipping_amount = blankToNull(shipping_amount);
			payload.discount_amount = blankToNull(discount_amount);
			// Sent only when it says something new: the PATCH may change the
			// currency, never clear it (decisions §460), and echoing the stored
			// code back is no edit (an echo on a failed read would otherwise
			// count as keying it, §697).
			const code = currency.trim().toUpperCase();
			if (code && code !== (invoice.currency ?? '').toUpperCase()) payload.currency = code;
		}
		return payload;
	}

	/**
	 * True (and handled — a confirm-to-reload prompt, never a silent failure)
	 * when `err` is the backend's stale-`expected_updated_at` 409: another user
	 * saved this invoice after this modal loaded it. Distinguished from the
	 * PATCH endpoint's OTHER 409s (immutable status, financially-locked fields)
	 * by the refusal's CODE, never its text: the text is localized at the
	 * transport (`api/codedRefusals.ts`), so the English substring this used to
	 * match was absent in five locales and a reworded server sentence would
	 * have silently dropped the reload prompt in the sixth.
	 */
	function handleStaleConflict(err: unknown): boolean {
		if (!(err instanceof ApiError) || err.status !== 409) return false;
		if (err.code !== INVOICE_STALE_EDIT) return false;
		if (confirm(m('invoices.modal.staleConflict.confirm'))) {
			// Discard this modal's stale edits and let the host reopen it fresh —
			// nothing in this modal re-fetches a single invoice by id.
			refreshList();
			onclose();
		} else {
			toast(m('invoices.modal.toast.staleConflict'), 'error');
		}
		return true;
	}

	/**
	 * Write everything the form holds: the header, then any unsaved line edits.
	 *
	 * Save, Submit and Resubmit all go through here. They used to send the
	 * header alone, so line edits not saved with their own button were dropped
	 * on close without a word. The header goes first so the lines reconcile
	 * against the amount just saved, and its new version is taken before the
	 * lines are sent, so a failure there leaves the modal open on a version
	 * the next Save is not refused as stale. Throws what the PATCH throws;
	 * returns false when the line save failed (that save has said why).
	 */
	async function saveAllEdits(): Promise<boolean> {
		const updated = await invoiceStore.update(invoice.id, invoiceFieldPayload());
		loadedVersion = updated.updated_at;
		liveVendorId = updated.vendor_id;
		savedVendor = updated.vendor;
		const wasDuplicate = isFlaggedDuplicate(liveWarnings);
		liveWarnings = updated.warnings;
		savedAsNewDuplicate = !wasDuplicate && isFlaggedDuplicate(updated.warnings);
		headerBaseline = headerSnapshot();
		// Keying a failed read takes it to draft on the server (decisions §697):
		// follow it, so Submit for review is offered on the next verdict.
		if (status === 'failed' && updated.status === 'new') {
			status = 'new' as typeof status;
			tookOverFailedRead = true;
		}
		if (lineItemsDirty && canEditLines) return saveLineItems({ announce: false });
		return true;
	}

	async function save() {
		saving = true;
		tookOverFailedRead = false;
		try {
			if (!(await saveAllEdits())) return;
			if (savedAsNewDuplicate) {
				toast(m('invoices.modal.toast.savedDuplicate'), 'warning');
				void refreshList();
				return;
			}
			if (tookOverFailedRead) {
				// Stay open: the next step (Submit for review) is in this footer.
				toast(m('invoices.modal.toast.savedAsDraft'), 'success');
				void refreshList();
				return;
			}
			toast(m('invoices.modal.toast.saved'), 'success');
			onclose();
		} catch (err) {
			if (!handleStaleConflict(err)) {
				toast(err instanceof Error ? err.message : m('invoices.modal.toast.saveFailed'), 'error');
			}
		} finally {
			saving = false;
		}
	}

	async function submitDone() {
		submitting = true;
		try {
			// Save any edits first, line items included, then advance the
			// workflow. On an approved invoice `invoiceFieldPayload()` omits the
			// frozen financial fields, so the pre-save no longer 409s and the
			// "Send to ERP" advance runs.
			if (!(await saveAllEdits())) return;
			const result = await api.post<{ id: string; status: string }>(`/api/invoices/${invoice.id}/complete`, {});
			// If manually assigning an approver and invoice moved to ready_for_review
			if (selectedApproverId && result.status === 'ready_for_review') {
				await api.post(`/api/invoices/${invoice.id}/assign`, { user_id: selectedApproverId });
			}
			// A send to the ERP is queued, not done: its outcome — posted, or
			// refused with a reason — lands on the invoice moments later, so the
			// toast says where to look rather than reading as success.
			toast(
				result.status === 'sending_to_erp'
					? m('invoices.modal.toast.sendingToErp')
					: m('invoices.modal.toast.submitted'),
				'success'
			);
			// No refresh here: `onclose()` hands the list back to the host,
			// which refetches it with its own filters (same reason
			// `handleApprove` doesn't refresh either).
			onclose();
		} catch (err) {
			if (handleStaleConflict(err)) return;
			// Don't toast the required-fields refusal — the form highlights those
			// fields already. Keyed on the code, not the (localized) text.
			if (err instanceof ApiError && err.code === INVOICE_REQUIRED_FIELDS_MISSING) return;
			toast(err instanceof Error ? err.message : m('invoices.modal.toast.submitFailed'), 'error');
			// Whatever changed since the verdict (a duplicate `/complete` just
			// found, a payment staged meanwhile) — re-ask, so the footer states
			// the refusal instead of offering the button again.
			void loadVerdicts();
		} finally {
			submitting = false;
		}
	}

	async function handleResubmit() {
		resubmitting = true;
		try {
			// Save the rework first, as Submit does: the reviewer reads the
			// version that goes back into the queue.
			if (!(await saveAllEdits())) return;
			await api.post(`/api/invoices/${invoice.id}/resubmit`, {});
			toast(m('invoices.modal.toast.resubmitted'), 'success');
			// The host refetches with its own filters on close — see `submitDone`.
			onclose();
		} catch (err) {
			if (handleStaleConflict(err)) return;
			toast(err instanceof Error ? err.message : m('invoices.modal.toast.resubmitFailed'), 'error');
			void loadVerdicts();
		} finally {
			resubmitting = false;
		}
	}

	/** After a decision: on to the next invoice when asked and the host has
	 *  one, else close — the host refetches its filtered list either way. */
	function finishDecision(advance: boolean) {
		if (advance && onnext) onnext();
		else onclose();
	}

	async function handleApprove(advance = false) {
		reviewing = true;
		try {
			const prevStatus = status;
			// The version this modal loaded: the server refuses the approval if
			// the invoice changed since, rather than signing figures the approver
			// never saw (`backend/app/api/invoice_version.py`).
			const result = await api.post<Invoice>(`/api/invoices/${invoice.id}/approve`, {
				expected_updated_at: loadedVersion
			});
			// A multi-level approval chain (services/review.py::approve_invoice)
			// stays in `ready_for_review` until every level is satisfied — the
			// backend recorded this approval on the current level (writing an
			// `invoice.approval_step` audit row, not `invoice.approved`) but the
			// invoice hasn't moved. Distinguishing that from a final approval is
			// the whole point: an approver who thinks their sign-off just sent
			// the invoice onward, when in fact two more people still need to act,
			// is the exact "chain progress is invisible" gap this closes.
			if (result.status === prevStatus) {
				await loadWorkflowInstance();
				const state = workflowInstance?.state_data?.approval_levels;
				const activeLevel =
					state && !chainIsComplete(state) ? state.levels[state.current_level] : undefined;
				const remaining = activeLevel ? chainLevelRemaining(activeLevel) : null;
				toast(
					remaining !== null
						? m('invoices.modal.toast.approvedPartial', { n: remaining })
						: m('invoices.modal.toast.approvedPartialGeneric'),
					'success'
				);
			} else {
				toast(m('invoices.modal.toast.approvedFinal'), 'success');
			}
			// The host (/invoices) refetches the list with ITS active filters
			// in closeInvoiceModal, so refreshing here would only race that
			// refetch — and any refresh that skipped the host's filters would
			// leave the just-approved row visible under an active status chip.
			// Every close-then-refresh handler below follows this shape.
			finishDecision(advance);
		} catch (err) {
			if (err instanceof ApiError && err.code === INVOICE_STALE_APPROVAL) {
				// Nothing was approved. This modal's copy is the stale one and
				// nothing here re-fetches a single invoice by id, so drop it and
				// let the host reopen the current version for a fresh review.
				toast(err.message, 'error');
				refreshList();
				onclose();
				return;
			}
			toast(err instanceof Error ? err.message : m('invoices.modal.toast.approveFailed'), 'error');
			// Whatever changed between the verdict and the click (a colleague's
			// approval, a delegation ending) — re-ask, so the panel stops
			// offering what the server just refused.
			void loadVerdicts();
		} finally {
			reviewing = false;
		}
	}

	async function handleReject(advance = false) {
		if (!rejectReason.trim()) return;
		reviewing = true;
		try {
			await api.post(`/api/invoices/${invoice.id}/reject`, { reason: rejectReason.trim() });
			toast(m('invoices.modal.toast.rejected'), 'success');
			// Host refetches with its active filters on close (see approve).
			finishDecision(advance);
		} catch (err) {
			toast(err instanceof Error ? err.message : m('invoices.modal.toast.rejectFailed'), 'error');
		} finally {
			reviewing = false;
		}
	}

	async function handleRetryErp() {
		retryingErp = true;
		try {
			await api.post(`/api/invoices/${invoice.id}/retry-erp`, {});
			toast(m('invoices.modal.toast.erpRetryInitiated'), 'success');
			// The host refetches with its filters on close — see `submitDone`.
			onclose();
		} catch (err) {
			toast(err instanceof Error ? err.message : m('invoices.modal.toast.retryFailed'), 'error');
			void loadVerdicts();
		} finally {
			retryingErp = false;
		}
	}

	let extractionStatus = $state('');

	async function handleExtract() {
		extracting = true;
		extractionStatus = m('invoices.modal.extraction.triggering');
		try {
			await api.post(`/api/invoices/${invoice.id}/extract`, {});
			// The server moved it to Extracting: the fields lock until the read
			// lands (`fieldsEditable`), so nothing typed meanwhile is overwritten.
			status = 'pending' as typeof status;
			extractionStatus = m('invoices.modal.extraction.extractingFields');
			await pollForCompletion();
		} catch (err) {
			toast(err instanceof Error ? err.message : m('invoices.modal.toast.extractionFailed'), 'error');
			extracting = false;
			extractionStatus = '';
		}
	}

	/**
	 * Set when this modal is destroyed, so `pollForCompletion` can stop.
	 *
	 * The poll runs for minutes and nothing blocks Close while it does, so it
	 * routinely outlives its component. When it did, it kept polling a closed
	 * modal and then refreshed the invoice list — unfiltered. The host has
	 * already re-applied its filters by then, so seconds after closing, the list
	 * silently widened to every status while the chips still showed a filter,
	 * and the store's `lastParams` reset so Load-more paged the wrong set.
	 * Every `await` in the poll re-checks this before touching the network or
	 * any shared state. Not `$state` — nothing renders it.
	 */
	let pollCancelled = false;
	$effect(() => {
		return () => {
			pollCancelled = true;
		};
	});
	// Opened on an invoice whose extraction is still running: watch it, so the
	// form fills in when it lands instead of sitting on the pre-read snapshot.
	$effect(() => {
		if (untrack(() => status) === 'pending') void pollForCompletion();
	});

	/**
	 * Watch a running extraction until it ends, then refill the form from it.
	 *
	 * Two callers: Extract / Re-extract here, and opening an invoice that is
	 * already Extracting (an upload still in the queue), which used to show an
	 * editable form that never updated while the AI was about to overwrite it.
	 * The fields stay disabled while `status` is `pending` (`fieldsEditable`),
	 * so the refill below overwrites nothing the user typed. One poll at a
	 * time: a second caller while one runs just shares it. The schedule is the
	 * invoice list's (`utils/extractionWatch.ts`).
	 */
	let pollRunning = false;
	async function pollForCompletion() {
		if (pollRunning) return;
		pollRunning = true;
		try {
			await pollUntilSettled();
		} finally {
			pollRunning = false;
		}
	}

	async function pollUntilSettled() {
		const started = Date.now();
		for (const delay of extractionWatchDelays()) {
			await new Promise(r => setTimeout(r, delay));
			if (pollCancelled) return;

			try {
				const updated = await api.get<Invoice>(`/api/invoices/${invoice.id}`);
				if (pollCancelled) return;

				if (updated.status !== 'pending') {
					// Extraction finished — update the modal fields with extracted data
					adoptServerInvoice(updated);
					vendor = updated.vendor || vendor;
					invoice_number = updated.invoice_number || invoice_number;
					amount = updated.amount ? moneyInputText(updated.amount, updated.currency) : amount;
					due_date = updated.due_date || due_date;
					invoice_date = updated.invoice_date || invoice_date;
					if (updated.currency) {
						currency = updated.currency;
						currencyTouched = true;
					}
					subtotal = updated.subtotal != null ? moneyInputText(updated.subtotal, updated.currency) : subtotal;
					tax_amount = updated.tax_amount != null ? moneyInputText(updated.tax_amount, updated.currency) : tax_amount;
					shipping_amount = updated.shipping_amount != null ? moneyInputText(updated.shipping_amount, updated.currency) : shipping_amount;
					discount_amount = updated.discount_amount != null ? moneyInputText(updated.discount_amount, updated.currency) : discount_amount;
					po_number = updated.po_number || po_number;
					description = updated.description || description;
					status = updated.status as typeof status;
					vendor_address = updated.vendor_address ?? vendor_address;
					vendor_tax_id = updated.vendor_tax_id ?? vendor_tax_id;
					ship_to_address = updated.ship_to_address ?? ship_to_address;
					tax_rate = updated.tax_rate ?? tax_rate;
					payment_method = updated.payment_method ?? payment_method;
					reference_number = updated.reference_number ?? reference_number;
					gl_account = updated.gl_account ?? gl_account;
					cost_center = updated.cost_center ?? cost_center;
					payment_terms = updated.payment_terms ?? payment_terms;
					department = updated.department ?? department;
					project = updated.project ?? project;
					// What the server now holds is the form's new baseline: the
					// refill is not an unsaved change of the user's.
					headerBaseline = headerSnapshot();

					// Refresh the invoice list, audit log, and line items. Re-check
					// first: the field writes above are component-local, but this
					// touches the host's shared list, so a close during the last
					// await must not reach it.
					if (pollCancelled) return;
					await refreshList();
					await loadLineItems();
					await loadExtractionConfidence();
					await loadAuditLog();

					if (updated.status === 'ready_for_review') {
						toast(m('invoices.modal.toast.extractionComplete'), 'success');
					} else if (
						updated.status === 'new' &&
						!(updated.warnings ?? []).some((w) => w.type === 'ai_reading_paused')
					) {
						// An AP clerk's read lands back in draft (decisions §667): the
						// fields are theirs to check, then Submit for review. (A paused
						// AI read also lands at `new`; its own warning says why.)
						toast(m('invoices.modal.toast.extractionCompleteDraft'), 'success');
					} else if (updated.status === 'failed') {
						await announceExtractionFailure();
					}

					extracting = false;
					extractionStatus = '';
					return;
				}

				// Seconds since the watch began — it once printed the poll count,
				// half the elapsed time at a 2 s interval.
				extractionStatus = m('invoices.modal.extraction.extractingProgress', {
					n: Math.round((Date.now() - started) / 1000)
				});
			} catch {
				// Poll failed — keep trying
			}
		}

		// Timeout
		if (pollCancelled) return;
		extracting = false;
		extractionStatus = '';
		toast(m('invoices.modal.toast.extractionTimeout'), 'warning');
		await refreshList();
	}

	async function handleFileSelected(e: Event) {
		const input = e.target as HTMLInputElement;
		const file = input.files?.[0];
		if (!file) return;
		const isReplace = !!currentFileUrl;
		uploadingFile = true;
		try {
			const response = await api.upload<Invoice>(
				`/api/invoices/${invoice.id}/file`,
				file,
				undefined,
				isReplace ? 'PUT' : 'POST'
			);
			currentFileUrl = response.file_url;
			loadedVersion = response.updated_at;
			invoiceStore.patchLocal(invoice.id, { file_url: response.file_url });
			toast(isReplace ? m('invoices.modal.toast.fileReplaced') : m('invoices.modal.toast.fileUploaded'), 'success');
			await loadAuditLog();
		} catch (err) {
			toast(err instanceof Error ? err.message : m('invoices.modal.toast.fileActionFailed'), 'error');
		} finally {
			uploadingFile = false;
			input.value = '';
		}
	}

	async function handleDeleteFile() {
		if (!confirmDeleteFile) {
			confirmDeleteFile = true;
			return;
		}
		deletingFile = true;
		try {
			await api.delete(`/api/invoices/${invoice.id}/file`);
			currentFileUrl = null;
			invoiceStore.patchLocal(invoice.id, { file_url: null });
			toast(m('invoices.modal.toast.fileDeleted'), 'success');
			await loadAuditLog();
		} catch (err) {
			toast(err instanceof Error ? err.message : m('invoices.modal.toast.fileActionFailed'), 'error');
		} finally {
			deletingFile = false;
			confirmDeleteFile = false;
		}
	}

	function handleFileActionsWindowClick(e: MouseEvent) {
		if (confirmDeleteFile && !(e.target as HTMLElement).closest('.row-action')) {
			confirmDeleteFile = false;
		}
	}

	// ---------------------------------------------------------------- e-invoice
	//
	// `GET /api/invoices/{id}/einvoice?format=…` generates a standards-compliant
	// document (UBL 2.1 / CII, or one of the four national dialects) and is open
	// to all four roles. It 422s a tax-invalid invoice on purpose — an AP user
	// must not emit a non-compliant document — so the refusal is the
	// interesting outcome, not an edge case: it goes to a persistent alert
	// region beside the control, not a toast that fades before it's read.

	let einvoiceBusy = $state<EInvoiceFormat | null>(null);
	let einvoiceError = $state<{
		format: EInvoiceFormat;
		/** 422 — the document is not valid for this dialect (vs. any other failure). */
		invalid: boolean;
		detail: string;
		issues: EInvoiceValidationIssue[];
	} | null>(null);

	function einvoiceFormatLabel(format: EInvoiceFormat): string {
		const opt = E_INVOICE_FORMATS.find((f) => f.format === format);
		return opt ? m(opt.labelKey) : format;
	}

	async function handleEinvoiceDownload(format: EInvoiceFormat) {
		einvoiceError = null;
		einvoiceBusy = format;
		try {
			const blob = await downloadEInvoice(invoice.id, format);
			triggerDownload(blob, einvoiceFilename(format, invoice.invoice_number || invoice.id));
		} catch (err) {
			// `api.downloadBlob` already ran the body through `formatApiDetail`,
			// which renders the backend's structured error list as
			// `"field: message; …"`. Re-split it into the per-field rows it was
			// built from; an unparseable detail (any other 4xx/5xx) renders
			// verbatim rather than being reshaped into a lie.
			const detail = err instanceof Error ? err.message : '';
			const invalid = err instanceof ApiError && err.status === 422;
			einvoiceError = {
				format,
				invalid,
				detail,
				issues: invalid ? parseEInvoiceIssues(detail) : [],
			};
		} finally {
			einvoiceBusy = null;
		}
	}

	// ------------------------------------------------------------------ PEPPOL
	//
	// Transmission is idempotent server-side (a partial unique index), but it
	// is still a real outbound onto a public network — so it is confirm-then-act
	// (the same inline confirm shape the reject form uses), and the outcome is
	// reported from the RESPONSE: `already_sent` says the short-circuit hit and
	// nothing new left the building, which must never read as a fresh send.

	let showPeppolForm = $state(false);
	let peppolReceiverScheme = $state('');
	let peppolReceiverValue = $state('');
	let peppolSending = $state(false);
	let peppolResult = $state<PeppolSendResult | null>(null);
	// Same two shapes as the export refusal: a named failure code, or the
	// per-field rendering of the structured 422 — PEPPOL runs the EN 16931 /
	// BIS Billing 3.0 conformance pass on top of the export's own guard, and it
	// reports the rule id (`due_date: BR-CO-25`) through that identical
	// channel, so it gets the identical readable treatment rather than a second
	// error format.
	let peppolError = $state<{ detail: string; issues: EInvoiceValidationIssue[] } | null>(null);

	let canSendPeppol = $derived(auth.hasAnyRole('admin', 'ap_manager', 'cfo'));
	let peppolStatusReady = $derived(PEPPOL_SENDABLE_STATUSES.has(status));

	// The transmission LOG, read on open. Until this endpoint existed the only
	// evidence a send had ever happened was the response to a send made in this
	// same session, so the block could report an outcome but had to stay silent
	// about the state — and silence reads as "not sent", which is the one claim
	// it could not support. Four states, deliberately distinct: not-yet-known
	// (`null`, still loading or unreadable), none, a live transmission, or only
	// failed attempts (which the backend's partial unique index also treats as
	// re-sendable, so the UI must not present them as done).
	let peppolTransmissions = $state<PeppolTransmissionSummary[] | null>(null);
	let peppolTransmissionsErrored = $state(false);
	let peppolLive = $derived(
		peppolTransmissions ? livePeppolTransmission(peppolTransmissions) : null
	);

	async function loadPeppolTransmissions() {
		// Reference invoice.id first so the effect re-runs when the modal is
		// pointed at a different invoice, and drop the previous invoice's rows
		// rather than showing them against this one.
		const id = invoice.id;
		peppolTransmissions = null;
		peppolTransmissionsErrored = false;
		try {
			const res = await listPeppolTransmissions(id);
			peppolTransmissions = res.transmissions;
		} catch {
			// A read failure must not become a "not yet transmitted" claim.
			peppolTransmissions = null;
			peppolTransmissionsErrored = true;
		}
	}

	async function handlePeppolSend() {
		peppolSending = true;
		peppolError = null;
		try {
			const result = await sendInvoiceOverPeppol(invoice.id, {
				receiver_scheme: peppolReceiverScheme.trim(),
				receiver_value: peppolReceiverValue.trim(),
			});
			peppolResult = result;
			showPeppolForm = false;
			await loadAuditLog();
			await loadPeppolTransmissions();
		} catch (err) {
			const detail = err instanceof Error ? err.message : '';
			const key = PEPPOL_ERROR_KEYS[detail];
			peppolError = {
				detail: key ? m(key) : detail || m('invoices.modal.peppol.failed'),
				issues: key ? [] : parseEInvoiceIssues(detail),
			};
		} finally {
			peppolSending = false;
		}
	}

	function triggerDownload(blob: Blob, filename: string) {
		const url = URL.createObjectURL(blob);
		const a = document.createElement('a');
		a.href = url;
		a.download = filename;
		a.click();
		URL.revokeObjectURL(url);
	}

	interface LineItem {
		id: string;
		line_number: number | null;
		item_code: string | null;
		description: string | null;
		quantity: number | null;
		// Money: a JSON number on load (padded to the currency's precision by
		// `loadLineItems`), then the exact text the user typed — never parseFloat.
		unit_price: MoneyAmount;
		tax: MoneyAmount;
		total: MoneyAmount;
		gl_account: string | null;
	}

	let lineItems = $state<LineItem[]>([]);
	let lineItemsDirty = $state(false);
	let savingLines = $state(false);

	// Unsaved work the close paths would drop: a header field the user changed,
	// or a line edit not yet saved. Only where it could have been saved at all.
	let headerDirty = $derived(fieldsEditable && headerSnapshot() !== headerBaseline);
	let hasUnsavedEdits = $derived(headerDirty || (lineItemsDirty && canEditLines));
	// The action closes this dialog and starts the approval over on the figures
	// the server holds, so unsaved edits are saved (or undone) first.
	let replaceStepsRefusal = $derived(
		replaceStepsVerdict
			? refusalText(replaceStepsVerdict, m)
			: replaceStepsOffered && hasUnsavedEdits
				? m('invoices.modal.replaceSteps.saveFirst')
				: null
	);

	/** Close, Esc, the backdrop and Cancel: ask before discarding edits, in
	 *  the app's one unsaved-changes dialog. The workflow actions close through
	 *  `onclose` directly, after they saved. Exported for the invoices page,
	 *  which asks the same question when Browser Back steps off the dialog's
	 *  own history entry (a shallow step SvelteKit holds no `beforeNavigate`
	 *  for). */
	export function requestClose() {
		if (hasUnsavedChanges()) {
			askBeforeDiscarding(() => {
				// Answered: the close that follows (on `/invoices`, a history
				// step back off the dialog's entry) must not ask again.
				discarded = true;
				onclose();
			});
		} else onclose();
	}
	// The reader chose "Leave without saving" for these edits.
	let discarded = false;
	/** Whether closing now would drop edits — what `requestClose` asks about. */
	export function hasUnsavedChanges(): boolean {
		return hasUnsavedEdits && !discarded;
	}
	// Leaving the page with the modal open and edited asks the same question.
	guardUnsavedChanges(() => hasUnsavedChanges() && !saving && !submitting && !resubmitting);


	// The line-item table is an EDITOR over a fetched list, and three things
	// load it: the modal's open `$effect`, the extraction poll when it finishes,
	// and `saveLineItems` afterwards. Any of those can be in flight while the
	// user is typing into a cell — and a load resolving then replaces the whole
	// array, wiping unsaved edits while `lineItemsDirty` stays set on rows that
	// no longer hold them. `markLineItemsDirty()` retires the in-flight load
	// before every local edit. See `frontend/CLAUDE.md` § Sequencing list
	// fetches.
	const lineItemsSequence = createRequestSequencer();

	/** Flag an unsaved local edit — and retire whatever is already in flight,
	 *  whose response predates it: a load (which would replace the table) or a
	 *  save (whose payload doesn't carry this edit — see `saveLineItems`). */
	function markLineItemsDirty() {
		lineItemsSequence.supersedeInFlight();
		lineItemsDirty = true;
	}

	/**
	 * Outcome of `PUT /api/invoices/{id}/line-items`. The backend reconciles
	 * the re-summed lines against the header and reports the verdict here —
	 * money as exact decimal strings, never floats.
	 */
	interface LineItemsSaveResult {
		saved: number;
		line_items_total: string;
		header_amount: string;
		reconciles_with_header: boolean;
		/** The invoice's version after the save (`loadedVersion`). */
		updated_at: string;
	}

	// Set when the last save came back NOT reconciling. The `invoice` prop is
	// a snapshot taken when the row was clicked, so the `line_total_mismatch`
	// warning the backend just raised is not visible on it until the modal is
	// reopened — this response-driven banner is what makes the divergence
	// visible to the person who caused it, immediately.
	let lineTotalMismatch = $state<LineItemsSaveResult | null>(null);

	// --- Contract link ---
	interface ContractOption {
		id: string;
		contract_number: string;
		vendor_name: string | null;
	}
	let contractId = $state<string | null>(invoice.contract_id);
	let contracts = $state<ContractOption[]>([]);
	let pickContractId = $state('');
	let linkingContract = $state(false);
	let linkedContract = $derived(contracts.find((c) => c.id === contractId) ?? null);

	$effect(() => {
		loadContracts();
	});

	async function loadContracts() {
		try {
			const data = await api.get<{ items: ContractOption[] }>('/api/contracts?status=active&page_size=100');
			contracts = data.items;
		} catch {
			// non-critical — link control still renders, just without options
		}
	}

	async function linkContract() {
		if (!pickContractId) return;
		linkingContract = true;
		try {
			await api.post(`/api/invoices/${invoice.id}/link-contract`, { contract_id: pickContractId });
			contractId = pickContractId;
			pickContractId = '';
			await refreshList();
			toast(m('invoices.modal.toast.contractLinked'), 'success');
		} catch (err) {
			toast(err instanceof Error ? err.message : m('invoices.modal.toast.linkFailed'), 'error');
		} finally {
			linkingContract = false;
		}
	}

	async function unlinkContract() {
		linkingContract = true;
		try {
			await api.post(`/api/invoices/${invoice.id}/unlink-contract`, {});
			contractId = null;
			await refreshList();
			toast(m('invoices.modal.toast.contractUnlinked'), 'success');
		} catch (err) {
			toast(err instanceof Error ? err.message : m('invoices.modal.toast.unlinkFailed'), 'error');
		} finally {
			linkingContract = false;
		}
	}

	/** Enter inside the line table must not submit the header form. */
	function swallowLineEnter(e: KeyboardEvent) {
		if (e.key === 'Enter' && e.target instanceof HTMLInputElement) e.preventDefault();
	}

	function updateLineItem(idx: number, field: string, value: unknown) {
		lineItems = lineItems.map((li, i) => {
			if (i !== idx) return li;
			// Quantity, price and tax carry a following total with them
			// (`utils/invoiceLineTotal`); a total typed or read is kept.
			if (field === 'quantity' || field === 'unit_price' || field === 'tax' || field === 'total') {
				return withEditedFigure(li, field, value as MoneyAmount);
			}
			return { ...li, [field]: value };
		});
		markLineItemsDirty();
	}

	/**
	 * `code` if the line pickers offer it — any code when the chart is empty
	 * and the cell is free text — else null. A header coded before its account
	 * was retired keeps that code, but a NEW line naming it is a new coding
	 * decision the line-items save refuses (`docs/decisions.md` §199).
	 */
	function offeredGlCode(code: string): string | null {
		if (!code) return null;
		return glAccounts.length === 0 || glAccounts.some((a) => a.code === code) ? code : null;
	}

	function addLineItem() {
		lineItems = [...lineItems, {
			id: '',
			line_number: lineItems.length + 1,
			item_code: null,
			description: '',
			quantity: 1,
			unit_price: null,
			tax: null,
			total: null,
			gl_account: offeredGlCode(gl_account),
		}];
		markLineItemsDirty();
	}

	function removeLineItem(idx: number) {
		lineItems = lineItems.filter((_, i) => i !== idx);
		markLineItemsDirty();
	}

	async function saveLineItems({ announce = true }: { announce?: boolean } = {}): Promise<boolean> {
		// The PUT is itself a request whose response can be superseded, so it
		// takes a token like any load. Only the Save BUTTON is disabled while it
		// is in flight — the cells stay editable — and an edit made in that
		// window is not in the payload this request carries.
		//
		// It asks `wasSupersededByEdit`, NOT `canCommit`: only an edit
		// invalidates what this request sent. `canCommit` would also go false
		// for an unrelated newer read — the extraction poll's own
		// `loadLineItems()` landing mid-save — and the dirty flag would then
		// stick on, leaving a Save button up over a table nobody had touched.
		const saveToken = lineItemsSequence.start();
		savingLines = true;
		try {
			const res = await api.put<LineItemsSaveResult>(`/api/invoices/${invoice.id}/line-items`, lineItems.map((li, idx) => ({
				// Figures frozen (a paid invoice, decisions §863): no line was added
				// or removed, so each keeps its stored number, which the server
				// compares the figures by; otherwise the lines are renumbered.
				line_number: lineFiguresFrozen ? (li.line_number ?? idx + 1) : idx + 1,
				item_code: li.item_code,
				description: li.description,
				quantity: li.quantity,
				unit_price: li.unit_price,
				tax: li.tax,
				total: li.total,
				gl_account: li.gl_account,
			})));
			loadedVersion = res.updated_at;
			const editedDuringSave = lineItemsSequence.wasSupersededByEdit(saveToken);
			// Clearing `lineItemsDirty` over an edit made mid-save is the worse
			// half of the bug: it loses the edit AND removes the Save button
			// (which only renders while dirty), so the user can't re-submit
			// what they just typed.
			if (!editedDuringSave) lineItemsDirty = false;
			// Surface the backend's reconciliation verdict inline instead of
			// letting it stay invisible until the modal is reopened. A
			// mismatch is a blocking condition downstream (the invoice can't
			// enter a payment run), so it gets the persistent panel below the
			// table, not just a transient toast. This reports what the server
			// now holds, so it stands whether or not the table moved on.
			lineTotalMismatch = res.reconciles_with_header ? null : res;
			// Saved as part of Save / Submit (`announce: false`), the caller's
			// own toast reports the success; a mismatch is still said.
			if (announce || !res.reconciles_with_header) {
				toast(
					res.reconciles_with_header
						? m('invoices.modal.toast.lineItemsSaved')
						: m('invoices.modal.toast.lineItemsMismatch'),
					res.reconciles_with_header ? 'success' : 'warning'
				);
			}
			// Re-reading the server list would discard that mid-save edit — the
			// server hasn't been told about it yet.
			if (!editedDuringSave) await loadLineItems();
			return true;
		} catch (err) {
			toast(err instanceof Error ? err.message : m('invoices.modal.toast.saveFailed'), 'error');
			return false;
		} finally {
			savingLines = false;
		}
	}

	let auditLog = $state<AuditEntry[]>([]);

	// --- Supplier chat (between AP and the supplier). Lazily loaded on open,
	// modeled on loadAuditLog(). Local $state per the contract (no store). ---
	let chatThread = $state<ChatThread | null>(null);
	let chatLoading = $state(false);
	let chatTemplates = $state<ChatTemplate[]>([]);
	// Colleagues the composer's @mention picker may offer. This used to read
	// `adminStore.users` — a list only `/admin` and `/workflows/[id]` ever load,
	// so on `/invoices` (where this modal lives) the picker was permanently
	// empty, and visiting `/admin` first silently made it work. Same bug, and
	// the same fix, as the approver picker: a narrow endpoint gated exactly like
	// the action it feeds, never the admin directory.
	let chatMembers = $state<ChatMentionCandidate[]>([]);

	// A read can be in flight when a resolve / reopen answers (a send re-reads
	// the thread, and Resolve is clickable meanwhile). That read was taken
	// before the status change, so landing after it would put the pill back
	// to the old status over a change the server already made. The status
	// writers retire it; see `frontend/CLAUDE.md` § Sequencing list fetches.
	const chatSequence = createRequestSequencer();

	async function loadChatThread() {
		const id = invoice.id;
		const token = chatSequence.start();
		chatLoading = true;
		try {
			const thread = await getChatThread(id);
			if (chatSequence.canCommit(token)) chatThread = thread;
		} catch {
			// non-critical — feature flag off or older invoice; show empty thread
			if (chatSequence.canCommit(token)) {
				chatThread = { id: null, invoice_id: id, status: 'open', resolved_at: null, resolved_by: null, messages: [] };
			}
		} finally {
			if (chatSequence.isCurrentRequest(token)) chatLoading = false;
		}
	}

	async function loadChatTemplates() {
		try {
			chatTemplates = await getChatTemplates();
		} catch {
			// non-critical — composer still works without canned templates
		}
	}

	async function loadChatMembers() {
		try {
			chatMembers = await getChatMentionableUsers();
		} catch {
			// Non-critical, and it must stay that way: the composer sends
			// perfectly well with no mentions, so a failed roster load costs the
			// picker, not the message. An empty list simply renders no dropdown.
			chatMembers = [];
		}
	}

	async function handleChatSend(body: string, mentionUserIds: string[], file?: File) {
		if (file) {
			await uploadChatAttachment(invoice.id, file, body || undefined, mentionUserIds);
		} else {
			await postChatMessage(invoice.id, {
				body,
				mention_user_ids: mentionUserIds.length ? mentionUserIds : undefined,
			});
		}
		await loadChatThread();
		// Surface the new chat_message_posted row in the Activity timeline.
		await loadAuditLog();
	}

	async function handleChatResolve() {
		const thread = await resolveChatThread(invoice.id);
		chatSequence.supersedeInFlight();
		chatThread = thread;
		await loadAuditLog();
	}

	async function handleChatReopen() {
		const thread = await reopenChatThread(invoice.id);
		chatSequence.supersedeInFlight();
		chatThread = thread;
		await loadAuditLog();
	}

	async function handleChatDownload(fileUrl: string, filename: string) {
		// AP side renders the bytes through the auth'd client and saves them.
		const blob = await api.downloadBlob(fileUrl);
		triggerDownload(blob, filename);
	}

	// Per-field confidence from extraction
	let fieldConfidence = $state<FieldConfidence>({});
	let erpInfo = $derived.by(() => {
		const erpActions = auditLog.filter(e =>
			e.action.startsWith('invoice.erp_') || e.action.startsWith('invoice.completed')
		);
		if (erpActions.length === 0) return null;
		const latest = erpActions[erpActions.length - 1];
		return {
			erp_document_id: (latest.details as Record<string, unknown>)?.erp_document_id as string | undefined,
			last_error: (latest.details as Record<string, unknown>)?.error as string | undefined,
			// `{code, params}` for a refusal (`services/erp.erp_refusal_record`):
			// stated in the reader's language with what to do, the English above
			// being the fallback for a code this build does not know.
			refusal: (latest.details as Record<string, unknown>)?.refusal,
			action: latest.action,
			actor: latest.actor_name,
			time: latest.created_at,
		};
	});
	let auditLoading = $state(false);
	// The Activity list's own gates (decisions §534): a first fetch has settled,
	// the last one failed, and the `audit` label slice has landed.
	let auditFetched = $state(false);
	let auditErrored = $state(false);
	let auditLabelsReady = $state(false);
	ensureSlices('audit').then(() => (auditLabelsReady = true));
	let activityView = $derived(
		activityTimelineView({
			labelsReady: auditLabelsReady,
			fetched: auditFetched,
			errored: auditErrored,
			rowCount: auditLog.length,
		})
	);

	interface RagNeighbor {
		invoice_id: string;
		similarity: number;
		vendor_name: string | null;
		invoice_number: string | null;
		amount: string | null;
	}
	interface PriorsData {
		vendor_cache_applied: string[];
		rag_neighbors: RagNeighbor[];
	}
	let priors = $state<PriorsData>({ vendor_cache_applied: [], rag_neighbors: [] });
	let priorsOpen = $state(false);

	// Audit-log summary (top of the modal). Lazily fetched on first open;
	// regenerated server-side only when the audit log changed.
	let summary = $state<AuditSummary | null>(null);
	let summaryLoading = $state(false);
	let summaryRegenerating = $state(false);
	let summaryStatusKey = $derived(summary ? invoiceStatusLabelKey(summary.current_status) : null);
	// Managers/admins can force a regenerate (matches the backend RBAC on
	// POST /summary/regenerate).
	let canRegenerateSummary = $derived(auth.isAdmin || auth.isManager);

	// File preview — `<img src>` and `<iframe src>` can't reach the file
	// endpoint because they don't carry the Bearer token. Fetch the bytes
	// through the auth'd API client and render via a blob URL. The effect
	// also handles cleanup so we don't leak object URLs across invoices.
	let fileBlobUrl = $state<string | null>(null);
	let fileLoadError = $state(false);

	$effect(() => {
		const path = currentFileUrl;
		fileLoadError = false;
		if (!path) {
			fileBlobUrl = null;
			return;
		}
		let revoked = false;
		let createdUrl: string | null = null;
		api.fetchBlob(path)
			.then((url) => {
				if (revoked) {
					URL.revokeObjectURL(url);
					return;
				}
				createdUrl = url;
				fileBlobUrl = url;
			})
			.catch(() => {
				fileLoadError = true;
				fileBlobUrl = null;
			});
		return () => {
			revoked = true;
			if (createdUrl) URL.revokeObjectURL(createdUrl);
		};
	});

	$effect(() => {
		loadAuditLog();
		loadExtractionConfidence();
		loadLineItems();
		loadPriors();
		loadSummary();
		loadChatThread();
		loadChatTemplates();
		loadChatMembers();
		loadWorkflowInstance();
		// Only the roles that can send ever see the PEPPOL block, so nobody
		// else pays for the read.
		if (canSendPeppol) loadPeppolTransmissions();
	});

	async function loadSummary() {
		// Reference invoice.id so the effect re-runs when the modal is
		// pointed at a different invoice.
		const id = invoice.id;
		summaryLoading = true;
		try {
			summary = await api.get<AuditSummary>(`/api/invoices/${id}/summary`);
		} catch {
			// non-critical — modal still works without the summary line
			summary = null;
		} finally {
			summaryLoading = false;
		}
	}

	async function regenerateSummary() {
		summaryRegenerating = true;
		try {
			summary = await api.post<AuditSummary>(
				`/api/invoices/${invoice.id}/summary/regenerate`,
				{}
			);
		} catch (err) {
			toast(err instanceof Error ? err.message : m('invoices.modal.toast.summaryFailed'), 'error');
		} finally {
			summaryRegenerating = false;
		}
	}

	async function loadPriors() {
		try {
			priors = await api.get<PriorsData>(`/api/invoices/${invoice.id}/priors`);
		} catch {
			// non-critical — older invoices may predate the priors_metadata column
		}
	}

	async function loadLineItems() {
		const token = lineItemsSequence.start();
		try {
			const fetched = await api.get<LineItem[]>(`/api/invoices/${invoice.id}/line-items`);
			// Superseded by a newer load, or by an unsaved local edit.
			if (!lineItemsSequence.canCommit(token)) return;
			lineItems = fetched.map((li) => ({
				...li,
				unit_price: li.unit_price == null ? null : moneyInputText(li.unit_price, invoice.currency),
				tax: li.tax == null ? null : moneyInputText(li.tax, invoice.currency),
				total: li.total == null ? null : moneyInputText(li.total, invoice.currency),
			}));
		} catch {
			// non-critical
		}
	}

	/**
	 * The failed-extraction toast: says WHY (the newest failure row's reason
	 * code, localized) and offers "Show", which takes the reader to that row in
	 * the Activity list rather than telling them to go and find it. Called
	 * after `loadAuditLog()`, so the row is already held; if the log did not
	 * load, the toast still says it failed and "Show" lands on the list.
	 */
	async function announceExtractionFailure() {
		const failure = latestExtractionFailure(auditLog);
		// The reasons are in the lazy `audit` slice, requested when the modal
		// opened; wait for it rather than toast a raw key.
		await ensureSlices('audit');
		toast(
			m('invoices.modal.toast.extractionFailedBecause', {
				reason: m(extractionFailureReasonKey(failure ?? { details: null }))
			}),
			'error',
			{
				action: {
					label: m('toast.action.show'),
					onclick: () => showActivityEntry(failure?.id ?? null)
				}
			}
		);
	}

	let activitySection = $state<HTMLElement | null>(null);

	/** Scroll to and focus an Activity entry (or the list, when it is not there). */
	function showActivityEntry(entryId: string | null) {
		const section = activitySection;
		if (!section) return;
		const entry = entryId
			? section.querySelector<HTMLElement>(`[data-audit-id="${CSS.escape(entryId)}"]`)
			: null;
		revealElement(entry ?? section);
	}

	async function loadAuditLog() {
		auditLoading = true;
		try {
			auditLog = await getInvoiceAuditLog(invoice.id);
			auditErrored = false;
		} catch {
			// Stated in the Activity list (with Retry); rows already held stay.
			auditErrored = true;
		} finally {
			auditLoading = false;
			auditFetched = true;
		}
	}

	async function loadExtractionConfidence() {
		try {
			const results = await api.get<Array<{ raw_result: Record<string, unknown> | null }>>(`/api/invoices/${invoice.id}/extraction`);
			if (results.length === 0) return;
			const latest = results[0];
			const raw = latest.raw_result;
			if (!raw) return;

			fieldConfidence = fieldConfidences(raw);
		} catch {
			// non-critical
		}
	}

	// Render a confidence dot only when (a) the model reported a confidence
	// AND (b) the value the user actually sees in the input is non-empty.
	// The raw extraction result alone isn't enough — adapters sometimes emit
	// values the backend can't parse (e.g. "8.25%" for a Decimal column),
	// leaving the input blank but raw_result populated. Previously we showed
	// a dot next to a blank field in that case.
	function dot(field: string, value: unknown): boolean {
		if (!(field in fieldConfidence)) return false;
		if (value === null || value === undefined) return false;
		if (typeof value === 'string' && value.trim() === '') return false;
		if (typeof value === 'number' && Number.isNaN(value)) return false;
		return true;
	}

	function confidenceLabel(score: number): string {
		if (score >= 0.95) return m('invoices.modal.confidence.veryHigh');
		if (score >= 0.85) return m('invoices.modal.confidence.high');
		if (score >= 0.7) return m('invoices.modal.confidence.medium');
		if (score >= 0.5) return m('invoices.modal.confidence.low');
		return m('invoices.modal.confidence.veryLow');
	}

	// Palette tokens, so the dot follows the theme (decisions §289).
	function confidenceColor(score: number): string {
		if (score >= 0.85) return 'var(--success)';
		if (score >= 0.7) return 'var(--warning)';
		return 'var(--danger)';
	}

	function formatAuditDate(iso: string): string {
		if (!iso) return '';
		return formatDate(iso, '', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
	}
</script>

<svelte:window onclick={handleFileActionsWindowClick} />

<!-- The shell (backdrop, focus trap, Esc / backdrop-click close, page-scroll
     lock, so a wheel over the PDF pane can't scroll the grid behind) is the
     shared Modal. The aria-label's English is what the e2e suite selects by. -->
<Modal
	ariaLabel={m('invoices.modal.dialogLabel', { number: invoice.invoice_number })}
	class="invoice-dialog"
	{fullscreen}
	onclose={requestClose}
>
	<header>
		<h2>{m('invoices.modal.header', { number: invoice.invoice_number })}</h2>
		<div class="header-actions">
			<!-- A toggle: one name, its state in aria-pressed (a name that flips with
			     the state would announce the state twice, or contradict it). -->
			<button
				type="button"
				class="btn-icon"
				onclick={toggleFullscreen}
				aria-label={m('invoices.modal.fullscreen')}
				aria-pressed={fullscreen}
			>
				{#if fullscreen}
					<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
						<polyline points="4 14 10 14 10 20" /><polyline points="20 10 14 10 14 4" />
						<line x1="14" y1="10" x2="21" y2="3" /><line x1="3" y1="21" x2="10" y2="14" />
					</svg>
				{:else}
					<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
						<polyline points="15 3 21 3 21 9" /><polyline points="9 21 3 21 3 15" />
						<line x1="21" y1="3" x2="14" y2="10" /><line x1="3" y1="21" x2="10" y2="14" />
					</svg>
				{/if}
			</button>
			<button type="button" class="btn-icon" onclick={requestClose} aria-label={m('invoices.modal.close')}>&times;</button>
		</div>
	</header>

	<div class="split" class:resizing>
		<div class="pdf-pane">
			{#if canManageFile}
				<div class="file-actions">
					{#if !currentFileUrl}
						<button
							type="button"
							class="btn-secondary"
							disabled={uploadingFile}
							onclick={() => fileInput?.click()}
						>
							{m('invoices.modal.file.upload')}
						</button>
					{:else}
						<button
							type="button"
							class="btn-secondary"
							disabled={uploadingFile}
							onclick={() => fileInput?.click()}
						>
							{m('invoices.modal.file.replace')}
						</button>
						<RowAction
							variant="danger"
							armed={confirmDeleteFile}
							disabled={deletingFile}
							onclick={handleDeleteFile}
						>
							{confirmDeleteFile ? m('invoices.modal.file.deleteConfirm') : m('invoices.modal.file.delete')}
						</RowAction>
					{/if}
					<input
						type="file"
						accept={INVOICE_FILE_ACCEPT}
						bind:this={fileInput}
						onchange={handleFileSelected}
						hidden
					/>
				</div>
			{:else if documentLocked}
				<p class="file-locked" data-testid="file-locked">
					{refusalText(verdicts?.manage_file ?? null, m)}
				</p>
			{/if}
			{#if currentFileUrl && fileBlobUrl && !fileLoadError}
				<!-- On a phone the preview is a strip of the screen; the bill is read
				     properly in the browser's own viewer, full size (sandbox finding
				     F10). Shown at the phone step only (see the stylesheet). -->
				<a
					class="open-full"
					href={fileBlobUrl}
					target="_blank"
					rel="noopener"
					data-testid="invoice-open-full">{m('invoices.modal.file.openFull')}</a
				>
			{/if}
			{#if currentFileUrl}
				{@const isImage = /\.(png|jpg|jpeg|tiff?)$/i.test(currentFileUrl)}
				{#if fileLoadError}
					<div class="no-pdf">{m('invoices.modal.fileLoadError')}</div>
				{:else if !fileBlobUrl}
					<div class="no-pdf"><LoadingState /></div>
				{:else if isImage}
					<img src={fileBlobUrl} alt={m('invoices.modal.imageAlt', { number: invoice.invoice_number })} class="invoice-image" />
				{:else}
					<iframe src={fileBlobUrl} title={m('invoices.modal.pdfTitle', { number: invoice.invoice_number })}></iframe>
				{/if}
			{:else}
				<div class="no-pdf">
					<svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
						<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
						<polyline points="14 2 14 8 20 8" />
						<line x1="9" y1="15" x2="15" y2="15" />
					</svg>
					<span>{m('invoices.modal.noPdf')}</span>
				</div>
			{/if}
		</div>

		<!-- svelte-ignore a11y_no_static_element_interactions -->
		<div class="resize-handle" onmousedown={startResize}></div>
		<div class="form-pane" style="width:{formPaneWidth}px">
			<!-- Enter in a field submits too, so the form honours the Save button's
			     own gate rather than firing a PATCH the server refuses. -->
			<!-- The pane is two regions: everything below scrolls in .form-scroll,
			     and .form-actions sits UNDER it in the flex column — never over it —
			     so Save / Submit / Approve / Reject are on screen the moment the
			     dialog opens without overlaying a focused field (decisions §181,
			     WCAG 2.4.11). The footer stays inside the <form> so Save submits. -->
			<form class="invoice-form" onsubmit={(e) => { e.preventDefault(); if (fieldsEditable && !saveWait) save(); }}>
				<div class="form-scroll" data-testid="invoice-form-scroll">
				{#if summaryLoading && !summary}
					<div class="audit-summary" data-testid="audit-summary">
						<div class="audit-summary-skeleton"></div>
						<div class="audit-summary-skeleton short"></div>
					</div>
				{:else if summary}
					<section class="audit-summary" data-testid="audit-summary" aria-label={m('invoices.modal.summaryAria')}>
						<div class="audit-summary-head">
							<span class="help-row">
								<span class="audit-summary-label">{m('invoices.modal.summary')}</span>
								<HelpTip term="confidence-score" />
							</span>
							{#if canRegenerateSummary}
								<button
									type="button"
									class="audit-summary-regen"
									onclick={regenerateSummary}
									disabled={summaryRegenerating}
									data-testid="audit-summary-regenerate"
								>
									{summaryRegenerating ? m('invoices.modal.regenerating') : m('invoices.modal.regenerate')}
								</button>
							{/if}
						</div>
						<!-- Plain-text binding only — never {@html} — so the model
						     output can't inject markup (XSS invariant). -->
						<p class="audit-summary-text" data-testid="audit-summary-text">{summary.text}</p>
						<!-- Read from the invoice row, not the model: the paragraph above
						     may be LLM-written from third-party text in the trail, so the
						     status it implies never stands alone. -->
						<p class="audit-summary-status" data-testid="audit-summary-status">
							{m('invoices.modal.summaryCurrentStatus', {
								status: summaryStatusKey ? m(summaryStatusKey) : summary.current_status
							})}
						</p>
						{#if summary.confidence_context}
							<p class="audit-summary-context" data-testid="audit-summary-context">
								{summary.confidence_context}
							</p>
						{/if}
					</section>
				{/if}

				{#if verdictsFailed}
					<!-- The verdict read failed: every control it gates stays
					     disabled (fail closed), and this says why, with a way back. -->
					<LoadError
						message={m('invoices.modal.verdictsLoadError')}
						onretry={() => void loadVerdicts()}
						testId="invoice-verdicts-error"
					/>
				{/if}
				{#if extractionRunning}
					<!-- Live region: the banner appears when an extraction starts and
					     goes when it lands, and both are worth hearing. -->
					<p class="extraction-banner" role="status" data-testid="extraction-banner">
						{m('invoices.modal.extraction.banner')}
						{#if extractionStatus}<span class="extraction-banner-progress">{extractionStatus}</span>{/if}
					</p>
				{:else if readOnlyNote}
					<p class="read-only-note" data-testid="invoice-read-only">{readOnlyNote}</p>
				{:else if failedRead && fieldsEditable}
					<p class="read-only-note" data-testid="failed-read-hint">{m('invoices.modal.failedRead.hint')}</p>
				{/if}
				{#if financialsLockedNote}
					<p class="financials-locked" data-testid="financials-locked">{financialsLockedNote}</p>
				{:else if paidFrozenNote && fieldsEditable}
					<p class="financials-locked" data-testid="paid-frozen">{paidFrozenNote}</p>
				{/if}
				<!-- One switch for every header field: a fieldset disables all it
				     holds, so a field added later cannot be left typeable on a form
				     nothing can save (`fieldsEditable`). -->
				<fieldset class="form-fields" disabled={!fieldsEditable}>
				<div class="form-grid">
					<label class:field-error={submitOffered && !vendor.trim()}>
						<span>{m('invoices.modal.field.vendor')} <em class="required">*</em> {#if dot('vendor_name', vendor)}<span class="confidence-dot" style="background:{confidenceColor(fieldConfidence.vendor_name)}" data-tip="{Math.round(fieldConfidence.vendor_name * 100)}% — {confidenceLabel(fieldConfidence.vendor_name)}"></span>{/if}</span>
						<VendorNameInput
							bind:value={vendor}
							bind:existing={vendorExisting}
							invoiceId={invoice.id}
							required
							disabled={fieldFreeze.payee}
							describedby={vendorHint ? 'vendor-link-hint' : undefined}
							testid="invoice-vendor"
						/>
						<!-- aria-hidden keeps the hint out of the label's NAME (the label
						     wraps it); the input still reads it as its description. -->
						{#if vendorHint}
							<small id="vendor-link-hint" class="vendor-link-hint" class:linked={vendorLinked} aria-hidden="true" data-testid="vendor-link-hint">
								{vendorHint}
							</small>
						{/if}
					</label>
					<label class:field-error={submitOffered && !invoice_number.trim()}>
						<span>{m('invoices.modal.field.invoiceNumber')} <em class="required">*</em> {#if dot('invoice_number', invoice_number)}<span class="confidence-dot" style="background:{confidenceColor(fieldConfidence.invoice_number)}" data-tip="{Math.round(fieldConfidence.invoice_number * 100)}% — {confidenceLabel(fieldConfidence.invoice_number)}"></span>{/if}</span>
						<input type="text" bind:value={invoice_number} required disabled={financiallyLocked} />
					</label>
					<label class:field-error={submitOffered && !isPositiveAmount(amount)}>
						<span>{m('invoices.modal.field.amount')}{#if currency.trim()} <span class="field-unit" data-testid="invoice-amount-currency">({currency.trim().toUpperCase()})</span>{/if} <em class="required">*</em> {#if dot('amount', amount)}<span class="confidence-dot" style="background:{confidenceColor(fieldConfidence.amount)}" data-tip="{Math.round(fieldConfidence.amount * 100)}% — {confidenceLabel(fieldConfidence.amount)}"></span>{/if}</span>
						<MoneyInput currency={currency} bind:value={amount} required disabled={fieldFreeze.amounts} />
					</label>
					<label>
						<span>{m('invoices.modal.field.currency')} <em class="required">*</em></span>
						<CurrencyInput
							bind:value={currency}
							bind:touched={currencyTouched}
							preferred={orgCurrency.currency ?? DEFAULT_CURRENCY}
							allowBlank
							disabled={fieldFreeze.amounts}
							testid="invoice-currency"
						/>
					</label>
					<label>
						<span>{m('invoices.modal.field.invoiceDate')} {#if dot('invoice_date', invoice_date)}<span class="confidence-dot" style="background:{confidenceColor(fieldConfidence.invoice_date)}" data-tip="{Math.round(fieldConfidence.invoice_date * 100)}% — {confidenceLabel(fieldConfidence.invoice_date)}"></span>{/if}</span>
						<input type="date" bind:value={invoice_date} data-testid="invoice-date" />
					</label>
					<label>
						<span>{m('invoices.modal.field.dueDate')} {#if dot('due_date', due_date)}<span class="confidence-dot" style="background:{confidenceColor(fieldConfidence.due_date)}" data-tip="{Math.round(fieldConfidence.due_date * 100)}% — {confidenceLabel(fieldConfidence.due_date)}"></span>{/if}</span>
						<input type="date" bind:value={due_date} />
					</label>
					<label>
						<span>{m('invoices.modal.field.poNumber')} {#if dot('po_number', po_number)}<span class="confidence-dot" style="background:{confidenceColor(fieldConfidence.po_number)}" data-tip="{Math.round(fieldConfidence.po_number * 100)}% — {confidenceLabel(fieldConfidence.po_number)}"></span>{/if}</span>
						<input type="text" bind:value={po_number} disabled={financiallyLocked} />
					</label>
					<!-- Read-only for EVERY role. This was a `<select>` of all twelve
					     statuses for anyone but a clerk, bound to the local `status`
					     and never sent: `PATCH /api/invoices/{id}` deliberately does
					     not accept `status` (schemas/invoice.py `InvoiceUpdate`) —
					     transitions go through the workflow endpoints the buttons
					     below call. So "Save" after picking Paid reported success
					     and changed nothing, and because every gate in this modal
					     reads `status`, the pick also re-dressed it: Approve/Reject
					     on a `new` invoice (a guaranteed 409), and on a fake
					     `approved` the financial-lock dropped vendor/amount edits
					     from the save without a word. -->
					<label>
						<span>{m('invoices.modal.field.status')}</span>
						<input
							type="text"
							value={m(INVOICE_STATUS_LABEL_KEYS[status])}
							disabled
							data-testid="invoice-modal-status"
						/>
					</label>
					<label>
						<span>{m('invoices.modal.field.referenceNumber')} {#if dot('reference_number', reference_number)}<span class="confidence-dot" style="background:{confidenceColor(fieldConfidence.reference_number)}" data-tip="{Math.round(fieldConfidence.reference_number * 100)}% — {confidenceLabel(fieldConfidence.reference_number)}"></span>{/if}</span>
						<input type="text" bind:value={reference_number} />
					</label>
					<label>
						<span>{m('invoices.modal.field.paymentMethod')} {#if dot('payment_method', payment_method)}<span class="confidence-dot" style="background:{confidenceColor(fieldConfidence.payment_method)}" data-tip="{Math.round(fieldConfidence.payment_method * 100)}% — {confidenceLabel(fieldConfidence.payment_method)}"></span>{/if}</span>
						<select bind:value={payment_method} disabled={fieldFreeze.payee}>
							<option value="">—</option>
							<option value="ach">{m('invoices.modal.method.ach')}</option>
							<option value="wire">{m('invoices.modal.method.wire')}</option>
							<option value="check">{m('invoices.modal.method.check')}</option>
							<option value="credit_card">{m('invoices.modal.method.creditCard')}</option>
							<option value="other">{m('invoices.modal.method.other')}</option>
						</select>
					</label>
					<label>
						<span>{m('invoices.modal.field.taxRate')} {#if dot('tax_rate', tax_rate)}<span class="confidence-dot" style="background:{confidenceColor(fieldConfidence.tax_rate)}" data-tip="{Math.round(fieldConfidence.tax_rate * 100)}% — {confidenceLabel(fieldConfidence.tax_rate)}"></span>{/if}</span>
						<input type="number" step="0.01" min="0" max="100" bind:value={tax_rate} disabled={fieldFreeze.amounts} />
					</label>
					<label>
						<span>{m('invoices.modal.field.subtotal')}</span>
						<MoneyInput currency={currency} min="0" bind:value={subtotal} disabled={fieldFreeze.amounts} data-testid="invoice-subtotal" />
					</label>
					<label>
						<span>{m('invoices.modal.field.taxAmount')}</span>
						<MoneyInput currency={currency} min="0" bind:value={tax_amount} disabled={fieldFreeze.amounts} data-testid="invoice-tax-amount" />
					</label>
					<label>
						<span>{m('invoices.modal.field.shippingAmount')}</span>
						<MoneyInput currency={currency} min="0" bind:value={shipping_amount} disabled={fieldFreeze.amounts} data-testid="invoice-shipping-amount" />
					</label>
					<label>
						<span>{m('invoices.modal.field.discountAmount')}</span>
						<MoneyInput currency={currency} min="0" bind:value={discount_amount} disabled={fieldFreeze.amounts} data-testid="invoice-discount-amount" />
					</label>
					<label>
						<span>{m('invoices.modal.field.vendorTaxId')} {#if dot('vendor_tax_id', vendor_tax_id)}<span class="confidence-dot" style="background:{confidenceColor(fieldConfidence.vendor_tax_id)}" data-tip="{Math.round(fieldConfidence.vendor_tax_id * 100)}% — {confidenceLabel(fieldConfidence.vendor_tax_id)}"></span>{/if}</span>
						<input type="text" bind:value={vendor_tax_id} placeholder={m('invoices.modal.field.vendorTaxIdPlaceholder')} />
					</label>
					<label class="full-width">
						<span>{m('invoices.modal.field.vendorAddress')} {#if dot('vendor_address', vendor_address)}<span class="confidence-dot" style="background:{confidenceColor(fieldConfidence.vendor_address)}" data-tip="{Math.round(fieldConfidence.vendor_address * 100)}% — {confidenceLabel(fieldConfidence.vendor_address)}"></span>{/if}</span>
						<input type="text" bind:value={vendor_address} />
					</label>
					<label class="full-width">
						<span>{m('invoices.modal.field.shipToAddress')} {#if dot('ship_to_address', ship_to_address)}<span class="confidence-dot" style="background:{confidenceColor(fieldConfidence.ship_to_address)}" data-tip="{Math.round(fieldConfidence.ship_to_address * 100)}% — {confidenceLabel(fieldConfidence.ship_to_address)}"></span>{/if}</span>
						<input type="text" bind:value={ship_to_address} />
					</label>
					<label class="full-width">
						<span>{m('invoices.modal.field.description')} {#if dot('description', description)}<span class="confidence-dot" style="background:{confidenceColor(fieldConfidence.description)}" data-tip="{Math.round(fieldConfidence.description * 100)}% — {confidenceLabel(fieldConfidence.description)}"></span>{/if}</span>
						<input type="text" bind:value={description} />
					</label>
					<label>
						<span>{m('invoices.modal.field.glAccount')} {#if dot('suggested_gl_account', gl_account)}<span class="confidence-dot" style="background:{confidenceColor(fieldConfidence.suggested_gl_account)}" data-tip="{Math.round(fieldConfidence.suggested_gl_account * 100)}% — {confidenceLabel(fieldConfidence.suggested_gl_account)}"></span>{/if}</span>
						{#if glAccounts.length > 0}
							<select bind:value={gl_account}>
								<option value="">{m('invoices.modal.field.glSelect')}</option>
								<!-- A value the catalog doesn't carry (an older code, or an
								     applied history suggestion coded before the account was
								     retired) still has to be visible: without its own option
								     the select renders blank and the field silently reads as
								     unset while the form still holds it. -->
								{#if gl_account && !glAccounts.some((a) => a.code === gl_account)}
									<option value={gl_account}>{gl_account}</option>
								{/if}
								<!-- Keyed by `id`, not `code`: this invoice's chart is
								     shared ∪ its entity's own, and an entity may override a
								     shared `6000` with its own — two rows, one code. -->
								{#each glAccounts as acct (acct.id)}
									<option value={acct.code}>{glLabel(acct, true)}</option>
								{/each}
							</select>
						{:else}
							<input type="text" bind:value={gl_account} placeholder={m('invoices.modal.field.glPlaceholder')} />
						{/if}
					</label>
					<label>
						<span>{m('invoices.modal.field.costCenter')} {#if dot('suggested_cost_center', cost_center)}<span class="confidence-dot" style="background:{confidenceColor(fieldConfidence.suggested_cost_center)}" data-tip="{Math.round(fieldConfidence.suggested_cost_center * 100)}% — {confidenceLabel(fieldConfidence.suggested_cost_center)}"></span>{/if}</span>
						<input type="text" bind:value={cost_center} placeholder={m('invoices.modal.field.costCenterPlaceholder')} />
					</label>
					<label>
						<span>{m('invoices.modal.field.paymentTerms')}</span>
						<input type="text" bind:value={payment_terms} placeholder={m('invoices.modal.field.paymentTermsPlaceholder')} />
					</label>
					<label>
						<span>{m('invoices.modal.field.department')}</span>
						<input type="text" bind:value={department} placeholder={m('invoices.modal.field.departmentPlaceholder')} />
					</label>
					<label>
						<span>{m('invoices.modal.field.project')}</span>
						<input type="text" bind:value={project} placeholder={m('invoices.modal.field.projectPlaceholder')} />
					</label>
				</div>
				</fieldset>

				{#if codingSuggestions.length > 0 || appliedSuggestionFields.length > 0}
					<section class="coding-suggestions" data-testid="coding-suggestions" aria-label={m('invoices.modal.suggestions.aria')}>
						<div class="coding-suggestions-head">
							<span class="help-row">
								<span class="coding-suggestions-title">{m('invoices.modal.suggestions.title')}</span>
								<HelpTip term="gl-coding" />
							</span>
						</div>
						<p class="coding-suggestions-hint">{m('invoices.modal.suggestions.hint')}</p>
						{#each codingSuggestions as s (s.field)}
							<div class="coding-suggestion" data-testid="coding-suggestion-{s.field}">
								<div class="coding-suggestion-main">
									<span class="coding-suggestion-field">{suggestionFieldLabel(s.field)}</span>
									<span class="coding-suggestion-value">{s.value}</span>
								</div>
								<!-- Provenance, built from the response's own counts rather
								     than restating the backend's English sentence, so it
								     localizes. Without it this is an unexplained value
								     asking to be trusted. -->
								<p class="coding-suggestion-why">
									{m('invoices.modal.suggestions.provenance', {
										occurrences: s.occurrences,
										sample: s.sample_size,
										confidence: formatPercent(s.confidence, { minimumFractionDigits: 1 }),
									})}
									{#if s.runner_up}
										<span class="coding-suggestion-runner">
											{m('invoices.modal.suggestions.runnerUp', { value: s.runner_up })}
										</span>
									{/if}
								</p>
								<!-- Apply fills a form field, so only where the form saves. -->
								{#if fieldsEditable}
									<button
										type="button"
										class="coding-suggestion-apply"
										onclick={() => applySuggestion(s)}
									>
										{m('invoices.modal.suggestions.apply')}
									</button>
								{/if}
							</div>
						{/each}
						{#if appliedSuggestionFields.length > 0}
							<p class="coding-suggestion-applied" data-testid="coding-suggestion-applied">
								{m('invoices.modal.suggestions.appliedNotSaved', {
									fields: formatList(appliedSuggestionFields.map(suggestionFieldLabel)),
								})}
							</p>
						{/if}
					</section>
				{/if}

				<div class="line-items-section">
					<div class="line-items-header">
						<span class="line-items-title">{m('invoices.modal.lineItems.title')}</span>
						{#if canEditLines && !lineFiguresFrozen}
							<button type="button" class="btn-secondary" onclick={addLineItem}>{m('invoices.modal.lineItems.addLine')}</button>
						{/if}
					</div>
					{#if lineItems.length > 0}
						<div class="line-items-scroll">
						<!-- Enter in a cell would submit the header form (Save, then
						     close); here it does nothing, as in a spreadsheet's cell.
						     The keydown is the inputs', bubbled; the table is not a
						     control itself. -->
						<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
						<table class="line-items-table" onkeydown={swallowLineEnter}>
							<thead>
								<tr>
									<th>#</th>
									<th>{m('invoices.modal.lineItems.colDescription')}</th>
									<th class="right">{m('invoices.modal.lineItems.colQty')}</th>
									<th class="right">{m('invoices.modal.lineItems.colUnitPrice')}</th>
									<th class="right">{m('invoices.modal.lineItems.colTax')}</th>
									<th class="right">{m('invoices.modal.lineItems.colTotal')}</th>
									<th>{m('invoices.modal.lineItems.colGl')}</th>
									<th></th>
								</tr>
							</thead>
							<tbody>
								{#each lineItems as li, idx}
									<tr>
										<td class="li-num">{idx + 1}</td>
										<td><input type="text" class="li-input" disabled={!canEditLines} aria-label={m('invoices.modal.lineItems.descriptionAria', { n: idx + 1 })} value={li.description ?? ''} oninput={(e) => updateLineItem(idx, 'description', e.currentTarget.value)} /></td>
										<td><input type="number" class="li-input right" step="0.01" disabled={!canEditLines || lineFiguresFrozen} aria-label={m('invoices.modal.lineItems.quantityAria', { n: idx + 1 })} value={li.quantity ?? ''} oninput={(e) => updateLineItem(idx, 'quantity', e.currentTarget.value ? parseFloat(e.currentTarget.value) : null)} /></td>
										<td><MoneyInput class="li-input right" currency={currency} disabled={!canEditLines || lineFiguresFrozen} aria-label={m('invoices.modal.lineItems.unitPriceAria', { n: idx + 1 })} value={li.unit_price ?? ''} oninput={(e) => updateLineItem(idx, 'unit_price', e.currentTarget.value || null)} /></td>
										<td><MoneyInput class="li-input right" currency={currency} disabled={!canEditLines || lineFiguresFrozen} aria-label={m('invoices.modal.lineItems.taxAria', { n: idx + 1 })} value={li.tax ?? ''} oninput={(e) => updateLineItem(idx, 'tax', e.currentTarget.value || null)} /></td>
										<td><MoneyInput class="li-input right" currency={currency} disabled={!canEditLines || lineFiguresFrozen} aria-label={m('invoices.modal.lineItems.totalAria', { n: idx + 1 })} value={li.total ?? ''} oninput={(e) => updateLineItem(idx, 'total', e.currentTarget.value || null)} /></td>
										<td>
										{#if glAccounts.length > 0}
											<select class="li-input li-gl" disabled={!canEditLines} aria-label={m('invoices.modal.lineItems.glAria', { n: idx + 1 })} value={li.gl_account ?? ''} onchange={(e) => updateLineItem(idx, 'gl_account', e.currentTarget.value)}>
												<option value="">—</option>
												<!-- A line coded before its account was retired keeps
												     that code through every save (only a code NEW to the
												     lines is judged), so it needs its own option, as the
												     header's does: without one the cell renders blank while
												     the row still carries the code. -->
												{#if li.gl_account && !glAccounts.some((a) => a.code === li.gl_account)}
													<option value={li.gl_account}>{li.gl_account}</option>
												{/if}
												{#each glAccounts as acct (acct.id)}
													<option value={acct.code}>{glLabel(acct, false)}</option>
												{/each}
											</select>
										{:else}
											<input type="text" class="li-input li-gl" disabled={!canEditLines} aria-label={m('invoices.modal.lineItems.glAria', { n: idx + 1 })} value={li.gl_account ?? ''} oninput={(e) => updateLineItem(idx, 'gl_account', e.currentTarget.value)} />
										{/if}
									</td>
										<td>
											{#if canEditLines && !lineFiguresFrozen}
											<button type="button" class="li-delete" aria-label={m('invoices.modal.lineItems.removeAria', { n: idx + 1 })} onclick={() => removeLineItem(idx)}>&times;</button>
											{/if}
										</td>
									</tr>
								{/each}
							</tbody>
						</table>
						</div>
					{:else}
						<p class="line-items-empty">{m('invoices.modal.lineItems.empty')}</p>
					{/if}
					{#if lineItemsDirty && canEditLines}
						<div class="line-items-actions">
							<!-- Secondary: the footer's Save also saves line changes
							     (`saveAllEdits`); this one saves the lines alone and keeps
							     the dialog open on the reconciliation verdict below. -->
							<button type="button" class="btn-secondary" disabled={savingLines} onclick={() => saveLineItems()}>
								{savingLines ? m('invoices.modal.lineItems.saving') : m('invoices.modal.lineItems.save')}
							</button>
							<span class="line-items-save-hint">{m('invoices.modal.lineItems.saveHint')}</span>
						</div>
					{/if}
					{#if lineTotalMismatch}
						<!-- role="alert" so the divergence is announced the moment the
						     save returns; the heading + the "cannot enter a payment run"
						     line carry the meaning in text, never by colour alone. -->
						<div class="line-total-mismatch" role="alert" data-testid="line-total-mismatch">
							<div class="ltm-head">
								<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
									<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>
								</svg>
								<span class="ltm-title">{m('invoices.modal.lineItems.mismatchTitle')}</span>
							</div>
							<dl class="ltm-figures">
								<div>
									<dt>{m('invoices.modal.lineItems.mismatchLinesLabel')}</dt>
									<dd><Money amount={lineTotalMismatch.line_items_total} currency={invoice.currency} mono /></dd>
								</div>
								<div>
									<dt>{m('invoices.modal.lineItems.mismatchHeaderLabel')}</dt>
									<dd><Money amount={lineTotalMismatch.header_amount} currency={invoice.currency} mono /></dd>
								</div>
							</dl>
							<p class="ltm-blocking">{m('invoices.modal.lineItems.mismatchBlocking')}</p>
							<p class="ltm-hint">{m('invoices.modal.lineItems.mismatchHint')}</p>
						</div>
					{/if}
				</div>

				<div class="contract-section">
					<span class="contract-label">{m('invoices.modal.contract.label')}</span>
					{#if contractId}
						<span class="contract-linked mono">{linkedContract?.contract_number ?? m('invoices.modal.contract.linked')}</span>
						{#if canManageInvoice}
							<button type="button" class="btn-danger" disabled={linkingContract} onclick={unlinkContract}>
								{linkingContract ? '…' : m('invoices.modal.contract.unlink')}
							</button>
						{/if}
					{:else if !canManageInvoice}
						<span class="contract-empty">{m('invoices.modal.contract.empty')}</span>
					{:else}
						<select class="contract-select" aria-label={m('invoices.modal.contract.selectAria')} bind:value={pickContractId}>
							<option value="">{m('invoices.modal.contract.selectPlaceholder')}</option>
							{#each contracts as c (c.id)}
								<option value={c.id}>{c.contract_number}{c.vendor_name ? ` — ${c.vendor_name}` : ''}</option>
							{/each}
						</select>
						<button type="button" class="btn-secondary" disabled={linkingContract || !pickContractId} onclick={linkContract}>
							{linkingContract ? '…' : m('invoices.modal.contract.link')}
						</button>
					{/if}
				</div>

				{#if liveWarnings?.filter(w => w.type !== 'missing_field' && w.type !== 'po_mismatch').length}
					<div class="warnings-list">
						{#each liveWarnings.filter(w => w.type !== 'missing_field' && w.type !== 'po_mismatch') as w}
							<div class="warning-item {w.severity}">
								<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
									<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>
							</svg>
							<!-- Same resolver as the `/invoices` row icon, so a finding cannot
							     read as German in the list and English in the tooltip. -->
							{invoiceWarningText(w, m)}
							{#if w.type === 'duplicate'}<HelpTip term="duplicate-invoice" />{/if}
							{#if w.type === 'duplicate' && w.related_invoices?.length}
								<!-- The earlier bill itself, so the person keying this one can
								     open it (sandbox journey F05). -->
								<span class="duplicate-originals" data-testid="duplicate-originals">
									{#each w.related_invoices as r (r.invoice_id ?? r.invoice_number ?? 'x')}
										{#if r.invoice_id}
											<a href="/invoices?id={r.invoice_id}">{m('invoices.modal.duplicateOf', { number: r.invoice_number ?? '—' })}</a>
										{:else}
											<span>{m('invoices.modal.duplicateOtherEntity')}</span>
										{/if}
									{/each}
								</span>
							{/if}
						</div>
						{/each}
					</div>
				{/if}

				{#if livePoMatch}
					{@const pm = livePoMatch}
					<div class="po-match {pm.status}">
						<div class="po-match-header">
							<span class="help-row po-match-title-row">
								<span class="po-match-title">{m('invoices.modal.poMatch.title')}</span>
								<HelpTip
									term={pm.match_type === '2-way'
										? 'two-way-match'
										: pm.match_type === '4-way'
											? 'four-way-match'
											: 'three-way-match'}
								/>
							</span>
							<span class="po-match-status {pm.status}">
								{#if pm.status === 'matched'}{m('invoices.modal.poMatch.matched')}
								{:else if pm.status === 'mismatch'}{m('invoices.modal.poMatch.mismatch')}
								{:else if pm.status === 'partial'}{m('invoices.modal.poMatch.partialReceipt')}
								{:else}{m('invoices.modal.poMatch.notFound')}
								{/if}
							</span>
							{#if pm.match_type !== 'none'}
								<span class="po-match-type">{pm.match_type}</span>
							{/if}
						</div>
						{#if pm.po_number}
							<div class="po-match-grid">
								<div>
									<span class="po-match-label">{m('invoices.modal.poMatch.poNumber')}</span>
									<span class="po-match-value mono">{pm.po_number}</span>
								</div>
								{#if pm.po_total !== null && !pm.po_total_unverifiable_reason}
									<!-- The PO's OWN currency, not the invoice's: the two can
									     differ, and that difference is what the currency guard
									     flags. Bare when the PO records none (decisions §197).
									     Hidden when the ERP's last sync could not confirm the
									     total: the figure on record is not the PO's any more,
									     and the issue line says so (decisions §323). -->
									<div>
										<span class="po-match-label">{m('invoices.modal.poMatch.poTotal')}</span>
										<span class="po-match-value mono" data-testid="po-match-total">{formatMoney(pm.po_total, { currency: pm.po_currency ?? null })}</span>
									</div>
								{/if}
								{#if pm.amount_variance_pct !== null && (isPositiveAmount(pm.amount_variance) || isNegativeAmount(pm.amount_variance))}
									<!-- invoice − PO. In the invoice's currency only when the PO
									     is proven to share it; against a PO with no currency it is
									     a face-value difference, so it is shown bare. A currency
									     mismatch has no variance at all (`null`). -->
									<div>
										<span class="help-row">
											<span class="po-match-label">{m('invoices.modal.poMatch.variance')}</span>
											<HelpTip term="match-tolerance" />
										</span>
										<span
											class="po-match-value mono"
											class:variance-pos={isPositiveAmount(pm.amount_variance)}
											class:variance-neg={isNegativeAmount(pm.amount_variance)}
										>
											{isPositiveAmount(pm.amount_variance) ? '+' : ''}{formatMoney(pm.amount_variance, {
												currency: pm.currency_check === 'same' ? invoice.currency : null
											})}
											({pm.amount_variance_pct > 0 ? '+' : ''}{formatPercent(pm.amount_variance_pct, { minimumFractionDigits: 1 })})
										</span>
									</div>
								{/if}
							</div>
							{#if pm.currency_check === 'unknown'}
								<p class="po-match-note" data-testid="po-match-currency-unknown">
									{m('invoices.modal.poMatch.currencyUnknown')}
								</p>
							{/if}
						{/if}
						{#if pm.match_type === '4-way' || pm.inspection_result || pm.inspection_required}
							<div class="po-match-inspection">
								<span class="po-match-label">{m('invoices.modal.poMatch.qualityInspection')}</span>
								<HelpTip term="quality-inspection" />
								{#if pm.inspection_result}
									<Badge tone={INSPECTION_TONES[pm.inspection_result]} variant={pm.inspection_result}>
										{#if pm.inspection_result === 'pass'}{m('invoices.modal.poMatch.passed')}
										{:else if pm.inspection_result === 'fail'}{m('invoices.modal.poMatch.failed')}
										{:else}{m('invoices.modal.poMatch.partial')}
										{/if}
									</Badge>
									{#if pm.inspection_accepted_quantity !== null}
										<span class="po-match-value mono">
											{m('invoices.modal.poMatch.accepted', { qty: pm.inspection_accepted_quantity })}
										</span>
									{/if}
								{:else if pm.inspection_required}
									<Badge tone="danger" variant="missing">{m('invoices.modal.poMatch.requiredMissing')}</Badge>
								{/if}
							</div>
						{/if}
						{#if pm.issues.length > 0}
							<!-- Localized like the warnings list above it, so the
							     panel never shows a German finding over an English
							     issue. A string entry is a match persisted before
							     issues carried codes, and renders as written. -->
							<ul class="po-match-issues">
								{#each pm.issues as issue}
									<li>{poMatchIssueText(issue, m)}</li>
								{/each}
							</ul>
						{/if}
					</div>
				{/if}

				{#if submitOffered && missingFields.length > 0}
					<div class="validation-hint">{m('invoices.modal.requiredHint', { fields: formatList(missingFields) })}</div>
				{/if}

				{#if invoice.approved_by || invoice.rejected_by || liveAssignedTo}
					<div class="meta-section">
						{#if liveAssignedTo}
							<div class="meta-item">
								<span class="meta-label">{m('invoices.modal.meta.assignedTo')}</span>
								<span class="meta-value">{liveAssignedTo}</span>
							</div>
						{/if}
						{#if invoice.approved_by}
							<div class="meta-item">
								<span class="meta-label">{m('invoices.modal.meta.approvedBy')}</span>
								<span class="meta-value approved">{invoice.approved_by}</span>
								{#if invoice.approval_date}
									<span class="meta-date">{invoice.approval_date}</span>
								{/if}
							</div>
						{/if}
						{#if invoice.rejected_by}
							<div class="meta-item">
								<span class="meta-label">{m('invoices.modal.meta.rejectedBy')}</span>
								<span class="meta-value rejected">{invoice.rejected_by}</span>
							</div>
						{/if}
					</div>
				{/if}

				{#if chainLevels.length > 0}
					<ApprovalChainProgress
						levels={chainLevels}
						currentLevel={chainCurrentLevel}
						{resolveApproverName}
						statusLabel={chainStatusLabel}
						formatProgress={chainProgressLabel}
						anyApproverLabel={m('invoices.modal.chain.anyApprover')}
						title={m('invoices.modal.chain.title')}
						helpTerm="approval-chain"
					/>
				{/if}

				<!-- A posted invoice keeps its bill of record after it moves on
				     (`done`, or voided back to `approved`), so the column, not the
				     status, decides whether there is a reference to show. -->
				{#if isErpStatus || invoice.erp_document_id || (status === 'failed' && erpInfo)}
					<div class="erp-section">
						<div class="help-row erp-title-row">
							<div class="erp-title">{m('invoices.modal.erp.title')}</div>
							<HelpTip term="erp-sync" />
						</div>
						<div class="erp-details">
							{#if invoice.erp_document_id}
								<!-- The URL is the backend's (`erp_adapters/deep_links.py`,
								     the one provider → URL mapping); none is built here. -->
								<div class="erp-row" data-testid="erp-reference">
									<span class="erp-label">{m('invoices.modal.erp.reference')}</span>
									{#if invoice.erp_document_url}
										<a
											class="erp-value erp-link"
											href={invoice.erp_document_url}
											target="_blank"
											rel="noopener noreferrer"
											data-testid="erp-reference-link"
										>
											<code>{invoice.erp_document_id}</code>
											<span class="visually-hidden">{m('invoices.modal.erp.opensInErp')}</span>
										</a>
									{:else}
										<code class="erp-value">{invoice.erp_document_id}</code>
									{/if}
								</div>
							{/if}
							{#if erpInfo?.erp_document_id}
								<div class="erp-row">
									<span class="erp-label">{m('invoices.modal.erp.documentId')}</span>
									<code class="erp-value">{erpInfo.erp_document_id}</code>
								</div>
							{/if}
							{#if erpInfo?.last_error}
								<div class="erp-row erp-error">
									<span class="erp-label">{m('invoices.modal.erp.error')}</span>
									<span class="erp-value" data-testid="erp-error">
										{erpRefusalText(erpInfo.refusal, m) ?? erpInfo.last_error}
									</span>
								</div>
							{/if}
						</div>
						{#if retryOffered}
							<button
								type="button"
								class="btn-secondary retry-erp"
								data-testid="retry-erp"
								disabled={retryingErp || !isAllowed(retryVerdict)}
								aria-describedby={retryRefusal ? 'retry-erp-refusal' : undefined}
								onclick={handleRetryErp}
							>
								<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>
								{retryingErp ? m('invoices.modal.erp.retrying') : m('invoices.modal.erp.retrySend')}
							</button>
							{#if retryRefusal}
								<!-- Why Retry is disabled, from the server's verdict: the same
								     sentence the retry would 409 with (an open exception, a live
								     payment, a held vendor, the plan). -->
								<p class="review-refusal" id="retry-erp-refusal" data-testid="retry-erp-refusal">
									{refusalText(retryRefusal, m)}
								</p>
							{/if}
						{/if}
						{#if voidErpOffered}
							<button
								type="button"
								class="btn-secondary void-erp"
								data-testid="void-erp"
								disabled={!isAllowed(voidErpVerdict)}
								aria-describedby={voidErpRefusal ? 'void-erp-refusal' : undefined}
								onclick={() => (showVoidErpDialog = true)}
							>
								{m('invoices.modal.voidErp.open')}
							</button>
							{#if voidErpRefusal}
								<!-- Why Void is disabled, from the server's verdict: the
								     sentence `POST /void-erp` would refuse with. -->
								<p class="review-refusal" id="void-erp-refusal" data-testid="void-erp-refusal">
									{refusalText(voidErpRefusal, m)}
								</p>
							{/if}
						{/if}
						{#if isOffered(verdicts?.erp_orphan_lookup_refusal) && !isOffered(verdicts?.erp_bill_confirm_refusal)}
							<!-- The bill this failed push may have left in the ERP
							     (decisions §556): find it, then void or keep it. Shown
							     from the server's verdict alone (§560); keyed on the
							     invoice so one invoice's bill never shows on another.
							     Not beside the shared-key confirmation below: that push
							     was refused before it created a bill, so this panel could
							     only state its own refusal next to a second, disabled
							     "Find it in the ERP". The confirmation finds the one bill
							     in question and is the action that resolves the failure. -->
							{#key invoice.id}
								<ErpOrphanBill
									invoiceId={invoice.id}
									verdict={verdicts?.erp_orphan_lookup_refusal ?? null}
									idPrefix="invoice-erp-orphan"
									onvoided={() => loadVerdicts()}
								/>
							{/key}
						{/if}
						{#if isOffered(verdicts?.erp_bill_confirm_refusal)}
							<!-- A push refused because another invoice shares this
							     supplier + number (§572): confirm the bill found there
							     is this invoice's, which retries the push (§587). From
							     the server's verdict alone; like Retry ERP Send, a
							     confirmation closes the modal and the host refetches. -->
							{#key invoice.id}
								<ErpBillConfirm
									invoiceId={invoice.id}
									verdict={verdicts?.erp_bill_confirm_refusal ?? null}
									idPrefix="invoice-erp-bill-confirm"
									onconfirmed={() => onclose()}
								/>
							{/key}
						{/if}
					</div>
				{/if}

				{#if canRouteIntercompany && entityStore.multiEntity}
					<section class="ic-section" data-testid="intercompany">
						<div class="help-row">
							<div class="ic-title">{m('invoices.modal.intercompany.title')}</div>
							<HelpTip term="intercompany" />
						</div>
						{#if mirrorInvoiceId}
							<!-- Already routed. The pairing is settled: the backend only
							     stamps a counterparty while unrouted and returns the same
							     mirror on a repeat call, so there is no action left to
							     offer here — only the state. -->
							<p class="ic-routed" data-testid="intercompany-routed">
								{m('invoices.modal.intercompany.routed', {
									entity: entityName(counterpartyEntityId),
								})}
							</p>
							<p class="ic-mirror">
								{m('invoices.modal.intercompany.mirrorId')}
								<code class="ic-mirror-id" data-testid="intercompany-mirror-id">{mirrorInvoiceId}</code>
							</p>
						{:else}
							<p class="ic-hint">{m('invoices.modal.intercompany.hint')}</p>
							<label class="ic-picker">
								<span>{m('invoices.modal.intercompany.counterparty')}</span>
								<select
									bind:value={selectedCounterparty}
									onchange={() => { icArmed = false; icError = ''; }}
									data-testid="intercompany-counterparty"
								>
									<option value="">{m('invoices.modal.intercompany.selectEntity')}</option>
									{#each counterpartyOptions as e (e.id)}
										<option value={e.id}>{e.name}</option>
									{/each}
								</select>
							</label>
							<div class="ic-actions">
								<RowAction
									variant="danger"
									armed={icArmed}
									disabled={icBusy || !selectedCounterparty}
									onclick={handleRouteIntercompany}
								>
									{#if icBusy}
										{m('invoices.modal.intercompany.routing')}
									{:else if icArmed}
										{m('invoices.modal.intercompany.confirm', {
											entity: entityName(selectedCounterparty),
										})}
									{:else}
										{m('invoices.modal.intercompany.route')}
									{/if}
								</RowAction>
								{#if icArmed}
									<button type="button" class="ic-cancel" onclick={() => (icArmed = false)}>
										{m('common.cancel')}
									</button>
								{/if}
							</div>
							{#if icError}
								<p class="ic-error" data-testid="intercompany-error">{icError}</p>
							{/if}
						{/if}
					</section>
				{/if}

				{#if priors.vendor_cache_applied.length > 0 || priors.rag_neighbors.length > 0}
					<div class="priors-section">
						<button
							type="button"
							class="priors-toggle"
							onclick={() => (priorsOpen = !priorsOpen)}
							aria-expanded={priorsOpen}
						>
							<span class="priors-title">{m('invoices.modal.priors.title')}</span>
							<span class="priors-chips">
								{#if priors.vendor_cache_applied.length > 0}
									<Badge tone="accent" variant="priors-chip">{m('invoices.modal.priors.vendorCacheChip', { count: priors.vendor_cache_applied.length })}</Badge>
								{/if}
								{#if priors.rag_neighbors.length > 0}
									<Badge tone="accent" variant="priors-chip">{m('invoices.modal.priors.ragChip', { count: priors.rag_neighbors.length })}</Badge>
								{/if}
							</span>
							<span class="priors-caret">{priorsOpen ? '▾' : '▸'}</span>
						</button>

						{#if priorsOpen}
							<div class="priors-body">
								{#if priors.vendor_cache_applied.length > 0}
									<div class="priors-group">
										<div class="priors-group-title">{m('invoices.modal.priors.cacheGroupTitle')}</div>
										<div class="priors-tags">
											{#each priors.vendor_cache_applied as field}
												<span class="priors-tag">{field}</span>
											{/each}
										</div>
										<div class="priors-help">
											{m('invoices.modal.priors.cacheHelp')}
										</div>
									</div>
								{/if}

								{#if priors.rag_neighbors.length > 0}
									<div class="priors-group">
										<div class="priors-group-title">{m('invoices.modal.priors.ragGroupTitle')}</div>
										<table class="priors-table">
											<thead>
												<tr>
													<th>{m('invoices.modal.priors.colSimilarity')}</th>
													<th>{m('invoices.modal.priors.colVendor')}</th>
													<th>{m('invoices.modal.priors.colInvoice')}</th>
													<th>{m('invoices.modal.priors.colAmount')}</th>
												</tr>
											</thead>
											<tbody>
												{#each priors.rag_neighbors as n}
													<tr>
														<td>{formatRatioPercent(n.similarity, { maximumFractionDigits: 0 })}</td>
														<td>{n.vendor_name ?? '—'}</td>
														<td>{n.invoice_number ?? '—'}</td>
														<td>{formatMoney(n.amount, { currency: invoice.currency })}</td>
													</tr>
												{/each}
											</tbody>
										</table>
										<div class="priors-help">
											{m('invoices.modal.priors.ragHelp')}
										</div>
									</div>
								{/if}
							</div>
						{/if}
					</div>
				{/if}

				<!-- Always mounted, so `data-ready` is a signal even for an invoice
				     with no activity: true once a fetch has settled AND the label
				     slice has landed, with no fetch in flight (decisions §534). -->
				<div
					bind:this={activitySection}
					class="activity-section"
					data-testid="invoice-activity"
					data-ready={auditFetched && auditLabelsReady && !auditLoading ? 'true' : 'false'}
				>
					<div class="activity-title">{m('invoices.modal.activity.title')}</div>
					{#if activityView === 'loading'}
						<LoadingState testId="invoice-activity-loading" />
					{:else if activityView === 'errored'}
						<LoadError
							message={m('invoices.modal.activity.loadError')}
							onretry={() => void loadAuditLog()}
							testId="invoice-activity-error"
						/>
					{:else if activityView === 'empty'}
						<p class="activity-empty" data-testid="invoice-activity-empty">
							{m('invoices.modal.activity.empty')}
						</p>
					{:else}
						<div class="activity-list">
							{#each auditLog as entry}
								<div
									class="activity-item"
									data-audit-id={entry.id}
									data-testid={isExtractionFailure(entry) ? 'invoice-activity-extraction-failed' : undefined}
								>
									<div class="activity-dot"></div>
									<div class="activity-content">
										<span class="activity-action">{actionLabel(entry.action)}</span>
										{#if entry.actor_name}
											<span class="activity-actor">{m('invoices.modal.activity.by', { actor: entry.actor_name })}</span>
										{/if}
										{#if entry.details?.reason}
											<span class="activity-detail">— {entry.details.reason}</span>
										{/if}
										{#if entry.action === 'invoice.extraction_completed' && entry.details?.confidence}
											<span class="activity-detail">{m('invoices.modal.activity.confidence', { method: String(entry.details.method), pct: formatRatioPercent(entry.details.confidence as number, { maximumFractionDigits: 0 }) })}</span>
										{/if}
										{#if entry.action === 'invoice.extraction_completed' && entry.details?.gl_suggested}
											<span class="activity-detail">{m('invoices.modal.activity.glSuggested', { gl: String(entry.details.gl_suggested) })}</span>
										{/if}
										{#if entry.action === 'invoice.extraction_completed' && entry.details?.vendor_action === 'created'}
											<span class="activity-detail">{m('invoices.modal.activity.newVendor')}</span>
										{/if}
										<!-- The localized reason, never `details.error`: that is the
										     provider's raw text and can quote the document (§358). -->
										{#if isExtractionFailure(entry)}
											<span class="activity-detail error" data-testid="invoice-activity-extraction-reason">— {m(extractionFailureReasonKey(entry))}</span>
										{/if}
										{#if fieldChanges(entry).length > 0}
											<ul class="activity-changes">
												{#each fieldChanges(entry) as [field, change] (field)}
													<li>
														<span class="change-field">{fieldLabel(field)}:</span>
														<span class="change-old">{change.old ?? '—'}</span>
														<span class="change-arrow">→</span>
														<span class="change-new">{change.new ?? '—'}</span>
													</li>
												{/each}
											</ul>
										{/if}
										{#if assignmentDetail(entry)}
											<span class="activity-detail" data-testid="activity-assignment">— {assignmentDetail(entry)}</span>
										{/if}
									</div>
									<span class="activity-time">{formatAuditDate(entry.created_at)}</span>
								</div>
							{/each}
						</div>
					{/if}
				</div>

				<div class="chat-section">
					<SupplierChatThread
						surface="ap"
						thread={chatThread}
						currentUserId={auth.user?.id}
						members={chatMembers}
						templates={chatTemplates}
						loading={chatLoading}
						onsend={handleChatSend}
						onresolve={handleChatResolve}
						onreopen={handleChatReopen}
						ondownload={handleChatDownload}
					/>
				</div>

				<!-- Structured e-invoicing. Distinct from the invoice's own source
				     document (the PDF in the left pane): this GENERATES a
				     standards-compliant XML from the invoice's data, in the dialect
				     the receiver's jurisdiction expects. -->
				<div class="einvoice-section" data-testid="einvoice-section">
					<div class="help-row review-title-row">
						<div class="review-title">{m('invoices.modal.einvoice.title')}</div>
						<HelpTip term="e-invoice" />
					</div>
					<p class="einvoice-hint">{m('invoices.modal.einvoice.hint')}</p>

					<!-- The shared APG menu button: arrows, Home / End, typeahead, Esc back to
					     the trigger (stopped there, so the invoice dialog stays open). -->
					<MenuButton
						label={einvoiceBusy
							? m('invoices.modal.einvoice.preparing')
							: m('invoices.modal.einvoice.download')}
						menuLabel={m('invoices.modal.einvoice.download')}
						items={E_INVOICE_FORMATS.map((opt) => ({
							value: opt.format,
							label: m(opt.labelKey),
							testId: `einvoice-format-${opt.format}`
						}))}
						onselect={handleEinvoiceDownload}
						busy={einvoiceBusy !== null}
						testId="einvoice-menu-toggle"
						menuTestId="einvoice-menu"
					/>

					{#if einvoiceError}
						<div class="einvoice-error" role="alert" data-testid="einvoice-error">
							<p class="einvoice-error-title">
								{einvoiceError.invalid
									? m('invoices.modal.einvoice.invalidTitle', {
											format: einvoiceFormatLabel(einvoiceError.format)
										})
									: m('invoices.modal.einvoice.failed', {
											format: einvoiceFormatLabel(einvoiceError.format)
										})}
							</p>
							{#if einvoiceError.issues.length > 0}
								<EInvoiceIssueList issues={einvoiceError.issues} />
							{:else if einvoiceError.detail}
								<p class="einvoice-error-detail">{einvoiceError.detail}</p>
							{/if}
						</div>
					{/if}

					{#if canSendPeppol}
						<div class="peppol-block">
							<div class="help-row peppol-title-row">
								<div class="peppol-title">{m('invoices.modal.peppol.title')}</div>
								<HelpTip term="peppol" />
							</div>
							{#if !peppolStatusReady}
								<p class="einvoice-hint" data-testid="peppol-not-sendable">
									{m('invoices.modal.peppol.notSendable')}
								</p>
							{:else if !peppolResult}
								<!--
									The transmission state on OPEN, from the invoice's own
									transmission log. Four distinct states — a read that
									failed says so rather than degrading into "not yet
									transmitted", and attempts that all FAILED are re-sendable
									(the backend's partial unique index excludes them), so
									they must not read as done.
								-->
								<p class="peppol-state" data-testid="peppol-state">
									{#if peppolTransmissionsErrored}
										{m('invoices.modal.peppol.state.unknown')}
									{:else if peppolTransmissions === null}
										{m('invoices.modal.peppol.state.loading')}
									{:else if peppolLive}
										{m('invoices.modal.peppol.state.transmitted', {
											date: formatAuditDate(peppolLive.transmitted_at ?? peppolLive.created_at)
										})}
										{#if peppolLive.message_id}
											<span class="peppol-msgid"
												>{m('invoices.modal.peppol.messageId', {
													id: peppolLive.message_id
												})}</span
											>
										{/if}
									{:else if peppolTransmissions.length > 0}
										{m('invoices.modal.peppol.state.failedOnly')}
									{:else}
										{m('invoices.modal.peppol.state.none')}
									{/if}
								</p>
							{/if}
							{#if !peppolStatusReady}
								<!-- The send controls stay behind the same gate the backend
								     enforces; only the state line above is independent of it. -->
							{:else if peppolResult}
								<p class="peppol-result" data-testid="peppol-result">
									{peppolResult.already_sent
										? m('invoices.modal.peppol.alreadySent')
										: m('invoices.modal.peppol.sent')}
									{#if peppolResult.message_id}
										<span class="peppol-msgid"
											>{m('invoices.modal.peppol.messageId', {
												id: peppolResult.message_id
											})}</span
										>
									{/if}
								</p>
							{:else if showPeppolForm}
								<div class="peppol-form" data-testid="peppol-form">
									<p class="einvoice-hint">{m('invoices.modal.peppol.hint')}</p>
									<label class="peppol-field">
										<span>{m('invoices.modal.peppol.receiverScheme')}</span>
										<input
											type="text"
											data-testid="peppol-receiver-scheme"
											bind:value={peppolReceiverScheme}
											placeholder="9930"
										/>
									</label>
									<label class="peppol-field">
										<span>{m('invoices.modal.peppol.receiverValue')}</span>
										<input
											type="text"
											data-testid="peppol-receiver-value"
											bind:value={peppolReceiverValue}
										/>
									</label>
									<p class="einvoice-hint">{m('invoices.modal.peppol.idempotentNote')}</p>
									<div class="reject-actions">
										<button
											type="button"
											class="btn-cancel"
											onclick={() => {
												showPeppolForm = false;
												peppolError = null;
											}}>{m('common.cancel')}</button
										>
										<button
											type="button"
											class="btn-primary"
											data-testid="peppol-confirm"
											disabled={peppolSending ||
												!peppolReceiverScheme.trim() ||
												!peppolReceiverValue.trim()}
											onclick={handlePeppolSend}
										>
											{peppolSending
												? m('invoices.modal.peppol.sending')
												: m('invoices.modal.peppol.confirm')}
										</button>
									</div>
								</div>
							{:else}
								<button
									type="button"
									class="btn-secondary"
									data-testid="peppol-send"
									onclick={() => {
										showPeppolForm = true;
										peppolError = null;
									}}
								>
									{m('invoices.modal.peppol.send')}
								</button>
							{/if}
							{#if peppolError}
								<div class="einvoice-error" role="alert" data-testid="peppol-error">
									<p class="einvoice-error-title">{m('invoices.modal.peppol.failed')}</p>
									{#if peppolError.issues.length > 0}
										<EInvoiceIssueList issues={peppolError.issues} />
									{:else}
										<p class="einvoice-error-detail">{peppolError.detail}</p>
									{/if}
								</div>
							{/if}
						</div>
					{/if}
				</div>
				</div>

				<footer class="form-actions" data-testid="invoice-modal-actions">
				{#if canReview}
					<div class="review-section">
						<div class="help-row review-title-row">
							<div class="review-title">{m('invoices.modal.review.title')}</div>
							<HelpTip term="segregation-of-duties" />
						</div>
						{#if assignedTo && assignedNoteShown}
							<!-- Non-blocking: any approver the server accepts may act; this
							     only keeps them from taking a colleague's invoice unawares.
							     "You can still act as an approver" only when the server says
							     the reader CAN approve: beside a refusal it contradicted the
							     line under it (sandbox finding F08). -->
							<p
								class="review-assigned-hint review-assigned-note"
								id="review-assigned-elsewhere"
								data-testid="review-assigned-elsewhere"
							>
								{#if approveRefusal}
									{m('invoices.modal.review.assignedHintPre')}<strong>{assignedTo.name}</strong>{m('invoices.modal.review.assignedHintPost')}
								{:else if assignedTo.name}
									{m('invoices.modal.review.assignedElsewherePre')}<strong>{assignedTo.name}</strong>{m('invoices.modal.review.assignedElsewherePost')}
								{:else}
									{m('invoices.modal.review.assignedElsewhereUnnamed')}
								{/if}
							</p>
						{/if}
						{#if approveRefusal && !showRejectForm}
							<!-- The server's own reason, localized from its code, ABOVE the
							     buttons: the reader learns WHO must approve before meeting
							     an Approve they cannot use (sandbox finding F08). -->
							<p class="review-refusal review-refusal-lead" id="approve-refusal" data-testid="approve-refusal">
								<ApprovalRefusal refusal={approveRefusal} />
							</p>
						{/if}
						{#if showRejectForm}
							<div class="reject-form">
								<textarea
									class="reject-input"
									placeholder={m('invoices.modal.review.rejectPlaceholder')}
									aria-label={m('invoices.modal.review.rejectAria')}
									bind:value={rejectReason}
									rows="2"
								></textarea>
								<div class="reject-actions">
									<button type="button" class="btn-cancel" onclick={() => { showRejectForm = false; rejectReason = ''; }}>{m('common.cancel')}</button>
									<button type="button" class="btn-danger" class:armed={!!rejectReason.trim()} disabled={reviewing || !rejectReason.trim()} onclick={() => handleReject()}>
										{reviewing ? m('invoices.modal.review.rejecting') : m('invoices.modal.review.confirmReject')}
									</button>
									{#if onnext}
										<button type="button" class="btn-secondary" disabled={reviewing || !rejectReason.trim()} onclick={() => handleReject(true)} data-testid="reject-and-next">
											{m('invoices.modal.review.rejectAndNext')}
										</button>
									{/if}
								</div>
							</div>
						{:else}
							<div class="review-actions">
								{#if isOffered(verdicts?.approve)}
									<!-- Refused, it is drawn as a locked control, not a dimmed
									     blue one: at half opacity the primary fill still read as a
									     button that did nothing when pressed (sandbox finding F08). -->
									<button
										type="button"
										class="btn-primary review-choice"
										class:review-choice-locked={!isAllowed(verdicts?.approve)}
										disabled={reviewing || !isAllowed(verdicts?.approve)}
										aria-describedby={approveDescribedBy}
										onclick={() => handleApprove()}
									>
										{#if isAllowed(verdicts?.approve)}
											<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>
										{:else}
											<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>
										{/if}
										{reviewing ? m('invoices.modal.review.approving') : m('invoices.modal.review.approve')}
									</button>
								{/if}
								{#if isOffered(verdicts?.reject)}
									<button
										type="button"
										class="btn-danger review-choice"
										disabled={reviewing || !isAllowed(verdicts?.reject)}
										aria-describedby={rejectDescribedBy}
										onclick={() => (showRejectForm = true)}
									>
										<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
										{m('invoices.modal.review.reject')}
									</button>
								{/if}
								{#if onnext && isAllowed(verdicts?.approve)}
									<!-- After Reject, not beside Approve: the two decisions take
									     the first rows when the row wraps (a 320px dialog stacks
									     all three), so neither falls below the footer's fold.
									     Only when Approve itself is open: refused, the locked
									     Approve and its reason already say it, and a second locked
									     button cost a phone's footer a whole row (sandbox F10). -->
									<button
										type="button"
										class="btn-secondary review-choice"
										disabled={reviewing}
										aria-describedby={approveDescribedBy}
										onclick={() => handleApprove(true)}
										data-testid="approve-and-next"
									>
										{m('invoices.modal.review.approveAndNext')}
									</button>
								{/if}
							</div>
						{/if}
						{#if canAssignReviewer && assignOptions.length > 0}
							<!-- Route an invoice already in review: one that never
							     passed Submit's picker (an extraction, an import, the
							     portal) had no assign control at all (issue #804). -->
							<div class="review-assign" data-testid="review-assign">
								<select
									class="approver-select"
									aria-label={m('invoices.modal.review.assignLabel')}
									bind:value={assignChoice}
									disabled={assigning}
								>
									<option value="">{m('invoices.modal.approverPlaceholder')}</option>
									{#each assignOptions as user (user.id)}
										<option value={user.id}>{user.full_name}</option>
									{/each}
								</select>
								<button
									type="button"
									class="btn-secondary"
									disabled={assigning || !assignChoice}
									onclick={assignReviewer}
									data-testid="review-assign-submit"
								>
									{assigning ? m('invoices.modal.review.assigning') : m('invoices.modal.review.assign')}
								</button>
							</div>
						{:else if noOtherApprover}
							<p class="review-refusal" data-testid="review-no-other-approver">
								{m('invoices.modal.review.noOtherApprover')}
								{#if canInviteUsers}
									<a href="/admin" data-testid="review-invite-approver">{m('invoices.modal.review.soleUserInvite')}</a>
								{:else}
									{m('invoices.modal.review.askAdminToInvite')}
								{/if}
							</p>
						{/if}
					</div>
				{:else if verdictsLoading}
					<div class="review-section">
						<LoadingState label={m('invoices.modal.review.checking')} testId="review-verdicts-loading" />
					</div>
				{:else if isReadyForReview && liveAssignedTo}
					<div class="review-section">
						<p class="review-assigned-hint">{m('invoices.modal.review.assignedHintPre')}<strong>{liveAssignedTo}</strong>{m('invoices.modal.review.assignedHintPost')}</p>
					</div>
				{/if}

					<div class="footer-right">
						{#if (canSubmit && (submitRefusal || awaitingApprover)) || (resubmitOffered && resubmitRefusal) || (recallOffered && recallRefusal) || (replaceStepsOffered && replaceStepsRefusal)}
							<!-- Why a footer action is refused, on its own line ABOVE the
							     buttons (ui/RefusalNote, ui-patterns § Showing the reason);
							     each refused button names its note in aria-describedby. -->
							<div class="footer-refusals">
								{#if canSubmit && submitRefusal}
									<!-- The server's reason Submit would be refused (an ERP export
									     gate, a clerk past the entry window), localized from its
									     code, instead of a 409 after the click. -->
									<RefusalNote id="submit-refusal" reason={refusalText(submitRefusal, m)} testid="submit-refusal" />
								{:else if canSubmit && awaitingApprover}
									<!-- The one reason Submit is disabled that the reader can fix
									     here: say so rather than leaving it greyed. -->
									<RefusalNote
										id="approver-required-hint"
										reason={m('invoices.modal.approverRequiredHint')}
										testid="approver-required-hint"
									/>
								{/if}
								{#if resubmitOffered && resubmitRefusal}
									<RefusalNote id="resubmit-refusal" reason={refusalText(resubmitRefusal, m)} testid="resubmit-refusal" />
								{/if}
								{#if recallOffered && recallRefusal}
									<!-- Why the approval can't be taken back, from the server's
									     verdict: a bill the ERP may hold, a rail paying it, a
									     PEPPOL transmission or an inter-company pair. -->
									<RefusalNote id="recall-refusal" reason={refusalText(recallRefusal, m)} testid="recall-refusal" />
								{/if}
								{#if replaceStepsOffered && replaceStepsRefusal}
									<RefusalNote id="replace-steps-refusal" reason={replaceStepsRefusal} testid="replace-steps-refusal" />
								{/if}
							</div>
						{/if}
						<button type="button" class="btn-cancel" onclick={requestClose}>{m('common.cancel')}</button>
						{#if canExtract || extracting}
							<button type="button" class="btn-secondary" disabled={extracting} onclick={handleExtract}>
								{#if extracting}
									<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="10" stroke-dasharray="31.4" stroke-dashoffset="10"><animateTransform attributeName="transform" type="rotate" from="0 12 12" to="360 12 12" dur="0.8s" repeatCount="indefinite"/></circle></svg>
									{extractionStatus || m('invoices.modal.extracting')}
								{:else}
									<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="9" y1="15" x2="15" y2="15"/></svg>
									{status === 'failed' ? m('invoices.modal.reExtract') : m('invoices.modal.extract')}
								{/if}
							</button>
						{/if}
						{#if canWrite && isExtracting && !extracting}
							<button type="button" class="btn-secondary" disabled={resettingExtraction} onclick={handleResetExtraction}>
								{resettingExtraction ? m('invoices.modal.resetting') : m('invoices.modal.reset')}
							</button>
						{/if}
						{#if canWrite && !isDone}
							<!-- `.btn-save` / `.btn-submit` are e2e hooks with no CSS. Submit (or, for a
							     reviewer, Approve in the review row) is the footer's lead action when
							     offered, so Save steps back to secondary: one .btn-primary per footer. -->
							<button
								type="submit"
								class="btn-save {canSubmit || resubmitOffered || (canReview && isOffered(verdicts?.approve)) ? 'btn-secondary' : 'btn-primary'}"
								disabled={saving || extractionRunning || saveWait !== null}
								aria-busy={saveWait === 'loading' ? 'true' : undefined}
								aria-describedby={saveWait ? 'save-wait-reason' : undefined}
							>
								{saving ? m('common.saving') : m('common.save')}
							</button>
							{#if saveWait}
								<!-- Why Save is not pressable yet, for the button's
								     description: the visible cue is the review region's
								     loading line or the LoadError above the form. -->
								<span id="save-wait-reason" class="visually-hidden" data-testid="save-wait-reason">
									{saveWait === 'loading' ? m('invoices.modal.review.checking') : m('invoices.modal.verdictsLoadError')}
								</span>
							{/if}
						{/if}
						{#if canSubmit}
							{#if needsApproverSelect && reviewerOptions.length > 0}
								<select class="approver-select" aria-label={m('invoices.modal.assignApprover')} bind:value={selectedApproverId}>
									<option value="">{m('invoices.modal.approverPlaceholder')}</option>
									{#each reviewerOptions as user}
										<option value={user.id}>{user.full_name}</option>
									{/each}
								</select>
							{:else if approverNote}
								<!-- No picker to offer. Say what Submit will do instead of
								     leaving a disabled button with no explanation. -->
								<p class="approver-note">{approverNote}</p>
							{/if}
							<button
								type="button"
								class="btn-primary btn-submit"
								disabled={submitting || awaitingApprover || !isAllowed(completeVerdict)}
								aria-describedby={submitRefusal
									? 'submit-refusal'
									: awaitingApprover
										? 'approver-required-hint'
										: undefined}
								onclick={submitDone}
							>
								{submitting ? m('invoices.modal.submitting') : submitLabel}
							</button>
						{/if}
						{#if resubmitOffered}
							<button
								type="button"
								class="btn-primary btn-submit"
								data-testid="resubmit-for-review"
								disabled={resubmitting || saving || !isAllowed(resubmitVerdict)}
								aria-describedby={resubmitRefusal ? 'resubmit-refusal' : undefined}
								onclick={handleResubmit}
							>
								{resubmitting ? m('invoices.modal.submitting') : m('invoices.modal.submit.resubmit')}
							</button>
						{/if}
						{#if recallOffered}
							<button
								type="button"
								class="btn-cancel"
								data-testid="recall-approval"
								disabled={saving || !isAllowed(recallVerdict)}
								aria-describedby={recallRefusal ? 'recall-refusal' : undefined}
								onclick={() => (showRecallDialog = true)}
							>
								{m('invoices.modal.recall.open')}
							</button>
						{/if}
						{#if replaceStepsOffered}
							<button
								type="button"
								class="btn-secondary"
								data-testid="replace-steps"
								disabled={saving || !isAllowed(replaceStepsVerdict) || replaceStepsRefusal !== null}
								aria-describedby={replaceStepsRefusal ? 'replace-steps-refusal' : undefined}
								onclick={() => (showReplaceStepsDialog = true)}
							>
								{m('invoices.modal.replaceSteps.open')}
							</button>
						{/if}
					</div>
				</footer>
			</form>
		</div>
	</div>
</Modal>

{#if showRecallDialog}
	<!-- A sibling of the invoice dialog, not a child: its Esc and focus trap
	     stay its own, and the invoice dialog is closed once the recall lands
	     (the host refetches its list, as after every workflow action). -->
	<RecallApprovalModal
		invoiceId={invoice.id}
		needsNewSteps={verdicts?.recall_needs_new_steps === true}
		onclose={() => (showRecallDialog = false)}
		onrecalled={() => {
			showRecallDialog = false;
			onclose();
		}}
	/>
{/if}

{#if showReplaceStepsDialog}
	<!-- A sibling of the invoice dialog, like the recall's. -->
	<LazyDialog
		load={replaceStepsModal}
		title={m('invoices.modal.replaceSteps.open')}
		onclose={() => (showReplaceStepsDialog = false)}
	>
		{#snippet children(ReplaceApprovalStepsModal)}
			<ReplaceApprovalStepsModal
				invoiceId={invoice.id}
				onclose={() => (showReplaceStepsDialog = false)}
				onreplaced={() => {
					showReplaceStepsDialog = false;
					onclose();
				}}
			/>
		{/snippet}
	</LazyDialog>
{/if}

{#if showVoidErpDialog && invoice.erp_document_id}
	<!-- A sibling of the invoice dialog, like the recall's. Once the void lands
	     the invoice dialog closes and the host refetches (decisions §595). -->
	<VoidErpBillModal
		invoiceId={invoice.id}
		erpDocumentId={invoice.erp_document_id}
		onclose={() => (showVoidErpDialog = false)}
		onvoided={() => {
			showVoidErpDialog = false;
			onclose();
		}}
	/>
{/if}

<style>
	/* The dialog element is Modal's, so its sizing is reached through the class
	   this component hands it. `<Modal fullscreen>` (app.css) takes over the
	   width, height, radius and border when the toggle is on. */
	:global(.modal.invoice-dialog) {
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 8px;
		width: min(1300px, 95vw);
		/* 90vh is `.modal`'s own cap, so the height asked for is the height
		   drawn; and the cap is lifted to the fullscreen value (app.css) on
		   both sides of the toggle, so only `height` changes when it flips and
		   the transition below runs from where the dialog actually is. A cap
		   that switched from 90vh to none in one frame made it jump first. */
		height: min(800px, 90vh);
		max-height: 100vh;
		max-height: 100dvh;
		display: flex;
		flex-direction: column;
		box-shadow: 0 16px 48px rgba(0, 0, 0, 0.3);
		overflow: hidden;
		transition: width 0.2s ease, height 0.2s ease;
	}

	header {
		display: flex;
		justify-content: space-between;
		align-items: center;
		padding: 14px 20px;
		border-bottom: 1px solid var(--border);
		flex-shrink: 0;
	}

	h2 {
		margin: 0;
		font-size: 1.05rem;
		font-weight: 600;
	}

	.header-actions {
		display: flex;
		align-items: center;
		gap: 4px;
	}

	/* --- Split pane --- */

	.split {
		display: flex;
		flex: 1;
		min-height: 0;
	}

	.split.resizing {
		user-select: none;
		cursor: col-resize;
	}

	/* --- PDF pane --- */

	.pdf-pane {
		flex: 1;
		border-right: 1px solid var(--border);
		background: var(--bg);
		display: flex;
		flex-direction: column;
		contain: paint;
	}

	.pdf-pane iframe {
		width: 100%;
		height: 100%;
		flex: 1;
		min-height: 0;
		border: none;
		/* Own compositing layer — prevents the browser from repainting the
		   heavyweight PDF renderer on every scroll frame of the form pane. */
		will-change: transform;
	}

	.pdf-pane .invoice-image {
		width: 100%;
		height: 100%;
		flex: 1;
		min-height: 0;
		object-fit: contain;
		will-change: transform;
	}

	.no-pdf {
		flex: 1;
		min-height: 0;
		display: flex;
		flex-direction: column;
		align-items: center;
		justify-content: center;
		gap: 12px;
		color: var(--text-muted);
		font-size: 0.9rem;
	}

	.file-locked {
		flex-shrink: 0;
		margin: 0;
		padding: 10px 14px;
		font-size: 0.8125rem;
		color: var(--text-muted);
		border-bottom: 1px solid var(--border);
		background: var(--surface);
	}
	.file-actions {
		flex-shrink: 0;
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 10px 14px;
		border-bottom: 1px solid var(--border);
		background: var(--surface);
	}

	/* --- Form pane --- */

	/* The pane itself never scrolls: .form-scroll does, and .form-actions sits
	   below it in normal flow, so the dialog's decisions are always on screen
	   without anything pinned over content (decisions §181). */
	.form-pane {
		flex-shrink: 0;
		overflow: hidden;
		display: flex;
		flex-direction: column;
		min-height: 0;
		contain: paint;
	}

	.resize-handle {
		width: 5px;
		cursor: col-resize;
		background: transparent;
		flex-shrink: 0;
		position: relative;
		z-index: 2;
	}

	.resize-handle:hover,
	.resize-handle:active {
		background: var(--accent);
		opacity: 0.3;
	}

	.invoice-form {
		display: flex;
		flex-direction: column;
		flex: 1;
		min-width: 0;
		min-height: 0;
		/* app.css's `.modal form` gap belongs between the fields, which now
		   live in .form-scroll — not between the scroll region and footer. */
		gap: 0;
	}

	.form-scroll {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
		overflow-x: hidden;
		padding: 20px;
		display: flex;
		flex-direction: column;
		gap: 14px;
	}

	.financials-locked {
		margin: 0 0 14px;
		padding: 10px 14px;
		font-size: 0.8125rem;
		color: var(--text-muted);
		border: 1px solid var(--border);
		border-radius: 6px;
		background: var(--surface);
	}

	/* The read-only switch around the header fields: no chrome of its own. */
	.form-fields {
		border: 0;
		margin: 0;
		padding: 0;
		min-width: 0;
	}

	.read-only-note,
	.extraction-banner {
		margin: 0 0 14px;
		padding: 10px 14px;
		font-size: 0.8125rem;
		border-radius: 6px;
	}

	.read-only-note {
		color: var(--text-muted);
		border: 1px solid var(--border);
		background: var(--surface);
	}

	.extraction-banner {
		color: var(--text);
		border: 1px solid var(--accent);
		background: var(--accent-tint);
	}

	.extraction-banner-progress {
		margin-left: 6px;
		color: var(--text-muted);
	}

	.duplicate-originals {
		display: inline-flex;
		flex-wrap: wrap;
		gap: 4px 10px;
		margin-left: 6px;
	}

	.duplicate-originals a {
		color: var(--accent);
		text-decoration: underline;
	}

	.vendor-link-hint {
		font-size: 0.75rem;
		color: var(--text-muted);
	}

	/* The currency beside the Amount label: part of the label, not shouted. */
	.field-unit {
		font-weight: 500;
		color: var(--text-muted);
	}

	.vendor-link-hint.linked {
		color: var(--success);
	}

	.form-grid {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 14px;
		min-width: 0;
	}

	.full-width {
		grid-column: 1 / -1;
	}

	label {
		display: flex;
		flex-direction: column;
		gap: 4px;
		min-width: 0;
	}

	label span {
		font-size: 0.78rem;
		font-weight: 500;
		color: var(--text-muted);
		text-transform: uppercase;
		letter-spacing: 0.03em;
	}

	/* Only the layout bits here; the visual recipe (border/radius/colour/
	   font/padding, + the select chevron + its 30px gutter) comes from the
	   global `.modal input` / `.modal select` rules in app.css. */
	input,
	.invoice-form :global(input:where(.money-input)),
	select {
		min-width: 0;
		width: 100%;
		box-sizing: border-box;
	}

	input:focus,
	.invoice-form :global(input:where(.money-input):not(.li-input):focus),
	select:focus {
		outline: none;
		border-color: var(--accent);
		box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent) 15%, transparent);
	}

	/* Never shrinks below its content, but is capped at half the pane: on a very
	   short dialog the footer scrolls on its own rather than squeezing the
	   fields to nothing. */
	.form-actions {
		flex-shrink: 0;
		max-height: 50%;
		overflow-y: auto;
		display: flex;
		flex-direction: column;
		gap: 10px;
		padding: 12px 20px 14px;
		border-top: 1px solid var(--border);
		background: var(--surface);
	}

	.form-actions .footer-right {
		justify-content: flex-end;
	}

	.footer-left {
		display: flex;
		align-items: center;
		gap: 8px;
	}

	.footer-right {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 8px;
	}

	/* --- Line items --- */

	.line-items-section {
		margin-top: 14px;
	}

	.line-items-header {
		display: flex;
		align-items: center;
		justify-content: space-between;
		margin-bottom: 8px;
	}

	.line-items-title {
		font-size: 0.72rem;
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
	}

	.line-items-scroll {
		width: 100%;
		overflow-x: auto;
		border: 1px solid var(--border);
		border-radius: 6px;
	}

	/* Wide enough that, under the fixed layout below, Description keeps
	   ~190px after the fixed columns: at 520px it was squeezed to ~60px and
	   its header ran into QTY in the default pane (sandbox journey F17). A
	   narrower pane scrolls the table sideways instead. */
	.line-items-table {
		width: 100%;
		min-width: 680px;
		border-collapse: collapse;
		font-size: 0.8rem;
	}

	.line-items-table th {
		background: var(--bg);
		padding: 8px 8px;
		font-size: 0.7rem;
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.03em;
		color: var(--text-muted);
		border-bottom: 1px solid var(--border);
		text-align: left;
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.line-items-table td {
		padding: 3px 4px;
		border-bottom: 1px solid var(--border);
		color: var(--text);
	}

	.line-items-table tr:last-child td {
		border-bottom: none;
	}

	.line-items-table .right {
		text-align: right;
	}

	.li-num {
		text-align: center;
		color: var(--text-muted);
		font-size: 0.75rem;
		width: 28px;
	}

	.li-input,
	.line-items-table :global(input:where(.money-input).li-input) {
		width: 100%;
		min-width: 0;
		box-sizing: border-box;
		padding: 5px 7px;
		border: 1px solid transparent;
		border-radius: 4px;
		background: transparent;
		font-size: 0.8rem;
		color: var(--text);
		font-family: inherit;
	}

	/* Kill the native number-input spinners — they steal ~20px per cell, which
	   in a narrow modal pane meant amounts like "$7,000.00" got clipped to "70".
	   Keep semantic type=number for keyboard + inputmode behaviour. */
	.li-input[type='number']::-webkit-inner-spin-button,
	.line-items-table :global(input:where(.money-input).li-input[type='number']::-webkit-inner-spin-button),
	.li-input[type='number']::-webkit-outer-spin-button,
	.line-items-table :global(input:where(.money-input).li-input[type='number']::-webkit-outer-spin-button) {
		-webkit-appearance: none;
		margin: 0;
	}
	.li-input[type='number'],
	.line-items-table :global(input:where(.money-input).li-input[type='number']) {
		-moz-appearance: textfield;
		appearance: textfield;
	}

	.li-input:focus,
	.line-items-table :global(input:where(.money-input).li-input:focus) {
		outline: none;
		border-color: var(--accent);
		background: var(--bg);
		box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent) 10%, transparent);
	}

	.li-input:hover:not(:focus),
	.line-items-table :global(input:where(.money-input).li-input:hover:not(:focus)) {
		border-color: var(--border);
		background: var(--bg);
	}

	.li-input.right,
	.line-items-table :global(input:where(.money-input).li-input.right) {
		text-align: right;
		font-family: 'SF Mono', 'Cascadia Code', 'Fira Code', monospace;
	}

	.li-gl {
		min-width: 70px;
	}

	/* Fixed layout so column widths are honoured even when the modal pane
	   is narrow. Numbers get whatever they actually need to display
	   "$10,000.00" without truncation; description flexes. */
	.line-items-table {
		table-layout: fixed;
	}

	/* # */
	.line-items-table th:nth-child(1),
	.line-items-table td:nth-child(1) {
		width: 32px;
	}

	/* Description — flexes, inputs ellipsis if too long */
	.line-items-table th:nth-child(2),
	.line-items-table td:nth-child(2) {
		width: auto;
	}

	/* Qty */
	.line-items-table th:nth-child(3),
	.line-items-table td:nth-child(3) {
		width: 64px;
	}

	/* Unit Price */
	.line-items-table th:nth-child(4),
	.line-items-table td:nth-child(4) {
		width: 90px;
	}

	/* Tax */
	.line-items-table th:nth-child(5),
	.line-items-table td:nth-child(5) {
		width: 70px;
	}

	/* Total */
	.line-items-table th:nth-child(6),
	.line-items-table td:nth-child(6) {
		width: 90px;
	}

	/* GL: room for a code and the start of its name */
	.line-items-table th:nth-child(7),
	.line-items-table td:nth-child(7) {
		width: 120px;
	}

	/* × delete button */
	.line-items-table th:nth-child(8),
	.line-items-table td:nth-child(8) {
		width: 28px;
	}

	.li-delete {
		background: none;
		border: none;
		color: var(--text-muted);
		cursor: pointer;
		font-size: 1rem;
		padding: 0 4px;
		line-height: 1;
	}

	.li-delete:hover {
		color: var(--danger);
	}

	.line-items-empty {
		font-size: 0.8rem;
		color: var(--text-muted);
		text-align: center;
		padding: 12px;
		margin: 0;
	}

	/* --- Contract link --- */
	.contract-section {
		display: flex;
		align-items: center;
		gap: 8px;
		margin-top: 16px;
		flex-wrap: wrap;
	}
	.contract-label {
		font-size: 0.8rem;
		font-weight: 600;
		color: var(--text);
	}
	.contract-linked {
		font-size: 0.85rem;
		color: var(--accent);
		font-weight: 600;
	}
	.contract-empty {
		font-size: 0.78rem;
		color: var(--text-muted);
	}
	.contract-select {
		/* base look (border/colour/font/chevron) from the global select recipe */
		padding: 6px 30px 6px 8px;
		border-radius: 5px;
		font-size: 0.85rem;
		max-width: 280px;
	}
	.line-items-actions {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 8px 12px;
		justify-content: flex-start;
		margin-top: 8px;
	}

	.line-items-save-hint {
		font-size: 0.75rem;
		color: var(--text-muted);
	}

	/* Line-total reconciliation failure. Styled like the `error`-severity
	   warning item, but persistent + structured: it names both figures and
	   states the money consequence (no payment run) in text — the red tone is
	   reinforcement, never the sole signal (WCAG 1.4.1). */
	.line-total-mismatch {
		margin-top: 10px;
		padding: 10px 12px;
		border: 1px solid color-mix(in srgb, var(--danger) 45%, transparent);
		border-left-width: 3px;
		border-radius: 6px;
		background: color-mix(in srgb, var(--danger) 7%, transparent);
		display: flex;
		flex-direction: column;
		gap: 8px;
	}

	.ltm-head {
		display: flex;
		align-items: center;
		gap: 6px;
		color: var(--danger);
	}

	.ltm-title {
		font-size: 0.78rem;
		font-weight: 600;
	}

	.ltm-figures {
		display: flex;
		flex-wrap: wrap;
		gap: 8px 28px;
		margin: 0;
	}

	.ltm-figures div {
		display: flex;
		flex-direction: column;
		gap: 2px;
	}

	.ltm-figures dt {
		font-size: 0.7rem;
		color: var(--text-muted);
		text-transform: uppercase;
		letter-spacing: 0.03em;
	}

	.ltm-figures dd {
		margin: 0;
		font-size: 0.9rem;
		font-weight: 600;
	}

	.ltm-blocking {
		margin: 0;
		font-size: 0.78rem;
		font-weight: 600;
	}

	.ltm-hint {
		margin: 0;
		font-size: 0.76rem;
		color: var(--text-muted);
		line-height: 1.45;
	}

	.confidence-dot {
		display: inline-block;
		width: 7px;
		height: 7px;
		border-radius: 50%;
		margin-left: 4px;
		vertical-align: middle;
		cursor: help;
		position: relative;
		/* Expand hover area */
		padding: 4px;
		margin: -4px;
		margin-left: 0;
		background-clip: content-box;
	}

	.confidence-dot::after {
		content: attr(data-tip);
		position: absolute;
		bottom: calc(100% + 6px);
		left: 50%;
		transform: translateX(-50%);
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 4px;
		padding: 4px 8px;
		font-size: 0.72rem;
		font-weight: 500;
		color: var(--text);
		white-space: nowrap;
		box-shadow: 0 4px 12px rgba(0, 0, 0, 0.2);
		pointer-events: none;
		/* display:none instead of opacity:0 — avoids laying out ~15
		   absolute-positioned pseudo-elements during scroll, which
		   causes layout thrashing in the form pane. */
		display: none;
		z-index: 10;
	}

	.confidence-dot:hover::after {
		display: block;
	}

	.approver-select {
		/* base look (border/radius/colour/font/chevron) from the global recipe */
		padding: 8px 30px 8px 10px;
		font-size: 0.78rem;
		max-width: 140px;
	}

	.approver-select:focus {
		outline: none;
		border-color: var(--accent);
	}

	/* Shown in place of the picker when there is no reviewer to offer —
	   explains what Submit will do rather than leaving a bare disabled button. */
	.approver-note,
	/* The refused footer actions' reasons: one full-width line above the
	   buttons, right-aligned over them. */
	.footer-refusals {
		flex-basis: 100%;
		display: flex;
		flex-direction: column;
		align-items: flex-end;
	}

	/* E-invoice section + its format dropdown */
	.einvoice-section {
		margin-top: 14px;
		padding: 12px;
		background: var(--bg);
		border: 1px solid var(--border);
		border-radius: 6px;
	}

	.einvoice-hint {
		margin: 4px 0 10px;
		font-size: 0.76rem;
		line-height: 1.4;
		color: var(--text-muted);
	}

	.einvoice-error {
		margin-top: 10px;
		padding: 10px 12px;
		border: 1px solid var(--danger);
		border-left-width: 3px;
		border-radius: 5px;
		background: color-mix(in srgb, var(--danger) 8%, transparent);
	}

	.einvoice-error-title {
		margin: 0;
		font-size: 0.78rem;
		font-weight: 600;
		color: var(--text);
	}

	/* The per-field reason rows (and their hint) live in
	   `EInvoiceIssueList.svelte` — styles travel with the markup, since Svelte
	   scoping would not reach a child component from here. */
	.einvoice-error-detail {
		margin: 8px 0 0;
		font-size: 0.76rem;
		line-height: 1.4;
		color: var(--text-muted);
	}

	.peppol-block {
		margin-top: 14px;
		padding-top: 12px;
		border-top: 1px solid var(--border);
	}

	.peppol-title {
		font-size: 0.8rem;
		font-weight: 600;
		color: var(--text);
		margin-bottom: 4px;
	}

	.peppol-field {
		display: flex;
		flex-direction: column;
		gap: 3px;
		margin-bottom: 8px;
		font-size: 0.76rem;
		color: var(--text-muted);
	}

	.peppol-field input {
		padding: 6px 8px;
		border: 1px solid var(--border);
		border-radius: 4px;
		background: var(--surface);
		color: var(--text);
		font-size: 0.85rem;
		font-family: inherit;
	}

	.peppol-result {
		margin: 0;
		font-size: 0.8rem;
		color: var(--text);
	}

	.peppol-state {
		margin: 0 0 8px;
		font-size: 0.76rem;
		line-height: 1.4;
		color: var(--text-muted);
	}

	.peppol-msgid {
		display: block;
		margin-top: 3px;
		font-size: 0.72rem;
		color: var(--text-muted);
	}

	.warnings-list {
		display: flex;
		flex-direction: column;
		gap: 6px;
		margin-top: 10px;
	}

	.warning-item {
		display: flex;
		align-items: center;
		gap: 8px;
		font-size: 0.8rem;
		padding: 6px 10px;
		border-radius: 5px;
	}

	.warning-item.error {
		background: color-mix(in srgb, var(--danger) 10%, transparent);
		color: var(--danger);
	}

	.warning-item.warning {
		background: color-mix(in srgb, var(--warning) 10%, transparent);
		color: var(--warning);
	}

	.warning-item.info {
		background: color-mix(in srgb, var(--accent) 10%, transparent);
		color: var(--accent);
	}

	.coding-suggestions {
		margin-top: 14px;
		padding: 12px;
		border: 1px solid var(--border);
		border-radius: 6px;
		background: var(--surface);
	}
	.coding-suggestions-head {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 8px;
	}
	.coding-suggestions-title {
		font-size: 0.72rem;
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
	}
	.coding-suggestions-hint {
		margin: 6px 0 10px;
		font-size: 0.78rem;
		line-height: 1.4;
		color: var(--text-muted);
	}
	.coding-suggestion {
		display: grid;
		grid-template-columns: 1fr auto;
		grid-template-areas: 'main action' 'why action';
		gap: 2px 10px;
		align-items: center;
		padding: 8px 0;
		border-top: 1px solid var(--border);
	}
	.coding-suggestion-main {
		grid-area: main;
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 8px;
	}
	.coding-suggestion-field {
		font-size: 0.78rem;
		color: var(--text-muted);
	}
	.coding-suggestion-value {
		font-size: 0.88rem;
		font-weight: 600;
	}
	.coding-suggestion-why {
		grid-area: why;
		margin: 0;
		font-size: 0.76rem;
		line-height: 1.4;
		color: var(--text-muted);
	}
	.coding-suggestion-runner {
		margin-left: 6px;
	}
	.coding-suggestion-apply {
		grid-area: action;
		align-self: center;
		padding: 4px 12px;
		border-radius: 4px;
		border: 1px solid var(--accent);
		background: var(--surface);
		color: var(--accent);
		font-family: inherit;
		font-size: 0.8rem;
		cursor: pointer;
	}
	.coding-suggestion-apply:hover {
		background: color-mix(in srgb, var(--accent) 8%, transparent);
	}
	.coding-suggestion-applied {
		margin: 10px 0 0;
		font-size: 0.76rem;
		line-height: 1.4;
		color: var(--text-muted);
	}

	.ic-section {
		margin-top: 14px;
		padding: 12px;
		border: 1px solid var(--border);
		border-radius: 6px;
		background: var(--surface);
	}
	.ic-title {
		font-size: 0.72rem;
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
	}
	.ic-hint,
	.ic-routed,
	.ic-mirror {
		margin: 8px 0 0;
		font-size: 0.8rem;
		line-height: 1.4;
	}
	.ic-hint,
	.ic-mirror {
		color: var(--text-muted);
	}
	.ic-routed {
		font-weight: 500;
	}
	.ic-mirror-id {
		font-family: var(--font-mono);
		font-size: 0.74rem;
	}
	.ic-picker {
		display: flex;
		flex-direction: column;
		gap: 4px;
		margin-top: 10px;
	}
	.ic-picker > span {
		font-size: 0.74rem;
		color: var(--text-muted);
	}
	.ic-actions {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 8px;
		margin-top: 10px;
	}
	.ic-cancel {
		border: none;
		background: none;
		padding: 4px 6px;
		color: var(--text-muted);
		font-family: inherit;
		font-size: 0.8rem;
		cursor: pointer;
		text-decoration: underline;
	}
	.ic-error {
		margin: 8px 0 0;
		font-size: 0.8rem;
		line-height: 1.4;
		color: var(--danger);
	}

	.po-match {
		margin-top: 12px;
		padding: 12px 14px;
		border-radius: 6px;
		border: 1px solid var(--border);
		background: var(--bg);
		font-size: 0.85rem;
	}

	.po-match.matched {
		border-color: color-mix(in srgb, var(--success) 40%, transparent);
		background: color-mix(in srgb, var(--success) 6%, transparent);
	}

	.po-match.mismatch,
	.po-match.no_po {
		border-color: color-mix(in srgb, var(--danger) 40%, transparent);
		background: color-mix(in srgb, var(--danger) 6%, transparent);
	}

	.po-match.partial {
		border-color: color-mix(in srgb, var(--warning) 40%, transparent);
		background: color-mix(in srgb, var(--warning) 6%, transparent);
	}

	.po-match-header {
		display: flex;
		align-items: center;
		gap: 10px;
		margin-bottom: 8px;
	}

	.po-match-title {
		font-size: 0.78rem;
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
	}

	/* Section titles with their ⓘ HelpTip beside them use the global
	   `.help-row`; these carry only each row's local spacing. A title's own
	   bottom margin moves to the row (and is zeroed on the title, since a
	   scoped margin outranks the global reset) so the tip stays centred on
	   the text. */
	.po-match-title-row {
		margin-right: auto;
	}
	.erp-title-row {
		margin-bottom: 8px;
	}
	.review-title-row {
		margin-bottom: 10px;
	}
	.peppol-title-row {
		margin-bottom: 4px;
	}
	.help-row > .erp-title,
	.help-row > .review-title,
	.help-row > .peppol-title {
		margin-bottom: 0;
	}

	.po-match-status {
		font-size: 0.75rem;
		font-weight: 600;
		padding: 2px 10px;
		border-radius: 10px;
	}

	.po-match-status.matched {
		background: color-mix(in srgb, var(--success) 15%, transparent);
		color: var(--success);
	}

	.po-match-status.mismatch,
	.po-match-status.no_po {
		background: color-mix(in srgb, var(--danger) 15%, transparent);
		color: var(--danger);
	}

	.po-match-status.partial {
		background: color-mix(in srgb, var(--warning) 15%, transparent);
		color: var(--warning);
	}

	.po-match-type {
		font-size: 0.72rem;
		font-weight: 500;
		padding: 1px 8px;
		border-radius: 8px;
		background: var(--surface);
		color: var(--text-muted);
		border: 1px solid var(--border);
	}

	.po-match-grid {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
		gap: 10px;
		margin-bottom: 6px;
	}

	.po-match-grid > div {
		display: flex;
		flex-direction: column;
		gap: 2px;
	}

	.po-match-label {
		font-size: 0.72rem;
		color: var(--text-muted);
		text-transform: uppercase;
		letter-spacing: 0.03em;
	}

	.po-match-value {
		font-size: 0.88rem;
		font-weight: 500;
	}

	.po-match-value.mono {
		font-family: 'SF Mono', 'Cascadia Code', 'Fira Code', monospace;
		font-size: 0.78rem;
	}

	.po-match-value.variance-pos {
		color: var(--danger);
	}

	.po-match-value.variance-neg {
		color: var(--warning);
	}

	.po-match-note {
		margin: 6px 0 0;
		font-size: 0.8rem;
		color: var(--text-muted);
	}

	.po-match-issues {
		margin: 6px 0 0;
		padding-left: 18px;
		font-size: 0.8rem;
		color: var(--text-muted);
	}

	.po-match-issues li {
		margin-bottom: 2px;
	}

	.po-match-inspection {
		display: flex;
		align-items: center;
		gap: 8px;
		margin-top: 8px;
		padding-top: 8px;
		border-top: 1px solid var(--border);
	}

	.required {
		color: var(--danger);
		font-style: normal;
	}

	.field-error input,
	.field-error :global(input:where(.money-input)),
	.field-error select {
		border-color: var(--danger);
	}

	.field-error span {
		color: var(--danger);
	}

	.validation-hint {
		font-size: 0.8rem;
		color: var(--warning);
		margin-top: 8px;
	}

	/* --- Approval/assignment meta --- */

	.meta-section {
		display: flex;
		flex-direction: column;
		gap: 6px;
		margin-top: 12px;
		padding: 10px 12px;
		background: var(--bg);
		border-radius: 6px;
		border: 1px solid var(--border);
	}

	.meta-item {
		display: flex;
		align-items: center;
		gap: 6px;
		font-size: 0.8rem;
	}

	.meta-label {
		color: var(--text-muted);
		min-width: 80px;
	}

	.meta-value {
		font-weight: 500;
		color: var(--text);
	}

	.meta-value.approved {
		color: var(--success);
	}

	.meta-value.rejected {
		color: var(--danger);
	}

	.meta-date {
		color: var(--text-muted);
		font-size: 0.75rem;
	}

	/* --- Activity log --- */

	.activity-section {
		margin-top: 14px;
	}

	.activity-title {
		font-size: 0.72rem;
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
		margin-bottom: 8px;
	}

	.activity-empty {
		margin: 0;
		font-size: 0.78rem;
		color: var(--text-muted);
	}

	.activity-list {
		display: flex;
		flex-direction: column;
		gap: 0;
		border-left: 2px solid var(--border);
		margin-left: 4px;
		padding-left: 12px;
	}

	.activity-item {
		display: flex;
		align-items: flex-start;
		gap: 6px;
		padding: 5px 0;
		position: relative;
		font-size: 0.78rem;
	}

	.activity-dot {
		position: absolute;
		left: -17px;
		top: 10px;
		width: 6px;
		height: 6px;
		border-radius: 50%;
		background: var(--text-muted);
	}

	.activity-content {
		flex: 1;
		min-width: 0;
	}

	.activity-action {
		color: var(--text);
		font-weight: 500;
	}

	.activity-actor {
		color: var(--text-muted);
	}

	.activity-detail {
		color: var(--text-muted);
		display: block;
	}

	.activity-detail.error {
		color: var(--danger);
		font-style: italic;
	}

	.activity-changes {
		list-style: none;
		margin: 4px 0 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 2px;
		font-size: 0.85em;
	}

	.activity-changes li {
		display: flex;
		align-items: baseline;
		gap: 6px;
		flex-wrap: wrap;
	}

	.change-field {
		color: var(--text-muted);
		font-weight: 600;
	}

	.change-old {
		color: var(--text-muted);
		text-decoration: line-through;
	}

	.change-arrow {
		color: var(--text-muted);
	}

	.change-new {
		color: var(--text);
		font-weight: 500;
	}

	.activity-time {
		color: var(--text-muted);
		font-size: 0.72rem;
		white-space: nowrap;
		flex-shrink: 0;
	}

	/* --- ERP status section --- */

	.erp-section {
		margin-top: 14px;
		padding: 12px;
		background: var(--bg);
		border: 1px solid var(--border);
		border-radius: 6px;
	}

	.erp-title {
		font-size: 0.72rem;
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
		margin-bottom: 8px;
	}

	.erp-details {
		display: flex;
		flex-direction: column;
		gap: 6px;
	}

	.erp-row {
		display: flex;
		align-items: center;
		gap: 8px;
		font-size: 0.8rem;
	}

	.erp-label {
		color: var(--text-muted);
		min-width: 80px;
	}

	.erp-value {
		font-family: 'SF Mono', 'Cascadia Code', 'Fira Code', monospace;
		font-size: 0.78rem;
		color: var(--text);
	}

	.erp-link {
		color: var(--accent);
		text-decoration: underline;
		text-underline-offset: 2px;
		overflow-wrap: anywhere;
	}

	.erp-link code {
		font: inherit;
	}

	.erp-error .erp-value {
		color: var(--danger);
		font-family: inherit;
	}

	/* --- Review section --- */

	.review-section {
		margin-top: 14px;
		padding: 12px;
		background: var(--bg);
		border: 1px solid var(--border);
		border-radius: 6px;
	}

	/* In the action footer the review card is the first row, not a section
	   after the content, so it drops the spacing that separated it. */
	.form-actions .review-section {
		margin-top: 0;
		padding: 10px 12px;
	}

	.form-actions .review-title {
		margin-bottom: 8px;
	}

	.chat-section {
		margin-top: 14px;
		padding: 12px;
		background: var(--bg);
		border: 1px solid var(--border);
		border-radius: 6px;
	}

	.review-title {
		font-size: 0.72rem;
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
		margin-bottom: 10px;
	}

	.review-actions {
		display: flex;
		/* Approve + Reject do not fit side by side in a 320px dialog; wrap
		   rather than overflow the card. */
		flex-wrap: wrap;
		gap: 8px;
	}

	/* Placement only: the shared buttons paint themselves. Approve and Reject
	   split the review row; Retry sits under the ERP error it answers. */
	.review-choice {
		flex: 1;
	}

	.retry-erp {
		margin-top: 10px;
	}

	.reject-form {
		display: flex;
		flex-direction: column;
		gap: 8px;
	}

	.reject-input {
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 4px;
		padding: 8px 10px;
		font-size: 0.85rem;
		color: var(--text);
		font-family: inherit;
		resize: vertical;
		width: 100%;
		box-sizing: border-box;
	}

	.reject-input:focus {
		outline: none;
		border-color: var(--danger);
		box-shadow: 0 0 0 2px color-mix(in srgb, var(--danger) 15%, transparent);
	}

	.reject-actions {
		display: flex;
		gap: 8px;
		justify-content: flex-end;
	}

	.review-assign {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem;
		align-items: center;
		margin-top: 0.5rem;
	}
	.review-assigned-hint {
		font-size: 0.78rem;
		color: var(--text-muted);
		margin: 0;
	}

	.review-assigned-note {
		margin-bottom: 0.5rem;
	}

	.review-refusal {
		font-size: 0.78rem;
		color: var(--text-muted);
		margin: 0.5rem 0 0;
	}

	/* The refusal leads the card, above the buttons it explains. */
	.review-refusal-lead {
		margin: 0 0 0.5rem;
		color: var(--text);
	}

	/* A decision the reader may not take: a locked, neutral control rather
	   than the primary fill at half opacity, which still read as clickable.
	   Disabled controls are exempt from 1.4.3; the muted text is chosen to
	   stay legible anyway, and the padlock plus the reason above say why. */
	.review-choice.review-choice-locked:disabled {
		opacity: 1;
		background: var(--surface);
		border: 1px dashed var(--border-strong);
		color: var(--text-muted);
		box-shadow: none;
	}

	.save-error {
		background: color-mix(in srgb, var(--danger) 10%, transparent);
		border: 1px solid color-mix(in srgb, var(--danger) 30%, transparent);
		color: var(--danger);
		padding: 8px 12px;
		border-radius: 4px;
		font-size: 0.78rem;
		margin-top: 8px;
	}

	/* --- Responsive: stack on narrow screens --- */

	@media (max-width: 768px) {
		.split {
			flex-direction: column;
		}

		.pdf-pane {
			border-right: none;
			border-bottom: 1px solid var(--border);
			/* The action footer now takes its own share of the stacked column,
			   so the document preview gives up some height to the fields. */
			height: 30%;
			flex: none;
		}

		.form-actions {
			padding: 10px 12px 12px;
		}

		/* Stacked, the pane must take the REMAINING height rather than its
		   content height (flex-shrink: 0 above), or it runs past the dialog's
		   clipped bottom edge and neither the fields' scroll nor the action
		   footer is reachable. */
		.form-pane {
			width: 100% !important;
			flex: 1 1 0;
		}

		.resize-handle {
			display: none;
		}
	}

	.open-full {
		display: none;
	}

	/* A phone (sandbox finding F10: at 390px the preview was a ~110px strip,
	   the review card took half the screen and hid Save / Cancel in its own
	   scroll). Still three regions, the decisions still on screen when the
	   dialog opens and nothing pinned over content (decisions §181), but
	   rebalanced for reading a bill on a phone:
	   - the dialog takes the screen's height, less the backdrop's gutter;
	   - the preview gets 40% of it, and a link opens the bill full size in
	     the browser's own viewer;
	   - the action footer may take up to 65% (from 50%) so the review card's
	     reason and Save / Cancel fit without a scroll of their own; the
	     fields keep at least the remaining 35% of the pane;
	   - the header is tighter, since a long invoice number wraps it. */
	@media (max-width: 640px) {
		:global(.modal.invoice-dialog:not(.modal-fullscreen)) {
			height: calc(100vh - 2 * var(--backdrop-pad, 20px));
			height: calc(100dvh - 2 * var(--backdrop-pad, 20px));
		}

		.pdf-pane {
			height: 40%;
		}

		.open-full {
			display: block;
			flex-shrink: 0;
			padding: 8px 14px;
			font-size: 0.85rem;
			border-bottom: 1px solid var(--border);
			background: var(--surface);
		}

		.form-actions {
			max-height: 65%;
			gap: 8px;
		}

		.form-actions .review-title {
			margin-bottom: 4px;
		}

		/* A long invoice number wraps the title onto several lines; a tighter
		   header gives that height back to the bill and the decisions. */
		header {
			padding: 10px 14px;
		}

		h2 {
			font-size: 0.95rem;
		}
	}

	/* ------------------------- audit summary ---------------------------- */
	.audit-summary {
		margin: 0 0 16px;
		padding: 12px 14px;
		border: 1px solid var(--border);
		border-left: 3px solid var(--accent);
		border-radius: 8px;
		background: var(--surface);
	}
	.audit-summary-head {
		display: flex;
		align-items: center;
		justify-content: space-between;
		margin-bottom: 6px;
	}
	.audit-summary-label {
		font-size: 11px;
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
	}
	.audit-summary-regen {
		font-size: 11px;
		padding: 2px 8px;
		border: 1px solid var(--border);
		border-radius: 6px;
		background: transparent;
		color: var(--text-muted);
		cursor: pointer;
	}
	.audit-summary-regen:hover:not(:disabled) {
		border-color: var(--accent);
		color: var(--accent);
	}
	.audit-summary-regen:disabled {
		opacity: 0.6;
		cursor: default;
	}
	.audit-summary-text {
		margin: 0;
		font-size: 13px;
		line-height: 1.5;
		color: var(--text);
	}
	.audit-summary-status {
		margin: 6px 0 0;
		font-size: 12px;
		font-weight: 600;
		color: var(--text);
	}
	.audit-summary-context {
		margin: 6px 0 0;
		font-size: 11px;
		font-style: italic;
		color: var(--text-muted);
	}
	.audit-summary-skeleton {
		height: 12px;
		border-radius: 4px;
		background: linear-gradient(90deg, var(--border) 25%, var(--surface) 50%, var(--border) 75%);
		background-size: 200% 100%;
		animation: audit-summary-shimmer 1.2s ease-in-out infinite;
		margin-bottom: 8px;
	}
	.audit-summary-skeleton.short {
		width: 60%;
		margin-bottom: 0;
	}
	@keyframes audit-summary-shimmer {
		0% { background-position: 200% 0; }
		100% { background-position: -200% 0; }
	}
	@media (prefers-reduced-motion: reduce) {
		.audit-summary-skeleton {
			animation: none;
		}
	}

	/* -------------------------- priors panel ---------------------------- */
	.priors-section {
		margin: 16px 0;
		border: 1px solid var(--border);
		border-radius: 8px;
		background: var(--surface);
	}
	.priors-toggle {
		width: 100%;
		background: transparent;
		border: none;
		padding: 12px 14px;
		display: flex;
		align-items: center;
		gap: 10px;
		cursor: pointer;
		color: var(--text);
		font-family: inherit;
		text-align: left;
	}
	.priors-title {
		font-weight: 600;
		font-size: 0.88rem;
	}
	.priors-chips {
		display: inline-flex;
		gap: 6px;
		flex: 1;
	}
	.priors-caret {
		color: var(--text-muted);
		font-size: 0.85rem;
	}
	.priors-body {
		padding: 0 14px 14px;
		display: flex;
		flex-direction: column;
		gap: 18px;
	}
	.priors-group-title {
		font-size: 0.76rem;
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
		margin-bottom: 8px;
	}
	.priors-tags {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
	}
	.priors-tag {
		background: var(--bg);
		border: 1px solid var(--border);
		border-radius: 4px;
		padding: 4px 10px;
		font-size: 0.8rem;
		font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
	}
	.priors-help {
		margin-top: 8px;
		color: var(--text-muted);
		font-size: 0.78rem;
		line-height: 1.5;
	}
	.priors-table {
		width: 100%;
		border-collapse: collapse;
		font-size: 0.78rem;
	}
	.priors-table th,
	.priors-table td {
		text-align: left;
		padding: 6px 10px;
		border-bottom: 1px solid var(--border);
	}
	.priors-table th {
		color: var(--text-muted);
		font-weight: 500;
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.04em;
	}
	.priors-table tr:last-child td {
		border-bottom: none;
	}
</style>
