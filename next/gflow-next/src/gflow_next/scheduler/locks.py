"""Process-wide exclusive file locks (fcntl) combined with an in-process lock."""

from __future__ import annotations

import fcntl
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_THREAD_LOCKS: dict[str, threading.RLock] = {}
_GUARD = threading.Lock()
_DEPTH = threading.local()


def _thread_lock(key: str) -> threading.RLock:
    with _GUARD:
        return _THREAD_LOCKS.setdefault(key, threading.RLock())


@contextmanager
def file_lock(path: Path) -> Iterator[None]:
    """Exclusive across threads of this process and across processes (advisory flock).

    Re-entrant inside one thread: a nested acquire of the same path does not flock again.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    key = str(path.resolve())
    depths: dict[str, int] = _DEPTH.__dict__.setdefault("d", {})
    with _thread_lock(key):
        if depths.get(key):
            depths[key] += 1
            try:
                yield
            finally:
                depths[key] -= 1
            return
        with path.open("a") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            depths[key] = 1
            try:
                yield
            finally:
                depths[key] = 0
                fcntl.flock(fh, fcntl.LOCK_UN)
