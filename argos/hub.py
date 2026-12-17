"""Search Hugging Face, download any model and use the GGUF ones."""
import re
import shutil
import threading
from pathlib import Path, PurePosixPath
from urllib.parse import quote

import requests

from . import local
from .config import unseal

SITE = "https://huggingface.co"
FORMATS = ("gguf", "safetensors", "mlx", "onnx", "pytorch")
SORTS = ("downloads", "trendingScore", "likes", "lastModified")
# Size filter, in parameters. Its num_parameters filter does not match the totals shown (it let 35B models
# into "up to 3B"), so the range is applied here to the same figure the list displays.
SIZES = {"s3": (0, 3e9), "s8": (3e9, 8e9), "s14": (8e9, 14e9), "s35": (14e9, 35e9), "big": (35e9, float("inf"))}
REPO = re.compile(r"[\w.-]+(/[\w.-]+)?")
SHARD = re.compile(r"-(\d{5})-of-(\d{5})(?=\.\w+$)")
SUFFIXES = {".gguf": "GGUF", ".safetensors": "safetensors", ".onnx": "ONNX", ".bin": "PyTorch",
            ".pt": "PyTorch", ".pth": "PyTorch"}


# Q4_K_M, IQ3_XS, Q8_0, BF16...: how much each weight was squeezed
QUANT = re.compile(r"(?<![A-Za-z0-9])((?:IQ|Q)\d(?:_[A-Z0-9]+)*|BF16|F16|F32|MXFP4)(?![A-Za-z0-9])", re.I)


def quant(name):
    found = QUANT.search(name)
    return found.group(1).upper() if found else ""


def bits(label):
    """Bits per weight the label stands for, to order from the smallest to the most exact."""
    digits = re.search(r"\d+", label)
    return 4 if label == "MXFP4" else int(digits.group()) if digits else 99


def count(total):
    """7615616512 -> 7.6B"""
    if not isinstance(total, (int, float)) or total <= 0:
        return ""
    if total >= 1e9:
        return f"{total / 1e9:.1f}".removesuffix(".0") + "B"
    return f"{total / 1e6:.0f}M" if total >= 1e6 else str(int(total))


# The size a repository name states: Qwen3-8B, SmolLM-135M (not the A3B of a mixture of experts)
NAMED = re.compile(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)([BM])(?![A-Za-z0-9])", re.I)


# What a mixture of experts uses for each token: Qwen3-30B-A3B -> 3B
ACTIVE = re.compile(r"(?<![A-Za-z0-9.])A(\d+(?:\.\d+)?)B(?![A-Za-z0-9])")


def active(name):
    found = ACTIVE.search(name.rsplit("/", 1)[-1])
    return found.group(1) + "B" if found else ""


def _total(model, name=""):
    """Hugging Face adds up the parameters of one file of the repository, and sometimes picks a small
    one: when the name says a size and the total is far from it, the name wins."""
    total = (model.get("gguf") or {}).get("total") or (model.get("safetensors") or {}).get("total")
    found = NAMED.search(name.rsplit("/", 1)[-1])
    stated = float(found.group(1)) * (1e9 if found.group(2).upper() == "B" else 1e6) if found else 0
    if stated and not (isinstance(total, (int, float)) and 0.65 <= total / stated <= 1.35):
        total = stated
    return total if isinstance(total, (int, float)) else 0


def _params(model, name=""):
    return count(_total(model, name))


def _auth(token):
    return {"Authorization": f"Bearer {token}"} if token else {}


def _get(url, params=None, token=""):
    response = requests.get(url, params=params, headers=_auth(token), timeout=30)
    if response.status_code in (401, 403):
        raise ValueError("This model is private or gated: accept its terms on huggingface.co and "
                         "save your access token in Settings")
    response.raise_for_status()
    return response


def search(query, form="", sort="downloads", token="", size=""):
    params = [("search", str(query)[:100]), ("limit", 100 if size in SIZES else 40), ("direction", -1),
              ("sort", sort if sort in SORTS else "downloads")]
    params += [("expand[]", field) for field in
               ("downloads", "likes", "tags", "pipeline_tag", "lastModified", "gated", "gguf", "safetensors")]
    if form in FORMATS:
        params.append(("filter", form))
    models = _get(SITE + "/api/models", params, token).json()
    if size in SIZES:
        low, high = SIZES[size]
        models = [m for m in models if low < _total(m, m["id"]) <= high][:40]
    return [{"id": m["id"], "downloads": m.get("downloads", 0), "likes": m.get("likes", 0),
             "task": m.get("pipeline_tag") or "", "updated": str(m.get("lastModified", ""))[:10],
             "gated": bool(m.get("gated")), "formats": [f for f in FORMATS if f in m.get("tags", [])],
             "params": _params(m, m["id"]), "active": active(m["id"])}
            for m in models]


def _safe(repo, path=None):
    """Repository and file names come from outside and end up as paths on this disk."""
    if not REPO.fullmatch(repo) or ".." in repo:
        raise ValueError("Invalid model name")
    if path is None:
        return
    parts = PurePosixPath(path).parts
    if not parts or path.startswith("/") or any(c in path for c in '\\:*?"<>|') or ".." in parts:
        raise ValueError(f"Unsafe file name in the repository: {path}")


def _group(files):
    """Split files are one model: join their parts into one entry."""
    groups = {}
    for file in files:
        groups.setdefault(SHARD.sub("", file["path"]), []).append(file)
    result = []
    for name, parts in groups.items():
        parts.sort(key=lambda f: f["path"])
        suffix = PurePosixPath(name).suffix.lower()
        projector = suffix == ".gguf" and "mmproj" in name.lower()
        result.append({"name": name, "size": sum(p["size"] for p in parts), "parts": parts,
                       "format": SUFFIXES.get(suffix, ""), "projector": projector,
                       "quant": quant(name) if suffix == ".gguf" else "",
                       "usable": suffix == ".gguf" and not projector and "imatrix" not in name.lower()})
    # Models first, by bits per weight from the fewest to the most, and by size within the same bits
    # (IQ2_XXS before IQ2_S); then the rest by name
    return sorted(result, key=lambda e: (not e["usable"], bits(e["quant"]) if e["usable"] else 0,
                                         e["size"] if e["usable"] else 0, e["name"]))


FRONT_MATTER = re.compile(r"\A---\n.*?\n---\n", re.S)
HTML_TAG = re.compile(r"</?(?:div|img|p|br|a|span|details|summary|center|h[1-6]|table|tr|td|th|thead|tbody|picture|"
                      r"source|sup|sub|b|i|em|strong|hr|video|ul|ol|li|dl|dt|dd|small|font|u|del|ins|mark|figure|figcaption|"
                      r"section|article|header|footer|nav|aside|main|iframe)\b[^>]*>", re.I)


def readme_text(raw):
    """A model card as plain Markdown: without its YAML header, HTML, images and link addresses."""
    text = FRONT_MATTER.sub("", raw.replace("\r\n", "\n"), count=1)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    lines, fenced = [], False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced:
            line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", line))
            line = HTML_TAG.sub("", line)
        lines.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()[:60000]


class Hub:
    def __init__(self, config):
        self.config = config
        self.folder = config.home / "models" / "hf"
        self.download = None
        self.queue, self.worker = [], None
        self.recent = []  # the last downloads that ended, newest first
        self.lock = threading.Lock()

    def token(self):
        return unseal(self.config.data.get("hf_token_sealed", ""))

    def repo_folder(self, repo):
        _safe(repo)
        return self.folder / repo.replace("/", "--")

    def listing(self, repo):
        _safe(repo)
        url = f"{SITE}/api/models/{quote(repo)}/tree/main?recursive=true"
        files = []
        while url and len(files) < 5000:
            response = _get(url, token=self.token())
            for item in response.json():
                if item.get("type") == "file":
                    _safe(repo, item["path"])
                    lfs = item.get("lfs") or {}
                    files.append({"path": item["path"], "size": lfs.get("size", item.get("size", 0)),
                                  "sha": lfs.get("oid")})
            url = response.links.get("next", {}).get("url", "")
            url = url if url.startswith(SITE + "/") else None
        return _group(files)

    def readme(self, repo):
        """The model card, ready to show; empty when the repository has none."""
        _safe(repo)
        try:
            response = _get(f"{SITE}/{quote(repo)}/raw/main/README.md", token=self.token())
        except requests.HTTPError as error:
            if error.response is not None and error.response.status_code == 404:
                return ""
            raise
        return readme_text(response.content[:300_000].decode("utf-8", "replace"))

    def parameters(self, repo):
        """How many parameters the model has, as 7.6B; empty when Hugging Face does not say."""
        _safe(repo)
        try:
            info = _get(f"{SITE}/api/models/{quote(repo)}", [("expand[]", "gguf"), ("expand[]", "safetensors")],
                        self.token()).json()
        except (requests.RequestException, ValueError):
            return ""
        return _params(info, repo)

    def files(self, repo):
        """What the interface shows: every entry and whether it is already on this PC."""
        folder = self.repo_folder(repo)
        entries = self.listing(repo)
        for entry in entries:
            entry["downloaded"] = all((folder / p["path"]).is_file() for p in entry["parts"])
            del entry["parts"]
        return entries

    def start(self, repo, name=""):
        """Queue one entry, or the whole repository when name is empty. A GGUF model brings
        the smallest image projector of its repository, so it can see."""
        entries = self.listing(repo)
        chosen = [e for e in entries if not name or e["name"] == name]
        if not chosen:
            raise ValueError("That file is no longer in the repository")
        if name and chosen[0]["usable"]:
            chosen += sorted((e for e in entries if e["projector"]), key=lambda e: e["size"])[:1]
        files = {p["path"]: (p["size"], p["sha"]) for e in chosen for p in e["parts"]}
        folder = self.repo_folder(repo)
        folder.mkdir(parents=True, exist_ok=True)
        need = sum(size for path, (size, _) in files.items() if not (folder / path).is_file())
        free = shutil.disk_usage(folder).free
        if need > free:
            raise ValueError(f"Not enough disk space: {need / 1e9:.1f} GB needed, {free / 1e9:.1f} GB free")
        job = local.ModelDownload(folder, files, f"{SITE}/{quote(repo)}/resolve/main/", _auth(self.token()))
        job.label = f"{repo}: {name or 'all files'}"
        job.repo, job.name = repo, name
        with self.lock:
            if any(j.label == job.label for j in self.queue):
                return
            self.queue.append(job)
            if not (self.worker and self.worker.is_alive()):
                self.worker = threading.Thread(target=self._work, daemon=True)
                self.worker.start()

    def _work(self):
        """One download at a time, in the order they were asked for."""
        while True:
            with self.lock:
                if not self.queue:
                    self.worker = None
                    return
                self.download = self.queue[0]
                self.download.start()
            job = self.download
            job.thread.join()
            result = job.status()
            with self.lock:
                if self.queue and self.queue[0] is job:
                    self.queue.pop(0)
                self.recent.insert(0, {
                    "label": job.label, "total": result["total"], "seconds": result["elapsed"],
                    "average": result["average"],
                    "outcome": "failed" if result["error"] else "stopped" if result["missing"] else "finished",
                    "error": result["error"]})
                del self.recent[8:]
            if not result["missing"] and not result["error"]:
                self._offer(job)

    def _offer(self, job):
        """A GGUF model that has just arrived shows up in the model list, ready to pick. A whole
        repository adds nothing: it may hold a dozen quantizations of the same model."""
        if not job.name:
            return
        try:
            profile = self.profile(job.repo, job.name)
            if all(p["name"] != profile["name"] for p in self.config.data["profiles"]):
                self.config.save_profile(profile)
        except ValueError:
            pass  # not a model llama-server can run, or the user has deleted it already

    def status(self):
        with self.lock:
            jobs = [{"label": j.label, "total": sum(size for size, _ in j.files.values()),
                     "state": "downloading" if j is self.download else "waiting"} for j in self.queue]
            recent = list(self.recent)
        if not self.download:
            return {"running": False, "error": "", "done": 0, "total": 0, "label": "", "queued": 0,
                    "speed": 0, "average": 0, "peak": 0, "eta": None, "elapsed": 0, "history": [], "files": [],
                    "jobs": jobs, "recent": recent}
        worker = self.worker
        return {**self.download.status(), "label": self.download.label, "jobs": jobs, "recent": recent,
                "running": bool(worker and worker.is_alive()), "queued": max(len(self.queue) - 1, 0)}

    def cancel(self):
        with self.lock:
            del self.queue[1:]
            if self.download:
                self.download.cancel.set()

    def downloaded(self):
        """Repositories with files on this PC."""
        found = []
        for folder in sorted(self.folder.glob("*")) if self.folder.is_dir() else []:
            files = [p for p in folder.rglob("*") if p.is_file()]
            if files:
                found.append({"id": folder.name.replace("--", "/", 1), "size": sum(p.stat().st_size for p in files)})
        return found

    def delete(self, repo):
        folder = self.repo_folder(repo)
        if any(job.folder == folder for job in self.queue):
            raise ValueError("Stop its download first")
        if folder.is_dir():
            shutil.rmtree(folder)
        base = f"hf/{folder.name}/"
        for profile in list(self.config.data["profiles"]):
            if str((profile.get("local") or {}).get("model", "")).startswith(base):
                self.config.delete_profile(profile["name"])

    def profile(self, repo, name):
        """Model settings that make Argos serve a downloaded GGUF."""
        folder = self.repo_folder(repo)
        _safe(repo, name)
        downloaded = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*.gguf"))
        model = next((p for p in downloaded if SHARD.sub("", p) == name), None)
        if not model or "mmproj" in model.lower():
            raise ValueError("Download a GGUF model first")
        projectors = [p for p in downloaded if "mmproj" in p.lower()]
        base = f"hf/{folder.name}/"
        return {"name": f"{Path(name).stem} (this PC)", "type": "openai", "url": "http://localhost/v1",
                "model": "", "context": 16384, "vision": bool(projectors),
                "local": {"model": base + model, "projector": base + projectors[0] if projectors else ""}}
