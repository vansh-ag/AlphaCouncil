"""Small, bounded process-local cache with duplicate-load suppression."""

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from time import monotonic
from typing import Generic, TypeVar

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")


class TTLCache(Generic[K, V]):
    def __init__(self, max_entries: int, ttl: int) -> None:
        self.ttl = ttl
        self.max_entries = max_entries
        self._entries: OrderedDict[K, tuple[float, V]] = OrderedDict()
        self._locks = [asyncio.Lock() for _ in range(16)]

    def get(self, key: K, *, max_age: int | None = None) -> V | None:
        entry = self._entries.get(key)
        if entry is None or monotonic() - entry[0] >= (self.ttl if max_age is None else max_age):
            return None
        self._entries.move_to_end(key)
        return entry[1]

    def put(self, key: K, value: V) -> None:
        self._entries[key] = (monotonic(), value)
        self._entries.move_to_end(key)
        if len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)

    def discard(self, key: K) -> None:
        self._entries.pop(key, None)

    async def load(
        self,
        key: K,
        fetch: Callable[[], Awaitable[V]],
        *,
        cache_if: Callable[[V], bool] | None = None,
    ) -> tuple[V, bool]:
        cached = self.get(key)
        if cached is not None:
            return cached, True
        async with self._locks[hash(key) % len(self._locks)]:
            cached = self.get(key)
            if cached is not None:
                return cached, True
            result = await fetch()
            if cache_if is None or cache_if(result):
                self.put(key, result)
            return result, False
