"""Derived navigation and review. No persistent second copy of the notes."""

import re
from collections import defaultdict

from .models import Entry, Pin
from .preferences import preference, preference_dimension

LINK = re.compile(r"\[\[([\w-]+)(?:\.md)?\]\]|\]\(([\w-]+)\.md(?:#[^)]*)?\)")


def passages(topic):
    for block in topic.blocks:
        if isinstance(block, str):
            if block.strip():
                yield None, block.strip()
        else:
            yield block, block.content


def references(topic):
    for _, text in passages(topic):
        for wiki, link in LINK.findall(text):
            target = wiki or link
            if target.startswith(("profile_", "workflow_", "reference_", "feedback_")):
                yield target + ".md"


def connections(topics):
    """Prefer direct links and backlinks, then shared tags. Never infer facts."""
    links = {name: set(references(t)) for name, t in topics.items()}
    tags = {
        name: {v.casefold() for v in t.meta.tags if v} for name, t in topics.items()
    }
    result = {}
    for name in topics:
        scores = {}
        for other in topics.keys() - {name}:
            direct = other in links[name] or name in links[other]
            overlap = len(tags[name] & tags[other])
            if direct or overlap:
                scores[other] = (direct, overlap)
        result[name] = sorted(sorted(scores), key=scores.get, reverse=True)[:3]
    return result


def known_preferences(topics):
    result = defaultdict(list)
    for name, topic in topics.items():
        for block, text in passages(topic):
            canonical = preference(text, require_intent=False)
            if canonical:
                result[preference_dimension(canonical)].append((canonical, name, block))
    return result


def review(topics):
    """Return references only, never import note bodies into reports or prompts."""
    issues = []
    seen = defaultdict(list)
    for name, topic in topics.items():
        for target in sorted(set(references(topic)) - topics.keys()):
            issues.append({"kind": "missing_link", "refs": [name, target]})
        for block, text in passages(topic):
            if not isinstance(block, (Entry, Pin)):
                continue
            ref = f"{name}#{block.id}"
            if isinstance(block, Entry) and block.basis == "inferred":
                issues.append({"kind": "unconfirmed", "refs": [ref]})
            normalized = preference(text, require_intent=False) or text.strip()
            if normalized:
                seen[normalized].append(ref)
    for refs in seen.values():
        if len(refs) > 1:
            issues.append({"kind": "duplicate", "refs": refs})
    for dim, records in known_preferences(topics).items():
        if len({value for value, _, _ in records}) > 1:
            refs = [f"{n}#{b.id}" if b else n for _, n, b in records]
            issues.append({"kind": "conflict", "dimension": dim, "refs": refs})
    return issues
