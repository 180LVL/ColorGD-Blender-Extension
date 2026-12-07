"""Central logging for ColorGD (console + rotating file in the user config folder)."""
from __future__ import annotations

import logging
import os
import traceback
from logging.handlers import RotatingFileHandler
from typing import Optional

_ROOT = "colorgd"
_configured = False
_log_file: Optional[str] = None


def configure(log_dir: Optional[str] = None, level: int = logging.INFO) -> None:
    global _configured, _log_file
    root = logging.getLogger(_ROOT)
    root.setLevel(level)
    if not _configured:
        sh = logging.StreamHandler()
        sh.setFormatter(logging.Formatter("ColorGD %(levelname)s: %(message)s"))
        sh.setLevel(logging.WARNING)
        root.addHandler(sh)
        root.propagate = False
        _configured = True
    if log_dir and _log_file is None:
        try:
            os.makedirs(log_dir, exist_ok=True)
            _log_file = os.path.join(log_dir, "colorgd.log")
            fh = RotatingFileHandler(_log_file, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
            fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
            root.addHandler(fh)
        except OSError:
            _log_file = None


def shutdown() -> None:
    global _configured, _log_file
    root = logging.getLogger(_ROOT)
    for h in list(root.handlers):
        try:
            h.close()
        except Exception:
            pass
        root.removeHandler(h)
    _configured = False
    _log_file = None


def log_file() -> Optional[str]:
    return _log_file


def get_logger(name: str) -> logging.Logger:
    if not name.startswith(_ROOT):
        name = _ROOT + "." + name.split(".")[-1]
    else:
        name = _ROOT + "." + name.split(".")[-1]
    return logging.getLogger(name)


def report_exception(context: str) -> str:
    """Log the active exception and return a short user-facing message."""
    tb = traceback.format_exc()
    logging.getLogger(_ROOT).error("%s\n%s", context, tb)
    last = tb.strip().splitlines()[-1] if tb.strip() else "unknown error"
    return "%s: %s" % (context, last)
