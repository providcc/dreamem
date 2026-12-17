import pytest


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    monkeypatch.setenv("USER_MEM_DIR", str(tmp_path / "memory"))
    for key in ("BASE_URL", "MODEL", "API_KEY"):
        monkeypatch.delenv("USER_MEM_LLM_" + key, raising=False)
