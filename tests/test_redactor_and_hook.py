import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from dreamem import hook
from dreamem.file_io import lock
from dreamem.redactor import redact
from dreamem.store import Store

NOW = datetime(2026, 11, 12, tzinfo=UTC)


def test_redact():
    dirty = "sk-abcdef12 ghp_exampleTest AKIAABCDEFGHIJKLMN12 Bearer abc.def\n-----BEGIN PRIVATE KEY-----\nraw\n-----END PRIVATE KEY-----"
    assert redact(dirty).split() == ["[REDACTED]"] * 5
    assert redact("```py\n" + "x\n" * 11 + "```") == "[code block omitted]"
    assert "x" in redact("~~~\n" + "x\n" * 10 + "~~~")
    assert "secretvalue" not in redact("MY_API_KEY=secretvalue")
    assert (
        len(hook.collect([{"role": "user", "content": "人" * 5000}], "codex")) == 4000
    )


def test_transcript(tmp_path):
    path = tmp_path / ".codex/sessions/log.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text(
        '{"payload":{"type":"user_message","message":"hello"}}\n'
        '{"message":{"role":"assistant","content":"ignore"}}\n'
        '{"payload":{"role":"user","content":[{"type":"input_text","text":"hello"},'
        '{"type":"tool_result","text":"ignore"}]}}\n'
    )
    assert hook.collect({"transcript_path": str(path)}, "codex") == "hello"
    assert not hook.collect({"transcript_path": str(path)}, "claude")
    assert hook.collect({"lastUserInput": "test"}, "antigravity") == "test"


def test_gate(tmp_path, monkeypatch):
    root = tmp_path / "memory"
    calls = []
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: calls.append((cmd, kw)))
    for _ in range(4):
        hook.deliver(root, "yes", NOW, "claude")
    assert not calls
    assert json.loads((root / hook.STATE).read_text())["sessions_since_dream"] == 4
    with lock(root / ".store.lock"):
        hook.deliver(root, "yes", NOW, "claude")
    assert len(calls) == 1 and calls[0][1]["start_new_session"]
    (root / hook.STATE).write_text(json.dumps({"last_dream_at": NOW.isoformat()}))
    hook.deliver(root, "yes", NOW + timedelta(hours=23), "claude")
    assert len(calls) == 1
    hook.deliver(root, "yes", NOW + timedelta(hours=24), "claude")
    assert len(calls) == 2


def invoke(event, data, client="codex", **env):
    return subprocess.run(
        [sys.executable, "-m", "dreamem.hook", event, "--client", client],
        check=False,
        input=data,
        text=True,
        capture_output=True,
        timeout=2,
        env=os.environ | env,
    )


@pytest.mark.parametrize("event", ["session-start", "session-end"])
def test_fail_open(event, tmp_path):
    for data in ["", "{", '{"role":"user","content":"test"}']:
        result = invoke(event, data, USER_MEM_DIR=os.devnull + "/unwritable")
        assert result.returncode == 0 and not result.stderr
    assert not invoke(event, "{").stderr


def test_clients(tmp_path):
    Store().init()
    for client in hook.CLIENTS:
        for event in ["session-start", "pre-compact"]:
            result = invoke(event, "", client)
            assert "umem_read" in result.stdout and not result.stderr
            if client != "claude" or event != "pre-compact":
                assert json.loads(result.stdout)
    result = invoke(
        "session-end",
        '[{"role":"user","content":"sk-abcdefghi"},{"role":"assistant","content":"ignore"}]',
    )
    assert not result.stderr
    assert next((tmp_path / "memory/.inbox").glob("*.md")).read_text() == "[REDACTED]"


def test_session_end_delivers_while_store_is_locked(tmp_path):
    root = tmp_path / "memory"
    Store().init()
    with lock(root / ".store.lock"), ThreadPoolExecutor(max_workers=3) as pool:
        results = list(
            pool.map(
                lambda text: invoke(
                    "session-end", json.dumps({"role": "user", "content": text})
                ),
                ["one", "two", "three"],
            )
        )
    assert all(r.returncode == 0 and not r.stderr for r in results)
    assert sorted(p.read_text() for p in (root / ".inbox").glob("*.md")) == [
        "one",
        "three",
        "two",
    ]


def test_transcript_replay_observes_deletion_before_deduplicating(tmp_path):
    st = Store()
    name = "feedback_style.md"
    ident = st.save(name, "feedback", "style", "默认简短回复。")["entry_id"]
    st.delete(name, ident)
    path = tmp_path / ".codex/sessions/log.jsonl"
    path.parent.mkdir(parents=True)
    payload = {"transcript_path": str(path)}
    now = datetime.now(UTC)
    row = {"payload": {"type": "user_message", "message": "I prefer short answers"}}
    earlier = dict(row, timestamp=(now - timedelta(days=1)).isoformat())
    later = dict(row, timestamp=(now + timedelta(days=1)).isoformat())
    other = {"role": "user", "content": "Always reply in English"}
    path.write_text("".join(json.dumps(r) + "\n" for r in [row, earlier, other]))
    assert hook.collect(payload, "codex") == other["content"]
    with path.open("a") as f:
        f.write(json.dumps(later) + "\n")
    assert "I prefer short answers" in hook.collect(payload, "codex")


def test_clean_per_turn_redaction_and_newest_turn_preservation():
    # An unclosed code fence in turn 1 must not swallow turn 2.
    unclosed = "```py\n" + "x\n" * 12
    cleaned = hook.clean([unclosed, "以后请用中文回复"])
    assert "[code block omitted]" in cleaned
    assert "以后请用中文回复" in cleaned

    # When total length exceeds 4000 chars across turns, keep newest turns intact.
    older = "old-" + "a" * 2800
    newer = "new-" + "b" * 2000
    packed = hook.clean([older, newer])
    assert newer in packed
    assert older not in packed
    assert len(packed) <= 4000


def test_transcript_antigravity_cli_root_and_due_backlog(tmp_path):
    cli_path = tmp_path / ".gemini/antigravity-cli/brain/s1/session.jsonl"
    cli_path.parent.mkdir(parents=True)
    cli_path.write_text('{"role":"user","content":"from agy cli"}\n')
    assert hook.collect({"transcript_path": str(cli_path)}, "antigravity") == "from agy cli"

    root = tmp_path / "memory"
    root.mkdir()
    (root / hook.STATE).write_text(json.dumps({"last_dream_at": NOW.isoformat()}))
    assert not hook.due(root, NOW + timedelta(minutes=5), 50)
    assert hook.due(root, NOW + timedelta(minutes=10), 50)
    # Naive/aware mix should not crash
    (root / hook.STATE).write_text(
        json.dumps({"last_dream_at": NOW.replace(tzinfo=None).isoformat()})
    )
    assert hook.due(root, NOW + timedelta(hours=24), 5)
