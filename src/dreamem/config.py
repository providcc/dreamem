import os
from pathlib import Path
from typing import Literal

TopicType = Literal["profile", "feedback", "workflow", "reference"]
MAX_TOPIC_FILES = 25
MAX_FILE_LINES = 100
TARGET_LINES = 85
INDEX_BYTES = 12 * 1024
INDEX_LINES = 100


def memory_dir() -> Path:
    return (
        Path(os.environ.get("USER_MEM_DIR") or "~/.user-memory").expanduser().absolute()
    )
