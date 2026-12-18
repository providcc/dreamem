import json
import shlex
import sys
from hashlib import sha256
from importlib.resources import files
from pathlib import Path

# Accept the original, unedited Claude README when upgrading an existing install.
OLD_CLAUDE_README = "75f269542abea41a9489bca2af5a9a4d8e68aa6d30c0007130c87cffb4bc4099"

PATHS = {
    "claude": ".claude/plugins/dreamem",
    "codex": ".codex/plugins/dreamem-local",
    "antigravity": ".gemini/config/plugins/dreamem",
    "opencode": ".config/opencode/plugins/dreamem",
}


def executable():
    # Keep uv's stable bin symlink. Resolving it would embed the private tool venv.
    script = Path(sys.argv[0]).absolute().with_name("dreamem")
    if script.is_file() and Path(sys.argv[0]).name == "dreamem":
        return str(script)
    script = Path(sys.executable).parent / "dreamem"
    if not script.is_file():
        raise RuntimeError("Install Dreamem with uv tool install --editable .")
    return str(script)


def render_template(path, command):
    template = path.read_text()
    if path.name == "hooks.json":
        command = shlex.quote(command)
    # Escape only the contents of a JSON string. The same syntax works for TS.
    return template.replace(
        "__DREAMEM_BIN__", json.dumps(command, ensure_ascii=False)[1:-1]
    ).encode()


def is_original_codex_hooks(path, content):
    # Only upgrade the exact generated file from before we added review labels.
    expected = json.loads(content)
    for groups in expected["hooks"].values():
        for group in groups:
            for hook in group["hooks"]:
                hook.pop("statusMessage", None)
    return path.read_bytes() == (json.dumps(expected, indent=2) + "\n").encode()


def is_original_opencode_index(path, content):
    # Only upgrade the exact unmodified previous OpenCode plugin template.
    old_block = """    await ctx.session.hook("prompt", (event) => {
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
    })"""
    new_block = """    await ctx.session.hook("prompt", (event) => {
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
    })"""
    expected = content.decode().replace(new_block, old_block, 1).encode()
    return expected != content and path.read_bytes() == expected


def install(client, remove=False):
    if client not in (*PATHS, "all"):
        raise ValueError("Choose all, claude, codex, antigravity or opencode")
    templates = Path(str(files("dreamem"))) / "templates/plugins"
    if not templates.exists():
        templates = Path(__file__).resolve().parents[2] / "templates/plugins"
    command = executable()
    for key in PATHS if client == "all" else [client]:
        src = templates / key
        dst = Path.home() / PATHS[key]
        paths = {
            dst / p.relative_to(src): render_template(p, command)
            for p in src.rglob("*")
            if p.is_file()
        }
        if not paths:
            raise RuntimeError(f"Missing templates: {key}")
        upgrades = set()
        for path, content in paths.items():
            if any(
                x.is_symlink()
                for x in (path, *path.parents)
                if x.is_relative_to(Path.home())
            ):
                raise ValueError(f"Refusing symlink: {path}")
            if path.exists() and path.read_bytes() != content:
                if (
                    key == "claude"
                    and path.name == "README.md"
                    and sha256(path.read_bytes()).hexdigest() == OLD_CLAUDE_README
                ) or (
                    key == "codex"
                    and path.name == "hooks.json"
                    and is_original_codex_hooks(path, content)
                ) or (
                    key == "opencode"
                    and path.name == "index.ts"
                    and is_original_opencode_index(path, content)
                ):
                    upgrades.add(path)
                else:
                    raise ValueError(f"Preserving modified file: {path}")
        for path, content in paths.items():
            if remove:
                path.unlink(missing_ok=True)
            elif path in upgrades:
                path.write_bytes(content)
            elif not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as out:
                    out.write(content)
        print(f"{'Detached' if remove else 'Generated'} {dst}")
        if remove:
            for path in sorted(
                {d for p in paths for d in p.parents if d.is_relative_to(dst)},
                key=lambda d: len(d.parts),
                reverse=True,
            ):
                if path.exists() and not any(path.iterdir()):
                    path.rmdir()
        elif key == "claude":
            print(f'claude plugin marketplace add "{dst}" --scope user')
            print("claude plugin install dreamem@dreamem-local --scope user")
        elif key == "codex":
            print(f'codex plugin marketplace add "{dst}"')
            print("codex plugin add dreamem@dreamem-local")
            print(
                "Review Dreamem in /hooks before first use. Check ~/.codex/config.toml [features] memories = false"
            )
        elif key == "opencode":
            print(
                "opencode mcp add --global dreamem -- " + shlex.quote(command) + " mcp"
            )
            print(
                "MCP config:",
                json.dumps(
                    {
                        "mcp": {
                            "servers": {
                                "dreamem": {
                                    "type": "local",
                                    "command": [command, "mcp"],
                                }
                            }
                        }
                    }
                ),
            )
