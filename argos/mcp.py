"""Minimal client for MCP servers over standard input and output.

mcp.json in the data folder: {"mcpServers": {"name": {"command": "...", "args": [], "env": {}}}}"""
import atexit
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import threading

from .tools import kill_tree

log = logging.getLogger("argos")


class Server:
    def __init__(self, name, settings, log_folder):
        self.name = name
        command = shutil.which(settings["command"]) or settings["command"]
        with open(log_folder / f"mcp-{name}.log", "wb") as errors:
            self.process = subprocess.Popen(
                [command, *settings.get("args", [])], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
                env={**os.environ, **settings.get("env", {})},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.replies, self.number, self.lock = queue.Queue(), 0, threading.Lock()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        try:
            self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "argos", "version": "1"}}, 30)
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            self.tools = self.request("tools/list", {}, 30).get("tools", [])
        except OSError:
            self.stop()
            raise

    def _read(self):
        for line in self.process.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and "id" in message and "method" not in message:
                self.replies.put(message)
        self.replies.put(None)

    def _send(self, message):
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        self.process.stdin.flush()

    def request(self, method, params, timeout=120):
        with self.lock:
            self.number += 1
            self._send({"jsonrpc": "2.0", "id": self.number, "method": method, "params": params})
            while True:
                try:
                    reply = self.replies.get(timeout=timeout)
                except queue.Empty:
                    raise OSError(f"MCP server {self.name} did not answer {method}") from None
                if reply is None:
                    self.replies.put(None)
                    raise OSError(f"MCP server {self.name} closed; see its log in the data folder")
                if reply["id"] == self.number:
                    break
        if "error" in reply:
            raise OSError(f"{self.name}: {reply['error'].get('message', reply['error'])}")
        return reply.get("result", {})

    def stop(self):
        kill_tree(self.process)  # launchers such as npx leave the real server as a child
        self.reader.join(10)
        if not self.reader.is_alive():
            self.process.stdout.close()


class Manager:
    """Starts the servers listed in mcp.json and restarts them when the file changes."""

    def __init__(self, home):
        self.home, self.path = home, home / "mcp.json"
        self.servers, self.stamp, self.errors = {}, None, []
        self.lock = threading.Lock()
        atexit.register(self.stop)

    def specs(self):
        with self.lock:
            stamp = self.path.stat().st_mtime_ns if self.path.is_file() else None
            if stamp != self.stamp:
                self._load()
                self.stamp = stamp
            return [{"name": self._name(server, tool), "description": str(tool.get("description", ""))[:1000],
                     "parameters": tool.get("inputSchema") or {"type": "object", "properties": {}}}
                    for server in self.servers.values() for tool in server.tools]

    @staticmethod
    def _name(server, tool):
        return re.sub(r"[^A-Za-z0-9_-]", "_", f"mcp__{server.name}__{tool['name']}")[:64]

    def _load(self):
        self.stop()
        self.errors = []
        if not self.path.is_file():
            return
        try:
            items = list(json.loads(self.path.read_text(encoding="utf-8-sig"))["mcpServers"].items())
        except (ValueError, KeyError, AttributeError, OSError) as error:
            self.errors.append(f"mcp.json is not valid: {error}")
            return
        for name, settings in items:
            try:
                self.servers[name] = Server(re.sub(r"\W", "_", name), settings, self.home)
            except (OSError, KeyError, TypeError) as error:
                log.warning("MCP server %s failed: %s", name, error)
                self.errors.append(f"MCP server {name} did not start: {error}")

    def call(self, full_name, args):
        """(text, base64 images)."""
        for server in self.servers.values():
            for tool in server.tools:
                if self._name(server, tool) == full_name:
                    result = server.request("tools/call", {"name": tool["name"], "arguments": args}, 600)
                    content = result.get("content", [])
                    text = "\n".join(c.get("text", "") for c in content if c.get("type") == "text")
                    images = [c["data"] for c in content
                              if c.get("type") == "image" and c.get("mimeType") == "image/jpeg"]
                    if result.get("isError"):
                        raise OSError(text or "The tool failed")
                    return text or "(no text output)", images
        raise OSError(f"There is no tool called {full_name}")

    def stop(self):
        for server in self.servers.values():
            server.stop()
        self.servers = {}
