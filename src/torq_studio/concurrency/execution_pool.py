"""Bounded async execution pool tracking real overlap and cleanly propagating cancel."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

T = TypeVar("T")


class BoundedExecutionPool:
    """Executes coroutines concurrently up to ``max_workers`` without unbounded tasks."""

    def __init__(self, max_workers: int) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be at least 1.")
        self.max_workers = max_workers
        self._semaphore = asyncio.Semaphore(max_workers)
        self._lock = asyncio.Lock()
        self.active_count = 0
        self.peak_observed = 0

    async def run_batch(
        self,
        callables: list[Callable[[], Awaitable[T]]],
        *,
        timeout_seconds: float | None = None,
    ) -> list[T | BaseException]:
        """Execute all ``callables`` bounded by ``max_workers`` and return positional results."""
        if not callables:
            return []

        async def _guarded(fn: Callable[[], Awaitable[T]]) -> T:
            async with self._semaphore:
                async with self._lock:
                    self.active_count += 1
                    self.peak_observed = max(self.peak_observed, self.active_count)
                try:
                    if timeout_seconds is not None:
                        return await asyncio.wait_for(fn(), timeout=timeout_seconds)
                    return await fn()
                finally:
                    async with self._lock:
                        self.active_count = max(0, self.active_count - 1)

        tasks = [asyncio.create_task(_guarded(fn)) for fn in callables]
        try:
            return await asyncio.gather(*tasks, return_exceptions=True)
        except asyncio.CancelledError:
            for t in tasks:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise


__all__ = ["BoundedExecutionPool"]
