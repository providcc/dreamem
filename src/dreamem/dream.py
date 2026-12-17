import json
import re
from contextlib import nullcontext
from dataclasses import asdict, replace
from datetime import datetime

from . import prompts
from .config import MAX_TOPIC_FILES, memory_dir
from .hook import STATE, due
from .llm_client import Client
from .models import Entry, Patch, Signal
from .parser import annotate
from .redactor import redact
from .store import (
    NAME,
    Changes,
    Store,
    add_block,
    ensure_dedicated,
    index_for,
    lock,
    new_id,
    new_topic,
    safe_path,
)


def signals_from(data):
    if (
        not isinstance(data, dict)
        or set(data) != {"signals"}
        or not isinstance(data["signals"], list)
    ):
        raise ValueError("Expected signals array")
    signals = [Signal(**item) for item in data["signals"]]
    for s in signals:
        if not (
            type(s.confidence) in (int, float)
            and 0 <= s.confidence <= 1
            and type(s.is_project_specific) is bool
            and isinstance(s.tags, list)
            and all(
                isinstance(v, str)
                for v in [s.target, s.content, s.description, *s.tags]
            )
            and NAME.fullmatch(s.target.removeprefix("NEW:"))
            and s.content.strip()
        ):
            raise ValueError("Invalid signal")
    return signals


def patches_from(data):
    if (
        not isinstance(data, dict)
        or set(data) - {"patches", "conflict_note"}
        or not isinstance(data.get("patches"), list)
        or not isinstance(data.get("conflict_note"), (str, type(None)))
    ):
        raise ValueError("Expected patches array and optional conflict_note")
    patches = [Patch(**item) for item in data["patches"]]
    for p in patches:
        if not (
            p.op in ("ADD", "UPDATE", "RETIRE", "NOOP")
            and isinstance(p.content, str)
            and isinstance(p.reason, str)
            and isinstance(p.target_id, (str, type(None)))
            and (p.op not in ("UPDATE", "ADD") or p.content.strip())
            and (p.op not in ("UPDATE", "RETIRE") or p.target_id)
        ):
            raise ValueError("Invalid patch")
    return patches, data.get("conflict_note")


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
                existing = words(meta)
                scores[key] = len(existing & wanted) / max(1, len(existing | wanted))
            if scores and (
                len(catalog) >= MAX_TOPIC_FILES or max(scores.values()) >= 0.5
            ):
                name = max(
                    scores,
                    key=lambda k: (scores[k], catalog[k].type == name.split("_")[0]),
                )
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
            add_block(topic, Entry(new_id(), tx.today, tx.today, content))
        elif patch.op in ("UPDATE", "RETIRE") and target in mutable:
            old = mutable.pop(target)
            if patch.op == "RETIRE":
                tx.archive(name, topic, [old])
            else:
                content = annotate(redact(patch.content), tx.today)
                topic.blocks[topic.blocks.index(old)] = replace(
                    old, content=content, updated=tx.today, raw=""
                )
        else:
            continue
        reason = " ".join(redact(patch.reason).split())[:100]
        reasons.append(f"{patch.op} {reason}".strip())
    if reasons:
        topic.meta.updated = tx.today
        tx.put(name, topic)
    return reasons


def snapshot(root):
    files = [
        *root.glob("*.md"),
        *safe_path(root, "_archive").glob("*.md"),
    ]
    return {
        p: (p.stat().st_ino, p.stat().st_mtime_ns, p.stat().st_size)
        for p in files
        if p.exists() and not p.is_symlink()
    }


def inbox_files(root):
    return sorted(
        p
        for p in safe_path(root, ".inbox").glob("*.md")
        if not p.is_symlink() and p.is_file()
    )


def dream(*, force=False, dry_run=False, now=None, client=None):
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
            return _run(root, now, force, dry_run, client)
    except TimeoutError as exc:
        if ".dream.lock" in str(exc):
            return None
        raise


def _run(root, now, force, dry_run, client):
    batch = inbox_files(root)
    if not force and not due(root, now, len(batch)):
        return None
    if not dry_run and not (root / "MEMORY.md").exists():
        Store(root, now.date()).init()
    # Only this Dream can change last_dream_at. Concurrent inbox deliveries update the counter.
    original = snapshot(root)
    tx = Changes(root, now.date())
    tx.cold_archive()
    changes = {}
    # Keep request sizes finite and leave any later messages for the next run.
    inbox = {p: p.read_bytes() for p in batch[:25]}
    if inbox:
        try:
            client = client or Client()
        except ValueError as error:
            if dry_run:
                return {
                    "archived": tx.archived,
                    "files": sorted(tx.files),
                    "llm_skipped": str(error),
                }
            raise
        data = {
            "index": redact(index_for(tx.catalog)),
            "sessions": [redact(raw.decode())[:4000] for raw in inbox.values()],
        }
        signals = client.complete(prompts.STAGE1, data, signals_from)
        for name, group in route_signals(signals, tx).items():
            first = group[0]
            topic = (
                tx.topic(name)
                if name in tx.catalog
                else new_topic(
                    name,
                    redact(first.description)[:140],
                    [redact(t) for t in first.tags],
                    tx.today,
                )
            )
            data = {
                "filename": name,
                "signals": [asdict(s) for s in group],
                "pinned_blocks": [redact(p.raw) for p in topic.pins],
                "mutable_entries": {
                    k: redact(e.content) for k, e in topic.entries.items()
                },
            }
            patches, note = client.complete(prompts.STAGE2, data, patches_from)
            if note:
                tx.notice(f"{name}: {redact(note)[:500]}")
            reasons = apply_entry_patches(tx, name, topic, patches)
            if reasons:
                changes[name] = reasons

    report = {
        "archived": tx.archived,
        "changes": changes,
        "consumed": len(inbox),
        "files": sorted(tx.files),
    }
    if dry_run:
        return report
    message = f"dream: archived {tx.archived}, updated {len(changes)}"
    if changes:
        message += "\n\n" + "\n".join(
            f"{n}: {', '.join(r)}" for n, r in changes.items()
        )
    with Store(root, now.date()).transaction(None):
        if snapshot(root) != original or any(
            p.read_bytes() != raw for p, raw in inbox.items()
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
    return report
