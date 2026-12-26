"""Cross-process lock for personal.json read-modify-write cycles."""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_IS_WINDOWS = sys.platform == "win32"
_thread_lock = threading.RLock()
_held: dict[str, int] = {}
LOCK_TIMEOUT_SEC = 30.0


def _acquire(fh) -> None:
    deadline = time.monotonic() + LOCK_TIMEOUT_SEC
    while True:
        try:
            if _IS_WINDOWS:
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"timed out waiting for {fh.name}") from None
            time.sleep(0.02)


def _release(fh) -> None:
    try:
        if _IS_WINDOWS:
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


@contextmanager
def personal_file_lock(path: Path, *, create: bool = True) -> Iterator[None]:
    """Serialize the server and fetcher processes; re-entrant within a thread."""
    path = Path(path)
    key = os.path.normcase(str(path.resolve()))
    with _thread_lock:
        if _held.get(key):
            _held[key] += 1
            try:
                yield
            finally:
                _held[key] -= 1
            return
        if not create and not path.parent.is_dir():
            yield
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path.with_name(path.name + ".lock"), "a+b") as fh:
            _acquire(fh)
            _held[key] = 1
            try:
                yield
            finally:
                del _held[key]
                _release(fh)
