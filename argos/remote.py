"""Argos from a phone on the same network: watch the work, send requests and look at the screen.

Whoever has the code controls the agent, so this is off until turned on, only speaks HTTPS and offers a
short list of actions: no settings, files or keys."""
import json
import logging
import os
import secrets
import shutil
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import screen
from .config import ROOT

PORT = 8444  # 8443 belongs to the phone camera
WEB = Path(__file__).parent / "web"
STATIC = {"/": ("phone.html", "text/html; charset=utf-8"),
          "/phone.js": ("phone.js", "text/javascript; charset=utf-8"),
          "/markdown.js": ("markdown.js", "text/javascript; charset=utf-8"),
          "/phone.css": ("phone.css", "text/css; charset=utf-8"),
          "/manifest.webmanifest": ("phone.webmanifest", "application/manifest+json"),
          "/favicon.ico": ("icon.ico", "image/x-icon")}
log = logging.getLogger("argos")
PAGES = {name: (WEB / name).read_bytes() for name, _ in STATIC.values()}  # read once: see server.py


def tailscale(*args):
    """Output of the tailscale program; OSError with its message when it fails or is missing."""
    program = shutil.which("tailscale") or os.path.join(os.environ.get("ProgramFiles", ""),
                                                        "Tailscale", "tailscale.exe")
    try:
        done = subprocess.run([program, *args], capture_output=True, encoding="utf-8", errors="replace",
                              timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise OSError("Tailscale did not answer") from None
    if done.returncode:
        raise OSError((done.stderr or done.stdout).strip()[:300] or "Tailscale failed")
    return done.stdout


def tailnet_name():
    """This PC's HTTPS name in the tailnet, or None when Tailscale cannot serve one."""
    try:
        status = json.loads(tailscale("status", "--json"))
        return status["CertDomains"][0] if status["BackendState"] == "Running" else None
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None


def publish(name, port):
    """Ask Tailscale to offer https://name:port to the user's own devices and pass it on to us."""
    target = f"http://localhost:{port}"
    served = json.loads(tailscale("serve", "status", "--json") or "{}")
    other = served.get("Web", {}).get(f"{name}:{port}", {}).get("Handlers", {}).get("/", {}).get("Proxy", "")
    if other and other != target:
        raise OSError(f"Tailscale already serves something else on port {port}")
    tailscale("serve", "--bg", f"--https={port}", target)




class Feed:
    """What the run in progress has done, for every window and phone that follows it."""

    def __init__(self):
        self.changed = threading.Condition()
        self.run, self.events, self.base, self.done = 0, [], 0, True
        self.began, self.counted = 0.0, True  # counted: the time of the run is already in its stats

    def begin(self, base):
        """base: messages the chat had before this run."""
        with self.changed:
            self.run, self.events, self.base, self.done = self.run + 1, [], base, False
            self.began, self.counted = time.monotonic(), False
            self.changed.notify_all()
            return self.run

    def put(self, event):
        with self.changed:
            if event is None:
                self.done = True
            else:
                self.events.append(event)
                self.counted = self.counted or event.get("type") == "stats"
            self.changed.notify_all()

    def elapsed(self):
        """Seconds the run has lasted: every screen counts from here, not from its own clock or from
        when it began to follow."""
        with self.changed:
            return 0.0 if self.done or self.counted else round(time.monotonic() - self.began, 1)

    def read(self, run, after, wait=0):
        """(run, new events, position to ask from next, finished). Another run starts from its beginning."""
        with self.changed:
            if run != self.run:
                after = 0
            elif after >= len(self.events) and wait:
                self.changed.wait(wait)
                if run != self.run:
                    after = 0
            return self.run, self.events[after:], len(self.events), self.done

    def follow(self, run, beat=2):
        """Every event of a run, with a ping when nothing happens (it tells a closed connection)."""
        at = 0
        while True:
            current, events, at, done = self.read(run, at, beat)
            if current != run:
                return
            yield from events
            if done and not events:
                return
            if not events:
                yield {"type": "ping"}


def history(messages, limit=80):
    """The end of the chat, light enough for a phone."""
    shown, asked = [], {}
    for m in messages[-limit:]:
        if m["role"] == "user" and not m.get("auto"):
            shown.append({"role": "user", "text": m["content"][:4000], "time": m.get("time")})
        elif m["role"] == "assistant":
            tools = []
            for call in m.get("tool_calls") or []:
                tool = {"name": call["name"], "args": {k: str(v)[:2000] for k, v in call["args"].items()}}
                asked[call["id"]] = tool
                tools.append(tool)
            shown.append({"role": "assistant", "text": (m.get("content") or "")[:8000], "tools": tools,
                          "stats": m.get("stats")})
        elif m["role"] == "tool" and m.get("id") in asked:
            asked[m["id"]].update(result=(m.get("content") or "")[:2000], ok=m.get("ok", True))
    return shown


def certificate(ip):
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import phone_camera

    phone_camera.STATE.mkdir(parents=True, exist_ok=True)
    return phone_camera.certificate(ip)


def lan_ip():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import phone_camera

    try:
        return phone_camera.lan_ip()
    except SystemExit as error:
        raise OSError(str(error)) from None


class Remote:
    def __init__(self, app):
        self.app = app
        self.server = None
        self.url, self.error = "", ""
        self.published = None  # port Tailscale forwards to us

    @property
    def running(self):
        return self.server is not None

    def code(self, renew=False):
        path = self.app.config.home / "remote-code.txt"
        if renew or not path.is_file():
            path.write_text(secrets.token_urlsafe(18), encoding="utf-8")
        return path.read_text(encoding="utf-8").strip()

    def start(self, ip=None, port=PORT):
        """Through Tailscale when it is there: one address that works from anywhere, with a real
        certificate and no open port. Otherwise on the local network with a certificate of our own."""
        self.stop()
        self.error = ""
        name = None if ip else tailnet_name()
        try:
            if name:
                self.server = _Server(("localhost", port), _handler(self))
                publish(name, port)
                self.published, self.url = port, f"https://{name}:{port}/"
            else:
                ip = ip or lan_ip()
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.load_cert_chain(*certificate(ip))
                self.server = _Server((ip, port), _handler(self), context)
                self.url = f"https://{ip}:{self.server.server_port}/"
        except (OSError, ImportError, ValueError) as error:
            if self.server:
                self.server.server_close()
                self.server = None
            self.error = f"Could not open phone access: {error}"
            log.warning(self.error)
            return
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        log.info("Phone access on %s", self.url)

    def stop(self):
        if self.published:
            try:
                tailscale("serve", f"--https={self.published}", "off")
            except OSError as error:
                log.warning("Tailscale still forwards port %s: %s", self.published, error)
            self.published = None
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        self.server, self.url = None, ""

    def qr(self):
        import cv2

        code = cv2.QRCodeEncoder_create().encode(f"{self.url}#{self.code()}")
        code = cv2.copyMakeBorder(code, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=255)
        code = cv2.resize(code, (360, 360), interpolation=cv2.INTER_NEAREST)
        return cv2.imencode(".png", code)[1].tobytes()

    def status(self):
        return {"running": self.running, "error": self.error,
                "via": "tailscale" if self.published else "wifi",
                "url": f"{self.url}#{self.code()}" if self.running else ""}


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, address, handler, context=None):
        self.context = context
        super().__init__(address, handler)

    def get_request(self):
        sock, address = self.socket.accept()
        sock.settimeout(60)
        if self.context:  # the TLS handshake runs in the client thread so it does not block others
            sock = self.context.wrap_socket(sock, server_side=True, do_handshake_on_connect=False)
        return sock, address

    def handle_error(self, request, client_address):
        pass  # phones drop connections until the certificate is accepted


def _handler(remote):
    app = remote.app

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "Argos"
        sys_version = ""

        def log_message(self, *args):
            pass

        def reply(self, code, body, kind="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:")
            self.end_headers()
            self.wfile.write(data)

        def authorized(self):
            given = self.headers.get("X-Argos-Code", "")
            if secrets.compare_digest(given.encode(), remote.code().encode()):
                return True
            time.sleep(1)
            return False

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path in STATIC:
                name, kind = STATIC[url.path]
                return self.reply(200, PAGES[name], kind)
            if not self.authorized():
                return self.reply(403, {"error": "Forbidden"})
            query = parse_qs(url.query)

            def number(name):
                value = query.get(name, ["0"])[0]
                return int(value) if value.isdigit() and len(value) < 9 else 0

            try:
                if url.path == "/api/chat":
                    # While a run is going on its messages come through the events
                    messages = app.agent.messages
                    base = app.feed.base if app.busy.locked() else len(messages)
                    return self.reply(200, {"messages": history(messages[:base]), "title": app.title,
                                            "run": app.feed.run})
                if url.path == "/api/events":
                    run, events, after, done = app.feed.read(number("run"), number("after"), wait=20)
                    return self.reply(200, {"run": run, "events": events, "after": after, "done": done,
                                            "queue": list(app.queue), "elapsed": app.feed.elapsed()})
                if url.path == "/api/screen":
                    found = screen.monitors()
                    monitor = number("monitor")
                    if monitor > len(found):
                        raise ValueError("There is no such monitor")
                    return self.reply(200, {"image": screen.encode(screen.grab(monitor, found)),
                                            "monitors": len(found)})
            except (OSError, ValueError) as error:
                return self.reply(400, {"error": str(error)})
            self.reply(404, {"error": "Not found"})

        def do_POST(self):
            length = self.headers.get("Content-Length", "")
            if not length.isdigit() or int(length) > 100_000:
                self.close_connection = True  # an unread body remains
                return self.reply(400, {"error": "Request too large"})
            raw = self.rfile.read(int(length))
            if not self.authorized():
                return self.reply(403, {"error": "Forbidden"})
            try:
                body = json.loads(raw or b"{}")
                if self.path == "/api/send":
                    text = str(body.get("text", "")).strip()
                    if not text:
                        raise ValueError("Write something first")
                    log.info("Message from the phone")
                    app.enqueue(text)
                elif self.path == "/api/stop":
                    app.stop()
                elif self.path == "/api/background":
                    app.agent.detach.set()
                elif self.path == "/api/queue":
                    app.queued(str(body.get("id", "")), body.get("action") == "now")
                elif self.path == "/api/permission":
                    # allow or deny, or the text answered to ask_user
                    decision = str(body.get("decision") or "deny")[:2000]
                    app.action("/api/permission", {"id": str(body.get("id", "")), "decision": decision})
                else:
                    return self.reply(404, {"error": "Not found"})
                self.reply(200, {})
            except (ValueError, KeyError, AttributeError, OSError) as error:
                self.reply(400, {"error": str(error) or type(error).__name__})

    return Handler
