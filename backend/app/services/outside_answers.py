"""What an invoice's checks need from outside, asked with no lock held.

``invoice_warnings.refresh_warnings`` can need two answers from an outside
service: an exchange rate for the reporting amount, and the opt-in LLM anomaly
rule's verdict. Asked inline, the caller's row lock and transaction stay open
for the length of the call. A door that locks the invoice asks ahead instead
(decisions §886, §934):

1. :func:`with_outside_answers` runs the door's edit, which locks the row,
   makes its refusals and applies the change.
2. The edit calls :func:`settle` once the invoice stands as it will be saved.
   With nothing to ask, the save goes on in the same transaction.
3. Otherwise :class:`OutsideAnswerNeeded` ends the attempt: everything is rolled
   back, the questions are asked with no lock and no tenant transaction, and the
   edit runs again from the top. An answer counts only for the facts it was given about.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.currency_conversion import (
    RatePair,
    ReportingRate,
    reporting_rate_pair,
    resolve_reporting_currency,
)

if TYPE_CHECKING:
    from app.services.invoice_warnings import AnomalyAnswer, AnomalyFacts

logger = logging.getLogger(__name__)

#: How many times one save (or one generation) asks before giving up on an
#: invoice that keeps changing between the answer and the lock.
OUTSIDE_ASK_ATTEMPTS = 3

#: An invoice save given up on: what its checks depend on changed after every
#: answer. Nothing was saved. 503: the same request may succeed at once.
INVOICE_CHECKS_UNSETTLED = "invoice_checks_unsettled"


class OutsideAnswerOutdated(Exception):
    """An answer the checks need is missing, or is about other facts. The caller
    rolls back, which releases its locks, and asks again; nothing outside is
    ever called from under them."""


class RateAnswerOutdated(OutsideAnswerOutdated):
    """The invoice needs a rate for a currency pair nobody asked about."""


@dataclass(frozen=True)
class OutsideAnswers:
    """The answers in hand. The default holds none, which says "never ask from
    here"; ``refresh_warnings(ahead=None)`` is what still asks inline.

    ``settled`` is set by :func:`settle` alone: these answers were compared with
    the invoice in the transaction that is about to save it."""

    anomaly: AnomalyAnswer | None = None
    rate: ReportingRate | None = None
    settled: bool = False


NOTHING_ASKED = OutsideAnswers()


@dataclass(frozen=True)
class OutsideQuestions:
    organization_id: uuid.UUID
    rate_pair: RatePair | None = None
    anomaly_facts: AnomalyFacts | None = None


class OutsideAnswerNeeded(OutsideAnswerOutdated):
    """Raised by :func:`settle` before anything is audited or sent.
    ``confirmed`` holds the answers that did fit the invoice."""

    def __init__(self, questions: OutsideQuestions, confirmed: OutsideAnswers = NOTHING_ASKED):
        super().__init__()
        self.questions = questions
        self.confirmed = confirmed


#: What a reviewer reads when the anomaly check was given up on.
ANOMALY_CHECK_UNSETTLED = (
    "The automatic check was not completed: the vendor's records kept changing, or the "
    "check could not be reached. Compare this invoice with the vendor's earlier ones."
)


def unsettled_answers(needed: OutsideAnswerNeeded) -> OutsideAnswers:
    """Answers for a caller that must save now and has nobody to refuse
    (``services/extraction``, decisions §981). Each question still open reads as
    not done, never as passed: no rate, as when the provider is down, and an
    anomaly finding that holds the invoice until a person clears it. The caller
    must not approve on them."""
    from app.services.invoice_warnings import AnomalyAnswer
    from app.services.llm_fraud_detection import AnomalyResult

    answers = replace(needed.confirmed, settled=True)
    pair, facts = needed.questions.rate_pair, needed.questions.anomaly_facts
    if pair is not None:
        answers = replace(answers, rate=ReportingRate(pair, None))
    if facts is not None:
        flagged = AnomalyResult(is_anomaly=True, reason=ANOMALY_CHECK_UNSETTLED)
        answers = replace(answers, anomaly=AnomalyAnswer(facts, flagged))
    return answers


async def ask_outside(
    questions: OutsideQuestions,
    *,
    org_settings: dict | None,
    known: OutsideAnswers = NOTHING_ASKED,
) -> OutsideAnswers:
    """Ask what ``questions`` holds, keeping ``known`` for the rest. Takes no
    session on purpose: the caller has ended its transaction. A failed rate
    read is an answer too (:class:`ReportingRate` with no rate), so a provider
    that is down never stops a save."""
    from app.services.invoice_warnings import ask_anomaly

    answers = replace(known, settled=False)
    if questions.rate_pair is not None:
        rate = await fetch_reporting_rate(
            questions.rate_pair,
            org_settings=org_settings,
            organization_id=questions.organization_id,
        )
        answers = replace(answers, rate=rate)
    if questions.anomaly_facts is not None:
        anomaly = await ask_anomaly(
            questions.anomaly_facts,
            org_settings=org_settings,
            organization_id=questions.organization_id,
        )
        answers = replace(answers, anomaly=anomaly)
    return answers


async def fetch_reporting_rate(
    pair: RatePair, *, org_settings: dict | None, organization_id: uuid.UUID
) -> ReportingRate:
    """The org's FX provider's current rate for ``pair``, or a
    :class:`ReportingRate` with none when it cannot be read."""
    from app.services.fx_adapters import get_fx_adapter
    from app.services.provider_credentials import adapter_config

    try:
        # The provider's key is sealed (decisions §659); a `mock` FX block
        # (the default) costs no control-plane read.
        adapter = get_fx_adapter(
            await adapter_config(organization_id, "fx", (org_settings or {}).get("fx"))
        )
        fx = await adapter.get_rate(*pair)
        if fx.rate <= 0:
            raise ValueError("provider returned a rate that is not positive")
        return ReportingRate(pair, fx)
    except Exception as exc:  # noqa: BLE001 — a missing rate never breaks the save
        logger.warning("reporting-currency rate not read: %s", exc.__class__.__name__)
        return ReportingRate(pair, None)


async def settle(
    db: AsyncSession, invoice, *, org_settings: dict | None, known: OutsideAnswers
) -> OutsideAnswers:
    """Compare ``known`` with ``invoice`` as it is about to be saved.

    Call it under the invoice's lock, after every refusal and with every field
    the checks read already set, and before anything is audited: the audit
    writer can send the row elsewhere at once, where no rollback reaches it.
    Raises :class:`OutsideAnswerNeeded` with whatever must be asked first.
    """
    from app.models.vendor import Vendor
    from app.services.invoice_warnings import anomaly_facts, llm_anomaly_enabled

    pair = reporting_rate_pair(invoice, reporting_currency=resolve_reporting_currency(org_settings))
    rate = known.rate if known.rate is not None and known.rate.pair == pair else None

    facts = anomaly = None
    if llm_anomaly_enabled(org_settings) and invoice.vendor_id:
        vendor = await db.get(Vendor, invoice.vendor_id)
        if vendor is not None:
            facts = await anomaly_facts(db, invoice, vendor)
            if known.anomaly is not None and known.anomaly.facts == facts:
                anomaly = known.anomaly
            if anomaly is not None or not facts.history:
                # Answered, or no approved history to compare with. The second
                # matters for a vendor this save creates: it has a new id on
                # every attempt, so its facts never compare equal.
                facts = None

    unasked_pair = pair if rate is None else None
    if unasked_pair is not None or facts is not None:
        raise OutsideAnswerNeeded(
            OutsideQuestions(invoice.organization_id, unasked_pair, facts),
            OutsideAnswers(anomaly=anomaly, rate=rate),
        )
    return OutsideAnswers(anomaly=anomaly, rate=rate, settled=True)


async def with_outside_answers[T](
    db: AsyncSession,
    *,
    org_settings: dict | None,
    edit: Callable[[OutsideAnswers], Awaitable[T]],
) -> T:
    """Run ``edit``, asking what its :func:`settle` needs with no transaction
    open, then running it again. ``edit`` must re-read everything it uses.

    What it depends on can change while the answer is awaited, so it asks
    :data:`OUTSIDE_ASK_ATTEMPTS` times in all, only for what changed. After that
    nothing is saved and the caller gets a coded 503: saving without the answer
    would skip a fraud check nobody would know was skipped.
    """
    from app.api.refusals import coded_refusal

    answers = NOTHING_ASKED
    asked = 0
    while True:
        try:
            return await edit(answers)
        except OutsideAnswerNeeded as needed:
            await db.rollback()
            if asked >= OUTSIDE_ASK_ATTEMPTS:
                raise HTTPException(
                    status_code=503,
                    detail=coded_refusal(
                        INVOICE_CHECKS_UNSETTLED,
                        "This invoice's checks could not be completed because what they "
                        "depend on kept changing. Nothing was saved. Please try again.",
                    ),
                ) from needed
            questions = needed.questions
        answers = await ask_outside(questions, org_settings=org_settings, known=answers)
        asked += 1
