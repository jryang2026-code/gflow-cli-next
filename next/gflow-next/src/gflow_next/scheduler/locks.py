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


class LockBusy(RuntimeError):
    """Another process (or another runner in this one) holds the lock."""


@contextmanager
def exclusive_or_fail(path: Path, what: str = "lock") -> Iterator[None]:
    """Non-blocking exclusive flock on its own file description: fails fast instead of waiting.

    Unlike `file_lock` it is not re-entrant: a second acquire, even from this process, raises LockBusy.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise LockBusy(f"{what} is held by another process ({path})") from exc
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)
