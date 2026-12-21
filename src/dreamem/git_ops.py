import os
import subprocess
from pathlib import Path

from .config import history_dir


def git(root: Path, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["PATH"] = os.pathsep.join([env.get("PATH") or os.defpath, os.defpath])
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    repo = history_dir(root)
    if repo != root / ".git":
        env.update(GIT_DIR=str(repo), GIT_WORK_TREE=str(root))
    return subprocess.run(
        ["git", "-c", "core.hooksPath=" + os.devnull, *args],
        cwd=root,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def initialize(root: Path):
    if not history_dir(root).exists():
        git(root, "init", "-q")
        git(root, "config", "--local", "user.name", "dreamem")
        git(root, "config", "--local", "user.email", "dreamem@local")
        (root / ".git/dreamem").touch()


def commit(root: Path, names: list[str], message: str):
    if not names:
        return
    tracked = set(git(root, "ls-files", "--", *names).splitlines())
    names = [name for name in names if name in tracked or (root / name).exists()]
    if not names:
        return
    try:
        git(root, "add", "-f", "-A", "--", *names)
        if git(root, "diff", "--cached", "--name-only", "--", *names):
            git(root, "commit", "--only", "-qm", message, "--", *names)
    except subprocess.CalledProcessError as error:
        try:
            git(root, "reset", "-q", "--", *names)
        except subprocess.CalledProcessError:
            try:
                git(root, "rm", "--cached", "-q", "--ignore-unmatch", "--", *names)
            except subprocess.CalledProcessError:
                pass
        raise RuntimeError(
            "Memory Git commit failed. Check the local repository."
        ) from error
