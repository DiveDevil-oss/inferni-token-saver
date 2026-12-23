import subprocess

import pytest

from inferni_token_saver import manuals


def git(*args, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                   capture_output=True)


def test_own_lines_replace_the_standard_ones_and_wrong_lines_are_refused():
    found = {m.name: m for m in manuals.wanted(["Python = python/cpython 3.14 Doc/library"])}
    assert found["python"].ref == "3.14" and "discord.js" in found
    for bad in ("x", "x = a/b main ../up", "x = a/b --upload-pack=evil docs", "x = a/b main /etc",
                ".git = a/b main docs"):
        with pytest.raises(ValueError):
            manuals.wanted([bad])


def test_a_long_page_of_a_manual_is_searched_too(tmp_path):
    from inferni_token_saver.files import Files
    from inferni_token_saver.knowledge import Source
    from inferni_token_saver.model import ModelError
    from inferni_token_saver.semantic import CodeIndex

    class NoModel:
        def embed(self, *args, **more):
            raise ModelError("off")
    page = tmp_path / "node" / "fs.md"
    page.parent.mkdir()
    page.write_text("some text about files\n" * 15_000 + "## copyParrot\ncopies one parrot to another\n")
    index = CodeIndex(Files([tmp_path]), NoModel(), "x", tmp_path / "data")
    manual = Source(str(page.parent), manuals.KIND, page.parent)
    assert "copyParrot" in index.search_all([manual], "copyParrot", 1, 2000)["results"][0]["text"]


def test_fetch_keeps_only_the_folder_and_the_old_copy_when_it_fails(tmp_path):
    repo = tmp_path / "up" / "me" / "lib.git"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs" / "a.md").write_text("one")
    (repo / "code.py").write_text("x = 1")
    git("init", "-q", "-b", "main", cwd=repo)
    git("add", ".", cwd=repo)
    git("commit", "-qm", "first", cwd=repo)
    base = (tmp_path / "up").as_uri() + "/"
    folder = tmp_path / "data" / "manuals"
    home = manuals.fetch(manuals.Manual("lib", "me/lib", "main", "docs"), folder, base)
    assert (home / "docs" / "a.md").read_text() == "one"
    assert not (home / "code.py").exists() and not (home / ".git").exists()
    with pytest.raises(OSError):
        manuals.fetch(manuals.Manual("lib", "me/lib", "main", "nothing"), folder, base)
    with pytest.raises(OSError):
        manuals.fetch(manuals.Manual("lib", "me/lib", "gone", "docs"), folder, base)
    assert (home / "docs" / "a.md").read_text() == "one"
    there = manuals.sources(tmp_path / "data")
    assert [s.root.name for s in there] == ["lib"]
    assert manuals.pick(there, "LIB") == there == manuals.pick(there, "") and manuals.pick(there, "other") == []
