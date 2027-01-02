"""Make "can this index serve this query?" independent of the rest of the server.

A test that EXPLAINs a query with ``enable_seqscan = off`` and looks for an
index in the plan assumes the planner may consider every valid index. It may
not. When Postgres builds an index over a table holding a *broken HOT chain* (a
row updated without touching an indexed column, whose old version some
transaction might still see), it sets ``pg_index.indcheckxmin``. The planner
then ignores that index, however plans are costed, until every transaction
older than the build has finished. The plan is a Seq Scan at cost 10000000000
although the index exists, is valid and fits the query.

The suite supplies both halves:

* the migration round-trip tests drop and recreate indexes on tables whose
  earlier rows were updated, then DELETEd by the harness reset (dead versions
  stay in the heap until vacuumed);
* "older transaction" is judged across the whole server, not per database. Any
  open transaction that has written something counts, such as another pytest
  process's, in its own databases.

So the tests passed alone and failed beside other runs.
``test_a_transaction_in_another_database_cannot_hide_an_index``
(``tests/test_list_and_audit_indexes.py``) reproduces it on purpose.

Rebuilding the index does not help: REINDEX, or DROP and CREATE, meets the same
dead row versions. The table itself has to be rewritten.
"""

from __future__ import annotations

from sqlalchemy import text


async def rewrite_without_hot_chains(conn, table: str) -> None:
    """Rewrite ``table`` and its indexes inside the caller's open transaction.

    ``CLUSTER`` copies the rows into a new heap with no HOT chains and rebuilds
    every index the table has at that moment, which clears ``indcheckxmin``. It
    creates no index, so one that is missing stays missing. ``conn`` is an
    ``AsyncSession`` or ``AsyncConnection``; the caller must ROLL BACK, which
    puts the original heap and indexes back.
    """
    pkey = (
        await conn.execute(
            text(
                "SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE i.indrelid = to_regclass(:t) AND i.indisprimary"
            ),
            {"t": table},
        )
    ).scalar_one()
    await conn.execute(text(f'CLUSTER "{table}" USING "{pkey}"'))
