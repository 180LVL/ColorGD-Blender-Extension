"""Job runner for numpy work (scopes, thumbnails, CPU preview, analysis).

Blender Extensions edition: jobs run on Blender's main thread, from the
add-on's timer (``poll_results``), a few at a time so the interface keeps
redrawing between them.  Submitting a job with an existing key replaces the
queued job with that key, so the latest request always wins.  The interface
matches the full edition's job runner.
"""
from __future__ import annotations

import time
import traceback
from collections import OrderedDict
from typing import Any, Callable, Optional, Tuple

from .logging import get_logger

log = get_logger(__name__)

# time spent on jobs per timer tick; one job always runs, even a longer one
BUDGET_S = 0.03


class JobRunner:
    def __init__(self, workers: int = 2):
        self._pending: "OrderedDict[str, Tuple[Callable[[], Any], Optional[Callable[[Any], None]]]]" = OrderedDict()
        self._running: Optional[str] = None
        self._stop = False

    def submit(self, key: str, fn: Callable[[], Any], on_done: Optional[Callable[[Any], None]] = None) -> None:
        if self._stop:
            return
        self._pending.pop(key, None)
        self._pending[key] = (fn, on_done)

    def busy(self, key: Optional[str] = None) -> bool:
        if key is None:
            return bool(self._pending) or self._running is not None
        return key in self._pending or key == self._running

    def poll_results(self, budget_s: float = BUDGET_S) -> int:
        """Run queued jobs (oldest first) for about ``budget_s`` seconds; returns how many ran."""
        n = 0
        t0 = time.perf_counter()
        while self._pending and not self._stop:
            if n and time.perf_counter() - t0 >= budget_s:
                break
            key, (fn, cb) = self._pending.popitem(last=False)
            self._running = key
            try:
                res = fn()
            except Exception:
                log.error("job %s failed:\n%s", key, traceback.format_exc())
                continue
            finally:
                self._running = None
            n += 1
            if cb is not None:
                try:
                    cb(res)
                except Exception:
                    log.error("job callback %s failed:\n%s", key, traceback.format_exc())
        return n

    def shutdown(self) -> None:
        self._stop = True
        self._pending.clear()
