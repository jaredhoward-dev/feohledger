"""What deleting one ERP company's data does to a tenant's records
(decisions §1040). ``services/erp_data_deletion`` decides when.

* A record the company's sync made, that no person changed and nothing refers
  to, is deleted.
* A record something refers to stays, so no foreign key, amount, approval or
  audit row moves. Each value the company supplied goes: back to what a person
  or the bill had there, else to a neutral label. A GL code renamed this way is
  renamed everywhere the code is written, so the coding still agrees.
* A value a person typed, another company's value, and another ERP's are left.
* A record whose origin was never recorded is left and counted, unless an
  administrator asked for those to go as well.
* A record an unfinished push or payment still needs is **held**: untouched,
  counted, and retried on the next run.

Nothing here commits. Counts only; no value is ever logged.
"""

from __future__ import annotations

import json
import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy import Text, and_, cast, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.models.adaptive_suggestion import WorkflowSuggestion
from app.models.base import Base
from app.models.contract import Contract, ContractLineItem
from app.models.exception import Exception as InvoiceException
from app.models.gl_account import GLAccount, GLAccountErpLink
from app.models.invoice import Invoice, InvoiceExtractionResult, InvoiceLineItem
from app.models.invoice_embedding import InvoiceEmbedding
from app.models.invoice_status import InvoiceStatus
from app.models.notification import Notification
from app.models.payment import LIVE_PAYMENT_TERMINAL_STATUSES, Payment
from app.models.procurement import Budget, GRLineItem, POLineItem, PurchaseOrder
from app.models.recurring_invoice import RecurringInvoiceTemplate
from app.models.tax_filing import Tax1099FiledForm
from app.models.vendor import Vendor, VendorErpLink
from app.models.vendor_change_request import VendorChangeRequest
from app.models.vendor_priors import VendorExtractionPrior
from app.models.vendor_statement_recon import VendorStatementReconciliation
from app.models.virtual_card import VirtualCard
from app.models.workflow import WorkflowDefinition, WorkflowInstance
from app.services.audit_dispatch import AuditEvent, dispatch_audit_batch
from app.services.erp import (
    ATTEMPT_REALMS_KEY,
    ERP_RECORD_DELETED_KEY,
    ORPHAN_DOCUMENT_ID_KEY,
    ORPHAN_DOCUMENT_NUMBER_KEY,
    possibly_posted,
)
from app.services.erp_field_origin import (
    DELETION_KEY,
    GL_ACCOUNT_FIELDS,
    LINES_KEY,
    PO_FIELDS,
    UNKNOWN_KEY,
    VENDOR_FIELDS,
    Removal,
    plan_removal,
)
from app.services.erp_link_realm import LEGACY_REALM_KEY, names_company
from app.services.invoice_warnings import ERP_REPORT_PO_REMATCH_CLEARS
from app.services.merged_vendor_screen import hold_canonical_if_undecided
from app.services.sanctions_adjudication import uncover_for_material_edit
from app.services.vendor_tax_id import rekey_tax_id

#: A payment that no longer needs its records as they are.
_SETTLED_PAYMENTS = (*LIVE_PAYMENT_TERMINAL_STATUSES, "completed")
_SETTLED_CARDS = ("cancelled", "charged", "completed")

#: Why a vendor left with no name cannot be paid until a person names it.
NAME_DELETED_REASON = "Its name was deleted with the disconnected accounting system's data."

#: A vendor column only a person (or the supplier) fills: a vendor holding one
#: is not wholly the company's.
_PERSON_VENDOR_COLUMNS = (
    "bank_details",
    "website",
    "tax_classification",
    "w9_received_date",
    "w9_file_key",
    "beneficial_owner_data",
    "verified_by",
    "kyc_verified_at",
    "onboarded_by_user_id",
    "merged_into_vendor_id",
    "accepts_virtual_cards",
    "is_1099_eligible",
    "payments_blocked",
)
#: ``invoices.meta`` without the cached summary text (``services/audit_summary``),
#: which may name the vendor and is written again on demand.
_NO_SUMMARY = Invoice.meta.op("-")("audit_summary")
#: FeohLedger's own facts in the report on a void it attempted.
_OWN_REPORT_KEYS = frozenset(
    {
        "kind",
        "erp_type",
        "attempt_id",
        "actor_id",
        "invoice_status",
        "exception_id",
        "void_result",
    }
)
#: Tables pointing at a vendor that are its own, or derived from it: they do
#: not keep it. A sanctions check does: it is the evidence a payee was screened.
_VENDOR_OWN_TABLES = {"vendor_erp_links", "vendor_extraction_priors"}
_GL_OWN_TABLES = {"gl_account_erp_links"}
_PO_OWN_TABLES = {"po_line_items"}


@dataclass
class PurgeResult:
    counts: Counter = field(default_factory=Counter)
    held: int = 0
    unknown: int = 0


@dataclass
class _Held:
    """What an unfinished push or payment still needs as it is."""

    invoices: set[uuid.UUID]
    vendors: set[uuid.UUID]
    codes: set[str]
    po_numbers: set[str]


def _mentions(column: Any, text: str):
    """Does a JSONB column contain the JSON string ``text``?"""
    return func.strpos(cast(column, Text), json.dumps(text, ensure_ascii=False)) > 0


async def companies_with_data(
    db: AsyncSession, organization_id: uuid.UUID, org_settings: dict | None
) -> set[str]:
    """Every named ERP company whose records this tenant still holds."""
    found: set[str | None] = set()
    for column, org in (
        (Vendor.erp_link_realm, Vendor.organization_id),
        (VendorErpLink.realm, VendorErpLink.organization_id),
        (GLAccount.erp_link_realm, GLAccount.organization_id),
        (GLAccountErpLink.realm, GLAccountErpLink.organization_id),
    ):
        found.update(await db.scalars(select(column).where(org == organization_id).distinct()))
    bill_realm = WorkflowInstance.state_data["erp_realm"].astext
    found.update(
        await db.scalars(
            select(bill_realm)
            .join(Invoice, Invoice.id == WorkflowInstance.invoice_id)
            .where(Invoice.organization_id == organization_id)
            .distinct()
        )
    )
    for model in (Vendor, GLAccount, PurchaseOrder):
        origins = await db.scalars(
            select(model.erp_origin).where(
                model.organization_id == organization_id, model.erp_origin.is_not(None)
            )
        )
        for origin in origins:
            found.update(origin.get("created") or [])
            found.update(origin.get(LINES_KEY) or [])
            for entry in (origin.get("fields") or {}).values():
                found.update(entry["realms"])
    legacy = ((org_settings or {}).get("erp") or {}).get(LEGACY_REALM_KEY)
    if legacy and await db.scalar(
        select(Vendor.id)
        .where(
            Vendor.organization_id == organization_id,
            Vendor.erp_vendor_id.is_not(None),
            Vendor.erp_link_realm.is_(None),
        )
        .limit(1)
    ):
        found.add(legacy)
    return {realm for realm in found if names_company(realm) and not realm.startswith("mock:")}


async def _held(db: AsyncSession, organization_id: uuid.UUID) -> _Held:
    paying = select(Payment.invoice_id).where(Payment.status.not_in(_SETTLED_PAYMENTS))
    carded = select(VirtualCard.invoice_id).where(
        VirtualCard.status.not_in(_SETTLED_CARDS), VirtualCard.invoice_id.is_not(None)
    )
    rows = (
        await db.execute(
            select(Invoice.id, Invoice.vendor_id, Invoice.gl_account, Invoice.po_number).where(
                Invoice.organization_id == organization_id,
                or_(
                    Invoice.status == InvoiceStatus.sending_to_erp,
                    Invoice.erp_void_pending.is_not(None),
                    Invoice.id.in_(paying),
                    Invoice.id.in_(carded),
                ),
            )
        )
    ).all()
    ids = {r.id for r in rows}
    codes = {r.gl_account for r in rows if r.gl_account}
    if ids:
        codes.update(
            await db.scalars(
                select(InvoiceLineItem.gl_account).where(
                    InvoiceLineItem.invoice_id.in_(ids), InvoiceLineItem.gl_account.is_not(None)
                )
            )
        )
    return _Held(
        invoices=ids,
        vendors={r.vendor_id for r in rows if r.vendor_id},
        codes=codes,
        po_numbers={r.po_number for r in rows if r.po_number},
    )


async def _referenced(
    db: AsyncSession, target: str, own: Iterable[str], *extra: Any
) -> set[uuid.UUID]:
    """Every ``target`` id some other table points at, read from the schema's
    own foreign keys so a new table cannot be forgotten."""
    used: set[uuid.UUID] = set()
    for table in Base.metadata.tables.values():
        if table.name in own:
            continue
        for column in table.c:
            if any(fk.column.table.name == target for fk in column.foreign_keys):
                used.update(await db.scalars(select(column).where(column.is_not(None)).distinct()))
    for column in extra:
        used.update(await db.scalars(select(column).where(column.is_not(None)).distinct()))
    return used


async def purge_company(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    realm: str | None,
    deletion_id: uuid.UUID,
    org_settings: dict | None,
    include_unknown: bool,
    now: datetime,
) -> PurgeResult:
    """Delete ``realm``'s data (module docstring). ``realm`` None: a finished
    deletion, run again only for the unknown records it left."""
    run = _Purge(
        db=db,
        org_id=organization_id,
        realm=realm or "",
        deletion=str(deletion_id),
        org_settings=org_settings or {},
        include_unknown=include_unknown,
        now=now,
    )
    run.held = await _held(db, organization_id)
    # Bills first: what an invoice says about the ERP decides nothing below.
    # Orders before vendors: a deleted order no longer keeps its vendor.
    if realm is not None:
        await run.bills()
        await run.email_requests()
    await run.purchase_orders()
    await run.gl_accounts()
    await run.vendors()
    await db.flush()
    await dispatch_audit_batch(db, organization_id=organization_id, events=run.events)
    return run.result


@dataclass
class _Purge:
    db: AsyncSession
    org_id: uuid.UUID
    realm: str
    deletion: str
    org_settings: dict
    include_unknown: bool
    now: datetime
    held: _Held = None  # type: ignore[assignment]
    result: PurgeResult = field(default_factory=PurgeResult)
    events: list[AuditEvent] = field(default_factory=list)

    @property
    def _legacy(self) -> bool:
        """Are links from before companies were recorded this company's?"""
        erp = self.org_settings.get("erp")
        return isinstance(erp, dict) and erp.get(LEGACY_REALM_KEY) == self.realm

    def _ours(self, model: Any, *more: Any):
        """Rows this run is about: tied to the company, or left undecided by
        this same deletion."""
        left = model.erp_origin[DELETION_KEY].astext == self.deletion
        if not self.realm:
            return left
        return or_(left, _mentions(model.erp_origin, self.realm), *more)

    def _undecided(self, row: Any, origin: dict | None) -> dict | None:
        """The origin to store on a row, counting it when it stays unknown."""
        if origin and origin.get(UNKNOWN_KEY):
            self.result.unknown += 1
            return {**origin, DELETION_KEY: self.deletion}
        return origin

    def _guessable(self, row: Any, link_id: str | None, link_realm: str | None, kept: set) -> bool:
        """May a value of unknown origin on this row be taken for the
        company's? Only when nothing ties the row to another ERP or company,
        a later connection's included: the value may be theirs."""
        if not self.include_unknown or row.id in kept:
            return False
        if link_id and link_realm != self.realm and not (self._legacy and link_realm is None):
            return False
        origin = row.erp_origin or {}
        others = {*(origin.get("created") or [])}
        for entry in (origin.get("fields") or {}).values():
            others.update(entry["realms"])
        return not others - {self.realm}

    def _audit_vendor(self, vendor_id: uuid.UUID, action: str, **details: Any) -> None:
        """A change of a vendor's own state, sent with the run's others."""
        self.events.append(
            AuditEvent(
                correlation_id=uuid.UUID(self.deletion),
                actor_id=None,
                action=action,
                entity_type="vendor",
                entity_id=vendor_id,
                details=details,
            )
        )

    # -- bills ------------------------------------------------------------

    async def bills(self) -> None:
        """The ids and reports of bills in the company: QuickBooks' own
        document id, link and payment records, and what its status reads said."""
        realm = WorkflowInstance.state_data["erp_realm"].astext
        attempts = WorkflowInstance.state_data[ATTEMPT_REALMS_KEY]
        rows = (
            await self.db.execute(
                select(Invoice, WorkflowInstance)
                .join(WorkflowInstance, WorkflowInstance.invoice_id == Invoice.id)
                .where(
                    Invoice.organization_id == self.org_id,
                    or_(
                        realm == self.realm,
                        # Only failed attempts, all of them to this company.
                        and_(realm.is_(None), attempts == [self.realm]),
                    ),
                )
            )
        ).all()
        for invoice, instance in rows:
            if invoice.id in self.held.invoices:
                self.result.held += 1
                continue
            state = dict(instance.state_data or {})
            # The bill may still be in the company's books. Without this the
            # approval could be recalled, or the bill sent again, as if it
            # were not (`erp.possibly_posted`).
            posted = bool(invoice.erp_document_id) or possibly_posted(state)
            kept = {
                k: v for k, v in state.items() if not k.startswith("erp_") or k == "erp_retries"
            }
            if posted:
                kept[ERP_RECORD_DELETED_KEY] = True
            instance.state_data = kept
            flag_modified(instance, "state_data")
            invoice.erp_document_id = None
            invoice.erp_document_url = None
            # An open hold stays open: only its ERP report goes.
            rows = await self.db.scalars(
                select(InvoiceException).where(
                    InvoiceException.invoice_id == invoice.id,
                    InvoiceException.erp_report.is_not(None),
                )
            )
            for row in rows:
                # Our own facts about a card or a payment use this column too,
                # and name no ERP: those stay.
                if "erp_type" in row.erp_report:
                    row.erp_report = _own_report(row.erp_report)
                    self.result.counts["reports_deleted"] += 1
            self.result.counts["bills_unlinked"] += 1
        unattributed = await self.db.scalar(
            select(func.count())
            .select_from(Invoice)
            .outerjoin(WorkflowInstance, WorkflowInstance.invoice_id == Invoice.id)
            .where(
                Invoice.organization_id == self.org_id,
                realm.is_(None),
                or_(
                    Invoice.erp_document_id.is_not(None),
                    WorkflowInstance.state_data[ORPHAN_DOCUMENT_ID_KEY].astext.is_not(None),
                    WorkflowInstance.state_data[ORPHAN_DOCUMENT_NUMBER_KEY].astext.is_not(None),
                ),
                # One still held above is counted there.
                or_(attempts.is_(None), attempts != [self.realm]),
            )
        )
        self.result.unknown += unattributed or 0

    async def email_requests(self) -> None:
        """Email changes this company's sync proposed (§643)."""
        source = VendorChangeRequest.proposed_value["source"].astext == "erp_sync"
        proposer = VendorChangeRequest.proposed_value["realm"].astext
        linked = select(Vendor.id).where(Vendor.erp_link_realm == self.realm)
        requests = await self.db.scalars(
            select(VendorChangeRequest)
            .where(
                VendorChangeRequest.organization_id == self.org_id,
                source,
                or_(
                    proposer == self.realm,
                    and_(proposer.is_(None), VendorChangeRequest.vendor_id.in_(linked)),
                ),
            )
            .order_by(VendorChangeRequest.id)
            .with_for_update()
        )
        for request in requests:
            request.proposed_value = {}
            if request.status == "pending":
                # Nothing is left to approve; no reviewer is claimed.
                request.status = "rejected"
                request.reviewed_at = self.now
                self._audit_vendor(
                    request.vendor_id,
                    "vendor.email_change_rejected",
                    request_id=str(request.id),
                    change_type="email",
                    reason="erp_data_deleted",
                )
            self.result.counts["email_requests_deleted"] += 1

    # -- purchase orders --------------------------------------------------

    async def _other_companies(self) -> bool:
        found = await companies_with_data(self.db, self.org_id, self.org_settings)
        return bool(found - {self.realm})

    async def purchase_orders(self) -> None:
        # An order carries no link, so one from before origins were recorded
        # names no company: undecided, and never taken for this company's
        # while another company's data is here too.
        unknown = PurchaseOrder.erp_origin[UNKNOWN_KEY].astext == "true"
        take_unknown = self.include_unknown and not await self._other_companies()
        orders = (
            await self.db.scalars(
                select(PurchaseOrder).where(
                    PurchaseOrder.organization_id == self.org_id,
                    self._ours(PurchaseOrder, *([unknown] if self.realm else [])),
                )
            )
        ).all()
        if not orders:
            return
        used = await _referenced(self.db, "purchase_orders", _PO_OWN_TABLES)
        cited = set(
            await self.db.scalars(
                select(Invoice.po_number).where(Invoice.po_number.is_not(None)).distinct()
            )
        )
        for legs in await self.db.scalars(
            select(Invoice.split_po_ids).where(Invoice.split_po_ids.is_not(None))
        ):
            used.update(uuid.UUID(str(leg)) for leg in legs or [])
        for po in orders:
            if po.po_number in self.held.po_numbers:
                self.result.held += 1
                continue
            await self.db.execute(
                update(InvoiceException)
                .where(
                    InvoiceException.erp_report["kind"].astext == ERP_REPORT_PO_REMATCH_CLEARS,
                    InvoiceException.erp_report["po_number"].astext == po.po_number,
                )
                .values(erp_report=None)
            )
            lines_synced = (po.erp_origin or {}).get(LINES_KEY) == [self.realm]
            guessed = take_unknown and bool((po.erp_origin or {}).get(UNKNOWN_KEY))
            plan = plan_removal(po, self.realm, PO_FIELDS, assume_synced=take_unknown)
            lines = (
                await self.db.scalars(select(POLineItem).where(POLineItem.po_id == po.id))
            ).all()
            if plan.wholly_synced and po.id not in used and po.po_number not in cited:
                for line in lines:
                    await self.db.delete(line)
                await self.db.flush()
                await self.db.delete(po)
                self.result.counts["purchase_orders_deleted"] += 1
                continue
            po.erp_origin = self._undecided(po, plan.origin)
            changed = False
            if lines_synced or guessed:
                for line in lines:
                    await self.db.execute(
                        update(GRLineItem)
                        .where(
                            GRLineItem.po_line_item_id == line.id,
                            GRLineItem.description == line.description,
                        )
                        .values(description=None)
                    )
                    await self.db.execute(
                        update(GRLineItem)
                        .where(GRLineItem.po_line_item_id == line.id)
                        .values(sku=None)
                    )
                    line.description = None
                    line.sku = None
                changed = bool(lines)
            if "expected_delivery_date" in plan.restore:
                prior = plan.restore["expected_delivery_date"]
                po.expected_delivery_date = date.fromisoformat(prior) if prior else None
                changed = True
            # A number a bill cites is the bill's too.
            if "po_number" in plan.restore and po.po_number not in cited:
                po.po_number = plan.restore["po_number"] or f"PO-{str(po.id)[:8]}"
                changed = True
            self.result.counts["purchase_orders_cleared"] += changed

    # -- GL accounts ------------------------------------------------------

    async def gl_accounts(self) -> None:
        kept = select(GLAccountErpLink.gl_account_id).where(
            GLAccountErpLink.organization_id == self.org_id, GLAccountErpLink.realm == self.realm
        )
        legacy = and_(GLAccount.erp_account_id.is_not(None), GLAccount.erp_link_realm.is_(None))
        accounts = (
            await self.db.scalars(
                select(GLAccount).where(
                    GLAccount.organization_id == self.org_id,
                    self._ours(
                        GLAccount,
                        GLAccount.erp_link_realm == self.realm,
                        GLAccount.id.in_(kept),
                        GLAccount.erp_link_candidates["realm"].astext == self.realm,
                        *([legacy] if self._legacy else []),
                    ),
                )
            )
        ).all()
        if not accounts:
            return
        used = await _referenced(self.db, "gl_accounts", _GL_OWN_TABLES)
        codes = Counter(
            await self.db.scalars(
                select(GLAccount.code).where(GLAccount.organization_id == self.org_id)
            )
        )
        elsewhere = set(
            await self.db.scalars(
                select(GLAccountErpLink.gl_account_id).where(GLAccountErpLink.realm != self.realm)
            )
        )
        for account in accounts:
            plan = plan_removal(
                account,
                self.realm,
                GL_ACCOUNT_FIELDS,
                assume_synced=self._guessable(
                    account, account.erp_account_id, account.erp_link_realm, elsewhere
                ),
            )
            code = account.code
            renames = "code" in plan.restore
            # Another account of the same code (a second subsidiary's) owns
            # the coding too: the written codes are left to it.
            shared = codes[code] > 1
            if code in self.held.codes or (renames and not shared and await self._in_rules(code)):
                self.result.held += 1
                continue
            await self.db.execute(
                delete(GLAccountErpLink).where(
                    GLAccountErpLink.gl_account_id == account.id,
                    GLAccountErpLink.realm == self.realm,
                )
            )
            ours = account.erp_link_realm == self.realm or (
                self._legacy and account.erp_link_realm is None
            )
            if ours and account.erp_account_id:
                account.erp_account_id = None
                account.erp_link_realm = None
                account.erp_link_confirmed_at = None
                account.erp_link_confirmed_by = None
                self.result.counts["links_deleted"] += 1
            if (account.erp_link_candidates or {}).get("realm") == self.realm:
                account.erp_link_candidates = None
            if (
                plan.wholly_synced
                and account.erp_account_id is None
                and account.id not in used
                and account.id not in elsewhere
                and (shared or not await self._code_written(code, account.id))
            ):
                if not shared:
                    await self._forget_code(code, None)
                await self.db.delete(account)
                codes[code] -= 1
                self.result.counts["gl_accounts_deleted"] += 1
                continue
            account.erp_origin = self._undecided(account, plan.origin)
            if not plan.restore:
                continue
            if renames:
                neutral = f"GL-{str(account.id)[:8]}"
                account.code = neutral
                codes[code] -= 1
                if not shared:
                    await self._rename_code(code, neutral)
            if "name" in plan.restore:
                account.name = plan.restore["name"] or f"Account {str(account.id)[:8]}"
            for name in ("account_type", "parent_code"):
                if name in plan.restore:
                    setattr(account, name, plan.restore[name])
            self.result.counts["gl_accounts_cleared"] += 1

    _CODE_COLUMNS = (
        Invoice.gl_account,
        InvoiceLineItem.gl_account,
        ContractLineItem.gl_account,
        RecurringInvoiceTemplate.gl_account,
    )

    async def _code_written(self, code: str, account_id: uuid.UUID) -> bool:
        for column in self._CODE_COLUMNS:
            if await self.db.scalar(select(column).where(column == code).limit(1)):
                return True
        return False

    async def _in_rules(self, code: str) -> bool:
        """Is the code named in a rule a person wrote (settings, workflow
        steps, a contract's terms, a budget)? Renaming the account would stop
        the rule matching, and some of those rules hold money back."""
        if json.dumps(code) in json.dumps(self.org_settings):
            return True
        open_steps = (
            select(WorkflowInstance.id)
            .join(Invoice, Invoice.id == WorkflowInstance.invoice_id)
            .where(
                Invoice.status.not_in(
                    [InvoiceStatus.paid, InvoiceStatus.done, InvoiceStatus.rejected]
                ),
                _mentions(WorkflowInstance.steps_config_snapshot, code),
            )
        )
        for query in (
            select(WorkflowDefinition.id).where(_mentions(WorkflowDefinition.steps_config, code)),
            select(Contract.id).where(_mentions(Contract.terms, code)),
            select(Budget.id).where(Budget.dimension_value == code),
            open_steps,
        ):
            if await self.db.scalar(query.limit(1)):
                return True
        return False

    async def _rename_code(self, code: str, neutral: str) -> None:
        for column in self._CODE_COLUMNS:
            await self.db.execute(
                update(column.class_).where(column == code).values(gl_account=neutral)
            )
        await self._forget_code(code, neutral)

    async def _forget_code(self, code: str, neutral: str | None) -> None:
        """The code where it was derived: parents, extraction priors, the
        examples and raw answers of past extractions."""
        await self.db.execute(
            update(GLAccount)
            .where(GLAccount.organization_id == self.org_id, GLAccount.parent_code == code)
            .values(parent_code=neutral)
        )
        await self.db.execute(
            delete(VendorExtractionPrior).where(
                VendorExtractionPrior.field_name.in_(["gl_account", "suggested_gl_account"]),
                VendorExtractionPrior.value == code,
            )
        )
        for model, column in (
            (InvoiceEmbedding, InvoiceEmbedding.corrected_fields),
            (InvoiceExtractionResult, InvoiceExtractionResult.raw_result),
        ):
            for row in await self.db.scalars(select(model).where(_mentions(column, code))):
                setattr(row, column.key, _replace_gl(getattr(row, column.key), code, neutral))

    # -- vendors ----------------------------------------------------------

    async def vendors(self) -> None:
        kept = select(VendorErpLink.vendor_id).where(
            VendorErpLink.organization_id == self.org_id, VendorErpLink.realm == self.realm
        )
        legacy = and_(Vendor.erp_vendor_id.is_not(None), Vendor.erp_link_realm.is_(None))
        vendors = (
            await self.db.scalars(
                select(Vendor)
                .where(
                    Vendor.organization_id == self.org_id,
                    self._ours(
                        Vendor,
                        Vendor.erp_link_realm == self.realm,
                        Vendor.id.in_(kept),
                        *([legacy] if self._legacy else []),
                    ),
                )
                .order_by(Vendor.id)
                .with_for_update()
            )
        ).all()
        if not vendors:
            return
        await self.db.flush()
        used = await _referenced(
            self.db,
            "vendors",
            _VENDOR_OWN_TABLES,
            Payment.payee_vendor_id,
            Vendor.merged_into_vendor_id,
            # A form as it was filed: a tax record, held with no foreign key.
            Tax1099FiledForm.vendor_id,
        )
        elsewhere = set(
            await self.db.scalars(
                select(VendorErpLink.vendor_id).where(VendorErpLink.realm != self.realm)
            )
        )
        for vendor in vendors:
            if vendor.id in self.held.vendors:
                self.result.held += 1
                continue
            named = self.realm in ((vendor.erp_origin or {}).get("fields") or {}).get(
                "name", {}
            ).get("realms", [])
            plan = plan_removal(
                vendor,
                self.realm,
                VENDOR_FIELDS,
                assume_synced=self._guessable(
                    vendor, vendor.erp_vendor_id, vendor.erp_link_realm, elsewhere
                ),
            )
            await self.db.execute(
                delete(VendorErpLink).where(
                    VendorErpLink.vendor_id == vendor.id, VendorErpLink.realm == self.realm
                )
            )
            ours = vendor.erp_link_realm == self.realm or (
                self._legacy and vendor.erp_link_realm is None
            )
            if ours and vendor.erp_vendor_id:
                vendor.erp_vendor_id = None
                vendor.erp_link_realm = None
                vendor.erp_synced_at = None
                self.result.counts["links_deleted"] += 1
            if (
                plan.wholly_synced
                and vendor.erp_vendor_id is None
                and vendor.id not in used
                and vendor.id not in elsewhere
                and not any(getattr(vendor, c) for c in _PERSON_VENDOR_COLUMNS)
            ):
                await self._forget_vendor(vendor.id)
                await self.db.flush()
                await self.db.delete(vendor)
                self.result.counts["vendors_deleted"] += 1
                continue
            vendor.erp_origin = self._undecided(vendor, plan.origin)
            if plan.restore:
                await self._clear_vendor(vendor, plan)
            if named or "name" in plan.restore:
                await self._rename_copies(vendor)

    async def _forget_vendor(self, vendor_id: uuid.UUID) -> None:
        """What was derived from the vendor: priors and suggestions."""
        await self.db.execute(
            delete(VendorExtractionPrior).where(VendorExtractionPrior.vendor_id == vendor_id)
        )
        await self.db.execute(
            delete(WorkflowSuggestion).where(WorkflowSuggestion.vendor_id == vendor_id)
        )

    async def _clear_vendor(self, vendor: Vendor, plan: Removal) -> None:
        identity = False
        for name in ("code", "email", "phone", "address", "payment_terms"):
            if name in plan.restore:
                setattr(vendor, name, plan.restore[name])
        if "tax_id" in plan.restore:
            identity = rekey_tax_id(vendor, plan.restore["tax_id"])
        if "name" in plan.restore:
            name = plan.restore["name"] or await self.db.scalar(
                select(Invoice.vendor_name)
                .where(
                    Invoice.vendor_id == vendor.id,
                    Invoice.vendor_name_origin == "given",
                    Invoice.vendor_name != "",
                    # A refused bill's word for who this is was refused with it.
                    Invoice.status != InvoiceStatus.rejected,
                )
                .order_by(Invoice.created_at.desc())
                .limit(1)
            )
            if name is None:
                name = f"Vendor {str(vendor.id)[:8]}"
                if not vendor.payments_blocked:
                    # Nobody can tell who this is: a person names it first.
                    vendor.payments_blocked = True
                    vendor.payments_blocked_reason = NAME_DELETED_REASON
                    vendor.payments_blocked_at = self.now
                    self._audit_vendor(
                        vendor.id, "vendor.payment_blocked", reason=NAME_DELETED_REASON
                    )
            identity = identity or name != vendor.name
            await self._rename_in_notifications(vendor, name)
            await self._rename_in_findings(vendor, name)
            await self._rename_merged_copies(vendor)
            vendor.name = name
            await self.db.execute(
                delete(WorkflowSuggestion).where(WorkflowSuggestion.vendor_id == vendor.id)
            )
        if identity:
            # As when a sync changes an identity (`vendor_sync._owe_rescreen`,
            # §1012): due a screen, a clearance or an adjudication made for the
            # old identity no longer counts, a hit stays and holds.
            uncovered = await uncover_for_material_edit(
                self.db, vendor=vendor, organization_id=self.org_id, actor_id=None
            )
            vendor.last_screened_at = None
            if vendor.screening_status == "clear":
                vendor.screening_status = "unscreened"
            if uncovered:
                await hold_canonical_if_undecided(
                    self.db,
                    vendor=vendor,
                    organization_id=self.org_id,
                    org_settings=self.org_settings,
                    actor_id=None,
                )
        self.result.counts["vendors_cleared"] += 1

    async def _rename_in_notifications(self, vendor: Vendor, name: str) -> None:
        """The sentences written about this vendor and its invoices."""
        if name == vendor.name:
            return
        about = select(Invoice.id).where(Invoice.vendor_id == vendor.id)
        await self.db.execute(
            update(Notification)
            .where(
                or_(Notification.entity_id == vendor.id, Notification.entity_id.in_(about)),
                or_(
                    func.strpos(Notification.title, vendor.name) > 0,
                    func.strpos(Notification.body, vendor.name) > 0,
                ),
            )
            .values(
                title=func.left(func.replace(Notification.title, vendor.name, name), 255),
                body=func.replace(Notification.body, vendor.name, name),
            )
            .execution_options(synchronize_session=False)
        )

    async def _rename_in_findings(self, vendor: Vendor, name: str) -> None:
        """Duplicate findings quote the other invoice's vendor name, on any
        vendor's invoice. Left alone where the same name is also a bill's own
        or another vendor's: the finding may be quoting that one."""
        old = vendor.name
        if name == old:
            return
        for query in (
            select(Vendor.id).where(Vendor.name == old, Vendor.id != vendor.id),
            select(Invoice.id).where(
                Invoice.vendor_name == old, Invoice.vendor_name_origin == "given"
            ),
        ):
            if await self.db.scalar(query.limit(1)):
                return
        for invoice in await self.db.scalars(
            select(Invoice).where(_mentions(Invoice.warnings, old))
        ):
            invoice.warnings = [_requote(w, old, name) for w in invoice.warnings]
        for row in await self.db.scalars(
            select(InvoiceException).where(_mentions(InvoiceException.description_params, old))
        ):
            params = _requote({"params": row.description_params}, old, name)["params"]
            if params != row.description_params:
                row.description_params = params
                row.description = (row.description or "").replace(old, name)

    async def _rename_merged_copies(self, vendor: Vendor) -> None:
        """A merge moved this vendor's invoices to the vendor it became, with
        the name they had copied from this one."""
        survivor = vendor.merged_into_vendor_id and await self.db.get(
            Vendor, vendor.merged_into_vendor_id
        )
        if not survivor:
            return
        origins = ["record", "unknown"] if self.include_unknown else ["record"]
        await self.db.execute(
            update(Invoice)
            .where(
                Invoice.vendor_id == survivor.id,
                Invoice.vendor_name_origin.in_(origins),
                Invoice.vendor_name == vendor.name,
            )
            .values(vendor_name=survivor.name, meta=_NO_SUMMARY)
            .execution_options(synchronize_session=False)
        )

    async def _rename_copies(self, vendor: Vendor) -> None:
        """Names copied from the vendor record. A name the bill or a person
        gave is never touched; one from before that was recorded is counted,
        and replaced only when an administrator asked."""
        replace = ["record", "unknown"] if self.include_unknown else ["record"]
        ids = select(Invoice.id).where(Invoice.vendor_id == vendor.id)
        theirs = or_(
            Invoice.vendor_id == vendor.id,
            and_(Invoice.vendor_id.is_(None), Invoice.intercompany_mirror_id.in_(ids)),
        )
        changed = await self.db.execute(
            update(Invoice)
            .where(
                theirs,
                Invoice.vendor_name_origin.in_(replace),
                Invoice.vendor_name != vendor.name,
            )
            .values(vendor_name=vendor.name, meta=_NO_SUMMARY)
            .execution_options(synchronize_session=False)
        )
        self.result.counts["invoice_names_replaced"] += changed.rowcount
        if not self.include_unknown:
            self.result.unknown += (
                await self.db.scalar(
                    select(func.count())
                    .select_from(Invoice)
                    .where(
                        theirs,
                        Invoice.vendor_name_origin == "unknown",
                        Invoice.vendor_name != vendor.name,
                    )
                )
            ) or 0
        for model in (RecurringInvoiceTemplate, VendorStatementReconciliation):
            await self.db.execute(
                update(model)
                .where(model.vendor_id == vendor.id, model.vendor_name != vendor.name)
                .values(vendor_name=vendor.name)
                .execution_options(synchronize_session=False)
            )
        examples = await self.db.scalars(
            select(InvoiceEmbedding)
            .join(Invoice, Invoice.id == InvoiceEmbedding.invoice_id)
            .where(theirs, Invoice.vendor_name_origin.in_(replace))
        )
        for example in examples:
            if "vendor_name" in (example.corrected_fields or {}):
                example.corrected_fields = {
                    **example.corrected_fields,
                    "vendor_name": vendor.name,
                }


def _requote(value: Any, old: str, new: str) -> Any:
    """A finding (or several under ``params.findings``) naming ``new`` where
    its ``vendorName`` was ``old``."""
    if isinstance(value, list):
        return [_requote(v, old, new) for v in value]
    if not isinstance(value, dict):
        return value
    params = value.get("params")
    if not isinstance(params, dict):
        return value
    value = {**value, "params": {**params}}
    if "findings" in params:
        value["params"]["findings"] = _requote(params["findings"], old, new)
    quoted = params.get("vendorName") == old
    if quoted:
        value["params"]["vendorName"] = new
    if isinstance(value.get("message"), str) and value["params"] != params:
        value["message"] = value["message"].replace(old, new)
    return value


def _own_report(report: dict) -> dict | None:
    """What is FeohLedger's own in a report about the ERP: the record of a void
    it attempted, which the void's own logic matches by kind and attempt."""
    if not str(report.get("kind") or "").startswith("void_"):
        return None
    return {k: v for k, v in report.items() if k in _OWN_REPORT_KEYS}


def _replace_gl(value: Any, code: str, neutral: str | None, *, gl: bool = False) -> Any:
    """``value`` with ``code`` replaced under any ``…gl_account…`` key: the same
    text elsewhere in a document is the document's."""
    if isinstance(value, dict):
        return {
            k: _replace_gl(v, code, neutral, gl=gl or "gl_account" in str(k))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_replace_gl(v, code, neutral, gl=gl) for v in value]
    return neutral if gl and value == code else value
