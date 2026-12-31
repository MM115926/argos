"""Local server for the interface. Listens on loopback only and requires a per-launch token."""
import base64
import json
import logging
import secrets
import threading
import time
import uuid

import requests
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .remote import Feed, Remote
from . import __version__, applog, codemap, commands, desktop, hooks, documents, local, mcp, memory, n8n, overlay, providers, sandbox, screen, shapes, system, vision as vision_module, windows
from . import voice as voice_module
from .agent import Agent
from .browser import Browser
from .config import seal
from .hidden_search import Searcher
from .hub import Hub, search
from .hub import active as hub_active
from .reminders import Reminders
from .schedule import Schedule
from .skills import Skills
from .tools import Backups, kill_tree

log = logging.getLogger("argos")
WEB = Path(__file__).resolve().parent / "web"
STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css"), "/core.js": ("core.js", "text/javascript"),
          "/stage.js": ("stage.js", "text/javascript"),
          "/markdown.js": ("markdown.js", "text/javascript")}
MAX_BODY = 200 * 1024 * 1024
PATIENCE = 600  # seconds that a scheduled task waits for a yes before it goes on without it
VIDEOS = (".mp4", ".mov", ".webm", ".avi", ".mkv")
CSP = "default-src 'self'; img-src 'self' data: blob:; frame-ancestors 'none'"


class App:
    def __init__(self, config, vision=None):
        self.config = config
        self.skills = Skills(config.home / "skills")
        self.vision = vision
        self.llama = local.LlamaServer(config, "model.log")
        self.hub = Hub(config)
        self.ollama = set()  # (URL, model) that Argos made Ollama load
        self.mcp = mcp.Manager(config.home)
        self.processes = {}  # background commands, shared by all chats
        self.token = secrets.token_urlsafe(24)
        self.chats = config.home / "chats"
        self.chats.mkdir(exist_ok=True)
        self.busy = threading.Lock()
        self.pending = {}
        self.quit = threading.Event()
        self.windows, self.had_window, self.window_gone = 0, False, 0.0
        self.presence_lock = threading.Lock()
        self.feed = Feed()
        self.queue = []  # messages from the phone not yet given to the model
        self.waiting = {}  # the same for this computer's window, which keeps its own list
        self.remote = Remote(self)
        self.overlay = overlay.Overlay()
        self.overlay.captured = self.config.data["voice"]["captured"]
        screen.without = self.overlay.unseen
        self.system = system.System()
        self.notices = []  # reminders that came due, for the windows
        self.reminders = Reminders(config.home, self.remind)
        self.task = None  # the scheduled task that is running
        self.ended = 0.0  # when the last run did
        self.schedule = Schedule(config.home, self.run_task)
        self.browser = Browser(config.home)
        self.searcher = Searcher(config.home)
        self.new_chat()
        self.voice = voice_module.Voice(self)
        self.schedule.begin()
        # The n8n of this PC, if it is the one set up, is ready by the time the model needs it
        threading.Thread(target=n8n.ensure_running, args=(config.n8n(),), daemon=True).start()

    def notify(self, text, **more):
        self.notices = [*self.notices[-19:], {"id": uuid.uuid4().hex[:8], "text": text, "time": time.time(), **more}]

    def remind(self, text):
        self.notify(text)
        desktop.beep()
        self.voice.announce(text)

    # -- windows -------------------------------------------------------------
    def presence(self, send):
        """Held open by every window: tells us when the last one is closed."""
        with self.presence_lock:
            self.windows += 1
            self.had_window = True
        try:
            while not self.quit.is_set():
                send(b"\n")
                self.quit.wait(1)
        except OSError:
            pass
        finally:
            with self.presence_lock:
                self.windows -= 1
                self.window_gone = time.monotonic()

    def should_exit(self, waited, grace=8):
        """waited: seconds since launch; a window that never shows up also ends the process."""
        if self.quit.is_set():
            return True
        if self.config.data["app"]["keep_running"] or self.windows or self.task:
            return False
        if not self.had_window:
            return waited > 120
        return time.monotonic() - self.window_gone > grace

    def app_settings(self, body):
        settings = self.config.data["app"]
        for key in ("start_minimized", "keep_running", "enter_sends", "open_tools", "hide_secrets", "ask_sends"):
            if key in body:
                settings[key] = body[key] is True
        if body.get("animations") in ("full", "calm", "off"):
            settings["animations"] = body["animations"]
        if "reactivity" in body:
            settings["reactivity"] = min(max(int(float(body["reactivity"] or 0)), 0), 100)
        if "step_limit" in body:
            settings["step_limit"] = min(max(int(body["step_limit"] or 0), 0), 100000)
        for key in ("spend_answer", "spend_day"):
            if key in body:
                amount = float(str(body[key] or 0).replace(",", "."))
                if not 0 <= amount <= 100000:  # also false for NaN
                    raise ValueError("The limit is an amount in dollars; 0 is no limit")
                settings[key] = int(amount) if amount == int(amount) else round(amount, 2)
        if "start_with_windows" in body:
            desktop.set_autostart(body["start_with_windows"] is True)
        self.config.save()

    def new_chat(self):
        self.chat_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        self.title = ""
        self.agent = Agent(self.config, self.skills, self.vision, self.llama, self.mcp, self.processes)
        self.agent.chat_id = self.chat_id
        self.agent.gap = self.take_queued
        self.agent.reminders, self.agent.overlay = self.reminders, self.overlay
        self.agent.schedule, self.agent.browser = self.schedule, self.browser
        self.agent.searcher = self.searcher
        self.agent.narrator = lambda: self.voice
        self.agent.orb = lambda *look: self.voice.show(*look)

    def loaded(self):
        """What Argos can take out of memory."""
        names = ["chat model"] if self.llama.loaded else []
        names += [model for _, model in self.ollama]
        names += ["voice"] if self.voice.worker else []
        return names + (self.vision.loaded() if self.vision else [])

    def unload(self):
        if self.busy.locked():
            raise ValueError("Wait for the reply to finish or stop it")
        self.llama.stop()
        for url, model in list(self.ollama):
            try:
                requests.post(providers.near(url + "/api/generate"), json={"model": model, "keep_alive": 0},
                              timeout=30).raise_for_status()
            except requests.RequestException as error:
                log.warning("Ollama did not unload %s: %s", model, error)
            self.ollama.discard((url, model))
        if self.vision:
            self.vision.unload()
        self.voice.stop()

    def stop_processes(self):
        for process, _, _ in self.processes.values():
            try:
                kill_tree(process)
            except OSError as error:
                log.warning("Could not stop a background command: %s", error)
        self.processes.clear()

    def close(self):
        """Nothing the agent started may outlive the app."""
        self.voice.close()
        self.overlay.close()
        self.reminders.close()
        self.schedule.close()
        self.browser.close()
        self.searcher.close()
        self.remote.stop()
        self.stop_processes()
        self.mcp.stop()
        self.llama.stop()

    def instructions(self):
        path = self.config.home / "instructions.md"
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""

    def rename_chat(self, chat_id, title):
        title = " ".join(title.split())[:60]
        if not title:
            raise ValueError("Write a name for the chat")
        current = chat_id == self.chat_id
        if current:
            self.title = title
        if current and not (self.chats / f"{chat_id}.json").is_file():
            return  # not saved yet: the name goes with it when it is
        path = self.chat_path(chat_id)
        chat = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**chat, "title": title}, ensure_ascii=False), encoding="utf-8")

    def save_chat(self):
        if self.agent.messages:
            # No images: they fill the disk and camera frames should not be stored
            messages = [{k: v for k, v in m.items() if k != "images"} for m in self.agent.messages]
            first = next((m["content"] for m in messages if m["role"] == "user"), "")
            (self.chats / f"{self.chat_id}.json").write_text(
                json.dumps({"title": self.title or first[:60], "messages": messages}, ensure_ascii=False), encoding="utf-8")

    def list_chats(self):
        found = []
        for path in sorted(self.chats.glob("*.json"), reverse=True)[:40]:
            try:
                found.append({"id": path.stem, "title": json.loads(path.read_text(encoding="utf-8"))["title"]})
            except (OSError, ValueError, KeyError):
                continue
        return found

    def chat_path(self, chat_id):
        path = self.chats / f"{chat_id}.json"
        if path.parent != self.chats or not path.is_file():
            raise ValueError("That chat does not exist")
        return path

    def open_chat(self, chat_id):
        chat = json.loads(self.chat_path(chat_id).read_text(encoding="utf-8"))
        self.new_chat()
        self.chat_id, self.agent.messages = chat_id, chat["messages"]
        self.agent.chat_id = chat_id
        self.title = chat.get("title", "")

    def state(self):
        disabled = set(self.config.data["disabled_skills"])
        return {
            "config": self.config.public(),
            "instructions": self.instructions(),
            "memory": {scope: memory.read(self.config.home, scope, self.chat_id) for scope in memory.SCOPES},
            "phone": self.remote.status(),
            "run": {"id": self.feed.run, "base": self.feed.base, "elapsed": self.feed.elapsed()},
            "chat": {"id": self.chat_id, "title": self.title, "messages": [
                {k: v for k, v in m.items() if k != "images"} for m in self.agent.messages]},
            "chats": self.list_chats(),
            "skills": [{"name": s["name"], "description": s["description"], "partial": s["partial"],
                        "enabled": s["name"] not in disabled} for s in self.skills.list()],
            "detectors": self.detectors(),
            "loaded": self.loaded(),
            "download": self.hub.status(),
            "vision": self.vision.status() if self.vision else None,
            "voice": self.voice.status(),
            "busy": self.busy.locked(),
            "planning": self.agent.planning,
            "schedule": self.schedule.list(),
            "goal": {"on": bool(self.agent.aiming or self.agent.goal), "text": self.agent.goal},
            "commands": commands.listing(self.config.home, self.config.data["workspace"]),
            "spending": {"today": round(self.config.ledger.today(), 4), "month": round(self.config.ledger.month(), 4)},
            "app": {**self.config.data["app"], "start_with_windows": desktop.autostart_enabled(),
                    "version": __version__, "data_folder": str(self.config.home)},
        }

    def detectors(self):
        return ["rfdetr-medium", "rfdetr-nano", "yolo26n", "yolo26m", "yolo26x", "yolo11m",
                "rtdetr-l", "yoloe", "face"]

    # -- non-streaming actions -------------------------------------
    def action(self, path, body):
        config = self.config
        if path == "/api/profile":
            body["profile"].pop("local", None)  # only a downloaded model sets it
            config.save_profile(body["profile"], body.get("old_name"))
        elif path == "/api/map/check":
            return {"note": codemap.check(config.data["workspace"], body["on"] is True)}
        elif path == "/api/profile/delete":
            config.delete_profile(body["name"])
        elif path == "/api/profile/inspect":
            profile = body["profile"]
            saved = config.profile(body.get("old_name"))
            if saved.get("local") and saved.get("url") == str(profile.get("url", "")).rstrip("/"):
                # Not running until the first message: the files are what can be checked
                if not (config.home / "models" / saved["local"]["model"]).is_file():
                    raise ValueError("The model files are missing; download them again")
                return {"models": [], "context": None, "vision": True}
            if not profile.get("key") and saved.get("url") == str(profile.get("url", "")).rstrip("/"):
                profile["key"] = saved["key"]
            return providers.inspect(profile)
        elif path == "/api/app-settings":
            self.app_settings(body)
        elif path == "/api/system/temperature":
            self.system.heat.start()
        elif path == "/api/system/terminal":
            desktop.open_log_terminal(applog.log_path(config.home))
        elif path == "/api/system/mcp":
            if not self.mcp.path.exists():
                self.mcp.path.write_text('{\n  "mcpServers": {}\n}\n', encoding="utf-8")
            desktop.edit_file(self.mcp.path)
        elif path == "/api/system/folder":
            desktop.open_folder(config.home)
        elif path == "/api/system/hooks":
            file = hooks.path(config.home)
            if not file.exists():
                file.write_text(hooks.EXAMPLE, encoding="utf-8")
            desktop.edit_file(file)
        elif path == "/api/system/commands":
            folder = config.home / "commands"
            if not folder.is_dir():
                folder.mkdir()
                (folder / "review.md").write_text(
                    "---\ndescription: Review what changed for bugs\n---\nReview the uncommitted changes in this "
                    "project (git diff) for real bugs. $ARGUMENTS\n", encoding="utf-8")
            desktop.open_folder(folder)
        elif path == "/api/system/shortcut":
            return {"path": desktop.create_shortcut()}
        elif path == "/api/system/quit":
            self.stop()
            # the running task is being cancelled: give its request a moment to close
            if self.busy.acquire(timeout=5):
                self.busy.release()
            providers.unload_server(self.config.profile())
            self.quit.set()
        elif path == "/api/log-client":
            log.error("Interface: %s", str(body.get("message", ""))[:1000])
        elif path == "/api/settings":
            self.settings(body)
        elif path == "/api/permission":
            waiting = self.pending.get(body["id"])
            if waiting:
                waiting[1] = str(body["decision"])[:2000]  # a word for permissions, the answer for ask_user
                waiting[0].set()
        elif path == "/api/plan":
            self.agent.planning = body.get("on") is True
            return {"planning": self.agent.planning}
        elif path == "/api/goal":
            return self.agent.aim(body.get("on") is True)
        elif path == "/api/rules/remove":
            rules = config.data["allow_rules"]
            config.data["allow_rules"] = [r for i, r in enumerate(rules) if i != int(body["index"])]
            config.save()
        elif path == "/api/stop":
            self.stop()
        elif path == "/api/background":
            self.agent.detach.set()
        elif path == "/api/n8n/open":
            settings = config.n8n()
            flow = n8n.view(n8n.read_flow(config.home, self.chat_id), settings["url"])
            if not settings["url"] or not n8n.ensure_running(settings):
                raise ValueError("n8n is not answering; check its address in Settings")
            n8n.save_places(settings, config.home, self.chat_id)
            threading.Thread(target=windows.browse, args=(flow["url"] if flow and flow["url"] else settings["url"],),
                             daemon=True).start()
        elif path == "/api/n8n/move":
            return {"flow": n8n.view(n8n.move(config.home, self.chat_id, str(body["name"]), body["x"], body["y"]),
                                     config.n8n()["url"])}
        elif path == "/api/n8n/check":
            try:
                return {"workflows": n8n.check(self.config.n8n())}
            except n8n.N8nError as error:
                raise ValueError(str(error)) from None
        elif path == "/api/chat/rewind":
            if self.busy.locked():
                raise ValueError("Wait for the reply to finish or stop it")
            messages = self.agent.messages
            mine = [i for i, m in enumerate(messages) if m["role"] == "user" and not m.get("auto")]
            if "index" in body:
                index = int(body["index"])
            else:  # a window that drew the message itself knows its time only roughly: then by its words
                index = next((i for i in mine if messages[i].get("time") == body.get("time")), None)
                if index is None:
                    index = next((i for i in reversed(mine) if messages[i]["content"] == body.get("text")), -1)
            if not 0 <= index < len(messages) or messages[index]["role"] != "user" or messages[index].get("auto"):
                raise ValueError("That is not one of your messages")
            restored = 0
            if body.get("files", True) and messages[index].get("time"):
                restored = Backups(config.home / "backups").rewind(self.chat_id, messages[index]["time"])
            text = messages[index]["content"]
            del messages[index:]
            self.agent.summary, self.agent.summarized = "", 0  # it summarized what is gone
            self.save_chat()
            if not messages:
                (self.chats / f"{self.chat_id}.json").unlink(missing_ok=True)
            return {"text": text, "restored": restored}
        elif path == "/api/undo":
            return {"message": Backups(config.home / "backups").undo()}
        elif path == "/api/chat/rename":
            self.rename_chat(str(body["id"]), str(body["title"]))
        elif path == "/api/phone":
            self.set_phone(body.get("enabled") is True, body.get("renew") is True)
            return self.remote.status()
        elif path == "/api/instructions":
            text = str(body.get("text", ""))
            if len(text) > 20000:
                raise ValueError("Keep the instructions under 20,000 characters")
            (config.home / "instructions.md").write_text(text, encoding="utf-8")
        elif path == "/api/memory":
            memory.write(config.home, body.get("scope"), self.chat_id, str(body.get("text", "")))
        elif path == "/api/chat/steer":
            if not self.busy.locked():
                raise ValueError("No reply is in progress")
            text, images = self.attach(str(body.get("text", "")).strip(), body.get("images") or [],
                                       lambda event: None, body.get("files") or [])
            number = str(body.get("id", ""))[:40]
            self.waiting.pop(number, None)
            if body.get("wait"):
                self.waiting[number] = (text, images)
            else:
                self.agent.steering.append((number, text, images))
        elif path == "/api/chat/unsteer":
            self.waiting.pop(str(body.get("id", ""))[:40], None)
        elif path in ("/api/chat/new", "/api/chat/open", "/api/chat/delete"):
            if self.busy.locked():
                raise ValueError("Wait for the reply to finish or stop it")
            if path == "/api/chat/new":
                self.new_chat()
            elif path == "/api/chat/open":
                self.open_chat(body["id"])
            else:
                self.chat_path(body["id"]).unlink()
                memory.path(config.home, "chat", body["id"]).unlink(missing_ok=True)
                n8n.flow_path(config.home, body["id"]).unlink(missing_ok=True)
                if body["id"] == self.chat_id:
                    self.new_chat()
        elif path == "/api/skills/sync":
            return {origin: self.skills.sync(origin) for origin in body["origins"]}
        elif path == "/api/skills/toggle":
            names = set(body["names"])
            disabled = set(config.data["disabled_skills"])
            config.data["disabled_skills"] = sorted(disabled - names if body["enabled"] else disabled | names)
            config.save()
        elif path.startswith("/api/voice"):
            return self.voice_action(path, body)
        elif path == "/api/calls/read":
            self.voice.calls.mark_read(str(body.get("id", "")))
            return {"unread": self.voice.calls.unread()}
        elif path == "/api/calls/delete":
            self.voice.calls.delete(str(body.get("id", "")))
        elif path == "/api/schedule/save":
            self.schedule.save(body["task"], config.data["workspace"])
        elif path == "/api/schedule/remove":
            self.schedule.remove(str(body["id"]))
        elif path == "/api/schedule/switch":
            self.schedule.switch(str(body["id"]), body.get("on") is True)
        elif path == "/api/schedule/run":
            if not self.run_task(self.schedule.get(str(body["id"])), now=True):
                raise ValueError("Wait for the reply to finish or stop it")
        elif path == "/api/reminders/remove":
            self.reminders.remove(str(body["id"]))
        elif path == "/api/vision/start":
            self.need_vision().start(body.get("source", "0"))
        elif path == "/api/vision/stop":
            self.need_vision().stop()
        elif path == "/api/unload":
            self.unload()
        elif path == "/api/hub/search":
            return {"models": search(body.get("query", ""), body.get("format", ""), body.get("sort", ""),
                                     self.hub.token(), body.get("size", ""))}
        elif path == "/api/hub/readme":
            return {"text": self.hub.readme(body["repo"])}
        elif path == "/api/hub/files":
            return {"files": self.hub.files(body["repo"]), "params": self.hub.parameters(body["repo"]),
                    "active": hub_active(body["repo"])}
        elif path == "/api/hub/download":
            self.hub.start(body["repo"], body.get("name", ""))
        elif path == "/api/hub/local":
            return {"models": self.hub.downloaded()}
        elif path == "/api/hub/delete":
            if self.busy.locked():
                raise ValueError("Wait for the reply to finish or stop it")
            self.llama.stop()  # Windows cannot delete a file that is loaded
            self.hub.delete(body["repo"])
        elif path == "/api/hub/token":
            config.data["hf_token_sealed"] = seal(str(body.get("token", "")).strip())
            config.save()
        elif path == "/api/vision/weights":
            self.need_vision().weights.start()
        elif path == "/api/hub/cancel":
            self.hub.cancel()
        elif path == "/api/hub/use":
            profile = self.hub.profile(body["repo"], body["name"])
            config.save_profile(profile)
            self.settings({"active": profile["name"]})
        elif path == "/api/vision/download":
            self.need_vision().download.start()
        elif path == "/api/vision/look":
            return {"text": self.need_vision().look(body.get("question", ""))[0]}
        else:
            raise LookupError
        return {}

    def voice_action(self, path, body):
        voice = self.voice
        if path == "/api/voice":
            voice.save(body)
        elif path == "/api/voice/talk":
            voice.talk(body.get("on") is True)
        elif path == "/api/voice/listen":
            voice.listen()
        elif path == "/api/voice/hush":
            voice.hush()
        elif path == "/api/voice/stop":
            voice.interrupt()
        elif path == "/api/voice/conversation":
            voice.converse(body.get("on") is True)
        elif path == "/api/voice/dictate":
            voice.dictate(body.get("on") is True)
        elif path == "/api/voice/test":
            voice.test()
        elif path == "/api/voice/enroll":
            voice.enroll(body.get("on") is True)
        elif path == "/api/voice/forget":
            voice.forget()
        elif path == "/api/voice/call":
            voice.calls.order(str(body.get("do", "")))
        elif path == "/api/voice/download":
            voice.download.start()
        elif path == "/api/voice/cancel":
            voice.download.cancel.set()
        else:
            raise LookupError
        return voice.status()

    def settings(self, body):
        data = self.config.data
        if ("sandbox" in body or ("workspace" in body and data["sandbox"])) and self.busy.locked():
            raise ValueError("Wait for the reply to finish or stop it")
        if "workspace" in body:
            folder = Path(str(body["workspace"]).strip().strip('"')).expanduser()
            if not folder.is_dir():
                raise ValueError("That folder does not exist")
            if data["sandbox"] and folder.resolve() != Path(data["workspace"]).resolve():
                sandbox.open_folder(folder, [self.config.home])
                sandbox.close_folder(data["workspace"])
            data["workspace"] = str(folder.resolve())
            self.agent.always.clear()
        if "active" in body:
            if body["active"] not in [p["name"] for p in data["profiles"]]:
                raise ValueError("Unknown model")
            data["active"] = body["active"]
            if not self.config.profile().get("local") and not self.busy.locked():
                self.llama.stop()  # frees the GPU
        if "sandbox" in body and (body["sandbox"] is True) != data["sandbox"]:
            if body["sandbox"] is True:
                sandbox.open_folder(data["workspace"], [self.config.home])
            else:
                sandbox.close_folder(data["workspace"])
            data["sandbox"] = body["sandbox"] is True
            self.stop_processes()  # commands started outside must not survive into the sandbox
            self.agent.always.clear()
        if "fallback" in body:
            if body["fallback"] and body["fallback"] not in [p["name"] for p in data["profiles"]]:
                raise ValueError("Unknown model")
            data["fallback"] = str(body["fallback"] or "")
        if isinstance(body.get("n8n"), dict):
            self.config.save_n8n(body["n8n"].get("url"), str(body["n8n"].get("key") or ""), body["n8n"].get("folder"),
                                 body["n8n"].get("remove") is True)
        if "free_mode" in body:
            data["free_mode"] = body["free_mode"] is True
            self.agent.always.clear()
        for key, value in body.get("vision", {}).items():
            if key in data["vision"]:
                data["vision"][key] = type(data["vision"][key])(value)
        self.config.save()

    def need_vision(self):
        if not self.vision:
            raise ValueError("Vision is disabled for this run")
        return self.vision

    def stop(self):
        self.queue.clear()
        self.waiting.clear()
        self.agent.cancel.set()
        for waiting in list(self.pending.values()):
            waiting[0].set()

    # -- conversation ----------------------------------------------------
    def run_task(self, task, now=False):
        """Do a scheduled task in a chat of its own, and come back to the one that was open. False: not now."""
        if not now and (self.voice.calls.talking or self.windows and time.monotonic() - self.ended < 60):
            return False  # the user is in the middle of something
        if not self.busy.acquire(blocking=False):
            return False
        before = self.chat_id, self.title, self.agent
        try:
            if not Path(task["folder"]).is_dir():
                raise ValueError(f"The folder of the task no longer exists: {task['folder']}")
            self.new_chat()
            self.title, self.task = f"⏱ {task['name']}"[:60], task
            self.agent.folder, self.agent.away, self.agent.aiming = task["folder"], True, task["goal"]
        except Exception:
            self.busy.release()
            raise

        def done(error):
            agent, chat = self.agent, self.chat_id
            (self.chat_id, self.title, self.agent), self.task = before, None
            said = next((m["content"].strip() for m in reversed(agent.messages) if m["role"] == "assistant" and m["content"].strip()), "")
            state = ("failed" if error else "stopped" if agent.cancel.is_set() else
                     "goal not reached" if task["goal"] and not agent.reached else "done")
            self.schedule.finished(task["id"], state=state, chat=chat, text=(error or said)[:1000])
            self.notify(f"{task['name']}: {state}. {error or said}"[:400], task=True)
            desktop.beep()

        self.start({"text": task["text"]}, done)
        return True

    def start(self, body, done=None):
        """Run the agent in another thread; what it does goes to the feed, whoever asked for it.
        done(error): of a scheduled task, which has already taken its turn."""
        if not done and not self.busy.acquire(blocking=False):
            raise ValueError("A reply is already in progress")
        agent = self.agent
        agent.cancel.clear()
        run, events = self.feed.begin(len(agent.messages)), self.feed
        events.put({"type": "user", "run": run, "text": str(body.get("text", "")).strip()[:4000],
                    "time": time.time(), **({"voice": True} if body.get("voice") else {})})

        def ask(call_id, tool, preview, rule="", options=None):
            waiting = [threading.Event(), "deny"]
            self.pending[call_id] = waiting
            events.put({"type": "permission", "id": call_id, "tool": tool, "preview": preview,
                        **({"rule": rule} if rule else {}), **({"options": options} if options is not None else {})})
            until = time.monotonic() + PATIENCE
            if done:
                self.notify(f"{self.title} needs your yes", task=True)
                desktop.beep()
            while not waiting[0].wait(0.2) and not agent.cancel.is_set() and not (done and time.monotonic() > until):
                pass
            self.pending.pop(call_id, None)
            events.put({"type": "permission_done", "id": call_id})
            return waiting[1]

        def work():
            failure = ""
            try:
                text = str(body.get("text", "")).strip()
                text, images = self.attach(text, body.get("images") or [], events.put, body.get("files") or [])
                profile = self.config.profile()
                if profile["type"] == "ollama":
                    self.ollama.add((profile["url"].rstrip("/").removesuffix("/v1"), profile["model"]))
                agent.run(text, images, events.put, ask)
            except Exception as error:  # failures must reach the screen, not only the log
                log.exception("Chat failed")
                failure = str(error) or type(error).__name__
                events.put({"type": "error", "text": failure})
            finally:
                try:
                    self.save_chat()
                finally:
                    if done:
                        try:
                            done(failure)
                        except Exception:  # Argos must not stay busy for it
                            log.exception("The end of a scheduled task could not be kept")
                    # Sent "now" but the task ended before reading it: it waits its turn again
                    late = [{"id": n, "text": t, "voice": n.startswith(voice_module.SPOKEN)} for n, t, _ in agent.steering
                            if n.startswith("phone-")]
                    agent.steering.clear()
                    self.waiting.clear()  # the window still has them and sends them next
                    self.queue[:0] = late
                    self.ended = time.monotonic()
                    self.busy.release()
                    events.put(None)
                    self.next_queued()

        threading.Thread(target=work, daemon=True).start()
        return run

    def take_queued(self):
        """Between two commands of a task: everything queued goes in, without cutting anything."""
        if self.task:
            return  # it is for the chat that was open, not for a scheduled task
        for number in list(self.waiting):
            text, images = self.waiting.pop(number)
            self.agent.steering.append((number, text, images))
        while self.queue:
            message = self.queue.pop(0)
            self.agent.steering.append((message["id"], message["text"], []))

    def enqueue(self, text, voice=False):
        """A message from the phone or the microphone: now if nothing is running, else after it. What is said
        aloud does not wait: the running task reads it at once."""
        number = (voice_module.SPOKEN if voice else "phone-") + uuid.uuid4().hex
        self.queue.append({"id": number, "text": text, "voice": voice})
        if voice and self.busy.locked():
            self.queued(number, True)
        else:
            self.next_queued()

    def next_queued(self):
        if not self.queue or self.busy.locked():
            return
        try:
            self.start({k: self.queue[0][k] for k in ("text", "voice") if self.queue[0].get(k)})
        except ValueError:
            return  # someone else started first: it stays queued
        self.queue.pop(0)

    def queued(self, number, now):
        """Take a queued message out: to give it to the running task at once, or to drop it."""
        message = next((m for m in self.queue if m["id"] == number), None)
        if not message:
            raise ValueError("That message is no longer queued")
        self.queue.remove(message)
        if now and self.busy.locked():
            self.agent.steering.append((message["id"], message["text"], []))
        elif now:
            self.queue.insert(0, message)
            self.next_queued()

    def chat(self, body, send):
        """Start a run and forward its events with send()."""
        self.stream(self.start(body), send)

    def stream(self, run, send):
        try:
            for event in self.feed.follow(run):
                send(event)
        except OSError:
            if not self.remote.running:  # nobody else could be watching it
                self.stop()

    def set_phone(self, enabled, renew=False):
        if renew:
            self.remote.code(renew=True)
        if enabled:
            if not self.remote.running:
                self.remote.start()
        else:
            self.remote.stop()
        self.config.data["app"]["phone"] = self.remote.running
        self.config.save()

    def attach(self, text, uploads, emit, files=()):
        """Uploads and camera: sent as-is when the model can see, as a text report when it cannot."""
        profile = self.config.profile()
        frames, attached = [], []
        for file in files[:8]:
            name, data = str(file.get("name", "file"))[:200], base64.b64decode(file.get("data", ""))
            suffix = Path(name).suffix.lower()
            if suffix in VIDEOS:
                frames += vision_module.video_frames(data, suffix)
                text += f"\n\n[{name}: the images are frames of this video, in order]"
            else:
                content = documents.extract(name, data)
                limit = profile["context"] // max(len(files), 1)  # about a third of the context in all
                if len(content) > limit:
                    content = content[:limit] + "\n… [the rest of the file does not fit]"
                attached.append(f"[Attached file: {name}]\n{content}")
        text = "\n\n".join([text, *attached]).strip()
        if uploads:
            frames = [vision_module.decode(data) for data in uploads[:4]] + frames
        elif not frames and self.config.data["vision"]["attach_camera"] and self.vision:
            frame = self.vision.frame
            frames = [] if frame is None else [frame]
        images = []
        for number, frame in enumerate(frames, 1):
            if profile.get("vision"):
                images.append(vision_module.encode(frame))
            elif self.vision:
                emit({"type": "notice", "text": f"Analyzing image {number} with the local models…"})
                report = self.vision.analyze(frame, text)
                emit({"type": "notice", "text": report})
                text += f"\n\n[Image {number}, analyzed by the local vision models]\n{report}"
            else:
                raise ValueError("The model cannot see and local vision is disabled")
        if not text and not images:
            raise ValueError("Empty message")
        return text, images


# Read once: after an update on disk, a running app must not serve a page newer than itself
PAGES = {name: (WEB / name).read_bytes() for name, _ in STATIC.values()}


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"  # the chat response ends when the connection closes
        timeout = 60

        def log_message(self, *args):
            pass

        def allowed_host(self):
            port = self.server.server_port
            # Stops a website that points its domain at loopback (DNS rebinding)
            return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def authorized(self, query=None):
            given = self.headers.get("X-Argos-Token") or (query or {}).get("token", [""])[0]
            return secrets.compare_digest(given.encode(), app.token.encode())

        def head(self, code, kind, length=None):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)
            if length is not None:
                self.send_header("Content-Length", str(length))
            self.end_headers()

        def reply(self, code, body, kind="application/json"):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.head(code, kind + "; charset=utf-8", len(body))
            self.wfile.write(body)

        def do_GET(self):
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            if not self.allowed_host():
                return self.reply(403, {"error": "Host not allowed"})
            if url.path == "/favicon.ico":
                return self.reply(200, (WEB / "icon.ico").read_bytes(), "image/x-icon")
            if url.path in STATIC:
                name, kind = STATIC[url.path]
                return self.reply(200, PAGES[name], kind)
            if not self.authorized(query):
                return self.reply(403, {"error": "Forbidden"})
            if url.path == "/api/ping":
                return self.reply(200, {"app": "argos"})
            if url.path == "/api/presence":
                self.head(200, "application/x-ndjson")

                def beat(data):
                    self.wfile.write(data)
                    self.wfile.flush()

                return app.presence(beat)
            if url.path == "/api/logs":
                name = "describer.log" if query.get("source") == ["vision"] else "argos.log"
                after = query.get("after", ["-1"])[0]
                text, offset = applog.tail(app.config.home / name, int(after) if after.lstrip("-").isdigit() else -1)
                return self.reply(200, {"text": text, "offset": offset})
            if url.path == "/api/phone/qr" and app.remote.running:
                return self.reply(200, app.remote.qr(), "image/png")
            if url.path == "/api/watch":
                self.close_connection = True  # the stream has no length: its end closes it
                self.head(200, "application/x-ndjson")

                def forward(event):
                    self.wfile.write(json.dumps(event, ensure_ascii=False).encode() + b"\n")
                    self.wfile.flush()

                return app.stream(app.feed.run, forward)
            if url.path == "/api/state":
                return self.reply(200, app.state())
            if url.path == "/api/voice/watch":
                self.close_connection = True
                self.head(200, "application/x-ndjson")

                def show(now):
                    self.wfile.write(json.dumps(now, ensure_ascii=False).encode() + b"\n")
                    self.wfile.flush()

                try:
                    return app.voice.watch(show)
                except OSError:
                    return  # the window was closed
            if url.path == "/api/n8n/flow":
                config = app.config
                return self.reply(200, {"flow": n8n.view(n8n.read_flow(config.home, app.chat_id), config.n8n()["url"])})
            if url.path == "/api/map":
                file = parse_qs(url.query).get("file", [""])[0]
                try:
                    if file.startswith("-"):
                        raise codemap.MapError("That is not a file")
                    drawn = codemap.ask([app.config.data["workspace"]], ["view", file] if file else ["view"],
                                        codemap.notes(app.config.home, app.chat_id))
                except codemap.MapError as error:
                    return self.reply(200, {"error": str(error)})
                return self.reply(200, {"map": json.loads(drawn)})
            if url.path == "/api/voice":
                return self.reply(200, app.voice.status())
            if url.path == "/api/voice/shape":
                return self.reply(200, app.voice.shape(parse_qs(url.query).get("text", [""])[0]))
            if url.path == "/api/calls":
                return self.reply(200, {"calls": app.voice.calls.inbox()})
            if url.path == "/api/system":
                return self.reply(200, app.system.read())
            if url.path == "/api/activity":
                return self.reply(200, {"notices": app.notices, "calls": app.voice.calls.unread(), "voice": app.voice.turn(), "loaded": app.loaded(), "download": app.hub.status(),
                                        "busy": app.busy.locked(), "run": app.feed.run})
            if url.path == "/api/vision/status" and app.vision:
                return self.reply(200, app.vision.status())
            if url.path == "/api/vision/qr" and app.vision:
                image = app.vision.qr()
                if image:
                    return self.reply(200, image, "image/png")
            if url.path == "/api/vision/frame" and app.vision:
                jpeg = app.vision.jpeg
                if jpeg:
                    return self.reply(200, jpeg, "image/jpeg")
            self.reply(404, {"error": "Not found"})

        def do_POST(self):
            length = self.headers.get("Content-Length", "")
            if not length.isdigit() or int(length) > MAX_BODY:
                return self.reply(400, {"error": "Request too large"})
            # Always read, even when rejecting: otherwise Windows resets the connection before the reply
            raw = self.rfile.read(int(length))
            if not self.allowed_host() or not self.authorized():
                return self.reply(403, {"error": "Forbidden"})
            try:
                body = json.loads(raw or b"{}")
                if self.path == "/api/chat":
                    started = []

                    def send(event):
                        if not started:
                            self.head(200, "application/x-ndjson")
                            started.append(True)
                        self.wfile.write(json.dumps(event, ensure_ascii=False).encode() + b"\n")
                        self.wfile.flush()

                    return app.chat(body, send)
                self.reply(200, app.action(self.path, body))
            except LookupError as error:
                self.reply(400 if error.args else 404, {"error": f"Missing {error}" if error.args else "Not found"})
            except Exception as error:
                log.warning("%s failed: %s: %s", self.path, type(error).__name__, error)
                self.reply(400, {"error": str(error) or type(error).__name__})

    return Handler


def create_server(app, port=0):
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    server.daemon_threads = True
    return server
