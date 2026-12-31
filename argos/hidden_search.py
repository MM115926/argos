"""DuckDuckGo through a browser of its own that is not seen.

Programs that ask for its pages are soon sent to a check; a real browser is rarely asked. When it is,
the window is shown so that the user passes it, and hidden again.
"""
import ctypes
import logging
import threading
import time
from ctypes import wintypes
from pathlib import Path
from urllib.parse import quote_plus

from . import web_tools
from .browser import Browser, BrowserError

log = logging.getLogger("argos")

ADDRESS = "https://html.duckduckgo.com/html/?q="
CHECK = "!!document.querySelector('#challenge-form, [class*=\"anomaly-modal\"]')"
WAIT = 60  # seconds the user has to pass a check
REST = 600  # after nobody did, it is not shown again for this long


def _windows(process):
    """The browser windows of a process."""
    user32, found = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(handle, _):
        owner, kind = wintypes.DWORD(), ctypes.create_unicode_buffer(64)
        user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        user32.GetClassNameW(handle, kind, 64)
        if owner.value == process and kind.value == "Chrome_WidgetWin_1" and user32.GetWindowTextLengthW(handle):
            found.append(handle)
        return True

    user32.EnumWindows(each, 0)
    return found


class Searcher:
    def __init__(self, home):
        self.web = Browser(Path(home) / "search", hidden=True)
        self.lock = threading.Lock()  # one page: helpers search one after another
        self.refused = 0.0  # until when a check is not shown again

    def __call__(self, query, cancel=None):
        with self.lock:
            try:
                return self._search(query, cancel or threading.Event())
            except (BrowserError, OSError) as error:
                log.warning("Hidden search failed: %s", error)
                raise ValueError(str(error)) from None

    def _run(self, expression):
        found = self.web.call("Runtime.evaluate", {"expression": expression, "returnByValue": True})
        return found["result"].get("value")

    def _results(self):
        parser = web_tools._Results()
        parser.feed(self._run("document.documentElement.outerHTML") or "")
        return [r for r in parser.found  # adverts go through y.js
                if r["url"].startswith("http") and "duckduckgo.com/y.js" not in r["url"]]

    def _show(self, seen):
        """Put the window on the screen, or take it off the screen and the taskbar."""
        window = self.web.call("Browser.getWindowForTarget", {"targetId": self.web.target}, whole=True)["windowId"]
        place = {"left": 200, "top": 100} if seen else {"left": -32000, "top": -32000}
        bounds = {"windowId": window, "bounds": {**place, "width": 900, "height": 700}}
        processes = self.web.call("SystemInfo.getProcessInfo", whole=True)["processInfo"]
        handles = _windows(next(p["id"] for p in processes if p["type"] == "browser"))
        if not seen:
            self.web.call("Browser.setWindowBounds", bounds, whole=True)
        for handle in handles:
            ctypes.windll.user32.ShowWindow(handle, 5 if seen else 0)  # SW_SHOW, SW_HIDE
        if seen:  # a hidden window does not take a new place
            self.web.call("Browser.setWindowBounds", bounds, whole=True)
            for handle in handles:
                ctypes.windll.user32.SetForegroundWindow(handle)

    def _search(self, query, cancel):
        self.web.ready()
        self.web.call("Page.navigate", {"url": ADDRESS + quote_plus(query)})
        self._show(False)  # a browser just started, or a navigation, can bring the window back
        time.sleep(0.5)
        self.web.settle()
        self._show(False)
        found = self._results()
        if found or not self._run(CHECK) or time.monotonic() < self.refused:
            return found
        log.info("The search engine asks for a check: showing its window")
        self._show(True)
        try:
            until = time.monotonic() + WAIT
            while not found and time.monotonic() < until and not cancel.wait(1):
                found = self._results()
        finally:
            self._show(False)
        if not found:
            self.refused = time.monotonic() + REST
        return found

    def close(self):
        self.web.close()
