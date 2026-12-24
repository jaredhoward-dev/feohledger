"""Tests for the 1099 e-filing adapters (mock + tax1099 skeleton)."""

from __future__ import annotations

from decimal import Decimal

import httpx
import pytest

from app.services.tax_filing_adapters import FilingFormPayload, get_tax_filing_adapter
from app.services.tax_filing_adapters.base import (
    BATCH_ACCEPTED,
    BATCH_PARTIAL,
    BATCH_PENDING,
    BATCH_REJECTED,
    IN_FORCE_STATUSES,
    FilingBatchResult,
    FilingFormResult,
    FilingStatusUnsupportedError,
    SentForm,
    final_answer,
    status_to_store,
)


def _form(*, vendor_id="v1", tin="12-3456789", amount="1500.00", name="Acme LLC", year=2026):
    return FilingFormPayload(
        vendor_id=vendor_id,
        form_type="1099-NEC",
        recipient_name=name,
        recipient_tin=tin,
        box_amount=Decimal(amount),
        tax_year=year,
    )


@pytest.mark.asyncio
async def test_mock_accepts_well_formed_batch():
    adapter = get_tax_filing_adapter({"provider": "mock"})
    result = await adapter.submit_batch(
        tax_year=2026, forms=[_form(), _form(vendor_id="v2")], idempotency_key="k1"
    )
    assert result.status == BATCH_ACCEPTED
    assert result.accepted_count == 2
    assert result.rejected_count == 0
    assert result.confirmation_number is not None


@pytest.mark.asyncio
async def test_mock_is_idempotent_on_key():
    adapter = get_tax_filing_adapter(None)  # defaults to mock
    r1 = await adapter.submit_batch(tax_year=2026, forms=[_form()], idempotency_key="same-key")
    r2 = await adapter.submit_batch(tax_year=2026, forms=[_form()], idempotency_key="same-key")
    # Same key → same deterministic confirmation number (the adapter half of
    # the idempotency story; the API layer enforces the DB half).
    assert r1.confirmation_number == r2.confirmation_number


@pytest.mark.asyncio
async def test_mock_different_keys_differ():
    adapter = get_tax_filing_adapter({"provider": "mock"})
    r1 = await adapter.submit_batch(tax_year=2026, forms=[_form()], idempotency_key="a")
    r2 = await adapter.submit_batch(tax_year=2026, forms=[_form()], idempotency_key="b")
    assert r1.confirmation_number != r2.confirmation_number


@pytest.mark.asyncio
async def test_mock_rejects_bad_tin_form():
    adapter = get_tax_filing_adapter({"provider": "mock"})
    result = await adapter.submit_batch(
        tax_year=2026,
        forms=[_form(), _form(vendor_id="v2", tin="00-0000000")],
        idempotency_key="k",
    )
    assert result.status == BATCH_PARTIAL
    assert result.accepted_count == 1
    assert result.rejected_count == 1
    bad = next(f for f in result.forms if f.vendor_id == "v2")
    assert bad.accepted is False
    assert bad.reason_code == "tin_invalid"


@pytest.mark.asyncio
async def test_mock_rejects_non_positive_amount():
    adapter = get_tax_filing_adapter({"provider": "mock"})
    result = await adapter.submit_batch(
        tax_year=2026, forms=[_form(amount="0.00")], idempotency_key="k"
    )
    assert result.status == BATCH_REJECTED
    assert result.confirmation_number is None


@pytest.mark.asyncio
async def test_mock_refuses_an_empty_batch_instead_of_calling_it_rejected():
    """Nothing sent is nothing rejected: `rejected` frees the idempotency key
    for another send (decisions §911), so an empty batch must never read as
    one. The API refuses it before the adapter; the adapter refuses it too."""
    adapter = get_tax_filing_adapter({"provider": "mock"})
    with pytest.raises(ValueError):
        await adapter.submit_batch(tax_year=2026, forms=[], idempotency_key="k")


@pytest.mark.asyncio
async def test_mock_rejects_a_batch_whole_only_when_every_form_is_turned_away():
    adapter = get_tax_filing_adapter({"provider": "mock"})
    result = await adapter.submit_batch(
        tax_year=2026,
        forms=[_form(amount="0.00"), _form(vendor_id="v2", tin="00-0000000")],
        idempotency_key="k",
    )
    assert result.status == BATCH_REJECTED
    assert result.confirmation_number is None
    assert result.reason_code == "all_forms_rejected"
    assert [f.reason_code for f in result.forms] == ["non_positive_amount", "tin_invalid"]
    assert status_to_store(result) == BATCH_REJECTED


@pytest.mark.asyncio
async def test_mock_models_an_explicit_rejection_apart_from_an_unanswered_batch():
    """`reject_batch` is the partner refusing the batch; `async_ack` is the
    partner taking it and answering later. Only the first is re-sendable."""
    refused = await get_tax_filing_adapter(
        {"provider": "mock", "simulate": "reject_batch"}
    ).submit_batch(tax_year=2026, forms=[_form()], idempotency_key="k")
    assert refused.status == BATCH_REJECTED
    assert refused.confirmation_number is None
    assert refused.reason_code == "batch_rejected"
    assert status_to_store(refused) == BATCH_REJECTED

    taken = await get_tax_filing_adapter(
        {"provider": "mock", "simulate": "async_ack"}
    ).submit_batch(tax_year=2026, forms=[_form()], idempotency_key="k")
    assert taken.status == BATCH_PENDING
    assert taken.confirmation_number is not None
    assert taken.forms == []
    assert status_to_store(taken) == BATCH_PENDING


@pytest.mark.asyncio
async def test_mock_result_carries_no_tin():
    adapter = get_tax_filing_adapter({"provider": "mock"})
    result = await adapter.submit_batch(tax_year=2026, forms=[_form()], idempotency_key="k")
    assert "123456789" not in str(result.to_dict())


@pytest.mark.asyncio
async def test_tax1099_without_key_raises():
    adapter = get_tax_filing_adapter({"provider": "tax1099"})  # no api_key
    with pytest.raises(RuntimeError):
        await adapter.submit_batch(tax_year=2026, forms=[_form()], idempotency_key="k")


# ---------------------------------------------------------------------------
# tax1099: what a 2xx reply is read as (decisions §911). `rejected` frees the
# idempotency key for another send, so only an explicit whole-batch rejection
# may map to it. HTTP is mocked; no database.
# ---------------------------------------------------------------------------


#: Taken once at import: a test that builds two adapters patches the name
#: twice, and the second patch must not wrap the first.
_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _tax1099(monkeypatch, reply, *, status_code=200, sent=None):
    """A tax1099 adapter whose partner answers ``reply``; ``sent`` collects
    each request's (json body, headers)."""
    from app.services.tax_filing_adapters import tax1099_adapter

    def _handler(request: httpx.Request) -> httpx.Response:
        if sent is not None:
            import json

            sent.append((json.loads(request.content), dict(request.headers)))
        return httpx.Response(status_code, json=reply)

    def _client(**kwargs):
        return _REAL_ASYNC_CLIENT(transport=httpx.MockTransport(_handler), **kwargs)

    monkeypatch.setattr(tax1099_adapter.httpx, "AsyncClient", _client)
    return get_tax_filing_adapter({"provider": "tax1099", "api_key": "test-key"})


def _two_forms():
    return [_form(vendor_id="v1"), _form(vendor_id="v2")]


def _entry(vendor_id, status, **extra):
    return {"external_id": vendor_id, "form_type": "1099-NEC", "status": status, **extra}


@pytest.mark.asyncio
async def test_tax1099_confirmation_with_no_results_yet_is_in_force(monkeypatch):
    """A partner that takes the batch and processes it later: 202, a
    confirmation number, no per-form results. It was stored `rejected` with
    the confirmation thrown away, which under §911 freed the key and sent the
    same forms again under a new reference."""
    adapter = _tax1099(monkeypatch, {"confirmation_number": "TX-1", "results": []}, status_code=202)
    result = await adapter.submit_batch(tax_year=2026, forms=_two_forms(), idempotency_key="k")
    assert result.status == BATCH_PENDING
    assert result.confirmation_number == "TX-1"
    assert result.submitted_count == 2
    assert result.accepted_count == 0
    assert result.rejected_count == 0
    assert status_to_store(result) in IN_FORCE_STATUSES


@pytest.mark.parametrize("word", ["received", "queued", "processing", "", "ACCEPTED_PENDING"])
@pytest.mark.asyncio
async def test_tax1099_a_form_status_it_does_not_know_is_pending_not_rejected(monkeypatch, word):
    reply = {"results": [_entry("v1", word), _entry("v2", word)]}
    adapter = _tax1099(monkeypatch, reply)
    result = await adapter.submit_batch(tax_year=2026, forms=_two_forms(), idempotency_key="k")
    assert result.status == BATCH_PENDING
    assert result.rejected_count == 0
    assert all(f.pending and not f.accepted for f in result.forms)
    assert all(f.reason_code == "status_pending" for f in result.forms)
    assert status_to_store(result) == BATCH_PENDING


@pytest.mark.parametrize(
    "reply",
    [
        {},
        {"results": None},
        {"results": [_entry("v1", "rejected", error_code="E1")]},  # one of two answered
        {"results": [_entry("v1", "accepted")]},  # one of two answered
        {"results": [_entry("v1", "rejected"), _entry("v2", "queued")]},
        # A batch-level rejection the rest of the reply contradicts.
        {"status": "rejected", "confirmation_number": "TX-9"},
        {"status": "rejected", "results": [_entry("v1", "accepted"), _entry("v2", "rejected")]},
        # Every form rejected, under a confirmation number.
        {
            "confirmation_number": "TX-2",
            "results": [_entry("v1", "rejected"), _entry("v2", "rejected")],
        },
    ],
)
@pytest.mark.asyncio
async def test_tax1099_a_reply_it_cannot_read_as_final_is_in_force(monkeypatch, reply):
    adapter = _tax1099(monkeypatch, reply)
    result = await adapter.submit_batch(tax_year=2026, forms=_two_forms(), idempotency_key="k")
    assert result.status == BATCH_PENDING
    assert result.confirmation_number == reply.get("confirmation_number")
    assert status_to_store(result) == BATCH_PENDING


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ({"status": "rejected", "error_code": "schema_invalid"}, "schema_invalid"),
        ({"status": "Rejected"}, "batch_rejected"),
        (
            {"results": [_entry("v1", "rejected", error_code="E1"), _entry("v2", "rejected")]},
            "all_forms_rejected",
        ),
        (
            {
                "status": "rejected",
                "results": [_entry("v1", "rejected"), _entry("v2", "rejected")],
            },
            "batch_rejected",
        ),
    ],
)
@pytest.mark.asyncio
async def test_tax1099_only_an_explicit_whole_batch_rejection_is_rejected(
    monkeypatch, reply, reason
):
    adapter = _tax1099(monkeypatch, reply)
    result = await adapter.submit_batch(tax_year=2026, forms=_two_forms(), idempotency_key="k")
    assert result.status == BATCH_REJECTED
    assert result.confirmation_number is None
    assert result.accepted_count == 0
    assert result.reason_code == reason
    assert status_to_store(result) == BATCH_REJECTED


@pytest.mark.asyncio
async def test_tax1099_final_replies_map_as_before_and_keep_the_confirmation(monkeypatch):
    adapter = _tax1099(
        monkeypatch,
        {
            "confirmation_number": "TX-3",
            "results": [_entry("v1", "accepted"), _entry("v2", "rejected", error_code="tin")],
        },
    )
    partial = await adapter.submit_batch(tax_year=2026, forms=_two_forms(), idempotency_key="k")
    assert partial.status == BATCH_PARTIAL
    assert partial.confirmation_number == "TX-3"
    assert (partial.accepted_count, partial.rejected_count) == (1, 1)
    assert [f.reason_code for f in partial.forms] == [None, "tin"]

    adapter = _tax1099(
        monkeypatch,
        {
            "confirmation_number": "TX-4",
            "results": [_entry("v1", "accepted"), _entry("v2", "Accepted")],
        },
    )
    accepted = await adapter.submit_batch(tax_year=2026, forms=_two_forms(), idempotency_key="k")
    assert accepted.status == BATCH_ACCEPTED
    assert accepted.confirmation_number == "TX-4"


@pytest.mark.asyncio
async def test_tax1099_sends_the_reference_it_is_given_and_never_an_empty_batch(monkeypatch):
    sent: list = []
    adapter = _tax1099(monkeypatch, {"status": "rejected"}, sent=sent)
    await adapter.submit_batch(tax_year=2026, forms=[_form()], idempotency_key="k:attempt-2")
    body, headers = sent[0]
    assert body["submission_reference"] == "k:attempt-2"
    assert headers["idempotency-key"] == "k:attempt-2"

    with pytest.raises(ValueError):
        await adapter.submit_batch(tax_year=2026, forms=[], idempotency_key="k")
    assert len(sent) == 1


def _batch(status, *, confirmation=None, accepted=0, forms=()):
    return FilingBatchResult(
        status=status,
        provider="x",
        confirmation_number=confirmation,
        tax_year=2026,
        submitted_count=2,
        accepted_count=accepted,
        rejected_count=0,
        forms=list(forms),
    )


@pytest.mark.parametrize(
    "result",
    [
        _batch("rejected", confirmation="C-1"),
        _batch("rejected", accepted=1),
        _batch("rejected", forms=[FilingFormResult("v1", "1099-NEC", accepted=True)]),
        _batch(
            "rejected",
            forms=[FilingFormResult("v1", "1099-NEC", accepted=False, pending=True)],
        ),
        _batch("REJECTED"),
        _batch("failed"),
        _batch(""),
    ],
)
def test_the_api_never_stores_rejected_for_a_result_that_may_have_filed(result):
    """The second line of defence: whatever status word an adapter returned, a
    result with a confirmation number, an accepted form or a form still open
    is stored in force, and so is a status this code does not define."""
    assert status_to_store(result) == BATCH_PENDING


def test_the_api_stores_a_clean_verdict_as_given():
    assert status_to_store(_batch("rejected")) == BATCH_REJECTED
    assert status_to_store(_batch("accepted", confirmation="C", accepted=2)) == BATCH_ACCEPTED
    assert status_to_store(_batch("partial", confirmation="C", accepted=1)) == BATCH_PARTIAL
    assert status_to_store(_batch("pending", confirmation="C")) == BATCH_PENDING
    assert BATCH_REJECTED not in IN_FORCE_STATUSES


# --- reading a pending batch's status (decisions §914) ----------------------

_SENT = [SentForm("v1", "1099-NEC"), SentForm("v2", "1099-NEC")]


def _answered(status, *forms, confirmation="C-1"):
    """An answer to a status read. ``forms``: FilingFormResult entries."""
    return FilingBatchResult(
        status=status,
        provider="mock",
        confirmation_number=confirmation,
        tax_year=2026,
        submitted_count=0,
        accepted_count=0,
        rejected_count=0,
        forms=list(forms),
        reason_code=None,
    )


def _one(vendor, accepted, *, form_type="1099-NEC", pending=False):
    return FilingFormResult(vendor, form_type, accepted=accepted, reason_code=None, pending=pending)


def _final(answer, sent=None):
    return final_answer(answer, confirmation_number="C-1", sent=_SENT if sent is None else sent)


@pytest.mark.parametrize(
    ("answer", "status", "accepted", "rejected"),
    [
        (_answered("accepted", _one("v1", True), _one("v2", True)), BATCH_ACCEPTED, 2, 0),
        (_answered("partial", _one("v1", True), _one("v2", False)), BATCH_PARTIAL, 1, 1),
        # Refused as a whole: the stored confirmation number was its receipt.
        (_answered("rejected"), BATCH_REJECTED, 0, 2),
        (_answered("rejected", _one("v1", False), _one("v2", False)), BATCH_REJECTED, 0, 2),
    ],
)
def test_an_explicit_answer_for_every_form_is_final(answer, status, accepted, rejected):
    outcome = _final(answer)
    assert outcome is not None
    assert (outcome.status, outcome.submitted_count) == (status, 2)
    # Counted from the forms, never copied from the partner's own totals.
    assert (outcome.accepted_count, outcome.rejected_count) == (accepted, rejected)
    assert outcome.confirmation_number == "C-1"


@pytest.mark.parametrize(
    "answer",
    [
        _answered("pending"),
        _answered("processing"),
        _answered(""),
        # The word alone, or an answer for some of the forms.
        _answered("accepted"),
        _answered("accepted", _one("v1", True)),
        _answered("partial", _one("v1", True)),
        _answered("rejected", _one("v1", False)),
        # A form still open.
        _answered("accepted", _one("v1", True), _one("v2", False, pending=True)),
        # The word and the forms disagree.
        _answered("accepted", _one("v1", True), _one("v2", False)),
        _answered("partial", _one("v1", True), _one("v2", True)),
        _answered("partial", _one("v1", False), _one("v2", False)),
        _answered("rejected", _one("v1", True), _one("v2", False)),
        # Not this batch: another confirmation, vendor or form; one form twice.
        _answered("rejected", confirmation="C-2"),
        _answered("accepted", _one("v1", True), _one("v3", True)),
        _answered("accepted", _one("v1", True), _one("v2", True, form_type="1099-MISC")),
        _answered("partial", _one("v1", True), _one("v1", False)),
    ],
)
def test_anything_short_of_a_final_answer_changes_nothing(answer):
    assert _final(answer) is None


def test_a_bare_rejection_does_not_undo_forms_the_partner_had_accepted():
    """`rejected` lets every form be sent again. After an acceptance it takes
    the partner's word on each form, not one word for the batch."""

    def _after_one_accepted(answer):
        return final_answer(answer, confirmation_number="C-1", sent=_SENT, accepted_before=1)

    assert _after_one_accepted(_answered("rejected")) is None
    each = _answered("rejected", _one("v1", False), _one("v2", False))
    assert _after_one_accepted(each).status == BATCH_REJECTED


def test_a_batch_whose_forms_are_not_on_record_is_never_settled():
    assert _final(_answered("rejected"), sent=[]) is None


def test_the_final_answer_names_our_vendor_and_form_not_the_partners_echo():
    outcome = _final(
        _answered("accepted", _one("V1", True, form_type=""), _one(" v2 ", True, form_type=""))
    )
    assert [(f.vendor_id, f.form_type) for f in outcome.forms] == [
        ("v1", "1099-NEC"),
        ("v2", "1099-NEC"),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("simulate", "expected"),
    [(None, "accepted"), ("partial", "partial"), ("rejected", "rejected"), ("pending", None)],
)
async def test_the_mock_answers_a_status_read(simulate, expected):
    adapter = get_tax_filing_adapter({"provider": "mock", "simulate_status": simulate})
    answer = await adapter.read_status(
        tax_year=2026, confirmation_number="C-1", submission_reference="k", forms=_SENT
    )
    outcome = _final(answer)
    assert (outcome.status if outcome else None) == expected


@pytest.mark.asyncio
async def test_tax1099_refuses_a_status_read_and_calls_nobody(monkeypatch):
    """No status endpoint could be confirmed, so none is guessed at, with a
    key configured or without."""

    def _no_client(*_args, **_kwargs):
        raise AssertionError("no request may be made to an unconfirmed endpoint")

    monkeypatch.setattr(httpx, "AsyncClient", _no_client)
    for config in ({"provider": "tax1099"}, {"provider": "tax1099", "api_key": "k"}):
        with pytest.raises(FilingStatusUnsupportedError):
            await get_tax_filing_adapter(config).read_status(
                tax_year=2026, confirmation_number="C-1", submission_reference="k", forms=_SENT
            )
