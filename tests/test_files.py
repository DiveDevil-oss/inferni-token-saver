import pytest

from inferni_token_saver.files import REDACTED, FileError, Files, estimate_tokens, redact


def test_paths_outside_the_allowed_folders_are_refused(root, tmp_path):
    (tmp_path / "outside.txt").write_text("x")
    f = Files([root])
    with pytest.raises(FileError, match="outside the folders"):
        f.resolve(str(tmp_path / "outside.txt"))
    with pytest.raises(FileError, match="outside the folders"):
        f.resolve(str(root / ".." / "outside.txt"))


def test_secret_files_cannot_be_read_or_searched(root):
    (root / ".env").write_text("TOKEN=abc")
    (root / "id_rsa").write_text("key")
    (root / "app.py").write_text("print('TOKEN')\n")
    f = Files([root])
    with pytest.raises(FileError, match="holds secrets"):
        f.read_lines(str(root / ".env"), 1, 10)
    hits = f.search(str(root), "TOKEN")["matches"]
    assert [h["file"] for h in hits] == ["app.py"]


def test_search_returns_only_matching_lines_and_skips_junk_folders(root):
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("one\nERROR here\nthree\n")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "b.js").write_text("ERROR in a dependency\n")
    (root / "image.bin").write_bytes(b"\x00\x01ERROR")
    out = Files([root]).search(str(root), "error", context=1)
    assert out["matches"] == [{"file": "src\\a.py" if "\\" in str(root) else "src/a.py", "line": 2,
                               "text": ["one", "ERROR here", "three"]}]


def test_search_glob_regex_and_limits(root):
    (root / "x.log").write_text("\n".join(f"line {i}" for i in range(100)))
    (root / "x.txt").write_text("line 5\n")
    f = Files([root])
    out = f.search(str(root), r"line \d$", regex=True, glob="*.log")
    assert [m["line"] for m in out["matches"]] == list(range(1, 11))
    assert "more" in f.search(str(root), "line", max_results=3)
    with pytest.raises(FileError, match="Bad pattern"):
        f.search(str(root), "(", regex=True)


def test_read_lines_pages_through_a_file_and_redacts(root):
    lines = [f"row {i}" for i in range(1, 11)] + ["api_key = sk-ant-abcdefghijklmnopqrstuvwxyz123"]
    (root / "f.txt").write_text("\n".join(lines))
    out = Files([root]).read_lines(str(root / "f.txt"), 9, 2)
    assert out["lines"] == ["9: row 9", "10: row 10"] and "start=11" in out["more"]
    last = Files([root]).read_lines(str(root / "f.txt"), 11, 5)
    assert "sk-ant" not in last["lines"][0] and REDACTED in last["lines"][0] and "more" not in last


def test_info_gives_size_and_advice(root):
    (root / "small.txt").write_text("hi\n")
    (root / "big.txt").write_text("word " * 20000)
    f = Files([root])
    assert f.info(str(root / "small.txt"))["advice"].startswith("Small")
    big = f.info(str(root / "big.txt"))
    assert big["tokens_if_read_whole"] == 25000 and big["advice"].startswith("Large")
    assert f.info(str(root))["files"] == 2


def test_relative_paths_use_the_only_root(root):
    (root / "a.txt").write_text("x")
    assert Files([root]).resolve("a.txt") == (root / "a.txt").resolve()


def test_redaction_patterns():
    assert redact("password: hunter2hunter") == f"password: {REDACTED}"
    assert REDACTED in redact("ghp_" + "a" * 36)
    assert REDACTED in redact("https://discord.com/api/webhooks/123/abc-DEF")
    assert redact("nothing secret here") == "nothing secret here"


def test_utf16_and_bom_files_are_text(root):
    (root / "u16.txt").write_bytes("héllo\nworld\n".encode("utf-16"))
    f = Files([root])
    assert f.is_text(root / "u16.txt")
    assert f.read_lines(str(root / "u16.txt"), 1, 1)["lines"] == ["1: héllo"]


def test_estimate_tokens():
    assert estimate_tokens("abcd" * 100) == 100
    assert estimate_tokens(0) == 1


@pytest.mark.parametrize("line,hidden", [
    ("DISCORD_TOKEN=abcdefghijk123", True),
    ("api-key: 'zyxwvutsrq'", True),
    ("Co-Authored-By: Claude Opus 5.5", False),
    ("tokens: 1234567", False),
    ("Author: Somebody Important", False),
])
def test_redaction_catches_secret_names_but_not_ordinary_words(line, hidden):
    assert (REDACTED in redact(line)) is hidden


def test_search_context_merges_overlapping_blocks(root):
    (root / "m.js").write_text("x\nrequire a\nrequire b\ny\nz\nz\nz\nrequire c\n")
    out = Files([root]).search(str(root), "require", context=1)
    assert [(m["line"], m["text"]) for m in out["matches"]] == [
        (2, ["x", "require a", "require b", "y"]), (8, ["z", "require c"])]
    assert out["matches"][0]["lines"] == "1-4"
