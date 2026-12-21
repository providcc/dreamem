"""Search the best passage in each note, preserving file-wide AND matches."""

from .knowledge import connections, passages
from .models import Entry, Pin


def excerpt(text, terms, size=240):
    if len(text) <= size:
        return text
    pos = min(
        (i for term in terms if (i := text.casefold().find(term)) >= 0), default=0
    )
    start = min(max(0, pos - size // 4), len(text) - size)
    return (
        ("…" if start else "")
        + text[start : start + size]
        + ("…" if start + size < len(text) else "")
    )


def terms_for(query):
    terms = tuple(dict.fromkeys(query.casefold().split()))
    if not terms:
        raise ValueError("Provide at least one keyword")
    return terms


def search(active, archived, query, limit=None):
    terms = terms_for(query)
    if limit is not None and not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    related = connections(active)
    hits = []
    for source, topics in (("active", active), ("archive", archived)):
        for name, topic in topics.items():
            meta = topic.meta
            header = " ".join([name, meta.description, *meta.tags])
            candidates = []
            covered = {w for w in terms if w in header.casefold()}
            for block, text in passages(topic):
                detail = text
                if isinstance(block, Entry) and block.evidence:
                    detail += "\n" + block.evidence
                folded = detail.casefold()
                matches = {w for w in terms if w in folded}
                if block and block.id.casefold() in terms:
                    matches.add(block.id.casefold())
                if not matches:
                    continue
                covered.update(matches)
                confirmed = not isinstance(block, Entry) or block.basis != "inferred"
                updated = block.updated if isinstance(block, Entry) else meta.updated
                score = (len(matches), confirmed, isinstance(block, Pin), updated)
                candidates.append((score, block, detail))
            if len(covered) != len(terms):
                continue
            block, text, count = None, header, 0
            if candidates:
                score, block, text = max(candidates, key=lambda item: item[0])
                count = score[0]
            kind = (
                "topic" if count == 0 else "mixed" if count < len(terms) else "passage"
            )
            row = {
                "filename": name,
                "source": source,
                "description": meta.description,
                "snippet": excerpt(
                    block.content if isinstance(block, Entry) else text, terms
                ),
                "match": kind,
            }
            if block:
                row["entry_id"] = block.id
            if isinstance(block, Entry):
                row.update(
                    updated=block.updated.isoformat(), basis=block.basis or "unknown"
                )
                if block.evidence:
                    row["evidence"] = block.evidence
                if not meta.pinned and source == "active":
                    row["revision"] = block.revision
            pinned = meta.pinned or isinstance(block, Pin)
            if pinned:
                row["pinned"] = True
            if related.get(name) and source == "active":
                row["related"] = related[name]
            rank = (
                source == "active",
                count,
                row.get("basis") != "inferred",
                pinned,
                sum(w in header.casefold() for w in terms),
                block.updated if isinstance(block, Entry) else meta.updated,
            )
            hits.append((rank, row))
    hits.sort(key=lambda pair: pair[0], reverse=True)
    return [row for _, row in hits[:limit]]
