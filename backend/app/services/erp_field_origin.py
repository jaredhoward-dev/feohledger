"""Where a synced record's values came from: ``erp_origin`` on ``vendors``,
``gl_accounts`` and ``purchase_orders`` (docs/decisions.md §1040).

An ERP sync writes its values over ours, and nothing used to say which value a
person typed and which the ERP supplied. Deleting one company's data after a
disconnect (``services/erp_data_deletion``) needs exactly that, per field::

    {
      "created": ["quickbooks_online:123"],   # companies whose sync made the row
      "fields": {
        "name": {"realms": ["quickbooks_online:123"], "digest": "…", "prior": "Acme"}
      },
      "unknown": true                          # linked before this was recorded
    }

* ``digest`` is of the value the sync wrote, so a value a person has changed
  since is recognisably theirs without keeping a second copy of the ERP's.
* ``prior`` is the value the sync replaced, when a person or a bill supplied
  it: what a deletion puts back. One ERP value replacing another carries the
  prior along, so no company's value is ever kept as a prior.
* ``realms`` lists every company whose sync supplied this same value: deleting
  one company's data leaves a value another still supplies.
* A value equal to one a person had already typed is the person's: no entry.

Only a pull that names a company is recorded (``erp_link_realm``); the ``mock``
adapter's fixtures are nobody's data. Rows that were linked before the record
existed carry ``unknown`` (migration 0211) and are reported, never guessed.

Pure: these functions change the row and nothing else. The caller flushes.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

#: The columns an ERP sync writes on each record.
VENDOR_FIELDS = ("name", "code", "email", "phone", "address", "payment_terms", "tax_id")
GL_ACCOUNT_FIELDS = ("code", "name", "account_type", "parent_code")
PO_FIELDS = ("po_number", "expected_delivery_date")

#: ``erp_origin.unknown``: linked to an ERP before provenance was recorded.
UNKNOWN_KEY = "unknown"
#: ``erp_origin.deletion``: the finished deletion that left this unknown row.
DELETION_KEY = "deletion"
#: ``erp_origin.lines``: companies whose sync wrote this PO's line text.
LINES_KEY = "lines"


def _stored(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if isinstance(value, date) else str(value)


def digest(value: Any) -> str:
    return hashlib.sha256((_stored(value) or "").encode()).hexdigest()


def _copy(row: Any) -> dict:
    origin = dict(row.erp_origin or {})
    origin["fields"] = {k: dict(v) for k, v in (origin.get("fields") or {}).items()}
    return origin


def _with(realms: list[str] | None, realm: str) -> list[str]:
    return sorted({*(realms or []), realm})


def record_created(row: Any, realm: str | None, fields: tuple[str, ...]) -> None:
    """``row`` was just built by a sync of ``realm``: every value it holds in
    ``fields`` is that company's."""
    if realm is None:
        return
    row.erp_origin = {
        "created": [realm],
        "fields": {
            name: {"realms": [realm], "digest": digest(getattr(row, name)), "prior": None}
            for name in fields
            if getattr(row, name) is not None
        },
    }


def record_write(row: Any, realm: str | None, values: Mapping[str, Any]) -> None:
    """A sync of ``realm`` is ABOUT to write ``values`` onto ``row``. Call it
    before the write: it reads what is there now. ``None`` values are skipped,
    as the syncs skip them."""
    if realm is None:
        return
    origin = _copy(row)
    changed = False
    for name, value in values.items():
        if value is None:
            continue
        current = getattr(row, name)
        entry = origin["fields"].get(name)
        synced = entry is not None and entry["digest"] == digest(current)
        if value == current:
            if not synced:
                continue  # a person already had this value: it stays theirs
            realms = _with(entry["realms"], realm)
            if realms == entry["realms"]:
                continue
            origin["fields"][name] = {**entry, "realms": realms}
        else:
            origin["fields"][name] = {
                "realms": [realm],
                "digest": digest(value),
                "prior": entry["prior"] if synced else _stored(current),
            }
        changed = True
    if changed:
        row.erp_origin = origin


def record_lines(po: Any, realm: str | None) -> None:
    """A sync of ``realm`` wrote this PO's lines."""
    if realm is None:
        return
    origin = _copy(po)
    origin[LINES_KEY] = [realm]
    po.erp_origin = origin


@dataclass
class Removal:
    """What removing one company's values from a row comes to."""

    #: field → the value to put back (None: nobody supplied one).
    restore: dict[str, str | None]
    #: The origin to store, or None when nothing is left to say.
    origin: dict | None
    #: The row exists only because this company's sync made it, and no person
    #: has changed any of its synced values.
    wholly_synced: bool


def plan_removal(
    row: Any, realm: str, fields: tuple[str, ...], *, assume_synced: bool = False
) -> Removal:
    """What deleting ``realm``'s data does to ``row``. Changes nothing.

    ``assume_synced``: an administrator asked for records of unknown origin to
    go too, so on a row marked ``unknown`` every value with no record of its
    own is treated as the company's."""
    origin = _copy(row)
    guess = assume_synced and bool(origin.get(UNKNOWN_KEY))
    restore: dict[str, str | None] = {}
    theirs = True
    for name in fields:
        current = getattr(row, name)
        entry = origin["fields"].get(name)
        if entry is None:
            if current is not None:
                if guess:
                    restore[name] = None
                else:
                    theirs = False
            continue
        if entry["digest"] != digest(current):
            # Changed by a person since: theirs. The record of it is not needed.
            if realm in entry["realms"]:
                del origin["fields"][name]
            if current is not None:
                theirs = False
            continue
        others = [r for r in entry["realms"] if r != realm]
        if others:
            origin["fields"][name] = {**entry, "realms": others}
            theirs = False
            continue
        # On an unknown row the prior may itself be an ERP value.
        restore[name] = None if guess else entry["prior"]
        if restore[name] is not None:
            theirs = False
        del origin["fields"][name]
    created = origin.pop("created", None) or []
    left = [r for r in created if r != realm]
    if left:
        origin["created"] = left
    if origin.get(LINES_KEY) == [realm] or guess:
        origin.pop(LINES_KEY, None)
    if guess:
        origin.pop(UNKNOWN_KEY, None)
        origin.pop(DELETION_KEY, None)
    if not origin["fields"]:
        del origin["fields"]
    return Removal(
        restore=restore,
        origin=origin or None,
        wholly_synced=theirs and (created == [realm] or (guess and not left)),
    )


def replaced_values(row: Any, fields: tuple[str, ...]) -> dict[str, str]:
    """The values in ``fields`` a sync replaced and that are kept to go back
    to: personal data still held, so a data-subject export carries them."""
    entries = (row.erp_origin or {}).get("fields") or {}
    return {n: entries[n]["prior"] for n in fields if (entries.get(n) or {}).get("prior")}


def forget_values(row: Any, fields: tuple[str, ...]) -> None:
    """Drop what is recorded about ``fields`` (an erasure cleared them): a
    prior is a second copy of the value being erased."""
    if not (row.erp_origin or {}).get("fields"):
        return
    origin = _copy(row)
    for name in fields:
        origin["fields"].pop(name, None)
    row.erp_origin = origin
