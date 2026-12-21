import json
from typing import Literal

from mcp.server.fastmcp import FastMCP

from .config import TopicType
from .hook import PROTOCOL
from .models import Basis
from .store import Store

server = FastMCP(
    "dreamem",
    instructions=PROTOCOL
    + "\nIf the user memory index is missing, call umem_list to load it.",
)


def bounded(payload, max_bytes):
    """Limit serialized memory data, preserving whole passages and dispute flags."""
    if not 4096 <= max_bytes <= 65536:
        raise ValueError("max_bytes must be between 4096 and 65536")

    def fits():
        return len(json.dumps(payload, ensure_ascii=False).encode()) <= max_bytes

    if fits():
        return payload
    if isinstance(payload, list):
        rows = payload
        rows[0]["truncated"] = True
        remaining = max_bytes - 2
        for i, row in enumerate(rows):
            remaining -= len(json.dumps(row, ensure_ascii=False).encode()) + (
                2 if i else 0
            )
            if remaining < 0:
                del rows[max(1, i) :]
                break
    else:
        payload["truncated"] = True
        rows = payload.get("notes", payload.get("candidates", []))
        payload["issues"] = payload["issues"][:20]
    while not fits():
        if len(rows) > 1:
            rows.pop()
        elif rows and rows[0].get("related_entries"):
            rows[0]["related_entries"].pop()
        elif isinstance(payload, dict) and payload.get("related"):
            payload["related"].popitem()
        elif isinstance(payload, dict) and len(payload["issues"]) > 1:
            payload["issues"].pop()
        elif isinstance(payload, dict) and rows:
            rows.pop()
        else:
            raise ValueError("Increase max_bytes or narrow the query")
    return payload


@server.tool()
def umem_list(
    review: bool = False,
    focus: str | None = None,
    guide: bool = False,
    max_bytes: int = 16384,
) -> str:
    """Return the index. review=true checks links and conflicts. Focus on keywords or a review_id. guide=true provides a read-only review workflow."""
    if review or focus is not None or guide:
        return json.dumps(
            bounded(Store().review(focus, guide=guide), max_bytes), ensure_ascii=False
        )
    return Store().init()


@server.tool()
def umem_read(filenames: list[str]) -> dict[str, str]:
    """Read active topic files including Markdown headers and record one hit per topic."""
    return Store().read(filenames)


@server.tool()
def umem_save(
    filename: str,
    type: TopicType,
    description: str,
    entry_content: str,
    entry_id: str | None = None,
    tags: list[str] | None = None,
    basis: Basis | None = None,
    evidence: str = "",
    expected_revision: str | None = None,
    scope: str | None = None,
    exceptions: str | None = None,
    last_verified: str | None = None,
    sources: list[str] | None = None,
    resolve_review: str | None = None,
    preview: bool = False,
) -> dict:
    """Save reusable knowledge. Use basis=user for user statements, verified with a
    short non-private evidence summary for tested facts, inferred for hypotheses.
    Use preview=true to compare candidates without writing. Correct with entry_id and
    expected_revision. resolve_review closes a verified incoming dispute by review_id.
    sources accepts opaque src: or turn: references. Dates use YYYY-MM-DD.
    """
    result = Store().save(
        filename,
        type,
        description,
        entry_content,
        entry_id,
        tags,
        basis=basis,
        evidence=evidence,
        expected_revision=expected_revision,
        scope=scope,
        exceptions=exceptions,
        last_verified=last_verified,
        sources=sources,
        resolve_review=resolve_review,
        preview=preview,
    )
    return bounded(result, 16384) if preview else result


@server.tool()
def umem_delete(
    filename: str, entry_id: str | None = None, expected_revision: str | None = None
) -> str:
    """Delete a mutable entry, or archive a whole topic if no ID is supplied."""
    return Store().delete(filename, entry_id, expected_revision=expected_revision)


@server.tool()
def umem_search(
    keyword: str,
    include_archive: bool = True,
    limit: int | None = None,
    mode: Literal["exact", "related"] = "exact",
    alternatives: int = 2,
    max_bytes: int = 16384,
) -> list[dict]:
    """Exact matches require all terms. Mixed hits span passages. Related mode adds approximate candidates. Verify disputed hits with umem_list(focus=...,guide=true)."""
    return bounded(
        Store().search(
            keyword, include_archive, limit=limit, mode=mode, alternatives=alternatives
        ),
        max_bytes,
    )


@server.tool()
def umem_restore(filename: str, entry_id: str | None = None) -> str:
    """Restore a topic or a selected entry from cold storage."""
    return Store().restore(filename, entry_id)


def run():
    server.run(transport="stdio")


if __name__ == "__main__":
    run()
