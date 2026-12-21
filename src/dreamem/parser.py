import json
import re
from dataclasses import asdict
from datetime import date
from typing import get_args

import yaml

from .config import TopicType
from .models import Basis, Entry, Frontmatter, Pin, Topic

HEADER = re.compile(
    r"---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|$)", re.MULTILINE | re.DOTALL
)
MARKER = re.compile(r"<!--\s*/?(?:entry|pin):")
BLOCK = re.compile(
    r"<!-- pin:(?P<p>[\w-]+) -->.*?<!-- /pin:(?P=p) -->"
    r"|<!-- entry:(?P<e>[\w-]+) created:(?P<c>[\d-]+) updated:(?P<u>[\d-]+) -->"
    r"(?P<body>.*?)<!-- /entry:(?P=e) -->(?P<ending>\r?\n(?=<!-- entry:|\Z))?",
    re.DOTALL,
)
RELATIVE = re.compile(
    r"昨天|前天|上周|上个月|最近几天|明天|下周|\b(?:yesterday|last week|tomorrow|next week)\b",
    re.IGNORECASE,
)


# Keep the existing entry delimiter readable by older Dreamem installations.
EVIDENCE = re.compile(r"<!-- dreamem:basis=(\w+)(?: (.*?))? -->\r?\n")


META = re.compile(r"<!-- dreamem:meta (.*?) -->\r?\n")
SOURCE = re.compile(r"src:[0-9a-f]{24}|turn:[0-9a-f]{16}")


def metadata(scope="", exceptions="", last_verified=None, sources=()):
    for value in (scope, exceptions):
        if (
            not isinstance(value, str)
            or len(value) > 160
            or any(x in value for x in ("<!--", "-->", "\r", "\n"))
            or len(value.splitlines()) > 1
        ):
            raise ValueError("Scope and exceptions must be short single lines")
    if (
        not isinstance(sources, (tuple, list))
        or len(sources) > 8
        or any(not isinstance(s, str) or not SOURCE.fullmatch(s) for s in sources)
    ):
        raise ValueError("Expected at most eight src: or turn: references")
    return {
        "scope": scope,
        "exceptions": exceptions,
        "last_verified": as_date(last_verified) if last_verified is not None else None,
        "sources": tuple(dict.fromkeys(sources)),
    }


def validate_evidence(basis, evidence):
    if basis is not None and basis not in get_args(Basis):
        raise ValueError("Unknown memory basis")
    if (basis == "verified" and not evidence.strip()) or (evidence and not basis):
        raise ValueError("Verified notes need evidence and evidence needs a basis")
    if (
        len(evidence) > 240
        or len(evidence.splitlines()) > 1
        or any(token in evidence for token in ("<!--", "-->", "\r", "\n"))
    ):
        raise ValueError("Evidence must be one short line without comment delimiters")


class PinnedIntegrityError(ValueError):
    pass


def annotate(content: str, today: date) -> str:
    if MARKER.search(content) or "<!-- dreamem:" in content or not content.strip():
        raise ValueError("Entry must be nonempty and contain no block markers")
    if RELATIVE.search(content) and not re.search(
        r"（记录于 \d{4}-\d\d-\d\d）", content
    ):
        return content.rstrip() + f"（记录于 {today}）"
    return content


def as_date(value):
    return value if type(value) is date else date.fromisoformat(str(value))


def parse_header(text: str):
    match = HEADER.match(text)
    if not match:
        raise ValueError("Missing YAML frontmatter")
    try:
        data = yaml.safe_load(match[1])
        meta = Frontmatter(**{key: data[key] for key in Frontmatter.__annotations__})
        meta.updated = as_date(meta.updated)
        meta.last_used = as_date(meta.last_used)
        if (
            meta.type not in get_args(TopicType)
            or type(meta.pinned) is not bool
            or type(meta.hits) is not int
            or meta.hits < 0
            or not isinstance(meta.tags, list)
            or not all(
                isinstance(s, str) for s in [meta.name, meta.description, *meta.tags]
            )
        ):
            raise ValueError("Invalid fields")
    except (KeyError, TypeError, ValueError, yaml.YAMLError) as exc:
        raise ValueError("Invalid YAML frontmatter") from exc
    return meta, match[0], data | asdict(meta)


def parse(text: str) -> Topic:
    meta, header, original = parse_header(text)
    topic = Topic(meta, [], header, original)
    pos = len(topic.header)
    ids = set()
    for block in BLOCK.finditer(text, pos):
        manual = text[pos : block.start()]
        ident = block["p"] or block["e"]
        if ident in ids or MARKER.search(manual) or len(MARKER.findall(block[0])) != 2:
            raise ValueError("Duplicate, nested or malformed block")
        ids.add(ident)
        if manual:
            topic.blocks.append(manual)
        if block["p"]:
            topic.blocks.append(Pin(ident, block[0]))
        else:
            body = block["body"].removeprefix("\r\n").removeprefix("\n")
            basis, evidence = None, ""
            if origin := EVIDENCE.match(body):
                basis, evidence = origin[1], origin[2] or ""
                validate_evidence(basis, evidence)
                body = body[origin.end() :]
            extra = {}
            if origin := META.match(body):
                try:
                    extra = metadata(**json.loads(origin[1]))
                except (TypeError, ValueError) as exc:
                    raise ValueError("Invalid entry metadata") from exc
                body = body[origin.end() :]
            topic.blocks.append(
                Entry(
                    ident,
                    as_date(block["c"]),
                    as_date(block["u"]),
                    body.removesuffix("\n").removesuffix("\r"),
                    block[0].removesuffix(block["ending"] or ""),
                    block["ending"] or "",
                    basis,
                    evidence,
                    **extra,
                )
            )
        pos = block.end()
    if MARKER.search(text[pos:]):
        raise ValueError("Unmatched block marker")
    if text[pos:]:
        topic.blocks.append(text[pos:])
    return topic


def render(topic: Topic) -> str:
    data = topic.original | asdict(topic.meta)
    if topic.header and data == topic.original:
        header = topic.header
    else:
        header = (
            "---\n"
            + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=1000)
            + "---\n"
        )
    chunks = [header]
    for b in topic.blocks:
        if isinstance(b, str):
            chunks.append(b)
        elif b.raw:
            chunks.append(b.raw + (b.ending if isinstance(b, Entry) else ""))
        else:
            validate_evidence(b.basis, b.evidence)
            origin = ""
            if b.basis:
                detail = " " + b.evidence if b.evidence else ""
                origin = f"<!-- dreamem:basis={b.basis}{detail} -->\n"
            if extra := b.metadata():
                metadata(**extra)
                origin += (
                    "<!-- dreamem:meta "
                    + json.dumps(extra, ensure_ascii=False, separators=(",", ":"))
                    + " -->\n"
                )
            chunks.append(
                f"<!-- entry:{b.id} created:{b.created} updated:{b.updated} -->\n"
                f"{origin}{b.content}\n<!-- /entry:{b.id} -->{b.ending}"
            )
    return "".join(chunks)


def pin_hashes(topic: Topic):
    return [pin.digest for pin in topic.pins]


def verify_pins(before: list[str], after: str):
    if before != pin_hashes(parse(after)):
        raise PinnedIntegrityError("Pinned blocks changed")
