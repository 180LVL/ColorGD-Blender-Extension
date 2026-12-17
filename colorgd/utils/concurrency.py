"""Locks, events and parallel maps used by ColorGD, in one place.

This is the full edition: real threads.  The Blender Extensions edition
(``store_edition/``) replaces this module with a single-threaded one of the
same interface, so no other module imports ``threading`` or
``concurrent.futures`` directly.
"""
from __future__ import annotations

import os
import threading
from typing import Callable, Iterable, List, TypeVar

T = TypeVar("T")
R = TypeVar("R")

THREADED = True

Lock = threading.Lock
Event = threading.Event


def worker_count(limit: int = 8) -> int:
    return max(1, min(int(limit), os.cpu_count() or 1))


def parallel_map(fn: Callable[[T], R], items: Iterable[T]) -> List[R]:
    """``list(map(fn, items))``, spread over a thread pool (numpy releases the GIL)."""
    items = list(items)
    if len(items) <= 1:
        return [fn(x) for x in items]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(len(items)) as ex:
        return list(ex.map(fn, items))
