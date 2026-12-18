from datetime import date, timedelta

import pytest

from dreamem.parser import parse
from dreamem.store import CapacityError, Changes, Store, line_count, new_topic

DAY = date(2026, 12, 20)
NAME = "workflow_test.md"


@pytest.mark.parametrize(
    "kind,hits,days",
    [
        ("feedback", 2, 120),
        ("workflow", 3, 180),
        ("profile", 2, 180),
        ("profile", 3, 240),
    ],
)
def test_rule_a(kind, hits, days):
    store = Store(today=DAY)
    with store.transaction("seed") as tx:
        for i in range(3):
            name = f"{kind}_n{i}.md"
            topic = new_topic(name, "d", [], DAY - timedelta(days=days - int(i == 1)))
            topic.meta.hits = hits
            topic.meta.pinned = i == 2
            tx.put(name, topic)
    assert store.run_cold_archive() == 1
    assert set(Changes(store.root, DAY).catalog) == {f"{kind}_n1.md", f"{kind}_n2.md"}
    store.restore(f"{kind}_n0.md")
    assert Changes(store.root, DAY).catalog[f"{kind}_n0.md"].last_used == DAY


def save(day, message):
    return Store(today=day).save(NAME, "workflow", "test", message)["entry_id"]


def test_rule_b_and_restore():
    old = save(DAY - timedelta(days=180), "old")
    keep = save(DAY - timedelta(days=179), "keep")
    store = Store(today=DAY)
    store.read([NAME])
    assert store.run_cold_archive() == 0
    save(DAY, "line\n" * 55)
    path = store.root / NAME
    path.write_text(path.read_text() + "\n<!-- pin:p01 -->protect<!-- /pin:p01 -->")
    assert store.run_cold_archive() == 1
    topic = parse(path.read_text())
    assert old not in topic.entries and keep in topic.entries and topic.pins
    store.restore(NAME, old)
    assert parse(path.read_text()).entries[old].updated == DAY
    assert not (store.root / "_archive" / NAME).exists()


def test_rule_c_merge():
    oldest = save(DAY - timedelta(days=10), "first\n" * 25)
    new = save(DAY, "second\n" * 65)
    store = Store(today=DAY)
    topic = parse((store.root / NAME).read_text())
    assert line_count(topic) <= 85 and new in topic.entries
    assert oldest in parse((store.root / "_archive" / NAME).read_text()).entries
    store.delete(NAME)
    assert {oldest, new} == set(
        parse((store.root / "_archive" / NAME).read_text()).entries
    )


def test_manual_overflow():
    save(DAY, "hello")
    root = Store().root
    path = root / NAME
    path.write_text(
        path.read_text() + "\n<!-- pin:p -->\n" + "safe\n" * 100 + "<!-- /pin:p -->"
    )
    before = path.read_bytes()
    with pytest.raises(CapacityError):
        save(DAY, "more")
    assert (
        path.read_bytes() == before and NAME in (root / ".dream_notices.md").read_text()
    )


@pytest.mark.parametrize("whole", [False, True])
def test_oversized_restore_fails_without_writing(whole):
    store = Store(today=DAY)
    ident = save(DAY, "large\n" * 95)
    save(DAY, "keep me")
    paths = [store.root / key for key in [NAME, "_archive/" + NAME, "MEMORY.md"]]
    before = [p.read_bytes() for p in paths]
    with pytest.raises(CapacityError, match="restore"):
        store.restore(NAME, None if whole else ident)
    assert [p.read_bytes() for p in paths] == before


@pytest.mark.parametrize("whole", [False, True])
def test_restore_protects_requested_entries_over_newer_active_entries(whole):
    store = Store(today=DAY)
    ident = save(DAY - timedelta(days=5), "restore\n" * 78)
    other = save(DAY, "newer\n" * 20)
    store.restore(NAME, None if whole else ident)
    active = parse((store.root / NAME).read_text())
    assert set(active.entries) == {ident}
    assert 85 < line_count(active) <= 100
    assert set(parse((store.root / "_archive" / NAME).read_text()).entries) == {other}
