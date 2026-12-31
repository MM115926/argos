"""User settings. API keys are stored encrypted with DPAPI."""
import base64
import copy
import ctypes
import json
import os
import shutil
import threading
from pathlib import Path

from . import spending

ROOT = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("ARGOS_HOME") or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "argos")

DEFAULTS = {
    "profiles": [
        {"name": "Local (llama-server)", "type": "openai", "url": "http://localhost:8089/v1",
         "model": "", "context": 20480},
        {"name": "Ollama", "type": "ollama", "url": "http://localhost:11434",
         "model": "qwen3-coder:30b", "context": 16384},
        {"name": "LM Studio", "type": "openai", "url": "http://localhost:1234/v1",
         "model": "", "context": 32768},
        {"name": "Claude (API)", "type": "anthropic", "url": "https://api.anthropic.com",
         "model": "claude-sonnet-5-5", "context": 200000, "vision": True},
        {"name": "ChatGPT (API)", "type": "openai", "url": "https://api.openai.com/v1",
         "model": "", "context": 128000, "vision": True},
    ],
    "active": "Local (llama-server)",
    "workspace": str(Path.home() / "Argos"),
    "free_mode": False,
    "sandbox": False,
    "hf_token_sealed": "",
    "disabled_skills": [],
    "allow_rules": [],  # lasting permissions: {"tool": ..., "match": ...}, see tools.rule_for
    "fallback": "",  # the model that goes on when the chosen one cannot be reached; empty: none
    "n8n": {"url": "", "key_sealed": "", "folder": ""},  # folder: where n8n is installed, to read its nodes
    "app": {
        "start_minimized": True,  # applies to the launch done by Windows at sign-in
        "keep_running": False,
        "animations": "full",
        "reactivity": 40,  # how much the particles follow the voice, 0 to 100
        "enter_sends": True,
        "open_tools": True,
        # A new name: the old max_steps saved 50 for everyone, chosen or not
        "phone": False,  # access from a phone on the same network
        "step_limit": 0,  # tool rounds before the agent pauses; 0 = no limit
        "spend_answer": 5,  # dollars one answer may cost before it pauses, and all of them in a day; 0 = no limit
        "spend_day": 0,
        "ask_sends": True,  # a message sent with Enter waits for a yes, unless the user has just asked for one
        "hide_secrets": True,  # keys, tokens and card numbers never go to a model on another computer
    },
    "voice": {
        "enabled": False,
        "wake": True,  # always listening for its name; off: only with the button, the shortcut or voice mode
        "follow_up": True,  # after answering it listens a moment without its name
        "speak": "voice",  # replies read aloud: to spoken requests, always or never
        "microphone": "",  # empty: the one chosen in Windows
        "speaker": "",
        "voice": 0,
        "speed": 1.05,
        "volume": 1.0,
        "language": "",  # of the voice; empty: the one Windows is in
        "shortcut": "ctrl+alt+v",
        "only_me": False,
        "conversation": False,  # voice mode, with no button; the name is needed only with "wake"
        "overlay": True,  # the small companion on the screen
        "captured": False,  # whether captures and streams show what is drawn on the screen
        "calls": "off",  # of Discord and WhatsApp: off, ask before answering, or auto
        "call_wait": 8,  # seconds left for the user to answer first
        "call_device": "",  # where it speaks: the other end is the microphone of the call. Empty: found by itself
        "call_name": "",  # who it answers for
        "call_notes": "",  # what it may say, or has to ask
        "call_aloud": True,  # whether the user hears the calls that sound in a silent speaker
        "call_voice": "",  # "mine": the user's own, from my-voice.wav. Empty: the usual one
    },
    "vision": {
        "detector": "rfdetr-medium",
        "confidence": 0.4,
        "ocr": True,
        "describe": True,
        "describer_url": "",
        "describer_model": "",
        "llama_server": "",
        "describer_gpu": False,
        "attach_camera": False,
    },
}


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data, protect):
    buffer = ctypes.create_string_buffer(data, len(data))
    source = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    function = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not function(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("DPAPI could not process the key")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(out.data)


def seal(secret):
    if not secret:
        return ""
    if os.name != "nt":
        raise OSError("Storing keys is only supported on Windows")
    return base64.b64encode(_dpapi(secret.encode(), True)).decode()


def unseal(sealed):
    if not sealed:
        return ""
    try:
        return _dpapi(base64.b64decode(sealed), False).decode()
    except (OSError, ValueError):
        return ""  # copied from another machine or user: it has to be typed again


def pictures():
    """The user's Pictures folder, which OneDrive may have moved."""
    if os.name == "nt":
        path = ctypes.create_unicode_buffer(260)
        if not ctypes.windll.shell32.SHGetFolderPathW(None, 0x27, None, 0, path) and path.value:
            return Path(path.value)
    return Path.home() / "Pictures"


def find_llama_server():
    found = shutil.which("llama-server")
    if found:
        return found
    for base in (ROOT.parent, ROOT):
        for candidate in base.glob("*/tools/llama/llama-server.exe"):
            return str(candidate)
    return ""


class Config:
    def __init__(self, home=HOME):
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True)
        self.path = self.home / "config.json"
        self.lock = threading.RLock()
        self.data = copy.deepcopy(DEFAULTS)
        self.ledger = spending.Ledger(self.home)
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding="utf-8"))
                nested = {k: {**self.data[k], **saved.get(k, {})} for k in ("vision", "app", "voice", "n8n")}
                self.data.update(saved)
                self.data.update(nested)
            except (ValueError, OSError):
                # Never overwrite a broken file: it may hold the user's keys
                self.path.replace(self.path.with_suffix(".roto.json"))
        # Own folder by default: with the whole user profile it would read secrets without asking
        if self.data["workspace"] == DEFAULTS["workspace"]:
            Path(self.data["workspace"]).mkdir(exist_ok=True)

    def save(self):
        with self.lock:
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
            temp.replace(self.path)

    def profile(self, name=None):
        name = name or self.data["active"]
        profiles = self.data["profiles"]
        found = next((p for p in profiles if p["name"] == name), profiles[0])
        return {**found, "key": unseal(found.get("key_sealed", ""))}

    def public(self):
        """Copy without keys, for the interface."""
        data = copy.deepcopy(self.data)
        data["has_hf_token"] = bool(data.pop("hf_token_sealed", ""))
        for profile in data["profiles"]:
            profile["has_key"] = bool(profile.pop("key_sealed", ""))
            profile["rates"] = (spending.rates({**profile, "price": None}) or ())[:2]  # shown where a price can be typed
        data["n8n"] = {"url": data["n8n"].get("url", ""), "has_key": bool(data["n8n"].get("key_sealed"))}
        return data

    def n8n(self):
        found = self.data["n8n"]
        return {"url": found.get("url", ""), "key": unseal(found.get("key_sealed", "")),
                "folder": found.get("folder", ""), "home": str(self.home)}

    def save_n8n(self, url, key="", folder=None, remove=False):
        url = str(url or "").strip().rstrip("/")
        if url and not url.startswith(("http://", "https://")):
            raise ValueError("The n8n address must start with http:// or https://")
        with self.lock:
            previous = self.data["n8n"]
            # Like a model's key: it never travels to another address
            sealed = previous.get("key_sealed", "") if previous.get("url") == url and not remove else ""
            if key.strip():
                sealed = seal(key.strip())
            folder = previous.get("folder", "") if folder is None else str(folder).strip().strip('"')
            self.data["n8n"] = {"url": url, "key_sealed": sealed if url else "", "folder": folder}
            self.save()

    def save_profile(self, profile, old_name=None):
        name = str(profile.get("name", "")).strip()
        if not name or profile.get("type") not in ("openai", "anthropic", "ollama"):
            raise ValueError("The model needs a name and a valid type")
        url = str(profile.get("url", "")).strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            raise ValueError("The URL must start with http:// or https://")
        with self.lock:
            profiles = self.data["profiles"]
            index = next((i for i, p in enumerate(profiles) if p["name"] == (old_name or name)), None)
            if any(p["name"] == name and i != index for i, p in enumerate(profiles)):
                raise ValueError("There is already a model with that name")
            previous = profiles[index] if index is not None else {}
            # The most context the user wants used; 0: all the model has
            most = int(profile.get("max_context", previous.get("max_context")) or 0)
            most = max(4096, most) if most else 0
            context = max(2048, int(profile.get("context") or 16384))
            entry = {
                "name": name,
                "type": profile["type"],
                "url": url,
                "model": str(profile.get("model", "")).strip(),
                "context": min(context, most or context),
                "vision": bool(profile.get("vision")),
                "tools": profile.get("tools") if profile.get("tools") in ("native", "text") else "native",
                # A stored key never travels to another server when the URL changes
                "key_sealed": previous.get("key_sealed", "") if previous.get("url") == url else "",
            }
            # Served by Argos itself until the user points it somewhere else
            kept = previous.get("local") if previous.get("url") == url else None
            if profile.get("local") or kept:
                entry["local"] = profile.get("local") or kept
            price = spending.price(profile["price"]) if "price" in profile else previous.get("price")
            if price:
                entry["price"] = price
            if most:
                entry["max_context"] = most
            if profile.get("key"):
                entry["key_sealed"] = seal(profile["key"].strip())
            if index is None:
                profiles.append(entry)
            else:
                profiles[index] = entry
            if old_name and self.data["active"] == old_name:
                self.data["active"] = name
            self.save()

    def set_context(self, name, size):
        """The context the server reported for this model, up to the maximum the user set."""
        with self.lock:
            found = next((p for p in self.data["profiles"] if p["name"] == name), None)
            if not found:
                return
            size = max(2048, min(size, found.get("max_context") or size))
            if found["context"] != size:
                found["context"] = size
                self.save()

    def delete_profile(self, name):
        with self.lock:
            rest = [p for p in self.data["profiles"] if p["name"] != name]
            if not rest:
                raise ValueError("At least one model must remain")
            self.data["profiles"] = rest
            if self.data["active"] == name:
                self.data["active"] = rest[0]["name"]
            self.save()
