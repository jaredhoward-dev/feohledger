"""A person's data export lists the privacy requests about them (decisions §879).

``data_subject_requests`` rows are records about the subject: what was asked,
when, how it ended, and an extension with the reason they are owed (GDPR
Art. 12(3)). These tests seed the table directly, one row per case the table
can hold, and read them back through the inline export and the complete
download, for each subject kind.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime

import pytest

from app.models.data_subject_request import DataSubjectRequest
from app.services import privacy_export
from app.services.privacy_export import PRIVACY_REQUEST_NOTE_WITHHELD
from tests.test_privacy import _assert_record_counts_cover, _seed_vendor_with_records

ENTRY_KEYS = {
    "id",
    "request",
    "status",
    "requested_at",
    "requested_in_app_by_subject",
    "answered_at",
    "answer_due",
    "held_by",
    "extension",
    "note",
}

STAFF = uuid.uuid4()
EXTENDER = uuid.uuid4()


def _row(org_id, subject_type: str, subject_id, **values) -> DataSubjectRequest:
    return DataSubjectRequest(
        **{
            "id": uuid.uuid4(),
            "organization_id": org_id,
            "request_type": "erasure",
            "subject_type": subject_type,
            "subject_id": subject_id,
            "status": "completed",
            "requested_by": STAFF,
            "completed_at": datetime(2026, 3, 9, 8, 30, tzinfo=UTC),
            "created_at": datetime(2026, 3, 9, 8, 0, tzinfo=UTC),
            **values,
        }
    )


async def _add(realdb, key: str, *rows: DataSubjectRequest) -> list[str]:
    async with realdb.sessionmaker(key)() as s:
        s.add_all(rows)
        await s.commit()
    return [str(r.id) for r in rows]


async def _export(realdb, key: str, subject_type: str, identifier: str) -> tuple[dict, dict]:
    """The inline response and the complete download, both parsed."""
    async with realdb.client(key=key, role="admin") as c:
        resp = await c.post(
            "/api/privacy/dsar", json={"subject_type": subject_type, "identifier": identifier}
        )
        assert resp.status_code == 200, resp.text
        full = await c.get(resp.json()["full_bundle_url"])
        assert full.status_code == 200, full.text
    return resp.json(), full.json()


async def _subject(realdb, kind: str) -> tuple[uuid.UUID, str]:
    """A subject of ``kind`` in workspace a: its id and how to address it."""
    info = realdb.info("a")
    if kind == "user":
        clerk = info.users["ap_clerk"]
        return clerk, str(clerk)
    vendor_id, portal_id, _ = await _seed_vendor_with_records(realdb.sessionmaker("a"), info.org_id)
    if kind == "vendor_user":
        return portal_id, "portal@acmesupplies.test"
    return vendor_id, str(vendor_id)


@pytest.mark.parametrize("kind", ["user", "vendor_user", "vendor_contact"])
async def test_every_subject_kind_lists_its_requests_the_same_inline_and_streamed(realdb, kind):
    subject_id, identifier = await _subject(realdb, kind)
    org_id = realdb.info("a").org_id
    other_kind = "vendor_user" if kind == "vendor_contact" else "vendor_contact"
    (mine,) = await _add(realdb, "a", _row(org_id, kind, subject_id, note="ticket 4471, J. Staff"))
    # Not theirs: someone else's request, and the same id under another kind.
    strangers = await _add(
        realdb,
        "a",
        _row(org_id, kind, uuid.uuid4()),
        _row(org_id, other_kind, subject_id),
        _row(org_id, kind, None, status="failed"),
    )

    inline, full = await _export(realdb, "a", kind, identifier)
    section = inline["data"]["privacy_requests"]

    # The export in hand is one of the requests, recorded as what it is, and
    # the download made from it lists exactly what the inline view did.
    assert [e["id"] for e in section["items"]] == [inline["request_id"], mine]
    assert full["data"]["privacy_requests"] == section
    assert inline["record_counts"]["privacy_requests"] == 2
    assert full["record_counts"]["privacy_requests"] == 2
    _assert_record_counts_cover(inline)
    _assert_record_counts_cover(full)

    this_export, erasure = section["items"]
    assert set(this_export) == set(erasure) == ENTRY_KEYS
    assert (this_export["request"], this_export["status"]) == ("dsar_export", "completed")
    assert this_export["requested_at"] == this_export["answered_at"] == inline["generated_at"]
    assert this_export["note"] is None
    assert erasure == {
        "id": mine,
        "request": "erasure",
        "status": "completed",
        "requested_at": "2026-03-09T08:00:00+00:00",
        "requested_in_app_by_subject": False,
        "answered_at": "2026-03-09T08:30:00+00:00",
        "answer_due": None,
        "held_by": None,
        "extension": None,
        "note": PRIVACY_REQUEST_NOTE_WITHHELD,
    }

    text = json.dumps(inline) + json.dumps(full)
    for absent in (*strangers, str(STAFF), "ticket 4471", "J. Staff"):
        assert absent not in text, absent


async def test_a_waiting_request_carries_its_date_and_extension_but_no_staff(realdb):
    """The reason is owed to the person; who recorded it is not theirs."""
    subject_id, identifier = await _subject(realdb, "user")
    org_id = realdb.info("a").org_id
    ids = await _add(
        realdb,
        "a",
        # Their own request, extended and emailed.
        _row(
            org_id,
            "user",
            subject_id,
            requested_by=subject_id,
            status="deferred",
            completed_at=None,
            created_at=datetime(2026, 5, 31, 9, 0, tzinfo=UTC),
            record_counts={"held_by": {"open_invoices": 2}},
            extended_due=date(2026, 8, 30),
            extension_reason="The year-end audit is still open.",
            extended_at=datetime(2026, 6, 2, 9, 0, tzinfo=UTC),
            extended_by=EXTENDER,
            extension_emailed_at=datetime(2026, 6, 2, 9, 1, tzinfo=UTC),
        ),
        # The workspace's own, not extended: one month from receipt.
        _row(
            org_id,
            "user",
            subject_id,
            status="deferred",
            completed_at=None,
            created_at=datetime(2026, 1, 31, 9, 0, tzinfo=UTC),
            record_counts={"held_by": {"open_receiving": 1}},
        ),
        # Answered since: the dates stay, the reason was cleared on closing.
        _row(
            org_id,
            "user",
            subject_id,
            status="superseded",
            created_at=datetime(2025, 11, 1, 9, 0, tzinfo=UTC),
            completed_at=datetime(2025, 12, 20, 9, 0, tzinfo=UTC),
            extended_due=date(2026, 1, 15),
            extended_at=datetime(2025, 11, 5, 9, 0, tzinfo=UTC),
            extended_by=EXTENDER,
        ),
    )

    inline, full = await _export(realdb, "a", "user", identifier)
    assert full["data"]["privacy_requests"] == inline["data"]["privacy_requests"]
    by_id = {e["id"]: e for e in inline["data"]["privacy_requests"]["items"]}
    own, workspace, closed = (by_id[i] for i in ids)

    assert own["requested_in_app_by_subject"] is True
    assert own["answered_at"] is None
    assert own["answer_due"] == "2026-08-30"
    assert own["held_by"] == {"open_invoices": 2}
    assert own["extension"] == {
        "due": "2026-08-30",
        "reason": "The year-end audit is still open.",
        "recorded_at": "2026-06-02T09:00:00+00:00",
        "emailed_at": "2026-06-02T09:01:00+00:00",
    }
    assert workspace["requested_in_app_by_subject"] is False
    assert workspace["answer_due"] == "2026-02-28"
    assert workspace["extension"] is None
    # Nothing is due on a request already answered.
    assert closed["answer_due"] is None
    assert closed["answered_at"] == "2025-12-20T09:00:00+00:00"
    assert closed["extension"] == {
        "due": "2026-01-15",
        "reason": None,
        "recorded_at": "2025-11-05T09:00:00+00:00",
        "emailed_at": None,
    }
    text = json.dumps(inline) + json.dumps(full)
    assert str(EXTENDER) not in text and str(STAFF) not in text


async def test_a_note_on_the_persons_own_request_is_returned_as_written(realdb):
    """Nobody on the staff wrote it, so nothing is withheld."""
    subject_id, identifier = await _subject(realdb, "user")
    org_id = realdb.info("a").org_id
    note = "Requested by the person themselves (account deleted)."
    await _add(realdb, "a", _row(org_id, "user", subject_id, requested_by=subject_id, note=note))
    inline, _ = await _export(realdb, "a", "user", identifier)
    assert [e["note"] for e in inline["data"]["privacy_requests"]["items"]] == [None, note]


async def test_an_unmasked_export_marks_its_justification_and_does_not_quote_it(realdb):
    """The justification is staff's, kept on the request row that export
    writes, and the export itself reads that row back."""
    subject_id, identifier = await _subject(realdb, "vendor_contact")
    org_id = realdb.info("a").org_id
    note = "unmasked banking disclosure: suspected redirect, ref 88"
    await _add(
        realdb,
        "a",
        _row(org_id, "vendor_contact", subject_id, request_type="dsar_export", note=note),
    )
    inline, full = await _export(realdb, "a", "vendor_contact", identifier)
    for body in (inline, full):
        assert "suspected redirect" not in json.dumps(body)
        assert body["data"]["privacy_requests"]["items"][1]["note"] == PRIVACY_REQUEST_NOTE_WITHHELD


async def test_requests_past_the_cap_say_so_and_the_download_has_them_all(realdb, monkeypatch):
    monkeypatch.setattr(privacy_export, "MAX_EXPORT_ROWS", 1)
    subject_id, identifier = await _subject(realdb, "user")
    org_id = realdb.info("a").org_id
    await _add(realdb, "a", *[_row(org_id, "user", subject_id) for _ in range(2)])

    inline, full = await _export(realdb, "a", "user", identifier)
    section = inline["data"]["privacy_requests"]
    assert (section["total"], section["returned"], section["truncated"]) == (3, 1, True)
    assert "privacy_requests" in inline["truncated_sections"]
    assert inline["complete"] is False
    assert inline["record_counts"]["privacy_requests"] == 3
    whole = full["data"]["privacy_requests"]
    assert (whole["total"], whole["returned"], whole["truncated"]) == (3, 3, False)


async def test_a_refused_export_leaves_no_request_row(realdb):
    """The row is written before the bundle is read, in the same transaction:
    an export that is not produced must not leave one behind."""
    from sqlalchemy import func, select

    from app.services.privacy_export import SubjectNotFound

    subject_id, identifier = await _subject(realdb, "vendor_contact")

    async def gone(**_kw):
        raise SubjectNotFound("deleted since")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("app.api.privacy.build_dsar_bundle", gone)
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/privacy/dsar",
                json={"subject_type": "vendor_contact", "identifier": identifier},
            )
    assert resp.status_code == 404
    async with realdb.sessionmaker("a")() as s:
        assert (
            await s.execute(
                select(func.count())
                .select_from(DataSubjectRequest)
                .where(DataSubjectRequest.subject_id == subject_id)
            )
        ).scalar_one() == 0


async def test_an_erased_person_and_an_erased_portal_login_still_list_theirs(realdb):
    """After an erasure the subject resolves as every other section does: an
    employee by account id, a portal login by its tombstone address."""
    org_id = realdb.info("a").org_id
    # A former member the workspace knows only by its own request history.
    gone = uuid.uuid4()
    (theirs,) = await _add(realdb, "a", _row(org_id, "user", gone))
    inline, full = await _export(realdb, "a", "user", str(gone))
    assert inline["data"]["profile"]["former_member"] is True
    assert [e["id"] for e in inline["data"]["privacy_requests"]["items"]] == [
        inline["request_id"],
        theirs,
    ]
    assert full["data"]["privacy_requests"] == inline["data"]["privacy_requests"]

    from app.models.vendor_user import VendorUser

    portal_id, address = await _subject(realdb, "vendor_user")
    async with realdb.client(key="a", role="admin") as c:
        erased = await c.post(
            "/api/privacy/erasure",
            json={"subject_type": "vendor_user", "identifier": address, "confirm": True},
        )
        assert erased.status_code == 200, erased.text
    async with realdb.sessionmaker("a")() as s:
        tombstone = (await s.get(VendorUser, portal_id)).email
    inline, _ = await _export(realdb, "a", "vendor_user", tombstone)
    entries = inline["data"]["privacy_requests"]["items"]
    assert [e["id"] for e in entries] == [inline["request_id"], erased.json()["request_id"]]
    assert address not in json.dumps(inline)
