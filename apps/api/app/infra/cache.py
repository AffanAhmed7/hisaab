"""Small async TTL cache (in-process LRU). Used to avoid paying for the same LLM extraction twice
when a user re-uploads the same bill. A Redis adapter can implement the same protocol."""

from __future__ import annotations

import time
from collections import OrderedDict
from typing import Protocol


class Cache(Protocol):
    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, value: str) -> None: ...


class TTLCache:
    def __init__(self, ttl_s: float, max_items: int = 1024) -> None:
        self.ttl_s = ttl_s
        self.max_items = max_items
        self._items: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self.hits = 0
        self.misses = 0

    async def get(self, key: str) -> str | None:
        item = self._items.get(key)
        if item is None or item[0] <= time.monotonic():  # expired *at* the deadline
            self._items.pop(key, None)
            self.misses += 1
            return None
        self._items.move_to_end(key)
        self.hits += 1
        return item[1]

    async def set(self, key: str, value: str) -> None:
        self._items[key] = (time.monotonic() + self.ttl_s, value)
        self._items.move_to_end(key)
        while len(self._items) > self.max_items:
            self._items.popitem(last=False)
