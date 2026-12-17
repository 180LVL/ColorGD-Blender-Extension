"""Locks, events and maps, single-threaded (Blender Extensions edition).

Everything in this edition runs on Blender's main thread, so a lock never has
to wait and a "parallel" map is an ordinary loop.  The interface matches the
full edition's module of the same name.
"""
from __future__ import annotations

from typing import Callable, Iterable, List, TypeVar

T = TypeVar("T")
R = TypeVar("R")

THREADED = False


class Lock:
    """A lock nobody else can hold: entering never waits."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        return True

    def release(self) -> None:
        pass


class Event:
    def __init__(self):
        self._flag = False

    def set(self) -> None:
        self._flag = True

    def clear(self) -> None:
        self._flag = False

    def is_set(self) -> bool:
        return self._flag


def worker_count(limit: int = 8) -> int:
    return 1


def parallel_map(fn: Callable[[T], R], items: Iterable[T]) -> List[R]:
    return [fn(x) for x in items]
