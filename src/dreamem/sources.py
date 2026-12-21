"""Local-only JSONL locators. The hook imports only the standard library."""

import json
from hashlib import sha256
from pathlib import Path

from .file_io import atomic, safe_path


def local_file(root, filename="sources.json"):
    namespace = sha256(str(root.resolve()).encode()).hexdigest()[:24]
    directory = safe_path(Path.home() / ".local/state/dreamem-sources", namespace)
    if directory.resolve().is_relative_to(root.resolve()):
        raise ValueError("Source locators must stay outside the memory directory")
    return safe_path(directory, filename)


def read_local(path):
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def write_local(path, raw):
    if raw is None:
        path.unlink(missing_ok=True)
    else:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic(path, raw)


def source_id(locator):
    return (
        "src:" + sha256(json.dumps(locator, sort_keys=True).encode()).hexdigest()[:24]
    )


def locator(client, path, offset, part, kind, ref, stamp):
    return {
        "client": client,
        "path": str(path),
        "offset": offset,
        "part": part,
        "kind": kind,
        "ref": ref,
        "observed_at": stamp,
    }


def load_batch(root, inbox):
    """Collect only opaque references for observations that survived the hook."""
    result = {}
    for path in inbox:
        sidecar = local_file(root, path.name + ".json")
        raw = read_local(sidecar)
        if raw:
            for item in json.loads(raw):
                result[source_id(item)] = item
    return result


def plan_registry(tx):
    """Keep only references still owned by live notes, cold notes or open reviews."""
    from .parser import parse
    from .pending import PENDING, load

    path = local_file(tx.root)
    before = read_local(path)
    if before is None and not tx.locators:
        return None
    entries = json.loads(before or "{}")
    entries.update(tx.locators)
    wanted = {s for issue in load(tx.get(PENDING)) for s in issue["sources"]}
    keys = list(tx.catalog)
    keys += list(
        {"_archive/" + n for n in tx.names(True)}
        | {k for k in tx.files if k.startswith("_archive/")}
    )
    for key in keys:
        raw = tx.get(key)
        if not raw or "src:" not in raw:
            continue
        try:
            topic = parse(raw)
        except ValueError:
            if key.startswith("_archive/"):
                continue
            raise
        for entry in topic.entries.values():
            wanted.update(entry.sources)
    kept = {k: v for k, v in entries.items() if k in wanted}
    after = json.dumps(kept, sort_keys=True) if kept else None
    if after != before:
        return path, before, after
    return None
