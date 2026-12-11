"""Fetch a web page (or a PDF, Office file or picture at a web address) so the local model can read it instead
of Claude.

Pages are cut down to their main text with trafilatura when it is installed (menus, adverts, cookie notices and
footers go), else with the built-in HTML stripper. Pages that show nothing without JavaScript can be opened in a
hidden Edge or Chrome through playwright, when it is installed.
"""
from __future__ import annotations

import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urlsplit

import httpx

MAX_BYTES = 5 * 1024 * 1024
MAX_DOC_BYTES = 40 * 1024 * 1024    # PDFs and Office files can be big
MAX_REDIRECTS = 5
_SKIP_TAGS = {"script", "style", "noscript", "svg", "template", "iframe", "head", "nav", "footer", "form"}
_BLOCK_TAGS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "pre",
               "blockquote", "table", "ul", "ol", "dd", "dt"}
UA = "Mozilla/5.0 (compatible; InferniTokenSaver/0.1; +https://github.com/DiveDevil-oss/inferni-token-saver)"


class WebError(ValueError):
    pass


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._in_title = True
        if tag in _SKIP_TAGS:
            self.skip += 1
        elif tag in _BLOCK_TAGS:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag in _SKIP_TAGS and self.skip:
            self.skip -= 1
        elif tag in _BLOCK_TAGS:
            self.out.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.out.append(data)


def html_to_text(html: str) -> tuple[str, str]:
    p = _Text()
    p.feed(html)
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(p.out))
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return p.title.strip(), "\n".join(line.strip() for line in text.splitlines()).strip()


def _check_host(url: str, allow_private: bool) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise WebError("Only http:// and https:// web addresses can be fetched")
    if allow_private:
        return
    try:
        infos = socket.getaddrinfo(parts.hostname, None)
    except socket.gaierror as e:
        raise WebError(f"Can't find {parts.hostname}: {e}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise WebError(f"{parts.hostname} is on your own network. Fetching those is off; set "
                           "allow_private_urls = true in the config to allow it.")


DOC_TYPES = {"application/pdf": ".pdf", "application/msword": ".doc",
             "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
             "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
             "application/vnd.ms-excel": ".xls", "application/epub+zip": ".epub",
             "application/vnd.oasis.opendocument.text": ".odt",
             "application/vnd.oasis.opendocument.spreadsheet": ".ods",
             "application/vnd.oasis.opendocument.presentation": ".odp"}
IMAGE_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}
UNREADABLE = {".doc": ".docx"}     # recognised, but nothing here can read them
JS_SETTLE_MS = 5000     # after "load", wait at most this long for a JavaScript page to go quiet
JS_MIN_CHARS = 200    # less readable text than this from a page with scripts: try it in a real browser


def _suffix_for(kind: str, url: str) -> str | None:
    """The file type behind a content type (or, for vague ones, the address's ending)."""
    base = kind.split(";")[0].strip()
    if base in DOC_TYPES:
        return DOC_TYPES[base]
    if base in IMAGE_TYPES:
        return IMAGE_TYPES[base]
    if base in ("", "application/octet-stream", "binary/octet-stream", "application/download"):
        end = urlsplit(url).path.lower().rsplit(".", 1)
        if len(end) == 2 and f".{end[1]}" in set(DOC_TYPES.values()) | set(IMAGE_TYPES.values()) | {".jpeg"}:
            return f".{end[1]}"
    return None


def fetch(url: str, allow_private: bool = False, client: httpx.Client | None = None) -> dict[str, object]:
    """Download a web address. Returns url (after redirects), kind ("text", "document" or "image"), suffix
    (documents and pictures), content_type, body (bytes) and encoding."""
    client = client or httpx.Client(timeout=30.0, follow_redirects=False, trust_env=True)
    for _ in range(MAX_REDIRECTS + 1):
        _check_host(url, allow_private)
        try:
            with client.stream("GET", url, headers={"User-Agent": UA, "Accept": "text/html,text/plain,*/*;q=0.5"}) as r:
                if r.is_redirect and "location" in r.headers:
                    url = str(r.url.join(r.headers["location"]))
                    continue
                if r.status_code >= 400:
                    raise WebError(f"The site answered {r.status_code} for {url}")
                kind = r.headers.get("content-type", "").lower()
                suffix = _suffix_for(kind, url)
                textual = not kind or any(k in kind for k in ("text/", "html", "xml", "json"))
                if suffix is None and not textual:
                    raise WebError(f"That address isn't a web page, document or picture ({kind.split(';')[0]})")
                if suffix in UNREADABLE:
                    raise WebError(f"Old {suffix} files can't be read; save it as {UNREADABLE[suffix]} first")
                limit = MAX_BYTES if suffix is None else MAX_DOC_BYTES
                buf = bytearray()           # bytearray: += on bytes copies the whole download every chunk
                for chunk in r.iter_bytes():
                    buf += chunk
                    if len(buf) > limit:
                        if suffix is not None:
                            raise WebError(f"That file is over {limit // (1024 * 1024)} MB")
                        break
                body = bytes(buf)
                encoding = r.encoding or "utf-8"
        except httpx.HTTPError as e:
            raise WebError(f"Couldn't fetch {url}: {e}") from e
        if suffix is None and body[:5] == b"%PDF-":
            suffix = ".pdf"             # a PDF served as text/plain or similar
        if suffix is None:
            return {"url": url, "kind": "text", "content_type": kind, "body": body, "encoding": encoding}
        return {"url": url, "kind": "image" if suffix in set(IMAGE_TYPES.values()) else "document",
                "suffix": suffix, "content_type": kind, "body": body, "encoding": encoding}
    raise WebError("Too many redirects")


def main_text(html: str, url: str | None = None, clean: bool = True) -> tuple[str, str]:
    """(title, text) of a page: trafilatura's main text when it is installed and finds some, else all of it."""
    title, text = html_to_text(html)
    if clean:
        try:
            import trafilatura
        except ImportError:
            return title, text
        try:
            main = trafilatura.extract(html, url=url, include_comments=False, include_tables=True,
                                       include_links=False, include_images=False, deduplicate=True)
        except Exception:  # noqa: BLE001 - trafilatura is a nicety; the plain stripper always works
            main = None
        # keep trafilatura's cut only when it found a real body (a tiny cut of a big page means it missed)
        if main and len(main.strip()) >= min(200, len(text) // 2):
            return title, main.strip()
    return title, text


def render_html(url: str, allow_private: bool = False, timeout_s: float = 30.0) -> str:
    """The page as a browser shows it after its scripts run: hidden Edge, Chrome or playwright's own Chromium.
    Requests to your own network are blocked unless allow_private_urls is on."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise WebError("This page needs JavaScript. pip install playwright to let a hidden browser open it.") from e
    import concurrent.futures

    def run() -> str:
        with sync_playwright() as pw:
            browser = None
            for channel in ("msedge", "chrome", None):
                try:
                    browser = pw.chromium.launch(channel=channel, headless=True) if channel \
                        else pw.chromium.launch(headless=True)
                    break
                except Exception:  # noqa: BLE001 - try the next browser
                    continue
            if browser is None:
                raise WebError("No browser for JavaScript pages: install Edge or Chrome, or run "
                               "playwright install chromium")
            try:
                page = browser.new_page(user_agent=UA)

                def gate(route):
                    try:
                        _check_host(route.request.url, allow_private)
                    except WebError:
                        return route.abort()
                    return route.continue_()
                if not allow_private:
                    page.route("**/*", gate)
                # "networkidle" never comes on pages with live connections (chat, analytics, ads): wait for
                # "load", then give the scripts a few seconds to fill the page in
                page.goto(url, wait_until="load", timeout=timeout_s * 1000)
                try:
                    page.wait_for_load_state("networkidle", timeout=JS_SETTLE_MS)
                except Exception:  # noqa: BLE001 - still busy: take what's there
                    pass
                return page.content()
            finally:
                browser.close()
    # playwright's sync API refuses to run inside an asyncio loop (the MCP server has one): use a thread
    # (no "with": leaving it would wait for a stuck browser, so the time limit would do nothing)
    pool = concurrent.futures.ThreadPoolExecutor(1)
    try:
        return pool.submit(run).result(timeout=timeout_s + 30)
    except WebError:
        raise
    except concurrent.futures.TimeoutError as e:
        raise WebError(f"The hidden browser took too long to open {url}") from e
    except Exception as e:  # noqa: BLE001
        raise WebError(f"The hidden browser couldn't open {url}: {e}") from e
    finally:
        pool.shutdown(wait=False)


def fetch_text(url: str, allow_private: bool = False, client: httpx.Client | None = None, clean: bool = True,
               render_js: bool = False) -> dict[str, str]:
    """A web page as text: url, title, text (and rendered=True when a hidden browser had to run its scripts)."""
    got = fetch(url, allow_private, client)
    if got["kind"] != "text":
        raise WebError(f"That address is a {got['kind']} ({got['suffix']}), not a web page")
    return page_text(got, allow_private, clean, render_js)


def page_text(got: dict[str, object], allow_private: bool = False, clean: bool = True,
              render_js: bool = False) -> dict[str, object]:
    """fetch()'s text result as url, title, text."""
    raw = got["body"].decode(got["encoding"], errors="replace")
    kind = got["content_type"]
    html = "html" in kind or raw.lstrip()[:15].lower().startswith(("<!doctype", "<html"))
    if html:
        title, text = main_text(raw, got["url"], clean)
    else:
        title, text = "", raw
    out = {"url": got["url"], "title": title, "text": text}
    if html and render_js and len(text.strip()) < JS_MIN_CHARS and "<script" in raw.lower():
        try:
            rendered = render_html(got["url"], allow_private)
            r_title, r_text = main_text(rendered, got["url"], clean)
            if len(r_text.strip()) > len(text.strip()):
                out = {"url": got["url"], "title": r_title or title, "text": r_text, "rendered": True}
        except WebError:
            if not text.strip():
                raise
    if not out["text"].strip():
        raise WebError("The page has no readable text (it may need JavaScript to show anything)")
    return out
