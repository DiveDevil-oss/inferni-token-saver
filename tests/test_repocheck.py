"""--repo-check and --missing-repos: what they find, and that they change nothing."""
import json
import subprocess

import pytest

from inferni_token_saver import repocheck
from inferni_token_saver.__main__ import main


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                          check=True, capture_output=True, text=True).stdout


def commit(root, text):
    git(root, "add", "-A")
    git(root, "commit", "-qm", text)


@pytest.fixture
def lab(tmp_path):
    """A pushed project in a workspace."""
    remote, root = tmp_path / "remote.git", tmp_path / "work" / "Lab"
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    (root / "app.py").write_text("PORT = 8765\nLAB_KEY = 1\nopen('made.json')\n")
    (root / "old.py").write_text("OLD_KEY = 2\nport = 9999\n")
    (root / "README.md").write_text("`app.py`, port 8765, `LAB_KEY`, `made.json`\n")
    commit(root, "one")
    git(root, "remote", "add", "origin", str(remote))
    git(root, "push", "-qu", "origin", "main")
    return root


def test_a_tidy_project_has_nothing_to_do(lab):
    assert repocheck.check_project(lab) == []
    assert repocheck.report(lab.parent) == "Nothing to do: Lab"


def test_finds_open_work_and_merged_branches_and_changes_nothing(lab):
    git(lab, "branch", "done")
    git(lab, "push", "-q", "origin", "done")
    git(lab, "checkout", "-qb", "busy")
    (lab / "b.py").write_text("b = 1\n")
    commit(lab, "two")
    git(lab, "checkout", "-q", "main")
    (lab / "app.py").write_text("PORT = 8765\nLAB_KEY = 3\nopen('made.json')\n")
    before = git(lab, "for-each-ref"), git(lab, "status", "--porcelain"), (lab / ".git" / "index").read_bytes()
    assert repocheck.check_project(lab) == [
        "uncommitted: 1 file", "unpushed: 1 commit on busy", "merged branch left over (local): done",
        "merged branch left over (on the remote): origin/done"]
    index = (lab / ".git" / "index").read_bytes()
    assert (git(lab, "for-each-ref"), git(lab, "status", "--porcelain"), index) == before


def test_finds_what_the_readme_still_names(lab):
    (lab / "old.py").unlink()
    (lab / "README.md").write_text(
        "`app.py`, [old](old.py), `made.json`\nport 9999 and port 8765\n`OLD_KEY = 2` `LAB_KEY`\n"
        "`never_ours.json`, port 11434, `OLLAMA_MODELS`, https://example.com/old.py\n```\nold.py\n```\n")
    commit(lab, "two")
    assert repocheck.stale_references(lab) == [
        "README.md:1: file old.py", "README.md:2: port 9999", "README.md:3: setting OLD_KEY"]


def test_no_git_and_no_remote(tmp_path):
    (tmp_path / "Loose").mkdir()
    assert repocheck.check_project(tmp_path / "Loose") == ["not a git project"]
    subprocess.run(["git", "init", "-q", str(tmp_path / "Loose")], check=True)
    assert repocheck.check_project(tmp_path / "Loose") == ["no remote: nothing is pushed anywhere"]


@pytest.mark.parametrize("url", ["https://github.com/Me/Lab.git", "git@github.com:me/lab.git",
                                 "https://github.com/me/lab", "ssh://git@github.com/me/lab.git"])
def test_missing_repos_go_by_address(lab, monkeypatch, url):
    git(lab, "remote", "set-url", "origin", url)
    repos = [{"nameWithOwner": "Me/Lab", "url": "https://github.com/Me/Lab"},
             {"nameWithOwner": "Me/Gone", "url": "https://github.com/Me/Gone", "isPrivate": True, "isArchived": True}]
    monkeypatch.setattr(repocheck, "_github_repos", lambda: repos)
    assert repocheck.missing_repos(lab.parent) == ["https://github.com/Me/Gone (private, archived)"]


def test_the_commands(lab, tmp_path, monkeypatch, capsys):
    config = tmp_path / "config.toml"
    config.write_text(f"roots = [{json.dumps(str(tmp_path))}]\nworkspace = {json.dumps(str(lab.parent))}\n")
    monkeypatch.setattr(repocheck, "_github_repos", lambda: [])
    assert main(["--config", str(config), "--repo-check", "--missing-repos"]) == 0
    assert capsys.readouterr().out == "Nothing to do: Lab\nEvery GitHub repo of yours has a folder here.\n"

    def broken():
        raise repocheck.RepoCheckError("gh: not logged in")
    monkeypatch.setattr(repocheck, "_github_repos", broken)
    assert main(["--config", str(config), "--missing-repos"]) == 1
    assert "not logged in" in capsys.readouterr().out
