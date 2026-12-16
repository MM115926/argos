"""Web search and page reading for the agent."""
import ipaddress
import socket
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin, urlsplit
from xml.etree import ElementTree

import requests

AGENT = {"User-Agent": "Mozilla/5.0 (compatible; Argos)"}
MAX_BYTES = 3_000_000
SKIP = {"script", "style", "noscript", "svg", "template"}
BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "pre", "section", "article", "table"}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        self.hidden += tag in SKIP
        if tag in BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        self.hidden -= tag in SKIP and self.hidden > 0

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


class _Results(HTMLParser):
    """Titles, links and snippets of a DuckDuckGo HTML result page."""

    def __init__(self):
        super().__init__()
        self.found, self.field = [], None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "a" and "result__a" in classes:
            link = attrs.get("href", "")
            target = parse_qs(urlsplit(link).query).get("uddg")
            self.found.append({"title": "", "url": target[0] if target else link, "snippet": ""})
            self.field = "title"
        elif "result__snippet" in classes and self.found:
            self.field = "snippet"

    def handle_endtag(self, tag):
        if tag in ("a", "div", "td"):
            self.field = None

    def handle_data(self, data):
        if self.field:
            self.found[-1][self.field] += data


def public_url(url):
    """The model must not reach this PC or the home network through a page address."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Only http and https addresses")
    for info in socket.getaddrinfo(parts.hostname, parts.port or 443):
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise ValueError("That address is on this PC or the local network")


def _get(url, params=None):
    for _ in range(6):
        public_url(url)
        response = requests.get(url, params=params, headers=AGENT, timeout=20, stream=True, allow_redirects=False)
        if response.is_redirect:
            url, params = urljoin(url, response.headers["Location"]), None
            response.close()
            continue
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_content(65536):
            data += chunk
            if len(data) > MAX_BYTES:
                break
        return response, bytes(data)
    raise ValueError("Too many redirects")


def _bing(query):
    _, data = _get("https://www.bing.com/search", {"format": "rss", "q": query})
    return [{field: item.findtext(tag) or "" for field, tag in
             (("title", "title"), ("url", "link"), ("snippet", "description"))}
            for item in ElementTree.fromstring(data).iter("item")]


def _duckduckgo(query):
    _, data = _get("https://html.duckduckgo.com/html/", {"q": query})
    parser = _Results()
    parser.feed(data.decode("utf-8", "replace"))
    return parser.found


def search(query):
    """Bing's RSS answers programs; DuckDuckGo, often with a bot challenge, is the spare."""
    for engine in (_bing, _duckduckgo):
        try:
            found = engine(query)
        except (requests.RequestException, ElementTree.ParseError, ValueError, OSError):
            continue
        if found:
            return "\n\n".join(f"{r['title'].strip()}\n{r['url']}\n{r['snippet'].strip()}" for r in found[:8])
    raise ValueError("The search returned nothing; the search services may be refusing automated requests")


def fetch(url):
    """(text of the page, raw bytes, content type)."""
    response, data = _get(url)
    kind = response.headers.get("Content-Type", "").split(";")[0].strip()
    text = data.decode(response.encoding or "utf-8", "replace")
    if "html" in kind:
        parser = _Text()
        parser.feed(text)
        lines = (" ".join(line.split()) for line in "".join(parser.parts).split("\n"))
        text = "\n".join(line for line in lines if line)
    return text, data, kind
