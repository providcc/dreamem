"""Shared POSIX file primitives. Keep importable without any third-party package."""

import fcntl
import json
import os
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .config import DELETIONS, ERROR_LOG, history_dir


def safe_path(root, name):
    path = root / name
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Symlinks are not supported in the memory store")
    return path


def ensure_dedicated(root):
    safe_path(root, ".git")
    repo = history_dir(root)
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


def log_error(root: Path, source: str, exc: BaseException):
    try:
        if not root.is_dir() or root.is_symlink():
            return
        path = safe_path(root, ERROR_LOG)
        if path.is_symlink():
            return
        if path.exists() and path.stat().st_size > 32768:
            data = path.read_bytes()[-16384:]
            nl = data.find(b"\n")
            trimmed = (data[nl + 1 :] if nl != -1 else data).decode(
                "utf-8", errors="replace"
            )
            atomic(path, trimmed)
        from .redactor import redact

        msg = redact(" ".join(str(exc).split()))[:200]
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"{stamp} {source} {type(exc).__name__}: {msg}\n"
        fd = os.open(
            path, os.O_CREAT | os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW, 0o600
        )
        try:
            os.write(fd, line.encode())
        finally:
            os.close(fd)
    except (OSError, ValueError):
        pass


def inbox_dir(root: Path) -> Path:
    """Keep transient messages outside a separately synchronized work tree."""
    repo = history_dir(root)
    if repo == root / ".git":
        return safe_path(root, ".inbox")
    from hashlib import sha256

    key = sha256(str(root).encode()).hexdigest()[:16]
    return safe_path(Path.home() / ".local/state/dreamem", key)


def inbox_files(root: Path) -> list[Path]:
    # Drain any pre-upgrade messages in place, without copying them.
    dirs = {inbox_dir(root), safe_path(root, ".inbox")}
    return sorted(
        (
            p
            for directory in dirs
            for p in directory.glob("*.md")
            if not p.is_symlink() and p.is_file()
        ),
        key=lambda p: (p.name, str(p)),
    )


def parse_cutoffs(raw):
    if raw is None:
        return {}
    cutoffs = json.loads(raw)
    if not isinstance(cutoffs, dict) or not all(
        type(v) is int and v >= 0 for v in cutoffs.values()
    ):
        raise ValueError("Invalid deletion log. Repair before replaying preferences.")
    return cutoffs


def read_cutoffs(root):
    path = safe_path(root, DELETIONS)
    try:
        return parse_cutoffs(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
