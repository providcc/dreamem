import re

PRIVATE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)",
    re.DOTALL,
)
TOKEN = re.compile(
    r"(?i)\b(?:sk-|lin_(?:api|oauth)_|gh[pousr]_|github_pat_|AKIA|ASIA|xox[baprs]-|AIza)[\w./+=-]{4,}"
    r"|\bBearer\s+[^\s,;\"']+"
    r"|eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
)
ASSIGNMENT = re.compile(
    r"""(?i)\b(?:[\w-]*(?:api[_-]?key|password|secret|access[_-]?token|auth[_-]?token|refresh[_-]?token|private[_-]?key))["']?\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\s,;]+)"""
)
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")


def redact(text: str) -> str:
    text = PRIVATE.sub("[REDACTED]", text)
    text = ASSIGNMENT.sub("[REDACTED]", TOKEN.sub("[REDACTED]", text))
    out, block = [], []
    delimiter = ""
    for line in text.splitlines():
        if block:
            block.append(line)
            if line.strip().startswith(delimiter):
                out.extend(["[code block omitted]"] if len(block) > 12 else block)
                block = []
        elif match := FENCE.match(line):
            delimiter = match[1]
            block.append(line)
        else:
            out.append(line)
    out.extend(["[code block omitted]"] if len(block) > 11 else block)
    return "\n".join(out).strip()


def has_secret(text: str) -> bool:
    return bool(PRIVATE.search(text) or TOKEN.search(text) or ASSIGNMENT.search(text))
