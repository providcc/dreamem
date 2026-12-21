"""Explicit local evidence lookup. Never available via MCP or startup injection."""

from .config import TURN_BREAK
from .file_io import inbox_files, read_cutoffs
from .hook import transcript
from .preferences import is_deleted_turn, turn_ref
from .redactor import redact
from .retrieval import excerpt, terms_for


def replay(root, keyword, client=None, path=None, limit=5):
    if not 1 <= limit <= 50:
        raise ValueError("limit must be between 1 and 50")
    if bool(client) != bool(path):
        raise ValueError("Supply --client and --transcript together")
    terms = terms_for(keyword)
    deleted = read_cutoffs(root)

    def events():
        if path:
            turns = list(transcript(path, client))
            for i in range(len(turns), 0, -1):
                yield client, i, turns[i - 1]
        else:
            for file in reversed(inbox_files(root)):
                when = file.stat().st_mtime_ns
                with file.open("rb") as stream:
                    turns = (
                        stream.read(65536).decode(errors="replace").split(TURN_BREAK)
                    )
                for i, turn in reversed(list(enumerate(turns, 1))):
                    if not is_deleted_turn(turn, when, deleted):
                        yield file.name, i, turn

    found = []
    for source, i, text in events():
        if not isinstance(text, str):
            continue
        cleaned = redact(text)
        ref = turn_ref(cleaned)
        if all(term == ref or term in cleaned.casefold() for term in terms):
            found.append(
                {
                    "source": source,
                    "turn": i,
                    "ref": ref,
                    "snippet": excerpt(cleaned, terms),
                }
            )
            if len(found) == limit:
                break
    return found
