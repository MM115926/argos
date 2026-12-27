"use strict";
const $ = (selector) => document.querySelector(selector);
// The code arrives in the address scanned from the PC; kept for later visits
const code = location.hash.slice(1) || localStorage.getItem("argos-code") || "";
if (code) localStorage.setItem("argos-code", code);

let run = 0, after = 0, answer = null, answerText = "", live = {}, cards = {};
// Time worked in the chat: finished answers, plus the one being made
let worked = 0, startedAt = 0;

async function api(path, body) {
  const response = await fetch(path, {
    method: body ? "POST" : "GET",
    headers: { "X-Argos-Code": code },
    body: body && JSON.stringify(body),
  });
  if (response.status === 403) throw new Error("Wrong code: scan the QR in Argos again");
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter(Boolean));
  return node;
}

const log = $("#log");
const atEnd = () => log.scrollHeight - log.scrollTop - log.clientHeight < 60;
const toEnd = () => (log.scrollTop = log.scrollHeight);
const note = (text, kind = "") => log.append(el("p", { class: "note " + kind, text }));
const clock = (seconds) => new Date(seconds * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

function duration(seconds) {
  const s = Math.round(seconds), h = Math.floor(s / 3600);
  const rest = `${String(Math.floor(s / 60) % 60).padStart(h ? 2 : 1, "0")}:${String(s % 60).padStart(2, "0")}`;
  return h ? `${h}:${rest}` : rest;
}

function showWorked() {
  const total = worked + (startedAt ? Math.max(Date.now() / 1000 - startedAt, 0) : 0);
  $("#worked").textContent = total ? `⏱ ${duration(total)}` : "";
}

/** Dollars, with cents or with what is needed to see them. */
const dollars = (amount) => (amount >= 0.1 || !amount ? `$${amount.toFixed(2)}` : `$${amount.toFixed(4)}`);

function stats({ input, cached, output, tps, exact, took, time, cost }) {
  const about = exact ? "" : "≈ ";
  note([input && `${input.toLocaleString("en")} read` + (cached ? ` (${Math.round(cached / input * 100)}% cached)` : ""), `${about}${output.toLocaleString("en")} written`,
    tps && `${about}${tps.toFixed(1)} tok/s`, took && `took ${duration(took)}`, cost && dollars(cost), time && clock(time)]
    .filter(Boolean).join("  ·  "));
}

function user(text, time) {
  log.append(el("div", { class: "user", text }, time && el("small", { text: clock(time) })));
}

function card(name, args) {
  const target = args.path || args.command || args.query || args.url || args.pattern || args.prompt || "";
  const out = el("pre"), shots = el("div");
  const node = el("details", {}, el("summary", { text: `${name} ${String(target).slice(0, 80)}` }),
    args.content || args.new ? el("pre", { text: args.content || args.new }) : null, out, shots);
  log.append(node);
  return { node, out, shots };
}

function assistant(text) {
  const node = el("div", { class: "assistant" });
  markdown(node, text);
  log.append(node);
  return node;
}

function result(entry, ok, text) {
  entry.node.className = ok ? "ok" : "bad";
  entry.node.querySelector("button")?.remove();
  entry.out.textContent = text;
}

function show(event) {
  if (event.type === "user") {
    user(event.text, event.time);
  } else if (event.type === "text") {
    if (!answer) {
      answer = assistant("");
      answerText = "";
    }
    answerText += event.text;
    markdown(answer, answerText);
  } else if (event.type === "message_end") {
    if (answer) event.content ? markdown(answer, event.content) : answer.remove();
    answer = null;
  } else if (event.type === "call") {
    const { index, name } = event.text;
    if (!live[index]) log.append((live[index] = el("p", { class: "note", text: `Writing ${name}…` })));
  } else if (event.type === "tool") {
    for (const node of Object.values(live)) node.remove();
    live = {};
    cards[event.id] = card(event.name, event.args);
    if (event.name === "run_command" || event.args.action === "wait")
      cards[event.id].node.querySelector("summary").append(el("button", { type: "button", text: "To background",
        onclick: (e) => {
          e.preventDefault();
          api("/api/background", {}).catch(fail);
        } }));
  } else if (event.type === "tool_result") {
    const entry = cards[event.id];
    if (!entry) return;
    result(entry, event.ok, event.text);
    for (const data of event.images || [])
      entry.shots.append(el("img", { src: "data:image/jpeg;base64," + data, alt: "Image from the agent" }));
    if ((event.images || []).length) entry.node.open = true;
  } else if (event.type === "permission") {
    const answerWith = (decision) => () => api("/api/permission", { id: event.id, decision }).catch(fail);
    if (event.tool === "ask_user") {
      log.append(el("div", { class: "permission", "data-id": event.id }, el("strong", { text: event.preview }),
        el("div", {}, ...(event.options || []).map((option) =>
          el("button", { type: "button", text: option, onclick: answerWith(option) })))));
      return;
    }
    log.append(el("div", { class: "permission", "data-id": event.id },
      el("strong", { text: `Allow ${event.tool}?` }), el("pre", { text: event.preview }),
      el("div", {}, el("button", { type: "button", text: "Deny", onclick: answerWith("deny") }),
        el("button", { type: "button", text: "Allow", onclick: answerWith("allow") }))));
  } else if (event.type === "permission_done") {
    for (const node of document.querySelectorAll(".permission"))
      if (node.dataset.id === event.id) node.remove();
  } else if (event.type === "steered") user(event.text, Date.now() / 1000);
  else if (event.type === "speed") $("#speed").textContent = `${event.exact ? "" : "≈ "}${event.tps.toFixed(1)} tok/s`;
  else if (event.type === "usage")
    $("#meter").textContent = `${(event.used / 1000).toFixed(1)}k / ${(event.context / 1000).toFixed(0)}k`;
  else if (event.type === "stats") {
    stats(event);
    worked += event.took || 0;
    startedAt = 0;
    showWorked();
  } else if (event.type === "notice") note(event.text);
  else if (event.type === "error") note(event.text, "error");
}

function fail(error) {
  note(error.message, "error");
  toEnd();
}

async function load() {
  const chat = await api("/api/chat");
  log.textContent = "";
  answer = null;
  live = {};
  cards = {};
  worked = 0;
  for (const message of chat.messages) {
    if (message.role === "user") user(message.text, message.time);
    else {
      if (message.text) assistant(message.text);
      for (const tool of message.tools) {
        const entry = card(tool.name, tool.args);
        if (tool.result !== undefined) result(entry, tool.ok, tool.result);
      }
      if (message.stats) {
        stats(message.stats);
        worked += message.stats.took || 0;
      }
    }
  }
  showWorked();
  $("#title").textContent = chat.title || "Argos";
  toEnd();
}

async function follow() {
  for (;;) {
    try {
      if (!run) {
        await load();
        run = -1; // any run number differs: its events come from the start
      }
      const data = await api(`/api/events?run=${Math.max(run, 0)}&after=${after}`);
      if (data.run !== run) {
        if (run !== -1) await load();
        // A finished run is already part of the chat that was just read
        else if (data.done) Object.assign(data, { events: [] });
        run = data.run;
      }
      const follows = atEnd();
      // The PC says how long the run has lasted: the phone's clock may differ from the PC's
      if (!data.done && data.elapsed) startedAt = Date.now() / 1000 - data.elapsed;
      data.events.forEach(show);
      after = data.after;
      showQueue(data.queue);
      if (data.done) startedAt = 0;
      showWorked();
      if (follows && data.events.length) toEnd();
      $("#state").textContent = data.done ? "Ready" : "Working…";
      $("#stop").hidden = data.done;
      if (data.done && !data.events.length) await new Promise((ok) => setTimeout(ok, 1000));
    } catch (error) {
      $("#state").textContent = error.message;
      await new Promise((ok) => setTimeout(ok, 3000));
    }
  }
}

let shownQueue = "";
function showQueue(queue) {
  const key = JSON.stringify(queue);
  if (key === shownQueue) return; // redrawing would take the button from under a finger
  shownQueue = key;
  const act = (id, action) => () => api("/api/queue", { id, action }).catch(fail);
  $("#queue").replaceChildren(...queue.map((message) => el("li", {}, el("small", { text: "Queued" }),
    el("span", { text: message.text }),
    el("button", { type: "button", text: "Send now", onclick: act(message.id, "now") }),
    el("button", { type: "button", text: "✕", "aria-label": "Remove", onclick: act(message.id, "remove") }))));
}
setInterval(() => startedAt && showWorked(), 1000);

async function screenshot() {
  $("#screen").hidden = false;
  try {
    const { image, monitors } = await api(`/api/screen?monitor=${$("#monitor").value}`);
    $("#shot").src = "data:image/jpeg;base64," + image;
    const list = $("#monitor");
    while (list.options.length <= monitors) list.add(new Option(`Monitor ${list.options.length}`, list.options.length));
  } catch (error) {
    $("#screen").hidden = true;
    fail(error);
  }
}

$("#show-screen").onclick = screenshot;
$("#again").onclick = screenshot;
$("#monitor").onchange = screenshot;
$("#close-screen").onclick = () => ($("#screen").hidden = true);
$("#shot").onclick = () => $("#shot").classList.toggle("zoom");
$("#stop").onclick = () => api("/api/stop", {}).catch(fail);
$("#composer").onsubmit = async (event) => {
  event.preventDefault();
  const input = $("#input"), text = input.value.trim();
  if (!text) return;
  try {
    await api("/api/send", { text });
    input.value = "";
  } catch (error) { fail(error); }
};
follow();
