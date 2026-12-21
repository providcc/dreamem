import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from dreamem.installer import PATHS


def cli(*args, data="", **env):
    return subprocess.run(
        [sys.executable, "-m", "dreamem.cli", *args],
        input=data,
        text=True,
        capture_output=True,
        env=os.environ | env,
        timeout=10,
        check=True,
    ).stdout


def test_cli_smoke(tmp_path):
    assert "dream" in cli("--help")
    assert "memory" in cli("init")
    assert "User Memory Index" in cli("inspect")
    assert json.loads(cli("status"))["active"] == 0
    assert "archived" in cli("dream", "--force", "--dry-run")
    assert "umem_save" in cli("hook", "session-start", "--client", "claude", data="{")
    cli(
        "hook",
        "session-end",
        "--client",
        "codex",
        data='{"role":"user","content":"short answers"}',
    )
    assert json.loads(cli("dream", "--force", "--dry-run"))["consumed"] == 1
    assert json.loads(cli("status"))["inbox"] == 1
    for event in ["session-start", "session-end"]:
        for bad in ["", "{", '{"role":"user","content":"test"}']:
            result = subprocess.run(
                ["dreamem", "hook", event, "--client", "claude"],
                check=False,
                input=bad,
                capture_output=True,
                text=True,
                env=os.environ | {"USER_MEM_DIR": os.devnull + "/memory"},
            )
            assert result.returncode == 0 and not result.stderr


def test_plugin_lifecycle(tmp_path):
    config = tmp_path / ".codex/config.toml"
    config.parent.mkdir()
    config.write_text("personal")
    assert "memories = false" in cli("attach")
    cli("attach")
    for rel in PATHS.values():
        folder = tmp_path / rel
        assert folder.is_dir()
        for path in folder.rglob("*.json"):
            assert json.loads(path.read_text())
    cli("detach")
    assert not any((tmp_path / rel).exists() for rel in PATHS.values())
    assert config.read_text() == "personal"
    cli("attach", "--client", "opencode")
    ts = tmp_path / PATHS["opencode"] / "index.ts"
    ts.write_text("manually updated")
    with pytest.raises(subprocess.CalledProcessError):
        cli("detach", "--client", "opencode")
    assert ts.read_text() == "manually updated"


def test_codex_hook_labels_and_upgrade(tmp_path):
    cli("attach", "--client", "codex")
    path = next((tmp_path / PATHS["codex"]).rglob("hooks.json"))
    current = path.read_bytes()
    old = json.loads(current)
    labels = {
        groups[0]["hooks"][0].pop("statusMessage") for groups in old["hooks"].values()
    }
    assert len(labels) == 3 and all(label.startswith("Dreamem: ") for label in labels)
    path.write_text(json.dumps(old, indent=2) + "\n")
    cli("attach", "--client", "codex")
    assert path.read_bytes() == current
    old["hooks"]["SessionStart"][0]["hooks"][0]["command"] = "custom"
    path.write_text(json.dumps(old, indent=2) + "\n")
    with pytest.raises(subprocess.CalledProcessError):
        cli("attach", "--client", "codex")
    assert json.loads(path.read_text()) == old


def test_hook_watchdog():
    with subprocess.Popen(
        ["dreamem", "hook", "session-end", "--client", "codex"],
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        try:
            assert process.wait(timeout=1) == 0
            assert process.stderr.read() == b""
        finally:
            process.kill()


def test_background_dream(tmp_path):
    import time

    for _ in range(5):
        cli(
            "hook",
            "session-end",
            "--client",
            "opencode",
            data='[{"role":"user","content":"Always reply in English"}]',
        )
    inbox = tmp_path / "memory/.inbox"
    deadline = time.monotonic() + 5
    while list(inbox.glob("*.md")) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not list(inbox.glob("*.md"))
    assert "默认用英文回复" in cli("inspect", "feedback_style.md")
    assert json.loads(cli("status"))["last_result"]["consumed"] == 5


@pytest.mark.parametrize("event", ["session-start", "pre-compact", "session-end"])
def test_hooks_load_only_stdlib(event, tmp_path):
    cli("init")
    script = """
import sys
from dreamem.cli import app
app()
assert not ({"mcp", "httpx", "typer", "yaml", "dreamem.store"} & sys.modules.keys())
"""
    result = subprocess.run(
        [sys.executable, "-S", "-c", script, "hook", event, "--client", "codex"],
        env=os.environ
        | {"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"), "PATH": ""},
        input='{"role":"user","content":"test"}',
        text=True,
        capture_output=True,
        check=True,
    )
    if event == "session-end":
        assert next((tmp_path / "memory/.inbox").glob("*.md")).read_text() == "test"
    else:
        assert "umem_read" in result.stdout


def test_absolute_plugin_commands(tmp_path):
    import shlex

    cli("init")
    output = cli("attach")
    command = str(Path(sys.executable).parent / "dreamem")
    assert command in output
    for client, rel in PATHS.items():
        folder = tmp_path / rel
        if client == "opencode":
            assert json.dumps(command) in (folder / "index.ts").read_text()
            continue
        data = json.loads(next(folder.rglob("hooks.json")).read_text())
        events = data.get("hooks", data.get("dreamem"))
        start = events["SessionStart"][0]
        shell = start.get("hooks", [start])[0]["command"]
        assert shlex.split(shell)[0] == command and "uv run" not in shell
        result = subprocess.run(
            ["/bin/sh", "-c", shell],
            capture_output=True,
            text=True,
            env=os.environ | {"PATH": ""},
            check=True,
        )
        assert "umem_read" in result.stdout
        mcp = next(
            folder.rglob("mcp_config.json" if client == "antigravity" else ".mcp.json")
        )
        assert (
            json.loads(mcp.read_text())["mcpServers"]["dreamem"]["command"] == command
        )


def test_opencode_upgrade_and_dream_drain_and_status_errors(tmp_path):
    from dreamem.config import ERROR_LOG

    cli("attach", "--client", "opencode")
    ts = tmp_path / PATHS["opencode"] / "index.ts"
    current = ts.read_text()
    old = current.replace(
        """    await ctx.session.hook("prompt", (event) => {
      const text = event.prompt?.text
      if (!text) return
      const messages = pending.get(event.sessionID) ?? []
      messages.push(text)
      pending.set(event.sessionID, messages)
    })
    await ctx.session.hook("context", async (event) => {
      const text = contexts.get(event.sessionID) ?? await hook("session-start")
      if (text) {
        contexts.set(event.sessionID, text)
        event.system.push({ type: "text", text })
      }
    })
    await ctx.session.hook("compaction", async (event) => {
      const text = await hook("pre-compact")
      if (text) {
        contexts.set(event.sessionID, text)
        event.system.push({ type: "text", text })
      }
    })""",
        """    await ctx.session.hook("prompt", (event) => {
      const messages = pending.get(event.sessionID) ?? []
      messages.push(event.prompt.text)
      pending.set(event.sessionID, messages)
    })
    await ctx.session.hook("context", async (event) => {
      const text = contexts.get(event.sessionID) ?? await hook("session-start")
      contexts.set(event.sessionID, text)
      if (text) event.system.push({ type: "text", text })
    })
    await ctx.session.hook("compaction", async (event) => {
      const text = await hook("pre-compact")
      contexts.set(event.sessionID, text)
      if (text) event.system.push({ type: "text", text })
    })""",
    )
    assert old != current
    ts.write_text(old)
    cli("attach", "--client", "opencode")
    assert ts.read_text() == current

    ts.write_text(old + "\n// user edit\n")
    with pytest.raises(subprocess.CalledProcessError):
        cli("attach", "--client", "opencode")

    cli("init")
    inbox = tmp_path / "memory/.inbox"
    for i in range(30):
        (inbox / f"{i:02}.md").write_text(
            "Always reply in Chinese" if i == 0 else f"msg {i}"
        )
    out = json.loads(cli("dream", "--force", "--drain"))
    assert out["consumed"] == 30 and out["batches"] == 2
    assert not list(inbox.iterdir())

    (tmp_path / "memory" / ERROR_LOG).write_text(
        "2026-12-18 dream RuntimeError: sample\n"
    )
    status = json.loads(cli("status"))
    assert status["recent_errors"] == ["2026-12-18 dream RuntimeError: sample"]


def test_separate_history(tmp_path, monkeypatch):
    from dreamem.config import memory_dir
    from dreamem.git_ops import git
    from dreamem.store import Store

    root = tmp_path / "Documents" / "Memory"
    repo = tmp_path / "history.git"
    Store(root).init()
    head = git(root, "rev-parse", "HEAD")
    (root / ".git").rename(repo)
    config = tmp_path / ".config/dreamem/storage.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"root": str(root), "git_dir": str(repo)}))
    assert memory_dir() == tmp_path / "memory"  # explicit override wins
    monkeypatch.delenv("USER_MEM_DIR")
    assert json.loads(cli("status"))["root"] == str(root)
    Store().save("profile_test.md", "profile", "test", "test entry")
    assert git(root, "rev-parse", "HEAD^") == head
    assert not (root / ".git").exists()
    assert "profile_test.md" in cli("hook", "session-start", "--client", "codex")
    (root / "profile_bad.md").symlink_to(root / "profile_test.md")
    with pytest.raises(ValueError, match="Symlinks"):
        Store().read(["profile_bad.md"])
    (repo / "dreamem").unlink()
    with pytest.raises(ValueError, match="existing Dreamem"):
        Store(root).init()
    assert not (root / ".git").exists()


def test_unavailable_storage(tmp_path, monkeypatch):
    from dreamem.config import memory_dir

    monkeypatch.delenv("USER_MEM_DIR")
    config = tmp_path / ".config/dreamem/storage.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"root": "~/missing", "git_dir": "~/local.git"}))
    with pytest.raises(ValueError, match="existing Dreamem"):
        memory_dir()
    assert cli("hook", "session-start", "--client", "codex") == ""
    assert not (tmp_path / "missing").exists()
    assert not (tmp_path / ".user-memory").exists()


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"root": "relative", "git_dir": "~/history"},
        {"root": "~/data", "git_dir": "~/data/history"},
        {"root": "~/history/data", "git_dir": "~/history"},
    ],
)
def test_invalid_storage_does_not_initialize(tmp_path, monkeypatch, config):
    from dreamem.store import Store

    monkeypatch.delenv("USER_MEM_DIR")
    path = tmp_path / ".config/dreamem/storage.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(config))
    with pytest.raises(ValueError):
        Store().init()
    assert cli("hook", "session-start", "--client", "codex") == ""
    assert not (tmp_path / ".user-memory").exists()


def test_cli_focused_review_replay_and_search(tmp_path):
    from dreamem.store import Store

    assert json.loads(cli("search", "design")) == []
    assert not (tmp_path / "memory").exists()
    st = Store()
    st.save("feedback_test.md", "feedback", "design", "blue", basis="inferred")
    (st.root / ".inbox/input.md").write_text("Always reply in English")
    report = json.loads(cli("review", "blue"))
    assert report["issues"][0]["kind"] == "unconfirmed"
    assert report["notes"][0]["basis"] == "inferred"
    info = json.loads(cli("replay", "English"))[0]
    assert info["ref"].startswith("turn:")
    cli("dream", "--force")
    note = json.loads(cli("search", "英文", "--no-archive"))[0]
    assert note["evidence"] == info["ref"]
    transcript = tmp_path / ".codex/sessions/log.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(
        json.dumps({"role": "user", "content": "Always reply in English"})
    )
    evidence = json.loads(
        cli("replay", info["ref"], "--transcript", str(transcript), "--client", "codex")
    )
    assert evidence[0]["snippet"] == "Always reply in English"
