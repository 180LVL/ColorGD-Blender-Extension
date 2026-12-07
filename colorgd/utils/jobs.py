"""Background job runner for numpy work (scopes, thumbnails, CPU preview, analysis).

Jobs never touch ``bpy``.  Results are delivered on Blender's main thread by a
timer that the add-on registers (``poll_results``).  Submitting a job with an
existing key replaces a queued (not yet running) job with the same key, so the
latest request always wins.
"""
from __future__ import annotations

import threading
import traceback
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional, Tuple

from .logging import get_logger

log = get_logger(__name__)


class JobRunner:
    def __init__(self, workers: int = 2):
        self._pending: "OrderedDict[str, Tuple[Callable[[], Any], Optional[Callable[[Any], None]]]]" = OrderedDict()
        self._done: List[Tuple[str, Any, Optional[Callable[[Any], None]], Optional[str]]] = []
        self._cv = threading.Condition()
        self._running: Dict[str, int] = {}
        self._stop = False
        self._threads = [threading.Thread(target=self._loop, name="ColorGD-Job-%d" % i, daemon=True) for i in range(workers)]
        for t in self._threads:
            t.start()

    def submit(self, key: str, fn: Callable[[], Any], on_done: Optional[Callable[[Any], None]] = None) -> None:
        with self._cv:
            self._pending.pop(key, None)
            self._pending[key] = (fn, on_done)
            self._cv.notify()

    def busy(self, key: Optional[str] = None) -> bool:
        with self._cv:
            if key is None:
                return bool(self._pending) or bool(self._running)
            return key in self._pending or key in self._running

    def _loop(self):
        while True:
            with self._cv:
                while not self._pending and not self._stop:
                    self._cv.wait()
                if self._stop:
                    return
                key = next(k for k in self._pending if k not in self._running) if any(
                    k not in self._running for k in self._pending) else None
                if key is None:
                    self._cv.wait(0.05)
                    continue
                fn, cb = self._pending.pop(key)
                self._running[key] = 1
            err = None
            res = None
            try:
                res = fn()
            except Exception:
                err = traceback.format_exc()
                log.error("job %s failed:\n%s", key, err)
            with self._cv:
                self._running.pop(key, None)
                self._done.append((key, res, cb, err))

    def poll_results(self) -> int:
        with self._cv:
            done, self._done = self._done, []
        for key, res, cb, err in done:
            if cb is not None and err is None:
                try:
                    cb(res)
                except Exception:
                    log.error("job callback %s failed:\n%s", key, traceback.format_exc())
        return len(done)

    def shutdown(self) -> None:
        with self._cv:
            self._stop = True
            self._pending.clear()
            self._cv.notify_all()
        for t in self._threads:
            t.join(timeout=2.0)
