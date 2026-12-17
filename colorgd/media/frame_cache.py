"""Thread-safe LRU cache for decoded frames with a memory budget."""
from __future__ import annotations

from collections import OrderedDict
from typing import Hashable, Optional

import numpy as np

from ..utils.concurrency import Lock


class FrameCache:
    def __init__(self, budget_mb: int = 1024):
        self.budget = int(budget_mb) * 1024 * 1024
        self._data: "OrderedDict[Hashable, np.ndarray]" = OrderedDict()
        self._bytes = 0
        self._lock = Lock()

    def set_budget(self, budget_mb: int) -> None:
        with self._lock:
            self.budget = int(budget_mb) * 1024 * 1024
            self._evict()

    def get(self, key: Hashable) -> Optional[np.ndarray]:
        with self._lock:
            arr = self._data.get(key)
            if arr is not None:
                self._data.move_to_end(key)
            return arr

    def keys(self):
        with self._lock:
            return list(self._data.keys())

    def __contains__(self, key: Hashable) -> bool:
        with self._lock:
            return key in self._data

    def put(self, key: Hashable, arr: np.ndarray) -> None:
        with self._lock:
            old = self._data.pop(key, None)
            if old is not None:
                self._bytes -= old.nbytes
            self._data[key] = arr
            self._bytes += arr.nbytes
            self._evict()

    def _evict(self) -> None:
        while self._bytes > self.budget and len(self._data) > 1:
            _k, v = self._data.popitem(last=False)
            self._bytes -= v.nbytes

    def drop_where(self, pred) -> None:
        with self._lock:
            for k in [k for k in self._data if pred(k)]:
                self._bytes -= self._data.pop(k).nbytes

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self._bytes = 0

    @property
    def used_mb(self) -> float:
        return self._bytes / (1024.0 * 1024.0)

    def __len__(self) -> int:
        return len(self._data)


GLOBAL_CACHE = FrameCache(1024)
