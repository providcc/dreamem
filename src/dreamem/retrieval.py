"""Search the best passage in each note, preserving file-wide AND matches."""

import math
import re
from collections import Counter, defaultdict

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


# Only candidate generation uses synonyms. Never strip negations from the text.
ALIASES = (
    ("输出", "导出", "export"),
    ("文件类型", "文件格式", "格式", "format"),
    ("答复", "回答", "回复", "reply"),
    ("简短", "简洁", "concise"),
    ("检索", "搜索", "search"),
    ("核实", "核验", "验证", "verify"),
)


def tokens(text):
    words = Counter()
    folded = text.casefold()
    for part in re.findall(r"[\u3400-\u9fff]+|[\w]+", folded):
        if len(part) > 1 and all("\u3400" <= ch <= "\u9fff" for ch in part):
            words.update(part[i : i + 2] for i in range(len(part) - 1))
        else:
            words[part] += 1
    for group in ALIASES:
        if any(alias in folded for alias in group):
            words["@" + group[0]] += 1
    return words


def bm25(documents, query):
    """Score related passages in memory. No index or extra service to maintain."""
    wanted = set(tokens(query))
    counts = [tokens(text) for text in documents]
    df = Counter(token for bag in counts for token in wanted.intersection(bag))
    n = len(counts)
    avg = sum(bag.total() for bag in counts) / max(1, n) or 1
    for bag in counts:
        length = 1.2 * (0.25 + 0.75 * bag.total() / avg)
        yield sum(
            math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            * bag[t]
            * 2.2
            / (bag[t] + length)
            for t in sorted(wanted.intersection(bag))
        )


def describe(block, text, terms, editable, kind):
    row = {"match": kind, "snippet": excerpt(block.content if block else text, terms)}
    if block:
        row["entry_id"] = block.id
    if isinstance(block, Entry):
        row.update(
            updated=block.updated.isoformat(),
            basis=block.basis or "unknown",
            **block.metadata(),
        )
        if block.evidence:
            row["evidence"] = block.evidence
        if editable:
            row["revision"] = block.revision
    if isinstance(block, Pin):
        row["pinned"] = True
    return row


def search(
    active, archived, query, limit=None, *, mode="exact", alternatives=2, issues=()
):
    terms = terms_for(query)
    if limit is not None and not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    if mode not in ("exact", "related") or not 0 <= alternatives <= 5:
        raise ValueError("Expected exact or related mode and 0 to 5 alternatives")
    related = connections(active)
    flags = defaultdict(set)
    pending = defaultdict(set)
    for issue in issues:
        for ref in issue["refs"]:
            if issue["kind"] in (
                "incoming_conflict",
                "conflict",
                "compare_values",
                "recheck",
                "unconfirmed",
            ):
                flags[ref].add(issue["kind"])
            if "review_id" in issue:
                pending[ref].add(issue["review_id"])
    hits = []
    for source, topics in (("active", active), ("archive", archived)):
        docs = {}
        for name, topic in topics.items():
            docs[name, None] = " ".join(
                [name, topic.meta.description, *topic.meta.tags]
            )
            for i, (block, text) in enumerate(passages(topic)):
                if isinstance(block, Entry):
                    text = "\n".join(
                        [
                            text,
                            block.evidence,
                            block.scope,
                            block.exceptions,
                            *block.sources,
                        ]
                    )
                docs[name, i] = text
        scores = (
            dict(zip(docs, bm25(docs.values(), query))) if mode == "related" else {}
        )
        for name, topic in topics.items():
            meta = topic.meta
            header = docs[name, None]
            candidates = []
            head = {w for w in terms if w in header.casefold()}
            covered = head.copy()
            for i, (block, text) in enumerate(passages(topic)):
                folded = docs[name, i].casefold()
                matches = {w for w in terms if w in folded}
                if block and block.id.casefold() in terms:
                    matches.add(block.id.casefold())
                weight = scores.get((name, i), 0)
                if not matches and not weight:
                    continue
                covered.update(matches)
                confirmed = not isinstance(block, Entry) or block.basis != "inferred"
                updated = block.updated if isinstance(block, Entry) else meta.updated
                score = (
                    len(matches),
                    weight,
                    confirmed,
                    isinstance(block, Pin),
                    updated,
                )
                candidates.append((score, block, text))
            exact = len(covered) == len(terms)
            if not exact and (
                mode == "exact" or not (candidates or head or scores.get((name, None)))
            ):
                continue
            candidates.sort(key=lambda c: c[0], reverse=True)
            editable = source == "active" and not meta.pinned

            def candidate(item, exact=exact, editable=editable):
                score, block, text = item
                kind = (
                    "related"
                    if not exact or not score[0]
                    else ("passage" if score[0] == len(terms) else "mixed")
                )
                return describe(block, text, terms, editable, kind)

            if candidates:
                row = candidate(candidates[0])
                count, weight = candidates[0][0][:2]
            else:
                row = describe(
                    None, header, terms, False, "topic" if exact else "related"
                )
                count, weight = 0, scores.get((name, None), 0)
            row.update(filename=name, source=source, description=meta.description[:240])
            if len(candidates) > 1:
                row["other_matches"] = len(candidates) - 1
                if alternatives:
                    row["related_entries"] = [
                        candidate(c) for c in candidates[1 : 1 + alternatives]
                    ]
            if meta.pinned:
                row["pinned"] = True
            if source == "active":
                if related.get(name):
                    row["related"] = related[name]
                refs = {name, *(f"{name}#{b.id}" for _, b, _ in candidates if b)}
                if not candidates:
                    refs.update(f"{name}#{b.id}" for b, _ in passages(topic) if b)
                reasons = sorted(set().union(*(flags.get(r, ()) for r in refs)))
                ids = sorted(set().union(*(pending.get(r, ()) for r in refs)))
                if reasons:
                    row.update(review_required=True, review_reasons=reasons)
                if ids:
                    row["review_ids"] = ids
            rank = (
                source == "active",
                exact,
                count,
                weight,
                row.get("basis") != "inferred",
                row.get("pinned", False),
                len(head),
                row.get("updated", meta.updated.isoformat()),
            )
            hits.append((rank, row))
    hits.sort(key=lambda pair: pair[0], reverse=True)
    return [row for _, row in hits[:limit]]
