"""Talks to the three server types and returns a single format.

Internal messages:
  {"role": "user", "content": str, "images": [base64 jpeg]}
  {"role": "assistant", "content": str, "tool_calls": [{"id", "name", "args"}]}
  {"role": "tool", "id": str, "name": str, "content": str, "images": [...]}

stream() yields ("text", chunk), ("thinking", chunk) and finally ("done", reply).
"""
import json
import re
import socket
import uuid
from urllib.parse import quote, urlsplit

import requests

TIMEOUT = (10, 600)  # connect, wait for the next chunk (a large model is slow to start)


class ProviderError(Exception):
    pass


def unload_server(profile):
    """Ask a server on this computer to let go of its model. Those that cannot just say no."""
    if urlsplit(profile["url"]).hostname not in ("localhost", "::1"):
        return
    root = near(profile["url"]).rstrip("/").removesuffix("/v1")
    try:
        requests.post(root + "/unload", timeout=15)
    except requests.RequestException:
        pass


def near(url):
    """localhost resolved to IPv4: trying IPv6 first costs 2 s per request on Windows."""
    if urlsplit(url).hostname == "localhost":
        return url.replace("localhost", socket.gethostbyname("localhost"), 1)
    return url


def _v1(url):
    url = url.rstrip("/")
    return url if urlsplit(url).path.strip("/") else url + "/v1"


def _headers(profile):
    key = profile.get("key")
    if profile["type"] == "anthropic":
        return {"x-api-key": key or "", "anthropic-version": "2023-06-01"}
    return {"Authorization": f"Bearer {key}"} if key else {}


def _post(url, profile, body, stream=True):
    try:
        response = requests.post(near(url), json=body, headers=_headers(profile), stream=stream, timeout=TIMEOUT)
    except requests.RequestException as error:
        raise ProviderError(f"Cannot connect to {url}: {error}") from None
    if response.status_code >= 400:
        raise ProviderError(f"HTTP {response.status_code} from {url}: {response.text[:600]}")
    return response


def _lines(response):
    try:
        for raw in response.iter_lines(chunk_size=None):
            if raw:
                yield raw.decode("utf-8", "replace")
    except requests.RequestException as error:
        raise ProviderError(f"The model response was cut off: {error}") from None


def _sse(response):
    for line in _lines(response):
        if line.startswith("data:"):
            data = line[5:].strip()
            if data == "[DONE]":
                return
            try:
                yield json.loads(data)
            except ValueError:
                continue


def parse_args(raw):
    if isinstance(raw, dict):
        return raw
    if not str(raw).strip():
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        return {"_invalid": str(raw)[:2000]}
    return value if isinstance(value, dict) else {"_invalid": str(raw)[:2000]}


def _decode_call(body, names):
    """{"name": …, "arguments": …} of a known tool; tolerates extra braces."""
    try:
        data, end = json.JSONDecoder(strict=False).raw_decode(body.strip())
    except ValueError:
        return None
    if body.strip()[end:].strip(" }\n") or not isinstance(data, dict) or data.get("name") not in names:
        return None
    args = data.get("arguments", data.get("parameters", {}))
    return {"id": "t" + uuid.uuid4().hex[:12], "name": data["name"], "args": parse_args(args)}


def text_tool_calls(text, names):
    """Many local models write the call as text instead of using the tool_calls field."""
    tagged = list(re.finditer(r"<tool_call>\s*(.*?)\s*(?:</tool_call>|\Z)", text, re.S))
    if tagged:
        found = [(_decode_call(m.group(1), names), m.span()) for m in tagged]
        found = [(call, span) for call, span in found if call]
        for _, (start, end) in reversed(found):
            text = text[:start] + text[end:]
        return [call for call, _ in found], text.strip()
    # Without tags it only counts at the start or end: JSON in the middle of an explanation is an example
    fences = list(re.finditer(r"```[\w-]*[ \t]*\n(.*?)\n[ \t]*```", text, re.S))
    if fences and not text[:fences[0].start()].strip():
        call = _decode_call(fences[0].group(1), names)
        if call:
            return [call], ""  # whatever follows was written without seeing the result
    if fences and not text[fences[-1].end():].strip():
        call = _decode_call(fences[-1].group(1), names)
        if call:
            return [call], text[:fences[-1].start()].strip()
    if text.lstrip().startswith("{"):
        call = _decode_call(text, names)
        if call:
            return [call], ""
    return [], text.strip()


class _Think:
    """Splits <think>…</think> (or another pair of tags) from the rest even when it arrives in pieces."""

    def __init__(self, opening="<think>", closing="</think>", inner="thinking", outer="text"):
        self.tags, self.kinds = (opening, closing), (outer, inner)
        self.inside, self.buffer, self.count = False, "", 0

    def feed(self, chunk, final=False):
        self.buffer += chunk
        out = []
        while self.buffer:
            tag = self.tags[self.inside]
            kind = self.kinds[self.inside]
            at = self.buffer.find(tag)
            if at >= 0:
                if at:
                    out.append((kind, self.buffer[:at]))
                self.buffer, self.inside = self.buffer[at + len(tag):], not self.inside
                self.count += self.inside
                continue
            keep = 0
            if not final:
                keep = next((n for n in range(len(tag) - 1, 0, -1) if self.buffer.endswith(tag[:n])), 0)
            if len(self.buffer) > keep:
                out.append((kind, self.buffer[:len(self.buffer) - keep]))
            self.buffer = self.buffer[len(self.buffer) - keep:]
            break
        return out


def _openai_messages(system, messages, text_mode):
    out = [{"role": "system", "content": system}]
    pending_images = []

    def flush():
        # Tool images go after all the results, not between them
        if pending_images:
            out.append({"role": "user", "content": [{"type": "text", "text": "Image from the tool:"}]
                        + [_image_url(i) for i in pending_images]})
            pending_images.clear()

    for message in messages:
        role = message["role"]
        if role == "tool":
            if text_mode:
                out.append({"role": "user", "content": f"<tool_response name=\"{message['name']}\">\n"
                                                       f"{message['content']}\n</tool_response>"})
            else:
                out.append({"role": "tool", "tool_call_id": message["id"], "content": message["content"]})
            pending_images.extend(message.get("images") or [])
            continue
        flush()
        if role == "user":
            images = message.get("images")
            content = message["content"]
            if images:
                content = [{"type": "text", "text": content}] + [_image_url(i) for i in images]
            out.append({"role": "user", "content": content})
        else:
            entry = {"role": "assistant", "content": message["content"]}
            calls = message.get("tool_calls")
            if calls and text_mode:
                entry["content"] += "".join(
                    "\n<tool_call>" + json.dumps({"name": c["name"], "arguments": c["args"]}, ensure_ascii=False)
                    + "</tool_call>" for c in calls)
            elif calls:
                entry["tool_calls"] = [
                    {"id": c["id"], "type": "function",
                     "function": {"name": c["name"], "arguments": json.dumps(c["args"], ensure_ascii=False)}}
                    for c in calls]
            out.append(entry)
    flush()
    return out


def _image_url(data):
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + data}}


def _text_protocol(tools):
    listed = "\n".join(json.dumps(t, ensure_ascii=False) for t in tools)
    return ("\n\n# Tools\nTo use a tool write exactly this and then stop:\n"
            '<tool_call>{"name": "tool_name", "arguments": {…}}</tool_call>\n'
            "The answer arrives in <tool_response>. Available:\n" + listed)


def _openai(profile, system, messages, tools, max_tokens):
    text_mode = profile.get("tools") == "text"
    if text_mode and tools:
        system += _text_protocol(tools)
    url = _v1(profile["url"])
    official = urlsplit(url).hostname == "api.openai.com"
    body = {
        "messages": _openai_messages(system, messages, text_mode),
        "stream": True,
        "stream_options": {"include_usage": True},
        "max_completion_tokens" if official else "max_tokens": max_tokens,
    }
    if profile.get("model"):
        body["model"] = profile["model"]
    if tools and not text_mode:
        body["tools"] = [{"type": "function", "function": t} for t in tools]
    response = _post(url + "/chat/completions", profile, body)
    calls, usage, stop, speed = {}, {}, None, None
    with response:
        for event in _sse(response):
            speed = (event.get("timings") or {}).get("predicted_per_second") or speed  # llama-server
            if event.get("error"):
                raise ProviderError(f"The server returned: {json.dumps(event['error'])[:600]}")
            if event.get("usage"):
                usage = {"input": event["usage"].get("prompt_tokens", 0),
                         "output": event["usage"].get("completion_tokens", 0),
                         "cached": (event["usage"].get("prompt_tokens_details") or {}).get("cached_tokens") or 0}
            for choice in event.get("choices") or []:
                stop = choice.get("finish_reason") or stop
                delta = choice.get("delta") or {}
                if delta.get("reasoning_content") or delta.get("reasoning"):
                    yield "thinking", delta.get("reasoning_content") or delta.get("reasoning")
                if delta.get("content"):
                    yield "text", delta["content"]
                for call in delta.get("tool_calls") or []:
                    slot = calls.setdefault(call.get("index", 0), {"id": "", "name": "", "args": ""})
                    function = call.get("function") or {}
                    slot["id"] = call.get("id") or slot["id"]
                    slot["name"] = function.get("name") or slot["name"]
                    args = function.get("arguments") or ""
                    args = args if isinstance(args, str) else json.dumps(args)
                    slot["args"] += args
                    yield "call", {"index": call.get("index", 0), "name": slot["name"], "delta": args}
    yield "end", {
        "calls": [{"id": c["id"] or "t" + uuid.uuid4().hex[:12], "name": c["name"], "args": parse_args(c["args"])}
                  for _, c in sorted(calls.items())],
        "usage": {**usage, "tps": speed} if speed else usage,
        "truncated": stop == "length",
    }


def _anthropic_messages(messages):
    out = []

    def add(role, blocks):
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": blocks})

    def image(data):
        return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}

    for message in messages:
        if message["role"] == "user":
            add("user", [image(i) for i in message.get("images") or []]
                + [{"type": "text", "text": message["content"] or "(no text)"}])
        elif message["role"] == "tool":
            content = [{"type": "text", "text": message["content"] or "(empty)"}]
            content += [image(i) for i in message.get("images") or []]
            add("user", [{"type": "tool_result", "tool_use_id": message["id"], "content": content}])
        else:
            blocks = [{"type": "text", "text": message["content"]}] if message["content"].strip() else []
            blocks += [{"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"]}
                       for c in message.get("tool_calls") or []]
            if blocks:
                add("assistant", blocks)
    return out


def _remember(body):
    """Mark what the next request will repeat, which then costs a small part. Its previous mark is kept as well:
    the server only looks 20 blocks back from each one."""
    mark = {"cache_control": {"type": "ephemeral"}}
    body["system"] = [{"type": "text", "text": body["system"], **mark}]
    for message in body["messages"][-1:-4:-2]:
        message["content"][-1].update(mark)


def _anthropic(profile, system, messages, tools, max_tokens):
    body = {"model": profile["model"], "system": system, "messages": _anthropic_messages(messages),
            "max_tokens": max_tokens, "stream": True}
    if tools:
        _remember(body)  # a request with no tools is a single one: keeping it would only cost more
        body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                         for t in tools]
    url = profile["url"].rstrip("/").removesuffix("/v1") + "/v1/messages"
    response = _post(url, profile, body)
    calls, usage, stop = {}, {"input": 0, "output": 0}, None
    with response:
        for event in _sse(response):
            kind = event.get("type")
            if kind == "error":
                raise ProviderError(f"Claude returned: {json.dumps(event.get('error'))[:600]}")
            if kind == "message_start":
                used = event["message"].get("usage", {})
                usage["cached"] = used.get("cache_read_input_tokens") or 0
                usage["kept"] = used.get("cache_creation_input_tokens") or 0
                usage["input"] = (used.get("input_tokens") or 0) + usage["cached"] + usage["kept"]
            elif kind == "content_block_start" and event["content_block"]["type"] == "tool_use":
                block = event["content_block"]
                calls[event["index"]] = {"id": block["id"], "name": block["name"], "args": ""}
                yield "call", {"index": event["index"], "name": block["name"], "delta": ""}
            elif kind == "content_block_delta":
                delta = event["delta"]
                if delta["type"] == "text_delta":
                    yield "text", delta["text"]
                elif delta["type"] == "input_json_delta":
                    calls[event["index"]]["args"] += delta["partial_json"]
                    yield "call", {"index": event["index"], "name": calls[event["index"]]["name"],
                                   "delta": delta["partial_json"]}
            elif kind == "message_delta":
                stop = event["delta"].get("stop_reason") or stop
                usage["output"] = event.get("usage", {}).get("output_tokens", usage["output"])
    yield "end", {"calls": [{**c, "args": parse_args(c["args"])} for _, c in sorted(calls.items())],
                  "usage": usage, "truncated": stop == "max_tokens"}


def _ollama(profile, system, messages, tools, max_tokens):
    # Native API: the OpenAI-compatible one cannot set num_ctx and Ollama truncates to a few thousand
    text_mode = profile.get("tools") == "text"
    if text_mode and tools:
        system += _text_protocol(tools)
    converted = [{"role": "system", "content": system}]
    for message in messages:
        if message["role"] == "tool":
            if text_mode:
                entry = {"role": "user", "content": f"<tool_response>\n{message['content']}\n</tool_response>"}
            else:
                entry = {"role": "tool", "tool_name": message["name"], "content": message["content"]}
        else:
            entry = {"role": message["role"], "content": message["content"]}
            calls = message.get("tool_calls")
            if calls and text_mode:
                entry["content"] += "".join(
                    "\n<tool_call>" + json.dumps({"name": c["name"], "arguments": c["args"]}) + "</tool_call>"
                    for c in calls)
            elif calls:
                entry["tool_calls"] = [{"function": {"name": c["name"], "arguments": c["args"]}} for c in calls]
        if message.get("images"):
            entry["images"] = message["images"]
        converted.append(entry)
    body = {"model": profile["model"], "messages": converted, "stream": True,
            "options": {"num_ctx": profile["context"], "num_predict": max_tokens}}
    if tools and not text_mode:
        body["tools"] = [{"type": "function", "function": t} for t in tools]
    response = _post(profile["url"].rstrip("/").removesuffix("/v1") + "/api/chat", profile, body)
    calls, usage, stop = [], {}, None
    with response:
        for line in _lines(response):
            event = json.loads(line)
            if event.get("error"):
                raise ProviderError(f"Ollama returned: {event['error']}")
            message = event.get("message") or {}
            if message.get("thinking"):
                yield "thinking", message["thinking"]
            if message.get("content"):
                yield "text", message["content"]
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                calls.append({"id": "t" + uuid.uuid4().hex[:12], "name": function.get("name", ""),
                              "args": parse_args(function.get("arguments", {}))})
            if event.get("done"):
                stop = event.get("done_reason")
                usage = {"input": event.get("prompt_eval_count", 0), "output": event.get("eval_count", 0)}
                if event.get("eval_duration"):
                    usage["tps"] = usage["output"] / (event["eval_duration"] / 1e9)
    yield "end", {"calls": calls, "usage": usage, "truncated": stop == "length"}


BACKENDS = {"openai": _openai, "anthropic": _anthropic, "ollama": _ollama}


class _Writing:
    """Shows a tool call written as text (in the answer or the reasoning) as a call being written."""

    def __init__(self, kind, base):
        self.split, self.base = _Think("<tool_call>", "</tool_call>", "call", kind), base
        self.index, self.pending, self.name = 0, "", ""

    def feed(self, chunk, final=False):
        for part, piece in self.split.feed(chunk, final):
            if part != "call":
                yield part, piece
                continue
            if self.index != self.split.count:
                self.index, self.pending, self.name = self.split.count, "", ""
            self.pending += piece
            if not self.name:
                found = re.search(r'"name"\s*:\s*"(\w+)"', self.pending)
                if not found:
                    continue
                self.name = found.group(1)
            yield "call", {"index": self.base + self.index, "name": self.name, "delta": self.pending}
            self.pending = ""


def stream(profile, system, messages, tools=(), max_tokens=4096):
    think, visible, reasoning, end = _Think(), [], [], None
    writing = {"text": _Writing("text", 1000), "thinking": _Writing("thinking", 2000)}
    kept = {"text": visible, "thinking": reasoning}

    def show(kind, value):
        if kind in kept:
            kept[kind].append(value)
        if kind in writing and tools:
            yield from writing[kind].feed(value)
        else:
            yield kind, value

    for kind, value in BACKENDS[profile["type"]](profile, system, messages, list(tools), max_tokens):
        if kind == "text":
            for part, chunk in think.feed(value):
                yield from show(part, chunk)
        elif kind == "end":
            end = value
        else:
            yield from show(kind, value)
    for part, chunk in think.feed("", final=True):
        yield from show(part, chunk)
    cut_call = any(w.split.inside for w in writing.values())
    for part in writing.values():
        yield from part.feed("", final=True)
    content, calls = "".join(visible), end["calls"]
    if not calls and tools:
        names = {t["name"] for t in tools}
        calls, content = text_tool_calls(content, names)
        # Some models write the call while reasoning and then say nothing. Only a complete one
        # that ends the reasoning counts: one in the middle of it is the model thinking aloud
        thought = "".join(reasoning).rstrip()
        if not calls and not content.strip() and thought.endswith("</tool_call>"):
            calls = text_tool_calls(thought, names)[0][-1:]
    yield "done", {"content": content, "tool_calls": calls, "usage": end["usage"], "truncated": end["truncated"],
                   "cut_call": cut_call and not calls}


def context_size(profile):
    """Tokens the server accepts for this model, or None when it does not say."""
    base = profile["url"].rstrip("/")
    root, name, kind = base.removesuffix("/v1"), profile.get("model") or "", profile["type"]
    if urlsplit(base).hostname == "api.openai.com":
        return None

    def get(url, body=None):
        response = requests.request("POST" if body else "GET", near(url), json=body,
                                    headers=_headers(profile), timeout=3)
        response.raise_for_status()
        return response.json()

    def ollama():
        info = get(root + "/api/show", {"model": name})["model_info"]
        most = next(v for k, v in info.items() if k.endswith(".context_length"))
        # Argos chooses it here: the model's maximum can take all the memory, so no more than
        # 32768 unless the user asked for more
        return max(min(most, 32768), min(profile["context"], most))

    def llama_server():
        queries = [f"?model={quote(name)}&autoload=false"] if name else []
        # Some servers do not know their own model names here and only answer the plain question
        for query in [*queries, "?autoload=false"]:
            try:
                return get(root + "/props" + query)["default_generation_settings"]["n_ctx"]
            except (requests.RequestException, ValueError, KeyError, TypeError):
                if query == "?autoload=false":
                    raise

    def lm_studio():
        loaded = [m for m in get(root + "/api/v0/models")["data"] if m.get("loaded_context_length")]
        found = [m for m in loaded if m["id"] == name] if name else loaded
        return found[0]["loaded_context_length"] if len(found) == 1 else None

    def listed():
        models = get((root + "/v1" if kind == "anthropic" else _v1(base)) + "/models")["data"]
        found = [m for m in models if m["id"] == name] or (models if len(models) == 1 else [])
        fields = ("max_input_tokens", "max_model_len", "context_length", "context_window")
        return next((found[0][f] for f in fields if found and found[0].get(f)), None)

    ways = {"ollama": (ollama,), "anthropic": (listed,)}.get(kind, (llama_server, lm_studio, listed))
    for way in ways:
        try:
            size = way()
            if size and int(size) > 0:
                return int(size)
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, StopIteration):
            continue
    return None


def inspect(profile):
    """Available models and, when the server says so, the real context size."""
    base = profile["url"].rstrip("/")
    root = base.removesuffix("/v1")

    def get(url):
        response = requests.get(near(url), headers=_headers(profile), timeout=10)
        response.raise_for_status()
        return response.json()

    try:
        vision = False
        if profile["type"] == "ollama":
            models = [m["name"] for m in get(root + "/api/tags")["models"]]
        elif profile["type"] == "anthropic":
            models = [m["id"] for m in get(root + "/v1/models?limit=100")["data"]]
        else:
            models = [m["id"] for m in get(_v1(base) + "/models")["data"]]
            try:
                vision = bool(get(root + "/props").get("modalities", {}).get("vision"))
            except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
                pass  # only llama-server has /props
        context = context_size({**profile, "context": profile.get("context") or 16384})
        context = None if profile["type"] == "ollama" else context
    except (requests.RequestException, ValueError, KeyError, TypeError) as error:
        raise ProviderError(f"No response: {error}") from None
    return {"models": models, "context": context, "vision": vision}
