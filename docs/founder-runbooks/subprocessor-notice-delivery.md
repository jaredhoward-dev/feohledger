# Sub-processor notices the sweep could not deliver

**When you need this**: when the API log shows
`[subprocessor-notices] NEEDS ATTENTION`, when `GET /api/health/sweeps` reports
`subprocessor-notices` with `attention_counters` (and the aggregate
`degraded`), or after you publish a `notice=True` change-log entry. Reasoning:
`docs/decisions.md` §321 and §594.

`/legal/dpa` § 8 promises each customer **at least 30 days' notice** before a
new sub-processor begins processing its data, emailed to its organisation's
active administrators. An organisation can also record a privacy contact, who is
told as well as the administrators, never instead (decisions §950). The `subprocessor-notices` sweep sends it on its own. Two
cases it cannot finish, and only you can:

| Counter | What happened | Who you send it to |
|---|---|---|
| `organizations_without_admin` | The organisation has no active administrator, so nobody was emailed. It stays owed and is re-counted every tick. | The organisation's contract contact (the person who signed the order form or DPA, from your own records). |
| `partial_deliveries_unresolved` | The notice went out, but the email provider refused some administrators, or the privacy contact. The sweep never re-sends (the others would get it twice). | Whoever was missed (`list` says when the privacy contact was not reached), or the contract contact if you cannot tell which. |

Both counters stay non-zero, and the alert keeps repeating, until you record
the delivery (step 4). Nothing clears them on its own.

## The 30-day clock

The clock runs from the entry's `published_on` to its `effective_on`
(`backend/app/services/subprocessor_changelog.py`); `list` prints the effective
date. The customer's 30 days start when **your** email reaches them, not when
the entry was published, so act the same day the alert fires:

- **More than 30 days before `effective_on`**: send it today and record it.
  The record says `late: false`.
- **Fewer than 30 days left**: still send it today and record it; the record
  says `late: true` and `notice_days` shows how many days the customer got.
  Before `effective_on`, decide with counsel whether the new sub-processor
  waits for this customer until 30 days after your email. The DPA allows a
  shorter notice only for its urgent security or availability case (§ 8 item 4),
  and only when the entry states that reason.

## 1. Find the organisations

On the VM (`aws ssm start-session --target <app_instance_id> --profile feohledger`,
then `cd` into the deploy directory):

```bash
docker compose -f compose.prod.yml exec -T api python scripts/subprocessor_notices.py list
```

It prints ids and counts only:

- `<entry>  organisation <id>  no active administrator`: the first case.
- `<entry>  organisation <id>  sent <date> to N, M recipient(s) not reached`:
  the second case, until you record the resend. `(privacy contact not reached)`
  after it means a privacy contact is on record and the ledger does not show it
  was reached; it is also printed when the contact was recorded after the send,
  or is an administrator's own address. Resending there is harmless.

`GET /api/health/sweeps` (signed in as an administrator) shows which counters
are non-zero, but by name only. The values are in the API log line.

## 2. Find the addresses

The ledger holds no email addresses, on purpose. Look up the organisation by id
in the control-plane database (`organizations`, then its `users` with the
system `admin` role; the privacy contact is `organizations.settings`,
`privacy_contact.email`) or in your contract records. A refused address is usually
a typo or a mailbox that no longer exists: check the email provider's
suppression list for that address before resending to it, and use the contract
contact if it bounces again.

## 3. Send it by hand

Send it from the privacy address. Paste the change-log entry as published at
`/legal/sub-processors#change-log` (what changes, the effective date, and the
reason if the entry is urgent), plus the objection route from DPA § 8: object
in writing to the privacy address within 30 days. Keep the sent email; it is
your evidence of when the notice reached them.

## 4. Record it

```bash
docker compose -f compose.prod.yml exec -T api python scripts/subprocessor_notices.py record <entry> <organisation-id> --channel missed-administrators --by "<your name>"
```

Use `--channel privacy-contact` if you resent it to the privacy contact,
`--channel contract-contact` if you sent it to the contract contact, and
`--sent-on YYYY-MM-DD` if you sent it on an earlier day than today.

This writes a `privacy.subprocessor_notice_delivered_by_hand` row to the
organisation's own audit trail (the channel, your name, the date sent,
`notice_days` and `late`; never the address). For an organisation with no
administrator it also writes the ledger row as sent with no recipients, and the
ordinary `privacy.subprocessor_notice_sent` audit row, so the sweep stops owing
it. Running it twice records nothing new.

It is refused (exit 2) when there is nothing to record: an organisation that
now has an active administrator (the sweep emails them on its next tick, so
wait an hour and run `list` again), an organisation with no administrator told
only at its privacy contact (send it to the contract contact too, and record
that), a notice that reached everyone, an unknown
entry, or a date in the future.

## 5. Confirm

Run `list` again: the organisation is gone from it. On the sweep's next tick
(hourly) the counter drops, and `attention_counters` on `GET /api/health/sweeps`
empties once nothing is left.
