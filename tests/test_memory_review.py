import json
from datetime import UTC, datetime, timedelta

import pytest

from dreamem import git_ops
from dreamem.dream import dream
from dreamem.git_ops import git
from dreamem.hook import brief, collect, deliver
from dreamem.mcp_server import umem_list, umem_search
from dreamem.parser import parse, render
from dreamem.pending import PENDING
from dreamem.replay import replay
from dreamem.sources import local_file
from dreamem.store import Store

NAME = "feedback_default.md"
NOW = datetime.now(UTC)
DAY = NOW.date()


def save(text, **kwargs):
    return Store(today=DAY).save(NAME, "feedback", "语言", text, **kwargs)


def receive(st, *turns):
    for i, turn in enumerate(turns):
        (st.root / f".inbox/t{i}.md").write_text(turn)
    return dream(force=True, now=NOW)


def log_session(tmp_path, st, name, text):
    path = tmp_path / f".codex/sessions/{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"role": "user", "content": text, "timestamp": NOW.isoformat()})
        + "\n"
    )
    locators = {}
    msg = collect({"transcript_path": str(path)}, "codex", locators)
    deliver(st.root, msg, NOW, "codex", locators)
    return path


def test_dispute_survives_rotation_and_closes_only_on_correct_revision(tmp_path):
    st = Store(today=DAY)
    item = save("默认用中文回复。", basis="user")
    path = log_session(tmp_path, st, "original", "Always reply in English")
    before = dream(force=True, dry_run=True, now=NOW)
    assert not (st.root / PENDING).exists() and not local_file(st.root).exists()
    assert dream(force=True, now=NOW) == before
    issue = before["review"]["items"][0]
    sid = issue["sources"][0]
    rid = issue["review_id"]
    assert "Always" not in json.dumps(issue)
    assert str(path) not in git(st.root, "log", "-p")
    assert receive(st, "今天随便看看")["review"]["items"][0] == issue
    assert st.review("回复")["issues"] == [issue]
    hit = st.search("中文")[0]
    assert hit["review_required"] and hit["review_ids"] == [rid]
    assert "[review]" in brief(st.root) and sid not in brief(st.root)
    assert Store(today=DAY + timedelta(days=300)).run_cold_archive() == 0
    args = {"entry_id": item["entry_id"], "resolve_review": rid, "basis": "user"}
    with pytest.raises(ValueError, match="expected_revision"):
        save("默认用英文回复。", **args)
    with pytest.raises(ValueError, match="changed"):
        save("默认用英文回复。", expected_revision="stale", **args)
    with pytest.raises(ValueError, match="matching"):
        save("默认详细回复。", expected_revision=item["revision"], **args)
    save("默认用英文回复。", expected_revision=item["revision"], **args)
    assert not st.review()["issues"] and "[review]" not in brief(st.root)
    corrected = st.search("英文")[0]
    assert sid in corrected["sources"] and "review_required" not in corrected
    assert replay(st.root, sid)[0]["snippet"] == "Always reply in English"
    with pytest.raises(ValueError, match="changed"):
        st.dismiss(rid)


def test_unbound_issue_and_stale_review():
    st = Store()
    st.init()
    old = receive(st, "以后用英文回复", "以后用中文回复")["review"]["items"][0]
    assert old["refs"] == []
    assert len(old["observations"]) == 2
    receive(st, "Always reply in English")
    with pytest.raises(ValueError, match="changed"):
        st.dismiss(old["review_id"])
    issue = st.review()["issues"][0]
    save("默认用英文回复。", basis="user", resolve_review=issue["review_id"])
    assert not st.review()["issues"]
    assert st.search("英文")[0]["sources"] == issue["observations"]["默认用英文回复。"]


def test_keep_pin_and_dismiss_with_cutoff(tmp_path):
    st = Store()
    save("默认用中文回复。", basis="user")
    path = st.root / NAME
    path.write_text(path.read_text().replace("pinned: false", "pinned: true"))
    original = path.read_bytes()
    log = log_session(tmp_path, st, "english", "Always reply in English")
    dream(force=True, now=NOW)
    issue = st.review()["issues"][0]
    st.dismiss(issue["review_id"])
    assert not st.review()["issues"] and path.read_bytes() == original
    assert not collect({"transcript_path": str(log)}, "codex")
    assert not local_file(st.root).exists()


def test_failed_dream_rolls_back_locators_and_queue(tmp_path, monkeypatch):
    st = Store()
    save("默认用中文回复。", basis="user")
    log_session(tmp_path, st, "english", "Always reply in English")

    def fail(*args):
        raise RuntimeError("commit failure")

    monkeypatch.setattr(git_ops, "commit", fail)
    with pytest.raises(RuntimeError):
        dream(force=True, now=NOW)
    assert not local_file(st.root).exists()
    assert not (st.root / PENDING).exists()
    assert list((st.root / ".inbox").glob("*.md"))


@pytest.mark.parametrize("whole", [False, True])
def test_replay_by_source_is_local_bounded_and_forgotten(tmp_path, whole):
    st = Store()
    st.init()
    paths = [
        log_session(tmp_path, st, name, "Always reply in English")
        for name in ("a", "b")
    ]
    dream(force=True, now=NOW)
    hit = st.search("英文")[0]
    refs = hit["sources"]
    assert len(set(refs)) == 2
    assert len({replay(st.root, s)[0]["ref"] for s in refs}) == 1
    assert str(tmp_path) not in json.dumps(hit)
    assert "Always reply" not in local_file(st.root).read_text()
    paths[0].write_text('{"role":"user","content":"unrelated"}')
    assert sum(replay(st.root, s)[0].get("status") == "unavailable" for s in refs) == 1
    st.delete(hit["filename"], None if whole else hit["entry_id"])
    assert not local_file(st.root).exists()
    assert all(replay(st.root, s)[0]["status"] == "unavailable" for s in refs)


def test_opt_in_tool_citations_do_not_expose_raw_events(tmp_path):
    st = Store()
    item = save("本地测试", basis="verified", evidence="fixture passed")
    target = NAME + "#" + item["entry_id"]
    path = tmp_path / ".codex/sessions/fixture.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text(
        "\n".join(
            json.dumps(row)
            for row in [
                {"role": "assistant", "content": "result assistant"},
                {"role": "tool", "content": "result first Bearer sensitive123"},
                {
                    "payload": {
                        "type": "function_call_output",
                        "output": "result second",
                    }
                },
            ]
        )
    )
    assert not replay(st.root, "result", "codex", path)
    assert not collect({"transcript_path": str(path)}, "codex")
    opts = {"tools": True, "cite": target, "expected_revision": item["revision"]}
    with pytest.raises(ValueError, match="Ambiguous"):
        replay(st.root, "result", "codex", path, limit=1, **opts)
    attached = replay(st.root, "first", "codex", path, **opts)[0]
    sid = attached["source_ref"]
    assert "sensitive" not in str(attached)
    with pytest.raises(ValueError, match="changed"):
        replay(st.root, "second", "codex", path, **opts)
    with pytest.raises(ValueError, match="tools"):
        replay(st.root, sid)
    assert "REDACTED" in replay(st.root, sid, tools=True)[0]["snippet"]
    assert "result first" not in git(st.root, "log", "-p")
    assert "result first" not in str(umem_search("本地"))
    save("已变更", entry_id=item["entry_id"], expected_revision=attached["revision"])
    assert not local_file(st.root).exists()
    assert "last_verified" not in st.search("已变更")[0]


def test_value_comparison_scopes_and_preview():
    st = Store()
    args = ("workflow_export.md", "workflow", "导出")
    st.save(*args, "默认导出格式为 CSV。", basis="user")
    before = git(st.root, "rev-parse", "HEAD")
    preview = st.save(*args, "默认导出格式为 XLSX。", preview=True)
    assert "CSV" in preview["candidates"][0]["snippet"]
    assert git(st.root, "rev-parse", "HEAD") == before
    st.save(*args, "默认导出格式为 XLSX。", basis="user")
    row = st.search("默认 导出 格式")[0]
    assert row["review_reasons"] == ["compare_values"]
    assert "XLSX" in row["related_entries"][0]["snippet"]
    assert row["other_matches"] == 1
    assert "related_entries" not in st.search("导出", alternatives=0)[0]
    assert not st.search("输出 文件类型")
    assert st.search("输出 文件类型", mode="related")[0]["match"] == "related"
    assert st.review("输出 文件类型", guide=True)["guidance"]
    other = row["related_entries"][0]
    st.save(
        *args,
        other["snippet"],
        entry_id=other["entry_id"],
        expected_revision=other["revision"],
        scope="财务",
        exceptions="旧系统",
    )
    assert not st.review()["issues"]
    assert st.search("财务")[0]["exceptions"] == "旧系统"
    assert st.search("旧系统")[0]["revision"] != other["revision"]
    assert (
        render(parse((st.root / args[0]).read_text()))
        == (st.root / args[0]).read_text()
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"scope": "sk-secret123456"},
        {"exceptions": "bad\nnotes"},
        {"sources": ["/tmp/private"]},
        {"last_verified": "invalid"},
        {"sources": ["src:" + "a" * 24] * 9},
        {"last_verified": (DAY + timedelta(days=2)).isoformat()},
        {"last_verified": DAY.isoformat()},
        {"scope": "a --> b"},
    ],
)
def test_invalid_metadata(bad):
    with pytest.raises(ValueError):
        save("text", **bad)
    assert not Store().root.exists()


def test_staleness_navigation_and_budget():
    st = Store(today=DAY)
    st.save(
        "workflow_export.md",
        "workflow",
        "导出",
        "导出流程",
        basis="verified",
        evidence="test",
        last_verified=(DAY - timedelta(days=91)).isoformat(),
        sources=["turn:" + str(i) * 16 for i in range(3)],
    )
    save("参考 [[workflow_expor]]")
    issues = st.review()["issues"]
    assert {i["kind"] for i in issues} == {"missing_link", "consider_skill", "recheck"}
    assert next(i for i in issues if i["kind"] == "missing_link")["suggestions"] == [
        "workflow_export.md"
    ]
    assert st.search("导出")[0]["review_required"]
    for i in range(7):
        st.save(
            f"reference_t{i}.md",
            "reference",
            "材料",
            "材料" + "界" * 250,
            basis="verified",
            evidence="验" * 220,
        )
    hits = umem_search("材料", max_bytes=4096)
    assert (
        len(json.dumps(hits, ensure_ascii=False).encode()) <= 4096
        and hits[0]["truncated"]
    )
    assert len(umem_list(focus="材料", guide=True, max_bytes=4096).encode()) <= 4096


def test_scoped_inference_not_overwritten():
    st = Store()
    save("默认用英文回复。", basis="inferred", scope="仅翻译任务")
    receive(st, "以后用中文回复")
    assert "英文" in st.search("翻译")[0]["snippet"]
    assert st.search("中文")[0]["basis"] == "user"


def test_preview_against_all_topics_and_related_leads(tmp_path):
    test = save("默认用中文回复。", basis="user", preview=True)
    assert test["candidates"] == [] and not (tmp_path / "memory").exists()
    item = save("默认用中文回复。", basis="user")
    assert save("默认用英文回复。", preview=True)["issues"][0]["kind"] == "conflict"
    assert save("默认用中文回复。", preview=True)["issues"][0]["kind"] == "duplicate"
    assert (
        save(
            "默认用英文回复。",
            entry_id=item["entry_id"],
            expected_revision=item["revision"],
            preview=True,
        )["issues"]
        == []
    )
    save("其他提示", basis="user")
    st = Store()
    receive(st, "以后用英文回复")
    assert st.review("英文")["issues"][0]["kind"] == "incoming_conflict"
    assert "review_required" not in st.search("其他提示")[0]
    assert st.search("中文")[0]["review_required"]


def test_changed_scope_requires_new_evidence():
    item = save("先验证", scope="测试", basis="verified", evidence="dry run")
    save(
        "先验证",
        entry_id=item["entry_id"],
        expected_revision=item["revision"],
        scope="生产",
    )
    assert Store().search("生产")[0]["basis"] == "unknown"


def test_references_merge_across_phrasings(tmp_path):
    st = Store()
    st.init()
    log_session(tmp_path, st, "first", "以后用中文回复")
    log_session(tmp_path, st, "second", "Always reply in Chinese")
    dream(force=True, now=NOW)
    row = st.search("中文")[0]
    assert len(row["sources"]) == 2 and "other_matches" not in row
    for sid in row["sources"]:
        assert replay(st.root, sid)[0]["source_ref"] == sid


def test_explicit_dispute_delete_and_retain_after_roll_back(tmp_path, monkeypatch):
    st = Store()
    saved = save("默认用中文回复。", basis="user")
    log_session(tmp_path, st, "second", "Always reply in English")
    dream(force=True, now=NOW)
    pending = st.review()["issues"]
    sid = pending[0]["sources"][0]

    def fail(*args):
        raise RuntimeError("abort")

    with monkeypatch.context() as patch:
        patch.setattr(git_ops, "commit", fail)
        with pytest.raises(RuntimeError):
            st.delete(NAME, saved["entry_id"])
    assert st.review()["issues"] == pending
    assert "snippet" in replay(st.root, sid)[0]
    st.delete(NAME, saved["entry_id"])
    assert not st.review()["issues"]
    assert replay(st.root, sid)[0]["status"] == "unavailable"


def test_cli_hook_to_local_citation_and_dismiss(tmp_path):
    import subprocess
    import sys

    def invoke(*args, data=""):
        return subprocess.run(
            [sys.executable, "-m", "dreamem.cli", *args],
            input=data,
            text=True,
            capture_output=True,
            check=True,
        ).stdout

    save("默认用中文回复。", basis="user")
    path = tmp_path / ".codex/sessions/example.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps({"role": "user", "content": "Always reply in English"}) + "\n"
    )
    invoke(
        "hook",
        "session-end",
        "--client",
        "codex",
        data=json.dumps({"transcript_path": str(path)}),
    )
    invoke("dream", "--force")
    assert json.loads(invoke("status"))["pending_reviews"] == 1
    report = json.loads(invoke("review", "中文", "--guide"))
    hit = json.loads(invoke("search", "回答", "--mode", "related"))[0]
    issue = report["issues"][0]
    assert hit["review_ids"] == [issue["review_id"]]
    assert "English" in json.loads(invoke("replay", issue["sources"][0]))[0]["snippet"]
    invoke("dismiss", issue["review_id"])
    assert json.loads(invoke("status"))["pending_reviews"] == 0


def test_split_source_paths_stay_local(tmp_path, monkeypatch):
    st = Store()
    st.init()
    root = st.root
    repo = tmp_path / "git-local"
    (root / ".git").rename(repo)
    config = tmp_path / ".config/dreamem/storage.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"root": str(root), "git_dir": str(repo)}))
    monkeypatch.delenv("USER_MEM_DIR")
    log_session(tmp_path, st, "private-session-name", "Always reply in English")
    dream(force=True, now=NOW)
    sid = st.search("英文")[0]["sources"][0]
    assert replay(root, sid)[0]["kind"] == "user"
    assert not local_file(root).is_relative_to(root)
    assert "private-session-name" not in git(root, "log", "-p")
    assert "private-session-name" not in "".join(
        p.read_text() for p in root.rglob("*") if p.is_file()
    )


def test_corrupt_queue_fails_closed_and_preserves_inbox():
    st = Store()
    st.init()
    (st.root / PENDING).write_text('[{"kind":"bogus"}]')
    with pytest.raises(ValueError, match="Invalid pending"):
        receive(st, "以后用中文回复")
    assert (st.root / ".inbox/t0.md").is_file()
    assert not (st.root / "feedback_style.md").exists()
