import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest

from dreamem import hook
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
