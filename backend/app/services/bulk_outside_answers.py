"""The outside answers a whole batch of invoices needs, asked with no lock held.

The batch counterpart of ``outside_answers.with_outside_answers`` (decisions
§980). A door that moves many invoices in one transaction locks them all, judges
them all, and collects what each still needs asked. It then rolls back, hands
the questions to :meth:`BatchAnswers.ask`, and starts again from the lock.

The asking is bounded for the request, not per invoice: a selection has no size
limit, and one model call can take 30 seconds. A row left without its answer is
the door's to skip and report; it is never moved unchecked.

The CSV import (decisions §995) does the same with rows it creates and locks
none: it gives each file row one id for all its attempts, so an answer still
finds it.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Mapping

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.currency_conversion import RatePair, ReportingRate
from app.services.outside_answers import (
    NOTHING_ASKED,
    OUTSIDE_ASK_ATTEMPTS,
    OutsideAnswers,
    OutsideQuestions,
    ask_outside,
    fetch_reporting_rate,
    settle,
)

logger = logging.getLogger(__name__)

#: How long one request may spend asking, over all its rounds. A call still
#: running then is cancelled and its invoice has no answer.
BATCH_ASK_SECONDS = 60.0

#: How many outside calls one request makes at a time.
BATCH_ASK_CONCURRENCY = 5


class BatchAnswers:
    """What one request has learned so far, kept across its attempts."""

    def __init__(self, org_settings: dict | None) -> None:
        self._org_settings = org_settings
        self._rates: dict[RatePair, ReportingRate] = {}
        self._known: dict[uuid.UUID, OutsideAnswers] = {}
        self._rounds = 0
        self._spent = 0.0

    @property
    def can_ask(self) -> bool:
        return self._rounds < OUTSIDE_ASK_ATTEMPTS and self._spent < BATCH_ASK_SECONDS

    async def settle(self, db: AsyncSession, invoice) -> OutsideAnswers:
        """``outside_answers.settle`` with what is in hand for ``invoice``."""
        known = self._known.get(invoice.id, NOTHING_ASKED)
        return await settle(db, invoice, org_settings=self._org_settings, known=known)

    async def ask(self, questions: Mapping[uuid.UUID, OutsideQuestions]) -> None:
        """Ask everything in ``questions``, keyed by invoice id. The caller has
        ended its transaction. A currency pair is read once for the batch.
        Answers that came before the time ran out are kept."""
        self._rounds += 1
        slots = asyncio.Semaphore(BATCH_ASK_CONCURRENCY)

        async def rate(pair: RatePair, organization_id: uuid.UUID) -> None:
            async with slots:
                self._rates[pair] = await fetch_reporting_rate(
                    pair, org_settings=self._org_settings, organization_id=organization_id
                )

        async def anomaly(invoice_id: uuid.UUID, asked: OutsideQuestions) -> None:
            async with slots:
                self._known[invoice_id] = await ask_outside(
                    OutsideQuestions(asked.organization_id, anomaly_facts=asked.anomaly_facts),
                    org_settings=self._org_settings,
                    known=self._known.get(invoice_id, NOTHING_ASKED),
                )

        pairs = {
            q.rate_pair: q.organization_id
            for q in questions.values()
            if q.rate_pair is not None and q.rate_pair not in self._rates
        }
        calls = [rate(pair, organization_id) for pair, organization_id in pairs.items()]
        calls += [anomaly(i, q) for i, q in questions.items() if q.anomaly_facts is not None]

        started = time.monotonic()
        try:
            async with asyncio.timeout(BATCH_ASK_SECONDS - self._spent):
                # One call's failure must not cost the other rows their answers;
                # its own row stays unanswered, and is asked again or skipped.
                for result in await asyncio.gather(*calls, return_exceptions=True):
                    if isinstance(result, Exception):
                        logger.warning("batch outside call failed: %s", result.__class__.__name__)
        except TimeoutError:
            logger.warning("batch outside calls ran out of time")
        finally:
            self._spent += time.monotonic() - started

        for invoice_id, asked in questions.items():
            if asked.rate_pair in self._rates:
                known = self._known.get(invoice_id, NOTHING_ASKED)
                self._known[invoice_id] = OutsideAnswers(
                    anomaly=known.anomaly, rate=self._rates[asked.rate_pair]
                )
