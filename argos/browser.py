"""A browser of Argos' own: Edge, Brave or Chrome with a profile apart from the user's, driven from inside.

It speaks the browser's own protocol through a WebSocket. The page is read as text with its links, buttons and
fields numbered, and a number is enough to press one: no pictures and no guessing where things are."""
import base64
import json
import logging
import os
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import desktop

log = logging.getLogger("argos")
KEYS = {"enter": ("Enter", 13, "\r"), "tab": ("Tab", 9, ""), "escape": ("Escape", 27, ""), "esc": ("Escape", 27, ""),
        "backspace": ("Backspace", 8, ""), "delete": ("Delete", 46, ""), "space": (" ", 32, " "), "up": ("ArrowUp", 38, ""),
        "down": ("ArrowDown", 40, ""), "left": ("ArrowLeft", 37, ""), "right": ("ArrowRight", 39, ""), "home": ("Home", 36, ""),
        "end": ("End", 35, ""), "pageup": ("PageUp", 33, ""), "pagedown": ("PageDown", 34, "")}
ACTIONS = ("open", "read", "click", "type", "select", "key", "scroll", "back", "wait", "tabs", "tab", "screenshot", "close")


class BrowserError(Exception):
    pass


# Runs apart from the page's own code, which can neither see nor change it. Numbers belong to an element while
# it lives and are never given twice, so one from an earlier page cannot press something else.
READER = r"""
globalThis.argos ??= (() => {
  const ids = new WeakMap(), all = new Map();
  const PRESS = 'a[href],button,input,select,textarea,summary,[contenteditable=""],[contenteditable=true],[role=button],[role=link],'
    + '[role=checkbox],[role=radio],[role=switch],[role=tab],[role=menuitem],[role=option],[role=combobox],[role=textbox],[role=searchbox]';
  const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "HEAD", "META", "LINK", "SVG", "CANVAS", "OBJECT", "EMBED"]);
  const tidy = (s, most = 160) => { s = (s || "").replace(/\s+/g, " ").trim(); return s.length > most ? s.slice(0, most) + "…" : s; };
  const secret = (el) => el.tagName === "INPUT" && (el.type === "password" || /\bcc-(number|csc|exp)|one-time-code|password/.test(el.autocomplete || ""));
  const editable = (el) => el.isContentEditable || el.tagName === "TEXTAREA" || el.tagName === "INPUT"
    && !/^(button|submit|reset|image|checkbox|radio|file|range|color|hidden)$/.test(el.type);
  // Without the field itself, when it is inside: a list would bring all its options
  const caption = (label) => [...label.childNodes].filter((c) => c.nodeType === 3 || c.innerText && !c.querySelector("input,select,textarea") && !c.matches("input,select,textarea"))
    .map((c) => c.innerText ?? c.data).join(" ");
  function name(el) {
    const by = (el.getAttribute("aria-labelledby") || "").split(/\s+/).map((i) => i && el.getRootNode().getElementById?.(i)?.textContent).filter(Boolean).join(" ");
    const button = el.tagName === "INPUT" && /^(button|submit|reset|image)$/.test(el.type);
    const field = !button && /^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName);
    return tidy(el.getAttribute("aria-label") || by || (field && [...(el.labels || [])].map(caption).join(" ")) || (button && (el.value || el.alt || el.type))
      || (!field && !el.isContentEditable && el.innerText) || el.placeholder || el.getAttribute("data-placeholder") || el.title
      || el.querySelector?.("img[alt],svg title")?.alt || el.querySelector?.("svg title")?.textContent || el.name || "");
  }
  function kind(el) {
    const role = el.getAttribute("role"), tag = el.tagName;
    if (tag === "INPUT") return /^(button|submit|reset|image)$/.test(el.type) ? "button" : /^(checkbox|radio|file|range)$/.test(el.type) ? el.type : secret(el) ? "private field" : "field";
    if (tag === "TEXTAREA" || el.isContentEditable) return "field";
    if (tag === "SELECT") return "list";
    return role || (tag === "A" ? "link" : "button");
  }
  function state(el) {
    let out = "";
    if (secret(el)) out += el.value ? " (filled in)" : " (empty)";
    else if (editable(el) || el.tagName === "SELECT") {
      const value = el.tagName === "SELECT" ? el.selectedOptions[0]?.text : el.isContentEditable ? el.innerText : el.value;
      if (value) out += ` = "${tidy(value, 300)}"`;
    }
    if (el.checked || el.getAttribute("aria-checked") === "true") out += " (on)";
    if (el.getAttribute("aria-selected") === "true") out += " (selected)";
    if (el.getAttribute("aria-expanded")) out += el.getAttribute("aria-expanded") === "true" ? " (open)" : " (closed)";
    if (el.disabled || el.getAttribute("aria-disabled") === "true") out += " (disabled)";
    if (el.tagName === "SELECT") out += ` options: ${[...el.options].slice(0, 40).map((o) => tidy(o.text, 40)).join(" | ")}${el.options.length > 40 ? " …" : ""}`;
    return out;
  }
  function read(next) {
    const lines = [];
    let line = "", size = 0;
    const flush = () => { const t = line.replace(/\s+/g, " ").trim(); if (t && size < 400000) { lines.push(t); size += t.length; } line = ""; };
    const mark = (el) => {
      if (!ids.has(el)) { ids.set(el, next); all.set(next, new WeakRef(el)); next++; }
      line += ` [${ids.get(el)}] ${kind(el)} "${name(el)}"${state(el)} `;
    };
    const walk = (node, pointer) => {
      if (node.nodeType === 3) { line += node.data; return; }
      if (node.nodeType !== 1 && node.nodeType !== 11) return;
      let block = false, hand = pointer;
      if (node.nodeType === 1) {
        if (SKIP.has(node.tagName.toUpperCase())) return;
        const style = getComputedStyle(node), press = node.matches(PRESS);
        if (style.display === "none" || node.type === "hidden") return;
        // A box ticked through its drawn label is itself invisible
        const box = press && node.tagName === "INPUT" && /^(checkbox|radio|file)$/.test(node.type);
        if (style.display !== "contents" && !box && !node.checkVisibility({ opacityProperty: true })) return;
        if (style.visibility !== "visible" && !box) { for (const child of node.children) walk(child, hand); return; }
        if (node.tagName === "BR") { flush(); return; }
        block = !/^(inline|contents)/.test(style.display);
        if (block) flush();
        hand = style.cursor === "pointer";
        if (press || hand && !pointer && !node.querySelector(PRESS)) {
          mark(node);
          if (node.isContentEditable || !node.querySelector(PRESS)) { if (block) flush(); return; }
          block = true;  // its name is already told; what follows are the buttons inside
          for (const inner of node.querySelectorAll(PRESS)) if (inner.checkVisibility()) mark(inner);
          flush();
          return;
        }
        if (/^H[1-6]$/.test(node.tagName)) line += "#".repeat(+node.tagName[1]) + " ";
        if (node.tagName === "LI") line += "- ";
        if (node.tagName === "IMG") { if (tidy(node.alt)) line += ` (image: ${tidy(node.alt)}) `; return; }
        if (node.tagName === "IFRAME" || node.tagName === "FRAME") {
          let inside = null;
          try { inside = node.contentDocument; } catch { }
          if (inside?.body) walk(inside.body, false);
          else if (node.src && node.getBoundingClientRect().width > 30) line += ` (a frame of ${tidy(node.src.split("/")[2])}, which cannot be read) `;
          flush();
          return;
        }
        if (node.shadowRoot) { walk(node.shadowRoot, hand); if (block) flush(); return; }
        if (node.tagName === "SLOT" && node.assignedNodes().length) { for (const child of node.assignedNodes()) walk(child, hand); return; }
        if (/^(TD|TH)$/.test(node.tagName)) { for (const child of node.childNodes) walk(child, hand); line += " | "; return; }
        if (node.tagName === "TR") { flush(); cells(node, hand); flush(); return; }
      }
      for (const child of node.childNodes) walk(child, hand);
      if (block) flush();
    };
    const cells = (row, hand) => {
      const whole = [];
      for (const cell of row.children) {
        const before = lines.length;
        line = "";
        for (const child of cell.childNodes) walk(child, hand);
        flush();
        whole.push(lines.splice(before).join(" "));
      }
      line = whole.join(" | ");
    };
    if (document.body) walk(document.body, false);
    flush();
    return { lines, next, title: document.title, url: location.href, left: Math.max(0, Math.round(document.documentElement.scrollHeight - innerHeight - scrollY)) };
  }
  const get = (n) => { const el = all.get(n)?.deref(); return el?.isConnected ? el : null; };
  const active = () => {
    let el = document.activeElement;
    while (el && (el.shadowRoot?.activeElement || el.tagName === "IFRAME")) {
      let inside = el.shadowRoot?.activeElement;
      try { inside ??= el.contentDocument?.activeElement; } catch { }
      if (!inside) break;
      el = inside;
    }
    return el && el.tagName !== "BODY" ? el : null;
  };
  // What an element is, and the button that Enter would press from it
  function about(n) {
    const el = n === null ? active() : get(n);
    if (!el) return null;
    const form = el.form ?? el.closest?.("form");
    const submit = form && [...form.elements].find((e) => (e.type === "submit" || e.type === "image") && !e.disabled);
    return { name: name(el), kind: kind(el), editable: editable(el), secret: secret(el), file: el.type === "file", submit: submit ? name(submit) : "",
             multiline: el.tagName === "TEXTAREA" || el.isContentEditable, disabled: !!el.disabled };
  }
  function place(n) {
    const el = get(n);
    if (!el) return null;
    el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    let target = el, box = [...el.getClientRects()].find((r) => r.width > 1 && r.height > 1);
    if ((!box || getComputedStyle(el).opacity === "0") && el.labels?.length) { target = el.labels[0]; box = target.getClientRects()[0]; }
    if (!box) return { covered: "nothing: it has no size" };
    let x = box.left + box.width / 2, y = box.top + box.height / 2;
    let hit = el.getRootNode().elementFromPoint?.(x, y);
    while (hit?.shadowRoot && hit !== target && !target.contains(hit)) { const deeper = hit.shadowRoot.elementFromPoint(x, y); if (!deeper || deeper === hit) break; hit = deeper; }
    const related = !hit || target.contains(hit) || hit.contains(target) || hit.closest?.("label")?.control === el || target.shadowRoot?.contains(hit);
    for (let view = el.ownerDocument.defaultView; view !== view.top && view.frameElement; view = view.parent) {
      const frame = view.frameElement, r = frame.getBoundingClientRect();
      x += r.left + frame.clientLeft; y += r.top + frame.clientTop;
    }
    return related ? { x, y } : { covered: tidy(hit.innerText || hit.id || hit.tagName, 100) };
  }
  function focus(n) {
    const el = get(n);
    if (!el) return false;
    el.scrollIntoView({ block: "center", behavior: "instant" });
    el.focus();
    if (el.isContentEditable) { const range = el.ownerDocument.createRange(); range.selectNodeContents(el); const s = el.ownerDocument.getSelection(); s.removeAllRanges(); s.addRange(range); }
    else el.select?.();
    return active() === el || el.contains(active());
  }
  function select(n, text) {
    const el = get(n), want = text.trim().toLowerCase();
    if (el?.tagName !== "SELECT") return "it is not a list: click it and then the option";
    const option = [...el.options].find((o) => o.text.trim().toLowerCase() === want || o.value.toLowerCase() === want)
      ?? [...el.options].find((o) => o.text.toLowerCase().includes(want));
    if (!option) return "there is no such option";
    el.value = option.value;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    return "";
  }
  const pulse = () => `${document.readyState} ${location.href} ${document.body?.innerText.length} ${document.body?.getElementsByTagName("*").length}`;
  return { read, about, place, focus, select, pulse, has: (t) => (document.body?.innerText || "").toLowerCase().includes(t.toLowerCase()) };
})();
"""


class Socket:
    """A WebSocket client: enough of one to talk to a browser on this PC."""

    def __init__(self, port, path):
        self.socket = socket.create_connection(("127.0.0.1", port), 5)  # by name, Windows tries another way first for 2 s
        key = base64.b64encode(os.urandom(16)).decode()
        self.socket.sendall((f"GET {path} HTTP/1.1\r\nHost: localhost:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                             f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        self.stream = self.socket.makefile("rb")
        if b" 101 " not in self.stream.readline():
            self.socket.close()
            raise OSError("The browser refused the connection")
        while self.stream.readline().strip():
            pass
        self.socket.settimeout(None)
        self.lock = threading.Lock()

    def send(self, data, kind=1):
        size = len(data)
        head = bytes([0x80 | kind]) + (bytes([0x80 | size]) if size < 126 else
                                       bytes([0xFE]) + struct.pack(">H", size) if size < 65536 else
                                       bytes([0xFF]) + struct.pack(">Q", size))
        mask = os.urandom(4)
        # XOR of the whole message at once: one byte at a time is slow in Python
        long = (mask * (size // 4 + 1))[:size]
        body = (int.from_bytes(data, "big") ^ int.from_bytes(long, "big")).to_bytes(size, "big")
        with self.lock:
            self.socket.sendall(head + mask + body)

    def _exactly(self, size):
        data = self.stream.read(size)
        if len(data) < size:
            raise OSError("The browser was closed")
        return data

    def receive(self):
        """The next whole message."""
        whole = b""
        while True:
            first, second = self._exactly(2)
            size = second & 0x7F
            if size == 126:
                size = struct.unpack(">H", self._exactly(2))[0]
            elif size == 127:
                size = struct.unpack(">Q", self._exactly(8))[0]
            data, kind = self._exactly(size), first & 0x0F
            if kind == 8:
                raise OSError("The browser was closed")
            if kind == 9:
                self.send(data, 10)
            elif kind < 3:
                whole += data
                if first & 0x80:
                    return whole

    def close(self):
        try:
            self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.socket.close()


class Browser:
    def __init__(self, home, headless=False, hidden=False):
        self.home, self.profile, self.headless = Path(home), None, headless
        self.hidden = hidden  # its window starts off the screen
        self.lock, self.link = threading.RLock(), None  # held by whoever uses the page, for as long as it does
        self.sending = threading.Lock()  # its own: a dialog is answered while the action that opened it holds the other
        self.waiting, self.count, self.port = {}, 0, 0
        self.target = self.session = ""  # the tab in use
        self.sessions, self.worlds = {}, {}  # tab: its session; tab: where the reader runs in its page
        self.next = 1  # the number of the next element
        self.told = []  # dialogs and downloads the model has not heard of
        self.lines, self.url = [], ""  # the page as it was last read
        self.shown = []  # what the model was last told of it

    # -- the connection --------------------------------------------------------------
    def running(self):
        return self.link is not None

    def _connect(self):
        port, path = (self.profile / "DevToolsActivePort").read_text(encoding="utf-8").split("\n")[:2]
        self.link, self.port = Socket(int(port), path.strip()), int(port)

    def start(self):
        if self.link:
            return
        program = desktop.browser()
        if not program:
            raise BrowserError("Edge, Brave or Chrome is needed, and none was found")
        self.profile = self.home / f"pages-{Path(program).stem}"  # profiles do not travel between browsers
        try:
            self._connect()  # left open by an Argos that ended badly
        except (OSError, ValueError):
            self.profile.mkdir(parents=True, exist_ok=True)
            (self.profile / "DevToolsActivePort").unlink(missing_ok=True)
            subprocess.Popen([program, f"--user-data-dir={self.profile}", "--remote-debugging-port=0", "--no-first-run",
                              "--no-default-browser-check", "--disable-sync", "--disable-features=msImplicitSignin",
                              # Behind other windows it must go on working
                              "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
                              *(["--headless=new", "--disable-gpu"] if self.headless else ["--new-window"]),
                              *(["--window-position=-32000,-32000"] if self.hidden else []), "about:blank"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            until = time.monotonic() + 20
            while not self.link:
                time.sleep(0.1)
                try:
                    self._connect()
                except (OSError, ValueError):
                    if time.monotonic() > until:
                        raise BrowserError("The browser did not start") from None
        self.sessions, self.worlds, self.target, self.session, self.lines, self.url = {}, {}, "", "", [], ""
        threading.Thread(target=self._listen, args=(self.link,), daemon=True).start()
        self.call("Browser.setDownloadBehavior", {"behavior": "default", "eventsEnabled": True}, whole=True)
        self._use(self._tabs()[-1]["targetId"] if self._tabs() else self.call("Target.createTarget", {"url": "about:blank"}, whole=True)["targetId"])

    def _listen(self, link):
        try:
            while True:
                message = json.loads(link.receive())
                if "id" in message:
                    waiting = self.waiting.pop(message["id"], None)
                    if waiting:
                        waiting[1] = message
                        waiting[0].set()
                    continue
                about = message.get("params", {})
                if message["method"] == "Page.javascriptDialogOpening":
                    # A page with a dialog open answers nothing. What it asks is refused: only the user may accept
                    leave = about.get("type") in ("alert", "beforeunload")
                    self._post("Page.handleJavaScriptDialog", {"accept": leave}, message.get("sessionId"))
                    if about.get("type") != "beforeunload":
                        self.told.append(f"The page showed the message \"{about.get('message', '')[:500]}\""
                                         + ("" if leave else ", and it was answered with Cancel"))
                elif message["method"] == "Browser.downloadWillBegin":
                    self.told.append(f"A download began: {about.get('suggestedFilename', '')}")
        except (OSError, ValueError):
            pass
        finally:
            link.close()
            if self.link is link:
                self.link = None
            for waiting in list(self.waiting.values()):
                waiting[0].set()
            self.waiting.clear()

    def _post(self, method, params, session, waiting=None):
        with self.sending:
            self.count += 1
            number, link = self.count, self.link
            if not link:
                raise BrowserError("The browser was closed")
            if waiting:
                self.waiting[number] = waiting
            try:
                link.send(json.dumps({"id": number, "method": method, "params": params or {}, **({"sessionId": session} if session else {})}).encode())
            except OSError:
                raise BrowserError("The browser was closed") from None
        return number

    def call(self, method, params=None, whole=False, timeout=20):
        """whole: to the browser, not to the tab in use."""
        waiting = [threading.Event(), None]
        number = self._post(method, params, None if whole else self.session, waiting)
        if not waiting[0].wait(timeout):
            self.waiting.pop(number, None)
            raise BrowserError("The page does not answer")
        if waiting[1] is None:
            raise BrowserError("The browser was closed")
        if "error" in waiting[1]:
            raise BrowserError(waiting[1]["error"].get("message", "The browser refused"))
        return waiting[1].get("result", {})

    # -- tabs ------------------------------------------------------------------------
    def _tabs(self):
        return [t for t in self.call("Target.getTargets", whole=True)["targetInfos"]
                if t["type"] == "page" and not t["url"].startswith(("devtools:", "chrome-extension:", "edge:", "chrome:"))]

    def _use(self, target):
        if target not in self.sessions:
            self.sessions[target] = self.call("Target.attachToTarget", {"targetId": target, "flatten": True}, whole=True)["sessionId"]
            self.session = self.sessions[target]
            self.call("Page.enable")  # for its dialogs
        self.target, self.session = target, self.sessions[target]

    def ready(self):
        """The user may have closed the tab, or the whole browser."""
        self.start()
        tabs = self._tabs()
        if not any(t["targetId"] == self.target for t in tabs):
            self._use(tabs[-1]["targetId"] if tabs else self.call("Target.createTarget", {"url": "about:blank"}, whole=True)["targetId"])

    # -- the page --------------------------------------------------------------------
    def page(self, what, *args):
        """Call a function of the reader."""
        text = f"argos.{what}({', '.join(json.dumps(a) for a in args)})"
        for attempt in range(3):
            world = self.worlds.get(self.target)
            try:
                if world is None:
                    world = self.call("Page.createIsolatedWorld", {"frameId": self.target, "worldName": "argos"})["executionContextId"]
                    self._evaluate(READER + ";0", world)
                    self.worlds[self.target] = world
                return self._evaluate(text, world)
            except BrowserError as error:
                self.worlds.pop(self.target, None)  # the page changed: another world
                if attempt == 2 or not self.link or "does not answer" in str(error):
                    raise
                time.sleep(0.2)

    def _evaluate(self, text, world):
        found = self.call("Runtime.evaluate", {"expression": text, "contextId": world, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in found:
            raise BrowserError(found["exceptionDetails"].get("exception", {}).get("description", "The page could not be read")[:300])
        return found["result"].get("value")

    def settle(self, most=8):
        """Wait until the page stops changing."""
        until, before, same = time.monotonic() + most, None, 0
        while time.monotonic() < until and same < 2:
            time.sleep(0.2)
            try:
                now = self.page("pulse")
            except BrowserError:
                if not self.link:
                    raise
                now = None
            same = same + 1 if now and now == before and now.startswith("complete") else 0
            before = now

    def site(self, tab=None):
        """The host of the page in use, or of a tab by its number; "" when there is none."""
        with self.lock:
            if not self.link:
                return ""
            try:
                return host(next((t["url"] for n, t in enumerate(self._tabs(), 1) if (t["targetId"] == self.target if tab is None else n == tab)), ""))
            except BrowserError:
                return ""

    def about(self, number=None):
        """What an element is; without a number, the one that has the keyboard."""
        with self.lock:
            try:
                return self.page("about", number) if self.link else None
            except BrowserError:
                return None

    def _own(self, url):
        """Argos itself, or the port this browser is driven through: a page there would hold the keys."""
        ports = {self.port}
        try:
            ports.add(json.loads((self.home / "runtime.json").read_text(encoding="utf-8"))["port"])
        except (OSError, ValueError, KeyError):
            pass
        parts = urlsplit(url)
        return parts.port in ports and (host(url) in ("localhost", "[::1]", "::1") or host(url).startswith("127."))

    def read(self):
        """The page as text. {title, url, lines, left}"""
        found = self.page("read", self.next)
        self.next = found["next"]
        if self._own(found["url"]):
            self.call("Page.navigate", {"url": "about:blank"})
            raise BrowserError("That address belongs to Argos and cannot be opened")
        return found

    def report(self):
        """What there is after an action: the whole page if it is another one, else what is new in it."""
        found = self.read()
        before, same = set(self.lines), found["url"] == self.url
        self.lines, self.url = found["lines"], found["url"]
        new = [line for line in found["lines"] if line not in before]
        told, self.told = self.told, []
        head = "\n".join([*told, f"{found['title']} ({found['url']})"])
        if same and len(new) * 2 < len(found["lines"]):
            return f"{head}\n" + ("New on the page:\n" + "\n".join(new) if new else "Nothing changed in its text.")
        return f"{head}\n" + "\n".join(found["lines"])

    # -- what it does ------------------------------------------------------------------
    def _there(self, number):
        try:
            number = int(number)
        except (TypeError, ValueError):
            raise BrowserError("Give n, the number of the element in the text of the page") from None
        about = self.page("about", number)
        if not about:
            raise BrowserError(f"[{number}] is not on the page any more: read it again")
        if about["disabled"]:
            raise BrowserError(f"[{number}] is disabled")
        return number, about

    def open(self, url):
        url = str(url or "").strip()
        if "://" not in url:
            url = ("http://" if host("http://" + url) == "localhost" else "https://") + url
        if urlsplit(url).scheme not in ("http", "https") or not host(url):
            raise BrowserError("Only http and https addresses")
        if self._own(url):
            raise BrowserError("That address belongs to Argos and cannot be opened")
        self.worlds.pop(self.target, None)
        failed = self.call("Page.navigate", {"url": url}, timeout=45).get("errorText")
        if failed and failed != "net::ERR_ABORTED":  # that one is a download
            raise BrowserError(f"The page could not be opened: {failed}")
        self.settle(15)

    def click(self, number, check=None):
        number, about = self._there(number)
        if about["file"]:
            raise BrowserError("It opens a window to choose a file: the user has to do it")
        if check:
            check(about)
        spot = self.page("place", number)
        if not spot or "covered" in spot:
            raise BrowserError(f"[{number}] is covered by: {spot['covered']}" if spot else f"[{number}] is gone: read the page again")
        tabs = {t["targetId"] for t in self._tabs()}
        for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", {"type": kind, "x": spot["x"], "y": spot["y"], "button": "none" if kind == "mouseMoved" else "left",
                                                   "clickCount": int(kind != "mouseMoved")})
        self.settle()
        opened = [t["targetId"] for t in self._tabs() if t["targetId"] not in tabs]
        if opened:  # the click opened a tab: the work goes on there
            self._use(opened[-1])
            self.told.append("It opened in a new tab, which is now the one in use.")
            self.settle()

    def type(self, number, text, enter=False, check=None):
        number, about = self._there(number)
        if about["secret"]:
            raise BrowserError("Passwords, card numbers and codes are written by the user: ask them to do it in the browser")
        if not about["editable"]:
            raise BrowserError(f"[{number}] is not a field to write in")
        if check:
            check(about)
        if not self.page("focus", number):
            raise BrowserError(f"[{number}] does not take the keyboard: click it first")
        if text:
            self.call("Input.insertText", {"text": text})
        else:
            self._press("delete")
        if enter:
            self._press("enter")
        self.settle()

    def _press(self, combo):
        *held, key = [p.strip().lower() for p in str(combo or "").replace(" ", "").split("+")] or [""]
        modifiers = sum({"alt": 1, "ctrl": 2, "shift": 8}.get(h, 0) for h in held)
        if key in KEYS:
            name, code, text = KEYS[key]
        elif len(key) == 1 and key.isalnum():
            name, code, text = key, ord(key.upper()), "" if modifiers & 3 else key
        else:
            raise BrowserError(f"Unknown key: {combo}. Use {', '.join(k for k in KEYS if k != 'esc')}, or ctrl, alt or shift with a letter")
        extra = {"commands": ["selectAll"]} if (key, modifiers) == ("a", 2) else {}
        shared = {"key": name, "code": f"Key{key.upper()}" if key.isalpha() and len(key) == 1 else name if name != " " else "Space",
                  "windowsVirtualKeyCode": code, "modifiers": modifiers}
        self.call("Input.dispatchKeyEvent", {"type": "keyDown" if text else "rawKeyDown", **({"text": text} if text else {}), **shared, **extra})
        self.call("Input.dispatchKeyEvent", {"type": "keyUp", **shared})

    def key(self, combo, check=None):
        if check:
            check(self.page("about", None))
        self._press(combo)
        self.settle()

    def select(self, number, text):
        number, _ = self._there(number)
        wrong = self.page("select", number, str(text or ""))
        if wrong:
            raise BrowserError(f"[{number}]: {wrong}")
        self.settle()

    def scroll(self, amount):
        size = self.call("Page.getLayoutMetrics")["cssVisualViewport"]
        width, height = size["clientWidth"], size["clientHeight"]
        self.call("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": width / 2, "y": height / 2, "deltaX": 0, "deltaY": int(amount or 1) * height * 0.8})
        self.settle()

    def back(self):
        past = self.call("Page.getNavigationHistory")
        if past["currentIndex"] < 1:
            raise BrowserError("There is no page before this one")
        self.worlds.pop(self.target, None)
        self.call("Page.navigateToHistoryEntry", {"entryId": past["entries"][past["currentIndex"] - 1]["id"]})
        self.settle(15)

    def wait(self, text="", seconds=0, cancel=None):
        until = time.monotonic() + min(max(float(seconds or 15), 0.5), 60)
        while time.monotonic() < until and not (cancel and cancel.is_set()):
            if text and self.page("has", str(text)):
                return
            time.sleep(0.4)
        if text:
            raise BrowserError(f"\"{text}\" did not appear")

    def tabs(self):
        return "\n".join(f"{n}. {t['title'][:100]} ({t['url'][:200]}){' (in use)' if t['targetId'] == self.target else ''}"
                         for n, t in enumerate(self._tabs(), 1))

    def tab(self, number):
        tabs = self._tabs()
        if not 1 <= int(number or 0) <= len(tabs):
            raise BrowserError(f"There is no tab {number}")
        self._use(tabs[int(number) - 1]["targetId"])
        self.call("Page.bringToFront")

    def picture(self):
        """What the window shows, as a JPEG in base64."""
        return self.call("Page.captureScreenshot", {"format": "jpeg", "quality": 75})["data"]

    def close(self):
        with self.lock:
            link = self.link
            if link:
                try:
                    self.call("Browser.close", whole=True, timeout=5)
                except BrowserError:
                    pass
                link.close()
                self.link = None


def host(url):
    try:
        return (urlsplit(str(url)).hostname or "").removeprefix("www.")
    except ValueError:
        return ""
