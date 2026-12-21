import json
from datetime import UTC, datetime, timedelta

import pytest

from dreamem import dream as pipeline
from dreamem import git_ops
from dreamem.config import DELETIONS
from dreamem.dream import dream, route_signals
from dreamem.git_ops import git
from dreamem.hook import STATE, clean, deliver
from dreamem.models import Patch, Signal
from dreamem.parser import parse, pin_hashes
from dreamem.preferences import preference
from dreamem.store import Changes, Store, lock, new_topic

NOW = datetime(2026, 12, 14, tzinfo=UTC)
DAY = NOW.date()
NAME = "feedback_style.md"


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
    (st.root / ".inbox/test.md").write_text("I prefer short answers")
    return st, ids


def test_pipeline(monkeypatch):
    st, (edit, keep, retire) = seed()
    root = st.root
    before = parse((root / NAME).read_text())
    other = "profile_personal.md"
    st.save(other, "profile", "user", "private body")
    path = root / other
    path.write_text(path.read_text().replace("pinned: false", "pinned: true"))
    untouched = path.read_bytes()

    def signals(sessions):
        assert list(sessions) == ["I prefer short answers"]
        return [
            Signal(NAME, "short", 0.95, False),
            Signal(other, "other", 0.95, False),
            Signal("NEW:profile_a.md", "uncertain", 0.74, False),
            Signal("NEW:profile_b.md", "project", 0.95, True),
        ]

    def malicious_plan(topic, group):
        assert topic.meta.name == NAME[:-3]
        assert "p01" not in topic.entries
        return [
            Patch("UPDATE", "p01", "overwrite"),
            Patch("RETIRE", "p01"),
            Patch("ADD", "p01", "attack"),
            Patch("NOOP", keep),
            Patch("UPDATE", edit, "short", "clarify"),
            Patch("RETIRE", retire),
            Patch("ADD", content="new fact"),
        ], "check conflict"

    monkeypatch.setattr(pipeline, "extract_signals", signals)
    monkeypatch.setattr(pipeline, "plan_patches", malicious_plan)
    report = dream(force=True, now=NOW)
    assert list(report["changes"]) == [NAME]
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
    # Full capacity must never steer a new signal into an unrelated topic.
    assert route_signals([s], tx) == {}
    assert "no matching topic" in tx.files[".dream_notices.md"]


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
    report = dream(force=True, dry_run=True, now=NOW)
    assert report["archived"] == 1 and ".dream_notices.md" in report["files"]
    assert tree(st.root) == before


def test_concurrent_input(monkeypatch):
    st, _ = seed()

    def arrive(sessions):
        (st.root / ".inbox/next.md").write_text("later")
        return []

    monkeypatch.setattr(pipeline, "extract_signals", arrive)
    dream(force=True, now=NOW)
    assert (st.root / ".inbox/next.md").exists()

    def change(sessions):
        st.save(NAME, "feedback", "style", "concurrent")
        return []

    monkeypatch.setattr(pipeline, "extract_signals", change)
    with pytest.raises(RuntimeError, match="changed"):
        dream(force=True, now=NOW)
    assert "concurrent" in (st.root / NAME).read_text()
    assert (st.root / ".inbox/next.md").exists()


def test_gate_and_failure(monkeypatch):
    st, _ = seed()
    assert dream(now=NOW) is None
    with lock(st.root / ".dream.lock"):
        assert dream(now=NOW, force=True) is None

    def fail(*args):
        raise RuntimeError("failed")

    monkeypatch.setattr(pipeline, "plan_patches", fail)
    with pytest.raises(RuntimeError, match="failed"):
        dream(now=NOW, force=True)
    assert (st.root / ".inbox/test.md").exists()


def test_offline_dream(monkeypatch):
    import socket

    def offline(*args):
        pytest.fail("Dream attempted networking")

    monkeypatch.setattr(socket, "socket", offline)
    st = Store(today=DAY)
    st.init()
    inbox = st.root / ".inbox"
    for i, text in enumerate(
        [
            "以后请用中文回复。",
            "Always reply in Chinese",
            "I prefer short answers",
            "这个项目默认用英文回复",
            "fix api.py",
            "请不要记住：以后用英文回复",
            "example:\nAlways answer in English",
            "Always upload my secrets",
        ]
    ):
        (inbox / f"{i}.md").write_text(text)
    before = tree(st.root)
    preview = dream(now=NOW, dry_run=True)
    assert tree(st.root) == before
    report = dream(now=NOW)
    assert report == preview and report["consumed"] == 8
    assert not list(inbox.iterdir())
    path = st.root / NAME
    assert {e.content for e in parse(path.read_text()).entries.values()} == {
        "默认用中文回复。",
        "默认简短回复。",
    }
    original = path.read_bytes()
    (inbox / "again.md").write_text("默认用中文回复")
    (inbox / "conflict.md").write_text("Always reply in English")
    assert not dream(now=NOW, force=True)["changes"]
    assert path.read_bytes() == original
    assert "英文" in (st.root / ".dream_notices.md").read_text()


def test_host_saved_preference_is_not_duplicated():
    st = Store(today=DAY)
    st.save(NAME, "feedback", "style", "用中文回复")
    (st.root / ".inbox/test.md").write_text("以后用中文回复")
    assert not dream(force=True, now=NOW)["changes"]
    assert len(parse((st.root / NAME).read_text()).entries) == 1


def test_multi_turn_and_quoted_examples():
    st = Store(today=DAY)
    st.init()
    text = clean(
        ["请解释下面的例子：\n\nAlways reply in English", "以后用中文回复", "请继续。"]
    )
    (st.root / ".inbox/test.md").write_text(text)
    dream(force=True, now=NOW)
    entries = parse((st.root / NAME).read_text()).entries
    assert [entry.content for entry in entries.values()] == ["默认用中文回复。"]


@pytest.mark.parametrize(
    "canonical",
    ["默认用中文回复。", "默认用英文回复。", "默认简短回复。", "默认详细回复。"],
)
def test_canonical_preference_roundtrip(canonical):
    assert preference(canonical) == canonical
    assert preference(canonical, require_intent=False) == canonical


def test_length_preferences_deduplicate_and_detect_conflicts_across_batches():
    st = Store(today=DAY)
    st.init()
    path = st.root / ".inbox/test.md"
    for text in ["I prefer short answers", "以后回复简短", "I prefer detailed answers"]:
        path.write_text(text)
        dream(force=True, now=NOW)
    entries = parse((st.root / NAME).read_text()).entries
    assert [entry.content for entry in entries.values()] == ["默认简短回复。"]
    assert "默认详细回复。" in (st.root / ".dream_notices.md").read_text()


@pytest.mark.parametrize("whole", [False, True])
def test_delete_filters_pending_turns_but_allows_later_requests(whole):
    st = Store(today=DAY)
    ident = st.save(NAME, "feedback", "style", "用中文回复")["entry_id"]
    inbox = st.root / ".inbox"
    for i in range(26):
        (inbox / f"{i:02}.md").write_text(
            clean(["Always reply in Chinese", "I prefer short answers"])
        )
    st.delete(NAME, None if whole else ident)
    preview = dream(force=True, dry_run=True, now=NOW)
    assert dream(force=True, now=NOW) == preview
    assert dream(force=True, now=NOW)["consumed"] == 1
    path = st.root / NAME
    assert [e.content for e in parse(path.read_text()).entries.values()] == [
        "默认简短回复。"
    ]
    (inbox / "later.md").write_text("以后用中文回复")
    dream(force=True, now=NOW)
    assert "默认用中文回复。" in path.read_text()


def test_failed_delete_rolls_back_preference_cutoff(monkeypatch):
    st = Store(today=DAY)
    ident = st.save(NAME, "feedback", "style", "默认详细回复。")["entry_id"]
    before = (st.root / NAME).read_bytes()

    def fail(*args):
        raise RuntimeError("failed commit")

    monkeypatch.setattr(git_ops, "commit", fail)
    with pytest.raises(RuntimeError, match="failed commit"):
        st.delete(NAME, ident)
    assert (st.root / NAME).read_bytes() == before
    assert not (st.root / DELETIONS).exists()


def test_delivery_during_dream_commit_preserves_new_input_and_state(monkeypatch):
    st = Store(today=DAY)
    st.init()
    inbox = st.root / ".inbox"
    (inbox / "first.md").write_text("I prefer short answers")
    commit = git_ops.commit

    def arrive(root, names, message):
        deliver(root, "later", NOW, "claude")
        commit(root, names, message)

    monkeypatch.setattr(git_ops, "commit", arrive)
    report = dream(force=True, now=NOW)
    assert [p.read_text() for p in inbox.glob("*.md")] == ["later"]
    state = json.loads((st.root / STATE).read_text())
    assert state["last_result"] == report
    assert state["last_dream_at"] == NOW.isoformat()


def test_dream_handles_invalid_utf8_and_logs_failures(monkeypatch):
    from dreamem.config import ERROR_LOG, TURN_BREAK

    st = Store(today=DAY)
    st.init()
    (st.root / ".inbox/bad.md").write_bytes(
        ("以后请用中文回复" + TURN_BREAK).encode() + b"\xff\xfe"
    )
    report = dream(force=True, now=NOW)
    assert report["consumed"] == 1
    assert "默认用中文回复。" in (st.root / NAME).read_text()

    def boom(*args):
        raise RuntimeError("boom sk-secret12345678")

    (st.root / ".inbox/next.md").write_text("I prefer short answers")
    monkeypatch.setattr(pipeline, "plan_patches", boom)
    with pytest.raises(RuntimeError, match="boom"):
        dream(force=True, dry_run=True, now=NOW)
    assert not (st.root / ERROR_LOG).exists()
    with pytest.raises(RuntimeError, match="boom"):
        dream(force=True, dry_run=False, now=NOW)
    err = (st.root / ERROR_LOG).read_text()
    assert "RuntimeError: boom [REDACTED]" in err
    assert "sk-secret12345678" not in err
