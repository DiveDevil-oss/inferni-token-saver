import shutil
import subprocess

import pytest

from inferni_token_saver.files import FileError, Files
from inferni_token_saver.scenarios import git_material, log_digest, project_material, scan_log

LOG = """2026-12-01 10:00:01 INFO bot started
2026-12-01 10:00:05 WARNING slow response 1200ms
2026-12-01 10:05:00 ERROR could not reach api (attempt 1)
2026-12-01 10:06:00 ERROR could not reach api (attempt 2)
Traceback (most recent call last):
  File "bot.py", line 42, in run
    client.connect()
ConnectionError: token=abcdefghijklmnop rejected
2026-12-01 10:07:00 INFO shutting down
"""


def test_log_errors_are_grouped_with_the_latest_traceback_in_full(root):
    (root / "bot.log").write_text(LOG)
    scan = scan_log(Files([root]), str(root / "bot.log"))
    assert scan["errors"] == 3 and scan["different_errors"] == 2 and scan["warnings"] == 1
    newest, older = scan["error_groups"]
    assert newest["message"].startswith("ConnectionError") and "abcdefghijklmnop" not in newest["message"]
    assert older["count"] == 2 and (older["first_line"], older["last_line"]) == (3, 4)
    assert scan["latest_error"][0].startswith("5: Traceback") and scan["latest_error"][-1].startswith("8: ")
    assert "2 times (lines 3-4)" in log_digest(scan)


def test_a_clean_log_says_so(root):
    (root / "ok.log").write_text("all good\n" * 5)
    scan = scan_log(Files([root]), str(root / "ok.log"))
    assert scan["summary"] == "No errors found" and scan["last_lines"][0] == "1: all good"


def test_huge_logs_only_read_the_end(root, monkeypatch):
    monkeypatch.setattr("inferni_token_saver.scenarios.LOG_TAIL_BYTES", 1000)
    (root / "big.log").write_text("noise line\n" * 500 + "FATAL disk full\n")
    scan = scan_log(Files([root]), str(root / "big.log"))
    assert scan["errors"] == 1 and "last 2 MB" in scan["note"]


def test_project_material_picks_readme_config_and_entry_points(root):
    proj = root / "proj"
    (proj / "src").mkdir(parents=True)
    (proj / "README.md").write_text("# My Bot\nA discord bot.\n")
    (proj / "pyproject.toml").write_text('[project]\nname = "mybot"\n')
    (proj / "bot.py").write_text("print('hi')\n")
    (proj / "src" / "util.py").write_text("x = 1\n")
    (proj / ".env").write_text("TOKEN=secret")
    folder, text = project_material(Files([root]), str(proj), 100_000)
    assert folder == proj.resolve()
    assert "===== README.md" in text and "===== pyproject.toml" in text and "===== bot.py" in text
    assert "secret" not in text and "4 files" in text and "src/" in text


def test_project_material_fits_the_budget(root):
    (root / "README.md").write_text("word " * 50_000)
    _, text = project_material(Files([root]), str(root), 5_000)
    assert len(text) < 6_000


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
def test_git_material_has_commits_and_uncommitted_changes(root):
    def git(*a):
        subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True)
    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "Tester")
    (root / "a.py").write_text("print(1)\n")
    git("add", ".")
    git("commit", "-qm", "Add a.py")
    (root / "a.py").write_text("print(2)\n")
    _, text, full = git_material(Files([root]), str(root), 5, 50_000)
    assert "Add a.py" in text and "Uncommitted changes" in text and "+print(2)" in text and full > 0


def test_git_material_needs_a_git_project(root):
    with pytest.raises(FileError, match="isn't a git project|git isn't installed"):
        git_material(Files([root]), str(root), 5, 50_000)


def test_an_error_during_another_error_is_one_error_with_its_start_and_place(root):
    one = """Traceback (most recent call last):
  File "C:\\app\\vnc_relay.py", line 80, in relay
    backend = socket.create_connection((host, port))
  File "C:\\Python311\\Lib\\socket.py", line 836, in create_connection
    sock.connect(sa)
TimeoutError: timed out

During handling of the above exception, another exception occurred:

Traceback (most recent call last):
  File "C:\\app\\vnc_relay.py", line 84, in relay
    handler.send_error(502, "VNC server not reachable")
  File "C:\\Python311\\Lib\\socketserver.py", line 834, in write
    self._sock.sendall(b)
ConnectionAbortedError: [WinError 10053] aborted
----------------------------------------
"""
    other = """Traceback (most recent call last):
  File "C:\\app\\upload.py", line 9, in send
    push(data)
ConnectionAbortedError: [WinError 10053] aborted
"""
    (root / "chain.log").write_text(one + one + other, encoding="utf-8")
    scan = scan_log(Files([root]), str(root / "chain.log"))
    assert scan["errors"] == 3 and scan["different_errors"] == 2
    upload, vnc = scan["error_groups"]
    assert upload["own_code"].endswith("upload.py, in send: push(data)") and "started_with" not in upload
    assert vnc["count"] == 2 and vnc["message"].startswith("ConnectionAbortedError")
    assert vnc["started_with"] == "22: TimeoutError: timed out"
    assert vnc["own_code"] == '28: vnc_relay.py, in relay: handler.send_error(502, "VNC server not reachable")'
    assert "VNC server not reachable" in log_digest(scan)


def test_headers_are_not_errors_and_any_error_name_counts(root):
    one = """Exception in thread guard-off:
Traceback (most recent call last):
  File "/app/engine.py", line 3, in run
    raise ConnectTimeout(e)
requests.exceptions.ConnectTimeout: no answer
server: started again
"""
    (root / "names.log").write_text("ERROR disk full\n" + one + one, encoding="utf-8")
    scan = scan_log(Files([root]), str(root / "names.log"))
    assert scan["errors"] == 3 and scan["different_errors"] == 2
    assert scan["error_groups"][0]["message"] == "requests.exceptions.ConnectTimeout: no answer"
    assert "server: started" not in " ".join(scan["latest_error"])
    digest = log_digest(scan)
    assert digest.index("ConnectTimeout: no answer") < digest.index("disk full")     # most frequent first
