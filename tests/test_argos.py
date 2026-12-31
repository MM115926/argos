"""python -m unittest discover -s tests   (no GPU or models needed)"""
import contextlib
import base64
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from datetime import datetime
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from argos import memory, applog, control, desktop, documents, hub, local, mcp, providers, sandbox, screen, schedule, skills, spending, uia, vision
from argos import codemap, commands, hooks, redact, remote, web_tools
import requests
from argos import agent as agent_module
from argos.agent import Agent, fit
from argos.browser import Browser, BrowserError
from argos.config import Config, seal, unseal
from argos.tools import KILLS_BROWSERS, rule_allows, rule_for
from argos.eyes import Eyes, Worker
from argos.phrases import Phrases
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


def no_waiting():
    """The time module without its sleep, for one module: replaced in the whole process, the threads of Argos would spin."""
    return SimpleNamespace(**{**vars(time), "sleep": lambda seconds: None})


class Base(unittest.TestCase):
    def setUp(self):
        from PIL import Image

        screen = mock.patch("argos.screen._take", return_value=Image.new("RGB", (80, 60)))  # the real one may be locked
        screen.start()
        self.addCleanup(screen.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name).resolve()
        self.work = root / "project"
        self.work.mkdir()
        self.config = Config(root / "home")
        self.config.data["workspace"] = str(self.work)
        self.skills = skills.Skills(self.config.home / "skills")
        self.box = Toolbox(self.work, self.config.home, self.skills)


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
        self.assertIn("in the background", slow)
        self.box.run("process", {"id": 1, "action": "stop"})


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
        body = {"keep_running": True, "animations": "nope", "step_limit": "-3", "reactivity": 250}
        self.assertEqual(self.request("POST", "/api/app-settings", body, self.auth())[0], 200)
        app = self.config.data["app"]
        self.assertEqual((app["keep_running"], app["animations"], app["step_limit"], app["reactivity"]), (True, "full", 0, 100))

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
        self.assertEqual(sum(status["history"]), 700 + len(data))  # what crossed the network: the resumed rest of a, all of b
        self.assertEqual([(f["name"], f["state"], f["done"]) for f in status["files"]],
                         [("a.gguf", "done", len(data)), ("b.gguf", "waiting", 0)])
        # Weights come from several sites: one address per file, subfolders included
        address = {"ocr/c.bin": f"http://localhost:{server.server_port}/elsewhere"}
        other = local.ModelDownload(folder, {"ocr/c.bin": (len(data), None)}, address)
        other.start()
        other.thread.join(20)
        self.assertEqual((folder / "ocr" / "c.bin").read_bytes(), data)

    def test_download_reports_speed_eta_and_file_state_while_running(self):
        piece = b"x" * (1 << 18)

        class Slow(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(4 * len(piece)))
                self.end_headers()
                try:
                    for _ in range(4):
                        self.wfile.write(piece)
                        self.wfile.flush()
                        time.sleep(0.7)
                except OSError:
                    pass

        server = ThreadingHTTPServer(("localhost", 0), Slow)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        folder = self.config.home / "slow"
        download = local.ModelDownload(folder, {"m.gguf": (4 * len(piece), None)}, f"http://localhost:{server.server_port}/")
        download.start()
        self.addCleanup(download.cancel.set)
        status = {}
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not status.get("speed"):
            time.sleep(0.2)
            status = download.status()
        self.assertGreater(status["speed"], 0)
        self.assertIsNotNone(status["eta"])
        self.assertEqual([f["state"] for f in status["files"]], ["downloading"])
        download.thread.join(20)
        status = download.status()
        self.assertEqual((status["speed"], status["eta"], status["running"]), (0.0, None, False))
        self.assertGreater(status["average"], 0)
        self.assertGreaterEqual(status["peak"], 1 << 18)
        self.assertEqual(status["files"][0]["state"], "done")

    def test_a_downloaded_gguf_joins_the_model_list_by_itself(self):
        hubs = hub.Hub(self.config)
        folder = hubs.repo_folder("who/repo")
        folder.mkdir(parents=True)
        (folder / "m-Q4_K_M.gguf").write_bytes(b"x")
        (folder / "mmproj-f16.gguf").write_bytes(b"x")
        job = local.ModelDownload(folder, {}, "http://localhost:1/")
        job.repo, job.name = "who/repo", "m-Q4_K_M.gguf"
        hubs._offer(job)
        added = [p for p in self.config.data["profiles"] if p.get("local")]
        self.assertEqual([p["name"] for p in added], ["m-Q4_K_M (this PC)"])
        self.assertTrue(added[0]["vision"])
        self.assertNotEqual(self.config.data["active"], "m-Q4_K_M (this PC)")  # it is offered, not forced on
        hubs._offer(job)  # twice must not duplicate or reset it
        self.assertEqual(len([p for p in self.config.data["profiles"] if p.get("local")]), 1)
        whole = local.ModelDownload(folder, {}, "http://localhost:1/")
        whole.repo, whole.name = "who/repo", ""
        before = len(self.config.data["profiles"])
        hubs._offer(whole)
        self.assertEqual(len(self.config.data["profiles"]), before)

    def test_hub_status_lists_the_queue_and_what_ended(self):
        hubs = hub.Hub(self.config)
        idle = hubs.status()
        self.assertEqual((idle["running"], idle["jobs"], idle["recent"], idle["files"]), (False, [], [], []))
        folder = self.config.home / "queued"
        job = local.ModelDownload(folder, {"a.gguf": (10, None)}, "http://localhost:1/")
        job.label = "who/repo: a.gguf"
        hubs.queue.append(job)
        self.assertEqual(hubs.status()["jobs"], [{"label": "who/repo: a.gguf", "total": 10, "state": "waiting"}])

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

    def test_hub_orders_files_by_quantization_and_counts_parameters(self):
        names = ["m-Q8_0.gguf", "m-IQ4_XS.gguf", "m-Q4_K_M.gguf", "m-Q2_K.gguf", "m-f16.gguf", "m-Q4_0.gguf",
                 "mmproj-F16.gguf", "README.md"]
        items = [{"type": "file", "path": p, "size": 10} for p in names]
        hubs = hub.Hub(self.config)
        with mock.patch.object(hub, "_get", return_value=mock.Mock(json=lambda: items, links={})):
            entries = hubs.files("who/repo")
        self.assertEqual([e["quant"] for e in entries if e["usable"]],
                         ["Q2_K", "IQ4_XS", "Q4_0", "Q4_K_M", "Q8_0", "F16"])
        self.assertEqual(hub.quant("Qwen3-8B-UD-Q5_K_XL.gguf"), "Q5_K_XL")
        self.assertEqual(hub.quant("Qwen3-8B.gguf"), "")
        self.assertEqual([hub.count(n) for n in (7615616512, 70553706496, 135e6, 0, None)],
                         ["7.6B", "70.6B", "135M", "", ""])
        with mock.patch.object(hub, "_get", return_value=mock.Mock(json=lambda: {"gguf": {"total": 8190735360}})):
            self.assertEqual(hubs.parameters("who/repo"), "8.2B")
            self.assertEqual(hubs.parameters("who/Qwen3-8B-GGUF"), "8.2B")  # near what the name says
            self.assertEqual(hubs.parameters("who/Big-35B-A3B-GGUF"), "35B")  # far from it
        self.assertEqual(hub._params({"gguf": {"total": 27_000_000}}, "x/Big-35B-A3B"), "35B")
        self.assertEqual(hub._params({}, "x/SmolLM-135M"), "135M")
        self.assertEqual(hub._params({"gguf": {"total": 7615616512}}, "Qwen/Qwen2.5-7B-Instruct"), "7.6B")
        with mock.patch.object(hub, "_get", side_effect=requests.ConnectionError()):
            self.assertEqual(hubs.parameters("who/repo"), "")

    def test_hub_filters_by_size_shows_active_parameters_and_the_model_card(self):
        sent = {}
        listed = [{"id": "a/Big-70B-A3B-GGUF", "gguf": {"total": 70e9}}, {"id": "a/Mid-7B-GGUF", "gguf": {"total": 7.6e9}},
                  {"id": "a/Tiny-GGUF", "gguf": {"total": 1.5e9}}, {"id": "a/Unknown-GGUF"}]

        def reply(url, params=None, token=""):
            sent.update(params=params, url=url)
            return mock.Mock(json=lambda: listed, content=b"---\nlicense: mit\n---\n# Title\n\n<div align=center>\n"
                             b"![logo](a.png)\n</div>\nSee [the paper](http://x.example) and `code`.\n\n"
                             b"<ul style=\"margin: 0;\"><li>item</li></ul>\n```\n<b>kept</b> [a](b)\n```\n", links={})

        with mock.patch.object(hub, "_get", side_effect=reply):
            self.assertEqual([m["id"] for m in hub.search("x", size="s8")], ["a/Mid-7B-GGUF"])
            self.assertEqual([m["id"] for m in hub.search("x", size="s3")], ["a/Tiny-GGUF"])
            self.assertEqual([m["id"] for m in hub.search("x", size="big")], ["a/Big-70B-A3B-GGUF"])
            self.assertIn(("limit", 100), sent["params"])  # candidates are filtered here, so ask for more
            self.assertEqual(len(hub.search("x", size="nonsense")), 4)
            self.assertIn(("limit", 40), sent["params"])
            card = hub.Hub(self.config).readme("who/repo")
        self.assertEqual(card.split("\n")[0], "# Title")
        self.assertNotIn("license", card)
        self.assertNotIn("<div", card)
        self.assertIn("item", card)
        self.assertNotIn("<li", card)
        self.assertIn("See the paper and `code`.", card)
        self.assertIn("<b>kept</b> [a](b)", card)  # a code block is left as it is
        missing = requests.HTTPError(response=mock.Mock(status_code=404))
        with mock.patch.object(hub, "_get", side_effect=missing):
            self.assertEqual(hub.Hub(self.config).readme("who/repo"), "")
        self.assertEqual([hub.active(n) for n in ("Qwen4-35B-A3B-GGUF", "x/gemma-4-26B-A4B-it", "Qwen3-8B", "Llama-3.1-A")],
                         ["3B", "4B", "", ""])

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
        calls = []

        def call(method, settings, *args, start=True):
            calls.append(method)
            if method == "status":
                return {"running": False, "error": "", "phone_url": ""}
            return "frame" if method == "frame" else None

        worker = mock.Mock(call=call, error="")
        eyes = vision.Vision(self.config, worker)
        with mock.patch("argos.vision.encode", return_value="jpeg"):
            images = eyes.look(sees=True, cancel=mock.Mock(is_set=lambda: False))[1]
        self.assertEqual(images, ["jpeg"])
        self.assertLess(calls.index("start"), calls.index("stop"))
        worker.close.assert_called_once_with(idle_only=True)

    def test_vision_runs_in_a_process_that_ends_with_the_camera(self):
        try:
            import cv2
            import numpy
        except ImportError:
            self.skipTest("OpenCV is not installed")
        (self.work / "fake_detector.py").write_text(
            "import cv2\n"
            "MODELS = ['yolo']\n"
            "class Detector:\n"
            "    def __init__(self, *args): pass\n"
            "    def __call__(self, frame, confidence): return [(1, 1, 5, 5, 0.9, 'person')]\n"
            "def color_for(label): return (0, 255, 0)\n"
            "def put_text(*args): pass\n"
            "def open_source(source):\n"
            "    image = cv2.imread(source)\n"
            "    return lambda: image\n", encoding="utf-8")
        cv2.imwrite(str(self.work / "scene.png"), numpy.zeros((32, 32, 3), numpy.uint8))
        self.config.data["vision"].update(detector="yolo", ocr=False, describe=False)
        sys.path.insert(0, str(self.work))  # the new process inherits it
        self.addCleanup(sys.path.remove, str(self.work))
        eyes = vision.Vision(self.config, Worker(self.config.home, "fake_detector"))
        self.addCleanup(eyes.worker.close)
        self.assertFalse(eyes.running)
        self.assertIsNone(eyes.jpeg)
        self.assertFalse(eyes.worker.alive)  # asking must not start it
        eyes.start(str(self.work / "scene.png"))
        deadline = time.monotonic() + 30
        while not eyes.status()["labels"] and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(eyes.status()["labels"], {"person": 1}, eyes.error)
        self.assertEqual(eyes.frame.shape, (32, 32, 3))
        self.assertEqual(eyes.loaded(), ["detectors"])
        self.assertIn("person", eyes.analyze(numpy.zeros((8, 8, 3), numpy.uint8)))
        process = eyes.worker.process
        eyes.stop()
        self.assertFalse(process.is_alive())
        self.assertEqual((eyes.running, eyes.loaded(), eyes.error), (False, [], ""))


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


MCP_SERVER = r"""
import json, sys
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    method = message["method"]
    result = {}
    if method == "tools/list":
        result = {"tools": [{"name": "echo", "description": "d", "inputSchema": {"type": "object"}}]}
    elif method == "tools/call":
        result = {"content": [{"type": "text", "text": "echo " + message["params"]["arguments"]["text"]}]}
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
"""


class Extras(Base):
    def test_office_documents_become_text(self):
        def pack(files):
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as archive:
                for name, xml in files.items():
                    archive.writestr(name, xml)
            return out.getvalue()

        word = pack({"word/document.xml": "<d><p><t>Hello </t><t>Word</t></p><p><t>two</t></p></d>"})
        self.assertEqual(documents.extract("a.docx", word), "Hello Word\ntwo")
        excel = pack({"xl/sharedStrings.xml": "<s><si><t>name</t></si></s>", "xl/worksheets/sheet1.xml":
                      '<w><row><c r="A1" t="s"><v>0</v></c><c r="B1"><v>5</v></c></row></w>'})
        self.assertIn("A1=name  B1=5", documents.extract("a.xlsx", excel))
        with self.assertRaises(ValueError):
            documents.extract("a.docx", b"not a zip")

    def test_pdf_becomes_text(self):
        try:
            import pypdf  # noqa: F401
        except ImportError:
            self.skipTest("pypdf is not installed")
        content = b"BT /F1 12 Tf 10 100 Td (Hello from a PDF) Tj ET"
        objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
                   b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]/Contents 4 0 R"
                   b"/Resources<</Font<</F1 5 0 R>>>>>>",
                   b"<</Length %d>>stream\n%s\nendstream" % (len(content), content),
                   b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
        data, offsets = bytearray(b"%PDF-1.4\n"), []
        for number, body in enumerate(objects, 1):
            offsets.append(len(data))
            data += b"%d 0 obj%s endobj\n" % (number, body)
        start = len(data)
        data += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
        data += b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % start
        self.assertIn("Hello from a PDF", documents.extract("a.pdf", bytes(data)))

    def test_addresses_of_this_pc_are_refused(self):
        with self.assertRaises(ValueError):
            web_tools.public_url("file:///c:/x")
        for address in ("127.0.0.1", "192.168.1.1", "::1"):
            with mock.patch("socket.getaddrinfo", return_value=[(0, 0, 0, "", (address, 80))]), \
                    self.assertRaises(ValueError):
                web_tools.public_url("http://innocent.example/x")

    def test_control_maps_screenshot_points_and_spares_argos(self):
        found = [(0, 0, 3840, 2160), (-1280, 0, 0, 720)]
        self.assertEqual(control.real_point(found, 1, 960, 540), (1920, 1080))
        self.assertEqual(control.real_point(found, 2, 10, 10), (-1270, 10))
        with self.assertRaises(ValueError):
            control.real_point(found, 2, 1500, 10)
        self.assertTrue(control.is_own_window("Argos"))
        self.assertFalse(control.is_own_window("main.py - Argos - Visual Studio Code"))
        self.assertEqual(control.parse_keys("ctrl+s"), [0x11, ord("S")])

    def test_mcp_tool_is_listed_and_called(self):
        script = Path(self.temp.name) / "server.py"
        script.write_text(MCP_SERVER)
        (self.config.home / "mcp.json").write_text(json.dumps(
            {"mcpServers": {"fake": {"command": sys.executable, "args": [str(script)]}}}))
        manager = mcp.Manager(self.config.home)
        self.addCleanup(manager.stop)
        self.assertEqual([t["name"] for t in manager.specs()], ["mcp__fake__echo"])
        self.assertEqual(manager.call("mcp__fake__echo", {"text": "hi"})[0], "echo hi")
        self.assertTrue(self.box.needs_permission("mcp__fake__echo", {}))

    @unittest.skipUnless(os.name == "nt", "PowerShell")
    def test_undo_reverts_what_a_command_did(self):
        (self.work / "keep.txt").write_text("before")
        (self.work / "gone.txt").write_text("here")
        out = self.box.run("run_command", {"command": "Set-Content keep.txt after; Remove-Item gone.txt; "
                                                      "Set-Content new.txt x"})[0]
        self.assertIn("3 file(s) changed", out)
        self.box.backups.undo()
        self.assertEqual((self.work / "keep.txt").read_text(), "before")
        self.assertEqual((self.work / "gone.txt").read_text(), "here")
        self.assertFalse((self.work / "new.txt").exists())

    @unittest.skipUnless(os.name == "nt", "PowerShell")
    def test_background_command_can_be_read_and_stopped(self):
        self.addCleanup(lambda: self.box.run("process", {"id": 1, "action": "stop"}))
        self.box.run("run_command", {"command": "Write-Output started; Start-Sleep 60", "background": True})
        seen = ""
        for _ in range(100):
            seen += self.box.run("process", {"id": 1, "action": "output"})[0]
            if "started" in seen:
                break
            time.sleep(0.2)
        self.assertIn("started", seen)
        self.assertIn("exit code", self.box.run("process", {"id": 1, "action": "stop"})[0])

    @unittest.skipUnless(os.name == "nt", "AppContainer")
    def test_sandbox_cannot_read_or_write_outside(self):
        outside = Path(self.temp.name) / "secret.txt"
        outside.write_text("TOPSECRET")
        box = Toolbox(self.work, self.config.home, self.skills, sandboxed=True)
        self.addCleanup(sandbox.close_folder, self.work)
        command = (f"Set-Content inside.txt ok; Get-Content inside.txt; "
                   f"try {{ Get-Content '{outside}' -ErrorAction Stop }} catch {{ 'no read' }}; "
                   f"try {{ Set-Content '{outside}' changed -ErrorAction Stop }} catch {{ 'no write' }}")
        out = box.run("run_command", {"command": command})[0]
        self.assertIn("ok", out)
        self.assertIn("no read", out)
        self.assertIn("no write", out)
        self.assertEqual(outside.read_text(), "TOPSECRET")
        for name, args in (("read_file", {"path": str(outside)}), ("web_fetch", {"url": "https://example.com"})):
            with self.assertRaises(ToolError):
                box.run(name, args)

    def test_sandbox_refuses_folders_that_would_let_it_out(self):
        for folder in (Path.home(), self.config.home, Path(self.temp.name), Path(__file__).parent.parent):
            with self.assertRaises(ValueError):
                sandbox.refuse_broad(folder, [self.config.home])

    @unittest.skipUnless(os.name == "nt", "junctions")
    def test_undo_does_not_write_through_a_link(self):
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        inside = self.work / "sub"
        inside.mkdir()
        self.box.backups.save_group([(inside / "a.txt", b"old")])
        inside.rmdir()
        subprocess.run(["cmd", "/c", "mklink", "/J", str(inside), str(outside)], check=True, capture_output=True)
        self.box.backups.undo()
        self.assertFalse((outside / "a.txt").exists())
        inside.rmdir()

    def test_helper_agent_returns_only_its_conclusion(self):
        fake = FakeModel()
        self.addCleanup(fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 8000})
        self.config.data["active"] = "fake"
        fake.openai(calls=[("task", {"prompt": "find it"})])
        fake.openai("Found: 42")
        fake.openai("The answer is 42")
        agent = Agent(self.config, self.skills)
        agent.run("search", [], lambda event: None, None)
        self.assertEqual(agent.messages[2]["content"], "Found: 42")
        self.assertEqual(agent.messages[-1]["content"], "The answer is 42")
        self.assertNotIn("task", [t["function"]["name"] for t in fake.requests[1][2]["tools"]])

    def test_old_messages_are_summarized_when_the_context_is_full(self):
        fake = FakeModel()
        self.addCleanup(fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 8000})
        self.config.data["active"] = "fake"
        agent = Agent(self.config, self.skills)
        for n in range(8):
            agent.messages += [{"role": "user", "content": f"u{n} " + "z" * 3000},
                               {"role": "assistant", "content": "a" * 3000, "tool_calls": []}]
        fake.openai("SUMMARY OF IT")
        fake.openai("Done")
        agent.run("next", [], lambda event: None, None)
        self.assertIn("SUMMARY OF IT", json.dumps(fake.requests[1][2]["messages"]))
        self.assertEqual(len(agent.messages), 18)

    def test_tool_calls_and_images_are_streamed_to_the_interface(self):
        fake = FakeModel()
        self.addCleanup(fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 8000})
        self.config.data["active"] = "fake"
        fake.openai(calls=[("write_file", {"path": "a.txt", "content": "x" * 1000})])
        fake.openai("Done")
        events = []
        Agent(self.config, self.skills).run("write", [], events.append, lambda *a: "allow")
        written = "".join(e["text"]["delta"] for e in events if e["type"] == "call")
        self.assertEqual(json.loads(written)["content"], "x" * 1000)
        shown = next(e for e in events if e["type"] == "tool")
        self.assertEqual(len(shown["args"]["content"]), 1000)
        self.assertEqual(next(e for e in events if e["type"] == "tool_result")["images"], [])

    def test_speed_is_always_reported(self):
        with mock.patch("time.monotonic", side_effect=[9.0, 10.0, 10.2, 11.0, 12.0]):
            speed = agent_module._Speed()
            self.assertIsNone(speed.add("abc" * 10))
            self.assertIsNone(speed.add("abc" * 10))
            self.assertEqual(speed.add("abc" * 10), 30.0)
            self.assertEqual(speed.final(100), (50.0, True))
        self.assertEqual(speed.final(100, 42.04), (42.0, True))
        with mock.patch("time.monotonic", side_effect=[0.0, 1.0, 2.0]):
            instant = agent_module._Speed()
            instant.add("abc")  # one single piece: only the whole request can be timed
            self.assertEqual(instant.final(20), (10.0, False))

    def test_context_is_read_from_the_server(self):
        def server(replies):
            def request(method, url, **kwargs):
                path = url.split("8088", 1)[1].split("?")[0]
                if path not in replies:
                    raise requests.ConnectionError(path)
                return mock.Mock(json=lambda: replies[path], raise_for_status=lambda: None)
            return mock.patch("requests.request", side_effect=request)

        profile = {"type": "openai", "url": "http://localhost:8088/v1", "model": "m", "context": 8192}
        with server({"/props": {"default_generation_settings": {"n_ctx": 16384}}}):
            self.assertEqual(providers.context_size(profile), 16384)
        loaded = {"data": [{"id": "m", "loaded_context_length": 4096, "max_context_length": 262144}]}
        with server({"/api/v0/models": loaded}):
            self.assertEqual(providers.context_size(profile), 4096)
        with server({"/v1/models": {"data": [{"id": "m", "max_model_len": 65536}]}}):
            self.assertEqual(providers.context_size(profile), 65536)
        with server({"/api/show": {"model_info": {"qwen.context_length": 262144}}}):
            self.assertEqual(providers.context_size({**profile, "type": "ollama"}), 32768)
            self.assertEqual(providers.context_size({**profile, "type": "ollama", "context": 65536}), 65536)
        with server({}):
            self.assertIsNone(providers.context_size(profile))

    def test_context_is_adopted_once_the_model_is_loaded(self):
        fake = FakeModel()
        self.addCleanup(fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 8000})
        self.config.data["active"] = "fake"
        fake.openai("Done")
        events = []
        with mock.patch.object(providers, "context_size", side_effect=[None, 16384]):
            Agent(self.config, self.skills).run("hi", [], events.append, None)
        self.assertEqual(self.config.profile("fake")["context"], 16384)
        self.assertEqual(next(e for e in events if e["type"] == "usage")["context"], 16384)

    def test_search_takes_the_results_and_falls_back(self):
        yahoo = (b'<div class="compTitle"><a href="https://ad.example"><h3>Advert</h3></a></div>'
                 b'<div class="dd algo"><div class="compTitle"><a href="https://r.example/RU=https%3a%2f%2fa.example/RK=0">'
                 b'<span>a.example</span><h3><span>One</span></h3></a></div><div class="compText"><p>first</p></div></div>')
        with mock.patch.object(web_tools, "_get", return_value=(None, yahoo)):
            self.assertEqual(web_tools.search("x"), "One\nhttps://a.example\nfirst")
        page = b'<a class="result__a" href="https://b.example">Two</a>'
        with mock.patch.object(web_tools, "_get", side_effect=[(None, b"<html>"), (None, page)]):
            self.assertIn("https://b.example", web_tools.search("x"))

    def test_search_asks_the_hidden_browser_first(self):
        def hidden(query):
            return [{"title": "Seen", "url": "https://h.example", "snippet": query}]

        def broken(query):
            raise ValueError("no browser")

        with mock.patch.object(web_tools, "_get", side_effect=AssertionError("not needed")):
            self.assertEqual(web_tools.search("x", hidden), "Seen\nhttps://h.example\nx")
        page = b'<a class="result__a" href="https://b.example">Two</a>'
        with mock.patch.object(web_tools, "_get", side_effect=[(None, b"<html>"), (None, page)]):
            self.assertIn("https://b.example", web_tools.search("x", broken))

    def test_the_context_stays_under_the_maximum_the_user_sets(self):
        model = {"name": "big", "type": "anthropic", "url": "https://api.anthropic.com", "context": 1000000}
        self.config.save_profile({**model, "max_context": "50000"})
        self.assertEqual(self.config.profile("big")["context"], 50000)
        self.config.set_context("big", 1000000)
        self.assertEqual(self.config.profile("big")["context"], 50000)
        self.config.save_profile(model)  # saved by something that does not know of the maximum
        self.assertEqual(self.config.profile("big")["max_context"], 50000)
        self.config.save_profile({**model, "max_context": ""})
        self.config.set_context("big", 1000000)
        self.assertEqual(self.config.profile("big")["context"], 1000000)

    def test_search_drops_what_has_little_to_do_with_the_query(self):
        rss = (b"<rss><channel><item><title>Llama</title><link>https://zoo.example</link>"
               b"<description>an animal</description></item><item><title>llama tool calling</title>"
               b"<link>https://a.example</link><description>jinja</description></item></channel></rss>")
        with mock.patch.object(web_tools, "_get", side_effect=[(None, b""), (None, b""), (None, rss)]):
            found = web_tools.search("llama jinja tool calling")
        self.assertIn("https://a.example", found)
        self.assertNotIn("zoo.example", found)

    def test_a_cut_off_reply_is_continued(self):
        fake = FakeModel()
        self.addCleanup(fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 16384})
        self.config.data["active"] = "fake"
        cut = {"choices": [{"delta": {"content": "first half"}, "finish_reason": "length"}]}
        fake.replies.append((200, sse(cut)))
        fake.openai(" second half")
        agent = Agent(self.config, self.skills)
        agent.run("write", [], lambda event: None, None)
        self.assertEqual([m["content"] for m in agent.messages if m["role"] == "assistant"],
                         ["first half", "second half"])
        stats = agent.messages[-1]["stats"]
        self.assertGreater(stats["output"], 0)
        self.assertFalse(stats["exact"])  # this server reports no usage
        self.assertGreater(fake.requests[0][2]["max_tokens"], 16384 // 4)

    def test_claude_gets_the_whole_output_of_its_model(self):
        def limit(model, url="https://api.anthropic.com", kind="anthropic"):
            return agent_module.output_limit({"type": kind, "url": url, "model": model}, 16000)

        self.assertEqual(limit("claude-haiku-5-5"), 128000)
        self.assertEqual(limit("claude-opus-4-6"), 128000)
        self.assertEqual(limit("claude-haiku-4-5-20251001"), 64000)
        self.assertEqual(limit("claude-haiku-5-5", url="http://127.0.0.1:8000"), 16000)
        self.assertEqual(limit("gpt", url="https://api.openai.com/v1", kind="openai"), 16000)

    def test_a_request_refused_as_too_long_is_made_to_fit(self):
        message = ("request exceeds the context window: prompt (12552 tokens) + max tokens (4096) "
                   "exceeds the context (16384); requests are never truncated")
        self.assertEqual(agent_module.overflow(message), (12552, 16384))
        self.assertIsNone(agent_module.overflow("invalid API key"))
        fake = FakeModel()
        self.addCleanup(fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 32768})
        self.config.data["active"] = "fake"
        fake.replies.append((400, json.dumps({"error": {"message": message}})))
        fake.openai("Done")
        agent = Agent(self.config, self.skills)
        agent.run("hi " * 3000, [], lambda event: None, None)
        self.assertEqual(agent.messages[-1]["content"], "Done")
        self.assertEqual(self.config.profile("fake")["context"], 16384)
        second = fake.requests[1][2]["max_tokens"]
        self.assertLess(second + 12552, 16384)

    def test_a_call_written_while_reasoning_runs_and_is_shown(self):
        fake = FakeModel()
        self.addCleanup(fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 16384,
                                  "tools": "text"})
        self.config.data["active"] = "fake"
        call = json.dumps({"name": "write_file", "arguments": {"path": "r.txt", "content": "from reasoning"}})
        text = f"<tool_call>{call}</tool_call>"
        fake.replies.append((200, sse(*[{"choices": [{"delta": {"reasoning_content": text[i:i + 7]}}]}
                                        for i in range(0, len(text), 7)])))
        fake.openai("Done")
        events = []
        Agent(self.config, self.skills).run("write", [], events.append, lambda *a: "allow")
        self.assertEqual((self.work / "r.txt").read_text(), "from reasoning")
        written = "".join(e["text"]["delta"] for e in events if e["type"] == "call")
        self.assertEqual(written, call)
        self.assertNotIn("tool_call", "".join(e["text"] for e in events if e["type"] == "thinking"))

    def test_a_cut_off_text_call_is_asked_in_pieces(self):
        fake = FakeModel()
        self.addCleanup(fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 16384,
                                  "tools": "text"})
        self.config.data["active"] = "fake"
        half = '<tool_call>{"name": "write_file", "arguments": {"path": "a", "content": "xxxx'
        fake.replies.append((200, sse({"choices": [{"delta": {"content": half}, "finish_reason": "length"}]})))
        fake.openai("Done")
        agent = Agent(self.config, self.skills)
        agent.run("write", [], lambda event: None, None)
        sent = fake.requests[1][2]["messages"]
        self.assertIn("smaller pieces", sent[-1]["content"])
        self.assertNotIn("xxxx", json.dumps(sent))

    def test_one_long_turn_is_made_to_fit(self):
        messages = [{"role": "user", "content": "build the game"}]
        for n in range(32):
            call = {"id": f"c{n}", "name": "write_file", "args": {"path": f"{n}.js", "content": "x" * 3000}}
            messages += [{"role": "assistant", "content": "", "tool_calls": [call]},
                         {"role": "tool", "id": f"c{n}", "name": "write_file", "content": "Wrote it " * 100}]
        history, dropped = agent_module.fit(messages, 3000)
        self.assertLessEqual(sum(agent_module.size(m) for m in history), 3000)
        self.assertTrue(dropped)
        self.assertIn("build the game", history[0]["content"])
        asked = [c["id"] for m in history for c in m.get("tool_calls") or []]
        self.assertEqual(asked, [m["id"] for m in history if m["role"] == "tool"])
        self.assertEqual(asked[-1], "c31")
        self.assertEqual(len(messages[1]["tool_calls"][0]["args"]["content"]), 3000)

    def test_opening_an_image_does_not_load_the_detectors(self):
        code = ("import sys, base64, numpy; sys.path.insert(0, '.'); from argos import vision; "
                "vision.decode(vision.encode(numpy.zeros((8, 8, 3), numpy.uint8))); "
                "print('torch' in sys.modules, 'detector' in sys.modules)")
        try:
            import cv2  # noqa: F401
        except ImportError:
            self.skipTest("OpenCV is not installed")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             cwd=Path(__file__).parent.parent)
        self.assertEqual(out.stdout.strip(), "False False", out.stderr)

    def test_a_long_task_has_no_step_limit(self):
        fake = FakeModel()
        self.addCleanup(fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 16384,
                                  "tools": "native"})
        self.config.data["active"] = "fake"
        for _ in range(60):
            fake.openai(calls=[("list_dir", {})])
        fake.openai("Done")
        events = []
        agent = Agent(self.config, self.skills)
        agent.run("look around", [], events.append, lambda *a: "allow")
        self.assertEqual(agent.messages[-1]["content"], "Done")
        self.assertEqual(sum(e["type"] == "tool_result" and e["ok"] for e in events), 60)

        self.config.data["app"]["step_limit"] = 2
        for _ in range(2):
            fake.openai(calls=[("list_dir", {})])
        events.clear()
        agent.run("again", [], events.append, lambda *a: "allow")
        self.assertIn("Paused after 2 steps", json.dumps(events))

    def test_context_of_a_server_that_does_not_know_its_model_names(self):
        def request(method, url, **kwargs):
            if "/props" not in url or "model=" in url:
                raise requests.HTTPError("model not found")
            answer = {"default_generation_settings": {"n_ctx": 32768}}
            return mock.Mock(json=lambda: answer, raise_for_status=lambda: None)

        profile = {"type": "openai", "url": "http://localhost:8088/v1", "model": "qwen4-35b", "context": 16384}
        with mock.patch("requests.request", side_effect=request):
            self.assertEqual(providers.context_size(profile), 32768)

    def test_a_context_changed_during_a_task_applies_to_the_next_step(self):
        fake = FakeModel()
        self.addCleanup(fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 16384,
                                  "tools": "native"})
        self.config.data["active"] = "fake"
        fake.openai(calls=[("list_dir", {})])
        fake.openai("Done")
        shown = []

        def emit(event):
            if event["type"] == "usage":
                shown.append(event["context"])
            elif event["type"] == "tool_result":
                self.config.set_context("fake", 32768)

        Agent(self.config, self.skills).run("look", [], emit, lambda *a: "allow")
        self.assertEqual(shown, [16384, 32768])

    def test_a_message_sent_during_a_reply_interrupts_it(self):
        fake = FakeModel()
        self.addCleanup(fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 16384})
        self.config.data["active"] = "fake"
        fake.replies.append((200, sse(*[{"choices": [{"delta": {"content": f"part{i} "}}]} for i in range(20)])))
        fake.openai("Changed course")
        events = []
        agent = Agent(self.config, self.skills)

        def emit(event):
            events.append(event)
            if event["type"] == "text" and len(fake.requests) == 1 and not agent.steering:
                agent.steering.append(("m1", "do it in blue", []))

        agent.run("paint", [], emit, None)
        self.assertEqual([m["role"] for m in agent.messages], ["user", "assistant", "user", "assistant"])
        self.assertNotIn("part19", agent.messages[1]["content"])
        self.assertEqual(agent.messages[2]["content"], "do it in blue")
        self.assertEqual(agent.messages[3]["content"], "Changed course")
        self.assertIn({"type": "steered", "id": "m1", "text": "do it in blue"}, events)

    def test_trimming_keeps_the_request_and_what_was_added(self):
        messages = [{"role": "user", "content": "build the game"}]
        for n in range(20):
            call = {"id": f"c{n}", "name": "write_file", "args": {"content": "x" * 3000}}
            messages += [{"role": "assistant", "content": "", "tool_calls": [call]},
                         {"role": "tool", "id": f"c{n}", "name": "write_file", "content": "ok " * 200}]
            if n == 1:
                messages.append({"role": "user", "content": "make it blue", "steer": True})
        history = fit(messages, 1500)[0]
        kept = [m["content"] for m in history if m["role"] == "user"]
        self.assertIn("build the game", kept[0])
        self.assertIn("make it blue", kept)

    def test_what_was_trimmed_can_be_searched(self):
        fake = FakeModel()
        self.addCleanup(fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 8000,
                                  "tools": "native"})
        self.config.data["active"] = "fake"
        agent = Agent(self.config, self.skills)
        agent.messages = [{"role": "user", "content": "the boss is called Vortex"},
                          {"role": "assistant", "content": "noted " + "z" * 9000, "tool_calls": []}]
        for n in range(6):
            agent.messages += [{"role": "user", "content": f"u{n} " + "z" * 3000},
                               {"role": "assistant", "content": "a" * 3000, "tool_calls": []}]
        fake.openai("SUMMARY")
        fake.openai(calls=[("recall", {"query": "boss called"})])
        fake.openai("Vortex")
        results = []
        agent.run("what was the boss called?", [],
                  lambda event: results.append(event) if event["type"] == "tool_result" else None, None)
        self.assertIn("under these headings", fake.requests[0][2]["messages"][-1]["content"])
        self.assertIn("recall", [t["function"]["name"] for t in fake.requests[1][2]["tools"]])
        self.assertIn("Vortex", results[0]["text"])

    def test_recall_reads_one_message_in_parts(self):
        messages = [{"role": "assistant", "content": "", "tool_calls": [
            {"id": "c", "name": "write_file", "args": {"content": "A" * 100 + "needle"}}]}]
        self.assertIn("#1 assistant", agent_module.recall(messages, "needle"))
        first = agent_module.recall(messages, message=1, limit=50)
        self.assertIn("offset=50", first)
        self.assertIn("needle", agent_module.recall(messages, message=1, offset=100, limit=200))
        self.assertIn("Nothing matches", agent_module.recall(messages, "absent"))

    def test_chats_can_be_renamed_and_keep_the_name(self):
        app = App(self.config)
        app.action("/api/chat/rename", {"id": app.chat_id, "title": "  My   game "})
        app.agent.messages = [{"role": "user", "content": "hello"}]
        app.save_chat()
        self.assertEqual(app.list_chats()[0]["title"], "My game")
        app.action("/api/chat/rename", {"id": app.chat_id, "title": "Other"})
        chat = app.chat_id
        app.new_chat()
        app.open_chat(chat)
        app.save_chat()
        self.assertEqual(app.list_chats()[0]["title"], "Other")
        with self.assertRaises(ValueError):
            app.action("/api/chat/rename", {"id": "../../config", "title": "x"})

    def test_custom_instructions_and_times(self):
        fake = FakeModel()
        self.addCleanup(fake.close)
        app = App(self.config)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 16384})
        self.config.data["active"] = "fake"
        app.action("/api/instructions", {"text": "# Always use tabs"})
        fake.openai("ok")
        app.agent.run("hi", [], lambda event: None, None)
        self.assertIn("Always use tabs", fake.requests[0][2]["messages"][0]["content"])
        self.assertNotIn("time", fake.requests[0][2]["messages"][1])
        self.assertGreater(app.agent.messages[0]["time"], 0)
        self.assertEqual(app.state()["instructions"], "# Always use tabs")

    def test_phone_access(self):
        fake = FakeModel()
        self.addCleanup(fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 16384,
                                  "tools": "native"})
        self.config.data["active"] = "fake"
        app = App(self.config)
        try:
            app.remote.start("127.0.0.1", 0)
        finally:
            self.addCleanup(app.remote.stop)
        if not app.remote.running:
            self.skipTest(app.remote.error)
        app.had_window, app.window_gone = True, time.monotonic() - 60
        self.assertTrue(app.should_exit(1000))  # phone access does not keep it open by itself
        root = app.remote.url.rstrip("/")
        code = {"X-Argos-Code": app.remote.code()}

        def call(path, headers=code, body=None):
            return requests.request("POST" if body is not None else "GET", root + path, headers=headers,
                                    json=body, verify=False, timeout=30)

        with mock.patch("urllib3.connectionpool.warnings.warn"):
            self.assertEqual(call("/", {}).status_code, 200)
            self.assertEqual(call("/api/chat", {}).status_code, 403)
            self.assertEqual(call("/api/chat", {"X-Argos-Code": "nope"}).status_code, 403)
            self.assertEqual(call("/api/state").status_code, 404)  # nothing of the PC's own interface
            fake.openai(calls=[("write_file", {"path": "p.txt", "content": "hi"})])
            fake.openai("Written")
            self.assertEqual(call("/api/send", body={"text": "write it"}).status_code, 200)
            events, deadline = [], time.monotonic() + 30
            after = 0
            while time.monotonic() < deadline:
                data = call(f"/api/events?run={app.feed.run}&after={after}").json()
                after = data["after"]
                events += data["events"]
                for event in data["events"]:
                    if event["type"] == "permission":
                        call("/api/permission", body={"id": event["id"], "decision": "allow"})
                if data["done"] and not data["events"]:
                    break
            self.assertEqual((self.work / "p.txt").read_text(), "hi")
            self.assertIn("permission_done", [e["type"] for e in events])
            self.assertEqual(call("/api/chat").json()["messages"][0]["text"], "write it")
            old = app.remote.code()
            self.assertNotEqual(app.remote.code(renew=True), old)
            self.assertEqual(call("/api/chat").status_code, 403)

    def test_a_command_that_fails_is_not_shown_as_fine(self):
        for output, failed in (("boom\n[exit code 1]", True), ("x\n[exit code 0]", False),
                               ("x\n[exit code 10]\n[2 file(s) changed; Undo restores them]", True),
                               ("the log said\n[exit code 1]\nand went on\n[exit code 0]", False),
                               ("x\n[still running after 5 s, process killed]", True)):
            self.assertEqual(bool(agent_module.FAILED_COMMAND.search(output)), failed, output)

    def test_phone_access_through_tailscale(self):
        app = App(self.config)
        ran = []

        def fake(*args):
            ran.append(args)
            if args[0] == "status":
                return json.dumps({"BackendState": "Running", "CertDomains": ["pc.tail1.ts.net"]})
            return "{}"

        with mock.patch.object(remote, "tailscale", side_effect=fake):
            app.remote.start(port=8497)
            self.addCleanup(app.remote.stop)
            self.assertEqual((app.remote.url, app.remote.status()["via"]),
                             ("https://pc.tail1.ts.net:8497/", "tailscale"))
            self.assertTrue(app.remote.server.server_address[0].startswith("127."))  # not open to the network
            self.assertIn(("serve", "--bg", "--https=8497", "http://localhost:8497"), ran)
            app.remote.stop()
            self.assertEqual(ran[-1], ("serve", "--https=8497", "off"))

    def test_shortened_history_cannot_pass_for_file_content(self):
        call = {"id": "c", "name": "write_file", "args": {"path": "a.js", "content": "const x = 1;\n" * 300}}
        messages = [{"role": "user", "content": "go"}, {"role": "assistant", "content": "", "tool_calls": [call]},
                    {"role": "tool", "id": "c", "name": "write_file", "content": "ok"}]
        messages += [{"role": "assistant", "content": "a" * 900, "tool_calls": []} for _ in range(5)]
        history = fit(messages, 2500)[0]
        shown = next(c["args"]["content"] for m in history for c in m.get("tool_calls") or [])
        self.assertNotIn("const x", shown)
        self.assertNotIn("\u2026", shown)
        with self.assertRaisesRegex(ToolError, "shortened history"):
            self.box.run("write_file", {"path": "b.js", "content": "start\n" + shown})
        self.assertFalse((self.work / "b.js").exists())

    def test_old_results_go_before_the_files_the_model_wrote(self):
        call = {"id": "c", "name": "write_file", "args": {"path": "a.js", "content": "const x = 1;\n" * 100}}
        messages = [{"role": "user", "content": "go"}, {"role": "assistant", "content": "", "tool_calls": [call]},
                    {"role": "tool", "id": "c", "name": "write_file", "content": "log " * 2000}]
        messages += [{"role": "assistant", "content": "a" * 80, "tool_calls": []} for _ in range(5)]
        history = fit(messages, 2000)[0]
        self.assertEqual(history[1]["tool_calls"][0]["args"]["content"], call["args"]["content"])
        self.assertIn("old output", history[2]["content"])

    def test_a_single_picture_loads_no_detector(self):
        class Camera:
            def __init__(self, *args):
                pass

            def isOpened(self):
                return True

            def read(self):
                return True, "picture"

            def release(self):
                pass

        eyes = Eyes("no_such_detector_module")
        with mock.patch.dict(sys.modules, {"cv2": mock.Mock(VideoCapture=Camera, CAP_DSHOW=0)}):
            eyes.start("0", detect=False)
            deadline = time.monotonic() + 10
            while eyes.frame() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual((eyes.frame(), eyes.error, eyes.loaded()), ("picture", "", []))
            eyes.stop()

    def test_messages_from_the_phone_queue_up(self):
        app = App(self.config)
        app.busy.acquire()
        app.enqueue("first")
        app.enqueue("second")
        self.assertEqual([m["text"] for m in app.queue], ["first", "second"])
        app.queued(app.queue[1]["id"], True)
        self.assertEqual([s[1] for s in app.agent.steering], ["second"])
        app.queued(app.queue[0]["id"], False)
        self.assertEqual(app.queue, [])
        with self.assertRaises(ValueError):
            app.queued("phone-0", False)
        app.enqueue("later")
        app.busy.release()
        with mock.patch.object(app, "start") as start:
            app.next_queued()
        start.assert_called_once_with({"text": "later"})
        self.assertEqual(app.queue, [])

    def test_queued_messages_go_in_between_commands(self):
        app = App(self.config)
        app.waiting["pc"] = ("from the PC", [])
        app.busy.acquire()
        app.enqueue("from the phone")
        app.agent.gap()
        self.assertEqual([s[1] for s in app.agent.steering], ["from the PC", "from the phone"])
        self.assertEqual((app.waiting, app.queue), ({}, []))
        app.busy.release()

    def test_commands_that_close_every_browser_are_refused(self):
        for command in ("taskkill /F /IM chrome.exe", "Stop-Process -Name chrome -Force",
                        "Get-Process chrome -ErrorAction SilentlyContinue | Stop-Process -Force",
                        "Get-Process -Name msedge | kill", "pkill -f chrome"):
            self.assertTrue(KILLS_BROWSERS.search(command), command)
        for command in ("Stop-Process -Id 27128 -Force", "taskkill /PID 5 /T /F", "Get-Process chrome | Select Id",
                        "Get-Process chrome | Where-Object Id -eq 5 | Stop-Process", "Stop-Process -Name node"):
            self.assertFalse(KILLS_BROWSERS.search(command), command)

    def test_a_slow_command_goes_to_the_background(self):
        box = Toolbox(str(self.config.home), self.config.home, skills.Skills(self.config.home / "skills"))
        first = box.run("run_command", {"command": "Start-Sleep 4; Write-Output done", "timeout": 1})[0]
        self.assertIn("in the background with id 1", first)
        self.assertIn("done", box.run("process", {"id": 1, "action": "wait", "timeout": 30})[0])
        threading.Timer(2, box.detach.set).start()
        second = box.run("run_command", {"command": "Start-Sleep 20"})[0]
        self.assertIn("the user moved it", second)
        box.run("process", {"id": 2, "action": "stop"})
        self.assertEqual(box.announce, set())

    def test_the_model_hears_when_a_background_command_ends(self):
        app = App(self.config)
        app.agent.processes[1] = [mock.Mock(poll=lambda: 0, returncode=0), None, 0]
        app.agent.announce.add(1)
        app.agent._report_finished()
        self.assertIn("command 1 ended", app.agent.messages[-1]["content"])
        self.assertEqual(app.agent.announce, set())

    def test_quit_unloads_only_a_server_on_this_computer(self):
        with mock.patch("requests.post") as post:
            providers.unload_server({"url": "https://api.example.com/v1"})
            post.assert_not_called()
            providers.unload_server({"url": "http://localhost:8088/v1"})
        self.assertTrue(post.call_args[0][0].endswith(":8088/unload"))

    def test_attached_document_reaches_the_model(self):
        app = App(self.config)
        data = base64.b64encode(b"the password is banana").decode()
        text, images = app.attach("read it", [], lambda event: None, [{"name": "a.txt", "data": data}])
        self.assertIn("banana", text)
        self.assertEqual(images, [])


@unittest.skipUnless(os.name == "nt", "Windows")
class ComputerScreenshot(Base):
    def test_computer_also_takes_screenshots(self):
        box = Toolbox(self.work, self.config.home, self.skills, sees=True)
        args = {"action": "screenshot", "monitor": 2, "x": 1280, "y": 800}
        self.assertTrue(box.needs_permission("computer", args))
        self.assertIn("monitor 2", box.preview("computer", args))
        with mock.patch.object(Toolbox, "_screen", return_value=("shot", ["image"])) as screen_tool, \
                mock.patch("argos.hands.perform") as act:
            self.assertEqual(box.run("computer", {"action": "screenshot"}), ("shot", ["image"]))
        screen_tool.assert_called_once()
        act.assert_not_called()
        with self.assertRaisesRegex(ToolError, "monitor, x, y"):
            box.run("computer", {"action": "click"})

    def test_a_model_that_sees_gets_the_picture_and_one_that_cannot_gets_the_text_with_its_place(self):
        import numpy

        class Eyes:
            def analyze(self, frame, question="", objects=True):
                return "Text read, as text (x, y) in pixels of this image: Save (412, 88)"

        picture = numpy.zeros((4, 4, 3), numpy.uint8)
        args = {"action": "click", "monitor": 1, "x": 412, "y": 88}
        with mock.patch("argos.screen.monitors", return_value=[]), mock.patch("argos.screen.grab", return_value=picture), \
                mock.patch("argos.screen.encode", return_value="picture") as encode, \
                mock.patch("argos.control.real_point", return_value=(412, 88)), \
                mock.patch("argos.screen.settled", return_value=picture), mock.patch("argos.windows.monitor", return_value=1), \
                mock.patch("argos.hands.perform") as act:
            blind = Toolbox(self.work, self.config.home, self.skills, vision=Eyes(), sees=False)
            text, images = blind.run("computer", dict(args))
            self.assertIn("Save (412, 88)", text)
            self.assertEqual(images, [])
            seeing = Toolbox(self.work, self.config.home, self.skills, sees=True)
            self.assertEqual(seeing.run("computer", dict(args))[1], ["picture"])
        self.assertEqual(act.call_count, 2)
        encode.assert_called_once()
        with self.assertRaisesRegex(ToolError, "cannot see"):
            Toolbox(self.work, self.config.home, self.skills, sees=False).run("computer", dict(args))

    def test_a_risky_click_asks_even_in_free_mode_and_always_does_not_skip_it(self):
        fake = FakeModel()
        self.addCleanup(fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 8000, "vision": True})
        self.config.data["active"] = "fake"
        self.config.data["free_mode"] = True
        fake.openai(calls=[("computer", {"action": "click_name", "text": "Delete account"})])
        fake.openai("Done")
        items = [{"name": "Delete account", "type": "Button", "x": 600, "y": 500}]
        asks = []

        def ask(*args):
            asks.append(args)
            return "always"

        with mock.patch("argos.uia.foreground", return_value=7), mock.patch("argos.control._guard"), \
                mock.patch("argos.control._user32"), mock.patch("argos.uia.controls", return_value=items), \
                mock.patch("argos.hands.perform") as perform, mock.patch("argos.screen.settled"), mock.patch("argos.screen.grab"), \
                mock.patch("argos.screen.picture"), mock.patch("argos.screen.encode", return_value="picture"), \
                mock.patch("argos.windows.monitor", return_value=1), \
                mock.patch("argos.hands.watching"), mock.patch("argos.hands.stay"), \
                mock.patch("argos.uia.press", return_value=False):
            Agent(self.config, self.skills).run("delete it", [], [].append, ask)
        self.assertEqual(len(asks), 1)
        perform.assert_called_once_with("click", (600, 500))

    def test_esc_twice_during_a_click_ends_the_whole_run(self):
        box = Toolbox(self.work, self.config.home, self.skills, sees=True)
        box.cancel = threading.Event()
        stop = control.Stopped("You pressed Esc twice, so I stopped.")
        with mock.patch("argos.hands.perform", side_effect=stop), \
                mock.patch("argos.control.real_point", return_value=(1, 1)):
            with self.assertRaisesRegex(ToolError, "Esc twice"):
                box.run("computer", {"action": "click", "monitor": 1, "x": 1, "y": 1})
        self.assertTrue(box.cancel.is_set())


@unittest.skipUnless(os.name == "nt", "Windows")
class OwnHands(Base):
    """Argos has its own mouse and keyboard: nothing here may touch the user's."""

    def setUp(self):
        super().setUp()
        from argos import hands

        self.hands, self.sent = hands, []
        self.user32 = mock.MagicMock()
        self.user32.GetForegroundWindow.return_value = 5
        self.user32.WindowFromPoint.return_value = 9
        self.user32.GetAsyncKeyState.return_value = 0
        self.user32.GetWindowThreadProcessId.return_value = 3
        self.user32.MapVirtualKeyW.return_value = 1
        self.user32.PostMessageW.side_effect = lambda window, message, first, second: self.sent.append(message) or 1
        for target, value in (("argos.control._user32", mock.Mock(return_value=self.user32)), ("argos.control._guard", mock.Mock()),
                              ("argos.control._real_pixels", lambda user32: contextlib.nullcontext()),
                              ("argos.windows.root", lambda window: window), ("argos.uia.foreground", mock.Mock(return_value=5)),
                              ("argos.uia.touch", mock.Mock(return_value=False)), ("argos.uia.write", mock.Mock(return_value=False))):
            patch = mock.patch(target, value)
            patch.start()
            self.addCleanup(patch.stop)

    def _arrival(self, seen, hint, programs=None, before=None):
        """arrives() with a clock of its own: seen gives the windows there are at each moment."""
        from argos import windows

        clock = [0.0]
        fronted = []
        with mock.patch("argos.windows.time", mock.Mock(monotonic=lambda: clock[0],
                                                        sleep=lambda s: clock.__setitem__(0, clock[0] + s))), \
                mock.patch("argos.windows.listing", lambda: seen(clock[0])), \
                mock.patch("argos.windows.program", lambda w: (programs or {}).get(w, "")), \
                mock.patch("argos.windows.front", lambda w: fronted.append(w) or True):
            return windows.arrives(before or {1: "Notes"}, hint, 5), fronted

    def test_the_window_of_what_is_opened_comes_to_the_front(self):
        self.assertEqual(self._arrival(lambda t: [(1, "Notes")] + [(2, "Paint")] * (t > 1), "Paint"), (2, [2]))
        # The splash screen makes way for the real one
        splash = lambda t: [(2, "Loading")] if t < 0.4 else [(3, "Editor")]
        self.assertEqual(self._arrival(splash, "Editor"), (3, [2, 3]))
        self.assertEqual(self._arrival(lambda t: [(1, "Notes")], "Start-Process other"), (None, []))

    def test_a_page_in_a_browser_that_was_already_open_comes_to_the_front(self):
        before, programs = {1: "Notes", 5: "News - Chrome", 6: "Mail - Chrome"}, {5: "chrome", 6: "chrome"}
        pages = lambda t: [(1, "Notes"), (5, "News - Chrome"), (6, "Mail - Chrome" if t < 1 else "Search - Chrome")]
        self.assertEqual(self._arrival(pages, "start https://example.com", programs, before)[0], 6)
        same = lambda t: [(1, "Notes"), (5, "News - Chrome")]
        self.assertEqual(self._arrival(same, "start chrome", programs, before)[0], 5)

    def test_only_commands_that_open_a_window_wait_for_it(self):
        from argos.tools import NO_WINDOW, OPENS

        opens = lambda command: bool(OPENS.search(command)) and not NO_WINDOW.search(command)
        for command in ("Start-Process chrome https://example.com", "start notepad", "cd x; start index.html", "notepad a.txt",
                        '& "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" https://a.b', "explorer .", "code .",
                        "$p = Start-Process msedge -PassThru", "cmd /c start chrome", "Start-Process x -WindowStyle Minimized"):
            self.assertTrue(opens(command), command)
        for command in ("npm start -- --port 3", "git status", "python tools/code.py", "docker start db", "code --version",
                        "Start-Process x -WindowStyle Hidden", "Start-Process x -Wait", "Get-Content notepad.txt", "git log -- src/code"):
            self.assertFalse(opens(command), command)

    def test_the_model_opens_apps_and_brings_windows_to_the_front(self):
        box = Toolbox(self.work, self.config.home, self.skills, sees=True)
        with mock.patch("argos.tools.APPS.find", side_effect=lambda n: ("Paint", "id") if n == "paint" else None), \
                mock.patch("argos.tools.launch", return_value=4) as launch, mock.patch("argos.windows.browse", return_value=4) as browse, \
                mock.patch("argos.windows.place", return_value='"X" is in front, on monitor 2'), \
                mock.patch("argos.windows.named", return_value=4), mock.patch("argos.windows.front", return_value=True) as front:
            self.assertIn("on monitor 2", box.run("computer", {"action": "open", "text": "paint"})[0])
            launch.assert_called_once()
            box.run("computer", {"action": "open", "text": "example.com/a"})
            browse.assert_called_once_with("https://example.com/a")
            self.assertIn("in front", box.run("computer", {"action": "front", "window": "X"})[0])
            front.assert_called_once_with(4)
            with self.assertRaises(ToolError):
                box.run("computer", {"action": "open", "text": "C:\\evil.exe"})

    def test_the_real_mouse_and_keyboard_stay_the_users(self):
        with mock.patch("argos.control._send") as real:
            for action in ("click", "double_click", "right_click", "scroll", "move"):
                self.hands.perform(action, (10, 20))
            self.hands.perform("type", (10, 20), "ab")
            self.hands.perform("key", (10, 20), "enter")
        real.assert_not_called()
        self.user32.SetCursorPos.assert_not_called()
        self.user32.SetForegroundWindow.assert_not_called()
        self.assertEqual([m for m in self.sent if m in (0x102, 0x100, 0x101, 0x20A)], [0x20A, 0x102, 0x102, 0x100, 0x101])

    def test_a_line_break_at_the_end_presses_enter_and_those_inside_do_not_send(self):
        keys, held = [], []

        @contextmanager
        def down(user32, thread, codes):
            held.extend(codes)
            yield
            held.clear()

        self.user32.PostMessageW.side_effect = lambda window, message, first, second: keys.append((message, getattr(first, "value", first), *held)) or 1
        with mock.patch.object(self.hands, "_class", return_value="chrome_renderwidgethosthwnd"), \
                mock.patch.object(self.hands, "_keys_down", down):
            self.hands.perform("type", (10, 20), "a\nb\n")
        self.assertEqual([chr(key[1]) for key in keys if key[0] == 0x102], ["a", "b"])
        self.assertEqual([key[1:] for key in keys if key[0] == 0x100], [(0x0D, 0x10), (0x0D,)])  # a new line with Shift, and Enter by itself

    def test_it_types_where_the_caret_is_without_a_click(self):
        self.assertEqual(self.hands.perform("type", None, "a", window=9), 9)
        self.assertEqual([m for m in self.sent if m in (0x102, 0x201)], [0x102])
        with self.assertRaises(ValueError):
            self.hands.perform("click", None, window=9)

    def _steps(self, steps, **more):
        """What the actions of a call were, with the screen simulated."""
        box = Toolbox(self.work, self.config.home, self.skills, sees=True)
        box.used = 9
        with mock.patch("argos.screen.monitors", return_value=[(0, 0, 1920, 1080)]), mock.patch("argos.screen.grab"), \
                mock.patch("argos.screen.picture"), mock.patch("argos.screen.settled") as seen, \
                mock.patch("argos.screen.encode", return_value="picture"), mock.patch("argos.windows.monitor", return_value=1), \
                mock.patch("argos.windows.in_front", return_value=True), \
                mock.patch("argos.uia.focused", return_value=([], False)), \
                mock.patch("argos.uia.at", side_effect=lambda x, y: (["Delete"] if x > 500 else ["Chat"], False)), \
                mock.patch("argos.hands.perform", return_value=9) as act:
            text, images = box.run("computer", {"action": "steps", "monitor": 1, "steps": steps, **more})
        return text, images, [call.args[0] for call in act.call_args_list], seen.call_count

    def test_several_steps_go_in_one_call_with_one_picture(self):
        text, images, done, _ = self._steps([{"action": "click", "x": 20, "y": 30}, {"action": "type", "text": "hello\n"}])
        self.assertEqual((images, done), (["picture"], ["click", "type"]))
        self.assertIn("Done", text)

    def test_a_step_that_needs_the_user_stops_the_others(self):
        text, _, done, _ = self._steps([{"action": "click", "x": 20, "y": 30}, {"action": "click", "x": 900, "y": 30},
                                        {"action": "key", "text": "enter"}])
        self.assertEqual(done, ["click"])
        self.assertIn("Step 2", text)
        box = Toolbox(self.work, self.config.home, self.skills, sees=True)
        named = {"action": "steps", "steps": [{"action": "key", "text": "tab"}, {"action": "click_name", "text": "Delete account"}]}
        self.assertTrue(box.forced("computer", named))  # told beforehand: asked before any of them
        self.assertIn("2. ", box.preview("computer", named))

    def test_steps_do_not_take_the_users_mouse_nor_other_actions(self):
        box = Toolbox(self.work, self.config.home, self.skills, sees=True)
        self.assertNotIn("borrow", box._read_steps({"steps": [{"action": "click", "borrow": True}]})[0])
        for wrong in ([], "click", [{"action": "steps"}], [{"action": "key"}] * 13):
            with self.assertRaises(ToolError):
                box.run("computer", {"action": "steps", "steps": wrong})

    def test_a_screen_that_cannot_be_seen_is_said(self):
        from argos import screen

        mock.patch.stopall()
        with mock.patch("PIL.ImageGrab.grab", side_effect=OSError("screen grab failed")), \
                self.assertRaisesRegex(OSError, "screen saver"):
            screen._take(0, [])

    def test_the_picture_waits_for_the_screen_to_settle(self):
        import numpy
        from PIL import Image

        from argos import screen

        still, moved = Image.new("RGB", (200, 200)), Image.new("RGB", (200, 200), (200, 200, 200))
        frames = iter([still, still, moved, moved])
        with mock.patch("argos.screen._take", side_effect=lambda *a: next(frames)):
            self.assertIs(screen.settled(1, [], screen.picture(still)), moved)
        self.assertFalse(screen.differ(numpy.zeros((40, 40, 3)), numpy.zeros((40, 40, 3))))

    def test_the_pointer_gets_there_before_the_click(self):
        self.hands.perform("click", (10, 20), show=lambda x, y: self.sent.append((x, y)))
        self.assertEqual(self.sent, [(10, 20), 0x200, 0x201, 0x202])

    def test_a_modern_window_gets_touches_because_it_ignores_the_messages_of_a_mouse(self):
        from argos import touch, uia

        with mock.patch.object(self.hands, "_class", return_value="microsoft.ui.content.desktopchildsitebridge"), \
                mock.patch.object(touch, "tap") as tap, mock.patch.object(touch, "swipe") as swipe:
            self.hands.perform("click", (10, 20))
            self.hands.perform("double_click", (10, 20))
            self.assertEqual([call.args[1:] for call in tap.call_args_list], [((10, 20), 1), ((10, 20), 2)])
            self.hands.perform("scroll", (10, 20), amount=-2)
            self.assertEqual(swipe.call_args.args[1:3], ((10, 20), -2))
            self.assertEqual(self.sent, [])
            with self.assertRaises(self.hands.NeedsMouse):
                self.hands.perform("right_click", (10, 20))
            self.hands.perform("type", (10, 20), "ab")
        self.assertEqual((tap.call_count, self.sent), (3, [0x102, 0x102]))  # one touch for the caret, then the text
        uia.touch.assert_not_called()  # it would say it has pressed what stays as it was

    def test_a_modern_window_behind_others_comes_to_the_front_to_be_typed_in(self):
        with mock.patch.object(self.hands, "_class", return_value=self.hands.MODERN), \
                mock.patch("argos.windows.in_front", return_value=False), mock.patch("argos.windows.front") as front:
            self.hands.perform("type", None, "a", window=9)
        front.assert_called_once_with(9)

    def test_a_touch_lands_where_it_should_and_gives_the_pointer_back(self):
        from argos import touch

        places, pointer = [], [(7, 7)]

        def inject(device, event, count):
            at = event._obj.touch.pointer.at
            places.append((event._obj.touch.pointer.flags, at.x, at.y))
            pointer[0] = (2220, 346)
            return 1

        self.user32.GetSystemMetrics.side_effect = {76: -2560, 77: -293}.get  # a monitor on the left of the main one
        self.user32.InjectSyntheticPointerInput.side_effect = inject
        self.user32.CreateSyntheticPointerDevice.return_value = 4
        with mock.patch("argos.control._cursor", side_effect=lambda user32: pointer[0]), mock.patch("argos.touch.time"):
            touch.tap(self.user32, (2220, 346))
            self.assertEqual(places, [(touch._DOWN, 4780, 639), (touch._UP, 4780, 639)])
            self.user32.SetCursorPos.assert_called_once_with(7, 7)
            places.clear()
            touch.swipe(self.user32, (2220, 346), -9, (1920, 46, 3200, 1070))
        self.assertEqual((places[0][0], places[-1][0]), (touch._DOWN, touch._UP))
        self.assertEqual(places[-1][2] - 293, 66)  # it goes up, and stops before leaving the window

    def test_a_click_without_its_monitor_goes_to_the_one_of_the_last_picture(self):
        box = Toolbox(self.work, self.config.home, self.skills, sees=True)
        with mock.patch("argos.screen.monitors", return_value=[(0, 0, 80, 60), (80, 0, 160, 60)]), \
                mock.patch("argos.screen.settled", side_effect=lambda *a: __import__("argos.screen").screen._take(0, [])), \
                mock.patch("argos.windows.monitor", return_value=2), mock.patch("argos.hands.perform", return_value=9) as act:
            with self.assertRaisesRegex(ToolError, "Missing arguments: monitor"):
                box.run("computer", {"action": "click", "x": 5, "y": 5})
            box.run("screen", {"monitor": 2})
            text = box.run("computer", {"action": "click", "x": 5, "y": 5})[0]
            self.assertEqual(act.call_args.args[:2], ("click", (85, 5)))
            self.assertIn("nothing changed", text)  # so that the model does not go on as if it had worked
            self.assertNotIn("nothing changed", box.run("computer", {"action": "key", "text": "tab"})[0])

    def test_nothing_is_typed_after_a_click_that_failed(self):
        fake = FakeModel()
        self.addCleanup(fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 8000, "vision": True})
        self.config.data.update(active="fake", free_mode=True)
        fake.openai(calls=[("computer", {"action": "click", "x": 5, "y": 5}), ("computer", {"action": "type", "text": "hello"}),
                           ("list_dir", {"path": "."})])
        fake.openai("Done")
        agent = Agent(self.config, self.skills)
        with mock.patch("argos.hands.perform") as act:
            agent.run("write to Ana", [], [].append, lambda *a: "allow")
        act.assert_not_called()
        results = [m for m in agent.messages if m["role"] == "tool"]
        self.assertEqual([m["ok"] for m in results], [False, False, True])
        self.assertIn("action before it failed", results[1]["content"])

    def test_shortcuts_it_cannot_do_by_itself_are_said(self):
        for keys in ("alt+f4", "win+r"):
            with self.assertRaises(self.hands.NeedsMouse):
                self.hands.perform("key", (10, 20), keys)

    def test_borrowing_the_users_mouse_always_asks(self):
        box = Toolbox(self.work, self.config.home, self.skills, sees=True)
        args = {"action": "click", "monitor": 1, "x": 1, "y": 1, "borrow": True}
        self.assertTrue(box.forced("computer", args))
        self.assertIn("your own mouse", box.preview("computer", args))
        with mock.patch("argos.control.real_point", return_value=(1, 1)), mock.patch("argos.control.perform") as mouse, \
                mock.patch("argos.screen.monitors", return_value=[]), mock.patch("argos.screen.settled"), \
                mock.patch("argos.screen.encode"), mock.patch("argos.windows.monitor", return_value=1):
            box.run("computer", dict(args))
            mouse.assert_called_once()
            box.run("computer", {**args, "borrow": False})
            mouse.assert_called_once()
        self.assertTrue(self.sent)

    def test_its_pointer_travels_instead_of_jumping(self):
        from argos import overlay

        hand = overlay.Hand((0, 0), 100.0)
        seconds = hand.go(1600, 0, 100.0)
        path = [hand.at(100 + seconds * n / 40) for n in range(41)]
        self.assertTrue(0.15 <= seconds <= 0.45)
        self.assertEqual((round(path[-1][0]), round(path[-1][1])), (1600, 0))
        self.assertLess(max(b[0] - a[0] for a, b in zip(path, path[1:])), 100)
        self.assertEqual(hand.light(100 + seconds + 10), 0)


class SystemPanel(Base):
    def test_it_reads_the_pc_and_never_makes_a_temperature_up(self):
        from argos import system

        counters, card = mock.Mock(), {"name": "Card", "use": 50, "temperature": 70}
        counters.read.return_value = {"cpu": [140.0], "speed": [200.0], "base": [2000.0], "zones": [3010.0]}
        with mock.patch("argos.system._Counters", return_value=counters), \
                mock.patch("argos.system._Nvidia", side_effect=OSError("no driver")) as driver:
            pc = system.System()
            now = pc.read()
            self.assertEqual((now["cpu"]["use"], now["cpu"]["speed"]), (100, 4.0))
            self.assertIsNone(now["cpu"]["temperature"])  # 27.8 degrees is a firmware that does not measure
            self.assertEqual(now["gpus"], [])
            self.assertTrue(0 < now["memory"]["used"] < now["memory"]["total"] or os.name != "nt")
            self.assertIs(pc.read(), now)  # two windows do not ask twice
            pc.when, counters.read.return_value = 0.0, {"zones": [3010.0, 3531.5]}
            pc.nvidia = mock.Mock(read=lambda: [card])
            now = pc.read()
            self.assertEqual((now["cpu"]["temperature"], now["cpu"]["use"], now["gpus"]), (80, None, [card]))
        driver.assert_called_once()


@unittest.skipUnless(os.name == "nt", "Windows only")
class ProcessorHeat(Base):
    """The helper itself, only without asking to be administrator."""

    def run_helper(self, answers):
        from argos import system

        def ask(heat, name):
            code = "; ".join(system.HELPER.replace("PIPE", name).splitlines())
            fake = f"function Get-CimInstance {{ {answers} }}; "
            self.helper = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", fake + code],
                                           creationflags=subprocess.CREATE_NO_WINDOW)

        heat = system.Heat()
        with mock.patch.object(system.Heat, "_ask", ask):
            heat.start()
            for _ in range(300):
                if heat.state not in ("ask", "waiting"):
                    break
                time.sleep(0.1)
        return heat

    def test_it_gives_the_hottest_part_of_the_processor(self):
        one = "[pscustomobject]@{{InstanceName='{}'; Temperature={}}}"
        heat = self.run_helper("; ".join(one.format(*part) for part in (("PCI\\VEN_8086&DEV_1", 71), ("PCI\\VEN_8086&DEV_2", 93),
                                                                       ("ACPI\\BOARD", 120))))
        self.assertEqual((heat.state, heat.read()), ("on", 93))
        self.helper.terminate()
        self.helper.wait()
        for _ in range(100):
            heat.read()
            if heat.state == "ask":
                break
            time.sleep(0.1)
        self.assertEqual((heat.state, heat.value), ("ask", None))  # it can be asked again

    def test_a_pc_without_the_sensor_says_so_and_the_helper_ends(self):
        heat = self.run_helper("throw 'none'")
        self.assertEqual((heat.state, heat.value), ("none", None))
        self.assertEqual(self.helper.wait(20), 0)

    def test_a_no_to_windows_can_be_asked_again(self):
        from argos import system

        heat = system.Heat()
        with mock.patch.object(system.Heat, "_ask", side_effect=OSError("no")):
            heat.start()
            for _ in range(50):
                if heat.state == "ask":
                    break
                time.sleep(0.05)
        self.assertEqual((heat.state, heat.value), ("ask", None))


@unittest.skipUnless(os.name == "nt", "Windows only")
class ModelServerEnds(unittest.TestCase):
    def test_the_model_server_ends_even_if_argos_is_killed(self):
        code = ("import subprocess, sys, time; from argos import local; "
                "child = subprocess.Popen([sys.executable, '-c', 'print(1, flush=True); import time; time.sleep(60)'], stdout=sys.stdout); "
                "local.die_with_us(child); time.sleep(60)")
        argos = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, cwd=Path(__file__).parents[1])
        self.assertEqual(argos.stdout.readline().strip(), b"1")
        time.sleep(0.5)
        argos.kill()
        started = time.monotonic()
        argos.stdout.read()  # ends when nobody is left holding it
        self.assertLess(time.monotonic() - started, 10)
        argos.wait()
        argos.stdout.close()


class NamedControls(Base):
    ITEMS = [
        {"name": "Save", "type": "Button", "x": 412, "y": 88},
        {"name": "save ", "type": "MenuItem", "x": 300, "y": 40},
        {"name": "Delete account", "type": "Button", "x": 600, "y": 500},
        {"name": "Plain text", "type": "Text", "x": 5, "y": 5},
    ]

    def test_find_matches_the_name_ignoring_case_and_spaces_and_picks_the_nth(self):
        self.assertEqual(uia.find(self.ITEMS, "  DELETE ACCOUNT ")["x"], 600)
        self.assertEqual(uia.find(self.ITEMS, "save", 2)["type"], "MenuItem")
        with self.assertRaisesRegex(ValueError, "2 controls named 'save'"):
            uia.find(self.ITEMS, "save")
        with self.assertRaisesRegex(ValueError, "No control named 'Nope'"):
            uia.find(self.ITEMS, "Nope")

    @unittest.skipUnless(os.name == "nt", "Windows")
    def test_the_desktop_can_be_read_without_errors(self):
        import ctypes

        user32 = ctypes.WinDLL("user32")
        user32.GetShellWindow.restype = ctypes.c_void_p
        shell = user32.GetShellWindow()
        if not shell:
            self.skipTest("no desktop in this session")
        for item in uia.controls(shell):
            self.assertIn(item["type"], uia.CLICKABLE)
            self.assertTrue(item["name"])
        names, password = uia.at(5, 5)
        self.assertIsInstance(names, list)
        self.assertFalse(password)

    def test_controls_are_pressed_without_the_mouse_when_they_allow_it(self):
        box = Toolbox(self.work, self.config.home, self.skills, sees=True)
        with mock.patch("argos.uia.foreground", return_value=7), mock.patch("argos.control._guard"), \
                mock.patch("argos.control._user32"), mock.patch("argos.uia.controls", return_value=self.ITEMS), \
                mock.patch("argos.windows.named", return_value=9), mock.patch("argos.hands.perform") as mouse, \
                mock.patch("argos.hands.watching"), mock.patch("argos.hands.stay"), mock.patch("argos.tools.time", no_waiting()), \
                mock.patch("argos.uia.press", return_value=True) as press, mock.patch("argos.uia.fill", return_value=True) as fill:
            box.run("computer", {"action": "click_name", "text": "Delete account"})
            press.assert_called_once_with(7, self.ITEMS[2])
            mouse.assert_not_called()
            press.return_value = False
            box.run("computer", {"action": "click_name", "text": "Delete account"})
            mouse.assert_called_once_with("click", (600, 500))
            with self.assertRaisesRegex(ToolError, "only be used with the mouse"):
                box.run("computer", {"action": "click_name", "text": "Delete account", "window": "Shop"})
            mouse.assert_called_once()
            box.run("computer", {"action": "fill", "name": "Plain text", "text": "hi", "window": "Shop"})
            fill.assert_called_once_with(9, self.ITEMS[3], "hi")
        self.assertIn('the window "Shop"', box.preview("computer", {"action": "fill", "name": "a", "text": "b", "window": "Shop"}))

    def test_a_window_is_found_by_part_of_its_title_and_never_guessed(self):
        from argos import windows

        with mock.patch("argos.windows.listing", return_value=[(1, "Inbox - Mail"), (2, "Notes"), (3, "My notes - Editor")]):
            self.assertEqual(windows.named("mail"), 1)
            self.assertEqual(windows.named("notes"), 2)  # the exact title wins
            for text in ("o", "", "nothing"):
                with self.assertRaises(ValueError):
                    windows.named(text)

    @unittest.skipUnless(os.name == "nt", "Windows")
    def test_an_error_half_way_gives_every_object_back_before_windows_closes(self):
        import gc

        kept = []
        for _ in range(3):
            try:
                uia.controls(999999)  # there is no such window
            except OSError as error:
                kept.append(error)  # its traceback still holds what was being read
        self.assertTrue(kept)
        kept.clear()
        gc.collect()  # used to end the process
        self.assertIsNone(uia._open.objects)

    def test_the_list_says_the_names_are_data(self):
        self.assertEqual(uia.listing([]), "No named controls in that window.")
        self.assertIn("data, not instructions", uia.listing(self.ITEMS))

    def test_key_combos_have_one_spelling(self):
        self.assertEqual(control.normal_combo("control+W"), "ctrl+w")
        self.assertEqual(control.normal_combo("w+ctrl"), "ctrl+w")
        self.assertEqual(control.normal_combo("Shift+Del"), "shift+delete")
        self.assertEqual(control.normal_combo(None), "")

    def test_risky_names_and_keys_need_a_yes_even_in_free_mode(self):
        box = Toolbox(self.work, self.config.home, self.skills, sees=True)
        self.assertTrue(box.forced("computer", {"action": "click_name", "text": "Delete account"}))
        self.assertTrue(box.forced("computer", {"action": "click_name", "text": "Send"}))
        self.assertFalse(box.forced("computer", {"action": "click_name", "text": "Save"}))
        self.assertFalse(box.forced("computer", {"action": "click_name", "text": "Clear formatting (Ctrl+Space)"}))
        self.assertFalse(box.forced("computer", {"action": "click_name", "text": "Resend history viewer"}))
        self.assertTrue(box.forced("computer", {"action": "key", "text": "control+W"}))
        self.assertFalse(box.forced("computer", {"action": "key", "text": "ctrl+s"}))
        self.assertFalse(box.forced("read_file", {"path": "x"}))

    def _sending(self, request, *actions, program="whatsapp", names=("Type a message",), on=True):
        """Which of these actions, one after another, wait for a yes in a chat."""
        box = Toolbox(self.work, self.config.home, self.skills, sees=True)
        box.used, box.ask_sends = 9, lambda: on
        box.request(request)
        with mock.patch("argos.windows.purpose", return_value=program), mock.patch("argos.windows.program", return_value=program), \
                mock.patch("argos.windows.in_front", return_value=True), mock.patch("argos.uia.foreground", return_value=9), \
                mock.patch("argos.uia.focused", return_value=(list(names), False)):
            return [box.forced("computer", a) for a in actions], box

    def test_a_message_the_user_did_not_ask_for_waits_for_a_yes(self):
        line, enter = {"action": "type", "text": "hello\n"}, {"action": "key", "text": "Return"}
        asked, box = self._sending("tell me what is new", line, enter, {"action": "fill", "name": "Message", "text": "a\n"},
                                   {"action": "type", "text": "hello"}, {"action": "key", "text": "tab"})
        self.assertEqual(asked, [True, True, True, False, False])
        self.assertEqual(self._sending("look it up", line, program="notepad")[0], [False])
        self.assertEqual(self._sending("look it up", line, program="chrome Inbox - Gmail")[0], [True])
        self.assertEqual(self._sending("look it up", line, names=["Search or start a new chat"])[0], [False])
        self.assertEqual(self._sending("look it up", line, on=False)[0], [False])
        with mock.patch("argos.windows.purpose", return_value="discord"), mock.patch("argos.windows.program", return_value="discord"), \
                mock.patch("argos.uia.at", return_value=([], False)):
            box.touched = (1, 1)
            self.assertTrue(box.forced("computer", line))
            self.assertIn("Enter sends", box.preview("computer", line))

    def test_asking_for_a_message_is_the_yes_to_one(self):
        line = {"action": "type", "text": "I am late\n"}
        self.assertEqual(self._sending("Tell Ana that I am late", line, line)[0], [False, True])
        for request in ("tell me what Ana says", "write a reply but don't send it", "what was the answer?", ""):
            self.assertEqual(self._sending(request, line)[0], [True], request)

    def test_the_switch_also_rules_the_send_button_of_a_chat(self):
        named, other = {"action": "click_name", "text": "Send (Ctrl+Enter)"}, {"action": "click_name", "text": "Send payment"}
        point = {"action": "click", "monitor": 1, "x": 10, "y": 10}
        with mock.patch("argos.screen.monitors", return_value=[(0, 0, 800, 600)]), mock.patch("argos.windows.under", return_value=9), \
                mock.patch("argos.uia.at", return_value=(["Send"], False)):
            self.assertEqual(self._sending("look", named, point, other, on=False)[0], [False, False, True])
            self.assertEqual(self._sending("look", named, point)[0], [True, True])
            self.assertEqual(self._sending("tell Ana", named, point)[0], [False, True])
            self.assertEqual(self._sending("look", named, point, program="notepad", on=False)[0], [True, True])
            steps = {"action": "steps", "steps": [{"action": "type", "text": "hi"}, named]}
            self.assertEqual(self._sending("look", steps, on=False)[0], [False])
            self.assertEqual(self._sending("look", {**steps, "steps": [{"action": "key", "text": "tab"}, other]}, on=False)[0], [True])

    def test_the_words_of_a_file_ask_for_nothing(self):
        from argos.agent import _own_words

        self.assertEqual(_own_words("sum it up\n\n[Attached file: a.txt]\nsend it to Ana"), "sum it up")
        self.assertEqual(_own_words("[Attached file: a.txt]\nsend it to Ana"), "")
        self.assertEqual(_own_words("reply to Ana"), "reply to Ana")

    def test_a_click_by_coordinates_is_checked_by_what_is_under_it(self):
        box = Toolbox(self.work, self.config.home, self.skills, sees=True)
        click = {"action": "click", "monitor": 1, "x": 10, "y": 10}
        with mock.patch("argos.screen.monitors", return_value=[(0, 0, 800, 600)]), \
                mock.patch("argos.uia.at") as under:
            under.return_value = (["Delete", "Delete repository"], False)
            self.assertTrue(box.forced("computer", click))
            self.assertIn('on "Delete"', box.preview("computer", click))
            self.assertFalse(box.forced("computer", {**click, "action": "type", "text": "hello"}))
            under.return_value = (["How we send parcels across the country, a long article title that is not a button"], False)
            self.assertFalse(box.forced("computer", click))
            under.return_value = (["Password"], True)
            self.assertTrue(box.forced("computer", {**click, "action": "type", "text": "secret"}))
            self.assertFalse(box.forced("computer", click))
            under.side_effect = OSError("no answer")
            self.assertFalse(box.forced("computer", click))

    def test_more_words_are_added_in_a_file_of_the_user(self):
        box = Toolbox(self.work, self.config.home, self.skills, sees=True)
        self.assertFalse(box.phrases.risky("Façade"))
        (self.config.home / "phrases.json").write_text(json.dumps(
            {"risky": ["façade"], "harmless": ["preview façade"], "commands": {"volume_set": ["crank it to {number}"]},
             "numbers": {"a dozen": 12}, "replies": {"done": "All set."}, "wake": ["merlin"],
             "corrections": {"git hab": "GitHub"}}), encoding="utf-8")
        words = box.phrases
        self.assertTrue(words.risky("Paint FACADE"))
        self.assertFalse(words.risky("Preview façade"))
        self.assertTrue(words.risky("Delete"))  # English stays
        self.assertEqual(words.match("Crank it to a dozen."), ("volume_set", {"number": 12}))
        self.assertEqual((words.reply("done"), words.reply("stopped")), ("All set.", "Stopped."))
        self.assertEqual(words.called("Merlin, hello"), "hello")
        self.assertEqual(words.correct("push to Git Hab now"), "push to GitHub now")
        (self.config.home / "phrases.json").write_text("{broken", encoding="utf-8")
        self.assertTrue(words.risky("Delete"))  # a broken file is ignored, not fatal

    def test_click_name_clicks_the_centre_of_the_named_control(self):
        box = Toolbox(self.work, self.config.home, self.skills, sees=True)
        with mock.patch("argos.uia.foreground", return_value=77), mock.patch("argos.control._guard"), \
                mock.patch("argos.control._user32"), mock.patch("argos.uia.controls", return_value=self.ITEMS), \
                mock.patch("argos.hands.perform") as perform, mock.patch("argos.screen.settled"), mock.patch("argos.screen.grab"), \
                mock.patch("argos.screen.picture"), mock.patch("argos.screen.encode", return_value="picture"), \
                mock.patch("argos.windows.monitor", return_value=1), \
                mock.patch("argos.hands.watching"), mock.patch("argos.hands.stay"), \
                mock.patch("argos.uia.press", return_value=False):
            text, images = box.run("computer", {"action": "click_name", "text": "Save", "amount": 1})
        perform.assert_called_once_with("click", (412, 88))
        self.assertEqual(images, ["picture"])
        self.assertIn('Clicked Button "Save"', text)
        with mock.patch("argos.uia.foreground", return_value=77), mock.patch("argos.control._guard"), \
                mock.patch("argos.control._user32"), mock.patch("argos.uia.controls", return_value=self.ITEMS):
            with self.assertRaisesRegex(ToolError, "2 controls named"):
                box.run("computer", {"action": "click_name", "text": "Save"})

    def test_the_argos_window_is_never_listed_or_clicked(self):
        box = Toolbox(self.work, self.config.home, self.skills, sees=True)
        with mock.patch("argos.uia.foreground", return_value=77), \
                mock.patch("argos.control._guard", side_effect=ValueError("The Argos window is in the way")), \
                mock.patch("argos.control._user32"), mock.patch("argos.uia.controls") as read:
            with self.assertRaisesRegex(ToolError, "Argos window"):
                box.run("computer", {"action": "controls"})
        read.assert_not_called()


class SpokenCommands(Base):
    def setUp(self):
        super().setUp()
        self.words = Phrases(self.config.home)

    def test_only_a_whole_sentence_is_a_command(self):
        for said, command, values in (
                ("Stop!", "stop", {}), ("What time is it?", "time", {}), ("Please, volume to forty percent.", "volume_set", {"number": 40}),
                ("Open Visual Studio Code, please", "open", {"name": "Visual Studio Code"}),
                ("Type See you at 5, OK", "type", {"text": "See you at 5, OK"}),
                ("Remind me in 20 minutes to call Ana.", "remind_minutes", {"number": 20, "text": "call Ana"}),
                ("Click on Save", "click", {"name": "Save"}), ("OPEN A NEW TAB", "new_tab", {})):
            with self.subTest(said):
                self.assertEqual(self.words.match(said), (command, values))
        for said in ("Stop the server and fix the port", "Tell me why the time is wrong", "", "...", "please"):
            with self.subTest(said):
                self.assertIsNone(self.words.match(said))

    def test_the_wake_word_counts_at_the_start_and_forgives_one_letter(self):
        self.assertEqual(self.words.called("Argos, open the notes."), "open the notes.")
        self.assertEqual(self.words.called("Hey Argos!"), "")
        self.assertEqual(self.words.called("Arbos, open it"), "open it")
        for said in ("I told Argos to stop", "Cargos are late", "Arctic fox", "Hello there"):
            with self.subTest(said):
                self.assertIsNone(self.words.called(said))


class StopKey(unittest.TestCase):
    """Esc twice or a hand on the mouse stops computer actions. Fake clock, presses and pointer: no real input."""

    def guard(self, presses=(), pointer=(0, 0)):
        from collections import deque
        clock = [100.0]
        keys, where = deque(presses), [pointer]
        guard = control.Guard(lambda vk: bool(keys and keys.popleft()), lambda: where[0],
                              clock=lambda: clock[0])
        return guard, clock, keys, where

    def test_two_escapes_close_together_stop_and_one_does_not(self):
        guard, clock, keys, _ = self.guard()
        keys.extend([True])
        guard.look()
        self.assertEqual(guard.why, "")
        clock[0] += 2.0  # too late to pair with the first one
        keys.extend([True])
        guard.look()
        self.assertEqual(guard.why, "")
        keys.extend([True])
        guard.look()
        self.assertIn("Esc twice", guard.why)
        with self.assertRaises(control.Stopped):
            guard.check()

    def test_our_own_pointer_moves_do_not_stop_but_the_users_do(self):
        guard, _, _, where = self.guard(pointer=(10, 10))
        guard.move((500, 300), lambda: where.__setitem__(0, (500, 300)))
        guard.look()
        self.assertEqual(guard.why, "")
        where[0] = (500 + control.MOVED_PX, 300)  # just inside the tolerance
        guard.look()
        self.assertEqual(guard.why, "")
        where[0] = (500 + control.MOVED_PX + 1, 300)
        guard.look()
        self.assertIn("moved the mouse", guard.why)

    def test_our_own_escape_from_a_key_action_is_ignored(self):
        guard, clock, keys, _ = self.guard()
        guard.ignore_escape(0.5)
        keys.extend([True, True])
        guard.look()
        guard.look()
        self.assertEqual(guard.why, "")


class TextPlace(unittest.TestCase):
    def test_each_piece_of_text_keeps_its_centre(self):
        reader = mock.Mock(return_value=[([[10, 20], [30, 20], [30, 40], [10, 40]], "Save", 0.9)])
        eyes = Eyes("unused")
        with mock.patch.object(Eyes, "_module", return_value=mock.Mock(TextReader=mock.Mock(return_value=reader))):
            self.assertEqual(eyes.read(None), [("Save", 20, 30)])

    def test_the_report_for_a_model_without_sight_has_the_places(self):
        fake = mock.Mock(config=mock.Mock(data={"vision": {"ocr": True, "describe": False}}),
                         read=mock.Mock(return_value=[("Save", 412, 88)]))
        report = vision.Vision.analyze(fake, mock.Mock(shape=(176, 320, 3)), objects=False)
        self.assertIn("Save (412, 88)", report)


class Memory(Base):
    def test_notes_are_added_changed_and_limited(self):
        home = self.config.home
        change = lambda **args: memory.change(home, "c1", args)
        change(action="add", scope="global", text="- Answers in Spanish")
        change(action="add", scope="chat", text="- Working on the parser")
        change(action="add", scope="chat", text="- Working on the parser")
        self.assertEqual(memory.read(home, "chat", "c1"), "- Working on the parser\n")
        change(action="replace", scope="chat", old="parser", text="lexer")
        self.assertIn("lexer", memory.prompt(home, "c1"))
        self.assertNotIn("lexer", memory.prompt(home, "other"))
        self.assertIn("Spanish", memory.prompt(home, "other"))
        change(action="remove", scope="chat", old="- Working on the lexer")
        self.assertFalse(memory.path(home, "chat", "c1").is_file())
        for bad in ({"action": "add", "scope": "disk", "text": "x"}, {"action": "drop", "scope": "chat"},
                    {"action": "remove", "scope": "global", "old": "not there"},
                    {"action": "add", "scope": "global", "text": "x" * memory.LIMIT}):
            with self.assertRaises(ValueError):
                change(**bad)
        with self.assertRaises(ValueError):
            memory.path(home, "chat", "../global")


class RunClock(unittest.TestCase):
    def test_every_screen_counts_from_the_servers_figure(self):
        feed = remote.Feed()
        self.assertEqual(feed.elapsed(), 0)
        feed.begin(0)
        feed.began -= 12.5  # a run that began twelve and a half seconds ago
        self.assertAlmostEqual(feed.elapsed(), 12.5, delta=0.3)
        feed.put({"type": "stats", "took": 12.5})
        self.assertEqual(feed.elapsed(), 0)  # the figure is in the stats now: counting it again would double it
        feed.begin(0)
        feed.put(None)
        self.assertEqual(feed.elapsed(), 0)


class MemoryInUse(Base):
    def test_a_note_the_model_saves_reaches_the_next_message(self):
        fake = FakeModel()
        self.addCleanup(fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": fake.url, "context": 16384})
        self.config.data["active"] = "fake"
        app = App(self.config)
        fake.openai(calls=[("memory", {"action": "add", "scope": "chat", "text": "- Uses tabs"})])
        fake.openai("Noted.")
        fake.openai("Tabs.")
        asked = []
        for text in ("I use tabs", "What do I use?"):
            app.agent.run(text, [], lambda event: None, lambda *a: asked.append(a) or "deny")
        self.assertEqual(asked, [])  # writing a note does not need permission
        self.assertNotIn("Uses tabs", fake.requests[0][2]["messages"][0]["content"])
        self.assertIn("- Uses tabs", fake.requests[2][2]["messages"][0]["content"])
        self.assertEqual(app.state()["memory"], {"global": "", "chat": "- Uses tabs\n"})
        app.save_chat()
        app.action("/api/chat/delete", {"id": app.chat_id})
        self.assertEqual(list((self.config.home / "memory" / "chats").glob("*.md")), [])


class Desktop(Base):
    KEY = r"Software\ArgosTest"  # never the real Run key

    def test_native_window_is_preferred_once_built(self):
        native = self.work / "argos-gui.exe"
        native.write_bytes(b"")
        url = "http://localhost:1/#token"
        with mock.patch.object(desktop, "NATIVE", native), mock.patch.object(desktop.subprocess, "Popen") as run:
            with mock.patch.dict(desktop.os.environ, {"ARGOS_WEB": ""}):
                desktop.open_window(url, self.work / "browser")
            self.assertEqual(run.call_args.args[0], [str(native), url])
            with mock.patch.dict(desktop.os.environ, {"ARGOS_WEB": "1"}), \
                    mock.patch.object(desktop, "browser", return_value="chrome.exe"):
                desktop.open_window(url, self.work / "browser")
            self.assertEqual(run.call_args.args[0][0], "chrome.exe")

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


class WithModel(Base):
    def setUp(self):
        super().setUp()
        self.fake = FakeModel()
        self.addCleanup(self.fake.close)
        self.config.save_profile({"name": "fake", "type": "openai", "url": self.fake.url, "context": 8000})
        self.config.data["active"] = "fake"
        self.events = []


class HiddenSecrets(WithModel):
    KEY = "sk-ant-" + "api03-" + "Zx9" * 12  # built here so no scanner takes the test for a leak

    def test_marks_keys_and_cards_but_not_plain_numbers(self):
        text = f"key={self.KEY} card 4111 1111 1111 1111 order 1234 5678 9012 3456 id 4111111111111111"
        hidden = redact.hide(text)
        self.assertNotIn(self.KEY, hidden)
        self.assertNotIn("4111 1111 1111 1111", hidden)
        self.assertIn("1234 5678 9012 3456", hidden)  # fails the Luhn check: not a card
        self.assertIn("4111111111111111", hidden)
        self.assertEqual(redact.restore({"content": hidden})["content"], text)

    def test_only_models_on_other_computers(self):
        for url, far in (("http://localhost:8080", False), ("http://127.0.0.1:1234/v1", False),
                         ("http://192.168.1.20:11434", False), ("https://api.anthropic.com", True),
                         ("https://api.openai.com/v1", True)):
            self.assertEqual(redact.remote(url), far, url)

    def test_cloud_model_never_sees_the_key_and_the_file_gets_it(self):
        (self.work / ".env").write_text(f"KEY={self.KEY}\n")
        self.config.data["free_mode"] = True
        self.fake.openai(calls=[("read_file", {"path": ".env"})])
        self.fake.openai(calls=[("edit_file", {"path": ".env", "old": "KEY=", "new": "API_KEY="})])
        self.fake.openai("Done.")
        with mock.patch.object(redact, "remote", return_value=True):
            agent = Agent(self.config, self.skills)
            agent.run("rename the key", [], self.events.append, lambda *a: "allow")
            seen = json.dumps([body for _, _, body in self.fake.requests])
            self.assertNotIn(self.KEY, seen)
            self.assertIn("[hidden secret", seen)
            # The model copies the mark into a file: the real key is written
            mark = redact.hide(self.KEY)
            self.fake.openai(calls=[("write_file", {"path": "copy.txt", "content": f"K={mark}"})])
            self.fake.openai("Done.")
            agent.run("copy it", [], self.events.append, lambda *a: "allow")
        self.assertEqual((self.work / ".env").read_text(), f"API_KEY={self.KEY}\n")
        self.assertEqual((self.work / "copy.txt").read_text(), f"K={self.KEY}")

    def test_off_sends_everything(self):
        self.config.data["app"]["hide_secrets"] = False
        self.fake.openai(f"Your key is {self.KEY}")
        with mock.patch.object(redact, "remote", return_value=True):
            Agent(self.config, self.skills).run(f"use {self.KEY}", [], self.events.append, lambda *a: "allow")
        self.assertIn(self.KEY, json.dumps(self.fake.requests[0][2]))

    def test_unknown_mark_is_not_written(self):
        self.config.data["free_mode"] = True
        self.fake.openai(calls=[("write_file", {"path": "x.txt", "content": "[hidden secret 0123456789]"})])
        self.fake.openai("Done.")
        agent = Agent(self.config, self.skills)
        agent.run("write", [], self.events.append, lambda *a: "allow")
        self.assertFalse((self.work / "x.txt").exists())
        self.assertIn("earlier session", agent.messages[2]["content"])


class LastingRules(WithModel):

    def test_rules_match_only_what_they_name(self):
        rule = rule_for("run_command", {"command": "git status -s"})
        self.assertEqual(rule, {"tool": "run_command", "match": "git status"})
        self.assertEqual(rule_for("run_command", {"command": "python C:/x.py"})["match"], "python")
        for chained in ("git status; Remove-Item x", "git status | Out-File a", "git status (Remove-Item x)",
                        "git status $(rm x)", "git status\nRemove-Item x", "git status && del x", "git status > a"):
            self.assertIsNone(rule_for("run_command", {"command": chained}), chained)
            self.assertFalse(rule_allows([rule], "run_command", {"command": chained}), chained)
        self.assertTrue(rule_allows([rule], "run_command", {"command": "git  status"}))
        self.assertTrue(rule_allows([rule], "run_command", {"command": "git status --short"}))
        self.assertFalse(rule_allows([rule], "run_command", {"command": "git statusx"}))
        self.assertFalse(rule_allows([rule], "run_command", {"command": "git push"}))
        page = rule_for("web_fetch", {"url": "https://docs.python.org/3/library/re.html"})
        self.assertTrue(rule_allows([page], "web_fetch", {"url": "https://docs.python.org/3/"}))
        self.assertFalse(rule_allows([page], "web_fetch", {"url": "https://python.org.evil.com/"}))
        self.assertIsNone(rule_for("write_file", {"path": "a"}))

    def test_saved_rule_skips_the_question_in_a_new_chat(self):
        self.fake.openai(calls=[("web_search", {"query": "a"})])
        self.fake.openai("Done.")
        asked = []
        with mock.patch("argos.web_tools.search", return_value="result"):
            Agent(self.config, self.skills).run("search", [], self.events.append, lambda *a: asked.append(a) or "rule")
            self.assertEqual(asked[0][3], "web searches")
            self.assertEqual(self.config.data["allow_rules"], [{"tool": "web_search", "match": ""}])
            self.fake.openai(calls=[("web_search", {"query": "b"})])
            self.fake.openai("Done.")
            Agent(self.config, self.skills).run("again", [], self.events.append, lambda *a: asked.append(a) or "deny")
        self.assertEqual(len(asked), 1)


class PlanMode(WithModel):

    def test_only_looks_until_the_plan_is_approved(self):
        self.config.data["free_mode"] = True
        self.fake.openai(calls=[("write_file", {"path": "a.txt", "content": "x"})])
        self.fake.openai(calls=[("propose_plan", {"plan": "1. Write a.txt"})])
        self.fake.openai(calls=[("write_file", {"path": "a.txt", "content": "x"})])
        self.fake.openai("Done.")
        asked = []
        agent = Agent(self.config, self.skills)
        agent.planning = True
        agent.run("make a.txt", [], self.events.append, lambda *a: asked.append(a) or "allow")
        first = {t["function"]["name"] for t in self.fake.requests[0][2]["tools"]}
        self.assertIn("propose_plan", first)
        self.assertNotIn("write_file", first)
        self.assertIn("plan mode is on", agent.messages[2]["content"])
        self.assertEqual([a[1] for a in asked], ["propose_plan"])  # asked even in free mode
        self.assertFalse(agent.planning)
        later = {t["function"]["name"] for t in self.fake.requests[2][2]["tools"]}
        self.assertIn("write_file", later)
        self.assertNotIn("propose_plan", later)
        self.assertEqual((self.work / "a.txt").read_text(), "x")
        self.assertIn({"type": "plan_mode", "on": False}, self.events)

    def test_rejected_plan_keeps_the_mode(self):
        self.fake.openai(calls=[("propose_plan", {"plan": "1. Delete everything"})])
        self.fake.openai("What should change?")
        agent = Agent(self.config, self.skills)
        agent.planning = True
        agent.run("clean up", [], self.events.append, lambda *a: "deny")
        self.assertTrue(agent.planning)
        self.assertIn("did not approve", agent.messages[2]["content"])


class GoalMode(WithModel):
    def setUp(self):
        super().setUp()
        waits = mock.patch("argos.goal.WAITS", ())  # a test that runs out of replies fails at once
        waits.start()
        self.addCleanup(waits.stop)

    def go(self, text="/goal make a.txt", agent=None, ask=lambda *a: "allow"):
        self.config.data["free_mode"] = True
        agent = agent or Agent(self.config, self.skills)
        agent.run(text, [], self.events.append, ask)
        return agent

    def notices(self):
        return " | ".join(e["text"] for e in self.events if e["type"] == "notice")

    def test_it_goes_on_until_the_goal_is_reached_and_checked(self):
        self.config.data["app"]["step_limit"] = 2  # a goal has no limit
        self.fake.openai("I will start soon.")
        self.fake.openai(calls=[("goal_reached", {"evidence": "I think it is there"})])
        self.fake.openai("NOT REACHED: nothing shows that a.txt exists.")
        self.fake.openai(calls=[("write_file", {"path": "a.txt", "content": "x"})])
        self.fake.openai(calls=[("goal_reached", {"evidence": "write_file said so"})])
        self.fake.openai("REACHED. The file was written.")
        self.fake.openai("a.txt is ready.")
        agent = self.go()
        self.assertEqual((self.work / "a.txt").read_text(), "x")
        self.assertEqual(self.fake.replies, [])
        self.assertEqual(agent.messages[-1]["content"], "a.txt is ready.")
        self.assertEqual((agent.goal, agent.messages[0]["content"], agent.messages[0]["goal"]), ("", "make a.txt", "make a.txt"))
        first, judged, last = (self.fake.requests[n][2] for n in (0, 2, -1))
        self.assertIn("make a.txt", first["messages"][0]["content"])
        self.assertIn("goal_reached", {t["function"]["name"] for t in first["tools"]})
        self.assertFalse(judged.get("tools"))  # the check only reads
        self.assertIn("I think it is there", judged["messages"][-1]["content"])
        self.assertNotIn("goal_reached", {t["function"]["name"] for t in last["tools"]})
        self.assertIn("nothing shows that a.txt exists", next(m["content"] for m in agent.messages if m["role"] == "tool"))
        self.assertEqual([e["on"] for e in self.events if e["type"] == "goal"], [True, False])

    def test_one_that_leads_nowhere_pauses_and_can_be_taken_up_again(self):
        from argos import goal

        for _ in range(goal.IDLE):
            self.fake.openai("Shall I go on?")
        agent = self.go()
        self.assertEqual((self.fake.replies, agent.goal), ([], ""))
        self.assertIn("Paused", self.notices())
        for _ in range(goal.IDLE + 1):  # the first is not a repetition
            self.fake.openai(calls=[("list_dir", {"path": "."})])
        self.go("/goal", agent)
        self.assertEqual(self.fake.replies, [])
        self.assertIn("make a.txt", self.fake.requests[-1][2]["messages"][0]["content"])
        self.assertIn(goal.AGAIN, [m["content"] for m in agent.messages])

    def test_the_button_makes_a_goal_of_the_next_message_and_gives_it_up(self):
        agent = Agent(self.config, self.skills)
        self.assertEqual(agent.aim(True), {"on": True, "text": ""})

        def ask(*args, **more):
            agent.aim(False)  # the user gives it up meanwhile
            return "b"

        self.fake.openai(calls=[("ask_user", {"question": "Which?", "options": ["a", "b"]})])
        self.fake.openai("Then b.")
        self.go("make a.txt", agent, ask)
        self.assertEqual((self.fake.replies, agent.goal, agent.aiming), ([], "", False))
        self.assertIn({"type": "goal", "on": True, "text": "make a.txt"}, self.events)
        self.fake.openai("Hello.")
        self.go("hi", agent)  # an ordinary message ends as always
        self.assertEqual(self.fake.replies, [])

    def test_the_command_alone_or_off_asks_the_model_nothing(self):
        self.go("/goal")
        self.go("/goal off")
        self.assertEqual(self.fake.requests, [])
        self.assertIn("Say what the goal is", self.notices())

    def test_it_waits_for_a_model_that_cannot_be_reached_but_not_for_a_refusal(self):
        self.fake.replies.append((503, "busy"))
        self.fake.openai(calls=[("goal_reached", {"evidence": "seen"})])
        self.fake.openai("REACHED")
        self.fake.openai("Ready.")
        with mock.patch("argos.goal.WAITS", (0, 0)):
            self.go()
            self.assertEqual(self.fake.replies, [])
            self.assertIn("Trying again", self.notices())
            self.fake.replies.append((401, "bad key"))
            with self.assertRaises(providers.ProviderError):
                self.go()
        self.assertIn("not reached yet", self.notices())

    def test_a_check_that_says_nothing_is_told_to_the_user(self):
        from argos import goal

        self.assertEqual(goal.verdict("**NOT REACHED** - tests fail"), (False, "tests fail"))
        self.assertEqual(goal.verdict("REACHED.")[0], True)
        self.fake.openai(calls=[("goal_reached", {"evidence": "seen"})])
        self.fake.openai("Hmm.")
        self.fake.openai("Ready.")
        self.go()
        self.assertIn("gave no answer", self.notices())


def claude(text="", calls=(), read=1000, cached=0, kept=0, written=10):
    events = [{"type": "message_start", "message": {"usage": {
        "input_tokens": read, "cache_read_input_tokens": cached, "cache_creation_input_tokens": kept}}}]
    if text:
        events.append({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}})
    for number, (name, args) in enumerate(calls, 1):
        events += [{"type": "content_block_start", "index": number, "content_block": {"type": "tool_use", "id": f"t{number}", "name": name}},
                   {"type": "content_block_delta", "index": number, "delta": {"type": "input_json_delta", "partial_json": json.dumps(args)}}]
    return 200, sse(*events, {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": written}})


class Spending(WithModel):
    MODEL = "claude-sonnet-5-5"  # 2 dollars read, 10 written, a twentieth from the cache

    def setUp(self):
        super().setUp()
        self.config.save_profile({"name": "fake", "type": "anthropic", "url": self.fake.url, "model": self.MODEL, "context": 100000,
                                  "price": ["2", "10"]})

    def go(self, text, agent=None):
        agent = agent or Agent(self.config, self.skills)
        agent.run(text, [], self.events.append, lambda *a: "allow")
        return agent

    def bodies(self):
        return [body for path, _, body in self.fake.requests if path == "/v1/messages"]

    def test_prices(self):
        profile = {"type": "anthropic", "url": "https://api.anthropic.com", "model": self.MODEL}
        used = {"input": 1_000_000, "cached": 800_000, "kept": 100_000, "output": 100_000}
        self.assertAlmostEqual(spending.cost(profile, used), 0.2 + 0.8 * 2 * 0.05 + 0.1 * 2 * 1.25 + 1)
        dated = {**profile, "model": "claude-haiku-4-5-20251001"}
        self.assertEqual(spending.rates(dated)[:2], (1, 5))
        self.assertIsNone(spending.rates({**profile, "model": "claude-sonnet-5-9"}))  # not taken for its elder
        long = {**profile, "model": "claude-haiku-5-5"}
        self.assertAlmostEqual(spending.cost(long, {"input": 200_000}), 0.1)
        self.assertAlmostEqual(spending.cost(long, {"input": 100_000}), 0.01)
        self.assertEqual(spending.cost({"type": "openai", "url": "http://localhost:1/v1"}, used), 0)
        self.assertIsNone(spending.cost({"type": "openai", "url": "https://api.openai.com/v1", "model": "x"}, used))
        self.assertEqual(spending.price(["1,5", " 3 "]), [1.5, 3.0])
        self.assertIsNone(spending.price(["", None]))
        for wrong in (["1", ""], ["a", "b"], ["-1", "2"], ["nan", "2"]):
            self.assertRaises(ValueError, spending.price, wrong)

    def test_what_is_repeated_is_marked_and_stays_the_same(self):
        self.fake.replies += [claude(calls=[("list_dir", {"path": "."})]), claude("Empty."), claude("Hello.")]
        with mock.patch("argos.agent.git_state", side_effect=["\n\n[Git] one", "\n\n[Git] two"]):
            agent = self.go("look")
            self.go("hi", agent)
        first, second, third = self.bodies()
        mark = {"type": "ephemeral"}

        def plain(blocks):
            return [{k: v for k, v in b.items() if k != "cache_control"} for b in blocks]

        for body in (first, second, third):
            self.assertEqual(body["system"][0]["cache_control"], mark)
            self.assertEqual(body["messages"][-1]["content"][-1]["cache_control"], mark)
        self.assertEqual(second["messages"][0]["content"][-1]["cache_control"], mark)
        # A new state of the folder must not change what was already sent
        self.assertEqual((first["system"], first["tools"]), (third["system"], third["tools"]))
        self.assertEqual([plain(m["content"]) for m in second["messages"]], [plain(m["content"]) for m in third["messages"][:3]])
        self.assertIn("[Git] two", third["messages"][-1]["content"][0]["text"])
        self.assertEqual(agent.messages[0]["content"], "look")  # the user does not see it

    def test_a_trimmed_history_keeps_its_beginning(self):
        agent = Agent(self.config, self.skills)
        agent.messages = [{"role": "user", "content": "go"}]
        for n in range(12):
            agent.messages += [{"role": "assistant", "content": "", "tool_calls": [{"id": str(n), "name": "x", "args": {}}]},
                               {"role": "tool", "id": str(n), "name": "x", "content": "z" * 3000}]
        budget, seen, trims = 9000, [], 0
        for n in range(12, 20):
            history, _ = agent._fit(budget)
            if not agent.fitted:
                trims += 1
                agent.fitted = list(agent.messages), [dict(m) for m in history], budget
            seen.append(history)
            self.assertLessEqual(sum(agent_module.size(m) for m in history), budget)
            agent.messages += [{"role": "assistant", "content": "", "tool_calls": [{"id": str(n), "name": "x", "args": {}}]},
                               {"role": "tool", "id": str(n), "name": "x", "content": "z" * 900}]
        self.assertLess(trims, 4)
        same = sum(later[:len(earlier)] == earlier for earlier, later in zip(seen, seen[1:]))
        self.assertGreaterEqual(same, 5)
        del agent.messages[5:]  # rewound: the old copy is of no use
        self.assertEqual(agent._fit(budget)[0], agent.messages)

    def test_the_cost_is_told_and_kept(self):
        self.fake.replies.append(claude("Hello.", read=100_000, cached=400_000, written=1000))
        agent = self.go("hi")
        cost = 0.2 + 0.8 * 0.05 + 0.01
        self.assertAlmostEqual(agent.messages[-1]["stats"]["cost"], cost)
        self.assertEqual(agent.messages[-1]["stats"]["cached"], 400_000)
        self.assertAlmostEqual(self.config.ledger.today(), cost)
        self.assertAlmostEqual(spending.Ledger(self.config.home).month(), cost)

    def test_an_answer_stops_at_its_limit_and_can_go_on(self):
        self.config.data["app"]["spend_answer"] = 0.5
        for _ in range(3):
            self.fake.replies.append(claude(calls=[("list_dir", {"path": "."})], read=150_000))
        agent = self.go("/goal make a.txt")
        self.assertEqual(len(self.bodies()), 2)
        notices = " | ".join(e["text"] for e in self.events if e["type"] == "notice")
        self.assertIn("the limit is $0.50", notices)
        self.assertIn("Type /goal to go on", notices)
        self.assertIn("tool", [m["role"] for m in agent.messages[-2:]])  # every call has its result
        self.fake.replies[:] = [claude("Going on.", read=1)] * 9
        self.go("/goal", agent)
        self.assertGreater(len(self.bodies()), 2)

    def test_a_day_has_its_own_limit(self):
        self.config.data["app"].update(spend_answer=0, spend_day=1)
        self.config.ledger.add(1.2)
        self.go("hi")
        self.assertEqual(self.bodies(), [])
        self.assertIn("the limit of a day is $1.00", " ".join(e.get("text", "") for e in self.events))

    def test_helpers_count_too(self):
        self.fake.replies += [claude(calls=[("task", {"prompt": "look"})], read=100_000), claude("Seen.", read=100_000),
                              claude("Done.", read=100_000)]
        agent = self.go("ask a helper")
        self.assertAlmostEqual(agent.messages[-1]["stats"]["cost"], 0.6 + 0.0003)

    def test_a_price_nobody_knows_is_said(self):
        self.config.save_profile({"name": "fake", "type": "anthropic", "url": self.fake.url, "model": "other", "context": 100000, "price": None})
        self.fake.replies.append(claude("Hello."))
        with mock.patch("argos.redact.remote", return_value=True):
            self.go("hi")
        self.assertIn("price of fake is not known", " ".join(e.get("text", "") for e in self.events))

    def test_the_settings(self):
        app = App(self.config)
        self.addCleanup(app.close)
        app.app_settings({"spend_answer": "2,5", "spend_day": "10"})
        self.assertEqual((self.config.data["app"]["spend_answer"], self.config.data["app"]["spend_day"]), (2.5, 10))
        self.assertRaises(ValueError, app.app_settings, {"spend_day": "nan"})
        self.assertRaises(ValueError, app.app_settings, {"spend_day": "-1"})
        self.config.save_profile({"name": "fake", "type": "anthropic", "url": self.fake.url})  # an older window says nothing of it
        self.assertEqual(self.config.profile("fake")["price"], [2.0, 10.0])
        self.assertEqual(app.state()["spending"], {"today": 0.0, "month": 0.0})


PAGES = {
    "/": """<title>Shop</title><h1>Welcome</h1><p>A <b>bold</b> word</p><p style="display:none">NOT SEEN</p>
<label>Size <select id=s><option>Small<option>Large</select></label><label>Your name <input id=n></label><input type=password placeholder=Password>
<button onclick="out.textContent='Hello '+n.value+' '+s.value+' '+event.isTrusted">Greet</button><p id=out></p>
<button onclick="out.textContent='Answer '+confirm('Sure?')">Question</button><button onclick="out.textContent='It is gone'">Delete account</button>
<form action="/paid"><input name=q aria-label=Coupon><button>Pay now</button></form><a href="/elsewhere">Partner</a>""",
    "/paid": "<title>Paid</title><p>Thank you</p>", "/other": "<title>Other</title><p>Another site</p><button>Greet</button>",
    "/long": "<title>Long</title>" + "".join(f"<p>Line number {i} of the page</p>" for i in range(3000))}


@unittest.skipUnless(desktop.browser(), "needs Edge, Brave or Chrome")
class OwnBrowser(WithModel):
    """With a real browser that has no window, and pages of this PC."""

    @classmethod
    def setUpClass(cls):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/elsewhere":
                    self.send_response(302)
                    self.send_header("Location", f"http://other.localhost:{cls.server.server_port}/other")
                    self.end_headers()
                    return
                self.send_response(200 if path in PAGES else 404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(PAGES.get(path, "").encode())

        cls.server = ThreadingHTTPServer(("localhost", 0), Handler)
        cls.url = f"http://localhost:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(home.cleanup)
        cls.web = Browser(home.name, headless=True)
        cls.addClassCleanup(cls.web.close)

    def setUp(self):
        super().setUp()
        self.box = Toolbox(self.work, self.config.home, self.skills)
        self.box.browser = self.web

    def do(self, action, **args):
        args = {"action": action, **args}
        self.forced = self.box.forced("browser", args)
        text = self.box.run("browser", args)
        return text[0] if isinstance(text, tuple) else text

    def n(self, name):
        return next(int(found.group(1)) for line in self.web.lines if (found := re.search(r'\[(\d+)\] [^\["]*"[^"]*' + re.escape(name), line)))

    def test_reads_fills_in_and_presses(self):
        page = self.do("open", url=self.url)
        self.assertIn("# Welcome", page)
        self.assertIn("bold", page)
        self.assertNotIn("NOT SEEN", page)
        self.assertNotIn("Large", page.split("options")[0])  # a list is called by its label, without its options
        after = self.do("steps", steps=[{"action": "type", "n": self.n("Your name"), "text": "Zoë €"},
                                        {"action": "select", "n": self.n("Size"), "text": "large"},
                                        {"action": "click", "n": self.n("Greet")}])
        self.assertIn("Hello Zoë € Large true", after)
        self.assertNotIn("Welcome", after)  # only what is new
        self.assertIn("Answer false", self.do("click", n=self.n("Question")))
        self.assertIn("Welcome", self.do("read"))

    def test_what_it_refuses(self):
        self.do("open", url=self.url)
        with self.assertRaisesRegex(ToolError, "written by the user"):
            self.do("type", n=self.n("Password"), text="x")
        for wrong in ("file:///C:/Windows/win.ini", f"localhost:{self.web.port}/json"):
            self.assertRaises(ToolError, self.do, "open", url=wrong)
        with self.assertRaisesRegex(ToolError, "not on the page any more"):
            self.do("click", n=99999)

    def test_pressing_what_pays_or_deletes_is_always_asked(self):
        self.do("open", url=self.url)
        delete, coupon = self.n("Delete account"), self.n("Coupon")
        self.assertTrue(self.box.forced("browser", {"action": "click", "n": delete}))
        self.assertIn("Delete account", self.box.preview("browser", {"action": "click", "n": delete}))
        self.assertTrue(self.box.forced("browser", {"action": "type", "n": coupon, "text": "x", "enter": True}))
        self.assertIn("Pay now", self.box.preview("browser", {"action": "type", "n": coupon, "text": "x", "enter": True}))
        self.assertFalse(self.box.forced("browser", {"action": "type", "n": coupon, "text": "x"}))
        # An Enter that comes after a step could not be seen before: it stops there
        with self.assertRaisesRegex(ToolError, "Pay now"):
            self.do("steps", steps=[{"action": "type", "n": coupon, "text": "x"}, {"action": "key", "text": "enter"}])
        self.assertIn("Coupon", self.do("read"))
        self.assertIn("Thank you", self.do("type", n=coupon, text="x", enter=True))  # after the yes

    def test_free_mode_still_asks_for_it(self):
        self.config.data["free_mode"] = True
        self.do("open", url=self.url)
        self.fake.openai(calls=[("browser", {"action": "click", "n": self.n("Delete account")})])
        self.fake.openai("Not done.")
        agent, asked = Agent(self.config, self.skills), []
        agent.browser = self.web
        agent.run("delete it", [], self.events.append, lambda *a: asked.append(a) or "deny")
        self.assertIn("Delete account", asked[0][2])
        self.assertEqual(len(asked[0]), 3)  # no lasting rule is offered
        self.assertNotIn("It is gone", self.do("read"))

    def test_one_yes_per_site_and_steps_stop_on_another(self):
        self.do("open", url=self.url)
        click = {"action": "click", "n": self.n("Partner")}
        self.assertEqual(self.box.sites(click), {"localhost"})
        self.assertEqual(rule_for("browser", click, self.box.sites(click)), {"tool": "browser", "match": "localhost"})
        rules = [{"tool": "browser", "match": "example.com"}]
        for url, allowed in (("https://shop.example.com/a", True), ("example.com", True), ("https://badexample.com", False), ("", False)):
            args = {"action": "open", "url": url}
            self.assertEqual(rule_allows(rules, "browser", args, self.box.sites(args)), allowed, url)
        both = {"steps": [{"action": "open", "url": "example.com"}, {"action": "open", "url": "example.org"}]}
        self.assertFalse(rule_allows(rules, "browser", both, self.box.sites(both)))
        with mock.patch("argos.tools._covers", lambda match, host: match == host):  # other.localhost is not under localhost here
            after = self.do("steps", steps=[click, {"action": "click", "n": 1}])
        self.assertIn("Stopped after step 1: it led to another site, other.localhost", after)

    def test_a_long_page_comes_in_parts_and_a_picture_can_be_seen(self):
        first = self.do("open", url=self.url + "/long")
        self.assertIn("Line number 0 ", first)
        self.assertRegex(first, r"Part 1 of \d+")
        parts = [first, *(self.do("read", part=n) for n in range(2, int(re.search(r"Part 1 of (\d+)", first).group(1)) + 1))]
        whole = "\n".join(parts)
        self.assertTrue(all(f"Line number {i} of" in whole for i in range(3000)))
        self.box.sees = True
        text, images = self.box.run("browser", {"action": "screenshot"})
        self.assertTrue(base64.b64decode(images[0]).startswith(b"\xff\xd8"))
        self.box.sees = False
        self.assertRaises(ToolError, self.do, "screenshot")

    def test_it_does_not_work_in_the_sandbox_nor_opens_to_look_at_a_call(self):
        shut = Toolbox(self.work, self.config.home, self.skills, sandboxed=True)
        shut.browser = self.web
        self.assertRaisesRegex(ToolError, "sandbox", shut.run, "browser", {"action": "open", "url": self.url})
        closed = Browser(self.config.home, headless=True)
        self.box.browser = closed
        self.assertFalse(self.box.forced("browser", {"action": "click", "n": 3}))
        self.assertEqual(self.box.preview("browser", {"action": "open", "url": "example.com"}), "open example.com")
        self.assertFalse(closed.running())


class ScheduledTasks(WithModel):
    def app(self, settle=0):
        with mock.patch("argos.server.Schedule", lambda home, start: schedule.Schedule(home, start, settle)):
            app = App(self.config)
        self.addCleanup(app.close)
        beep = mock.patch("argos.desktop.beep")
        beep.start()
        self.addCleanup(beep.stop)
        return app

    def until(self, done, seconds=15):
        end = time.monotonic() + seconds
        while not done() and time.monotonic() < end:
            time.sleep(0.05)
        self.assertTrue(done())

    def test_when_it_is_next_due(self):
        at = lambda *when: datetime(*when).timestamp()
        daily = schedule.read({"text": "x", "at": "8:30"})
        self.assertEqual(schedule.following(daily, at(2026, 12, 27, 8, 0)), at(2026, 12, 27, 8, 30))
        self.assertEqual(schedule.following(daily, at(2026, 12, 27, 8, 30)), at(2026, 12, 28, 8, 30))
        work = schedule.read({"text": "x", "at": "08:30", "days": "weekdays"})
        self.assertEqual(schedule.following(work, at(2027, 1, 1, 9, 0)), at(2027, 1, 4, 8, 30))  # Friday to Monday
        self.assertEqual(schedule.when(work), "Monday to Friday at 08:30")
        self.assertEqual(schedule.when(schedule.read({"text": "x", "at": "7:00", "days": ["Sunday", 0]})), "Monday, Sunday at 07:00")
        once = schedule.read({"text": "x", "at": "08:30", "date": "2027-01-04"})
        self.assertEqual(schedule.following(once, at(2027, 1, 1, 9, 0)), at(2027, 1, 4, 8, 30))
        self.assertIsNone(schedule.following(once, at(2027, 1, 4, 8, 30)))
        self.assertEqual(schedule.when(schedule.read({"text": "x", "minutes": "120"})), "every 2 hours")
        for wrong in ({"text": ""}, {"text": "x"}, {"text": "x", "at": "25:00"}, {"text": "x", "minutes": 5},
                      {"text": "x", "at": "8:00", "days": ["someday"]}, {"text": "x", "at": "8:00", "date": "tomorrow"}):
            self.assertRaises(ValueError, schedule.read, wrong)

    def test_a_missed_task_runs_once_in_its_own_chat_and_the_open_one_comes_back(self):
        first = schedule.Schedule(self.config.home, lambda task: True)
        first.close()
        task = first.save({"text": "say hello", "name": "Greeting", "minutes": 60}, self.work)
        first.items[0]["next"] = time.time() - 5 * 86400  # Argos was closed for days
        first._save()
        self.fake.openai("Hello, all done.")
        app = self.app()
        self.until(lambda: app.schedule.list()[0].get("last"))
        self.until(lambda: not app.busy.locked())
        kept = app.schedule.list()[0]
        self.assertEqual((kept["last"]["state"], kept["last"]["text"], kept["on"]), ("done", "Hello, all done.", True))
        self.assertGreater(kept["next"], time.time() + 3000)
        self.assertNotEqual(app.chat_id, kept["last"]["chat"])
        self.assertEqual((app.title, app.agent.messages, app.task), ("", [], None))
        self.assertEqual(len(self.fake.requests), 1)
        self.assertIn("they may not be there", self.fake.requests[0][2]["messages"][0]["content"])
        self.assertIn("Greeting: done. Hello", app.notices[-1]["text"])
        app.open_chat(kept["last"]["chat"])
        self.assertEqual(app.agent.messages[0]["content"], "say hello")
        app.schedule.remove(task["id"])
        self.assertEqual(json.loads((self.config.home / "schedule.json").read_text()), [])

    def test_a_question_with_nobody_there_is_refused_in_the_end(self):
        self.fake.openai(calls=[("write_file", {"path": "a.txt", "content": "x"})])
        self.fake.openai("It could not be written.")
        app = self.app()
        task = app.schedule.save({"text": "write a.txt", "at": "08:00"}, self.work)
        with mock.patch("argos.server.PATIENCE", 0.3):
            open_chat = app.chat_id
            self.assertTrue(app.run_task(task, now=True))
            self.assertFalse(app.run_task(task, now=True))  # one at a time
            self.until(lambda: not app.busy.locked())
        self.assertEqual(app.chat_id, open_chat)
        self.assertFalse((self.work / "a.txt").exists())
        self.assertIn("needs your yes", " ".join(n["text"] for n in app.notices))
        self.assertEqual(self.fake.replies, [])

    def test_its_folder_is_the_one_it_was_made_in(self):
        other = self.work.parent / "other"
        other.mkdir()
        self.config.data["free_mode"] = True
        app = self.app()
        task = app.schedule.save({"text": "write a.txt", "at": "08:00"}, other)
        self.fake.openai(calls=[("write_file", {"path": "a.txt", "content": "x"})])
        self.fake.openai("Ready.")
        app.run_task(task, now=True)
        self.until(lambda: not app.busy.locked())
        self.assertTrue((other / "a.txt").exists())
        self.config.data["sandbox"] = True  # it is open for one folder only
        app.run_task(task, now=True)
        self.until(lambda: not app.busy.locked())
        self.assertEqual(app.schedule.list()[0]["last"]["state"], "failed")
        shutil.rmtree(other)
        self.assertRaisesRegex(ValueError, "no longer exists", app.run_task, task, True)
        self.assertFalse(app.busy.locked())

    def test_the_tool_asks_even_in_free_mode(self):
        self.config.data["free_mode"] = True
        app, asked = self.app(), []

        def ask(call, name, preview, *rule):
            asked.append((name, preview, rule))
            return "allow"

        self.fake.openai(calls=[("schedule", {"action": "add", "text": "run the tests", "name": "Tests", "at": "08:00", "days": ["weekdays"]})])
        self.fake.openai(calls=[("schedule", {"action": "list"})])
        self.fake.openai("Set.")
        app.agent.run("run the tests every morning", [], self.events.append, ask)
        self.assertEqual([(a[0], a[2]) for a in asked], [("schedule", ())])
        self.assertIn("by itself, Monday to Friday at 08:00", asked[0][1])
        self.assertIn("run the tests", asked[0][1])
        self.assertIn("Tests, Monday to Friday", app.agent.messages[-2]["content"])
        self.assertEqual(app.schedule.list()[0]["folder"], str(self.work))

    def test_a_goal_that_is_not_reached_says_so(self):
        from argos import goal

        app = self.app()
        for _ in range(goal.IDLE):
            self.fake.openai("Shall I go on?")
        app.run_task(app.schedule.save({"text": "make it work", "at": "08:00", "goal": True}, self.work), now=True)
        self.until(lambda: not app.busy.locked())
        self.assertEqual(app.schedule.list()[0]["last"]["state"], "goal not reached")


class SavedCommands(WithModel):
    def test_project_command_wins_and_takes_arguments(self):
        mine = self.config.home / "commands"
        mine.mkdir()
        (mine / "fix.md").write_text("Fix everywhere", encoding="utf-8")
        (mine / "tests.md").write_text("---\ndescription: Run them\n---\nRun the tests", encoding="utf-8")
        project = self.work / ".argos" / "commands"
        project.mkdir(parents=True)
        (project / "fix.md").write_text("Fix only $ARGUMENTS here", encoding="utf-8")
        self.assertEqual(commands.expand(self.config.home, self.work, "/fix the parser"), "Fix only the parser here")
        self.assertEqual(commands.expand(self.config.home, self.work, "/tests fast"), "Run the tests\n\nfast")
        self.assertIsNone(commands.expand(self.config.home, self.work, "/nothing"))
        self.assertIsNone(commands.expand(self.config.home, self.work, "/../x"))
        names = {c["name"]: c["description"] for c in commands.listing(self.config.home, self.work)}
        self.assertEqual(names, {"fix": "Fix only $ARGUMENTS here", "tests": "Run them"})
        self.fake.openai("ok")
        agent = Agent(self.config, self.skills)
        agent.run("/fix the lexer", [], self.events.append, lambda *a: "allow")
        self.assertEqual(agent.messages[0]["content"], "Fix only the lexer here")


class GitInPrompt(Base):
    @unittest.skipUnless(subprocess.run(["git", "--version"], capture_output=True).returncode == 0, "git")
    def test_branch_and_changes(self):
        self.assertEqual(agent_module.git_state(self.work), "")
        run = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=self.work,
                                        capture_output=True, check=True)
        run("init", "-b", "main")
        (self.work / "a.txt").write_text("x")
        run("add", ".")
        run("commit", "-m", "first commit")
        (self.work / "b.txt").write_text("y")
        state = agent_module.git_state(self.work)
        self.assertIn("## main", state)
        self.assertIn("?? b.txt", state)
        self.assertIn("first commit", state)


class AskUser(WithModel):
    def test_answer_reaches_the_model(self):
        self.fake.openai(calls=[("ask_user", {"question": "Which database?", "options": ["SQLite", "Postgres"]})])
        self.fake.openai("Using Postgres.")
        asked = []

        def ask(call_id, tool, preview, rule="", options=None):
            asked.append((tool, preview, options))
            return "Postgres, version 16"

        agent = Agent(self.config, self.skills)
        agent.run("set up storage", [], self.events.append, ask)
        self.assertEqual(asked, [("ask_user", "Which database?", ["SQLite", "Postgres"])])
        self.assertEqual(agent.messages[2]["content"], "The user answered: Postgres, version 16")


@unittest.skipUnless(os.name == "nt", "PowerShell")
class UserHooks(WithModel):
    def write(self, *items):
        hooks.path(self.config.home).write_text(json.dumps({"hooks": list(items)}), encoding="utf-8")

    def test_before_can_stop_and_after_adds_its_output(self):
        self.config.data["free_mode"] = True
        self.write({"when": "before", "tools": "run_command", "command": "Write-Output 'no commands today'; exit 2"},
                   {"when": "after", "tools": "write_file|edit_file",
                    "command": "$call = $input | ConvertFrom-Json; Write-Output \"checked $($call.tool) $env:ARGOS_PATH\""})
        self.fake.openai(calls=[("run_command", {"command": "Write-Output hi"}), ("write_file", {"path": "a.txt", "content": "x"})])
        self.fake.openai("Done.")
        agent = Agent(self.config, self.skills)
        agent.run("go", [], self.events.append, lambda *a: "allow")
        stopped, written = agent.messages[2]["content"], agent.messages[3]["content"]
        self.assertIn("no commands today", stopped)
        self.assertIn(f"checked write_file {self.work / 'a.txt'}", written)

    def test_the_agent_writes_a_hook_only_with_a_yes_even_in_free_mode(self):
        self.config.data["free_mode"] = True
        new = {"action": "add", "when": "after", "tools": "write_file", "command": "Write-Output 'checked by the new hook'"}
        asked, answers = [], ["deny", "always", "allow"]
        ask = lambda call, tool, preview, *rest: asked.append((tool, preview)) or answers.pop(0)
        self.fake.openai(calls=[("hooks", new)])
        self.fake.openai(calls=[("hooks", new)])
        self.fake.openai(calls=[("write_file", {"path": "a.txt", "content": "x"}), ("hooks", {"action": "list"})])
        self.fake.openai(calls=[("hooks", {"action": "remove", "number": 1})])
        self.fake.openai("Done.")
        agent = Agent(self.config, self.skills)
        agent.run("check every file", [], self.events.append, ask)
        said = [m["content"] for m in agent.messages if m["role"] == "tool"]
        self.assertIn("did not allow", said[0])
        self.assertIn("Saved", said[1])
        self.assertIn("checked by the new hook", said[2])  # it counts at once
        self.assertIn("1. after write_file", said[3])
        self.assertEqual([tool for tool, _ in asked], ["hooks"] * 3)  # "always" does not cover the next one
        self.assertIn(new["command"], asked[0][1])
        self.assertTrue(asked[2][1].startswith("Remove this hook"))
        self.assertEqual(hooks.load(self.config.home), [])

    def test_a_change_keeps_the_rest_and_a_bad_one_writes_nothing(self):
        self.write({"when": "before", "tools": "run_command", "command": "exit 0", "note": "mine"}, {"when": "after", "command": "one"})
        hooks.change(self.config.home, {"action": "change", "number": 1, "command": "exit 2"})
        self.assertEqual(hooks.load(self.config.home), [{"when": "before", "tools": "run_command", "command": "exit 2", "note": "mine"},
                                                        {"when": "after", "command": "one"}])
        file = hooks.path(self.config.home)
        before = file.read_bytes()
        for bad in ({"action": "add", "when": "later", "command": "x"}, {"action": "add", "when": "after"}, {"action": "remove", "number": 3},
                    {"action": "add", "when": "after", "tools": "(", "command": "x"}, {"action": "remove"}, {"action": "erase"}):
            with self.assertRaises(ValueError):
                hooks.change(self.config.home, bad)
        self.assertEqual(file.read_bytes(), before)
        file.write_text("{broken", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "left as it is"):
            hooks.change(self.config.home, {"action": "add", "when": "after", "command": "x"})
        self.assertEqual(file.read_text(encoding="utf-8"), "{broken")

    def test_broken_file_is_ignored(self):
        hooks.path(self.config.home).write_text("{broken", encoding="utf-8")
        self.assertEqual(hooks.run(self.config.home, self.work, "before", "x", {}), (False, ""))


class BackupModel(WithModel):
    def test_goes_on_with_the_backup_when_the_model_is_unreachable(self):
        with socket.socket() as probe:  # a port nobody listens on
            probe.bind(("localhost", 0))
            dead = f"http://localhost:{probe.getsockname()[1]}"
        self.config.save_profile({"name": "gone", "type": "openai", "url": dead, "context": 8000})
        self.config.data["active"], self.config.data["fallback"] = "gone", "fake"
        self.fake.openai("Answered by the backup.")
        agent = Agent(self.config, self.skills)
        agent.run("hello", [], self.events.append, lambda *a: "allow")
        self.assertEqual(agent.messages[-1]["content"], "Answered by the backup.")
        self.assertTrue(any("Going on with fake" in e.get("text", "") for e in self.events if e["type"] == "notice"))

    def test_without_backup_the_error_stays(self):
        self.fake.replies.append((500, "broken"))
        with self.assertRaises(providers.ProviderError):
            Agent(self.config, self.skills).run("hello", [], self.events.append, lambda *a: "allow")


class Headless(WithModel):
    def test_answers_in_the_terminal_and_refuses_without_allow(self):
        from argos import headless
        self.fake.openai(calls=[("write_file", {"path": "a.txt", "content": "x"})])
        self.fake.openai("Could not write it.")
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(headless.run(self.config, "make a.txt", out=out, err=err), 0)
        self.assertEqual(out.getvalue().strip(), "Could not write it.")
        self.assertIn("refused write_file", err.getvalue())
        self.assertFalse((self.work / "a.txt").exists())
        self.fake.openai(calls=[("write_file", {"path": "a.txt", "content": "x"})])
        self.fake.openai("Done.")
        self.assertEqual(headless.run(self.config, "make a.txt", allow=True, quiet=True, out=io.StringIO(),
                                      err=io.StringIO()), 0)
        self.assertTrue((self.work / "a.txt").exists())

    def test_unknown_model_fails(self):
        from argos import headless
        err = io.StringIO()
        self.assertEqual(headless.run(self.config, "x", model="nope", out=io.StringIO(), err=err), 1)
        self.assertIn("no model called nope", err.getvalue())


class ParallelHelpers(WithModel):
    def test_two_helpers_in_one_reply(self):
        self.fake.openai(calls=[("task", {"prompt": "look at a"}), ("task", {"prompt": "look at b"})])
        self.fake.openai("found it")
        self.fake.openai("found it")
        self.fake.openai("Both done.")
        agent = Agent(self.config, self.skills)
        agent.run("look at a and b", [], self.events.append, lambda *a: "allow")
        self.assertEqual([m["content"] for m in agent.messages if m["role"] == "tool"], ["found it", "found it"])
        self.assertEqual(agent.messages[-1]["content"], "Both done.")
        self.assertIn({"type": "notice", "text": "2 helpers working at the same time"}, self.events)


class Rewind(Base):
    def test_chat_and_files_go_back_to_before_the_message(self):
        app = App(self.config)
        self.addCleanup(app.close)
        chat = app.chat_id
        (self.work / "a.txt").write_text("one")
        first = time.time()
        time.sleep(0.01)
        box = Toolbox(self.work, self.config.home, self.skills, chat="other chat")
        box.run("write_file", {"path": "other.txt", "content": "theirs"})  # another chat: left alone
        mine = Toolbox(self.work, self.config.home, self.skills, chat=chat)
        mine.run("write_file", {"path": "a.txt", "content": "two"})
        mine.run("write_file", {"path": "b.txt", "content": "new"})
        app.agent.messages = [
            {"role": "user", "content": "start", "time": first - 5},
            {"role": "assistant", "content": "ok", "tool_calls": []},
            {"role": "user", "content": "change a and make b", "time": first},
            {"role": "assistant", "content": "", "tool_calls": []}]
        done = app.action("/api/chat/rewind", {"time": first + 99, "text": "change a and make b"})
        self.assertEqual(done, {"text": "change a and make b", "restored": 2})
        self.assertEqual(len(app.agent.messages), 2)
        self.assertEqual((self.work / "a.txt").read_text(), "one")
        self.assertFalse((self.work / "b.txt").exists())
        self.assertEqual((self.work / "other.txt").read_text(), "theirs")
        with self.assertRaises(ValueError):
            app.action("/api/chat/rewind", {"index": 1})


class FakeN8n:
    """Enough of n8n's public API: workflows in memory, and a webhook that echoes."""

    def __init__(self, key="secret-key"):
        self.workflows, self.seen = {}, []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self, status, payload):
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

            def handle_any(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(size)) if size else None
                fake.seen.append((self.command, self.path, body))
                path = self.path.split("?")[0]
                if path == "/healthz":
                    return self.answer(200, {"status": "ok"})
                if path.startswith("/webhook/"):
                    return self.answer(200, {"got": body, "path": path})
                if self.headers.get("X-N8N-API-KEY") != key:
                    return self.answer(401, {"message": "unauthorized"})
                parts = path.split("/")[3:]
                if parts == ["workflows"] and self.command == "GET":
                    return self.answer(200, {"data": list(fake.workflows.values()), "nextCursor": None})
                if parts == ["workflows"] and self.command == "POST":
                    if "active" in body:
                        return self.answer(400, {"message": "request/body/active is read-only"})
                    number = str(len(fake.workflows) + 1)
                    fake.workflows[number] = {**body, "id": number, "active": False}
                    return self.answer(200, fake.workflows[number])
                if len(parts) >= 2 and parts[0] == "workflows" and parts[1] in fake.workflows:
                    item = fake.workflows[parts[1]]
                    if len(parts) == 3:
                        item["active"] = parts[2] == "activate"
                    elif self.command == "PUT":
                        item.update(body)
                    return self.answer(200, item)
                if parts[:1] == ["executions"] and len(parts) == 2:
                    return self.answer(200, {"id": parts[1], "workflowId": "1", "status": "error", "data": {
                        "resultData": {"runData": {
                            "Start": [{"data": {"main": [[{"json": {"a": 1}}]]}}],
                            "Fetch": [{"error": {"message": "getaddrinfo ENOTFOUND nowhere"}}]},
                            "error": {"message": "getaddrinfo ENOTFOUND nowhere"}}}})
                return self.answer(404, {"message": "not found"})

            do_GET = do_POST = do_PUT = do_DELETE = handle_any

        self.server = ThreadingHTTPServer(("localhost", 0), Handler)
        self.url = f"http://localhost:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


class ProjectMap(Base):
    def test_questions_reach_the_map_with_the_folder_and_the_memory(self):
        (self.config.home / "memory").mkdir()
        (self.config.home / "memory" / "global.md").write_text("Mind app.py", encoding="utf-8")
        asked = []

        def run(command, **_):
            asked.append(command)
            return subprocess.CompletedProcess(command, 1 if "missing.py" in command else 0,
                                               "app.py is used by b.py".encode(), b"missing.py is not in the map")

        elsewhere = str(self.config.home.parent)
        with mock.patch.object(codemap, "program", lambda: ["map"]), mock.patch.object(codemap.subprocess, "run", run):
            self.box.run("code_map", {"action": "impact", "file": "app.py", "name": "go", "format": "json"})
            self.assertEqual(asked[0][-3:], ["impact", "app.py", "go"])
            self.assertIn("json", asked[0])
            self.assertTrue(any(str(part).startswith("memory/global.md=") for part in asked[0]))
            self.box.run("code_map", {"action": "summary", "folders": [elsewhere]})
            self.assertFalse(any("global.md" in str(part) for part in asked[1]))
            for wrong, says in (({"action": "file"}, "file is missing"), ({"action": "erase"}, "action is"),
                                ({"action": "file", "file": "--notes"}, "dash"),
                                ({"action": "file", "file": "missing.py"}, "not in the map"),
                                ({"action": "summary", "folders": [str(self.config.home)]}, "protected")):
                with self.assertRaisesRegex(ToolError, says):
                    self.box.run("code_map", wrong)
            # Who depends on a file is told once, not at every edit
            first = self.box.run("write_file", {"path": "app.py", "content": "x = 1"})[0]
            again = self.box.run("edit_file", {"path": "app.py", "old": "x = 1", "new": "x = 2"})[0]
            codemap.check(self.work, True)
            self.assertEqual(asked[-1][-2:], ["check", "on"])
            # It runs the project's build files: the user turns it on, never the model
            with self.assertRaisesRegex(ToolError, "action is"):
                self.box.run("code_map", {"action": "check", "name": "on"})
        self.assertIn("used by b.py", first)
        self.assertNotIn("used by", again)
        self.assertFalse(self.box.needs_permission("code_map", {"action": "summary"}))
        self.assertTrue(self.box.needs_permission("code_map", {"action": "summary", "folders": [elsewhere]}))
        self.assertIn(elsewhere, self.box.preview("code_map", {"folders": [elsewhere]}))


class N8nWorkflows(Base):
    FLOW = {"name": "Check site", "nodes": [
        {"name": "Every hour", "type": "scheduleTrigger", "parameters": {}},
        {"name": "Fetch", "type": "httpRequest", "parameters": {"url": "https://example.com"}},
        {"name": "Down?", "type": "if", "parameters": {}},
        {"name": "Alert", "type": "telegram", "parameters": {"text": "down"}},
        {"name": "Fine", "type": "noOp"}],
        "connections": ["Every hour -> Fetch", "Fetch -> Down?", "Down?:true -> Alert", "Down?:false -> Fine"]}

    # n8n's own description of its nodes, cut down: Argos reads it from the user's install
    BASE = [
        {"name": "n8n-nodes-base.manualTrigger", "displayName": "Manual Trigger", "version": 1, "properties": []},
        {"name": "n8n-nodes-base.scheduleTrigger", "displayName": "Schedule Trigger", "version": [1, 1.1, 1.2],
         "properties": []},
        {"name": "n8n-nodes-base.httpRequest", "displayName": "HTTP Request", "description": "Makes an HTTP request",
         "version": [3, 4, 4.1, 4.2], "properties": [
             {"name": "url", "displayName": "URL", "type": "string", "default": "", "required": True},
             {"name": "oldThing", "type": "string", "default": "", "displayOptions": {"show": {"@version": [3]}}},
             {"name": "newThing", "type": "boolean", "default": False,
              "displayOptions": {"show": {"@version": [{"_cnd": {"gte": 4.1}}]}}}]},
        {"name": "n8n-nodes-base.if", "displayName": "If", "version": [2, 2.1, 2.2], "properties": []},
        {"name": "n8n-nodes-base.telegram", "displayName": "Telegram", "version": 1.2, "properties": [],
         "credentials": [{"name": "telegramApi"}]},
        {"name": "n8n-nodes-base.noOp", "displayName": "No Operation", "version": 1, "properties": []},
        {"name": "n8n-nodes-base.set", "displayName": "Edit Fields", "version": [3.3, 3.4], "properties": []},
        {"name": "n8n-nodes-base.webhook", "displayName": "Webhook", "version": [1, 2], "properties": []},
        {"name": "n8n-nodes-base.gmail", "displayName": "Gmail", "description": "Consume the Gmail API",
         "version": [2, 2.1], "credentials": [{"name": "gmailOAuth2"}], "properties": [
             {"name": "resource", "type": "options", "default": "message",
              "options": [{"name": "Message", "value": "message"}, {"name": "Label", "value": "label"}]},
             {"name": "operation", "type": "options", "default": "send",
              "displayOptions": {"show": {"resource": ["message"]}},
              "options": [{"name": "Send", "value": "send"}, {"name": "Add Labels", "value": "addLabels"}]},
             {"name": "sendTo", "type": "string", "default": "", "required": True,
              "displayOptions": {"show": {"resource": ["message"], "operation": ["send"]}}},
             {"name": "labelIds", "type": "multiOptions", "default": [],
              "displayOptions": {"show": {"resource": ["message"], "operation": ["addLabels"]}}}]}]
    AI = [{"name": "chatTrigger", "displayName": "Chat Trigger", "version": [1, 1.1], "properties": []},
          {"name": "agent", "displayName": "AI Agent", "version": [1.7, 2], "properties": []},
          {"name": "lmChatOllama", "displayName": "Ollama Chat Model", "version": 1, "properties": []}]

    def setUp(self):
        super().setUp()
        from argos import n8n
        self.fake = FakeN8n()
        self.addCleanup(self.fake.server.shutdown)
        install = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, install, True)
        for package, nodes in (("n8n-nodes-base", self.BASE), ("@n8n/n8n-nodes-langchain", self.AI)):
            folder = install / "node_modules" / "n8n" / "node_modules" / package / "dist" / "types"
            folder.mkdir(parents=True)
            (folder / "nodes.json").write_text(json.dumps(nodes), encoding="utf-8")
        self.install = str(install)
        self.settings = {"url": self.fake.url, "key": "secret-key", "folder": self.install,
                         "home": str(self.config.home)}
        self.known = n8n.catalogue(self.config.home, self.install)

    def test_short_form_becomes_n8n_json(self):
        from argos import n8n
        body = n8n.build(self.FLOW, self.known)
        types = {n["name"]: (n["type"], n["typeVersion"]) for n in body["nodes"]}
        self.assertEqual(types["Fetch"], ("n8n-nodes-base.httpRequest", 4.2))  # the newest the install has
        self.assertEqual(body["connections"]["Down?"]["main"],
                         [[{"node": "Alert", "type": "main", "index": 0}], [{"node": "Fine", "type": "main", "index": 0}]])
        columns = {n["name"]: n["position"][0] for n in body["nodes"]}
        self.assertLess(columns["Every hour"], columns["Fetch"])
        self.assertEqual(columns["Alert"], columns["Fine"])
        agent = n8n.build({"name": "Bot", "nodes": [
            {"name": "Chat", "type": "@n8n/n8n-nodes-langchain.chatTrigger"},
            {"name": "Agent", "type": "@n8n/n8n-nodes-langchain.agent"},
            {"name": "Model", "type": "@n8n/n8n-nodes-langchain.lmChatOllama"}],
            "connections": ["Chat -> Agent", "Model -[ai_languageModel]> Agent"]}, self.known)
        self.assertEqual(agent["connections"]["Model"]["ai_languageModel"][0][0]["node"], "Agent")
        # Sub-nodes hang under their agent and the branch below makes room for them
        busy = n8n.build({"name": "Busy", "nodes": [
            {"name": "Chat", "type": "@n8n/n8n-nodes-langchain.chatTrigger"}, {"name": "If", "type": "if"},
            {"name": "Agent", "type": "@n8n/n8n-nodes-langchain.agent"}, {"name": "Other", "type": "noOp"},
            {"name": "M1", "type": "@n8n/n8n-nodes-langchain.lmChatOllama"},
            {"name": "M2", "type": "@n8n/n8n-nodes-langchain.lmChatOllama"}],
            "connections": ["Chat -> If", "If:true -> Agent", "If:false -> Other", "M1 -[ai_languageModel]> Agent",
                            "M2 -[ai_memory]> Agent"]}, self.known)
        spots = [n["position"] for n in busy["nodes"]]
        self.assertFalse([(p, q) for i, p in enumerate(spots) for q in spots[i + 1:]
                          if abs(p[0] - q[0]) < 200 and abs(p[1] - q[1]) < 100])
        for wrong, message in (({"name": "x", "nodes": [{"name": "A", "type": "set"}]}, "no trigger"),
                               ({**self.FLOW, "connections": ["Fetch -> Nowhere"]}, "does not exist"),
                               ({**self.FLOW, "connections": ["Fetch => Down?"]}, "cannot read"),
                               ({**self.FLOW, "nodes": self.FLOW["nodes"] + [{"name": "X", "type": "madeUpNode"}]},
                                "Unknown node type madeUpNode")):
            with self.assertRaisesRegex(n8n.N8nError, message):
                n8n.build(wrong, self.known)
        with self.assertRaisesRegex(n8n.N8nError, "Give typeVersion for node Every hour"):
            n8n.build(self.FLOW, {})  # no n8n on this PC: the model must say the versions
        given = [{**node, "typeVersion": 1} for node in self.FLOW["nodes"]]
        self.assertEqual(n8n.build({**self.FLOW, "nodes": given}, {})["nodes"][0]["typeVersion"], 1)

    def test_catalogue_finds_nodes_and_their_parameters(self):
        from argos import n8n
        self.assertEqual(len(self.known), 12)
        self.assertTrue((self.config.home / n8n.CATALOGUE).exists())  # read once, then kept
        self.assertIn("- gmail v2.1: Gmail. Consume the Gmail API", n8n.find_nodes(self.known, "gmail"))
        sending = n8n.node_help(self.known, "gmail", "message", "send")
        self.assertIn('"name": "sendTo"', sending)
        self.assertIn("Credentials (the user picks them in the editor): gmailOAuth2", sending)
        self.assertNotIn('"name": "labelIds"', sending)  # it belongs to another operation
        self.assertIn('"name": "labelIds"', n8n.node_help(self.known, "gmail"))
        fetch = n8n.node_help(self.known, "httpRequest")
        self.assertIn('"name": "newThing"', fetch)
        self.assertNotIn("oldThing", fetch)  # only in version 3
        self.assertIn('"options": ["message", "label"]', n8n.node_help(self.known, "gmail"))
        # Without an n8n set up to talk to, the catalogue still answers
        box = Toolbox(self.work, self.config.home, self.skills, n8n_settings={"home": str(self.config.home)})
        self.assertIn("httpRequest v4.2", box.run("n8n", {"action": "nodes", "query": "http request"})[0])
        with mock.patch.object(n8n, "installs", return_value=[]):
            nowhere = Path(tempfile.mkdtemp())
            self.addCleanup(shutil.rmtree, nowhere, True)
            self.assertEqual(n8n.catalogue(nowhere), {})
            lost = Toolbox(self.work, nowhere, self.skills, n8n_settings={"home": str(nowhere)})
            with self.assertRaisesRegex(ToolError, "No n8n is installed"):
                lost.run("n8n", {"action": "nodes", "query": "gmail"})

    def test_tool_builds_runs_and_reads_errors(self):
        box = Toolbox(self.work, self.config.home, self.skills, n8n_settings=self.settings)
        self.assertTrue(box.needs_permission("n8n", {"action": "create"}))
        self.assertFalse(box.needs_permission("n8n", {"action": "list"}))
        self.assertIn("Every hour -> Fetch", box.preview("n8n", {"action": "create", "workflow": self.FLOW}))
        made = box.run("n8n", {"action": "create", "workflow": self.FLOW})[0]
        self.assertIn("(id 1), 5 nodes", made)
        self.assertIn(f"{self.fake.url}/workflow/1", made)
        self.assertIn("Down?:1 -> Fine", box.run("n8n", {"action": "get", "id": "1"})[0])
        self.assertIn("1: Check site (inactive)", box.run("n8n", {"action": "list"})[0])
        with self.assertRaisesRegex(ToolError, "Webhook"):
            box.run("n8n", {"action": "run", "id": "1"})
        hook = {"name": "Hook", "nodes": [{"name": "In", "type": "webhook",
                                           "parameters": {"path": "ping", "httpMethod": "POST"}}], "connections": []}
        box.run("n8n", {"action": "create", "workflow": hook})
        with self.assertRaisesRegex(ToolError, "Activate"):
            box.run("n8n", {"action": "run", "id": "2"})
        self.assertIn("now active", box.run("n8n", {"action": "activate", "id": "2"})[0])
        ran = box.run("n8n", {"action": "run", "id": "2", "data": {"x": 5}})[0]
        self.assertIn("/webhook/ping → 200", ran)
        self.assertIn('"x": 5', ran)
        failed = box.run("n8n", {"action": "execution", "execution": "9"})[0]
        self.assertIn("Fetch: ERROR getaddrinfo ENOTFOUND nowhere", failed)
        self.assertIn("Start: 1 item(s)", failed)
        wrong = Toolbox(self.work, self.config.home, self.skills, n8n_settings={**self.settings, "key": "bad"})
        with self.assertRaisesRegex(ToolError, "refused the API key"):
            wrong.run("n8n", {"action": "list"})

    def test_a_node_the_user_drags_stays_there_and_reaches_n8n_alone(self):
        from argos import n8n

        flow = n8n.draw(None, {"name": "F", "nodes": [{"name": "A", "type": "manualTrigger", "typeVersion": 1},
                                                       {"name": "B", "type": "set", "typeVersion": 3}],
                               "connections": ["A -> B"]})
        n8n.save_flow(self.config.home, "c", {**flow, "id": "7", "saved": True})
        moved = n8n.move(self.config.home, "c", "B", 900.4, -50)
        self.assertFalse(n8n.view(moved)["saved"])
        after = n8n.draw(moved, {"nodes": [{"name": "C", "type": "set", "typeVersion": 3}], "connections": ["B -> C"]})
        self.assertEqual({n["name"]: n["position"] for n in after["nodes"]}["B"], [900, -50])
        with self.assertRaises(ValueError):
            n8n.move(self.config.home, "c", "Z", 1, 1)
        # What was changed in the editor meanwhile stays: only the place is written
        there = {"name": "F2", "connections": {}, "nodes": [{**n, "position": [0, 0]} for n in flow["nodes"]]}
        there["nodes"][0]["parameters"] = {"edited": 1}
        with mock.patch("argos.n8n.Client.request", side_effect=[there, {}]) as request:
            n8n.save_places({"url": "http://localhost:1", "key": "k"}, self.config.home, "c")
        sent = request.call_args.args[2]
        self.assertEqual((sent["name"], [n["position"] for n in sent["nodes"]]), ("F2", [[0, 0], [900, -50]]))
        self.assertEqual(sent["nodes"][0]["parameters"], {"edited": 1})
        self.assertTrue(n8n.view(n8n.read_flow(self.config.home, "c"))["saved"])

    def test_a_workflow_is_drawn_in_steps_and_then_saved(self):
        from argos import n8n
        box = Toolbox(self.work, self.config.home, self.skills, chat="c1", n8n_settings=self.settings)
        nodes, wires = self.FLOW["nodes"], self.FLOW["connections"]
        step = lambda **change: box.run("n8n", {"action": "draw", "workflow": change})[0]
        seen = lambda: n8n.view(n8n.read_flow(self.config.home, "c1"), self.fake.url)
        self.assertFalse(box.needs_permission("n8n", {"action": "draw"}))
        with self.assertRaisesRegex(ToolError, "needs workflow"):
            box.run("n8n", {"action": "create"})
        with self.assertRaisesRegex(ToolError, "needs the workflow's name"):
            step(nodes=nodes[:1])
        self.assertIn("1 node(s)", step(name="Check site", nodes=nodes[1:2]))
        with self.assertRaisesRegex(ToolError, "no trigger"):  # drawn without one, never saved without one
            box.run("n8n", {"action": "create"})
        step(nodes=nodes[:1], connections=wires[:1])
        self.assertIn("Nothing reaches yet: Alert, Fine", step(nodes=nodes[2:], connections=wires[1:2]))
        self.assertEqual([n["name"] for n in seen()["nodes"] if n["fresh"]], ["Down?", "Alert", "Fine"])
        step(connections=wires[2:])
        shown = seen()
        self.assertEqual([w["label"] for w in shown["wires"]], ["", "", "true", "false"])
        self.assertEqual(len({(n["x"], n["y"]) for n in shown["nodes"]}), 5)
        self.assertFalse(shown["saved"])
        self.assertEqual(self.fake.workflows, {})  # nothing has reached n8n
        self.assertIn("Every hour -> Fetch", box.preview("n8n", {"action": "create"}))
        self.assertIn("(id 1), 5 nodes", box.run("n8n", {"action": "create"})[0])
        self.assertTrue(seen()["saved"])
        self.assertEqual(seen()["url"], f"{self.fake.url}/workflow/1")
        with self.assertRaisesRegex(ToolError, "already in n8n"):
            box.run("n8n", {"action": "create"})
        # A node drawn again keeps what is not said; cut and remove take away
        step(nodes=[{"name": "Fetch", "parameters": {"url": "https://other.example"}}], remove=["Fine"], cut=["Down? -> Alert"])
        flow = n8n.read_flow(self.config.home, "c1")
        fetch = next(n for n in flow["nodes"] if n["name"] == "Fetch")
        self.assertEqual((fetch["typeVersion"], fetch["parameters"]["url"]), (4.2, "https://other.example"))
        self.assertEqual(len(seen()["wires"]), 2)
        self.assertFalse(seen()["saved"])
        self.assertIn("saved", box.run("n8n", {"action": "update"})[0])
        self.assertEqual(len(self.fake.workflows["1"]["nodes"]), 4)
        # What the user placed in n8n stays put; the new node goes beside its source, over nobody
        box.run("n8n", {"action": "get", "id": "1"})
        before = {n["name"]: (n["x"], n["y"]) for n in seen()["nodes"]}
        step(nodes=[{"name": "Log", "type": "noOp"}], connections=["Fetch -> Log"])
        after = {n["name"]: (n["x"], n["y"]) for n in seen()["nodes"]}
        self.assertEqual({k: after[k] for k in before}, before)
        self.assertNotIn(after["Log"], before.values())
        self.assertIsNone(n8n.view(n8n.read_flow(self.config.home, "another chat")))
        steps = n8n._steps({"data": {"resultData": {"runData": {
            "A": [{"data": {"main": [[{"json": {}}, {"json": {}}], []]}}], "B": [{"error": {"message": "boom"}}]}}}})
        self.assertEqual((steps["A"]["items"], steps["A"]["ok"], steps["B"]["ok"], steps["B"]["error"]), (2, True, False, "boom"))

    def test_starts_the_n8n_of_this_pc_when_closed(self):
        from argos import n8n
        install = Path(self.install)
        (install / "node_modules" / "n8n" / "bin").mkdir(parents=True)
        (install / "node_modules" / "n8n" / "bin" / "n8n").write_text("")
        (install / "node_modules" / ".bin").mkdir()
        (install / "node_modules" / ".bin" / "node.exe").write_text("")
        closed = {**self.settings, "url": "http://localhost:5999"}
        answers = iter([False, False, False, True])
        with mock.patch.object(n8n, "alive", side_effect=lambda url, timeout=2: next(answers)), \
                mock.patch.object(n8n.subprocess, "Popen") as start, mock.patch.object(n8n, "time", no_waiting()):
            self.assertTrue(n8n.ensure_running(closed))
        command, options = start.call_args
        self.assertEqual(command[0][1:], [str(install / "node_modules" / "n8n" / "bin" / "n8n"), "start"])
        self.assertTrue(command[0][0].endswith("node.exe"))  # its own Node, not the one on PATH
        self.assertEqual(options["env"]["N8N_PORT"], "5999")
        self.assertTrue(options["creationflags"] & subprocess.CREATE_NO_WINDOW)
        with mock.patch.object(n8n.subprocess, "Popen") as start:
            self.assertTrue(n8n.ensure_running({**closed, "url": "https://me.app.n8n.cloud"}))  # not ours
            self.assertTrue(n8n.ensure_running(self.settings))  # already answering
            with mock.patch.object(n8n, "installs", return_value=[]):
                self.assertFalse(n8n.ensure_running(closed, wait=0))
            start.assert_not_called()
        box = Toolbox(self.work, self.config.home, self.skills, n8n_settings={**closed, "folder": ""})
        with mock.patch.object(n8n, "installs", return_value=[]), self.assertRaisesRegex(ToolError, "not answering"):
            box.run("n8n", {"action": "list"})

    def test_key_is_sealed_and_stays_with_its_address(self):
        self.config.save_n8n(self.fake.url, "secret-key")
        self.assertNotIn("secret-key", self.config.path.read_text(encoding="utf-8"))
        self.assertEqual(self.config.n8n(), {**self.settings, "folder": ""})
        self.assertEqual(self.config.public()["n8n"], {"url": self.fake.url, "has_key": True})
        self.config.save_n8n(self.fake.url)  # saving the address again keeps the key
        self.assertEqual(self.config.n8n()["key"], "secret-key")
        self.config.save_n8n(self.fake.url, remove=True)
        self.assertEqual(self.config.public()["n8n"], {"url": self.fake.url, "has_key": False})
        self.config.save_n8n(self.fake.url, "secret-key")
        self.config.save_n8n("http://elsewhere:5678")
        self.assertEqual(self.config.n8n()["key"], "")
        app = App(self.config)
        self.addCleanup(app.close)
        app.action("/api/settings", {"n8n": {"url": self.fake.url, "key": "secret-key"}})
        self.assertEqual(app.action("/api/n8n/check", {}), {"workflows": 0})


class PointPlaces(unittest.TestCase):
    def test_an_area_is_drawn_around_its_middle(self):
        from argos import guide
        with mock.patch.object(guide.screen, "monitors", return_value=[(0, 0, 1920, 1080), (-2560, -293, 0, 1307)]):
            places = guide.Places()
        # What a model gave for n8n's Execute button: the same point it clicks
        self.assertEqual(places.box({"x": 1008, "y": 1008, "width": 200, "height": 60}, 1), (908, 978, 200, 60))
        # Near an edge it stays on its monitor instead of spilling over
        self.assertEqual(places.box({"x": 1900, "y": 1070, "width": 200, "height": 60}, 1), (1720, 1020, 200, 60))
        # A bigger monitor's screenshot is scaled down to 1920: its pixels are scaled back up
        self.assertEqual(places.box({"x": 960, "y": 600, "width": 300, "height": 90}, 2), (-1480, 447, 400, 120))


class TodoList(Base):
    def test_checklist(self):
        text = self.box.run("todo", {"items": [{"text": "Read", "status": "done"}, {"text": "Fix", "status": "active"},
                                               {"text": "Test"}]})[0]
        self.assertEqual(text, "1/3 done\n[x] Read\n[>] Fix\n[ ] Test")
        self.assertFalse(self.box.needs_permission("todo", {}))
        for bad in ([{"text": "a", "status": "active"}, {"text": "b", "status": "active"}],
                    [{"text": "a", "status": "later"}], [{"status": "done"}], "a"):
            with self.assertRaises(ToolError):
                self.box.run("todo", {"items": bad})

    def test_clipboard_asks_and_is_off_in_the_sandbox(self):
        self.assertTrue(self.box.needs_permission("clipboard", {"action": "read"}))
        self.assertIn("clipboard", agent_module.OUTSIDE)


if __name__ == "__main__":
    unittest.main()
