"""Explicit local evidence lookup. Never available via MCP or startup injection."""

import json
from dataclasses import replace

from .config import TURN_BREAK
from .file_io import inbox_files, read_cutoffs
from .hook import events
from .preferences import is_deleted_turn, turn_ref
from .redactor import redact
from .retrieval import excerpt, terms_for
from .sources import local_file, read_local, source_id


def replay(
    root,
    keyword,
    client=None,
    path=None,
    limit=5,
    *,
    tools=False,
    cite=None,
    expected_revision=None,
):
    if not 1 <= limit <= 50:
        raise ValueError("limit must be between 1 and 50")
    if bool(client) != bool(path):
        raise ValueError("Supply --client and --transcript together")
    if bool(cite) != bool(expected_revision) or (cite and not path):
        raise ValueError(
            "Citation needs a transcript, filename#id and expected revision"
        )
    terms = terms_for(keyword)
    deleted = read_cutoffs(root)
    direct = not path and len(terms) == 1 and terms[0].startswith("src:")
    if direct:
        registry = json.loads(read_local(local_file(root)) or "{}")
        location = registry.get(terms[0])
        if not location or source_id(location) != terms[0]:
            return [{"source_ref": terms[0], "status": "unavailable"}]
        if (location["kind"] == "tool") != tools:
            raise ValueError(
                "Tool outputs require explicit --tools. User turns require its omission."
            )
        client, path = location["client"], location["path"]
    if tools and not path:
        raise ValueError("Tool lookup needs a transcript or registered src: reference")

    def candidates():
        if path:
            turns = list(events(path, client, tools=tools, root=root))
            for i, (text, location) in reversed(list(enumerate(turns, 1))):
                yield client, i, text, location
        else:
            for file in reversed(inbox_files(root)):
                when = file.stat().st_mtime_ns
                with file.open("rb") as stream:
                    turns = (
                        stream.read(65536).decode(errors="replace").split(TURN_BREAK)
                    )
                for i, turn in reversed(list(enumerate(turns, 1))):
                    if not is_deleted_turn(turn, when, deleted):
                        yield file.name, i, redact(turn), None

    found = []
    for source, i, cleaned, location in candidates():
        ref = turn_ref(cleaned)
        sid = source_id(location) if location else None
        if not all(
            term == sid
            if term.startswith("src:")
            else term == ref or term in cleaned.casefold()
            for term in terms
        ):
            continue
        item = {
            "source": source,
            "turn": i,
            "ref": ref,
            "snippet": excerpt(cleaned, terms),
        }
        if location:
            item.update(
                source_ref=sid,
                kind=location["kind"],
                observed_at=location["observed_at"],
            )
        found.append(item)
        if cite:
            if len(found) > 1:
                raise ValueError(
                    "Ambiguous source. Select one src: ID with the same transcript."
                )
            selected = location
        elif len(found) == limit:
            break
    if cite:
        if not found:
            raise ValueError("No matching evidence")
        found[0]["revision"] = attach(root, cite, expected_revision, selected, deleted)
    if direct and not found:
        return [{"source_ref": terms[0], "status": "unavailable"}]
    return found


def attach(root, target, revision, location, cutoffs):
    from .store import Store, mutable

    name, _, ident = target.partition("#")
    sid = source_id(location)
    with Store(root).transaction("cite: attach local reference") as tx:
        if read_cutoffs(root) != cutoffs:
            raise ValueError("Deletion log changed. Check source again.")
        topic = tx.topic(name)
        old = mutable(topic, ident, revision)
        sources = tuple(dict.fromkeys((*old.sources, sid)))
        if len(sources) > 8:
            raise ValueError("At most eight sources per entry")
        new = replace(old, sources=sources, raw="")
        topic.blocks[topic.blocks.index(old)] = new
        tx.locators[sid] = location
        tx.put(name, topic)
        if ident not in topic.entries:
            raise ValueError("Cited entry must fit in the active topic")
        return new.revision
