import json
import logging
import re
import time
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from dataclasses import replace
from datetime import date
from pathlib import Path
from uuid import uuid4

from . import git_ops, pending
from . import sources as local_sources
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
from .file_io import atomic, ensure_dedicated, inbox_dir, lock, parse_cutoffs, safe_path
from .models import Entry, Frontmatter, Topic
from .parser import (
    PinnedIntegrityError,
    annotate,
    metadata,
    parse,
    parse_header,
    pin_hashes,
    render,
    validate_evidence,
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


def index_for(catalog: dict[str, Frontmatter], pending_count=0):
    lines = [
        "# User Memory Index",
        "",
        "> Managed automatically by `dreamem`. Do not edit manually.",
        "",
    ]
    if pending_count:
        lines.append(f"> Pending reviews: {pending_count}. Use umem_list(review=true).")
    warning = "> Index truncated. Use umem_search to find omitted topics.\n"
    for name, meta in sorted(
        catalog.items(),
        key=lambda item: (
            not item[1].pinned,
            -max(item[1].last_used, item[1].updated).toordinal(),
            -item[1].hits,
            item[0],
        ),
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
        self.locators = {}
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

    def topics(self):
        return {name: self.topic(name) for name in sorted(self.catalog)}

    def searchable_archive(self):
        # A damaged historical note must not make the active store unsearchable.
        # Check paths outside the recovery block. Writes and restore stay strict.
        topics = {}
        for name in self.names(True):
            path = safe_path(self.root / "_archive", name)
            try:
                topic = parse(path.read_bytes().decode())
                validate(name, topic.meta.type)
            except ValueError:
                logging.getLogger(__name__).warning(
                    "Skipping invalid archive: %s", name
                )
                continue
            topics[name] = topic
        return topics

    def check_slot(self, name):
        if name not in self.catalog and len(self.catalog) >= MAX_TOPIC_FILES:
            raise ValueError(
                "25 active files. Merge into: " + ", ".join(sorted(self.catalog))
            )

    def notice(self, text):
        current = self.get(NOTICE) or ""
        line = f"- {self.today} {text}\n"
        if line not in current:
            self.files[NOTICE] = current + line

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
            # Keep the entry addressable until its outstanding dispute is resolved.
            for item in pending.load(self.get(pending.PENDING)):
                for ref in item["refs"]:
                    filename, _, ident = ref.partition("#")
                    if filename == name:
                        candidates.pop(ident, None)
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

    def protected_reviews(self):
        return {
            r.split("#")[0]
            for issue in pending.load(self.get(pending.PENDING))
            for r in issue["refs"]
        }

    def cold_archive(self):
        disputed = self.protected_reviews()
        for name, meta in list(self.catalog.items()):
            if meta.pinned or name in disputed:
                continue
            grace = 60 if meta.type == "profile" else 0
            inactive = (self.today - max(meta.updated, meta.last_used)).days
            if (meta.hits < 3 and inactive >= 120 + grace) or inactive >= 180 + grace:
                topic = self.topic(name)
                if not topic.pins:
                    self.archive(name, topic)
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
        self.files[INDEX] = index_for(
            self.catalog, len(pending.load(self.get(pending.PENDING)))
        )
        registry = local_sources.plan_registry(self)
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
            if registry:
                local_sources.write_local(registry[0], registry[2])
            git_ops.commit(self.root, list(changed), message)
        except Exception:
            for key, old in changed.items():
                path = self.root / key
                if old is None:
                    path.unlink(missing_ok=True)
                else:
                    atomic(path, old)
            if registry:
                local_sources.write_local(registry[0], registry[1])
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
            safe_path(self.root, "_archive").mkdir(mode=0o700, exist_ok=True)
            inbox_dir(self.root).mkdir(mode=0o700, parents=True, exist_ok=True)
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
            return index_for(tx.catalog, len(pending.load(tx.get(pending.PENDING))))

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

    def _preview(
        self,
        filename,
        description,
        tags,
        content,
        entry_id,
        expected_revision,
        scope,
        exceptions,
        extra,
    ):
        from .knowledge import review
        from .retrieval import search

        active, _, disputes = self._snapshot(False)
        hits = search(
            active,
            {},
            content,
            limit=5,
            mode="related",
            issues=disputes + review(active, self.today),
        )
        # Add a proposal only to this read-only snapshot. Compare it with all
        # topics, including exact duplicates outside the top search results.
        target = active.setdefault(
            filename, new_topic(filename, description, tags, self.today)
        )
        if entry_id:
            old = mutable(target, entry_id, expected_revision)
            target.blocks.remove(old)
            if scope is None:
                extra["scope"] = old.scope
            if exceptions is None:
                extra["exceptions"] = old.exceptions
        target.blocks.append(
            Entry("@proposal", self.today, self.today, content, **extra)
        )
        proposal = f"{filename}#@proposal"
        issues = [i for i in review(active, self.today) if proposal in i["refs"]]
        names = {filename, *(r["filename"] for r in hits)}
        issues.extend(
            i
            for i in disputes
            if not i["refs"] or any(r.partition("#")[0] in names for r in i["refs"])
        )
        return {"preview": True, "candidates": hits, "issues": issues}

    def save(
        self,
        filename,
        type,
        description,
        entry_content,
        entry_id=None,
        tags=None,
        *,
        basis=None,
        evidence="",
        expected_revision=None,
        scope=None,
        exceptions=None,
        last_verified=None,
        sources=None,
        resolve_review=None,
        preview=False,
    ):
        validate(filename, type)
        extra = metadata(
            scope or "",
            exceptions or "",
            last_verified,
            sources if sources is not None else (),
        )
        if extra["last_verified"] and basis != "verified":
            raise ValueError(
                "An explicit verification date requires verified basis and evidence"
            )
        if extra["last_verified"] and extra["last_verified"] > self.today:
            raise ValueError("Verification cannot be in the future")
        if resolve_review and entry_id and not expected_revision:
            raise ValueError("Resolving an existing entry requires expected_revision")
        description = " ".join(description.split())
        if not description:
            raise ValueError("Description must be non-empty")
        validate_evidence(basis, evidence)
        if expected_revision is not None and not entry_id:
            raise ValueError("expected_revision requires an entry_id")
        if tags is not None:
            if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
                raise ValueError("tags must be a list of strings")
            tags = list(dict.fromkeys(t.strip() for t in tags if t.strip()))
        if any(
            has_secret(v)
            for v in (
                entry_content,
                description,
                evidence,
                scope or "",
                exceptions or "",
                *(tags or []),
            )
        ):
            raise ValueError("Refusing to store secrets or credentials in user memory")
        content = annotate(entry_content, self.today)
        if preview:
            return self._preview(
                filename,
                description,
                tags,
                content,
                entry_id,
                expected_revision,
                scope,
                exceptions,
                extra,
            )
        with self.transaction(f"save: {filename}") as tx:
            tx.check_slot(filename)
            if filename in tx.catalog:
                topic = tx.topic(filename)
                topic.meta.description = description
                if tags is not None:
                    topic.meta.tags = tags
            else:
                topic = new_topic(filename, description, tags, self.today)
            old = mutable(topic, entry_id, expected_revision) if entry_id else None
            if topic.meta.pinned:
                raise PinnedIntegrityError(f"{filename} is pinned. Edit manually.")
            # Compare inside the store lock. Retry after a lost response is safe.
            if old is None:
                for current in topic.entries.values():
                    if current.content.strip() == content.strip() and (
                        current.scope,
                        current.exceptions,
                    ) == (extra["scope"], extra["exceptions"]):
                        if resolve_review:
                            raise ValueError(
                                "Resolve using the existing entry ID and revision"
                            )
                        return {
                            "filename": filename,
                            "entry_id": current.id,
                            "archived": False,
                            "duplicate": True,
                            "revision": current.revision,
                        }
            newly_verified = basis == "verified"
            if old:
                if scope is None:
                    extra["scope"] = old.scope
                if exceptions is None:
                    extra["exceptions"] = old.exceptions
                if (old.content, old.scope, old.exceptions) == (
                    content,
                    extra["scope"],
                    extra["exceptions"],
                ):
                    if basis is None:
                        basis, evidence = old.basis, old.evidence
                        if last_verified is None:
                            extra["last_verified"] = old.last_verified
                    if sources is None:
                        extra["sources"] = old.sources
            if newly_verified and extra["last_verified"] is None:
                extra["last_verified"] = self.today
            if old:
                new = replace(
                    old,
                    content=content,
                    updated=self.today,
                    raw="",
                    basis=basis,
                    evidence=evidence,
                    **extra,
                )
                topic.blocks[topic.blocks.index(old)] = new
                old_key = preference_key(old.content)
                if old_key and old_key != preference_key(content):
                    _record_deleted_keys(tx, {old_key})
            else:
                entry_id = new_id()
                new = Entry(
                    entry_id,
                    self.today,
                    self.today,
                    content,
                    basis=basis,
                    evidence=evidence,
                    **extra,
                )
                add_block(topic, new)
            if resolve_review:
                if new.basis != "user" or new.scope or new.exceptions:
                    raise ValueError("Resolve the matching global user preference only")
                rejected, accepted = pending.resolve(
                    tx, resolve_review, f"{filename}#{entry_id}", content
                )
                if rejected:
                    _record_deleted_keys(tx, rejected)
                if sources is None and accepted:
                    cited = tuple(dict.fromkeys((*new.sources, *accepted)))[-8:]
                    index = topic.blocks.index(new)
                    new = replace(new, sources=cited)
                    topic.blocks[index] = new
            topic.meta.updated = self.today
            tx.put(filename, topic)
            if resolve_review and entry_id not in topic.entries:
                raise ValueError("Resolved entry must fit in the active topic")
            return {
                "filename": filename,
                "entry_id": entry_id,
                "archived": entry_id not in topic.entries,
                "revision": new.revision,
            }

    def delete(self, filename, entry_id=None, *, expected_revision=None):
        if expected_revision is not None and not entry_id:
            raise ValueError("expected_revision requires an entry_id")
        with self.transaction(f"delete: {filename}") as tx:
            topic = tx.topic(filename)
            if topic.meta.pinned or (not entry_id and topic.pins):
                raise PinnedIntegrityError("Pinned content. Edit manually.")
            if entry_id:
                entry = mutable(topic, entry_id, expected_revision)
                removed = [entry]
                topic.blocks.remove(entry)
                topic.meta.updated = self.today
                tx.put(filename, topic)
            else:
                removed = topic.entries.values()
                for entry in removed:
                    if entry.sources:
                        topic.blocks[topic.blocks.index(entry)] = replace(
                            entry, raw="", sources=()
                        )
                tx.archive(filename, topic)
            pending.forget(tx, filename, entry_id)
            # Commit the cutoff with the deletion, never the original utterance.
            keys = {key for entry in removed if (key := preference_key(entry.content))}
            if keys:
                _record_deleted_keys(tx, keys)
        return filename

    def dismiss(self, review_id):
        with self.transaction("review: keep current preference") as tx:
            from .knowledge import known_preferences

            active = known_preferences(tx.topics())
            keep = {preference_key(v) for group in active.values() for v, _, _ in group}
            rejected, _ = pending.resolve(tx, review_id)
            rejected -= keep
            if rejected:
                _record_deleted_keys(tx, rejected)

    def run_cold_archive(self):
        with self.transaction("archive: cold topics and entries") as tx:
            return tx.cold_archive()

    def _snapshot(self, include_archive):
        # A lookup must not initialize an absent store or update usage counters.
        ensure_dedicated(self.root)
        guard = safe_path(self.root, ".store.lock")
        with lock(guard) if guard.exists() else nullcontext():
            tx = Changes(self.root, self.today)
            return (
                tx.topics(),
                tx.searchable_archive() if include_archive else {},
                pending.load(tx.get(pending.PENDING)),
            )

    def search(
        self, keyword, include_archive=True, *, limit=None, mode="exact", alternatives=2
    ):
        from .knowledge import review
        from .retrieval import search

        active, cold, open_reviews = self._snapshot(include_archive)
        return search(
            active,
            cold,
            keyword,
            limit,
            mode=mode,
            alternatives=alternatives,
            issues=open_reviews + review(active, self.today),
        )

    def review(self, focus=None, *, guide=False):
        result = self._review(focus)
        if guide:
            result["guidance"] = [
                "Review only what could change the next decision. Read linked notes and compare origins, dates, scope and exceptions.",
                "Treat related matches and differing defaults as leads. Leave disputes open when evidence is missing. Keep protected text unchanged.",
                "Use preview before merging. Correct by ID and current revision. For an incoming conflict pass its review_id as resolve_review only after verification.",
                "Recheck the result. Suggest a skill only for a reusable workflow supported by independent examples.",
            ]
        return result

    def _review(self, focus):
        from .knowledge import connections, review
        from .retrieval import search

        topics, _, open_reviews = self._snapshot(False)
        links = connections(topics)
        issues = open_reviews + review(topics, self.today)
        if focus is None:
            return {"issues": issues, "related": links}
        hits = search(topics, {}, focus, limit=5, mode="related", issues=issues)
        names = {row["filename"] for row in hits}
        for item in open_reviews:
            fields = " ".join(
                [
                    item["dimension"],
                    item["review_id"],
                    *item["choices"],
                    *item["evidence"],
                    *item["sources"],
                ]
            )
            if all(term in fields.casefold() for term in focus.casefold().split()):
                names.update(r.partition("#")[0] for r in item["refs"])
        names.update(other for row in hits for other in row.get("related", []))
        return {
            "notes": hits,
            "related": {n: links[n] for n in sorted(names) if n in links},
            "issues": [
                i
                for i in issues
                if not i["refs"] or any(ref.split("#")[0] in names for ref in i["refs"])
            ],
        }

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
    cutoffs = parse_cutoffs(tx.get(DELETIONS))
    cutoffs.update(dict.fromkeys(keys, time.time_ns()))
    tx.files[DELETIONS] = json.dumps(cutoffs, indent=2) + "\n"


def mutable(topic, ident, expected_revision=None):
    if topic.meta.pinned or any(pin.id == ident for pin in topic.pins):
        raise PinnedIntegrityError("Pinned content. Edit manually.")
    if ident not in topic.entries:
        raise ValueError("Unknown entry ID")
    current = topic.entries[ident]
    if expected_revision is not None and current.revision != expected_revision:
        raise ValueError("Entry changed. Read the latest version before editing.")
    return current
