"""Shared POSIX file primitives. Keep importable without any third-party package."""

import fcntl
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


def safe_path(root, name):
    path = root / name
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Symlinks are not supported in the memory store")
    return path


def ensure_dedicated(root):
    repo = safe_path(root, ".git")
    if root == Path.home() or (repo.exists() and not (repo / "dreamem").is_file()):
        raise ValueError(
            "Use a dedicated Dreamem directory outside business repositories"
        )


def atomic(path: Path, text: str):
    with tempfile.NamedTemporaryFile(
        dir=path.parent, prefix=".tmp-", delete=False
    ) as temp:
        try:
            temp.write(text.encode())
            temp.flush()
            os.fsync(temp.fileno())
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)


@contextmanager
def lock(path, timeout=3):
    with os.fdopen(
        os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+"
    ) as f:
        end = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= end:
                    raise TimeoutError(f"Lock busy: {path.name}") from None
                time.sleep(0.01)
        yield
