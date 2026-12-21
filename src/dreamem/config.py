import json
import os
from pathlib import Path
from typing import Literal

TopicType = Literal["profile", "feedback", "workflow", "reference"]
MAX_TOPIC_FILES = 25
MAX_FILE_LINES = 100
TARGET_LINES = 85
INDEX_BYTES = 12 * 1024
INDEX_LINES = 100
TURN_BREAK = "\n\n<!-- dreamem:next-turn -->\n\n"
DELETIONS = ".dream.deletions.json"
ERROR_LOG = ".dream.error.log"


def _storage() -> tuple[Path, Path] | None:
    path = Path.home() / ".config/dreamem/storage.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not isinstance(data, dict) or not all(
        isinstance(data.get(key), str) for key in ("root", "git_dir")
    ):
        raise ValueError("Expected root and git_dir in Dreamem storage.json")
    root, repo = (Path(data[key]).expanduser() for key in ("root", "git_dir"))
    if (
        not root.is_absolute()
        or not repo.is_absolute()
        or ".." in root.parts
        or ".." in repo.parts
        or repo.is_relative_to(root)
        or root.is_relative_to(repo)
    ):
        raise ValueError("Expected separate absolute memory and Git paths")
    return root, repo


def _check_storage(root: Path, repo: Path) -> None:
    # A missing local repository or evicted store must not trigger git init.
    if (
        root == Path.home()
        or root.is_symlink()
        or repo.is_symlink()
        or (root / ".git").exists()
        or (root / ".git").is_symlink()
        or any(
            p.is_symlink() or not p.is_file()
            for p in (root / "MEMORY.md", repo / "dreamem", repo / "HEAD")
        )
    ):
        raise ValueError("Expected an existing Dreamem store and local Git history")


def history_dir(root: Path) -> Path:
    storage = _storage()
    if storage is None:
        return root / ".git"
    if root != storage[0]:
        # An alias would select both a second Git repository and a different inbox.
        # Reject it before creating any files, even on case-insensitive volumes.
        if root.exists() and storage[0].exists() and root.samefile(storage[0]):
            raise ValueError("Use the configured Dreamem root path, not an alias")
        return root / ".git"
    _check_storage(*storage)
    return storage[1]


def memory_dir() -> Path:
    if override := os.environ.get("USER_MEM_DIR"):
        return Path(override).expanduser().absolute()
    storage = _storage()
    if storage is None:
        return Path.home() / ".user-memory"
    _check_storage(*storage)
    return storage[0]
