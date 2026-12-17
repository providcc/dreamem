import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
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
    assert "llm_skipped" in cli("dream", "--force", "--dry-run")
    assert json.loads(cli("status"))["inbox"] == 1
    for event in ["session-start", "session-end"]:
        for bad in ["", "{", '{"role":"user","content":"test"}']:
            result = subprocess.run(
                ["user-mem", "hook", event, "--client", "claude"],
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


def test_local_http_dream(tmp_path):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            )
            assert self.path == "/v1/chat/completions"
            assert self.headers["Authorization"] == "Bearer local-test"
            answers = [
                {},
                {
                    "signals": [
                        {
                            "target": "NEW:feedback_style.md",
                            "description": "style",
                            "content": "concise",
                            "confidence": 0.9,
                            "is_project_specific": False,
                        }
                    ]
                },
                {"patches": [{"op": "ADD", "content": "short answers"}]},
            ]
            body = {
                "choices": [
                    {"message": {"content": json.dumps(answers[len(requests) - 1])}}
                ]
            }
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            cli(
                "hook",
                "session-end",
                "--client",
                "opencode",
                data='[{"role":"user","content":"short answers sk-sample1234"}]',
            )
            result = cli(
                "dream",
                "--force",
                USER_MEM_LLM_BASE_URL=f"http://127.0.0.1:{server.server_port}/v1",
                USER_MEM_LLM_API_KEY="local-test",
                USER_MEM_LLM_MODEL="local-test",
                NO_PROXY="127.0.0.1",
            )
            assert json.loads(result)["consumed"] == 1
            assert "short answers" in cli("inspect", "feedback_style.md")
            assert "sample1234" not in str(requests) and len(requests) == 3
        finally:
            server.shutdown()
            thread.join()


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
