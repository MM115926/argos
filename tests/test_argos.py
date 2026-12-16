"""python -m unittest discover -s tests   (no GPU or models needed)"""
import hashlib
import http.client
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from argos import applog, desktop, hub, local, providers, screen, skills, vision
from argos.agent import Agent, fit
from argos.config import Config, seal, unseal
from argos.server import App, create_server
from argos.tools import ToolError, Toolbox


def sse(*events):
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"


class FakeModel:
    """Server that returns canned replies and records what it receives."""

    def __init__(self):
        self.replies, self.requests = [], []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append((self.path, dict(self.headers), body))
                status, payload = fake.replies.pop(0)
                self.send_response(status)
                self.end_headers()
                self.wfile.write(payload.encode())

        self.server = ThreadingHTTPServer(("localhost", 0), Handler)
        self.url = f"http://localhost:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def openai(self, text="", calls=()):
        events = [{"choices": [{"delta": {"content": text}}]}]
        for index, (name, args) in enumerate(calls):
            raw = json.dumps(args)
            # arguments arrive in pieces, like on a real server
            for part, chunk in enumerate((raw[:5], raw[5:])):
                function = {"arguments": chunk}
                if not part:
                    function["name"] = name
                events.append({"choices": [{"delta": {"tool_calls": [
                    {"index": index, "id": f"c{index}", "function": function}]}}]})
        self.replies.append((200, sse(*events)))

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name).resolve()
        self.work = root / "project"
        self.work.mkdir()
        self.config = Config(root / "home")
        self.config.data["workspace"] = str(self.work)
        self.skills = skills.Skills(self.config.home / "skills")
        self.box = Toolbox(self.work, self.config.home, self.skills)

    def tearDown(self):
        self.temp.cleanup()


class Tools(Base):
    def test_edit_keeps_crlf_and_bom_and_undoes(self):
        path = self.work / "a.py"
        original = b"\xef\xbb\xbfone\r\ntwo\r\n"
        path.write_bytes(original)
        self.box.run("edit_file", {"path": "a.py", "old": "one\ntwo", "new": "one\nthree"})
        self.assertEqual(path.read_bytes(), b"\xef\xbb\xbfone\r\nthree\r\n")
        self.box.backups.undo()
        self.assertEqual(path.read_bytes(), original)

    def test_undo_removes_created_file(self):
        self.box.run("write_file", {"path": "new/b.txt", "content": "x"})
        self.box.backups.undo()
        self.assertFalse((self.work / "new" / "b.txt").exists())

    def test_ambiguous_edit_fails(self):
        (self.work / "a.txt").write_text("x\nx\n")
        with self.assertRaises(ToolError):
            self.box.run("edit_file", {"path": "a.txt", "old": "x", "new": "y"})

    def test_permissions(self):
        self.assertTrue(self.box.needs_permission("run_command", {"command": "dir"}))
        self.assertFalse(self.box.needs_permission("read_file", {"path": "a.txt"}))
        self.assertTrue(self.box.needs_permission("read_file", {"path": "../outside.txt"}))
        self.assertTrue(self.box.needs_permission("glob", {"pattern": "../*"}))

    def test_settings_folder_is_protected(self):
        with self.assertRaises(ToolError):
            self.box.run("read_file", {"path": str(self.config.home / "config.json")})

    def test_search(self):
        (self.work / "src").mkdir()
        (self.work / "src" / "m.py").write_text("def hello():\n    pass\n")
        self.assertIn("src/m.py", self.box.run("glob", {"pattern": "**/*.py"})[0])
        self.assertIn("m.py:1", self.box.run("grep", {"pattern": "def hello"})[0])

    @unittest.skipUnless(os.name == "nt", "PowerShell")
    def test_command_output_exit_code_and_timeout(self):
        out = self.box.run("run_command", {"command": "Write-Output 'ünïcode'; exit 3"})[0]
        self.assertIn("ünïcode", out)
        self.assertIn("exit code 3", out)
        slow = self.box.run("run_command", {"command": "Start-Sleep 30", "timeout": 2})[0]
        self.assertIn("killed", slow)


class SkillSync(Base):
    def make(self, home, path, text):
        folder = home / path
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(text, encoding="utf-8")
        return folder

    def test_sync_updates_but_never_overwrites_local_changes(self):
        home = Path(self.temp.name) / "user"
        source = self.make(home, ".claude/skills/demo", "---\nname: demo\ndescription: >\n  Does something\n  useful\n---\nv1\n")
        self.make(home, ".codex/skills/demo", "---\nname: demo\ndescription: other\n---\nuses mcp__x\n")
        self.assertEqual(self.skills.sync("claude", home)["new"], ["demo"])
        self.assertEqual(self.skills.sync("codex", home)["new"], ["demo-codex"])
        self.assertEqual(self.skills.get("demo")["description"], "Does something useful")
        self.assertTrue(self.skills.get("demo-codex")["partial"])
        self.make(home, ".claude/plugins/x/skills/demo", "---\nname: demo\n---\ncopia\n")
        (home / ".claude/plugins/installed_plugins.json").write_text(json.dumps(
            {"plugins": {"x": [{"installPath": str(home / ".claude/plugins/x")}]}}), encoding="utf-8")
        self.assertEqual(self.skills.sync("claude", home)["same"], ["demo"])
        self.assertIsNone(self.skills.get("demo-claude"))
        (source / "SKILL.md").write_text("---\nname: demo\n---\nv2\n", encoding="utf-8")
        self.assertEqual(self.skills.sync("claude", home)["updated"], ["demo"])
        local = self.skills.folder / "demo" / "SKILL.md"
        local.write_text("mine", encoding="utf-8")
        self.assertEqual(self.skills.sync("claude", home)["kept"], ["demo"])
        self.assertEqual(local.read_text(encoding="utf-8"), "mine")


class Providers(unittest.TestCase):
    def setUp(self):
        self.fake = FakeModel()
        self.addCleanup(self.fake.close)
        self.tools = [{"name": "list_dir", "description": "d", "parameters": {"type": "object", "properties": {}}}]
        self.history = [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "a", "name": "list_dir", "args": {}}]},
            {"role": "tool", "id": "a", "name": "list_dir", "content": "x", "images": []},
        ]

    def run_stream(self, kind, **extra):
        profile = {"type": kind, "url": self.fake.url, "model": "m", "context": 8000, "key": "k", **extra}
        return list(providers.stream(profile, "sys", self.history, self.tools))[-1][1]

    def test_openai_native_calls(self):
        self.fake.openai(calls=[("list_dir", {"path": "."})])
        self.assertEqual(self.run_stream("openai")["tool_calls"][0]["args"], {"path": "."})
        path, headers, body = self.fake.requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer k")
        self.assertEqual(body["messages"][-1]["role"], "tool")

    def test_call_written_as_text(self):
        for written in ('<tool_call>{"name": "list_dir", "arguments": {}}</tool_call>',
                        '```json\n{"name": "list_dir", "arguments": {}}\n```'):
            self.fake.openai(written)
            reply = self.run_stream("openai")
            self.assertEqual(reply["tool_calls"][0]["name"], "list_dir")
            self.assertEqual(reply["content"], "")

    def test_sloppy_call_at_the_start(self):
        # real qwen2.5-coder output: extra brace and made-up text after it
        self.fake.openai('```json\n{"name": "list_dir", "arguments": {}}}\n```\n\nLuego ejecuta:\n\n'
                         '```json\n{"name": "list_dir", "arguments": {}}\n```')
        reply = self.run_stream("openai")
        self.assertEqual((len(reply["tool_calls"]), reply["content"]), (1, ""))

    def test_example_json_is_not_executed(self):
        self.fake.openai('Example:\n```json\n{"name": "list_dir", "arguments": {}}\n``` and done.')
        self.assertEqual(self.run_stream("openai")["tool_calls"], [])

    def test_thinking_is_separated(self):
        self.fake.replies.append((200, sse(*({"choices": [{"delta": {"content": c}}]}
                                             for c in ("<thi", "nk>hmm</th", "ink>visible")))))
        self.assertEqual(self.run_stream("openai")["content"], "visible")

    def test_anthropic(self):
        self.fake.replies.append((200, sse(
            {"type": "message_start", "message": {"usage": {"input_tokens": 7}}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ok"}},
            {"type": "content_block_start", "index": 1,
             "content_block": {"type": "tool_use", "id": "t1", "name": "list_dir"}},
            {"type": "content_block_delta", "index": 1,
             "delta": {"type": "input_json_delta", "partial_json": '{"path":"."}'}},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 3}})))
        reply = self.run_stream("anthropic")
        self.assertEqual((reply["content"], reply["tool_calls"][0]["args"]), ("ok", {"path": "."}))
        path, headers, body = self.fake.requests[0]
        self.assertEqual(path, "/v1/messages")
        self.assertEqual(headers["x-api-key"], "k")
        self.assertEqual(body["messages"][-1]["content"][0]["type"], "tool_result")

    def test_ollama_sets_context(self):
        self.fake.replies.append((200, json.dumps({"message": {"content": "sure", "tool_calls": [
            {"function": {"name": "list_dir", "arguments": {}}}]}, "done": True}) + "\n"))
        self.assertEqual(self.run_stream("ollama")["tool_calls"][0]["name"], "list_dir")
        self.assertEqual(self.fake.requests[0][2]["options"]["num_ctx"], 8000)

    def test_http_error_is_reported(self):
        self.fake.replies.append((500, "broken"))
        with self.assertRaisesRegex(providers.ProviderError, "500"):
            self.run_stream("openai")


class AgentLoop(Base):
    def setUp(self):
        super().setUp()
        self.fake = FakeModel()
        self.addCleanup(self.fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": self.fake.url, "context": 8000})
        self.config.data["active"] = "fake"
        self.asked, self.events = [], []

    def run_agent(self, decision):
        self.fake.openai(calls=[("write_file", {"path": "h.txt", "content": "hello"})])
        self.fake.openai("Done.")
        agent = Agent(self.config, self.skills)
        agent.run("create h.txt", [], self.events.append,
                  lambda *a: self.asked.append(a) or decision)
        return agent

    def test_allowed(self):
        agent = self.run_agent("allow")
        self.assertEqual((self.work / "h.txt").read_text(), "hello")
        self.assertEqual([m["role"] for m in agent.messages], ["user", "assistant", "tool", "assistant"])

    def test_denied(self):
        agent = self.run_agent("deny")
        self.assertFalse((self.work / "h.txt").exists())
        self.assertIn("did not allow", agent.messages[2]["content"])

    def test_free_mode_does_not_ask(self):
        self.config.data["free_mode"] = True
        self.run_agent("deny")
        self.assertEqual(self.asked, [])
        self.assertTrue((self.work / "h.txt").exists())

    def test_fit_keeps_call_result_pairs(self):
        history = []
        for n in range(20):
            history += [{"role": "user", "content": f"u{n}"},
                        {"role": "assistant", "content": "", "tool_calls": [{"id": str(n), "name": "x", "args": {}}]},
                        {"role": "tool", "id": str(n), "name": "x", "content": "z" * 3000}]
        short, dropped = fit(history, 2500)
        self.assertTrue(dropped)
        self.assertEqual(short[0]["role"], "user")
        self.assertEqual(short[-3]["content"].splitlines()[-1], "u19")
        self.assertEqual(len(history), 60)


class Server(Base):
    def setUp(self):
        super().setUp()
        self.app = App(self.config)
        self.server = create_server(self.app)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, headers=()):
        connection = http.client.HTTPConnection(socket.gethostbyname("localhost"), self.server.server_port, timeout=10)
        connection.request(method, path, body=None if body is None else json.dumps(body), headers=dict(headers))
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, data

    def auth(self):
        return {"X-Argos-Token": self.app.token}

    def test_token_and_host_are_required(self):
        self.assertEqual(self.request("GET", "/api/state")[0], 403)
        self.assertEqual(self.request("GET", "/api/state", headers=self.auth())[0], 200)
        self.assertEqual(self.request("POST", "/api/settings", {"free_mode": True})[0], 403)
        evil = {**self.auth(), "Host": "evil.example"}
        self.assertEqual(self.request("GET", "/api/state", headers=evil)[0], 403)
        self.assertFalse(self.config.data["free_mode"])

    def test_static_and_traversal(self):
        self.assertEqual(self.request("GET", "/")[0], 200)
        self.assertEqual(self.request("GET", "/../config.py", headers=self.auth())[0], 404)
        status, _ = self.request("POST", "/api/chat/delete", {"id": "../../config"}, self.auth())
        self.assertEqual(status, 400)

    def test_image_becomes_text_for_a_model_without_vision(self):
        class Eyes:
            frame = None

            def analyze(self, frame, question):
                return "Detected objects: 1 cup"

        self.app.vision = Eyes()
        with mock.patch("argos.vision.decode", return_value="frame"):
            text, images = self.app.attach("what is it?", ["x"], lambda event: None)
        self.assertEqual(images, [])
        self.assertIn("1 cup", text)

    @unittest.skipUnless(os.name == "nt", "DPAPI")
    def test_keys_are_encrypted_and_never_sent_back(self):
        self.assertEqual(unseal(seal("sk-secret")), "sk-secret")
        profile = {"name": "p", "type": "openai", "url": "http://localhost:9/v1", "key": "sk-secret"}
        self.assertEqual(self.request("POST", "/api/profile", {"profile": profile}, self.auth())[0], 200)
        self.assertNotIn("sk-secret", self.config.path.read_text(encoding="utf-8"))
        state = self.request("GET", "/api/state", headers=self.auth())[1]
        self.assertNotIn(b"sk-secret", state)
        self.assertNotIn(b"key_sealed", state)
        moved = {"name": "p", "type": "openai", "url": "http://other.example/v1"}
        self.config.save_profile(moved, "p")
        self.assertEqual(self.config.profile("p")["key"], "")

    def test_app_settings_are_validated(self):
        body = {"keep_running": True, "animations": "nope", "max_steps": "9999"}
        self.assertEqual(self.request("POST", "/api/app-settings", body, self.auth())[0], 200)
        app = self.config.data["app"]
        self.assertEqual((app["keep_running"], app["animations"], app["max_steps"]), (True, "full", 500))

    def test_closes_after_the_last_window(self):
        self.assertFalse(self.app.should_exit(5))
        self.assertTrue(self.app.should_exit(500))  # no window ever showed up
        self.app.had_window, self.app.windows = True, 1
        self.assertFalse(self.app.should_exit(500))
        self.app.windows, self.app.window_gone = 0, time.monotonic()
        self.assertFalse(self.app.should_exit(500))  # a reload gets a few seconds
        self.app.window_gone -= 60
        self.assertTrue(self.app.should_exit(500))
        self.config.data["app"]["keep_running"] = True
        self.assertFalse(self.app.should_exit(500))
        self.app.quit.set()
        self.assertTrue(self.app.should_exit(0))

    def test_presence_is_counted_and_released(self):
        connection = http.client.HTTPConnection(socket.gethostbyname("localhost"), self.server.server_port, timeout=10)
        connection.request("GET", "/api/presence", headers=self.auth())
        response = connection.getresponse()
        response.read(1)
        self.assertEqual(self.app.windows, 1)
        response.close()
        connection.close()
        for _ in range(60):
            if not self.app.windows:
                break
            time.sleep(0.1)
        self.assertEqual(self.app.windows, 0)

    def test_log_is_served_incrementally(self):
        path = self.config.home / "argos.log"
        path.write_text("first\n", encoding="utf-8")
        first = json.loads(self.request("GET", "/api/logs", headers=self.auth())[1])
        with open(path, "a", encoding="utf-8") as file:
            file.write("second\n")
        more = json.loads(self.request("GET", f"/api/logs?after={first['offset']}", headers=self.auth())[1])
        self.assertIn("first", first["text"])
        self.assertEqual(more["text"].strip(), "second")
        self.assertEqual(applog.tail(self.config.home / "missing.log"), ("", 0))


class Sight(Base):
    def test_download_resumes_and_checks_the_hash(self):
        data = b"0123456789" * 100
        ranges = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                start = self.headers.get("Range")
                ranges.append(start)
                self.send_response(206 if start else 200)
                body = data[int(start[6:-1]):] if start else data
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("localhost", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        folder = self.config.home / "models"
        folder.mkdir()
        (folder / "a.gguf.part").write_bytes(data[:300])
        files = {"a.gguf": (len(data), hashlib.sha256(data).hexdigest()), "b.gguf": (len(data), "0" * 64)}
        download = local.ModelDownload(folder, files, f"http://localhost:{server.server_port}/")
        download.start()
        download.thread.join(20)
        status = download.status()
        self.assertEqual((folder / "a.gguf").read_bytes(), data)
        self.assertEqual(ranges, ["bytes=300-", None])
        self.assertIn("damaged", status["error"])
        self.assertFalse((folder / "b.gguf").exists() or (folder / "b.gguf.part").exists())
        self.assertTrue(status["missing"])

    def test_hub_groups_parts_and_rejects_unsafe_names(self):
        def reply(paths):
            items = [{"type": "file", "path": p, "size": 10} for p in paths]
            return mock.Mock(json=lambda: items, links={})

        names = ["m-00002-of-00002.gguf", "m-00001-of-00002.gguf", "mmproj-f16.gguf", "README.md"]
        hubs = hub.Hub(self.config)
        with mock.patch.object(hub, "_get", return_value=reply(names)):
            entries = hubs.files("who/repo")
        self.assertEqual([(e["name"], e["size"], e["usable"]) for e in entries][0], ("m.gguf", 20, True))
        for bad in ("../x.gguf", "/x.gguf", "C:/x.gguf", "a\\b.gguf"):
            with mock.patch.object(hub, "_get", return_value=reply([bad])), self.assertRaises(ValueError):
                hubs.listing("who/repo")
        with self.assertRaises(ValueError):
            hubs.listing("../..")

    def test_downloaded_model_is_served_and_unloaded(self):
        app = App(self.config)
        folder = app.hub.repo_folder("who/repo")
        folder.mkdir(parents=True)
        for name in ("m.gguf", "mmproj-f16.gguf"):
            (folder / name).write_bytes(b"x")
        app.action("/api/hub/use", {"repo": "who/repo", "name": "m.gguf"})
        fake = FakeModel()
        self.addCleanup(fake.close)
        fake.openai("Hi")
        app.llama.url = mock.Mock(return_value=fake.url + "/v1")
        app.agent.run("hello", [], lambda event: None, None)
        self.assertEqual(app.agent.messages[-1]["content"], "Hi")
        self.assertEqual(app.llama.url.call_args[0][:2],
                         ("hf/who--repo/m.gguf", "hf/who--repo/mmproj-f16.gguf"))
        edited = {**self.config.profile(), "context": 8192, "local": None}
        self.config.save_profile(edited, edited["name"])
        self.assertTrue(self.config.profile()["local"])
        app.llama.process = mock.Mock(poll=lambda: None)
        self.assertEqual(app.loaded(), ["chat model"])
        app.action("/api/unload", {})
        self.assertEqual(app.loaded(), [])

    def test_camera_turned_on_for_one_picture_is_turned_off(self):
        eyes = vision.Vision(self.config)
        calls = []

        def start(source):
            calls.append(source)
            eyes.frame = mock.Mock()

        eyes.start, eyes.stop = start, lambda: calls.append("stop")
        with mock.patch("argos.vision.encode", return_value="jpeg"):
            images = eyes.look(sees=True, cancel=mock.Mock(is_set=lambda: False))[1]
        self.assertEqual((images, calls), (["jpeg"], ["0", "stop"]))

    def test_screen_asks_and_lets_the_model_pick_a_monitor(self):
        found = [(0, 0, 1920, 1080), (-1280, 0, 0, 720)]
        box = Toolbox(self.work, self.config.home, self.skills, sees=True)
        self.assertTrue(box.needs_permission("screen", {}))
        with mock.patch.object(screen, "monitors", return_value=found), \
                mock.patch.object(screen, "grab") as grab, mock.patch.object(screen, "encode", return_value="jpeg"):
            text, images = box.run("screen", {"monitor": 2})
            self.assertEqual(grab.call_args[0], (2, found))
            with self.assertRaises(ToolError):
                box.run("screen", {"monitor": 3})
        self.assertIn("2: 1280x720 at (-1280, 0)", text)
        self.assertEqual(images, ["jpeg"])


@unittest.skipUnless(os.name == "nt", "Windows")
class Desktop(Base):
    KEY = r"Software\ArgosTest"  # never the real Run key

    def test_autostart_round_trip(self):
        import winreg

        self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, self.KEY)
        desktop.set_autostart(True, self.KEY)
        self.assertTrue(desktop.autostart_enabled(self.KEY))
        self.assertIn("pythonw.exe", desktop.autostart_command())
        desktop.set_autostart(False, self.KEY)
        desktop.set_autostart(False, self.KEY)
        self.assertFalse(desktop.autostart_enabled(self.KEY))

    def test_shortcut_is_created(self):
        self.assertTrue(Path(desktop.create_shortcut(self.work)).is_file())


if __name__ == "__main__":
    unittest.main()
