"""Unresolved observations survive report rotation. Never store raw turns here."""

import json
import re
from hashlib import sha256

from .parser import SOURCE
from .preferences import preference, preference_dimension, preference_key

PENDING = ".dream.review.json"


def load(raw):
    if raw is None:
        return []
    items = json.loads(raw)
    if not isinstance(items, list) or len(items) > 2:
        raise ValueError("Invalid pending reviews")
    for item in items:
        if (
            not isinstance(item, dict)
            or set(item)
            != {
                "kind",
                "dimension",
                "refs",
                "choices",
                "observations",
                "evidence",
                "sources",
                "review_id",
            }
            or item["kind"] != "incoming_conflict"
            or item["dimension"] not in ("length", "language")
        ):
            raise ValueError("Invalid pending review")
        for field in ("refs", "choices", "evidence", "sources"):
            if not isinstance(item[field], list) or not all(
                isinstance(s, str) for s in item[field]
            ):
                raise ValueError("Invalid review field")
        if (
            not item["choices"]
            or len(item["evidence"]) > 8
            or len(item["sources"]) > 8
            or not isinstance(item["observations"], dict)
            or sorted(item["observations"]) != item["choices"]
            or any(
                not isinstance(v, list)
                or not all(s in (item["sources"] + item["evidence"]) for s in v)
                for v in item["observations"].values()
            )
            or any(
                preference_dimension(v) != item["dimension"] for v in item["choices"]
            )
            or any(not SOURCE.fullmatch(v) for v in item["evidence"] + item["sources"])
            or any(
                not re.fullmatch(r"[a-z0-9_-]+\.md(?:#[\w-]+)?", v)
                for v in item["refs"]
            )
            or item["review_id"] != identifier(item)
        ):
            raise ValueError("Invalid review data")
    return items


def identifier(item):
    fields = {k: v for k, v in item.items() if k != "review_id"}
    return sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()[:24]


def write(tx, items):
    tx.files[PENDING] = (
        json.dumps(items, ensure_ascii=False, indent=2) + "\n" if items else None
    )


def record(tx, dimension, refs, options):
    items = load(tx.get(PENDING))
    previous = next((x for x in items if x["dimension"] == dimension), {})

    def combine(field, values):
        return list(dict.fromkeys([*previous.get(field, []), *values]))[-8:]

    issue = {
        "kind": "incoming_conflict",
        "dimension": dimension,
        "refs": sorted(set(refs)),
        "choices": sorted(combine("choices", options)),
        "evidence": combine(
            "evidence", (s.evidence for s in options.values() if s.evidence)
        ),
        "sources": combine("sources", (v for s in options.values() for v in s.sources)),
    }
    issue["observations"] = {}
    for value in issue["choices"]:
        refs_for_value = previous.get("observations", {}).get(value, [])
        if value in options:
            refs_for_value = [
                *refs_for_value,
                options[value].evidence,
                *options[value].sources,
            ]
        issue["observations"][value] = [
            s
            for s in dict.fromkeys(refs_for_value)
            if s in issue["sources"] + issue["evidence"]
        ]
    issue["review_id"] = identifier(issue)
    write(tx, [issue, *(x for x in items if x != previous)])
    return issue


def resolve(tx, review_id, ref=None, content=None):
    items = load(tx.get(PENDING))
    issue = next((x for x in items if x["review_id"] == review_id), None)
    if not issue:
        raise ValueError("Review changed. Read pending reviews again.")
    if content is not None:
        canonical = preference(content, require_intent=False)
        if (issue["refs"] and ref not in issue["refs"]) or preference_dimension(
            canonical
        ) != issue["dimension"]:
            raise ValueError("Resolve the matching preference or dismiss separately")
    else:
        canonical = None
    write(tx, [x for x in items if x != issue])
    return (
        {preference_key(v) for v in issue["choices"] if v != canonical},
        issue["observations"].get(canonical, []),
    )


def forget(tx, name, entry_id):
    items = load(tx.get(PENDING))
    kept = []
    for issue in items:

        def matches(ref):
            return (
                ref == f"{name}#{entry_id}" if entry_id else ref.split("#")[0] == name
            )

        remaining = [r for r in issue["refs"] if not matches(r)]
        if remaining != issue["refs"]:
            if not remaining:
                continue
            issue["refs"] = remaining
            issue["review_id"] = identifier(issue)
        kept.append(issue)
    if items:
        write(tx, kept)
