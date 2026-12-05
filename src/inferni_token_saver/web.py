"""Fetch a web page as plain text, so the local model can read it instead of Claude."""
from __future__ import annotations

import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urlsplit

import httpx

MAX_BYTES = 5 * 1024 * 1024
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


def fetch_text(url: str, allow_private: bool = False, client: httpx.Client | None = None) -> dict[str, str]:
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
                if kind and not any(k in kind for k in ("text/", "html", "xml", "json")):
                    raise WebError(f"That address isn't a web page or text ({kind.split(';')[0]})")
                body = b""
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        break
                raw = body.decode(r.encoding or "utf-8", errors="replace")
        except httpx.HTTPError as e:
            raise WebError(f"Couldn't fetch {url}: {e}") from e
        if "html" in kind or raw.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
            title, text = html_to_text(raw)
        else:
            title, text = "", raw
        if not text.strip():
            raise WebError("The page has no readable text (it may need JavaScript to show anything)")
        return {"url": url, "title": title, "text": text}
    raise WebError("Too many redirects")
