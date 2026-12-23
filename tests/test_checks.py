import subprocess

import pytest

from inferni_token_saver import checks


@pytest.fixture
def project(tmp_path):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=tmp_path, check=True,
                       capture_output=True)
    git("init", "-q")
    (tmp_path / "old.py").write_text("import os\n")
    (tmp_path / ".gitignore").write_text(".env\n")
    git("add", ".")
    git("commit", "-qm", "first")
    return tmp_path


@pytest.mark.skipif(not checks.tool("ruff"), reason="ruff isn't installed")
def test_only_changed_files_are_checked_unless_asked(project):
    assert checks.check_code(project)["files"] == 0
    (project / "new.py").write_text("print(missing_name)\n")
    out = checks.check_code(project)
    assert out["files"] == 1 and out["problems"] == 1 and out["found"][0].startswith("new.py:1 F821")
    subprocess.run(["git", "add", "."], cwd=project, check=True, capture_output=True)
    assert any(f.startswith("old.py:1 F401") for f in checks.check_code(project, everything=True)["found"])


@pytest.mark.skipif(not checks.tool("node"), reason="node isn't installed")
def test_broken_javascript_is_found(project):
    (project / "a.js").write_text("const a = 1;\nconst b = ;\n")
    assert checks.check_code(project)["found"][0].startswith("a.js:2 SyntaxError")


@pytest.mark.skipif(not checks.tool("gitleaks"), reason="gitleaks isn't installed")
def test_a_secret_is_found_and_never_shown(project):
    key = "ghp_" + "aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3zA5"
    (project / "a.txt").write_text(f"token = {key}\n")
    (project / ".env").write_text(f"token = {key}\n")     # ignored by git: fine there
    for everything in (False, True):
        subprocess.run(["git", "add", "."], cwd=project, check=True, capture_output=True)
        out = checks.check_code(project, everything)
        secrets = [f for f in out["found"] if "SECRET" in f]
        assert len(secrets) == 1 and secrets[0].startswith("a.txt:1 SECRET") and key not in str(out)


def test_a_missing_tool_is_said(project, monkeypatch):
    monkeypatch.setattr(checks, "tool", lambda name: None)
    (project / "new.py").write_text("x = 1\n")
    assert checks.check_code(project)["not_installed"] == ["ruff", "gitleaks"]
    with pytest.raises(ValueError, match="pip install"):
        checks.find_structure(project, "x", "python")


@pytest.mark.skipif(not checks.tool("ast-grep"), reason="ast-grep isn't installed")
def test_code_is_found_by_its_shape(project):
    (project / "b.py").write_text("run(\n    'x',\n    shell=True)\nrun('y')\n")
    out = checks.find_structure(project, "run($$$, shell=True)", "python")
    assert out["matches"] == 1 and out["found"][0].startswith("b.py:1 run(")
    assert checks.find_structure(project, "nothing($A)", "python")["matches"] == 0
