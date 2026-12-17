"""Offline fallback for explicit response preferences missed by the host agent."""

import re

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
        "默认简短回复。": r"(?:回答|回复)(?:保持|尽量)?(?:简洁|简短)|(?:short|concise) (?:answers|replies)|be concise",
        "默认详细回复。": r"(?:回答|回复)(?:尽量)?详细|detailed (?:answers|replies)",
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
            )
    return list(found.values())


def plan_patches(topic, signals):
    """Leave contradictions and protected text for review, never guess a replacement."""
    existing = {
        preference(e.content, require_intent=False) for e in topic.entries.values()
    }
    requested = {s.content for s in signals} - existing
    patches, conflicts = [], []
    for variants in _RULES.values():
        candidates = requested.intersection(variants)
        if not candidates:
            continue
        if topic.pins or len(candidates) > 1 or existing.intersection(variants):
            conflicts.extend(sorted(candidates))
        else:
            patches.append(
                Patch("ADD", content=candidates.pop(), reason="explicit preference")
            )
    note = "Review preferences: " + " ".join(conflicts) if conflicts else None
    return patches, note
