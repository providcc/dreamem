import json
import re
import time
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import date
from pathlib import Path
from uuid import uuid4

from . import git_ops
from .config import (
    DELETIONS,
    ERROR_LOG,
    INDEX_BYTES,
    INDEX_LINES,
    MAX_FILE_LINES,
    MAX_TOPIC_FILES,
    TARGET_LINES,
    memory_dir,
)
from .file_io import atomic, ensure_dedicated, lock, safe_path
from .models import Entry, Frontmatter, Topic
from .parser import (
    PinnedIntegrityError,
    annotate,
    parse,
    parse_header,
    pin_hashes,
    render,
    verify_pins,
)
from .preferences import preference_key
from .redactor import has_secret

NAME = re.compile(r"(profile|feedback|workflow|reference)_[a-z0-9][a-z0-9_-]{0,99}\.md")
INDEX = "MEMORY.md"
NOTICE = ".dream_notices.md"
IGNORE = f".store.lock\n.dream.lock\n{ERROR_LOG}\n.inbox/\n.tmp-*\n"


def validate(name, kind=None):
    match = NAME.fullmatch(name)
    if not match or (kind is not None and match[1] != kind):
        raise ValueError(
            "Expected <profile|feedback|workflow|reference>_<slug>.md matching type"
        )
    return match[1]


def index_for(catalog: dict[str, Frontmatter]):
    lines = [
        "# User Memory Index",
        "",
        "> Managed automatically by `dreamem`. Do not edit manually.",
        "",
    ]
    warning = "> Index truncated. Use umem_search to find omitted topics.\n"
    for name, meta in sorted(
        catalog.items(),
        key=lambda item: (not item[1].pinned, -item[1].last_used.toordinal(), item[0]),
    ):
        desc = " ".join(meta.description.split())[:140]
        pin = "[pinned]" if meta.pinned else ""
        line = f"- [{name[:-3]}]({name}) [{meta.type}]{pin} — {desc}"
        if (
            len(lines) + 2 > INDEX_LINES
            or len(("\n".join([*lines, line, warning])).encode()) > INDEX_BYTES
        ):
            lines.append(warning.rstrip())
            break
        lines.append(line)
    return "\n".join(lines) + "\n"


def new_topic(name, description, tags, today):
    return Topic(
        Frontmatter(
            name[:-3], description, validate(name), tags or [], False, 0, today, today
        )
    )


def add_block(topic, block):
    last = topic.blocks[-1] if topic.blocks else ""
    if not (isinstance(last, Entry) and last.ending) and not (
        isinstance(last, str) and last.endswith("\n")
    ):
        topic.blocks.append("\n")
    topic.blocks.append(block)


def new_id():
    return "e" + uuid4().hex[:12]


def line_count(topic):
    return len(render(topic).splitlines())


class Changes:
    """In-memory write set shared by CRUD, cold storage and Dream previews."""

    def __init__(self, root, today):
        self.root = root
        self.today = today
        self.files: dict[str, str | None] = {}
        self.catalog = {}
        self.archived = 0
        for name in self.names():
            path = safe_path(root, name)
            with path.open(encoding="utf8") as f:
                header = [f.readline()]
                for line in f:
                    header.append(line)
                    if line.rstrip() == "---":
                        break
            meta = parse_header("".join(header))[0]
            validate(name, meta.type)
            self.catalog[name] = meta

    def names(self, archive=False):
        folder = safe_path(self.root, "_archive") if archive else self.root
        return sorted(p.name for p in folder.glob("*.md") if NAME.fullmatch(p.name))

    def get(self, key):
        if key in self.files:
            return self.files[key]
        path = safe_path(self.root, key)
        try:
            return path.read_bytes().decode()
        except FileNotFoundError:
            return None

    def topic(self, name, archive=False):
        validate(name)
        raw = self.get(("_archive/" if archive else "") + name)
        if raw is None:
            raise ValueError(f"Topic not found: {name}")
        topic = parse(raw)
        validate(name, topic.meta.type)
        return topic

    def check_slot(self, name):
        if name not in self.catalog and len(self.catalog) >= MAX_TOPIC_FILES:
            raise ValueError(
                "25 active files. Merge into: " + ", ".join(sorted(self.catalog))
            )

    def notice(self, text):
        self.files[NOTICE] = (self.get(NOTICE) or "") + f"- {self.today} {text}\n"

    def merge(self, dest, blocks):
        used = set(dest.entries) | {p.id for p in dest.pins}
        for block in blocks:
            if isinstance(block, str):
                dest.blocks.append(block)
                continue
            if block.id in used:
                if not isinstance(block, Entry):
                    raise PinnedIntegrityError(f"Duplicate pin {block.id}")
                block = replace(block, id=new_id(), raw="")
            used.add(block.id)
            add_block(dest, block)

    def archive(self, name, topic, entries=None, *, removed=False):
        key = "_archive/" + name
        whole = entries is None
        self.archived += 1 if whole else len(entries)
        if self.get(key) is not None:
            dest = self.topic(name, True)
            self.merge(dest, topic.blocks if whole else entries)
            if whole:
                dest.meta = deepcopy(topic.meta)
        elif whole:
            dest = topic
        else:
            dest = Topic(deepcopy(topic.meta))
            self.merge(dest, entries)
        self.files[key] = render(dest)
        parse(self.files[key])
        if whole:
            self.files[name] = None
            self.catalog.pop(name)
        elif not removed:
            for entry in entries:
                topic.blocks.remove(entry)

    def put(self, name, topic, *, restoring=False):
        self.check_slot(name)
        previous = self.topic(name) if name in self.catalog else None
        if previous and previous.meta.pinned:
            raise PinnedIntegrityError(f"{name} is pinned. Edit manually.")
        if line_count(topic) > MAX_FILE_LINES:
            evicted = []
            # A restore must keep the entire requested selection, including
            # entries that merge() gave fresh IDs to avoid collisions.
            candidates = topic.entries
            if restoring:
                candidates = previous.entries if previous else {}
            for entry in sorted(
                candidates.values(), key=lambda e: (e.updated, e.created)
            ):
                if line_count(topic) <= TARGET_LINES:
                    break
                topic.blocks.remove(entry)
                evicted.append(entry)
            remaining = line_count(topic)
            if restoring and remaining > MAX_FILE_LINES:
                raise CapacityError(
                    f"Cannot restore {name} within {MAX_FILE_LINES} lines. "
                    "Restore fewer entries or shorten the content manually."
                )
            if remaining > TARGET_LINES and not restoring:
                self.notice(
                    f"{name} pinned/manual content exceeds 85 lines. Review manually."
                )
            if remaining > MAX_FILE_LINES:
                raise CapacityError(
                    f"{name} cannot fit within 100 lines. Review manually."
                )
            if evicted:
                self.archive(name, topic, evicted, removed=True)
        raw = render(topic)
        expected = pin_hashes(previous) if previous else []
        if restoring:
            expected.extend(pin_hashes(topic)[len(expected) :])
        verify_pins(expected, raw)
        self.files[name] = raw
        self.catalog[name] = topic.meta

    def cold_archive(self):
        for name, meta in list(self.catalog.items()):
            if meta.pinned:
                continue
            grace = 60 if meta.type == "profile" else 0
            inactive = (self.today - max(meta.updated, meta.last_used)).days
            if (meta.hits < 3 and inactive >= 120 + grace) or (
                self.today - meta.last_used
            ).days >= 180 + grace:
                self.archive(name, self.topic(name))
                continue
            raw = self.get(name)
            if len(raw.splitlines()) > 70:
                topic = parse(raw)
                expired = [
                    e
                    for e in topic.entries.values()
                    if (self.today - e.updated).days >= 180
                ]
                if expired:
                    self.archive(name, topic, expired)
                    self.put(name, topic)
        return self.archived

    def flush(self, message):
        self.files[INDEX] = index_for(self.catalog)
        changed = {}
        for key, value in self.files.items():
            path = safe_path(self.root, key)
            old = path.read_bytes().decode() if path.exists() else None
            if value != old:
                changed[key] = old
        try:
            for key in changed:
                path = self.root / key
                if self.files[key] is None:
                    path.unlink()
                else:
                    atomic(path, self.files[key])
            git_ops.commit(self.root, list(changed), message)
        except Exception:
            for key, old in changed.items():
                path = self.root / key
                if old is None:
                    path.unlink(missing_ok=True)
                else:
                    atomic(path, old)
            raise


class CapacityError(ValueError):
    pass


class Store:
    def __init__(self, root=None, today=None):
        self.root = Path(root) if root else memory_dir()
        self.today = today or date.today()

    @contextmanager
    def transaction(self, message):
        if not (self.root / ".store.lock").exists():
            ensure_dedicated(self.root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with lock(safe_path(self.root, ".store.lock")):
            ensure_dedicated(self.root)
            for name in (".inbox", "_archive"):
                safe_path(self.root, name).mkdir(mode=0o700, exist_ok=True)
            changes = Changes(self.root, self.today)
            git_ops.initialize(self.root)
            ignored = changes.get(".gitignore") or ""
            missing = [
                rule for rule in IGNORE.splitlines() if rule not in ignored.splitlines()
            ]
            if missing:
                changes.files[".gitignore"] = (
                    ignored + ("\n" if ignored else "") + "\n".join(missing) + "\n"
                )
            if changes.get(INDEX) is None:
                changes.flush("init: user memory")
                changes.files.clear()
            try:
                yield changes
            except CapacityError:
                if NOTICE not in changes.files:
                    raise
                changes.files = {NOTICE: changes.files[NOTICE]}
                changes.catalog = Changes(self.root, self.today).catalog
                changes.flush("notice: capacity exceeded")
                raise
            if message:
                changes.flush(message)

    def init(self):
        with self.transaction("index: rebuild") as tx:
            return index_for(tx.catalog)

    def read(self, filenames):
        with self.transaction(None) as tx:
            topics = {name: tx.topic(name) for name in filenames}
            result = {}
            for name, topic in topics.items():
                topic.meta.hits += 1
                topic.meta.last_used = self.today
                raw = render(topic)
                verify_pins(pin_hashes(topic), raw)
                atomic(self.root / name, raw)
                result[name] = raw
            return result

    def save(
        self, filename, type, description, entry_content, entry_id=None, tags=None
    ):
        validate(filename, type)
        description = " ".join(description.split())
        if not description:
            raise ValueError("Description must be non-empty")
        if has_secret(entry_content) or has_secret(description):
            raise ValueError("Refusing to store secrets or credentials in user memory")
        if tags is not None:
            if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
                raise ValueError("tags must be a list of strings")
            tags = list(dict.fromkeys(t.strip() for t in tags if t.strip()))
        content = annotate(entry_content, self.today)
        with self.transaction(f"save: {filename}") as tx:
            tx.check_slot(filename)
            if filename in tx.catalog:
                topic = tx.topic(filename)
                topic.meta.description = description
                if tags is not None:
                    topic.meta.tags = tags
            else:
                topic = new_topic(filename, description, tags, self.today)
            if entry_id:
                old = mutable(topic, entry_id)
                topic.blocks[topic.blocks.index(old)] = replace(
                    old, content=content, updated=self.today, raw=""
                )
                old_key = preference_key(old.content)
                if old_key and old_key != preference_key(content):
                    _record_deleted_keys(tx, {old_key})
            else:
                entry_id = new_id()
                add_block(topic, Entry(entry_id, self.today, self.today, content))
            topic.meta.updated = self.today
            tx.put(filename, topic)
            return {
                "filename": filename,
                "entry_id": entry_id,
                "archived": entry_id not in topic.entries,
            }

    def delete(self, filename, entry_id=None):
        with self.transaction(f"delete: {filename}") as tx:
            topic = tx.topic(filename)
            if topic.meta.pinned or (not entry_id and topic.pins):
                raise PinnedIntegrityError("Pinned content. Edit manually.")
            if entry_id:
                entry = mutable(topic, entry_id)
                removed = [entry]
                topic.blocks.remove(entry)
                topic.meta.updated = self.today
                tx.put(filename, topic)
            else:
                removed = topic.entries.values()
                tx.archive(filename, topic)
            # Commit the cutoff with the deletion, never the original utterance.
            keys = {key for entry in removed if (key := preference_key(entry.content))}
            if keys:
                _record_deleted_keys(tx, keys)
        return filename

    def run_cold_archive(self):
        with self.transaction("archive: cold topics and entries") as tx:
            return tx.cold_archive()

    def search(self, keyword, include_archive=True):
        words = keyword.casefold().split()
        if not words:
            raise ValueError("Provide at least one keyword")
        results = []
        with self.transaction(None) as tx:
            for archive in [False, True] if include_archive else [False]:
                for name in tx.names(archive):
                    raw = tx.get(("_archive/" if archive else "") + name)
                    text = raw.casefold()
                    if all(w in text for w in words):
                        pos = text.index(words[0])
                        desc = ""
                        if not archive and name in tx.catalog:
                            desc = tx.catalog[name].description
                        else:
                            try:
                                desc = parse_header(raw)[0].description
                            except ValueError:
                                desc = ""
                        results.append(
                            {
                                "filename": name,
                                "source": "archive" if archive else "active",
                                "description": desc,
                                "snippet": raw[max(0, pos - 60) : pos + 120],
                            }
                        )
        return results

    def restore(self, filename, entry_id=None):
        with self.transaction(f"restore: {filename}") as tx:
            tx.check_slot(filename)
            cold = tx.topic(filename, True)
            key = "_archive/" + filename
            topic = (
                tx.topic(filename)
                if filename in tx.catalog
                else Topic(deepcopy(cold.meta))
            )
            if entry_id:
                entry = mutable(cold, entry_id)
                cold.blocks.remove(entry)
                tx.merge(topic, [replace(entry, updated=self.today, raw="")])
                tx.files[key] = (
                    render(cold)
                    if cold.entries or cold.pins or "".join(cold.manual_blocks).strip()
                    else None
                )
            else:
                if filename in tx.catalog:
                    tx.merge(topic, cold.blocks)
                else:
                    topic = cold
                tx.files[key] = None
            topic.meta.updated = topic.meta.last_used = self.today
            tx.put(filename, topic, restoring=True)
        return filename


def _record_deleted_keys(tx, keys):
    try:
        cutoffs = json.loads(tx.get(DELETIONS) or "{}")
        if not isinstance(cutoffs, dict):
            cutoffs = {}
    except ValueError:
        cutoffs = {}
    cutoffs.update(dict.fromkeys(keys, time.time_ns()))
    tx.files[DELETIONS] = json.dumps(cutoffs, indent=2) + "\n"


def mutable(topic, ident):
    if topic.meta.pinned or any(pin.id == ident for pin in topic.pins):
        raise PinnedIntegrityError("Pinned content. Edit manually.")
    if ident not in topic.entries:
        raise ValueError("Unknown entry ID")
    return topic.entries[ident]
