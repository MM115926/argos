"""Web search and page reading for the agent."""
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urljoin, urlsplit
from xml.etree import ElementTree

import requests

AGENT = {"User-Agent": "Mozilla/5.0 (compatible; Argos)"}
# Yahoo turns away a client that does not look like a browser
BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/140.0 Safari/537.36",
           "Accept": "text/html,application/xhtml+xml,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.9,es;q=0.8"}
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


class _Yahoo(HTMLParser):
    """The same of a Yahoo result page. Only the results marked "algo" are taken: the rest are adverts and boxes."""

    def __init__(self):
        super().__init__()
        self.found, self.field, self.titled = [], None, False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "div" and "algo" in classes:
            self.found.append({"title": "", "url": "", "snippet": ""})
        elif tag == "div" and "compTitle" in classes:
            self.titled = True
        elif not self.found:
            return
        elif tag == "a" and self.titled and not self.found[-1]["url"]:
            link = attrs.get("href", "")
            target = re.search(r"/RU=([^/]+)/", link)  # the address travels inside a tracking one
            self.found[-1]["url"] = unquote(target.group(1)) if target else link
        elif tag == "h3" and self.titled and not self.found[-1]["title"]:
            self.field = "title"
        elif tag == "div" and "compText" in classes and not self.found[-1]["snippet"]:
            self.field = "snippet"

    def handle_endtag(self, tag):
        if tag == "h3":
            self.field, self.titled = None, False
        elif tag == "div" and self.field == "snippet":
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


def _get(url, params=None, headers=AGENT):
    with requests.Session() as session:  # some sites set a cookie and redirect to check it comes back
        for _ in range(6):
            public_url(url)
            response = session.get(url, params=params, headers=headers, timeout=20, stream=True,
                                   allow_redirects=False)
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


def _yahoo(query):
    _, data = _get("https://search.yahoo.com/search", {"p": query}, BROWSER)
    parser = _Yahoo()
    parser.feed(data.decode("utf-8", "replace"))
    return [r for r in parser.found if r["url"] and r["title"]]


def _bing(query):
    """Its RSS often answers about one word of the query only (the dictionary for "price of …")."""
    _, data = _get("https://www.bing.com/search", {"format": "rss", "q": query})
    found = [{field: item.findtext(tag) or "" for field, tag in
              (("title", "title"), ("url", "link"), ("snippet", "description"))}
             for item in ElementTree.fromstring(data).iter("item")]
    words = set(re.findall(r"\w{3,}", query.lower()))
    enough = max(min(2, len(words)), (len(words) + 1) // 2)
    return [r for r in found if sum(word in " ".join(r.values()).lower() for word in words) >= enough]


def _duckduckgo(query):
    _, data = _get("https://html.duckduckgo.com/html/", {"q": query})
    parser = _Results()
    parser.feed(data.decode("utf-8", "replace"))
    return parser.found


def search(query, first=None):
    """first (the hidden browser) if there is one; Yahoo, DuckDuckGo asked directly and Bing are the spares."""
    for engine in (*([first] if first else []), _yahoo, _duckduckgo, _bing):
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
