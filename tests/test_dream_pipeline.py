import json
from datetime import UTC, datetime, timedelta

import pytest

from dreamem import prompts
from dreamem.dream import dream, route_signals, signals_from
from dreamem.git_ops import git
from dreamem.models import Signal
from dreamem.parser import parse, pin_hashes
from dreamem.store import Changes, Store, lock, new_topic

NOW = datetime(2026, 12, 14, tzinfo=UTC)
DAY = NOW.date()
NAME = "feedback_style.md"


class Mock:
    def __init__(self, *values):
        self.values = iter(values)
        self.calls = []

    def complete(self, system, data, validate):
        self.calls.append((system, data))
        value = next(self.values)
        return validate(value() if callable(value) else value)


def signal(name=NAME, **kwargs):
    return {
        "target": name,
        "content": "prefer brevity",
        "confidence": 0.95,
        "is_project_specific": False,
    } | kwargs


def seed():
    st = Store(today=DAY)
    ids = [
        st.save(NAME, "feedback", "style", x)["entry_id"]
        for x in ["old", "keep  ", "retire"]
    ]
    path = st.root / NAME
    path.write_text(
        path.read_text() + "\n<!-- pin:p01 -->\nnever edit\n<!-- /pin:p01 -->\nmanual"
    )
    (st.root / ".inbox/test.md").write_text("prefer brevity")
    return st, ids


def test_pipeline():
    st, (edit, keep, retire) = seed()
    root = st.root
    before = parse((root / NAME).read_text())
    other = "profile_personal.md"
    st.save(other, "profile", "user", "private body")
    path = root / other
    path.write_text(path.read_text().replace("pinned: false", "pinned: true"))
    untouched = path.read_bytes()
    mock = Mock(
        {
            "signals": [
                signal(),
                signal(other),
                signal("NEW:profile_a.md", confidence=0.74),
                signal("NEW:profile_b.md", is_project_specific=True),
            ]
        },
        {
            "patches": [
                {"op": "UPDATE", "target_id": "p01", "content": "overwrite"},
                {"op": "RETIRE", "target_id": "p01"},
                {"op": "ADD", "target_id": "p01", "content": "attack"},
                {"op": "NOOP", "target_id": keep},
                {
                    "op": "UPDATE",
                    "target_id": edit,
                    "content": "short",
                    "reason": "clarify",
                },
                {"op": "RETIRE", "target_id": retire},
                {"op": "ADD", "content": "new fact"},
            ],
            "conflict_note": "check conflict",
        },
    )
    report = dream(force=True, now=NOW, client=mock)
    assert list(report["changes"]) == [NAME] and len(mock.calls) == 2
    assert mock.calls[0][0] == prompts.STAGE1 and "never edit" not in str(
        mock.calls[0][1]
    )
    assert "private body" not in str(mock.calls[1])
    assert "p01" not in mock.calls[1][1]["mutable_entries"]
    after = parse((root / NAME).read_text())
    assert pin_hashes(before) == pin_hashes(after) and after.pins
    assert before.entries[keep].raw.encode() == after.entries[keep].raw.encode()
    assert after.entries[edit].content == "short" and len(after.entries) == 3
    assert retire in parse((root / "_archive" / NAME).read_text()).entries
    assert untouched == path.read_bytes()
    notices = (root / ".dream_notices.md").read_text()
    assert "check conflict" in notices and other in notices
    assert "clarify" in git(root, "log", "-1", "--format=%B")
    assert not list((root / ".inbox").iterdir())
    assert (
        json.loads((root / ".dream.state.json").read_text())["last_dream_at"]
        == NOW.isoformat()
    )


def test_route():
    st, _ = seed()
    tx = Changes(st.root, DAY)
    s = Signal("NEW:feedback_more.md", "x", 0.75, False, ["style", "wording"])
    assert list(route_signals([s], tx)) == [NAME]
    for i in range(24):
        name = f"feedback_{i}.md"
        tx.catalog[name] = new_topic(name, str(i), [], DAY).meta
    s.tags = ["other"]
    assert next(iter(route_signals([s], tx))) in tx.catalog


def tree(root):
    return {
        p: (p.stat().st_mtime_ns, p.read_bytes())
        for p in root.rglob("*")
        if p.is_file()
    }


def test_dry_run(tmp_path):
    assert dream(force=True, now=NOW, dry_run=True) is None
    assert not (tmp_path / "memory").exists()
    st, _ = seed()
    Store(today=DAY - timedelta(days=180)).save(
        "workflow_cold.md", "workflow", "old", "cold"
    )
    before = tree(st.root)
    mock = Mock({"signals": [signal()]}, {"patches": [{"op": "ADD", "content": "hi"}]})
    report = dream(force=True, dry_run=True, now=NOW, client=mock)
    assert report["archived"] == 1 and report["changes"]
    assert tree(st.root) == before


def test_concurrent_input():
    st, _ = seed()

    def arrive():
        (st.root / ".inbox/next.md").write_text("later")
        return {"signals": [signal("NEW:reference_books.md", description="books")]}

    mock = Mock(arrive, {"patches": [{"op": "ADD", "content": "book"}]})
    dream(force=True, now=NOW, client=mock)
    assert (st.root / ".inbox/next.md").exists()
    assert (st.root / "reference_books.md").exists()

    def change():
        st.save(NAME, "feedback", "style", "concurrent")
        return {"signals": []}

    with pytest.raises(RuntimeError, match="changed"):
        dream(force=True, now=NOW, client=Mock(change))
    assert "concurrent" in (st.root / NAME).read_text()
    assert (st.root / ".inbox/next.md").exists()


def test_gate_and_invalid_response():
    st, _ = seed()
    assert dream(now=NOW) is None
    with lock(st.root / ".dream.lock"):
        assert dream(now=NOW, force=True) is None
    with pytest.raises(ValueError, match="Missing"):
        dream(now=NOW, force=True)
    with pytest.raises(ValueError):
        dream(
            now=NOW,
            force=True,
            client=Mock({"signals": [signal()]}, {"patches": [{"op": "DELETE"}]}),
        )
    assert (st.root / ".inbox/test.md").exists()
    with pytest.raises(ValueError):
        signals_from({"signals": [signal(is_project_specific="false")]})
