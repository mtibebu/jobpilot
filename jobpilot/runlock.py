"""One JobPilot run at a time per data folder, so a scheduled run and a manual one can't collide."""
from __future__ import annotations

import fcntl
import os
from contextlib import contextmanager
from pathlib import Path


class AlreadyRunning(RuntimeError):
    pass


@contextmanager
def run_lock(data_dir: Path, name: str = "run"):
    path = Path(data_dir) / f"{name}.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "a+")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.seek(0)
        holder = fh.read().strip()
        fh.close()
        raise AlreadyRunning(f"another JobPilot run is in progress{f' ({holder})' if holder else ''}") from None
    try:
        fh.seek(0); fh.truncate(); fh.write(f"pid {os.getpid()}"); fh.flush()
        yield
    finally:
        fcntl.flock(fh, fcntl.LOCK_UN)
        fh.close()
