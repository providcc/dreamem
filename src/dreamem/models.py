from dataclasses import dataclass, field
from datetime import date
from hashlib import sha256
from typing import Literal

from .config import TopicType


@dataclass
class Frontmatter:
    name: str
    description: str
    type: TopicType
    tags: list[str]
    pinned: bool
    hits: int
    last_used: date
    updated: date


@dataclass(frozen=True)
class Pin:
    id: str
    raw: str

    @property
    def content(self):
        return self.raw.split("-->", 1)[1].rsplit("<!--", 1)[0].strip()

    @property
    def digest(self):
        return sha256(self.raw.encode()).hexdigest()


Basis = Literal["user", "verified", "inferred"]


@dataclass(frozen=True)
class Entry:
    id: str
    created: date
    updated: date
    content: str
    raw: str = ""
    ending: str = "\n"
    basis: Basis | None = None
    evidence: str = ""

    @property
    def revision(self):
        # Reads update topic counters, not the entry's content revision.
        fields = (self.id, self.content, self.basis or "", self.evidence)
        return sha256(repr(fields).encode()).hexdigest()[:24]


@dataclass
class Topic:
    meta: Frontmatter
    blocks: list[str | Pin | Entry] = field(default_factory=list)
    header: str = ""
    original: dict = field(default_factory=dict)

    @property
    def entries(self):
        return {b.id: b for b in self.blocks if isinstance(b, Entry)}

    @property
    def pins(self):
        return [b for b in self.blocks if isinstance(b, Pin)]

    @property
    def manual_blocks(self):
        return [b for b in self.blocks if isinstance(b, str)]


@dataclass
class Signal:
    target: str
    content: str
    confidence: float
    is_project_specific: bool
    tags: list[str] = field(default_factory=list)
    description: str = ""
    evidence: str = ""


@dataclass
class Patch:
    op: Literal["ADD", "UPDATE", "RETIRE", "NOOP"]
    target_id: str | None = None
    content: str = ""
    reason: str = ""
    basis: Basis | None = None
    evidence: str = ""
