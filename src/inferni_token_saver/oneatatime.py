"""One local AI job at a time, over all chats and programs that use this package.

Each Claude chat has its own server, and hooks and the Inferni AI chat are programs of their own, so a lock inside one
program is not enough. This locks a small file; the system frees it by itself when a program stops or crashes.
"""
from __future__ import annotations

import errno
import os
import time
from pathlib import Path
from typing import BinaryIO

LOCK_FILE = "local-ai.lock"
POLL_S = 0.05
_BUSY = {errno.EACCES, errno.EAGAIN, errno.EDEADLK}


def _lock(f: BinaryIO) -> None:
    if os.name == "nt":
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(f: BinaryIO) -> None:
    if os.name == "nt":
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    # elsewhere closing the file is enough


class Turn:
    """``enter(seconds)`` waits for a turn: True when it is ours, False when another job is still busy. Always call
    ``leave()`` afterwards. Where a file can't be locked there is no queue, and the job simply goes ahead."""

    def __init__(self, folder: Path) -> None:
        self.path = folder / LOCK_FILE
        self.file: BinaryIO | None = None
        self.held = False

    def enter(self, seconds: float) -> bool:
        end = time.monotonic() + seconds
        if self.file is None:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.file = self.path.open("ab")
            except OSError:
                return True
        while True:
            try:
                _lock(self.file)
                self.held = True
                return True
            except OSError as e:
                if e.errno not in _BUSY:
                    return True
            if time.monotonic() >= end:
                return False
            time.sleep(POLL_S)

    def leave(self) -> None:
        if self.file is None:
            return
        try:
            if self.held:
                _unlock(self.file)
        except OSError:
            pass
        finally:
            self.held = False
            self.file.close()
            self.file = None
