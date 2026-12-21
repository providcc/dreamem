"""Offline fallback for explicit response preferences missed by the host agent."""

import re
from hashlib import sha256

from .models import Patch, Signal

# Only match complete statements. Never turn arbitrary transcript text into a rule.
_INTENT = re.compile(
    r"(?:(?:请)?(?:以后|今后|始终|默认|记住)[，,：: ]*(?:都|请)?"
    r"|(?:always|by default|from now on|remember|i prefer)[:, ]+)",
    re.IGNORECASE,
)
_RULES = {
    "language": {
        "默认用中文回复。": r"(?:用|使用)?中文(?:回复|回答|交流)|(?:reply|respond|answer) in chinese",
        "默认用英文回复。": r"(?:用|使用)?英(?:文|语)(?:回复|回答|交流)|(?:reply|respond|answer) in english",
    },
    "length": {
        "默认简短回复。": r"简短回复|(?:回答|回复)(?:保持|尽量)?(?:简洁|简短)|(?:short|concise) (?:answers|replies)|be concise",
        "默认详细回复。": r"详细回复|(?:回答|回复)(?:尽量)?详细|detailed (?:answers|replies)",
    },
}


def preference(text, *, require_intent=True):
    value = text.strip().rstrip("。.!！")
    match = _INTENT.match(value)
    if not match and require_intent:
        return None
    if match:
        value = value[match.end() :]
    for variants in _RULES.values():
        for canonical, pattern in variants.items():
            if re.fullmatch(pattern, value, re.IGNORECASE):
                return canonical
    return None


def preference_key(text):
    """Match only preferences that offline extraction can recreate."""
    canonical = preference(text, require_intent=False)
    return sha256(canonical.encode()).hexdigest() if canonical else None


def is_deleted_turn(text, recorded_ns, deletions):
    if not deletions:
        return False
    cutoff = deletions.get(preference_key(text))
    return cutoff is not None and recorded_ns <= cutoff


def turn_ref(text):
    """A content fingerprint, not a stored copy or a count of unique sessions."""
    return "turn:" + sha256(text.strip().encode()).hexdigest()[:16]


def extract_signals(sessions):
    found = {}
    for text in sessions:
        if content := preference(text):
            found[content] = Signal(
                "NEW:feedback_style.md",
                content,
                1.0,
                False,
                ["style", "language"],
                "跨项目回复偏好",
                turn_ref(text),
            )
    return list(found.values())


def plan_patches(topic, signals):
    """Leave contradictions and protected text for review, never guess a replacement."""
    existing = {
        preference(e.content, require_intent=False)
        for e in topic.entries.values()
        if not e.scope and not e.exceptions
    }
    sources = {s.content: s.evidence for s in signals}
    requested = set(sources) - existing
    patches, conflicts = [], []
    for variants in _RULES.values():
        candidates = requested.intersection(variants)
        if not candidates:
            continue
        if topic.pins or len(candidates) > 1 or existing.intersection(variants):
            conflicts.extend(sorted(candidates))
        else:
            value = candidates.pop()
            patches.append(
                Patch(
                    "ADD",
                    content=value,
                    reason="explicit preference",
                    basis="user",
                    evidence=sources[value],
                    sources=next(s.sources for s in signals if s.content == value),
                )
            )
    note = "Review preferences: " + " ".join(conflicts) if conflicts else None
    return patches, note


def preference_dimension(canonical):
    return next((key for key, values in _RULES.items() if canonical in values), None)
