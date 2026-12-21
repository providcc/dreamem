import json
import re
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime

from . import pending as reviews
from .config import DELETIONS, MAX_TOPIC_FILES, TURN_BREAK, memory_dir
from .file_io import inbox_files, log_error, parse_cutoffs
from .hook import STATE, due
from .knowledge import known_preferences, review
from .models import Entry, Patch
from .parser import annotate
from .preferences import (
    extract_signals,
    is_deleted_turn,
    plan_patches,
    preference,
    preference_dimension,
    preference_key,
    turn_ref,
)
from .redactor import redact
from .sources import load_batch, local_file
from .store import (
    NAME,
    Changes,
    Store,
    _record_deleted_keys,
    add_block,
    ensure_dedicated,
    lock,
    new_id,
    new_topic,
    safe_path,
)


def words(obj):
    return set(
        re.findall(
            r"[a-z0-9]+|[\u4e00-\u9fff]",
            " ".join([*obj.tags, obj.description]).casefold(),
        )
    )


def route_signals(signals, tx):
    catalog = dict(tx.catalog)
    groups = {}
    for signal in signals:
        if signal.is_project_specific or signal.confidence < 0.75:
            continue
        name = signal.target.removeprefix("NEW:")
        if not NAME.fullmatch(name):
            continue
        if name not in catalog:
            if not signal.target.startswith("NEW:"):
                continue
            wanted = words(signal)
            scores = {}
            for key, meta in catalog.items():
                if meta.type != name.split("_")[0]:
                    continue
                existing = words(meta)
                scores[key] = len(existing & wanted) / max(1, len(existing | wanted))
            if scores and max(scores.values()) >= 0.5:
                name = max(scores, key=scores.get)
            elif len(catalog) >= MAX_TOPIC_FILES:
                tx.notice(
                    f"{name}: no matching topic and all slots are in use. Review manually."
                )
                continue
            else:
                catalog[name] = new_topic(
                    name, signal.description, signal.tags, tx.today
                ).meta
        if catalog[name].pinned:
            tx.notice(
                f"{name} is pinned. Review signal: {redact(signal.content)[:300]}"
            )
            continue
        groups.setdefault(name, []).append(signal)
    return groups


def apply_entry_patches(tx, name, topic, patches):
    if topic.meta.pinned:
        return []
    mutable = topic.entries
    reasons = []
    for patch in patches:
        target = patch.target_id
        if patch.op == "NOOP" or (target is not None and target not in mutable):
            continue
        if patch.op == "ADD" and target is None:
            content = annotate(redact(patch.content), tx.today)
            add_block(
                topic,
                Entry(
                    new_id(),
                    tx.today,
                    tx.today,
                    content,
                    basis=patch.basis,
                    evidence=patch.evidence,
                    sources=patch.sources,
                ),
            )
        elif patch.op in ("UPDATE", "RETIRE") and target in mutable:
            old = mutable.pop(target)
            if patch.op == "RETIRE":
                tx.archive(name, topic, [old])
            else:
                content = annotate(redact(patch.content), tx.today)
                topic.blocks[topic.blocks.index(old)] = replace(
                    old,
                    content=content,
                    updated=tx.today,
                    last_verified=None,
                    raw="",
                    basis=patch.basis,
                    evidence=patch.evidence,
                    sources=patch.sources,
                )
        else:
            continue
        reason = " ".join(redact(patch.reason).split())[:100]
        reasons.append(f"{patch.op} {reason}".strip())
    if reasons:
        topic.meta.updated = tx.today
        tx.put(name, topic)
    return reasons


def _reaffirm(tx, name, block, sources):
    """A repeated preference is still in use, even if it needs no correction."""
    meta = tx.catalog[name]
    if meta.pinned or (block is not None and not isinstance(block, Entry)):
        return
    topic = tx.topic(name)
    combined = tuple(dict.fromkeys((*block.sources, *sources)))[-8:] if block else ()
    if block is not None and (block.updated < tx.today or block.sources != combined):
        entry = topic.entries[block.id]
        topic.blocks[topic.blocks.index(entry)] = replace(
            entry, updated=tx.today, raw="", sources=combined
        )
    elif meta.last_used >= tx.today:
        return
    topic.meta.last_used = max(meta.last_used, tx.today)
    tx.put(name, topic)


def reconcile(tx, signals, changes):
    """Only explicit user statements can supersede a single unprotected inference."""
    incoming = {}
    other = []
    for signal in signals:
        if signal.is_project_specific or signal.confidence < 0.75:
            continue
        dimension = preference_dimension(signal.content)
        if not dimension:
            other.append(signal)
        else:
            incoming.setdefault(dimension, {})[signal.content] = signal
    if not incoming:
        return other
    known = known_preferences(tx.topics())
    for dim, options in incoming.items():
        matches = known.get(dim, [])
        disputed = any(
            i["dimension"] == dim for i in reviews.load(tx.get(reviews.PENDING))
        )
        if not disputed and not matches and len(options) == 1:
            other.extend(options.values())
            continue
        if not disputed and len(options) == 1 and matches:
            value = next(iter(options))
            previous, name, block = matches[0]
            if (
                len(matches) == 1
                and isinstance(block, Entry)
                and block.basis == "inferred"
                and not (block.scope or block.exceptions)
                and not tx.catalog[name].pinned
            ):
                topic = tx.topic(name)
                patch = Patch(
                    "UPDATE",
                    block.id,
                    value,
                    "explicit user correction",
                    basis="user",
                    evidence=options[value].evidence,
                    sources=options[value].sources,
                )
                reasons = apply_entry_patches(tx, name, topic, [patch])
                if previous != value:
                    _record_deleted_keys(tx, {preference_key(previous)})
                changes.setdefault(name, []).extend(reasons)
                continue
            if all(old == value for old, _, _ in matches):
                for _, topic_name, entry in matches:
                    _reaffirm(tx, topic_name, entry, options[value].sources)
                continue
        refs = [f"{n}#{b.id}" if b else n for _, n, b in matches]
        reviews.record(tx, dim, refs, options)
        tx.notice(
            f"Review {dim} preferences: {' '.join(sorted(options))} {' '.join(refs)}".strip()
        )
    return other


def snapshot(root):
    files = [
        safe_path(root, DELETIONS),
        safe_path(root, reviews.PENDING),
        *root.glob("*.md"),
        *safe_path(root, "_archive").glob("*.md"),
    ]
    return {
        p: (p.stat().st_ino, p.stat().st_mtime_ns, p.stat().st_size)
        for p in files
        if p.exists() and not p.is_symlink()
    }


def _read_inbox_bytes(path) -> bytes:
    with path.open("rb") as f:
        return f.read(65536)


def inbox_turns(inbox, deletions):
    for raw, recorded_ns in inbox.values():
        text = raw.decode("utf-8", errors="replace")[:4000]
        for turn in text.split(TURN_BREAK):
            if not is_deleted_turn(turn, recorded_ns, deletions):
                yield turn


def dream(*, force=False, dry_run=False, now=None):
    now = now or datetime.now().astimezone()
    root = memory_dir()
    ensure_dedicated(root)
    if not root.exists():
        if dry_run or not force:
            return None
        Store(root, now.date()).init()
    guard = safe_path(root, ".dream.lock")
    # Preview must never create even a lock file.
    try:
        with nullcontext() if dry_run and not guard.exists() else lock(guard, 0):
            return _run(root, now, force, dry_run)
    except TimeoutError as exc:
        if ".dream.lock" in str(exc):
            return None
        if not dry_run:
            log_error(root, "dream", exc)
        raise
    except Exception as exc:
        if not dry_run:
            log_error(root, "dream", exc)
        raise


def _run(root, now, force, dry_run):
    batch = inbox_files(root)
    if not force and not due(root, now, len(batch)):
        return None
    if not dry_run and not (root / "MEMORY.md").exists():
        Store(root, now.date()).init()
    # Only this Dream can change last_dream_at. Concurrent inbox deliveries update the counter.
    original = snapshot(root)
    tx = Changes(root, now.date())
    changes = {}
    # Only remove files in this snapshot after Git has committed the batch.
    inbox = {p: (_read_inbox_bytes(p), p.stat().st_mtime_ns) for p in batch[:25]}
    deletions = parse_cutoffs(tx.get(DELETIONS))
    turns = list(inbox_turns(inbox, deletions))
    signals = extract_signals(turns)
    tx.locators = load_batch(root, inbox)
    # Multiple languages and phrasings can yield the same normalized preference.
    if tx.locators:
        values = {turn_ref(t): preference(t) for t in turns}
        for signal in signals:
            signal.sources = tuple(
                sid
                for sid, loc in tx.locators.items()
                if values.get(loc["ref"]) == signal.content
            )[-8:]
    pending = reconcile(tx, signals, changes)
    tx.cold_archive()
    for name, group in route_signals(pending, tx).items():
        first = group[0]
        topic = (
            tx.topic(name)
            if name in tx.catalog
            else new_topic(name, first.description, first.tags, tx.today)
        )
        patches, note = plan_patches(topic, group)
        if note:
            tx.notice(f"{name}: {note}")
        reasons = apply_entry_patches(tx, name, topic, patches)
        if reasons:
            changes.setdefault(name, []).extend(reasons)

    report = {
        "archived": tx.archived,
        "changes": changes,
        "consumed": len(inbox),
        "files": sorted(tx.files),
    }
    issues = reviews.load(tx.get(reviews.PENDING)) + review(tx.topics(), tx.today)
    if issues:
        report["review"] = {"count": len(issues), "items": issues[:10]}
    if dry_run:
        return report
    message = f"dream: archived {tx.archived}, updated {len(changes)}"
    if changes:
        message += "\n\n" + "\n".join(
            f"{n}: {', '.join(r)}" for n, r in changes.items()
        )
    with Store(root, now.date()).transaction(None):
        if snapshot(root) != original or any(
            _read_inbox_bytes(p) != raw for p, (raw, _) in inbox.items()
        ):
            raise RuntimeError(
                "Memory changed during Dream. Retry with the original inbox."
            )
        state = {
            "last_dream_at": now.isoformat(),
            "sessions_since_dream": len(inbox_files(root)) - len(inbox),
            "last_result": report,
        }
        tx.files[STATE] = json.dumps(state, ensure_ascii=False, indent=2) + "\n"
        tx.flush(message)
        for path in inbox:
            path.unlink()
            local_file(root, path.name + ".json").unlink(missing_ok=True)
    return report
