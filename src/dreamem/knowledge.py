"""Derived navigation and review. No persistent second copy of the notes."""

import re
from collections import defaultdict
from difflib import get_close_matches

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
            if isinstance(block, Entry) and (block.scope or block.exceptions):
                continue
            canonical = preference(text, require_intent=False)
            if canonical:
                result[preference_dimension(canonical)].append((canonical, name, block))
    return result


# Candidate comparisons only. Different values need context, even for defaults.
SETTING = re.compile(
    r"^(?:默认|首选|default\s+|preferred\s+)(.{1,32}?)(?:为|是|用|[:：=]|\s+is\s+)\s*(.{1,60}?)\s*[。.]?$",
    re.IGNORECASE,
)


def review(topics, today=None):
    """Report structural issues by reference without copying the note bodies."""
    issues = []
    seen = defaultdict(list)
    settings = defaultdict(dict)
    for name, topic in topics.items():
        for target in sorted(set(references(topic)) - topics.keys()):
            issue = {"kind": "missing_link", "refs": [name, target]}
            suggestions = get_close_matches(
                target, topics.keys() - {name}, n=2, cutoff=0.8
            )
            if suggestions:
                issue["suggestions"] = suggestions
            issues.append(issue)
        for block, text in passages(topic):
            if not isinstance(block, (Entry, Pin)):
                continue
            ref = f"{name}#{block.id}"
            if isinstance(block, Entry) and block.basis == "inferred":
                issues.append({"kind": "unconfirmed", "refs": [ref]})
            normalized = preference(text, require_intent=False) or text.strip()
            scope = (
                (block.scope, block.exceptions)
                if isinstance(block, Entry)
                else ("", "")
            )
            if normalized:
                seen[(normalized, *scope)].append(ref)
            if setting := SETTING.fullmatch(text.strip().casefold()):
                settings[(setting[1].strip(), *scope)][ref] = setting[2].strip()
            if isinstance(block, Entry) and block.basis == "verified" and today:
                elapsed = (today - (block.last_verified or block.updated)).days
                if elapsed >= (
                    90 if topic.meta.type in ("reference", "workflow") else 180
                ):
                    issues.append(
                        {"kind": "recheck", "refs": [ref], "age_days": elapsed}
                    )
            if (
                isinstance(block, Entry)
                and topic.meta.type == "workflow"
                and block.basis in ("user", "verified")
                and len(block.sources) >= 3
            ):
                issues.append({"kind": "consider_skill", "refs": [ref]})
    for group in settings.values():
        if len(set(group.values())) > 1:
            issues.append({"kind": "compare_values", "refs": list(group)})
    for refs in seen.values():
        if len(refs) > 1:
            issues.append({"kind": "duplicate", "refs": refs})
    for dim, records in known_preferences(topics).items():
        if len({value for value, _, _ in records}) > 1:
            refs = [f"{n}#{b.id}" if b else n for _, n, b in records]
            issues.append({"kind": "conflict", "dimension": dim, "refs": refs})
    return issues
