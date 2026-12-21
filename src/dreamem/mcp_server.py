import json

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


@server.tool()
def umem_list(review: bool = False, focus: str | None = None) -> str:
    """Return the index. review=true checks links, duplicates and conflicts. Pass focus keywords for relevant notes and issues."""
    if review or focus:
        return json.dumps(Store().review(focus), ensure_ascii=False)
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
) -> dict:
    """Save reusable knowledge. Use basis=user for user statements, verified with a
    short non-private evidence summary for tested facts, inferred for hypotheses.
    For corrections pass entry_id and expected_revision from search. Re-read on conflict.
    """
    return Store().save(
        filename,
        type,
        description,
        entry_content,
        entry_id,
        tags,
        basis=basis,
        evidence=evidence,
        expected_revision=expected_revision,
    )


@server.tool()
def umem_delete(
    filename: str, entry_id: str | None = None, expected_revision: str | None = None
) -> str:
    """Delete a mutable entry, or archive a whole topic if no ID is supplied."""
    return Store().delete(filename, entry_id, expected_revision=expected_revision)


@server.tool()
def umem_search(
    keyword: str, include_archive: bool = True, limit: int | None = None
) -> list[dict]:
    """Rank notes containing all terms. Mixed hits span passages. Follow related topics as needed."""
    return Store().search(keyword, include_archive, limit=limit)


@server.tool()
def umem_restore(filename: str, entry_id: str | None = None) -> str:
    """Restore a topic or a selected entry from cold storage."""
    return Store().restore(filename, entry_id)


def run():
    server.run(transport="stdio")


if __name__ == "__main__":
    run()
