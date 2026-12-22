"""n8n: read, build, switch on and run the user's workflows through its public REST API.

Workflows are given in a short form: node types without their package, versions filled in, and the
wiring as lines like "Check:true -> Send". The full n8n JSON is built from it, laid out left to right.
"""
import gzip
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

log = logging.getLogger("argos")
BASE = "n8n-nodes-base."
# Read from an n8n installed on this PC, never shipped with Argos: n8n's nodes are under its own licence
CATALOGUE = "n8n_nodes.json.gz"
SOURCES = ("{p}n8n-nodes-base/dist/types/nodes.json", "{p}@n8n/n8n-nodes-langchain/dist/types/nodes.json")
PREFIXES = ("", "n8n/node_modules/", ".pnpm/n8n-nodes-base@*/node_modules/", ".pnpm/@n8n+n8n-nodes-langchain@*/node_modules/")
KEEP = ("name", "displayName", "type", "default", "required", "description", "placeholder")
# Branch names an output can be called by, besides its number
OUTPUTS = {"true": 0, "false": 1, "done": 0, "loop": 1}
# The AI sub-nodes plug into an agent by these kinds, not by the main line
AI_KINDS = ("ai_languageModel", "ai_memory", "ai_tool", "ai_outputParser", "ai_embedding", "ai_vectorStore",
            "ai_document", "ai_textSplitter", "ai_retriever")
WIRE = re.compile(r"^\s*(.+?)(?::(\w+))?\s*-(?:\[(\w+)\])?>\s*(.+?)(?::(\d+))?\s*$")
WRITES = {"create", "update", "activate", "deactivate", "delete", "run"}
LOCAL = ("localhost", "127.0.0.1", "::1")
# What the public API takes back; a workflow read from it carries more
SETTINGS = ("executionOrder", "timezone", "saveExecutionProgress", "saveManualExecutions", "saveDataErrorExecution",
            "saveDataSuccessExecution", "executionTimeout", "errorWorkflow", "callerPolicy", "callerIds")
_starting = threading.Lock()
_flows = threading.Lock()


class N8nError(Exception):
    pass


_loaded = {}


def installs(folder=""):
    """Where n8n may be installed: the folder the user gave, the n8n on PATH, npm's global folder."""
    found = [Path(folder)] if folder else []
    program = shutil.which("n8n")
    if program:
        found.append(Path(program).resolve().parent)
    if os.environ.get("APPDATA"):
        found.append(Path(os.environ["APPDATA"]) / "npm")
    return found


def _sources(root):
    modules = Path(root) / "node_modules"
    for source in SOURCES:
        for prefix in PREFIXES:
            yield from sorted(modules.glob(source.format(p=prefix)))


def catalogue(home, folder=""):
    """Every node of the user's n8n, with its newest version and parameters; {} when no n8n is found."""
    path = Path(home) / CATALOGUE
    if str(path) in _loaded:
        return _loaded[str(path)]
    known = {}
    try:
        known = json.loads(gzip.decompress(path.read_bytes()))
    except (OSError, ValueError):
        for root in installs(folder):
            known = make_catalogue(_sources(root))
            if known:
                path.write_bytes(gzip.compress(json.dumps(known, separators=(",", ":")).encode(), 9))
                break
    if known:  # not found yet: looked for again next time, once n8n may be installed
        _loaded[str(path)] = known
    return known


def alive(url, timeout=2):
    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/healthz", timeout=timeout) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def program(folder=""):
    """(node, n8n's script, install folder) of an n8n on this PC, or None. Its own Node first: n8n 2 needs 24."""
    for root in installs(folder):
        script = root / "node_modules" / "n8n" / "bin" / "n8n"
        if script.exists():
            own = root / "node_modules" / ".bin" / "node.exe"
            node = str(own) if own.exists() else shutil.which("node")
            if node:
                return node, script, root
    return None


def ensure_running(settings, wait=90):
    """When n8n's address is on this PC and nothing answers there, start the installed n8n, without a
    window, and wait for it. It keeps running after Argos closes. True once it answers."""
    url = str(settings.get("url") or "")
    address = urllib.parse.urlsplit(url)
    if not url or address.hostname not in LOCAL:
        return True  # another machine: nothing to start from here
    if alive(url):
        return True
    with _starting:  # Argos starting and a tool call at once: one n8n
        if alive(url):
            return True
        found = program(settings.get("folder", ""))
        if not found:
            return False
        node, script, root = found
        env = {**os.environ, "N8N_PORT": str(address.port or 5678), "N8N_DIAGNOSTICS_ENABLED": "false",
               "N8N_VERSION_NOTIFICATIONS_ENABLED": "false", "N8N_SECURE_COOKIE": "false",
               "PATH": str(Path(node).parent) + os.pathsep + os.environ.get("PATH", "")}
        log = Path(settings["home"]) / "n8n.log" if settings.get("home") else None
        with open(log, "ab") if log else open(os.devnull, "wb") as out:
            subprocess.Popen([node, str(script), "start"], cwd=root, env=env, stdin=subprocess.DEVNULL,
                             stdout=out, stderr=subprocess.STDOUT,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        end = time.monotonic() + wait
        while time.monotonic() < end:
            if alive(url):
                return True
            time.sleep(1)
        return False


def _latest(entry):
    version = entry.get("version", 1)
    return max(version) if isinstance(version, list) else version


def _matches(condition, value):
    if isinstance(condition, dict) and "_cnd" in condition:
        (operator, limit), = condition["_cnd"].items()
        if operator == "between":
            return limit.get("from", value) <= value <= limit.get("to", value)
        if not isinstance(limit, (int, float)):
            return True
        return {"gte": value >= limit, "lte": value <= limit, "gt": value > limit, "lt": value < limit,
                "eq": value == limit, "not": value != limit}.get(operator, True)
    return condition == value


def _shown(prop, version):
    """Whether the property exists in this version of the node."""
    options = prop.get("displayOptions") or {}
    show = (options.get("show") or {}).get("@version")
    hide = (options.get("hide") or {}).get("@version")
    if show is not None and not any(_matches(c, version) for c in show):
        return False
    return not (hide is not None and any(_matches(c, version) for c in hide))


def _compact(prop, version, depth=0):
    item = {k: prop[k] for k in KEEP if k in prop and prop[k] not in ("", None, [], {})}
    if isinstance(item.get("description"), str):
        item["description"] = item["description"][:200]
    show = {k: v for k, v in ((prop.get("displayOptions") or {}).get("show") or {}).items() if k != "@version"}
    if show:
        item["shownWhen"] = show
    if prop.get("options") and depth < 3:
        choices = []
        for option in prop["options"]:
            if "value" in option:
                choices.append(option["value"])
            elif "values" in option:  # a group of a fixedCollection
                choices.append({"name": option.get("name"),
                                "values": [_compact(v, version, depth + 1) for v in option["values"]]})
            elif "name" in option and "type" in option:  # a field of a collection
                choices.append(_compact(option, version, depth + 1))
        item["options"] = choices
    return item


def make_catalogue(files):
    """n8n's dist/types/nodes.json files → {type: version, title, description, credentials, parameters}."""
    known = {}
    for path in files:
        # By the end of the path: pnpm keeps a copy of n8n-nodes-base inside the langchain package's folder
        tail = Path(path).as_posix()
        package = "@n8n/n8n-nodes-langchain" if tail.endswith("n8n-nodes-langchain/dist/types/nodes.json") \
            else "n8n-nodes-base"
        try:
            entries = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for entry in entries:
            name = entry["name"] if "." in entry["name"] else f"{package}.{entry['name']}"
            version = _latest(entry)
            if name in known and known[name]["version"] >= version:
                continue
            known[name] = {
                "version": version, "title": entry.get("displayName", ""),
                "description": str(entry.get("description", ""))[:200],
                "credentials": [c["name"] for c in entry.get("credentials") or []],
                "parameters": [_compact(p, version) for p in entry.get("properties", [])
                               if _shown(p, version) and p.get("type") != "notice"],
            }
    return known


def find_nodes(known, query):
    words = str(query or "").lower().split()
    found = []
    for name, node in known.items():
        text = f"{name} {node['title']} {node['description']}".lower()
        if all(w in text for w in words):
            found.append((not short_type(name).lower().startswith(words[0]) if words else 0, name))
    rows = [f"- {short_type(n)} v{known[n]['version']}: {known[n]['title']}. {known[n]['description']}"
            for _, n in sorted(found)[:30]]
    more = f"\n({len(found) - 30} more: narrow the search)" if len(found) > 30 else ""
    return ("\n".join(rows) + more) if rows else f"No node matches {query!r}."


def node_help(known, kind, resource="", operation=""):
    """The parameters of one node, as n8n expects them in its newest version."""
    name = full_type(kind)
    node = known.get(name)
    if not node:
        raise N8nError(f"Unknown node type {kind}: search with action nodes")
    wanted = {"resource": resource, "operation": operation}
    lines = [f"{short_type(name)} v{node['version']}: {node['title']}. {node['description']}"]
    if node["credentials"]:
        lines.append(f"Credentials (the user picks them in the editor): {', '.join(node['credentials'])}")
    for parameter in node["parameters"]:
        shown = parameter.get("shownWhen") or {}
        if any(value and key in shown and value not in shown[key] for key, value in wanted.items()):
            continue
        lines.append(json.dumps(parameter, ensure_ascii=False))
    text = "\n".join(lines)
    if len(text) > 14000:
        text = text[:14000] + "\n[cut: give resource and operation to see only theirs]"
    return text


def full_type(name):
    name = str(name).strip()
    return name if "." in name else BASE + name


def short_type(name):
    return name[len(BASE):] if name.startswith(BASE) else name


def _item(node, known):
    """One node of the short form → n8n's."""
    if not isinstance(node, dict) or not str(node.get("name", "")).strip() or not node.get("type"):
        raise N8nError("every node needs a name and a type")
    name = str(node["name"]).strip()
    kind = full_type(node["type"])
    entry = (known or {}).get(kind)
    if not entry and not node.get("typeVersion"):
        raise N8nError(f"Unknown node type {node['type']} (node {name}): search with action nodes, or give "
                       "typeVersion for a community node" if known else
                       f"Give typeVersion for node {name}: no n8n is installed on this PC for Argos to read "
                       "its nodes from (npm install -g n8n, or set its folder in config.json under n8n.folder)")
    item = {"name": name, "type": kind,
            "typeVersion": node.get("typeVersion") or entry["version"],
            "parameters": node.get("parameters") or {}}
    for key in ("credentials", "disabled", "notes", "webhookId", "onError", "retryOnFail", "alwaysOutputData",
                "executeOnce", "position", "id"):
        if key in node:
            item[key] = node[key]
    if kind.endswith((".webhook", ".formTrigger")) and "webhookId" not in item:
        item["webhookId"] = str(item["parameters"].get("path") or name).strip("/")
    return item


def _needs_trigger(nodes):
    if not any(_trigger(n["type"]) for n in nodes):
        raise N8nError("the workflow has no trigger: start it with manualTrigger, scheduleTrigger, webhook or "
                       "another *Trigger node")


def build(workflow, known=None):
    """The short form → the JSON n8n stores. Raises N8nError on what n8n would reject or wire wrong."""
    if not isinstance(workflow, dict) or not str(workflow.get("name", "")).strip():
        raise N8nError("workflow needs a name")
    nodes = workflow.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        raise N8nError("workflow needs a list of nodes")
    built, names = [], set()
    for node in nodes:
        item = _item(node, known)
        if item["name"] in names:
            raise N8nError(f"two nodes are called {item['name']}: names must be unique")
        names.add(item["name"])
        built.append(item)
    _needs_trigger(built)
    connections = wire(workflow.get("connections") or [], names)
    _layout(built, connections)
    body = {"name": str(workflow["name"]).strip(), "nodes": built, "connections": connections,
            "settings": workflow.get("settings") or {"executionOrder": "v1"}}
    return body


def _trigger(kind):
    return kind.lower().endswith("trigger") or kind.endswith((".webhook", ".formTrigger", ".emailReadImap"))


def wire(lines, names):
    """["A -> B", "Check:false -> C", "Model -[ai_languageModel]> Agent"] → n8n connections.
    The full n8n form (a dict) is accepted as it is, once its names are checked."""
    if isinstance(lines, dict):
        for source, kinds in lines.items():
            if source not in names:
                raise N8nError(f"connections name a node that does not exist: {source}")
            for outputs in kinds.values():
                for output in outputs:
                    for link in output or []:
                        if link.get("node") not in names:
                            raise N8nError(f"connections name a node that does not exist: {link.get('node')}")
        return lines
    if not isinstance(lines, list):
        raise N8nError("connections must be a list of lines like \"A -> B\"")
    connections = {}
    for line in lines:
        found = WIRE.match(str(line))
        if not found:
            raise N8nError(f"cannot read the connection {line!r}: write it like \"A -> B\" or \"If:false -> C\"")
        source, output, kind, target, entry = found.groups()
        for name in (source, target):
            if name not in names:
                raise N8nError(f"{line!r} names a node that does not exist: {name}")
        kind = kind or "main"
        if kind != "main" and kind not in AI_KINDS:
            raise N8nError(f"unknown connection kind {kind}: use one of {', '.join(AI_KINDS)}")
        if output is None:
            index = 0
        elif output.isdigit():
            index = int(output)
        elif output.lower() in OUTPUTS:
            index = OUTPUTS[output.lower()]
        else:
            raise N8nError(f"unknown output {output!r} in {line!r}: use a number, true/false or done/loop")
        outputs = connections.setdefault(source, {}).setdefault(kind, [])
        while len(outputs) <= index:
            outputs.append([])
        outputs[index].append({"node": target, "type": kind, "index": int(entry or 0)})
    return connections


def _layout(nodes, connections):
    """Columns by distance from the trigger, rows within a column; AI sub-nodes sit under their agent."""
    if all("position" in n for n in nodes):
        return
    depth = {n["name"]: 0 for n in nodes if _trigger(n["type"])}
    below = {}
    for _ in range(len(nodes)):
        for source, kinds in connections.items():
            for kind, outputs in kinds.items():
                for output in outputs:
                    for link in output or []:
                        if kind != "main":
                            below[source] = link["node"]
                        elif source in depth and link["node"] not in depth:  # first reach: loops stay put
                            depth[link["node"]] = depth[source] + 1
    rows = {}
    for node in nodes:
        if "position" in node:
            continue
        if node["name"] in below:
            continue
        column = depth.get(node["name"], max(depth.values(), default=0) + 1)
        row = rows.get(column, 0)
        rows[column] = row + 1
        node["position"] = [250 + column * 260, 300 + row * 180]
    # A row of sub-nodes under each node they plug into; the rows below make room for them
    waiting = [n for n in nodes if "position" not in n]
    while waiting:
        hosts = {}
        for node in waiting:
            host = next((n for n in nodes if n["name"] == below[node["name"]] and "position" in n), None)
            if host:
                hosts.setdefault(host["name"], (host, []))[1].append(node)
        if not hosts:  # plugged into each other: anywhere will do
            for count, node in enumerate(waiting):
                node["position"] = [250 + count * 210, 100]
            return
        for y in sorted({host["position"][1] for host, _ in hosts.values()}, reverse=True):
            for node in nodes:
                if "position" in node and node["position"][1] > y:
                    node["position"][1] += 200
            right = None  # of the row, so that two neighbours' sub-nodes do not overlap
            for host, plugged in sorted(hosts.values(), key=lambda h: h[0]["position"][0]):
                if host["position"][1] != y:
                    continue
                x = host["position"][0] - 105 * (len(plugged) - 1)
                x = x if right is None else max(x, right + 210)
                for count, node in enumerate(plugged):
                    right = x + count * 210
                    node["position"] = [right, y + 200]
        waiting = [n for n in waiting if "position" not in n]


class Client:
    def __init__(self, url, key, timeout=30):
        if not url or not key:
            raise N8nError("n8n is not set up: add its address and an API key in Settings → n8n")
        self.url = str(url).rstrip("/")
        self.key = str(key)
        self.timeout = timeout

    def request(self, method, path, body=None, query=None):
        address = f"{self.url}/api/v1{path}"
        if query:
            address += "?" + urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(address, data, method=method, headers={
            "X-N8N-API-KEY": self.key, "Accept": "application/json",
            **({"Content-Type": "application/json"} if data else {})})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            with error:
                detail = error.read().decode("utf-8", "replace")[:600]
            try:
                detail = json.loads(detail).get("message", detail)
            except (ValueError, AttributeError):
                pass
            if error.code == 401:
                raise N8nError("n8n refused the API key: make a new one in n8n → Settings → n8n API") from None
            raise N8nError(f"n8n answered {error.code}: {detail}") from None
        except (urllib.error.URLError, OSError) as error:
            raise N8nError(f"Cannot reach n8n at {self.url}: {getattr(error, 'reason', error)}") from None
        return json.loads(raw) if raw else {}

    def editor(self, number):
        return f"{self.url}/workflow/{number}"

    def workflows(self):
        found, cursor = [], None
        while True:
            page = self.request("GET", "/workflows", query={"limit": 250, "cursor": cursor})
            found += page.get("data", [])
            cursor = page.get("nextCursor")
            if not cursor or len(found) >= 1000:
                return found


def _brief(node):
    parameters = json.dumps(node.get("parameters") or {}, ensure_ascii=False)
    if len(parameters) > 1500:
        parameters = parameters[:1500] + "…"
    extra = " (disabled)" if node.get("disabled") else ""
    creds = f" credentials: {', '.join(node['credentials'])}" if node.get("credentials") else ""
    return f"- {node['name']} [{short_type(node['type'])} v{node.get('typeVersion')}]{extra}{creds}\n  {parameters}"


def describe(workflow, client):
    lines = [f"{workflow.get('name')} (id {workflow.get('id')}, {'active' if workflow.get('active') else 'inactive'})",
             f"Editor: {client.editor(workflow.get('id'))}", "Nodes:"]
    lines += [_brief(n) for n in workflow.get("nodes", [])]
    wires = []
    for source, kinds in (workflow.get("connections") or {}).items():
        for kind, outputs in kinds.items():
            for index, output in enumerate(outputs):
                for link in output or []:
                    tag = f"-[{kind}]>" if kind != "main" else "->"
                    wires.append(f"{source}{':' + str(index) if index else ''} {tag} {link['node']}")
    lines += ["Connections:"] + [f"- {w}" for w in wires]
    return "\n".join(lines)


def _execution(data):
    """What happened in one run, node by node: items out, and the error where it stopped."""
    status = data.get("status") or ("success" if data.get("finished") else "unknown")
    lines = [f"Execution {data.get('id')} of workflow {data.get('workflowId')}: {status}, "
             f"started {data.get('startedAt')}, stopped {data.get('stoppedAt')}"]
    result = ((data.get("data") or {}).get("resultData") or {})
    for name, runs in (result.get("runData") or {}).items():
        for run in runs:
            if run.get("error"):
                error = run["error"]
                lines.append(f"- {name}: ERROR {error.get('message')} {error.get('description') or ''}".rstrip())
                continue
            outputs = (run.get("data") or {}).get("main") or []
            counts = [len(o or []) for o in outputs]
            sample = next((o[0].get("json") for o in outputs if o), None)
            shown = json.dumps(sample, ensure_ascii=False)[:400] if sample is not None else ""
            lines.append(f"- {name}: {'/'.join(map(str, counts)) or 0} item(s) {shown}".rstrip())
    if result.get("error"):
        lines.append(f"Stopped by: {result['error'].get('message')}")
    return "\n".join(lines)


# -- the drawing ---------------------------------------------------------------
# Each chat keeps the workflow it is working on: the model draws it in steps, the window shows it grow,
# and it reaches n8n when it is saved.
def flow_path(home, chat):
    return Path(home) / "flows" / f"{chat or 'last'}.json"


def read_flow(home, chat):
    try:
        with _flows:
            return json.loads(flow_path(home, chat).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_flow(home, chat, flow):
    file = flow_path(home, chat)
    with _flows:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(flow, ensure_ascii=False), encoding="utf-8")


def _flow(body, number="", saved=False, fresh=()):
    return {"name": body.get("name", ""), "id": str(number or ""), "saved": saved, "fresh": list(fresh), "run": {},
            "nodes": body.get("nodes") or [], "connections": body.get("connections") or {},
            "settings": body.get("settings") or {"executionOrder": "v1"}, "auto": []}


def move(home, chat, name, x, y):
    """The user dragged a node of the drawing: it stays there, and n8n gets it when the workflow is saved or opened."""
    flow = read_flow(home, chat)
    node = next((n for n in (flow or {}).get("nodes", []) if n["name"] == name), None)
    if not node:
        raise ValueError(f"There is no node called {name}")
    node["position"] = [round(max(-1e6, min(1e6, float(at)))) for at in (x, y)]
    flow["auto"] = [n for n in flow["auto"] if n != name]
    flow["moved"] = sorted({*flow.get("moved", []), name})
    save_flow(home, chat, flow)
    return flow


def save_places(settings, home, chat):
    """Takes to n8n only where the user put the nodes, over the workflow as it is there now."""
    flow = read_flow(home, chat)
    if not flow or not flow["id"] or not flow.get("moved"):
        return
    places = {n["name"]: n["position"] for n in flow["nodes"] if n["name"] in flow["moved"]}
    client = Client(settings.get("url"), settings.get("key"))
    try:
        there = client.request("GET", f"/workflows/{flow['id']}")
        for node in there["nodes"]:
            node["position"] = places.get(node["name"], node["position"])
        client.request("PUT", f"/workflows/{flow['id']}", _body(there))
    except N8nError as error:
        log.warning("The places of the nodes could not be saved in n8n: %s", error)
        return
    save_flow(home, chat, {**flow, "moved": []})


def _links(connections):
    """Every wire as (source, kind, output, link)."""
    for source, kinds in connections.items():
        for kind, outputs in kinds.items():
            for index, output in enumerate(outputs or []):
                for link in output or []:
                    yield source, kind, index, link


def draw(flow, change, known=None):
    """The next step of a drawing: nodes added or changed, wires added (connections) or cut, nodes removed."""
    if not isinstance(change, dict):
        raise N8nError("draw needs workflow: {name, nodes, connections, remove, cut}")
    for key in ("nodes", "remove", "cut"):
        if not isinstance(change.get(key) or [], list):
            raise N8nError(f"{key} must be a list")
    name = str(change.get("name") or "").strip()
    if not flow or (name and name != flow["name"]):  # another name is another workflow
        if not name:
            raise N8nError("the first draw needs the workflow's name")
        flow = _flow({"name": name})
    nodes = {n["name"]: n for n in flow["nodes"]}
    auto = set(flow["auto"])
    links = list(_links(flow["connections"]))
    for gone in change.get("remove") or []:
        if gone not in nodes:
            raise N8nError(f"there is no node called {gone} to remove")
        del nodes[gone]
        auto.discard(gone)
        links = [w for w in links if gone not in (w[0], w[3]["node"])]
    fresh = []
    for node in change.get("nodes") or []:
        if not isinstance(node, dict):
            raise N8nError("every node needs a name and a type")
        old = nodes.get(str(node.get("name", "")).strip())
        item = _item({**old, **node} if old else node, known)
        if old and "typeVersion" not in node and full_type(node.get("type") or old["type"]) != old["type"]:
            item = _item({**{k: v for k, v in old.items() if k != "typeVersion"}, **node}, known)
        if "position" in node:
            auto.discard(item["name"])
        elif not old:
            auto.add(item["name"])
        nodes[item["name"]] = item
        fresh.append(item["name"])
    cut = [(s, k, i, w["node"], w["index"]) for s, k, i, w in _links(wire(change.get("cut") or [], nodes))]
    links = [w for w in links if (w[0], w[1], w[2], w[3]["node"], w[3].get("index", 0)) not in cut]
    connections = {}
    for source, kind, index, link in links + list(_links(wire(change.get("connections") or [], nodes))):
        outputs = connections.setdefault(source, {}).setdefault(kind, [])
        while len(outputs) <= index:
            outputs.append([])
        if link not in outputs[index]:
            outputs[index].append(link)
    flow = {**flow, "nodes": list(nodes.values()), "connections": connections, "auto": sorted(auto),
            "fresh": fresh, "saved": False, "run": {}}
    _arrange(flow)
    return flow


def _arrange(flow):
    """Lays out again what nobody has placed by hand; the rest stays where it is."""
    auto = set(flow["auto"])
    loose = [n for n in flow["nodes"] if n["name"] in auto]
    for node in loose:
        node.pop("position", None)
    if len(loose) == len(flow["nodes"]):
        _layout(flow["nodes"], flow["connections"])
        return
    placed = {n["name"]: n["position"] for n in flow["nodes"] if "position" in n}
    for node in loose:
        near = next((placed[s] for s, _, _, w in _links(flow["connections"])
                     if w["node"] == node["name"] and s in placed), None)
        host = next((placed[w["node"]] for s, k, _, w in _links(flow["connections"])
                     if s == node["name"] and k != "main" and w["node"] in placed), None)
        x, y = ([near[0] + 260, near[1]] if near else [host[0], host[1] + 200] if host else
                [min(p[0] for p in placed.values()), max(p[1] for p in placed.values()) + 180])
        while any(abs(x - p[0]) < 210 and abs(y - p[1]) < 120 for p in placed.values()):
            y += 180
        node["position"] = placed[node["name"]] = [x, y]


def _body(flow):
    """What is sent to n8n to save a drawing."""
    _needs_trigger(flow["nodes"])
    settings = {k: v for k, v in (flow.get("settings") or {}).items() if k in SETTINGS}
    return {"name": flow["name"], "nodes": flow["nodes"], "connections": flow["connections"],
            "settings": settings or {"executionOrder": "v1"}}


def view(flow, url=""):
    """What the window draws."""
    if not flow or not flow.get("nodes"):
        return None
    kinds = {n["name"]: short_type(n["type"]) for n in flow["nodes"]}
    names = {"if": ("true", "false"), "splitInBatches": ("done", "loop")}
    nodes = []
    for node in flow["nodes"]:
        parameters = json.dumps(node.get("parameters") or {}, ensure_ascii=False, indent=2)
        x, y = (node.get("position") or [0, 0])[:2]
        nodes.append({"name": node["name"], "kind": kinds[node["name"]], "x": x, "y": y,
                      "trigger": _trigger(node["type"]), "disabled": bool(node.get("disabled")),
                      "parameters": parameters[:4000], "fresh": node["name"] in flow.get("fresh", []),
                      "run": (flow.get("run") or {}).get(node["name"])})
    wires = []
    for source, kind, index, link in _links(flow["connections"]):
        outputs = names.get(kinds.get(source), ())
        label = kind[3:] if kind != "main" else outputs[index] if index < len(outputs) else str(index or "")
        wires.append({"from": source, "to": link["node"], "ai": kind != "main", "output": index, "label": label})
    return {"name": flow["name"], "id": flow["id"], "saved": flow["saved"] and not flow.get("moved"), "nodes": nodes, "wires": wires,
            "url": f"{str(url).rstrip('/')}/workflow/{flow['id']}" if flow["id"] else ""}


def _steps(data):
    """Each node's outcome in a run, for the drawing."""
    found = {}
    for name, runs in (((data.get("data") or {}).get("resultData") or {}).get("runData") or {}).items():
        for run in runs:
            outputs = (run.get("data") or {}).get("main") or []
            error = run.get("error")
            before = found.get(name) or {"ok": True, "items": 0, "error": ""}
            found[name] = {"ok": before["ok"] and not error, "items": before["items"] + sum(len(o or []) for o in outputs),
                           "error": str(error.get("message") or "failed")[:500] if error else before["error"]}
    return found


def run_tool(settings, args):
    """The n8n tool. settings: {"url", "key"}."""
    action = str(args.get("action", ""))
    known = catalogue(settings["home"], settings.get("folder", "")) if settings.get("home") else {}
    if action in ("nodes", "node"):  # the catalogue needs no server
        if not known:
            raise N8nError("No n8n is installed on this PC to read its nodes from (npm install -g n8n, or set "
                           "its folder in config.json under n8n.folder). Use the node types and versions you know.")
        if action == "nodes":
            return find_nodes(known, args.get("query"))
        return node_help(known, args.get("type") or "", str(args.get("resource") or ""), str(args.get("operation") or ""))
    home, chat = settings.get("home"), settings.get("chat", "")
    flow = read_flow(home, chat) if home else None
    keep = (lambda f: save_flow(home, chat, f)) if home else (lambda f: None)
    if action == "draw":  # nor does drawing: it reaches n8n when it is saved
        flow = draw(flow, args.get("workflow"), known)
        keep(flow)
        reached = {w["node"] for _, _, _, w in _links(flow["connections"])}
        plugged = {s for s, kind, _, _ in _links(flow["connections"]) if kind != "main"}
        loose = [n["name"] for n in flow["nodes"]
                 if n["name"] not in reached | plugged and not _trigger(n["type"]) and not n["type"].endswith("stickyNote")]
        return (f"Drawn: {flow['name']} has {len(flow['nodes'])} node(s)."
                + (f" Nothing reaches yet: {', '.join(loose)}." if loose else "")
                + (" Not saved in n8n yet: update with no workflow saves it." if flow["id"]
                   else " Not in n8n yet: create with no workflow saves it."))
    if not ensure_running(settings):
        raise N8nError(f"n8n is not answering at {settings.get('url')}, and no n8n installed on this PC was found to "
                       "start (npm install -g n8n, or set its folder in config.json under n8n.folder)")
    client = Client(settings.get("url"), settings.get("key"))
    number = str(args.get("id") or "").strip()
    drawn = action in ("create", "update") and not args.get("workflow")
    if drawn:
        if not flow or not flow["nodes"]:
            raise N8nError(f"{action} needs workflow, or something drawn before with draw")
        if action == "create" and flow["id"]:
            raise N8nError(f"It is already in n8n with id {flow['id']}: save the changes with update")
        if action == "update" and not flow["id"] and not number:
            raise N8nError("The drawing is not in n8n yet: save it with create")
        if number and flow["id"] and number != flow["id"]:
            raise N8nError(f"What is drawn is workflow {flow['id']}, not {number}: get {number} first")
        number = number or flow["id"]
    if action in ("get", "update", "activate", "deactivate", "delete", "run") and not number:
        raise N8nError(f"{action} needs the workflow id")
    if action == "list":
        items = client.workflows()
        if not items:
            return "There are no workflows yet."
        return "\n".join(f"- {w['id']}: {w['name']} ({'active' if w.get('active') else 'inactive'})" for w in items)
    if action == "get":
        found = client.request("GET", f"/workflows/{number}")
        keep(_flow(found, number, saved=True))
        return describe(found, client)
    if action in ("create", "update"):
        body = _body(flow) if drawn else build(args.get("workflow"), known)
        if action == "create":
            made = client.request("POST", "/workflows", body)
        else:
            made = client.request("PUT", f"/workflows/{number}", body)
        keep({**flow, "id": str(made.get("id") or number), "saved": True, "moved": []} if drawn else
             _flow(body, made.get("id") or number, saved=True, fresh=[n["name"] for n in body["nodes"]]))
        return (f"Workflow {'created' if action == 'create' else 'saved'}: {made.get('name')} (id {made.get('id')}), "
                f"{len(made.get('nodes', []))} nodes. Editor: {client.editor(made.get('id'))}\n"
                "Credentials, if any node needs one, are chosen by the user in the editor.")
    if action in ("activate", "deactivate"):
        made = client.request("POST", f"/workflows/{number}/{action}")
        return f"{made.get('name')} is now {'active' if made.get('active') else 'inactive'}."
    if action == "delete":
        made = client.request("DELETE", f"/workflows/{number}")
        if flow and flow["id"] == number:
            keep({**flow, "id": "", "saved": False})
        return f"Deleted {made.get('name')} (id {number})."
    if action == "executions":
        page = client.request("GET", "/executions", query={"workflowId": number or None, "limit": 10})
        rows = [f"- {e['id']}: {e.get('status') or ('success' if e.get('finished') else '?')} "
                f"{e.get('startedAt')} (workflow {e.get('workflowId')})" for e in page.get("data", [])]
        return "\n".join(rows) or "No executions yet."
    if action == "execution":
        execution = str(args.get("execution") or "").strip()
        if not execution:
            raise N8nError("execution needs the execution id")
        found = client.request("GET", f"/executions/{execution}", query={"includeData": "true"})
        if flow and flow["id"] and flow["id"] == str(found.get("workflowId")):
            keep({**flow, "run": _steps(found)})
        return _execution(found)
    if action == "run":
        return _run(client, client.request("GET", f"/workflows/{number}"), args.get("data"))
    raise N8nError("action must be nodes, node, list, get, draw, create, update, activate, deactivate, delete, run, executions or execution")


def _run(client, workflow, data):
    """Through its Webhook trigger: the public API cannot start a workflow any other way."""
    hook = next((n for n in workflow.get("nodes", []) if n["type"] == BASE + "webhook" and not n.get("disabled")), None)
    if not hook:
        raise N8nError("Only a workflow that starts with a Webhook node can be run from here. Add one, or switch it "
                       "on with activate and let its schedule run it.")
    if not workflow.get("active"):
        raise N8nError("Activate the workflow first: its webhook only listens while it is active")
    path = str(hook["parameters"].get("path") or hook.get("webhookId") or "").strip("/")
    method = str(hook["parameters"].get("httpMethod") or "GET").upper()
    address = f"{client.url}/webhook/{path}"
    body = None if method == "GET" else json.dumps(data if data is not None else {}).encode()
    if method == "GET" and isinstance(data, dict):
        address += "?" + urllib.parse.urlencode(data)
    request = urllib.request.Request(address, body, method=method,
                                     headers={"Content-Type": "application/json"} if body else {})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            answer = response.read().decode("utf-8", "replace")
            code = response.status
    except urllib.error.HTTPError as error:
        with error:
            answer, code = error.read().decode("utf-8", "replace"), error.code
    except (urllib.error.URLError, OSError) as error:
        raise N8nError(f"Cannot reach the webhook {address}: {getattr(error, 'reason', error)}") from None
    return (f"{method} {address} → {code}\n{answer[:4000]}\n"
            "To see each step, use action executions and then execution with its id.")


def check(settings):
    """For the Settings test: how many workflows the key can see."""
    if not ensure_running(settings):
        raise N8nError(f"n8n is not answering at {settings.get('url')} and no n8n was found on this PC to start")
    return len(Client(settings.get("url"), settings.get("key"), timeout=10).workflows())
