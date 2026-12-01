"""Stand-ins for the parts of ``AsyncSession`` a hand-built mock session lacks.

``AsyncSession.begin_nested()`` is a synchronous call returning an
``AsyncSessionTransaction``, which the app uses both ways: awaited
(``sp = await db.begin_nested()`` then ``sp.commit()`` / ``sp.rollback()``,
the payment-run dispatch) and as an async context manager
(``async with db.begin_nested():``, the discount capture). A bare
``AsyncMock`` answers the call with a coroutine, which supports only the
first. ``FakeSavepoint`` supports both, as the real object does.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock


class FakeSavepoint:
    """An ``AsyncSessionTransaction`` double: awaitable and an async CM."""

    def __init__(self) -> None:
        self.commit = AsyncMock()
        self.rollback = AsyncMock()

    def __await__(self):
        async def _self():
            return self

        return _self().__await__()

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if exc_type is not None:
            await self.rollback()
        else:
            await self.commit()
        return False


def begin_nested_double() -> MagicMock:
    """A ``begin_nested`` attribute: a sync call returning a fresh savepoint."""
    return MagicMock(side_effect=lambda: FakeSavepoint())
