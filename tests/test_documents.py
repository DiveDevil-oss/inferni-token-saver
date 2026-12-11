import io
import struct
import zipfile
import zlib

import anyio
import httpx
import pytest
from mcp.client import Client

from inferni_token_saver.extract import ExtractError, _png, _zip_text, image_size, image_tokens, kind_of, read_document
from inferni_token_saver.server import build_server
from inferni_token_saver.web import fetch, main_text

pytest.importorskip("pypdfium2")


def make_pdf(pages: list[str | None]) -> bytes:
    """A small real PDF. A page given as None has no text (like a scan): just a filled box."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None,
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        stream = (f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET" if text else "0 0 1 rg 100 100 200 200 re f").encode()
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream.decode()}\nendstream")
        content = len(objs)
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content} 0 R "
                    f"/Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out = b"%PDF-1.4\n"
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def make_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, body in files.items():
            z.writestr(name, body)
    return buf.getvalue()


PNG = _png(4, 3, bytes(4 * 3 * 3), 12)


def test_kinds():
    assert kind_of("a.PDF") == "document" and kind_of("b.docx") == "document"
    assert kind_of("c.html") == "html" and kind_of("d.jpg") == "image" and kind_of("e.py") is None


def test_pdf_text_pages():
    text, notes = read_document(make_pdf(["Hello invoice 42", "Second page total 99"]), ".pdf")
    assert "Hello invoice 42" in text and "Second page total 99" in text
    assert "--- page 2 ---" in text and notes["pages"] == 2 and "scanned_pages" not in notes


def test_scanned_pages_go_to_the_vision_model():
    seen = []

    def vision(system, prompt, pics):
        seen.append(pics[0])
        return "TRANSCRIBED SCAN"
    text, notes = read_document(make_pdf(["Typed page here", None, None]), ".pdf", vision=vision, max_scans=1)
    assert "Typed page here" in text and "TRANSCRIBED SCAN" in text
    assert len(seen) == 1 and seen[0].startswith(b"\x89PNG") and image_size(seen[0])[0] > 100
    assert notes["pages_read_by_vision_model"] == 1 and "1 scanned page(s) not read" in notes["scanned_pages_skipped"]


def test_scan_without_vision_model_is_explained():
    with pytest.raises(ExtractError, match="vision model"):
        read_document(make_pdf([None]), ".pdf")


def test_office_files_without_markitdown():
    docx = make_zip({"word/document.xml": "<w:document><w:body><w:p><w:r><w:t>Quarterly &amp; plan</w:t></w:r>"
                                          "</w:p><w:p><w:r><w:t>Second para</w:t></w:r></w:p></w:body></w:document>"})
    assert _zip_text(docx, ".docx").split() == ["Quarterly", "&", "plan", "Second", "para"]
    pptx = make_zip({"ppt/slides/slide2.xml": "<a:p><a:t>Two</a:t></a:p>",
                     "ppt/slides/slide10.xml": "<a:p><a:t>Ten</a:t></a:p>",
                     "ppt/slides/slide1.xml": "<a:p><a:t>One</a:t></a:p>"})
    t = _zip_text(pptx, ".pptx")
    assert t.index("One") < t.index("Two") < t.index("Ten")
    xlsx = make_zip({"xl/sharedStrings.xml": "<sst><si><t>Name</t></si><si><t>Bob</t></si></sst>",
                     "xl/worksheets/sheet1.xml": '<sheetData><row r="1"><c r="A1" t="s"><v>0</v></c>'
                                                 '<c r="B1"><v>5</v></c></row><row r="2"><c r="A2" t="s"><v>1</v>'
                                                 '</c></row></sheetData>'})
    assert "Name | 5" in _zip_text(xlsx, ".xlsx") and "Bob" in _zip_text(xlsx, ".xlsx")
    with pytest.raises(ExtractError, match="damaged"):
        _zip_text(b"not a zip", ".docx")


def test_docx_through_read_document():
    docx = make_zip({"[Content_Types].xml": '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/'
                                            'package/2006/content-types"/>',
                     "word/document.xml": "<w:document><w:body><w:p><w:r><w:t>Hello from Word</w:t></w:r></w:p>"
                                          "</w:body></w:document>"})
    text, _ = read_document(docx, ".docx")
    assert "Hello from Word" in text


def test_image_sizes_and_tokens():
    assert image_size(PNG) == (4, 3)
    jpeg = (b"\xff\xd8\xff\xe0" + struct.pack(">H", 4) + b"\x00\x00" + b"\xff\xc0"
            + struct.pack(">HBHH", 17, 8, 600, 800) + bytes(8))
    assert image_size(jpeg) == (800, 600)
    assert image_tokens(_png(2000, 2000, bytes(3), 0)) == 1600 or image_tokens(PNG) == 1


def test_main_text_keeps_the_article():
    pytest.importorskip("trafilatura")
    body = " ".join(["The river project finished early and under budget this spring."] * 12)
    html = (f"<html><head><title>News</title></head><body><nav>Home About Contact Login</nav>"
            f"<article><h1>River project</h1><p>{body}</p></article><footer>Cookie policy (c) 2026</footer>"
            f"</body></html>")
    title, text = main_text(html)
    assert title == "News" and "river project finished" in text and "Cookie policy" not in text


def test_fetch_knows_documents_and_pictures(monkeypatch):
    monkeypatch.setattr("inferni_token_saver.web._check_host", lambda url, allow: None)
    pdf = make_pdf(["web pdf"])

    def handler(request):
        if request.url.path.endswith(".pdf"):
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=pdf)
        if request.url.path.endswith(".bin"):
            return httpx.Response(200, headers={"content-type": "text/plain"}, content=pdf)
        return httpx.Response(200, headers={"content-type": "image/png"}, content=PNG)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    got = fetch("https://x.test/a.pdf", client=client)
    assert got["kind"] == "document" and got["suffix"] == ".pdf" and got["body"] == pdf
    assert fetch("https://x.test/a.bin", client=client)["suffix"] == ".pdf"
    assert fetch("https://x.test/p", client=client)["kind"] == "image"


def call(cfg, model, tool, args):
    async def run():
        async with Client(build_server(cfg, model)) as c:
            return await c.call_tool(tool, args)
    r = anyio.run(run)
    assert not r.is_error, r.content[0].text
    return r.structured_content or {}


def test_summarize_file_reads_a_pdf_and_a_picture(cfg, model, fake, root):
    (root / "report.pdf").write_bytes(make_pdf(["Budget is 1200 pounds"]))
    out = call(cfg, model, "summarize_file", {"path": str(root / "report.pdf")})
    assert "Budget is 1200 pounds" in str(out) and out["pages"] == 1
    (root / "shot.png").write_bytes(PNG)
    out = call(cfg, model, "summarize_file", {"path": str(root / "shot.png"), "question": "any error?"})
    assert out["answer"] == "SHORT SUMMARY" and out["size"] == "4x3"
    body = fake.bodies[-1]
    assert body["messages"][-1]["images"] and "any error?" in body["messages"][-1]["content"]
    out = call(cfg, model, "describe_image", {"path": str(root / "shot.png"), "question": "any error?",
                                             "max_words": 200})
    assert out.get("cached") is True


def test_images_are_sent_the_openai_way(cfg):
    from conftest import FakeOllama

    from inferni_token_saver.model import LocalModel
    fake = FakeOllama(lmstudio=True)
    m = LocalModel(cfg, client=httpx.Client(transport=httpx.MockTransport(fake.handler)))
    m.chat("sys", "look", images=[PNG])
    content = fake.bodies[-1]["messages"][-1]["content"]
    assert content[0] == {"type": "text", "text": "look"}
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_png_is_valid():
    assert zlib.decompress(PNG[PNG.index(b"IDAT") + 4:PNG.index(b"IEND") - 8])[:1] == b"\x00"


def test_read_guard_points_documents_to_the_local_model(tmp_path):
    from inferni_token_saver.guard import read_guard
    pdf = tmp_path / "big.pdf"
    pdf.write_bytes(make_pdf(["x"]))
    pic = tmp_path / "shot.png"
    pic.write_bytes(_png(1200, 900, bytes(3), 0)[:64])     # header is enough for the size
    icon = tmp_path / "icon.png"
    icon.write_bytes(PNG)
    hook = {"tool_name": "Read", "session_id": "s", "tool_input": {"file_path": str(pdf)}}
    out = read_guard(hook, tmp_path / "g", 200, 8000, doc_guard=True)
    assert "summarize_file" in out["hookSpecificOutput"]["permissionDecisionReason"]
    assert read_guard(hook, tmp_path / "g", 200, 8000, doc_guard=True) is None      # repeat goes through
    hook["tool_input"] = {"file_path": str(pic)}
    assert "describe_image" in str(read_guard(hook, tmp_path / "g", 200, 8000, doc_guard=True))
    hook["tool_input"] = {"file_path": str(icon)}
    assert read_guard(hook, tmp_path / "g", 200, 8000, doc_guard=True) is None
    hook["tool_input"] = {"file_path": str(pdf)}
    assert read_guard(hook, tmp_path / "h", 200, 8000) is None                       # off by default here


def test_repo_map_ranks_what_others_use(cfg, model, root):
    (root / "core.py").write_text("def parse_order(x):\n    return x\n\n\nclass Store:\n    pass\n")
    (root / "a.py").write_text("from core import parse_order, Store\n\ndef handler():\n    return parse_order(1)\n")
    (root / "b.js").write_text("export function renderCart(items) {\n  return parseOrder(items)\n}\n")
    out = call(cfg, model, "repo_map", {"folder": str(root), "question": "how is an order parsed"})
    assert out["map"].startswith("core.py:") and "1  def parse_order(x)" in out["map"]
    assert "renderCart" in out["map"] and out["files_scanned"] == 3


def test_delegate_and_write_code_with_lessons(cfg, model, fake, root):
    cfg.embed_model = ""        # word matching, no embedding calls
    (root / "conf.py").write_text("TIMEOUT = 5\nRETRIES = 3\n")
    out = call(cfg, model, "delegate", {"task": "list the settings", "paths": [str(root / "conf.py")]})
    assert out["result"] == "SHORT SUMMARY" and "TIMEOUT = 5" in fake.prompts[-1]
    (root / "CLAUDE.md").write_text("Use pathlib, never os.path.")
    out = call(cfg, model, "record_lesson", {"mistake": "used os.path.join for paths", "fix": "use pathlib Path",
                                             "project_folder": str(root), "language": "python"})
    assert out["lessons"] == 1
    out = call(cfg, model, "write_code", {"task": "function that joins two paths", "project_folder": str(root),
                                          "language": "python", "paths": [str(root / "conf.py")]})
    assert out["code"] == "SHORT SUMMARY" and out["lessons_used"] == 1
    prompt = fake.prompts[-1]
    assert "never os.path" in prompt and "Don't: used os.path.join" in prompt and "RETRIES = 3" in prompt


def test_screenshots_become_text():
    import base64

    from inferni_token_saver.squash import describe_screenshots
    pic = base64.b64encode(_png(1280, 800, bytes(3), 0)[:64]).decode()
    hook = {"tool_name": "mcp__Claude_Browser__computer", "tool_input": {"action": "screenshot"},
            "tool_response": [{"type": "text", "text": "tab 1"}, {"type": "image", "data": pic,
                                                                    "mimeType": "image/png"}]}
    out, saved = describe_screenshots(hook, lambda raw: "Login page. Button 'Sign in' at 640,500")
    blocks = out["hookSpecificOutput"]["updatedToolOutput"]
    assert blocks[0]["text"] == "tab 1" and "Sign in" in blocks[1]["text"] and "1280x800" in blocks[1]["text"]
    assert saved > 1000
    assert describe_screenshots(hook, lambda raw: None) == (None, 0)          # model down: keep the picture
    hook["tool_input"] = {"action": "left_click"}
    assert describe_screenshots(hook, lambda raw: "x") == (None, 0)


def test_scans_stop_at_the_time_limit():
    from inferni_token_saver.extract import read_pdf
    ticks = iter([0, 400, 400, 400])
    text, notes = read_pdf(make_pdf([None, None, None]), vision=lambda s, p, pics: "READ", max_scans=10,
                           max_seconds=300, clock=lambda: next(ticks))
    assert notes["pages_read_by_vision_model"] == 1 and notes["scan_time_limit"] is True
    assert "time limit" in notes["scanned_pages_skipped"] and text.count("READ") == 1


def test_fetch_turns_down_old_word_files_and_reads_big_files(monkeypatch):
    from inferni_token_saver.web import WebError
    monkeypatch.setattr("inferni_token_saver.web._check_host", lambda url, allow: None)
    big = b"%PDF-" + bytes(3 * 1024 * 1024)

    def handler(request):
        if request.url.path.endswith(".doc"):
            return httpx.Response(200, headers={"content-type": "application/msword"}, content=b"x")
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=big)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(WebError, match=r"\.docx"):
        fetch("https://x.test/a.doc", client=client)
    assert fetch("https://x.test/big.pdf", client=client)["body"] == big


def test_saved_page_follows_clean_web(monkeypatch):
    seen = []
    monkeypatch.setattr("inferni_token_saver.web.main_text",
                        lambda html, url=None, clean=True: seen.append(clean) or ("", "page text"))
    read_document(b"<html><body>x</body></html>", ".html")
    read_document(b"<html><body>x</body></html>", ".html", clean=False)
    assert seen == [True, False]


def test_read_guard_covers_ebooks_and_opendocument(tmp_path):
    from inferni_token_saver.guard import read_guard
    for name in ("book.epub", "notes.odt"):
        f = tmp_path / name
        f.write_bytes(make_zip({"content.xml": "<text:p>x</text:p>"}))
        hook = {"tool_name": "Read", "session_id": "s", "tool_input": {"file_path": str(f)}}
        assert "summarize_file" in str(read_guard(hook, tmp_path / "g", 200, 8000, doc_guard=True))


def test_repo_map_picks_code_before_the_file_cap(tmp_path, monkeypatch):
    from inferni_token_saver import repomap
    monkeypatch.setattr(repomap, "MAX_FILES", 2)
    files = []
    for i in range(5):
        f = tmp_path / f"pic{i}.png"
        f.write_bytes(PNG)
        files.append(f)
    code = tmp_path / "zz_main.py"
    code.write_text("def important_thing():\n    return 1\n", encoding="utf-8")
    out = repomap.repo_map(files + [code], tmp_path)
    assert out["files_scanned"] == 1 and "important_thing" in out["map"]
