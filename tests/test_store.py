from concurrent.futures import ProcessPoolExecutor
from datetime import date

import pytest

from dreamem.git_ops import git
from dreamem.parser import PinnedIntegrityError, parse
from dreamem.store import Store, index_for, lock, new_topic

DAY = date(2026, 10, 1)
NAME = "feedback_test.md"


def write_one(i):
    return Store(today=DAY).save(NAME, "feedback", "desc", f"message {i}")


def test_parallel_writers(tmp_path):
    with ProcessPoolExecutor(max_workers=4) as pool:
        ids = {x["entry_id"] for x in pool.map(write_one, range(10))}
    assert ids == set(parse((tmp_path / "memory" / NAME).read_text()).entries)


def test_crud_git(tmp_path):
    st = Store(today=DAY)
    ident = write_one(1)["entry_id"]
    root = st.root
    assert git(root, "config", "--local", "user.name").strip() == "dreamem"
    assert git(root, "config", "--local", "user.email").strip() == "dreamem@local"
    head = git(root, "rev-parse", "HEAD")
    assert parse(st.read([NAME])[NAME]).meta.hits == 1
    assert git(root, "rev-parse", "HEAD") == head
    (root / ".inbox" / "private.md").write_text("sensitive")
    (root / "personal.txt").write_text("other")
    st.save(NAME, "feedback", "desc", "昨天 use PYTHON", ident)
    assert "记录于 2026-10-01" in st.search("python 昨天")[0]["snippet"]
    st.delete(NAME)
    assert not st.search("python", False)
    assert st.search("python")[0]["source"] == "archive"
    assert NAME not in (root / "MEMORY.md").read_text()
    st.restore(NAME)
    assert NAME in (root / "MEMORY.md").read_text()
    st.delete(NAME, ident)
    assert not st.search("python")
    tracked = git(root, "ls-files")
    assert "private" not in tracked and "personal" not in tracked
    assert git(root, "log", "--oneline").count("\n") == 6


def test_capacity_slots():
    st = Store(today=DAY)
    with st.transaction("seed") as tx:
        for i in range(25):
            name = f"profile_t{i}.md"
            tx.put(name, new_topic(name, "x", [], DAY))
    with pytest.raises(ValueError, match="profile_t24.md"):
        write_one(3)
    st.save("profile_t1.md", "profile", "test", "ok")
    for name in ("../profile_x.md", "/tmp/profile_x.md", "workflow_x.md", "MEMORY.md"):
        with pytest.raises(ValueError):
            st.save(name, "profile", "test", "ok")
    with (
        lock(st.root / ".store.lock"),
        pytest.raises(TimeoutError),
        lock(st.root / ".store.lock", 0),
    ):
        pass


def test_index():
    topics = {
        f"profile_t{i}.md": new_topic(f"profile_t{i}.md", "文" * 200, [], DAY).meta
        for i in range(130)
    }
    topics["profile_t99.md"].pinned = True
    index = index_for(topics)
    assert "t99" in index.splitlines()[4]
    assert len(index.encode()) <= 12288 and len(index.splitlines()) <= 100
    assert "truncated" in index and "文" * 141 not in index


def test_protect():
    st = Store(today=DAY)
    write_one(1)
    path = st.root / NAME
    path.write_text(path.read_text() + "\n<!-- pin:p01 -->no<!-- /pin:p01 -->")
    with pytest.raises(PinnedIntegrityError):
        st.delete(NAME, "p01")
    with pytest.raises(PinnedIntegrityError):
        st.delete(NAME)
    write_one(2)
    path.write_text(path.read_text().replace("pinned: false", "pinned: true"))
    with pytest.raises(PinnedIntegrityError):
        write_one(3)
    with pytest.raises(PinnedIntegrityError):
        st.delete(NAME)


def test_repeated_eviction_preserves_capacity():
    st = Store(today=DAY)
    with st.transaction("repeated overflow") as tx:
        from dreamem.store import Entry, add_block, line_count

        topic = new_topic(NAME, "style", [], DAY)
        for n in range(120):
            add_block(topic, Entry(f"e{n}", DAY, DAY, "text\n" * 12))
            tx.put(NAME, topic)
            topic = tx.topic(NAME)
        assert line_count(topic) <= 100
        assert len(topic.entries) + len(tx.topic(NAME, True).entries) == 120


def test_reject_foreign_git(tmp_path):
    foreign = tmp_path / "existing"
    foreign.mkdir()
    git(foreign, "init", "-q")
    with pytest.raises(ValueError, match="dedicated"):
        Store(foreign).init()
    assert sorted(p.name for p in foreign.iterdir()) == [".git"]


def test_failed_commit_rolls_back(monkeypatch):
    from dreamem import git_ops

    store = Store(today=DAY)
    write_one(1)
    before = (store.root / NAME).read_bytes()

    def fail(*args):
        raise RuntimeError("failed commit")

    monkeypatch.setattr(git_ops, "commit", fail)
    with pytest.raises(RuntimeError):
        store.delete(NAME)
    assert (store.root / NAME).read_bytes() == before
    assert not (store.root / "_archive" / NAME).exists()


def test_save_validation_secrets_and_preference_update_cutoff():
    import json

    from dreamem.config import DELETIONS
    from dreamem.preferences import preference_key

    store = Store(today=DAY)
    for bad in ("sk-1234567890abcdef", "lin_api_1234567890", "Bearer abc.def.ghi"):
        with pytest.raises(ValueError, match="secrets"):
            store.save(NAME, "feedback", "style", bad)
    with pytest.raises(ValueError, match="Description"):
        store.save(NAME, "feedback", "   ", "ok")

    ident = store.save(NAME, "feedback", "style", "默认用中文回复。", tags=[" a ", "a", ""])[
        "entry_id"
    ]
    assert parse((store.root / NAME).read_text()).meta.tags == ["a"]
    store.save(NAME, "feedback", "style", "默认用英文回复。", ident)
    cutoffs = json.loads((store.root / DELETIONS).read_text())
    assert preference_key("默认用中文回复。") in cutoffs
    results = store.search("英文")
    assert results[0]["description"] == "style"
