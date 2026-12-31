"use strict";
const $ = (s) => document.querySelector(s);
if (location.hash.length > 1) {
  sessionStorage.token = location.hash.slice(1);
  history.replaceState(null, "", "/");
}
const token = sessionStorage.token || "";
let state = null;
let images = [];
let files = [];
const queued = [];
let streaming = false;
let n8nFound = "";  // after Save, the result of the check stays shown
let editing = null;
let probed = "";

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "text") node.textContent = value;
    else node.setAttribute(key, value);
  }
  node.append(...children);
  return node;
}

function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  const use = document.createElementNS(ns, "use");
  svg.setAttribute("class", "icon");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

function toast(text, bad = false) {
  const box = $("#toast");
  box.textContent = text;
  box.classList.toggle("bad", bad);
  box.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (box.hidden = true), 6000);
}

function ask(title, text, action) {
  const dialog = $("#confirm");
  $("#confirm-title").textContent = title;
  $("#confirm-text").textContent = text;
  $("#confirm-yes").textContent = action;
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise((resolve) => {
    $("#confirm-yes").onclick = () => dialog.close("yes");
    $("#confirm-no").onclick = () => dialog.close("no");
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "yes"), { once: true });
  });
}

async function api(path, body) {
  const response = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "X-Argos-Token": token },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || "HTTP " + response.status);
  return data;
}

// Wraps a handler so every failure is shown on screen
const safe = (fn) => async (...args) => {
  try { await fn(...args); } catch (error) { toast(error.message, true); $("#log-alert").hidden = false; }
};

// -- conversation ------------------------------------------------------------
const log = $("#log");
const scroller = $("#scroll");
// The chat follows new text until the user scrolls up, however little, and again once back at the end
let following = true;
scroller.addEventListener("scroll", () => {
  following = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 40;
}, { passive: true });
const nearBottom = () => following;
const toBottom = () => (scroller.scrollTop = scroller.scrollHeight);

function showEmpty() {
  $("#empty").classList.toggle("off", log.childElementCount > 0);
}

function add(node) {
  const follow = nearBottom();
  log.append(node);
  showEmpty();
  if (follow) toBottom();
  return node;
}

const TOOLS = {
  memory: ["Memory", "book"], read_file: ["Read file", "file"], write_file: ["Write file", "pen"], edit_file: ["Edit file", "pen"],
  list_dir: ["List folder", "folder"], glob: ["Find files", "search"], grep: ["Search code", "search"],
  run_command: ["Run command", "term"], look: ["Look", "eye"], screen: ["Screenshot", "image"], process: ["Background command", "term"],
  web_search: ["Search the web", "search"], web_fetch: ["Read web page", "file"], browser: ["Browser", "search"], computer: ["Mouse and keyboard", "bolt"],
  task: ["Helper agent", "book"], skill: ["Load skill", "book"], todo: ["Checklist", "check"], propose_plan: ["Proposed plan", "check"], ask_user: ["Question", "book"], clipboard: ["Clipboard", "copy"], n8n: ["n8n workflow", "bolt"], hooks: ["Hooks", "bolt"], code_map: ["Project map", "search"],
};
const MD = {
  instructions: { title: "Custom instructions", about: "Markdown added to every chat, in any folder", limit: 20000,
    placeholder: "# How I want you to work" },
  global: { title: "Memory", about: "What Argos keeps for every chat; it writes here by itself", limit: 6000, placeholder: "- " },
  chat: { title: "Memory of this chat", about: "Only the open conversation", limit: 6000, placeholder: "- " },
};
const TODO_MARKS = { pending: "☐ ", active: "▶ ", done: "☑ " };
const toolCards = {};
const openTools = () => state?.app.open_tools !== false;

// A card the user opens by hand stays open
log.addEventListener("click", (event) => {
  const card = event.target.closest("summary")?.parentElement;
  if (card?.classList.contains("tool")) card.toggleAttribute("data-kept", !card.open);
});

function newCard() {
  const symbol = el("span"), verb = el("span", { class: "verb" }), target = el("span", { class: "target" });
  const source = el("pre", { class: "source" }), out = el("pre"), shots = el("div", { class: "shots" });
  const card = el("details", { class: "tool" },
    el("summary", {}, symbol, verb, target, el("span", { class: "state" })), source, shots, out);
  return { card, symbol, verb, target, source, out, shots };
}

function fillCard(entry, name, args) {
  const [verb, symbol] = TOOLS[name] || [name, "bolt"];
  entry.symbol.replaceChildren(icon(symbol));
  entry.verb.textContent = verb;
  const items = name === "todo" && Array.isArray(args.items) ? args.items.filter((i) => i && i.text) : null;
  entry.target.textContent = items ? `${items.filter((i) => i.status === "done").length}/${items.length} done`
    : args.path || args.pattern || args.name || args.question || args.query || args.url
    || args.command || args.prompt || args.action || (args.monitor ? `monitor ${args.monitor}` : "");
  const blocks = items ? items.map((i) => [i.status === "done" ? "add" : "", TODO_MARKS[i.status] || TODO_MARKS.pending, i.text])
    : name === "write_file" ? [["", "", args.content]]
    : name === "edit_file" ? [["del", "- ", args.old], ["add", "+ ", args.new]]
    : name === "run_command" ? [["", "", args.command]]
    : Object.entries(args).map(([key, value]) => ["", `${key}: `, typeof value === "object" ? JSON.stringify(value) : value]);
  const atEnd = entry.source.scrollHeight - entry.source.scrollTop - entry.source.clientHeight < 40;
  entry.source.replaceChildren(...blocks.filter((b) => b[2]).flatMap(([kind, mark, text]) =>
    String(text).replace(/\n$/, "").split("\n").map((line) => el("span", { class: kind, text: mark + line }))));
  if (atEnd) entry.source.scrollTop = entry.source.scrollHeight;
  // What changes files or runs is shown without having to ask; once, so it can be folded again
  if (!entry.opened && openTools() && ["write_file", "edit_file", "run_command", "memory", "todo"].includes(name))
    entry.card.open = entry.opened = true;
}

// The value of a string argument while its JSON is still arriving
function partialValue(json, key) {
  const start = json.match(new RegExp(`"${key}"\\s*:\\s*"`));
  if (!start) return "";
  const raw = json.slice(start.index + start[0].length).match(/^(?:[^"\\]+|\\.)*/s)[0]
    .replace(/\\u[0-9a-fA-F]{0,3}$/, "");
  try { return JSON.parse(`"${raw}"`); } catch { return raw; }
}

function toolCard(id, name, args, entry) {
  if (!entry) {
    entry = newCard();
    add(entry.card);
  }
  entry.name = name;
  fillCard(entry, name, args);
  toolCards[id] = entry;
}

function offerBackground(entry) {
  entry.card.querySelector("summary").append(el("button", { type: "button", class: "ghost background",
    title: "Stop waiting and let the model go on (Ctrl+B)", text: "To background", onclick: (e) => {
      e.preventDefault(); // inside a summary: it would fold the card
      api("/api/background", {}).catch((error) => toast(error.message, true));
    } }));
}
document.addEventListener("keydown", (e) => {
  if (!e.ctrlKey || e.key.toLowerCase() !== "b" || !document.querySelector("button.background")) return;
  e.preventDefault();
  api("/api/background", {}).catch((error) => toast(error.message, true));
});

function toolResult(id, ok, text, images = []) {
  const entry = toolCards[id];
  if (!entry) return;
  entry.card.querySelector("button.background")?.remove();
  entry.card.classList.add(ok ? "ok" : "bad");
  if (entry.name === "n8n" && streaming) loadFlow();
  entry.out.textContent = text;
  entry.shots.replaceChildren(...images.map((data) => {
    const src = "data:image/jpeg;base64," + data;
    return el("img", { src, alt: "Image from the agent", title: "Click to enlarge", onclick: () => {
      $("#shot img").src = src;
      $("#shot").showModal();
    } });
  }));
  if (images.length && openTools()) entry.card.open = true;
}
$("#shot").onclick = () => $("#shot").close();

function permission(event) {
  const view = el("pre");
  const isDiff = event.tool.endsWith("_file") && event.preview.startsWith("---");
  event.preview.split("\n").forEach((line, i) => {
    let kind = "";
    if (isDiff && i < 2) kind = "hunk";
    else if (isDiff && line.startsWith("@@")) kind = "hunk";
    else if (isDiff && line.startsWith("+")) kind = "add";
    else if (isDiff && line.startsWith("-")) kind = "del";
    view.append(el("span", { class: kind, text: line }));
  });
  const answer = (decision) => safe(async () => {
    await api("/api/permission", { id: event.id, decision });
    box.remove();
  });
  const what = { run_command: "running this command", write_file: "writing this file", edit_file: "editing this file", look: "turning on the camera", screen: "taking a screenshot",
    process: "controlling this background command", web_search: "searching the web for this", web_fetch: "reading this web page", browser: "doing this in its browser", schedule: "a task that it will do by itself", code_map: "reading which files these folders have", n8n: "changing your n8n workflows", hooks: "changing your hooks, which run by themselves",
    computer: "using the mouse and keyboard" }[event.tool]
    || (event.tool.startsWith("mcp__") ? "using this MCP tool" : "reading outside the working folder");
  if (event.tool === "ask_user") {
    const reply = (text) => safe(async () => {
      if (!text.trim()) return;
      await api("/api/permission", { id: event.id, decision: text.trim() });
      box.remove();
    });
    const other = el("input", { type: "text", placeholder: "Or write your own answer", "aria-label": "Your answer" });
    other.addEventListener("keydown", (e) => e.key === "Enter" && reply(other.value)());
    const box = el("div", { class: "permission", "data-id": event.id },
      el("header", {}, icon("book"), event.preview),
      el("footer", { class: "choices" }, ...(event.options || []).map((option) =>
        el("button", { text: option, onclick: reply(option) }))),
      el("footer", {}, other, el("button", { class: "primary", text: "Answer", onclick: () => reply(other.value)() }),
        el("button", { class: "ghost danger", text: "Skip", onclick: reply("deny") })));
    add(box);
    box.scrollIntoView({ block: "nearest" });
    return;
  }
  if (event.tool === "propose_plan") {
    const plan = el("div", { class: "plan-text" });
    markdown(plan, event.preview);
    const box = el("div", { class: "permission" },
      el("header", {}, icon("check"), "Approve this plan?"), plan,
      el("footer", {},
        el("button", { class: "primary", text: "Approve and start", onclick: safe(async () => {
          await api("/api/permission", { id: event.id, decision: "allow" });
          box.remove();
        }) }),
        el("button", { class: "ghost", text: "Keep planning", onclick: safe(async () => {
          await api("/api/permission", { id: event.id, decision: "deny" });
          box.remove();
        }) })));
    add(box);
    box.scrollIntoView({ block: "nearest" });
    return;
  }
  const box = el("div", { class: "permission" },
    el("header", {}, icon("shield"), `Allow ${what}?`), view,
    el("footer", {},
      el("button", { class: "primary", text: "Allow", onclick: answer("allow") }),
      el("button", { text: "Always in this chat", onclick: answer("always") }),
      event.rule ? el("button", { text: "Always allow " + event.rule, title: "Saved for every chat; remove it in Settings → Agent",
        onclick: answer("rule") }) : "",
      el("button", { class: "ghost danger", text: "Deny", onclick: answer("deny") })));
  add(box);
  box.scrollIntoView({ block: "nearest" });
}

const clock = (seconds) => new Date(seconds * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

function duration(seconds) {
  const s = Math.round(seconds), h = Math.floor(s / 3600);
  const rest = `${String(Math.floor(s / 60) % 60).padStart(h ? 2 : 1, "0")}:${String(s % 60).padStart(2, "0")}`;
  return h ? `${h}:${rest}` : rest;
}

// The time Argos has worked in this chat; it keeps counting while a reply is being made
let worked = 0, startedAt = 0, started = null;
function showWorked() {
  const total = worked + (startedAt ? (Date.now() - startedAt) / 1000 : 0);
  $("#worked").hidden = !total;
  $("#worked").textContent = `⏱ ${duration(total)}`;
  $("#worked").title = "Time Argos has worked in this chat" + (started ? ` · started ${clock(started)}` : "");
}
setInterval(() => startedAt && showWorked(), 1000);

/** Dollars, with cents or with what is needed to see them. */
const dollars = (amount) => (amount >= 0.1 || !amount ? `$${amount.toFixed(2)}` : `$${amount.toFixed(4)}`);

function statsLine({ input, cached, output, tps, exact, took, time, cost }) {
  const about = exact ? "" : "≈ ";
  const parts = [input && `${input.toLocaleString("en")} tokens read` + (cached ? ` (${Math.round(cached / input * 100)}% from the cache)` : ""), `${about}${output.toLocaleString("en")} written`,
    tps && `${about}${tps.toFixed(1)} tok/s`, took && `took ${duration(took)}`, cost && dollars(cost), time && clock(time)];
  return el("div", { class: "notice stats", text: parts.filter(Boolean).join("  ·  ") });
}

function userMessage(text, time) {
  const bubble = el("div", { class: "msg user", text });
  if (time) bubble.append(el("small", { class: "when", text: clock(time) }),
    el("button", { type: "button", class: "icon-button rewind", title: "Rewind here: back to before this message",
      onclick: safe(() => rewind(time)) }, icon("undo")));
  return bubble;
}

/** The chat goes back to before the message sent at that time, and what Argos changed in files since is undone. */
async function rewind(time) {
  if (streaming) return toast("Wait for the reply to finish or stop it", true);
  const fresh = await api("/api/state");
  const index = fresh.chat.messages.findIndex((m) => m.role === "user" && !m.auto && m.time === time);
  if (index < 0) return toast("That message is no longer in this chat", true);
  if (!(await ask("Rewind here", "The chat goes back to before this message, and the files Argos changed since are restored. Commands run outside the working folder are not undone.", "Rewind"))) return;
  const done = await api("/api/chat/rewind", { index });
  await refresh(true);
  $("#input").value = done.text;
  $("#input").focus();
  toast(done.restored ? `Rewound; ${done.restored} file(s) restored` : "Rewound");
}

function renderChat(messages) {
  log.textContent = "";
  Core.busy(false);
  for (const message of messages) {
    if (message.role === "user") {
      if (!message.auto) add(userMessage(message.content, message.time));
    }
    else if (message.role === "assistant") {
      if (message.content) markdown(add(el("div", { class: "msg assistant" })), message.content);
      for (const call of message.tool_calls || []) toolCard(call.id, call.name, call.args);
    } else toolResult(message.id, message.ok ?? !failed(message.content), message.content);
    if (message.stats) add(statsLine(message.stats));
  }
  showEmpty();
  toBottom();
}

// shownRun: the last run whose messages are on screen; only drawing them may move it
let used = 0, shownRun = 0;
// Chats saved before each result recorded whether it worked
const failed = (text) => text.startsWith("Error:") || /\n\[(exit code (?!0\])|still running|cancelled by)/.test(text);

/** The context can change under an open chat: the meter follows the active model. */
function contextChanged() {
  const profile = state.config.profiles.find((p) => p.name === state.config.active);
  if (profile && !$("#meter").hidden) usage(used, profile.context);
}

function usage(tokens, context) {
  used = tokens;
  $("#meter").hidden = false;
  $("#usage").textContent = `${(used / 1000).toFixed(1)}k / ${(context / 1000).toFixed(0)}k tokens`;
  $("#meter-fill").style.width = Math.min(100, (used / context) * 100) + "%";
}

// -- bars ------------------------------------------------------------------
const activeProfile = () => state.config.profiles.find((p) => p.name === state.config.active) || state.config.profiles[0];

let served = { profile: "", models: [] };

// The models the active provider offers, to switch without opening its settings
function renderServed() {
  const profile = activeProfile();
  const models = served.profile === profile.name ? served.models : [];
  const select = $("#served");
  select.hidden = !models.length;
  if (!models.length) return;
  const options = models.map((m) => el("option", { value: m, text: m }));
  if (!profile.model) options.unshift(el("option", { value: "", text: "Model: the server decides" }));
  else if (!models.includes(profile.model)) options.unshift(el("option", { value: profile.model, text: `${profile.model} (not on the server)` }));
  select.replaceChildren(...options);
  select.value = profile.model || "";
}
$("#served").onchange = safe(async (e) => {
  const profile = activeProfile();
  await api("/api/profile", { profile: { ...profile, model: e.target.value }, old_name: profile.name });
  await refresh();
});
// A server such as LM Studio gains and loses models while Argos is open
window.addEventListener("focus", () => { if (state) probe(true); });

async function probe(force = false) {
  const profile = activeProfile();
  renderServed();
  const key = [profile.name, profile.url, profile.has_key].join("|");
  if (key === probed && !force) return;
  probed = key;
  const dot = $("#status-dot");
  dot.className = "dot";
  dot.title = "Checking…";
  try {
    const { models } = await api("/api/profile/inspect", { profile: { ...profile }, old_name: profile.name });
    if (key !== probed) return;
    served = { profile: profile.name, models };
    renderServed();
    dot.className = "dot ok";
    dot.title = "The server is responding";
  } catch (error) {
    if (key !== probed) return;
    served = { profile: profile.name, models: [] };
    renderServed();
    dot.className = "dot bad";
    dot.title = error.message;
  }
}

function chatGroup(id) {
  const day = (d) => `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, "0")}${String(d.getDate()).padStart(2, "0")}`;
  const now = new Date();
  if (id.startsWith(day(now))) return "Today";
  now.setDate(now.getDate() - 1);
  return id.startsWith(day(now)) ? "Yesterday" : "Earlier";
}

function renderChats() {
  const items = [];
  let group = "";
  for (const chat of state.chats) {
    const next = chatGroup(chat.id);
    if (next !== group) items.push(el("li", { class: "group", text: (group = next) }));
    items.push(el("li", { class: "chat" + (chat.id === state.chat.id ? " current" : "") },
      el("a", { text: chat.title || "(untitled)", title: chat.title, tabindex: "0",
        onclick: safe(async () => { await api("/api/chat/open", { id: chat.id }); await refresh(true); }),
        onkeydown: (e) => e.key === "Enter" && e.target.click() }),
      el("button", { class: "icon-button", title: "Rename chat",
        onclick: (e) => renameChat(chat.id, chat.title, e.currentTarget.parentNode.firstChild) }, icon("pen")),
      el("button", { class: "icon-button", title: "Delete chat", onclick: safe(async () => {
        if (!(await ask("Delete chat", `“${chat.title}” will be deleted for good.`, "Delete"))) return;
        await api("/api/chat/delete", { id: chat.id });
        await refresh(true);
      }) }, icon("x"))));
  }
  $("#chats").replaceChildren(...(items.length ? items : [el("li", { class: "empty-list", text: "No conversations yet." })]));
  const current = state.chats.find((c) => c.id === state.chat.id);
  const first = state.chat.messages.find((m) => m.role === "user");
  $("#chat-title").textContent = current?.title || state.chat.title || first?.content.slice(0, 60) || "New chat";
}

/** The name becomes a field: Enter or clicking away keeps it, Escape does not. */
function renameChat(id, current, node) {
  const field = el("input", { class: "rename", maxlength: "60", "aria-label": "Chat name" });
  field.value = current;
  node.replaceWith(field);
  field.focus();
  field.select();
  const done = safe(async (keep) => {
    if (!field.isConnected) return;
    const title = field.value.trim();
    field.replaceWith(node);
    if (!keep || !title || title === current) return;
    await api("/api/chat/rename", { id, title });
    await refresh();
  });
  field.onkeydown = (e) => {
    if (e.key === "Enter") done(true);
    else if (e.key === "Escape") done(false);
  };
  field.onblur = () => done(true);
}

function renderSkills() {
  const { skills } = state;
  const filter = $("#skill-filter").value.trim().toLowerCase();
  $("#skill-count").textContent = skills.length ? `${skills.filter((s) => s.enabled).length}/${skills.length}` : "";
  const shown = skills.filter((s) => !filter || (s.name + " " + s.description).toLowerCase().includes(filter));
  const rows = shown.map((skill) => {
    const box = el("input", { type: "checkbox", onchange: safe(async (e) => {
      await api("/api/skills/toggle", { names: [skill.name], enabled: e.target.checked });
      await refresh();
    }) });
    box.checked = skill.enabled;
    const name = el("strong", { text: skill.name });
    if (skill.partial) name.append(el("span", { class: "tag", text: "partial", title: "Uses another agent's tools; may not work fully" }));
    return el("li", {}, el("label", { class: "toggle", title: skill.description },
      el("span", {}, name, el("small", { text: skill.description })), box, el("i")));
  });
  const nothing = skills.length ? "No match." : "Sync them from Claude or Codex.";
  $("#skills").replaceChildren(...(rows.length ? rows : [el("li", { class: "empty-list", text: nothing })]));
}

function renderSide() {
  const { config } = state;
  // Models downloaded from Hugging Face go together under their own heading
  const option = (p) => el("option", { value: p.name, text: p.name });
  const downloaded = config.profiles.filter((p) => p.local);
  $("#profile").replaceChildren(...config.profiles.filter((p) => !p.local).map(option),
    ...(downloaded.length ? [el("optgroup", { label: "Hugging Face" }, ...downloaded.map(option))] : []));
  $("#profile").value = config.active;
  if (document.activeElement !== $("#workspace")) $("#workspace").value = config.workspace;
  $("#workspace").title = config.workspace;
  $("#free").checked = config.free_mode;
  $("#sandbox").checked = config.sandbox;
  const address = $("#n8n-url"), kept = config.n8n?.url || "";
  if (address.dataset.kept !== kept) address.value = address.dataset.kept = kept;  // what is being typed stays
  hfKey.show(config.has_hf_token);
  showN8n();

  const profile = activeProfile();
  const folder = config.workspace.split(/[\\/]/).filter(Boolean).pop();
  $("#model-name").textContent = [profile.model || profile.name, folder].filter(Boolean).join("  ·  ");
  const badge = $("#mode-badge");
  badge.className = config.free_mode ? "badge free" : "badge";
  badge.replaceChildren(icon(config.free_mode ? "bolt" : "shield"), config.free_mode ? "Free mode" : "Asks first");

  activity(state);
  renderChats();
  renderSkills();
  renderTasks();
  renderApp();

  const vision = config.vision;
  $("#detector").replaceChildren(...state.detectors.map((d) => el("option", { value: d, text: d })));
  $("#detector").value = vision.detector;
  $("#confidence").value = vision.confidence;
  $("#confidence-value").textContent = vision.confidence;
  for (const box of document.querySelectorAll("[data-vision]")) box.checked = vision[box.dataset.vision];
  $("#toggle-vision").hidden = !state.vision;
  if (state.vision) visionStatus(state.vision);
  probe();
}

let shownChat = "";
async function refresh(chat = false) {
  state = await api("/api/state");
  chat ||= state.chat.id !== shownChat && !streaming;  // a scheduled task has a chat of its own, and then gives this one back
  if (chat) {
    shownChat = state.chat.id;
    shownRun = state.run.id;
    renderChat(state.chat.messages);
    loadFlow();
    $("#meter").hidden = true;
    $("#speed").textContent = "– tok/s";
  }
  renderSide();
  contextChanged();
  worked = state.chat.messages.reduce((total, m) => total + (m.stats?.took || 0), 0);
  started = state.chat.messages.find((m) => m.time)?.time;
  showWorked();
  for (const [kind, text] of [["instructions", state.instructions], ["global", state.memory.global], ["chat", state.memory.chat]]) {
    const lines = text.trim() ? text.trim().split("\n").length : 0;
    $(`[data-md-size=${kind}]`).textContent = `${MD[kind].about} · ${lines ? `${lines} line${lines > 1 ? "s" : ""}` : "empty"}`;
  }
  renderVoice(state.voice);
  await renderPhone(state.phone);
}

function busy(value) {
  streaming = value;
  Core.busy(value);
  if (value) Core.burst();
  $("#send").hidden = value;
  $("#stop").hidden = !value;
}

/** A run started somewhere else (the phone): show what there was before it and follow it. */
async function followRun() {
  if (streaming) return;
  busy(true);
  try {
    state = await api("/api/state");
    shownChat = state.chat.id;
    renderChat(state.chat.messages.slice(0, state.run.base));
    renderSide();
  } catch (error) {
    busy(false);
    return;
  }
  return send(null, [], [], state.run.elapsed);
}

async function send(text, attached, documents, elapsed = 0) {
  const watching = text === null;
  busy(true);
  const names = [...(attached.length ? [`${attached.length} image(s)`] : []), ...documents.map((f) => f.name)];
  if (!watching) add(userMessage(text + (names.length ? `\n[${names.join(", ")}]` : ""), Date.now() / 1000));
  startedAt = Date.now() - elapsed * 1000;  // a run that began before this window did
  toBottom();
  let mini = null, followed = 0;
  const waiting = add(el("div", { class: "typing", title: "Thinking" }, el("canvas", { class: "core-mini" })));
  mini = Core.add(waiting.firstChild, 90);
  let answer = null, answerText = "", thinking = null, thinkingText = "", frame = 0, thinkingFrame = 0;
  const live = new Map(); // tool calls the model is still writing
  let liveFrame = 0;
  const drawLive = () => {
    liveFrame = 0;
    const follow = nearBottom();
    for (const item of live.values())
      fillCard(item, item.name, Object.fromEntries(["path", "content", "old", "new", "command"]
        .map((key) => [key, partialValue(item.json, key)])));
    if (follow) toBottom();
  };
  // Redraw the markdown at most once per frame
  const draw = () => {
    frame = 0;
    if (!answer) return;
    const follow = nearBottom();
    markdown(answer, answerText);
    if (follow) toBottom();
  };
  try {
    const response = await fetch(watching ? "/api/watch" : "/api/chat", {
      method: watching ? "GET" : "POST",
      headers: { "X-Argos-Token": token },
      body: watching ? undefined : JSON.stringify({ text, images: attached, files: documents }),
    });
    if (!response.ok) {
      const { error } = await response.json();
      // The phone got there first: keep the message and send it when its task ends
      if (/already in progress/.test(error)) queued.unshift([text, attached, documents]);
      throw new Error(error);
    }
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        if (!line) continue;
        const event = JSON.parse(line);
        if (event.type !== "ping") waiting.remove();
        if (event.type === "text") {
          if (!answer) answer = add(el("div", { class: "msg assistant" }));
          answerText += event.text;
          if (!frame) frame = requestAnimationFrame(draw);
        } else if (event.type === "thinking") {
          if (!thinking) {
            thinking = el("div");
            add(el("details", { class: "thinking" }, el("summary", { text: "Reasoning" }), thinking));
          }
          thinkingText += event.text;
          if (!thinkingFrame) thinkingFrame = requestAnimationFrame(() => {
            thinkingFrame = 0;
            if (thinking) markdown(thinking, thinkingText);
          });
        } else if (event.type === "message_end") {
          // A tool call written as text is removed from the message here
          cancelAnimationFrame(frame);
          frame = 0;
          if (answer) event.content ? markdown(answer, event.content) : answer.remove();
          if (thinking) markdown(thinking, thinkingText);
          answer = thinking = null;
          answerText = thinkingText = "";
        } else if (event.type === "call") {
          const { index, name, delta } = event.text;
          let item = live.get(index);
          if (!item) {
            live.set(index, (item = { ...newCard(), json: "" }));
            add(item.card);
          }
          item.name = name;
          if (name === "n8n") flowBusy(true);
          item.json += delta;
          if (!liveFrame) liveFrame = requestAnimationFrame(drawLive);
        } else if (event.type === "tool") {
          // Calls run in the order the model wrote them
          const [index, item] = live.entries().next().value || [];
          live.delete(index);
          if (event.name === "n8n") flowBusy(true);
          toolCard(event.id, event.name, event.args, item);
          if (event.name === "run_command" || event.args.action === "wait") offerBackground(toolCards[event.id]);
        } else if (event.type === "tool_result") {
          toolResult(event.id, event.ok, event.text, event.images);
          add(waiting);
        } else if (event.type === "permission") {
          shrink(); // it is answered in the chat
          permission(event);
        }
        else if (event.type === "permission_done") {
          for (const node of document.querySelectorAll(".permission"))
            if (node.dataset.id === event.id) node.remove();
        } else if (event.type === "user") {
          followed = event.run;
          if (watching) add(userMessage(event.text, event.time));
        }
        else if (event.type === "steered") {
          for (const item of live.values()) item.card.classList.add("bad"); // cut off: it never runs
          live.clear();
          thinking = null;
          thinkingText = "";
          const at = queued.findIndex((m) => m.id === event.id);
          if (at < 0) add(userMessage(event.text, Date.now() / 1000)); // sent from the phone
          else {
            const [[words, pictures, attached]] = queued.splice(at, 1);
            const extra = pictures.length + attached.length;
            add(userMessage(words + (extra ? `\n[${extra} attachment(s)]` : ""), Date.now() / 1000));
            renderQueue();
            toBottom();
          }
        }
        else if (event.type === "notice") add(el("div", { class: "notice", text: event.text }));
        else if (event.type === "error") {
          add(el("div", { class: "notice error", text: event.text }));
          $("#log-alert").hidden = false;
        }
        else if (event.type === "plan_mode") showPlan(event.on);
        else if (event.type === "goal") showGoal(event);
        else if (event.type === "usage") usage(event.used, event.context);
        else if (event.type === "stats") add(statsLine(event));
        else if (event.type === "speed") {
          $("#speed").textContent = `${event.exact ? "" : "≈ "}${event.tps.toFixed(1)} tok/s`;
        }
      }
    }
  } catch (error) {
    add(el("div", { class: "notice error", text: error.message }));
  } finally {
    startedAt = 0; // the saved figure replaces the running one
    cancelAnimationFrame(frame);
    draw();
    cancelAnimationFrame(liveFrame);
    drawLive();
    for (const item of live.values()) item.card.classList.add("bad"); // never ran
    for (const button of document.querySelectorAll("button.background")) button.remove();
    waiting.remove();
    Core.remove(mini);
    busy(false);
    flowBusy(false);
    document.querySelectorAll(".permission").forEach((n) => n.remove());
    if (followed) shownRun = followed;
    await refresh().catch((e) => toast(e.message, true));
    if (queued.length && !streaming) {
      const next = queued.shift();
      renderQueue();
      send(...next);
    }
  }
}

// -- composer ---------------------------------------------------------------
function renderQueue() {
  $("#queue").replaceChildren(...queued.map((message, i) => el("li", {},
    el("span", { class: "tag", text: message.sending ? "Sending" : "Queued" }),
    el("span", { text: message[0] || `${message[1].length + message[2].length} attachment(s)`, title: message[0] }),
    streaming && !message.sending ? el("button", { type: "button", class: "ghost",
      title: "Interrupt and give it to the model now", text: "Send now", onclick: () => sendNow(message) }) : null,
    el("button", { type: "button", class: "icon-button", title: "Remove from the queue", onclick: () => {
      queued.splice(i, 1);
      renderQueue();
      if (message.id) api("/api/chat/unsteer", { id: message.id }).catch(() => {});
    } }, icon("x")))));
}
async function sendNow(message) {
  message.sending = true;
  message.id ||= crypto.randomUUID();
  renderQueue();
  const [text, images, files] = message;
  try {
    await api("/api/chat/steer", { id: message.id, text, images, files });
  } catch (error) {
    message.sending = false; // it stays queued
    renderQueue();
    toast(error.message, true);
  }
}

const input = $("#input");
function grow() {
  input.style.height = "auto";
  input.style.height = input.scrollHeight + "px";
}
input.addEventListener("input", grow);
$("#composer").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = input.value.trim();
  if (!text && !images.length && !files.length) return;
  const message = [text, images, files];
  images = [];
  files = [];
  $("#thumbs").textContent = "";
  input.value = "";
  grow();
  deliver(message);
});
/** Sends a message, or queues it while the model works. */
function deliver(message) {
  if (!streaming) return send(...message);
  queued.push(message);
  renderQueue();
  // The model takes it between two commands; if there are none left, it is sent after the task
  const [words, pictures, attached] = message;
  message.id = crypto.randomUUID();
  api("/api/chat/steer", { id: message.id, text: words, images: pictures, files: attached, wait: true })
    .catch(() => {});
}
input.addEventListener("keydown", (event) => {
  const sends = state?.app.enter_sends ? !event.shiftKey : event.ctrlKey;
  if (event.key === "Enter" && sends && !event.isComposing) {
    event.preventDefault();
    $("#composer").requestSubmit();
  }
});
$("#stop").onclick = safe(() => { queued.length = 0; renderQueue(); return api("/api/stop", {}); });
for (const card of document.querySelectorAll("[data-prompt]")) {
  card.onclick = () => {
    input.value = card.dataset.prompt;
    grow();
    input.focus();
  };
}

function attach(file) {
  if (file.size > 100e6) return toast(`${file.name} is larger than 100 MB`, true);
  const reader = new FileReader();
  reader.onload = () => {
    const data = reader.result.split(",")[1];
    const picture = file.type.startsWith("image/");
    const item = picture ? data : { name: file.name, data };
    const list = () => (picture ? images : files);
    list().push(item);
    const remove = (e) => { list().splice(list().indexOf(item), 1); e.target.remove(); };
    $("#thumbs").append(picture ? el("img", { src: reader.result, title: "Remove", alt: "Attached image", onclick: remove })
      : el("span", { class: "file-chip", title: "Remove", text: file.name, onclick: remove }));
  };
  reader.readAsDataURL(file);
}
$("#file").onchange = (e) => { [...e.target.files].forEach(attach); e.target.value = ""; };
document.addEventListener("paste", (e) => [...e.clipboardData.files].forEach(attach));

// -- sidebar settings -----------------------------------------------------------------
const settings = (body) => safe(async () => { await api("/api/settings", body); await refresh(); })();
$("#profile").onchange = (e) => settings({ active: e.target.value });
$("#set-workspace").onclick = () => settings({ workspace: $("#workspace").value });
$("#workspace").addEventListener("keydown", (e) => e.key === "Enter" && settings({ workspace: e.target.value }));
$("#free").onchange = safe(async (e) => {
  const on = e.target.checked;
  if (on && !(await ask("Turn on free mode", "The model will edit files and run commands without asking. Commands cannot be undone.", "Turn on"))) {
    e.target.checked = false;
    return;
  }
  settings({ free_mode: on });
});

$("#sandbox").onchange = (e) => settings({ sandbox: e.target.checked });
$("#edit-mcp").onclick = safe(() => api("/api/system/mcp", {}));
// A key never comes back to the page: once saved it says so, and its field only shows to change it
function keyRow(row, save) {
  const part = (name) => row.querySelector(name), field = part("input");
  let saved = false, edit = false;
  const draw = () => {
    const open = edit || !saved, typed = !!field.value.trim();
    part("b").hidden = part(".change").hidden = open;
    field.hidden = !open;
    part(".save").hidden = !open || (saved && !typed);
    part(".save").disabled = !typed;
    part(".remove").hidden = !open || !saved || typed;
    part(".cancel").hidden = !open || !saved;
  };
  const end = () => { edit = false; field.value = ""; draw(); };
  const send = safe(async (remove) => { await save(remove ? "" : field.value, remove); end(); await refresh(); });
  part(".change").onclick = () => { edit = true; draw(); field.focus(); };
  part(".cancel").onclick = end;
  part(".save").onclick = () => send(false);
  part(".remove").onclick = () => send(true);
  field.oninput = draw;
  return { show(now) { saved = !!now; draw(); }, end };
}

const hfKey = keyRow($("#hf-key-row"), (token) => api("/api/hub/token", { token }));
const n8nKey = keyRow($("#n8n-key-row"), async (key, remove) => {
  await api("/api/settings", { n8n: { url: $("#n8n-url").value, key, remove } });
  n8nFound = "";
  if (remove) return;
  try {
    n8nFound = `Connected: ${(await api("/api/n8n/check", {})).workflows} workflow(s)`;
  } catch (error) {
    n8nFound = error.message;
  }
});

function showN8n() {
  const { config } = state;
  const saved = config.n8n?.has_key, moved = $("#n8n-url").value.trim().replace(/\/+$/, "") !== (config.n8n?.url || "");
  n8nKey.show(saved && !moved);  // the key belongs to its address
  $("#n8n-state").textContent = saved && moved ? "Another address needs its key again" : n8nFound
    || (saved ? "Argos can build and run your workflows" : "From n8n → Settings → n8n API");
}
$("#n8n-url").oninput = showN8n;

const newChat = safe(async () => { await api("/api/chat/new", {}); await refresh(true); input.focus(); });
$("#new-chat").onclick = newChat;
document.addEventListener("keydown", (e) => {
  if (e.ctrlKey && e.key.toLowerCase() === "k") {
    e.preventDefault();
    newChat();
  }
});
$("#undo").onclick = safe(async () => toast((await api("/api/undo", {})).message));

for (const tab of document.querySelectorAll("[data-tab]")) {
  tab.onclick = () => {
    for (const other of document.querySelectorAll("[data-tab]")) {
      other.setAttribute("aria-selected", other === tab);
      $("#tab-" + other.dataset.tab).hidden = other !== tab;
    }
  };
}
$("#skill-filter").oninput = () => state && renderSkills();

for (const button of document.querySelectorAll("[data-sync]")) {
  button.onclick = safe(async () => {
    const origin = button.dataset.sync;
    button.disabled = true;
    try {
      const r = (await api("/api/skills/sync", { origins: [origin] }))[origin];
      const total = r.new.length + r.updated.length + r.same.length + r.kept.length;
      toast(total || r.failed.length
        ? `${origin}: ${r.new.length} new, ${r.updated.length} updated, ${r.same.length} unchanged, ${r.kept.length} kept (yours)` + (r.failed.length ? "\nFailed:\n" + r.failed.join("\n") : "")
        : `No ${origin} skills found on this PC`);
      await refresh();
    } finally {
      button.disabled = false;
    }
  });
}
const toggleAll = (enabled) => safe(async () => {
  await api("/api/skills/toggle", { names: state.skills.map((s) => s.name), enabled });
  await refresh();
});
$("#all-on").onclick = toggleAll(true);
$("#all-off").onclick = toggleAll(false);

// -- scheduled tasks ----------------------------------------------------------------
const taskForm = $("#task-form"), DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
let taskId = "";
$("#task-days").append(...DAYS.map((day) => el("button", { type: "button", class: "ghost", text: day, "aria-pressed": "true",
  onclick: (e) => e.target.setAttribute("aria-pressed", String(e.target.getAttribute("aria-pressed") !== "true")) })));
function taskKind() {
  const kind = taskForm.elements.kind.value;
  $("#task-days").hidden = kind !== "days";
  for (const label of taskForm.querySelectorAll("[data-kind]")) label.hidden = !label.dataset.kind.split(" ").includes(kind);
}
taskForm.elements.kind.onchange = taskKind;
function openTask(task) {
  taskForm.reset();
  taskId = task?.id || "";
  const f = taskForm.elements;
  if (task) {
    f.text.value = task.text;
    f.name.value = task.name;
    f.goal.checked = task.goal;
    f.kind.value = task.minutes ? "minutes" : task.date ? "once" : "days";
    f.at.value = task.at || "08:00";
    f.minutes.value = task.minutes || 60;
  }
  const now = new Date();
  f.date.value = task?.date || new Date(now - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  [...$("#task-days").children].forEach((b, i) => b.setAttribute("aria-pressed", String(!task?.days || task.days.includes(i))));
  $("#task-error").textContent = "";
  taskKind();
  $("#task-dialog").showModal();
}
$("#new-task").onclick = () => openTask(null);
$("#task-close").onclick = () => $("#task-dialog").close();
taskForm.addEventListener("submit", (e) => e.preventDefault());
$("#task-save").onclick = async () => {
  const { text, name, kind, at, date, minutes } = Object.fromEntries(new FormData(taskForm));
  const days = [...$("#task-days").children].flatMap((b, i) => (b.getAttribute("aria-pressed") === "true" ? [i] : []));
  const time = kind === "minutes" ? { minutes } : kind === "once" ? { at, date } : { at, days };
  try {
    if (kind === "days" && !days.length) throw new Error("Choose at least one day");
    await api("/api/schedule/save", { task: { id: taskId, text, name, goal: taskForm.elements.goal.checked, ...time } });
    $("#task-dialog").close();
    await refresh();
  } catch (error) { $("#task-error").textContent = error.message; }
};
const moment = (seconds) => new Date(seconds * 1000).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
function renderTasks() {
  $("#tasks").replaceChildren(...state.schedule.map((task) => {
    const change = (path, more = {}) => safe(async () => {
      try { await api(`/api/schedule/${path}`, { id: task.id, ...more }); } finally { await refresh(); }
    });
    const detail = [task.when, task.last && `${task.last.state} ${moment(task.last.time)}`].filter(Boolean).join(" · ");
    return el("li", { class: "task" },
      el("label", { class: "toggle", title: `${task.text}\n\n${task.folder}${task.next ? `\nNext: ${moment(task.next)}` : ""}` },
        el("span", {}, el("strong", { text: task.name }), el("small", { text: detail })),
        el("input", { type: "checkbox", ...(task.on ? { checked: "" } : {}), onchange: (e) => change("switch", { on: e.target.checked })() }), el("i")),
      el("div", {},
        el("button", { type: "button", class: "link", text: "Run now", onclick: change("run") }),
        ...(task.last?.chat ? [el("button", { type: "button", class: "link", text: "Last result", onclick: safe(async () => {
          await api("/api/chat/open", { id: task.last.chat });
          await refresh(true);
        }) })] : []),
        el("button", { type: "button", class: "link", text: "Edit", onclick: () => openTask(task) }),
        el("button", { type: "button", class: "link", text: "Delete", onclick: safe(async () => {
          if (await ask("Delete task", `“${task.name}” will not run again.`, "Delete")) await change("remove")();
        }) })));
  }));
  $("#tasks-hint").textContent = (state.schedule.length ? "" : "What Argos does by itself, at its hour. You can also ask for it in the chat. ")
    + (state.app.keep_running ? "" : "They only run while Argos is open: turn on “Keep running when closed” in Settings.");
}

// -- model profiles ----------------------------------------------------------------
const form = $("#profile-form");
function probeText(text, kind = "") {
  $("#probe").textContent = text;
  $("#probe").className = kind;
}
function openProfile(profile) {
  editing = profile ? profile.name : null;
  form.reset();
  const data = profile || { name: "", type: "openai", url: "http://localhost:8080/v1", model: "", context: 32768 };
  for (const key of ["name", "type", "url", "model", "context"]) form.elements[key].value = data[key];
  ["price_in", "price_out"].forEach((key, i) => {
    form.elements[key].value = data.price ? data.price[i] : "";
    form.elements[key].placeholder = data.rates?.length ? (data.rates[i] ? String(data.rates[i]) : "Free: it runs here") : "Not known";
  });
  form.elements.max_context.value = data.max_context || "";
  form.elements.tools.value = data.tools || "native";
  form.elements.vision.checked = !!data.vision;
  form.elements.key.placeholder = data.has_key ? "••••••••••••  type to replace it" : "Only if the server asks for one";
  $("#key-label").textContent = data.has_key ? "API key · saved" : "API key";
  $("#delete-profile").hidden = !profile;
  probeText("");
  showModels([]);
  $("#dialog").showModal();
  if (profile) listModels();
}
const formProfile = () => {
  const { price_in, price_out, ...rest } = Object.fromEntries(new FormData(form));
  return { ...rest, price: [price_in, price_out], vision: form.elements.vision.checked };
};
$("#edit-profile").onclick = () => openProfile(activeProfile());
$("#new-profile").onclick = () => openProfile(null);
$("#cancel").onclick = () => $("#dialog").close();
form.addEventListener("submit", (e) => e.preventDefault());
$("#save").onclick = async () => {
  if (!form.reportValidity()) return;
  try {
    const profile = formProfile();
    await api("/api/profile", { profile, old_name: editing });
    await api("/api/settings", { active: profile.name.trim() });
    $("#dialog").close();
    probed = "";
    await refresh();
  } catch (error) { probeText(error.message, "bad"); }
};
$("#delete-profile").onclick = safe(async () => {
  const name = editing;
  $("#dialog").close();
  if (!(await ask("Delete model", `The configuration of “${name}” will be deleted.`, "Delete"))) return;
  await api("/api/profile/delete", { name });
  await refresh();
});
function showModels(models) {
  $("#models").hidden = !models.length;
  $("#models").replaceChildren(...models.map((m) => el("button", {
    type: "button", role: "option", text: m, "aria-selected": String(m === form.elements.model.value),
    onclick: (e) => {
      form.elements.model.value = m;
      for (const item of $("#models").children) item.setAttribute("aria-selected", String(item === e.target));
    },
  })));
}
let listings = 0;
async function listModels() {
  const mine = ++listings;
  probeText("Connecting…");
  try {
    const result = await api("/api/profile/inspect", { profile: formProfile(), old_name: editing });
    if (mine !== listings) return;
    if (result.context) form.elements.context.value = result.context;
    if (result.vision) form.elements.vision.checked = true;
    if (!form.elements.model.value && result.models.length === 1) form.elements.model.value = result.models[0];
    showModels(result.models);
    probeText(`Connected. ${result.models.length} model(s)${result.models.length ? "; click one to use it" : ""}`
      + (result.context ? `. Server context: ${result.context}` : ""), "ok");
  } catch (error) {
    if (mine !== listings) return;
    showModels([]);
    probeText(error.message, "bad");
  }
}
$("#test").onclick = listModels;
for (const name of ["url", "key", "type"]) form.elements[name].addEventListener("change", listModels);

// -- memory and downloads ----------------------------------------------------
const gb = (bytes) => bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB`
  : bytes >= 1e6 ? `${Math.round(bytes / 1e6)} MB` : `${Math.ceil(bytes / 1e3)} KB`;
const count = (n) => new Intl.NumberFormat("en", { notation: "compact" }).format(n);
let downloading = false, repo = "", results = [];
let downloadsOpen = false, lastDownload = null;
const rate = (bytes) => bytes >= 1e6 ? `${(bytes / 1e6).toFixed(1)} MB/s` : `${Math.round(bytes / 1e3)} KB/s`;

function activity({ loaded, download }) {
  lastDownload = download;
  if (downloadsOpen) paintDownloads(download);
  $("#hub-downloads").textContent = download.running ? `Downloads · ${rate(download.speed)}` : "Downloads";
  $("#unload").hidden = !loaded.length;
  $("#unload").title = `Take out of memory: ${loaded.join(", ")}`;
  const percent = download.total ? Math.floor((download.done / download.total) * 100) : 0;
  $("#open-hub").textContent = download.running ? `Downloading ${percent}%` : "Hugging Face";
  $("#hub-progress").hidden = !download.running || downloadsOpen;  // the page already shows all of it
  $("#hub-label").textContent = `${download.label} · ${gb(download.done)} of ${gb(download.total)}`
    + (download.speed ? ` · ${rate(download.speed)}` : "") + (download.eta != null ? ` · ${duration(download.eta)} left` : "")
    + (download.queued ? ` · ${download.queued} waiting` : "");
  $("#hub-fill").style.width = percent + "%";
  if (downloading && !download.running) {
    if (!download.error) refresh();  // a model that arrived is now in the list
    hubError(download.error);
    if (download.error && !$("#hub").open) toast(download.error, true);
    if (repo) showFiles(repo);
  }
  downloading = download.running;
}
async function watch() {
  try { activity(await api("/api/activity")); } catch { /* the server is gone */ }
  setTimeout(watch, downloading ? 1000 : 3000);
}
$("#unload").onclick = safe(async () => {
  await api("/api/unload", {});
  activity(await api("/api/activity"));
  if (state.vision) visionStatus(await api("/api/vision/status"));
  toast("Models unloaded");
});

// A toast would stay behind the modal window
function hubError(text) {
  $("#hub-error").textContent = text;
  $("#hub-error").hidden = !text;
}
function note(text) {
  $("#hub-list").replaceChildren(el("li", { class: "empty-list", text }));
}
// Facts about a model, each in its own small box like a key name
const chips = (parts) => el("div", { class: "facts" }, ...parts.filter(Boolean).map((text) => el("kbd", { text })));
// The downloads page replaces the list while it is open; every other page of the window closes it
function leaveDownloads() {
  downloadsOpen = false;
  $("#hub-dl").hidden = true;
  $("#hub-list").hidden = false;
}
function showResults() {
  repo = "";
  leaveDownloads();
  hubError("");
  $("#hub-head").hidden = true;
  $("#hub-search").hidden = false;
  if (!results.length) return note("No models found.");
  $("#hub-list").replaceChildren(...results.map((m) => el("li", { class: "model", tabindex: "0",
    onclick: () => showFiles(m.id), onkeydown: (e) => e.key === "Enter" && showFiles(m.id) },
    el("div", {}, el("strong", { text: m.id }),
      chips([m.params && `${m.params} parameters`, m.active && `${m.active} active`, `↓ ${count(m.downloads)} downloads`, `♥ ${count(m.likes)}`, m.task, m.updated, m.gated && "gated: needs an account"])),
    ...m.formats.map((f) => el("span", { class: "tag", text: f })))));
}
// Only the latest search may draw: an older, slower reply must not replace it
let searches = 0;
const searchHub = safe(async () => {
  const mine = ++searches;
  note("Searching…");
  try {
    const found = (await api("/api/hub/search", { query: $("#hub-query").value, format: $("#hub-format").value, sort: $("#hub-sort").value, size: $("#hub-size").value })).models;
    if (mine !== searches) return;
    results = found;
    showResults();
  } catch (error) { if (mine === searches) note(error.message); }
});
const download = (name) => async () => {
  hubError("");
  try {
    await api("/api/hub/download", { repo, name });
    downloading = true;
    activity(await api("/api/activity"));
  } catch (error) { hubError(error.message); }
};
async function showFiles(id) {
  repo = id;
  leaveDownloads();
  $("#hub-search").hidden = true;
  $("#hub-head").hidden = false;
  $("#hub-repo").textContent = id;
  $("#hub-all").hidden = true;
  $("#hub-readme").hidden = true;
  note("Reading the files…");
  let files, params, active;
  try { ({ files, params, active } = await api("/api/hub/files", { repo: id })); }
  catch (error) { return note(error.message); }
  if (repo !== id) return;
  $("#hub-repo").replaceChildren(id, ...[params && `${params} parameters`, active && `${active} active`]
    .filter(Boolean).flatMap((text) => [" ", el("kbd", { text })]));
  $("#hub-all").hidden = false;
  $("#hub-all").textContent = `Download all (${gb(files.reduce((sum, f) => sum + f.size, 0))})`;
  $("#hub-all").onclick = download("");
  const rows = files.map((file) => {
    let action = el("button", { type: "button", text: "Download", onclick: download(file.name) });
    if (file.downloaded && file.usable) action = el("button", { type: "button", class: "primary", text: "Use", onclick: safe(async () => {
      try { await api("/api/hub/use", { repo: id, name: file.name }); }
      catch (error) { return hubError(error.message); }
      $("#hub").close();
      await refresh();
      toast("Model added. It loads with your next message");
    }) });
    else if (file.downloaded) action = el("span", { class: "muted", text: "Downloaded" });
    return el("li", {}, el("div", {}, el("strong", { text: file.name }),
      chips([file.quant, gb(file.size), file.projector && "image projector"])),
      ...(file.format ? [el("span", { class: "tag", text: file.format })] : []), action);
  });
  $("#hub-list").replaceChildren(...rows);
  const readme = $("#hub-readme");
  readme.hidden = false;
  readme.textContent = "README";
  readme.onclick = safe(async () => {
    if (readme.textContent === "Files") {
      readme.textContent = "README";
      return $("#hub-list").replaceChildren(...rows);
    }
    readme.textContent = "Files";
    note("Reading the README…");
    let text;
    try { text = (await api("/api/hub/readme", { repo: id })).text; }
    catch (error) { return note(error.message); }
    if (repo !== id || readme.textContent !== "Files") return;
    const page = el("div", { class: "readme" });
    markdown(page, text);
    $("#hub-list").replaceChildren(text ? el("li", { class: "readme-page" }, page)
      : el("li", { class: "empty-list", text: "This repository has no README." }));
  });
}
$("#open-hub").onclick = () => {
  $("#hub").showModal();
  if (!results.length) searchHub();
};
const showMine = safe(async () => {
  repo = "";
  leaveDownloads();
  searches++;
  hubError("");
  $("#hub-head").hidden = false;
  $("#hub-all").hidden = true;
  $("#hub-readme").hidden = true;
  $("#hub-repo").textContent = "On this PC";
  const { models } = await api("/api/hub/local", {});
  if (!models.length) return note("Nothing downloaded yet.");
  $("#hub-list").replaceChildren(...models.map((m) => el("li", {},
    el("div", {}, el("strong", { text: m.id }), chips([gb(m.size)])),
    el("button", { type: "button", text: "Open", onclick: () => showFiles(m.id) }),
    el("button", { type: "button", class: "ghost danger", text: "Delete", onclick: async () => {
      if (!(await ask("Delete download", `All downloaded files of “${m.id}” will be deleted for good.`, "Delete"))) return;
      try { await api("/api/hub/delete", { repo: m.id }); } catch (error) { return hubError(error.message); }
      await refresh();
      showMine();
    } }))));
});
// Speed over the last seconds, one point per second
function graph(history) {
  const ns = "http://www.w3.org/2000/svg", top = Math.max(...history, 1);
  const values = Array(Math.max(90 - history.length, 0)).fill(0).concat(history);
  const points = values.map((v, i) => `${i},${(29 - (v / top) * 27).toFixed(1)}`).join(" ");
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 89 30");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("class", "graph");
  for (const [tag, attrs] of [["polygon", { points: `0,30 ${points} 89,30`, class: "area" }], ["polyline", { points, class: "line" }]]) {
    const node = document.createElementNS(ns, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    svg.append(node);
  }
  return svg;
}
// A style attribute would be refused by the page's security policy; the property is not
function bar(fraction) {
  const fill = el("div");
  fill.style.width = `${Math.min(Math.max(fraction, 0), 1) * 100}%`;
  return el("div", { class: "track" }, fill);
}
const fileStates = { downloading: "Downloading", checking: "Checking", done: "Done", partial: "Partial", waiting: "Waiting" };
const outcomes = { finished: "Finished", stopped: "Stopped", failed: "Failed" };
function paintDownloads(d) {
  const percent = d.total ? d.done / d.total : 0;
  const section = (title, rows) => rows.length ? el("section", {}, el("h3", { text: title }), ...rows) : null;
  const top = el("div", { class: "dl-top" }, ...[
    el("div", { class: "dl-speed", text: d.running ? rate(d.speed) : "Nothing downloading" }),
    d.running && el("div", { class: "dl-label", text: d.label }),
    d.running && bar(percent),
    d.running && chips([`${Math.floor(percent * 100)}%`, `${gb(d.done)} of ${gb(d.total)}`,
      d.eta != null && `${duration(d.eta)} left`, `${duration(d.elapsed)} elapsed`,
      d.average > 0 && `average ${rate(d.average)}`, d.peak > 0 && `peak ${rate(d.peak)}`,
      d.queued > 0 && `${d.queued} waiting`]),
    d.running && d.history.length > 1 && el("div", { class: "dl-graph" }, graph(d.history), el("small", { text: "Speed over the last 90 seconds" })),
    d.running && el("button", { type: "button", class: "ghost", text: "Stop", onclick: safe(() => api("/api/hub/cancel", {})) }),
  ].filter(Boolean));
  const files = d.running ? d.files.map((f) => el("div", { class: "dl-row" },
    el("div", {}, el("span", { text: f.name }), chips([fileStates[f.state] || f.state, `${gb(f.done)} of ${gb(f.size)}`])),
    bar(f.size ? f.done / f.size : 0))) : [];
  const waiting = d.jobs.filter((j) => j.state === "waiting").map((j) => el("div", { class: "dl-row" },
    el("div", {}, el("span", { text: j.label }), chips([gb(j.total)]))));
  const recent = d.recent.map((r) => el("div", { class: "dl-row" },
    el("div", {}, el("span", { text: r.label }),
      chips([outcomes[r.outcome] || r.outcome, gb(r.total), r.seconds && duration(r.seconds), r.average > 0 && `average ${rate(r.average)}`])),
    ...(r.error ? [el("small", { class: "bad", text: r.error })] : [])));
  $("#hub-dl").replaceChildren(...[top, section("Files", files), section("Waiting", waiting), section("Finished", recent)].filter(Boolean));
}
const showDownloads = safe(async () => {
  repo = "";
  searches++;
  hubError("");
  $("#hub-search").hidden = true;
  $("#hub-head").hidden = false;
  $("#hub-all").hidden = true;
  $("#hub-readme").hidden = true;
  $("#hub-repo").textContent = "Downloads";
  $("#hub-list").hidden = true;
  $("#hub-dl").hidden = false;
  downloadsOpen = true;
  paintDownloads(lastDownload || (await api("/api/activity")).download);
});
$("#hub-downloads").onclick = showDownloads;
$("#hub-label").onclick = showDownloads;
$("#hub-mine").onclick = showMine;
$("#hub-close").onclick = () => $("#hub").close();
$("#hub-back").onclick = showResults;
$("#hub-search").onsubmit = (e) => { e.preventDefault(); searchHub(); };
$("#hub-format").onchange = $("#hub-sort").onchange = $("#hub-size").onchange = searchHub;
$("#hub-cancel").onclick = safe(() => api("/api/hub/cancel", {}));

// -- vision ------------------------------------------------------------------
let frameURL = null;
function visionStatus(status) {
  state.vision = status;
  $("#cam").textContent = status.running ? "Turn off" : "Turn on";
  $("#vision-status").textContent = status.error || (status.phone_url ? `Open on the iPhone: ${status.phone_url}` : status.running ? "Opening the camera…" : "Camera off");
  $("#labels").replaceChildren(...Object.entries(status.labels).map(([k, n]) => el("span", { text: `${n} × ${k}` })));
  if (!status.running) {
    $("#live").hidden = true;
    if (document.fullscreenElement) document.exitFullscreen();
  }
  $("#full").hidden = !status.running;
  modelStatus(status.model);
  weightStatus(status.weights);
  if (!status.phone_url) $("#qr").hidden = true;
}
// Nothing to download when the main model sees by itself or another server describes
function modelStatus(model) {
  const needed = model.missing && !activeProfile().vision && !state.config.vision.describer_url;
  const button = $("#download");
  button.hidden = !needed;
  button.disabled = model.running;
  button.textContent = model.running
    ? `Downloading… ${Math.floor((model.done / model.total) * 100)}%`
    : `Download image model (${(model.total / 1e9).toFixed(1)} GB)`;
  $("#download-error").textContent = model.error;
  $("#download-error").hidden = !needed || !model.error;
}
function weightStatus(weights) {
  const button = $("#weights");
  button.hidden = !weights.missing;
  button.disabled = weights.running;
  button.textContent = weights.running ? `Downloading… ${Math.floor((weights.done / weights.total) * 100)}%`
    : weights.error || "Download detector and OCR files";
}
$("#weights").onclick = safe(async () => {
  await api("/api/vision/weights", {});
  visionStatus(await api("/api/vision/status"));
});
async function blob(path) {
  const response = await fetch(path, { headers: { "X-Argos-Token": token } });
  return response.ok ? URL.createObjectURL(await response.blob()) : null;
}
async function poll() {
  let wait = 1000;
  try {
    if (state && state.vision && !$("#vision").hidden) {
      visionStatus(await api("/api/vision/status"));
      if (state.vision.running) {
        wait = 100;
        const url = await blob("/api/vision/frame");
        if (url) {
          if (frameURL) URL.revokeObjectURL(frameURL);
          $("#live").src = frameURL = url;
          $("#live").hidden = false;
          $("#qr").hidden = true;
        } else if (state.vision.phone_url && $("#qr").hidden) {
          const qr = await blob("/api/vision/qr");
          if (qr) { $("#qr").src = qr; $("#qr").hidden = false; }
          wait = 1000;
        }
      }
    }
  } catch { wait = 3000; }
  setTimeout(poll, wait);
}
$("#toggle-vision").onclick = () => ($("#vision").hidden = !$("#vision").hidden);
$("#close-vision").onclick = () => ($("#vision").hidden = true);
$("#cam").onclick = safe(async () => {
  if (state.vision.running) await api("/api/vision/stop", {});
  else await api("/api/vision/start", { source: $("#source").value });
  visionStatus(await api("/api/vision/status"));
});
$("#download").onclick = safe(async () => {
  await api("/api/vision/download", {});
  visionStatus(await api("/api/vision/status"));
});
const fullScreen = safe(async () => {
  if (document.fullscreenElement) await document.exitFullscreen();
  else if (state.vision?.running) await $(".screen").requestFullscreen();
});
$("#full").onclick = fullScreen;
$("#live").ondblclick = fullScreen;
$("#look").onclick = safe(async () => {
  $("#report").textContent = "Looking… (the first time loads the models)";
  try { $("#report").textContent = (await api("/api/vision/look", {})).text; }
  catch (error) { $("#report").textContent = error.message; }
});
$("#detector").onchange = (e) => settings({ vision: { detector: e.target.value } });
$("#confidence").oninput = (e) => ($("#confidence-value").textContent = e.target.value);
$("#confidence").onchange = (e) => settings({ vision: { confidence: e.target.value } });
for (const box of document.querySelectorAll("[data-vision]"))
  box.onchange = () => settings({ vision: { [box.dataset.vision]: box.checked } });

// -- plan mode ---------------------------------------------------------------
function hint() {
  const on = (button) => $(button).getAttribute("aria-pressed") === "true";
  $("#input").placeholder = on("#plan") ? "Describe the task: Argos looks and proposes a plan first"
    : on("#goal") && !$("#goal").dataset.text ? "Say the goal: Argos works until it is reached" : "Ask anything, or type /skill…";
}
function showPlan(on) {
  $("#plan").setAttribute("aria-pressed", String(!!on));
  hint();
}
function showGoal({ on, text }) {
  const button = $("#goal");
  button.setAttribute("aria-pressed", String(!!on));
  button.dataset.text = text || "";
  button.title = text ? `Working until this is reached: ${text}\nClick to give the goal up`
    : "Goal mode: your next message is a goal, and Argos does not stop until it is reached and checked (/goal)";
  hint();
}
$("#goal").onclick = safe(async () => {
  showGoal(await api("/api/goal", { on: $("#goal").getAttribute("aria-pressed") !== "true" }));
  input.focus();
});
const togglePlan = safe(async () => {
  const on = $("#plan").getAttribute("aria-pressed") !== "true";
  showPlan((await api("/api/plan", { on })).planning);
});
$("#plan").onclick = togglePlan;
$("#input").addEventListener("keydown", (e) => {
  if (e.key === "Tab" && e.shiftKey) {
    e.preventDefault();
    togglePlan();
  }
});

// -- app settings ------------------------------------------------------------
function renderApp() {
  const app = state.app;
  for (const field of document.querySelectorAll("[data-app]")) {
    if (field.type === "checkbox") field.checked = app[field.dataset.app];
    else if (document.activeElement !== field) field.value = app[field.dataset.app];
  }
  $("#spent").textContent = `Today ${dollars(state.spending.today)}, this month ${dollars(state.spending.month)}. 0 = no limit`;
  $("#data-folder").textContent = app.data_folder;
  $("#version").textContent = `Version ${app.version}`;
  $(".hint").hidden = !app.enter_sends;
  // Turning it off folds what is already on screen too
  if (!app.open_tools) for (const card of document.querySelectorAll(".tool[open]:not([data-kept])")) card.open = false;
  Core.mode(app.animations);
  Stage.mode(app.animations);
  document.body.classList.toggle("still", app.animations === "off");
  Core.still();
  showPlan(state.planning);
  showGoal(state.goal);
  $("#fallback").replaceChildren(el("option", { value: "", text: "None" }),
    ...state.config.profiles.map((p) => el("option", { value: p.name, text: p.name })));
  $("#fallback").value = state.config.fallback || "";
  const names = (state.commands || []).map((c) => "/" + c.name);
  $("#commands-info").textContent = names.length ? `Type ${names.join(", ")}. Markdown files; $ARGUMENTS takes what follows the name`
    : "Saved prompts: type /name. Markdown files; $ARGUMENTS takes what follows the name";
  const rules = state.config.allow_rules || [];
  $("#rules").hidden = !rules.length;
  $("#rule-list").replaceChildren(...rules.map((rule, index) => el("li", {},
    el("span", { text: rule.tool === "run_command" ? `Commands starting with "${rule.match}"`
      : rule.tool === "web_fetch" ? `Pages on ${rule.match}` : rule.tool === "browser" ? `Its browser on ${rule.match}` : rule.tool === "web_search" ? "Web searches" : rule.tool }),
    el("button", { type: "button", class: "icon-button", title: "Remove", onclick: safe(async () => {
      await api("/api/rules/remove", { index });
      await refresh();
    }) }, icon("x")))));
}
for (const field of document.querySelectorAll("[data-app]")) {
  field.onchange = safe(async () => {
    const value = field.type === "checkbox" ? field.checked : field.value;
    try { await api("/api/app-settings", { [field.dataset.app]: value }); }
    finally { await refresh(); }
  });
}
let phoneQR = null;
async function renderPhone(phone) {
  $("#phone").checked = phone.running;
  $("#phone-info").hidden = !phone.running && !phone.error;
  $("#phone-url").textContent = phone.running ? phone.url : phone.error;
  $("#phone-how").textContent = phone.via === "tailscale"
    ? "Through Tailscale: the phone needs it turned on, and can be anywhere"
    : "Same Wi-Fi only: this PC has no Tailscale with HTTPS";
  $("#phone-how").hidden = !phone.running;
  $("#phone-qr").hidden = $("#phone-renew").hidden = !phone.running;
  if (phone.running && phoneQR !== phone.url) {
    phoneQR = phone.url;
    $("#phone-qr").src = (await blob("/api/phone/qr")) || "";
  }
}
const setPhone = (renew) => safe(async () => {
  try { await api("/api/phone", { enabled: $("#phone").checked, renew }); }
  finally { await refresh(); }
});
$("#phone").onchange = setPhone(false);
$("#phone-renew").onclick = setPhone(true);
// The phone (or another window) may run a task this one did not ask for
let syncing = false;
async function sync() {
  if (streaming || syncing || !state) return;
  syncing = true;
  try {
    const { busy: working, run, notices, calls } = await api("/api/activity");
    reminded(notices);
    showUnread(calls);
    if (calls && !$("#inbox").hidden) await loadInbox();
    if (working && !streaming) followRun(); // not awaited: it lasts as long as the task
    else if (run !== shownRun && !streaming) {
      await refresh();
      renderChat(state.chat.messages);
      shownRun = run;
    }
  } catch { /* the next tick tries again */ } finally {
    syncing = false;
  }
}
setInterval(sync, 2000);
// Browsers slow the timers of a hidden window: catch up as soon as it is looked at
document.addEventListener("visibilitychange", () => !document.hidden && sync());
window.addEventListener("focus", sync);
$("#chat-title").ondblclick = (e) => renameChat(state.chat.id, e.currentTarget.textContent, e.currentTarget);
// The Markdown files of Settings, each edited in a window of its own
let mdOpen = "";
function mdCount() {
  $("#md-count").textContent = `${$("#md-text").value.length.toLocaleString()} / ${$("#md-text").maxLength.toLocaleString()}`;
}
for (const button of document.querySelectorAll("[data-md]")) {
  button.onclick = safe(async () => {
    await refresh();  // Argos, or an editor, may have changed it
    mdOpen = button.dataset.md;
    const kind = MD[mdOpen];
    $("#md-title").textContent = kind.title;
    $("#md-about").textContent = kind.about;
    $("#md-text").maxLength = kind.limit;
    $("#md-text").placeholder = kind.placeholder;
    $("#md-text").value = mdOpen === "instructions" ? state.instructions : state.memory[mdOpen];
    $("#md-load").hidden = mdOpen !== "instructions";
    mdCount();
    $("#md-editor").showModal();
    $("#md-text").focus();
  });
}
$("#md-text").oninput = mdCount;
$("#open-commands").onclick = safe(() => api("/api/system/commands", {}));
$("#edit-hooks").onclick = safe(() => api("/api/system/hooks", {}));
$("#fallback").onchange = safe(async () => {
  await api("/api/settings", { fallback: $("#fallback").value });
  await refresh();
});
$("#md-close").onclick = $("#md-cancel").onclick = () => $("#md-editor").close();
$("#md-save").onclick = safe(async () => {
  const text = $("#md-text").value;
  if (mdOpen === "instructions") await api("/api/instructions", { text });
  else await api("/api/memory", { scope: mdOpen, text });
  $("#md-editor").close();
  await refresh();
  toast(`${MD[mdOpen].title} saved`);
});
$("#md-text").addEventListener("keydown", (e) => {
  if (e.key === "s" && e.ctrlKey) {
    e.preventDefault();
    $("#md-save").click();
  }
});
$("#md-load").onclick = () => $("#md-file").click();
$("#md-file").onchange = safe(async (e) => {
  const [file] = e.target.files;
  if (file) $("#md-text").value = await file.text();
  e.target.value = "";
  mdCount();
  if (file) toast("Loaded: press Save to use it");
});
// One section at a time, or the rows of all of them that have what is written in the search
let page = "general";
function showSettings() {
  const words = $("#settings-search").value.trim().toLowerCase().split(/\s+/).filter(Boolean), body = $("#settings-body");
  body.classList.toggle("looking", words.length > 0);
  let any = false;
  for (const section of body.querySelectorAll("section")) {
    let found = false;
    for (const row of section.querySelectorAll(".setting, .toggle, .custom")) {
      const wanted = words.every((word) => row.textContent.toLowerCase().includes(word));
      row.classList.toggle("unwanted", words.length > 0 && !wanted);
      found ||= wanted && !row.closest("[hidden]:not(section)");
    }
    section.classList.toggle("found", found);
    section.hidden = words.length ? !found : section.dataset.page !== page;
    any ||= found;
  }
  $("#settings-none").hidden = !words.length || any;
  for (const button of document.querySelectorAll("[data-go]")) button.classList.toggle("on", !words.length && button.dataset.go === page);
}
for (const button of document.querySelectorAll("[data-go]")) button.onclick = () => {
  page = button.dataset.go;
  $("#settings-search").value = "";
  showSettings();
  $("#settings-body").scrollTop = 0;
};
$("#settings-search").oninput = showSettings;
$("#call-voice-on").onclick = () => voiceCall("", { enabled: true });
showSettings();
$("#open-settings").onclick = safe(async () => {
  $("#settings").showModal();
  await refresh();  // Argos, or an editor, may have changed the memory
});
$("#settings-close").onclick = () => $("#settings").close();
$("#make-shortcut").onclick = safe(async () => toast("Shortcut created: " + (await api("/api/system/shortcut", {})).path));
$("#open-folder").onclick = safe(() => api("/api/system/folder", {}));
let closed = false;
$("#quit").onclick = safe(async () => {
  $("#settings").close();
  if (!(await ask("Quit Argos", "The agent, the camera and the image model will stop.", "Quit"))) return;
  closed = true;
  await api("/api/system/quit", {});
  window.close();
  goodbye("Argos has quit. You can close this window.");
});
function goodbye(text) {
  document.body.replaceChildren(el("div", { class: "goodbye", text }));
}

// -- logs --------------------------------------------------------------------
let logSource = "app", logOffset = -1, logTimer = 0;
async function readLog() {
  clearTimeout(logTimer);
  if ($("#logs").hidden) return;
  const source = logSource;
  try {
    const data = await api(`/api/logs?source=${source}&after=${logOffset}`);
    if (source === logSource && data.text) {
      const view = $("#log-text");
      const follow = view.scrollHeight - view.scrollTop - view.clientHeight < 40;
      view.textContent = (view.textContent + data.text).slice(-120000);
      if (follow) view.scrollTop = view.scrollHeight;
    }
    if (source === logSource) logOffset = data.offset;
  } catch { /* the server is gone: keep what is on screen */ }
  logTimer = setTimeout(readLog, 1000);
}
function showLog(source) {
  logSource = source;
  logOffset = -1;
  $("#log-text").textContent = "";
  for (const tab of document.querySelectorAll("[data-source]")) tab.setAttribute("aria-selected", tab.dataset.source === source);
  readLog();
}
$("#open-logs").onclick = () => {
  $("#logs").hidden = !$("#logs").hidden;
  $("#log-alert").hidden = true;
  if (!$("#logs").hidden) showLog(logSource);
};
$("#logs-close").onclick = () => ($("#logs").hidden = true);
for (const tab of document.querySelectorAll("[data-source]")) tab.onclick = () => showLog(tab.dataset.source);
$("#logs-copy").onclick = safe(async () => {
  await navigator.clipboard.writeText($("#log-text").textContent);
  toast("Log copied");
});
$("#logs-terminal").onclick = safe(() => api("/api/system/terminal", {}));

function report(message) {
  $("#log-alert").hidden = false;
  api("/api/log-client", { message }).catch(() => {});
}
addEventListener("error", (e) => report(`${e.message} (${e.filename}:${e.lineno})`));
addEventListener("unhandledrejection", (e) => report(String(e.reason)));

// Tells the server a window is open; it closes itself when the last one goes away
async function presence() {
  let failures = 0;
  while (!closed && failures < 5) {
    try {
      const response = await fetch("/api/presence", { headers: { "X-Argos-Token": token } });
      if (!response.ok) break;
      const reader = response.body.getReader();
      while (!(await reader.read()).done) failures = 0;
    } catch { /* retried below */ }
    failures++;
    await new Promise((r) => setTimeout(r, 1000));
  }
  if (!closed) goodbye("Argos is not running. Open it again from its shortcut or argos.bat.");
}

// -- voice ---------------------------------------------------------------------
const TURNS = { listening: "Listening", thinking: "Working", speaking: "Argos", asking: "Yes or no?" };
const LANGUAGES = ["", "en", "es", "fr", "de", "it", "pt", "nl", "pl", "ru", "uk", "cs", "sk", "ro", "hu", "bg", "hr", "sl",
  "da", "sv", "fi", "et", "lv", "lt", "el", "tr", "ar", "hi", "id", "vi", "ko", "ja"];
let voiceNow = { turn: "off" }, barGoes = 0;
const voiceCall = (path, body = {}) => safe(async () => {
  try { renderVoice(await api("/api/voice" + path, body)); } catch (error) { await refresh(); throw error; }
})();
function options(select, pairs) {
  select.replaceChildren(...pairs.map(([value, text]) => el("option", { value, text })));
}
function renderVoice(voice) {
  const { settings, models } = voice, on = voice.turn !== "off", names = new Intl.DisplayNames(["en"], { type: "language" });
  $("#voice-on").checked = on;
  $("#voice-options").hidden = !on;
  $("#voice-about").textContent = voice.installed ? "Everything is recognized and spoken on this PC, without the GPU"
    : "Missing package. Run: uv pip install sherpa-onnx";
  $("#voice-get").hidden = !models.missing;
  $("#voice-progress").textContent = models.running
    ? `${Math.round(models.done / 1e6)} of ${Math.round(models.total / 1e6)} MB`
    : models.error || `${Math.round(models.total / 1e6)} MB, only once`;
  $("#voice-download").textContent = models.running ? "Stop" : "Download";
  const system = [["", "The one in Windows"]], pick = (list) => [...system, ...list.filter(Boolean).map((n) => [n, n])];
  options($("[data-voice=microphone]"), pick(voice.microphones));
  options($("[data-voice=speaker]"), pick(voice.speakers));
  options($("[data-voice=call_device]"), [["", "Found by itself"], ...voice.speakers.filter(Boolean).map((n) => [n, n])]);
  options($("[data-voice=voice]"), Array.from({ length: voice.voices }, (_, i) => [i, `Voice ${i + 1}`]));
  options($("[data-voice=language]"), LANGUAGES.map((c) => [c, c ? names.of(c) : "The one in Windows"]));
  for (const field of document.querySelectorAll("[data-voice]")) {
    if (field.type === "checkbox") field.checked = settings[field.dataset.voice];
    else if (document.activeElement !== field || field.tagName === "SELECT") field.value = settings[field.dataset.voice];
  }
  $("#voice-shortcut").textContent = voice.shortcut_error || "Tap it to be heard once, hold it to talk";
  $("#voice-forget").hidden = !voice.known;
  $("#call-voice-off").hidden = on;
  $("#call-choice").hidden = !on;
  $("#call-options").hidden = settings.calls === "off";
  $("#call-line").textContent = `${voice.line?.text || ""}. Argos connects them by itself during the call: in Discord and WhatsApp leave the microphone and the speaker on their default ones`;
  $("#call-line").classList.toggle("bad", !voice.line?.ok);
  $("#call-voice").hidden = !voice.own_voice;
  $("#reminders").hidden = !voice.reminders.length;
  $("#reminder-list").replaceChildren(...voice.reminders.map((item) => el("li", {},
    el("span", { text: `${new Date(item.at * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}  ${item.text || "Timer"}` }),
    el("button", { type: "button", class: "icon-button", title: "Remove", onclick: safe(async () => {
      await api("/api/reminders/remove", { id: item.id });
      await refresh();
    }) }, icon("x")))));
  voiceLive(voice);
}
function voiceLive(now) {
  const before = voiceNow;
  voiceNow = now;
  const reactivity = (state?.app.reactivity ?? 40) / 100;
  Core.voice(now.turn, now.level, reactivity);
  Stage.voice(now.turn, now.level, now.form, reactivity, now.shape, now.tint);
  $("#mic").classList.toggle("on", now.turn === "listening");
  $("#mic").classList.toggle("off", now.turn === "off" || now.turn === "loading");
  const words = now.turn === "speaking" || now.turn === "asking" ? now.said : now.turn === "listening" ? now.partial : now.last;
  const title = now.dictating ? "Dictating" : TURNS[now.turn] || "";
  const shown = now.turn in TURNS && (now.turn !== "thinking" || now.last);
  // It waits before it goes: between one turn and the next the chat must not jump
  clearTimeout(barGoes);
  if (shown) {
    $("#voice-bar").hidden = false;
    $("#voice-turn").textContent = title;
    $("#voice-text").textContent = now.error || words || "";
  } else barGoes = setTimeout(() => ($("#voice-bar").hidden = true), 1200);
  const { call } = now;
  $("#call-bar").hidden = !call;
  if (call) {
    $("#call-title").textContent = call.state === "ringing" ? `${call.app} call` : `On a ${call.app} call`;
    $("#call-text").textContent = call.text;
    for (const button of document.querySelectorAll("#call-bar [data-call]"))
      button.hidden = ["answer", "ignore"].includes(button.dataset.call) !== (call.state === "ringing");
  }
  $("#toggle-voice").classList.toggle("on", !!now.conversation);
  $("#toggle-voice span").textContent = now.conversation ? "Voice on" : "Voice";
  $("#voice-mode-switch").textContent = now.conversation ? "Turn off voice mode" : "Turn on voice mode";
  $("#figure-turn").textContent = now.conversation ? title || (now.turn === "waiting" ? 'Say "Argos"' : "Getting ready") : "Voice mode is off";
  $("#figure-text").textContent = now.conversation && title ? words || "" : "";
  $("#figure-text").classList.toggle("long", (words || "").length > 150);
  $("#voice-hush").hidden = now.turn !== "speaking";
  $("#voice-stop").hidden = !["speaking", "thinking"].includes(now.turn);
  $("#voice-dictate").textContent = now.dictating ? "Stop" : "Start";
  $("#voice-enrolling").textContent = now.enrolling ? `Listening: ${now.enrolling[0]} of ${now.enrolling[1]}`
    : "Say four normal sentences, one after another";
  $("#voice-enroll").textContent = now.enrolling ? "Cancel" : "Teach";
  if (now.error && now.error !== before.error) toast(now.error, true);
  if (before.enrolling && !now.enrolling) refresh().catch(() => {});
}
for (const field of document.querySelectorAll("[data-voice]")) {
  field.onchange = () => voiceCall("", { [field.dataset.voice]: field.type === "checkbox" ? field.checked : field.value });
}
$("#voice-on").onchange = (e) => voiceCall("", { enabled: e.target.checked });
for (const button of document.querySelectorAll("[data-call]")) button.onclick = () => voiceCall("/call", { do: button.dataset.call });
$("#voice-test").onclick = () => voiceCall("/test");
$("#voice-hush").onclick = () => voiceCall("/hush");
$("#voice-stop").onclick = () => voiceCall("/stop");
$("#voice-enroll").onclick = () => voiceCall("/enroll", { on: !voiceNow.enrolling });
$("#voice-forget").onclick = () => voiceCall("/forget");
$("#voice-dictate").onclick = () => voiceCall("/dictate", { on: !voiceNow.dictating });
$("#voice-download").onclick = async () => {
  const stop = $("#voice-download").textContent === "Stop";
  await voiceCall(stop ? "/cancel" : "/download");
  const follow = async () => {
    const voice = await api("/api/voice").catch(() => null);
    if (voice) renderVoice(voice);
    if (voice?.models.running) setTimeout(follow, 1000);
  };
  if (!stop) follow();
};
// A click is heard once; held down, until it is released
let micDown = 0;
$("#mic").addEventListener("pointerdown", (e) => {
  if (voiceNow.turn === "off") return toast("Turn on the voice in Settings", true);
  e.currentTarget.setPointerCapture(e.pointerId);
  micDown = setTimeout(() => { micDown = -1; voiceCall("/talk", { on: true }); }, 300);
});
$("#mic").addEventListener("pointerup", () => {
  if (!micDown) return;
  if (micDown === -1) voiceCall("/talk", { on: false });
  else { clearTimeout(micDown); voiceCall("/listen"); }
  micDown = 0;
});
$("#mic").addEventListener("click", (e) => e.detail === 0 && voiceNow.turn !== "off" && voiceCall("/listen")); // keyboard
async function followVoice() {
  while (!closed) {
    try {
      // A hidden tab lets go: the browser allows six connections in all, and the one in use needs them
      while (document.hidden) await new Promise((r) => document.addEventListener("visibilitychange", r, { once: true }));
      const hidden = new AbortController();
      document.addEventListener("visibilitychange", () => hidden.abort(), { once: true });
      const response = await fetch("/api/voice/watch", { headers: { "X-Argos-Token": token }, signal: hidden.signal });
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      for (let rest = "", part; !(part = await reader.read()).done;) {
        const lines = (rest + part.value).split("\n");
        rest = lines.pop();
        const last = lines.filter(Boolean).pop(); // only the latest matters
        if (last) voiceLive(JSON.parse(last));
      }
    } catch { /* retried below */ }
    if (!document.hidden) await new Promise((r) => setTimeout(r, 1500));
  }
}
// Voice mode takes the place of the chat; leaving it does not stop it listening
function voiceMode(open) {
  $("#voice-mode").hidden = !open;
  document.querySelector("main").classList.toggle("talking", open);
  if (open) Stage.greet();
}
$("#toggle-voice").onclick = () => {
  const open = $("#voice-mode").hidden;
  voiceMode(open);
  if (open && !voiceNow.conversation) voiceCall("/conversation", { on: true });
};
$("#voice-back").onclick = () => voiceMode(false);
$("#voice-mode-switch").onclick = () => {
  if (voiceNow.conversation) voiceMode(false);
  voiceCall("/conversation", { on: !voiceNow.conversation });
};
$("#stage").onclick = () => Stage.greet();
document.addEventListener("keydown", (e) => e.key === "Escape" && !$("#voice-mode").hidden && voiceMode(false));

// -- system --------------------------------------------------------------------
const minutes = {}; // the last readings of each part, one a second
const level = (value, busy, much) => (value >= much ? "var(--bad)" : value >= busy ? "var(--accent)" : "var(--ok)");
function svg(tag, attributes, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  node.append(...children);
  return node;
}
// -- n8n workflow -------------------------------------------------------------
const NODE = { width: 190, height: 64 };
let flow = null, flowBuilding = false, flowChosen = "", flowView = null, flowMoved = false, flowHeld = null;
const flowSeen = new Set();

async function loadFlow() {
  flow = (await api("/api/n8n/flow").catch(() => ({}))).flow || null;
  if (!flow?.nodes.some((n) => n.name === flowChosen)) flowChosen = "";
  renderFlow();
}

function flowBusy(value) {
  if (flowBuilding === value) return;
  flowBuilding = value;
  renderFlow();
}

function flowFit() {
  const box = $("#flow-canvas").getBoundingClientRect();
  if (!flow || !box.width) return;
  const xs = flow.nodes.map((n) => n.x), ys = flow.nodes.map((n) => n.y);
  const left = Math.min(...xs) - 40, top = Math.min(...ys) - 40;
  const width = Math.max(...xs) + NODE.width + 40 - left, height = Math.max(...ys) + NODE.height + 40 - top;
  const zoom = Math.min(box.width / width, box.height / height, 1.2);
  flowView = { zoom, x: (box.width - width * zoom) / 2 - left * zoom, y: (box.height - height * zoom) / 2 - top * zoom };
  flowMoved = false;
}

function placeFlow() {
  if (flowView) $("#flow-canvas g")?.setAttribute("transform", `translate(${flowView.x} ${flowView.y}) scale(${flowView.zoom})`);
}

// A drawing takes the whole page, and the whole screen too if the browser lets it
const shrink = () => {
  document.querySelector("aside.whole")?.classList.remove("whole");
  if (document.fullscreenElement === document.documentElement) document.exitFullscreen();
};
document.querySelectorAll(".widen").forEach((button) => (button.onclick = () => {
  const panel = button.closest("aside");
  if (panel.classList.contains("whole")) return shrink();
  panel.classList.add("whole");
  document.documentElement.requestFullscreen().catch(() => {});
}));
document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement) shrink(); });
document.addEventListener("keydown", (event) => { if (event.key === "Escape") shrink(); });

const shorten = (text, limit) => text.length > limit ? text.slice(0, limit - 1) + "…" : text;

function renderFlow() {
  const pill = $("#flow-pill"), panel = $("#flow");
  pill.hidden = !flow && !flowBuilding;
  pill.classList.toggle("busy", flowBuilding);
  pill.lastChild.textContent = (flowBuilding ? "Creating in n8n" : "n8n workflow")
    + (flow ? ` · ${flow.name} · ${flow.nodes.length} node${flow.nodes.length > 1 ? "s" : ""}` : "…");
  if (panel.hidden) return;
  $("#flow-name").textContent = flow ? flow.name : "n8n workflow";
  $("#flow-state").textContent = flowBuilding ? "Creating…" : !flow ? "" : flow.saved ? "Saved in n8n" : "Draft";
  const canvas = $("#flow-canvas"), about = $("#flow-node");
  $("#flow-text").placeholder = flowChosen ? `Suggest a change to “${flowChosen}”` : "Suggest a change, or pick a node first";
  if (!flow) {
    canvas.replaceChildren();
    about.hidden = true;
    return;
  }
  const at = Object.fromEntries(flow.nodes.map((n) => [n.name, n]));
  if (flowHeld && at[flowHeld.name]) Object.assign(at[flowHeld.name], { x: flowHeld.x, y: flowHeld.y });
  const drawing = svg("g", {});
  for (const wire of flow.wires) {
    const from = at[wire.from], to = at[wire.to];
    let a, b, line;
    if (wire.ai) {
      a = [from.x + NODE.width / 2, from.y];
      b = [to.x + NODE.width / 2, to.y + NODE.height];
      const bend = Math.max(Math.abs(a[1] - b[1]) / 2, 30);
      line = `M${a} C${a[0]},${a[1] - bend} ${b[0]},${b[1] + bend} ${b}`;
    } else {
      const outputs = Math.max(...flow.wires.filter((w) => !w.ai && w.from === wire.from).map((w) => w.output)) + 1;
      a = [from.x + NODE.width, from.y + NODE.height * (wire.output + 1) / (outputs + 1)];
      b = [to.x, to.y + NODE.height / 2];
      const bend = Math.max(Math.abs(b[0] - a[0]) / 2, 40);
      line = `M${a} C${a[0] + bend},${a[1]} ${b[0] - bend},${b[1]} ${b}`;
    }
    drawing.append(svg("path", { class: "wire" + (wire.ai ? " ai" : ""), d: line }));
    if (wire.label) {
      const text = svg("text", wire.ai ? { class: "small", "text-anchor": "middle", x: a[0], y: a[1] - 8 }
        : { class: "small", x: a[0] + 8, y: a[1] - 6 });
      text.textContent = wire.label;
      drawing.append(text);
    }
  }
  for (const node of flow.nodes) {
    const key = `${flow.name}\n${node.name}`;
    const classes = ["node", node.trigger && "trigger", node.disabled && "off", node.fresh && flowBuilding && "fresh",
      node.run && (node.run.ok ? "good" : "bad"), node.name === flowChosen && "chosen", !flowSeen.has(key) && "new"];
    flowSeen.add(key);
    const title = svg("text", { x: 12, y: 27 }), kind = svg("text", { class: "small", x: 12, y: 48 }), tip = svg("title", {});
    title.textContent = shorten(node.name, 19);
    kind.textContent = shorten(node.run ? (node.run.ok ? `${node.run.items} item(s)` : "Failed") : node.kind.split(".").pop(), 22);
    tip.textContent = node.name;
    const group = svg("g", { class: classes.filter(Boolean).join(" "), transform: `translate(${node.x} ${node.y})` },
      svg("rect", { width: NODE.width, height: NODE.height, rx: 10 }), title, kind, tip);
    group.dataset.node = node.name;
    drawing.append(group);
  }
  canvas.replaceChildren(svg("svg", {}, drawing));
  if (!flowMoved) flowFit();
  placeFlow();
  const chosen = at[flowChosen];
  about.hidden = !chosen;
  if (chosen) about.replaceChildren(el("strong", { text: chosen.name }), ` ${chosen.kind}`,
    ...(chosen.run?.error ? [el("div", { class: "error", text: chosen.run.error })] : []),
    el("pre", { text: chosen.parameters }));
}

{
  const canvas = $("#flow-canvas");
  let drag = null;
  canvas.addEventListener("pointerdown", (event) => {
    drag = { x: event.clientX, y: event.clientY, moved: false, node: event.target.closest(".node")?.dataset.node || "" };
    canvas.setPointerCapture(event.pointerId);
  });
  canvas.addEventListener("pointermove", (event) => {
    if (!drag || !flowView) return;
    const x = event.clientX - drag.x, y = event.clientY - drag.y;
    if (!drag.moved && Math.hypot(x, y) < 4) return;
    const node = flow?.nodes.find((n) => n.name === drag.node);
    Object.assign(drag, { x: event.clientX, y: event.clientY, moved: true });
    flowMoved = true;
    if (node) {
      flowHeld = { name: node.name, x: node.x + x / flowView.zoom, y: node.y + y / flowView.zoom };
      renderFlow();
      return;
    }
    flowView.x += x;
    flowView.y += y;
    placeFlow();
  });
  canvas.addEventListener("pointerup", () => {
    if (drag && !drag.moved) {
      flowChosen = drag.node === flowChosen ? "" : drag.node;
      renderFlow();
      if (flowChosen) $("#flow-text").focus();
    }
    if (flowHeld) {
      const held = flowHeld;
      safe(async () => {
        const answer = await api("/api/n8n/move", held);
        if (flowHeld) return; // already dragging another
        flow = answer.flow;
        renderFlow();
      })();
    }
    drag = flowHeld = null;
  });
  canvas.addEventListener("pointercancel", () => (drag = flowHeld = null));
  canvas.addEventListener("wheel", (event) => {
    if (!flowView) return;
    event.preventDefault();
    const box = canvas.getBoundingClientRect(), x = event.clientX - box.left, y = event.clientY - box.top;
    const zoom = Math.min(Math.max(flowView.zoom * Math.exp(-event.deltaY / 600), 0.15), 2.5), part = zoom / flowView.zoom;
    flowView = { zoom, x: x - (x - flowView.x) * part, y: y - (y - flowView.y) * part };
    flowMoved = true;
    placeFlow();
  }, { passive: false });
  new ResizeObserver(() => { if (!flowMoved) { flowFit(); placeFlow(); } }).observe(canvas);
  $("#flow-pill").onclick = () => { $("#flow").hidden = !$("#flow").hidden; renderFlow(); };
  $("#close-flow").onclick = () => { shrink(); $("#flow").hidden = true; };
  $("#flow-fit").onclick = () => { flowFit(); placeFlow(); };
  $("#flow-open").onclick = safe(() => api("/api/n8n/open", {}));
  $("#flow-text").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      $("#flow-ask").requestSubmit();
    }
  });
  $("#flow-ask").onsubmit = (event) => {
    event.preventDefault();
    const words = $("#flow-text").value.trim();
    if (!words) return;
    $("#flow-text").value = "";
    const where = flow ? `In the n8n workflow "${flow.name}"${flowChosen ? `, node "${flowChosen}"` : ""}: ` : "";
    deliver([where + words, [], []]);
  };
}

// -- project map --------------------------------------------------------------
const CARD = { width: 210, height: 40 };
let map = null, mapFile = "", mapView = null, mapMoved = false, mapLast = "", mapTimer = 0;
const mapPlaces = {}; // where the user has dragged each file, in each drawing

async function loadMap() {
  const wanted = mapFile;
  const found = await api(`/api/map?file=${encodeURIComponent(wanted)}`).catch((error) => ({ error: error.message }));
  if ($("#map").hidden || wanted !== mapFile) return;
  const text = JSON.stringify(found);
  if (text === mapLast) return;
  mapLast = text;
  map = found.map || null;
  map?.nodes.forEach((n) => Object.assign(n, mapPlaces[`${map.focus || ""}\n${n.path}`]));
  renderMap(found.error);
}

function showMap(file) {
  mapFile = file;
  mapMoved = false;
  loadMap();
}

function mapFit() {
  const box = $("#map-canvas").getBoundingClientRect();
  if (!map?.nodes.length || !box.width) return;
  const half = (n) => (map.focus ? [CARD.width / 2, CARD.height / 2] : [n.size, n.size]);
  const left = Math.min(...map.nodes.map((n) => n.x - half(n)[0])) - 30, top = Math.min(...map.nodes.map((n) => n.y - half(n)[1])) - 40;
  const width = Math.max(...map.nodes.map((n) => n.x + half(n)[0])) + 30 - left, height = Math.max(...map.nodes.map((n) => n.y + half(n)[1])) + 30 - top;
  const zoom = Math.min(box.width / width, box.height / height, 1.3);
  mapView = { zoom, x: (box.width - width * zoom) / 2 - left * zoom, y: (box.height - height * zoom) / 2 - top * zoom };
}

function placeMap() {
  if (mapView) $("#map-canvas g")?.setAttribute("transform", `translate(${mapView.x} ${mapView.y}) scale(${mapView.zoom})`);
}

function mapLine(from, to) {
  const a = map.nodes[from], b = map.nodes[to];
  if (!map.focus) return `M${a.x},${a.y} L${b.x},${b.y}`;
  if (a.side === 3) return `M${a.x},${a.y - CARD.height / 2} L${b.x},${b.y + CARD.height / 2}`;
  // The one that uses is to the right of what it uses
  const x = a.x - CARD.width / 2, end = b.x + CARD.width / 2, bend = Math.abs(x - end) / 2;
  return `M${x},${a.y} C${x - bend},${a.y} ${end + bend},${b.y} ${end},${b.y}`;
}

function moveFile(path, x, y) {
  const index = map.nodes.findIndex((n) => n.path === path), node = map.nodes[index];
  if (!node) return;
  Object.assign(node, { x: node.x + x, y: node.y + y });
  mapPlaces[`${map.focus || ""}\n${path}`] = { x: node.x, y: node.y };
  $(`#map-canvas .file[data-index="${index}"]`).setAttribute("transform", `translate(${node.x} ${node.y})`);
  document.querySelectorAll("#map-canvas .link").forEach((line) => {
    const ends = line.dataset.ends.split(" ").map(Number);
    if (ends.includes(index)) line.setAttribute("d", mapLine(...ends));
  });
}

async function checkMap(on) {
  await api("/api/map/check", { on }).catch((error) => toast(error.message, true));
  loadMap();
}

function renderMap(error) {
  const compiler = map?.compiler;
  $("#map-offer").hidden = !compiler?.offer.length;
  if (compiler?.offer.length) $("#map-offer b").textContent = `Check the links with a compiler too (${compiler.offer.join(", ")})?`;
  $("#map-check").hidden = !compiler || compiler.offer.length > 0;
  $("#map-check input").checked = !!compiler?.on;
  $("#map-check span").textContent = $("#map-check span").title = "Compiler check" + (compiler?.note ? ": " + compiler.note : "");
  const canvas = $("#map-canvas"), about = $("#map-about");
  $("#map-whole").hidden = !mapFile;
  $("#map-text").placeholder = map?.focus ? `Ask or change something about “${map.focus.split("/").pop()}”` : "Ask about the project, or pick a file first";
  about.hidden = !map?.text;
  about.textContent = map?.text || "";
  if (!map?.nodes.length) {
    canvas.replaceChildren(el("p", { text: error || "Nothing to draw here" }));
    return;
  }
  const drawing = svg("g", {}), tone = (n) => `hsl(${(209 + n.group * 222.5) % 360} 62% 74%)`;
  if (!map.focus) $("#map-files").replaceChildren(...map.nodes.map((n) => el("option", { value: n.path })));
  map.lines.forEach(([from, to, how]) => {
    const drawn = svg("path", { class: "link" + (how === "code" ? "" : " soft"), d: mapLine(from, to) });
    drawn.dataset.ends = `${from} ${to}`;
    drawing.append(drawn);
  });
  map.nodes.forEach((node, index) => {
    const tip = svg("title", {}), label = svg("text", map.focus ? { x: -95, y: -3 } : { y: node.size + 12, "text-anchor": "middle" });
    tip.textContent = node.path + (node.detail ? `\n${node.detail}` : "");
    label.textContent = shorten(node.label, 28);
    const parts = map.focus ? [svg("rect", { x: -CARD.width / 2, y: -CARD.height / 2, width: CARD.width, height: CARD.height, rx: 8, stroke: tone(node) })]
      : [svg("circle", { r: node.size, fill: tone(node) })];
    if (map.focus) {
      const detail = svg("text", { class: "small", x: -95, y: 12 });
      detail.textContent = shorten(node.detail || node.path.split("/").slice(0, -1).join("/"), 38);
      parts.push(detail);
    }
    // Only the names that matter, or the drawing is a stain; the rest are in their tips
    if (map.focus || node.size > 13 || map.nodes.length < 40) parts.push(label);
    const group = svg("g", { class: "file" + (map.focus && node.side === 0 ? " middle" : ""), transform: `translate(${node.x} ${node.y})` }, ...parts, tip);
    group.dataset.path = node.path;
    group.dataset.index = index;
    drawing.append(group);
  });
  canvas.replaceChildren(svg("svg", {}, drawing));
  if (!mapMoved) mapFit();
  placeMap();
}

{
  const canvas = $("#map-canvas");
  let drag = null;
  canvas.addEventListener("pointerdown", (event) => {
    drag = { x: event.clientX, y: event.clientY, moved: false, path: event.target.closest(".file")?.dataset.path || "" };
    canvas.setPointerCapture(event.pointerId);
  });
  canvas.addEventListener("pointermove", (event) => {
    if (!drag || !mapView) return;
    const x = event.clientX - drag.x, y = event.clientY - drag.y;
    if (!drag.moved && Math.hypot(x, y) < 4) return;
    Object.assign(drag, { x: event.clientX, y: event.clientY, moved: true });
    mapMoved = true;
    if (drag.path) return moveFile(drag.path, x / mapView.zoom, y / mapView.zoom);
    mapView.x += x;
    mapView.y += y;
    placeMap();
  });
  canvas.addEventListener("pointerup", () => {
    if (drag && !drag.moved && drag.path) showMap(drag.path);
    drag = null;
  });
  canvas.addEventListener("pointercancel", () => (drag = null));
  canvas.addEventListener("pointerover", (event) => {
    const drawn = $("#map-canvas svg"), index = event.target.closest?.(".file")?.dataset.index;
    if (!drawn || drag) return;
    drawn.classList.toggle("hover", index !== undefined && !map?.focus);
    const near = new Set([index]);
    drawn.querySelectorAll(".link").forEach((line) => {
      const ends = line.dataset.ends.split(" "), lit = ends.includes(index);
      line.classList.toggle("near", lit);
      if (lit) ends.forEach((end) => near.add(end));
    });
    drawn.querySelectorAll(".file").forEach((file) => file.classList.toggle("near", near.has(file.dataset.index)));
  });
  canvas.addEventListener("wheel", (event) => {
    if (!mapView) return;
    event.preventDefault();
    const box = canvas.getBoundingClientRect(), x = event.clientX - box.left, y = event.clientY - box.top;
    const zoom = Math.min(Math.max(mapView.zoom * Math.exp(-event.deltaY / 600), 0.05), 4), part = zoom / mapView.zoom;
    mapView = { zoom, x: x - (x - mapView.x) * part, y: y - (y - mapView.y) * part };
    mapMoved = true;
    placeMap();
  }, { passive: false });
  new ResizeObserver(() => { if (!mapMoved) { mapFit(); placeMap(); } }).observe(canvas);
  $("#toggle-map").onclick = () => {
    const panel = $("#map");
    panel.hidden = !panel.hidden;
    clearInterval(mapTimer);
    if (panel.hidden) return;
    mapLast = "";
    loadMap();
    // It follows the files as they change
    mapTimer = setInterval(() => { if (!document.hidden) loadMap(); }, 2000);
  };
  $("#close-map").onclick = () => { shrink(); $("#map").hidden = true; clearInterval(mapTimer); };
  $("#map-whole").onclick = () => showMap("");
  $("#map-offer .primary").onclick = () => checkMap(true);
  $("#map-offer .ghost").onclick = () => checkMap(false);
  $("#map-check input").onchange = (event) => checkMap(event.target.checked);
  $("#map-fit").onclick = () => { mapMoved = false; mapFit(); placeMap(); };
  $("#map-find").onsubmit = (event) => {
    event.preventDefault();
    if ($("#map-file").value.trim()) showMap($("#map-file").value.trim());
    $("#map-file").value = "";
  };
  $("#map-text").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      $("#map-ask").requestSubmit();
    }
  });
  $("#map-ask").onsubmit = (event) => {
    event.preventDefault();
    const words = $("#map-text").value.trim();
    if (!words) return;
    $("#map-text").value = "";
    shrink(); // the answer is in the chat
    deliver([(map?.focus ? `About the file ${map.focus}: ` : "") + words, [], []]);
  };
}

const facts = (pairs) => pairs.filter(([, value]) => value != null).map(([what, value, color]) =>
  el("p", { text: what }, Object.assign(el("b", {}, value), color ? { style: `color:${color}` } : {})));
function meterCard(title, name, used, pairs) {
  const past = (minutes[title + name] ||= []), color = used == null ? "var(--dim)" : level(used, 70, 92);
  past.push(used || 0);
  if (past.length > 60) past.shift();
  const arc = (part, stroke) => svg("circle", { cx: 29, cy: 29, r: 25, stroke, "stroke-width": 4.5, pathLength: 100,
    "stroke-dasharray": `${part * 75} 100`, transform: "rotate(135 29 29)" });
  const points = past.map((v, n) => `${((60 - past.length + n) / 59) * 100},${17 - (v / 100) * 16}`).join(" ");
  return el("section", { class: "meter-card" }, el("header", {},
    svg("svg", { class: "gauge", viewBox: "0 0 58 58" }, arc(1, "var(--line-strong)"), ...(used > 0.5 ? [arc(used / 100, color)] : []),
      svg("text", { x: 29, y: 29 }, used == null ? "–" : `${Math.round(used)}%`)),
    el("strong", { text: title }), el("span", { text: name, title: name }),
    svg("svg", { class: "minute", viewBox: "0 0 100 18", preserveAspectRatio: "none" },
      svg("polyline", { points, stroke: color, "stroke-width": 1.3, "vector-effect": "non-scaling-stroke" }))), ...facts(pairs));
}
function renderSystem({ cpu, gpus, memory, disk }) {
  const gb = (bytes) => bytes / 2 ** 30, heat = (c) => (c == null ? [null] : [`${c} °C`, level(c, 75, 88)]);
  const profile = state.config.profiles.find((p) => p.name === state.config.active) || {};
  const host = (profile.url || "").split("://").pop().split(/[/:]/)[0];
  const here = profile.type === "llama" || ["", "localhost", "127.0.0.1"].includes(host);
  const unread = cpu.heat === "ask" ? el("button", { class: "link", text: "Show", title: "Windows will ask for permission: only administrators can read it",
    onclick: () => api("/api/system/temperature", {}).catch(() => {}) }) : cpu.heat === "waiting" ? "waiting for Windows…" : "not readable here";
  $("#system-cards").replaceChildren(
    meterCard("CPU", cpu.name, cpu.use, [["Temperature", ...(cpu.temperature == null ? [unread] : heat(cpu.temperature))],
      ["Speed", cpu.speed && `${cpu.speed.toFixed(1)} GHz`], ["Threads", cpu.threads]]),
    ...gpus.map((gpu) => meterCard("GPU", gpu.name, gpu.use, [["Temperature", ...heat(gpu.temperature)],
      ["Memory", gpu.memory_total && `${gb(gpu.memory_used).toFixed(1)} of ${gb(gpu.memory_total).toFixed(1)} GB`, level((gpu.memory_used / gpu.memory_total) * 100, 80, 95)],
      ["Power", gpu.power != null ? `${gpu.power} W` : null]])),
    meterCard("RAM", `${gb(memory.used).toFixed(1)} of ${gb(memory.total).toFixed(1)} GB`, (memory.used / memory.total) * 100,
      [["Free", `${gb(memory.total - memory.used).toFixed(1)} GB`], ["Disk free", `${Math.round(gb(disk.total - disk.used))} GB`]]),
    el("section", { class: "meter-card" }, el("strong", { text: "Model" }), el("div", { text: profile.model || profile.name || "" }),
      ...facts([["Runs on", here ? "this PC" : host], ["Context", $("#meter").hidden ? null : $("#usage").textContent],
        ["Speed", /^\d/.test($("#speed").textContent) ? $("#speed").textContent : null], ["In memory", (state.loaded || []).join(", ") || "nothing"]])));
}
async function followSystem() {
  while (!closed && !$("#system").hidden) { // nothing is measured while the panel is closed
    if (!document.hidden) await api("/api/system").then(renderSystem).catch(() => {});
    await new Promise((r) => setTimeout(r, 1000));
  }
}
$("#toggle-system").onclick = () => {
  $("#system").hidden = !$("#system").hidden;
  if (!$("#system").hidden) followSystem();
};
$("#close-system").onclick = () => ($("#system").hidden = true);
// -- the mailbox of calls -----------------------------------------------------
function showUnread(count) {
  $("#unread").textContent = count;
  $("#unread").hidden = !count;
}
const fresh = new Set(); // new ones since it was opened: they stay marked although they are read already
function keptCall(call) {
  const minutes = `${Math.floor(call.seconds / 60)}:${String(call.seconds % 60).padStart(2, "0")}`;
  const when = new Date(call.at * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" });
  const card = el("section", { class: "kept-call" + (fresh.has(call.id) ? " new" : "") },
    el("header", {}, el("strong", { text: call.app }), el("span", { text: `${when} · ${minutes}` }),
      el("button", { class: "icon-button", title: "Delete call", onclick: safe(async () => {
        if (!(await ask("Delete call", "Its summary and what was said will be deleted for good.", "Delete"))) return;
        await api("/api/calls/delete", { id: call.id });
        await loadInbox();
      }) }, icon("x"))),
    el("p", { text: call.summary }));
  if (call.messages.length) card.append(el("details", {}, el("summary", { text: "What was said" }),
    ...call.messages.map((m) => el("p", { class: m.role === "user" ? "caller" : "" }, el("b", { text: m.role === "user" ? "Caller" : "Argos" }), m.content))));
  return card;
}
async function loadInbox() {
  const { calls } = await api("/api/calls");
  for (const call of calls) if (call.new) fresh.add(call.id);
  $("#inbox-calls").replaceChildren(...(calls.length ? calls.map(keptCall)
    : [el("p", { class: "empty-list", text: "No calls yet. When Argos talks with someone, what they wanted stays here." })]));
  if (calls.length) showUnread((await api("/api/calls/read", { id: calls[0].id })).unread); // what is shown counts as read
}
$("#toggle-inbox").onclick = safe(async () => {
  $("#inbox").hidden = !$("#inbox").hidden;
  fresh.clear();
  if (!$("#inbox").hidden) await loadInbox();
});
$("#close-inbox").onclick = () => ($("#inbox").hidden = true);
let noticed = null;
function reminded(notices) {
  for (const item of notices.filter((n) => noticed && !noticed.has(n.id))) toast(item.call || item.task ? item.text : item.text ? `Reminder: ${item.text}` : "Time's up");
  noticed = new Set(notices.map((n) => n.id));
}

Core.add($("#core-hero"), 1300);
Core.add($("#core-voice"), 90);
Core.add($("#core-small"), 110);
safe(() => refresh(true))();
presence();
followVoice();
poll();
watch();
