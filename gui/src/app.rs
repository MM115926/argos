//! What the window knows and what it does with it. The drawing is in the other modules.

use std::collections::HashMap;
use std::sync::mpsc::Receiver;
use std::time::{Duration, Instant};

use base64::engine::general_purpose::STANDARD as BASE64;
use base64::Engine;
use chrono::TimeZone;
use eframe::egui::{self, TextureHandle};
use serde_json::{json, Value};

use crate::api::{Api, Job};
use crate::chat::{Entry, Item, Tool};
use crate::dialogs::{Confirm, Hub, ProfileForm, SettingsDialog};
use crate::panels::{Logs, Vision};
use crate::swarm::Swarm;
use crate::voice::Voice;

pub fn text(value: &Value) -> &str {
    value.as_str().unwrap_or("")
}

pub fn list(value: &Value) -> &[Value] {
    value.as_array().map(Vec::as_slice).unwrap_or(&[])
}

pub fn clock(seconds: f64) -> String {
    chrono::Local.timestamp_opt(seconds as i64, 0).single().map(|t| t.format("%H:%M").to_string()).unwrap_or_default()
}

pub fn duration(seconds: f64) -> String {
    let s = seconds.round() as u64;
    let (h, m, s) = (s / 3600, s / 60 % 60, s % 60);
    if h > 0 { format!("{h}:{m:02}:{s:02}") } else { format!("{m}:{s:02}") }
}

pub fn thousands(n: u64) -> String {
    let digits = n.to_string();
    let mut out = String::new();
    for (i, c) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(c);
    }
    out
}

pub fn now() -> f64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

pub fn texture(ctx: &egui::Context, data: &[u8]) -> Option<TextureHandle> {
    let mut picture = image::load_from_memory(data).ok()?;
    let limit = ctx.input(|i| i.max_texture_side) as u32;
    if picture.width() > limit || picture.height() > limit {
        picture = picture.thumbnail(limit, limit);
    }
    let rgba = picture.to_rgba8();
    let size = [rgba.width() as usize, rgba.height() as usize];
    let pixels = egui::ColorImage::from_rgba_unmultiplied(size, rgba.as_raw());
    Some(ctx.load_texture("picture", pixels, egui::TextureOptions::LINEAR))
}

/// A message being written, waiting its turn or on its way.
pub struct Message {
    pub text: String,
    pub images: Vec<(String, Option<TextureHandle>)>,
    pub files: Vec<(String, String)>,
    pub id: String,
    pub sending: bool,
}

impl Message {
    fn body(&self) -> Value {
        json!({
            "text": self.text,
            "images": self.images.iter().map(|(data, _)| data).collect::<Vec<_>>(),
            "files": self.files.iter().map(|(name, data)| json!({"name": name, "data": data})).collect::<Vec<_>>(),
        })
    }
}

pub struct Rename {
    pub id: String,
    pub value: String,
    pub old: String,
    pub in_title: bool,
    pub focus: bool,
}

pub struct App {
    pub api: Api,
    jobs: Receiver<Job>,
    pub ctx: egui::Context,
    canvas: Option<Canvas>,
    /// /api/state without the messages, which live in `chat`
    pub state: Value,
    pub ready: bool,
    pub gone: Option<String>,
    closed: bool,

    pub chat: Vec<Entry>,
    next_key: u64,
    tool_keys: HashMap<String, u64>,
    pub streaming: bool,
    watching: bool,
    in_flight: Option<Message>,
    pub waiting: bool,
    answer: Option<u64>,
    thinking: Option<u64>,
    live: Vec<(u64, u64)>, // index in the reply, entry
    followed: u64,
    shown_run: u64,

    pub used: u64,
    pub context: Option<u64>,
    pub speed: String,
    pub worked: f64,
    pub started_at: Option<Instant>,
    pub started: Option<f64>,
    pub title_from_chat: String,

    pub input: String,
    pub attached: Message,
    pub queued: Vec<Message>,
    pub focus_input: bool,
    /// Plan mode: the agent only looks until a plan is approved
    pub planning: bool,
    /// Goal mode, and the goal it works on once there is one
    pub goal: Option<String>,
    ids: u64,

    /// What the left bar lists: chats, skills or tasks
    pub tab: usize,
    pub task: Option<crate::tasks::TaskForm>,
    /// The chat on the screen: a scheduled task has its own, and then the one before comes back
    shown_chat: String,
    pub skill_filter: String,
    pub syncing_skills: bool,
    pub workspace: String,
    pub rename: Option<Rename>,
    pub served: (String, Vec<String>),
    probed: String,
    pub dot: (u8, String), // 0 checking, 1 fine, 2 failing
    pub loaded: Vec<String>,
    pub download: Value,
    pub log_alert: bool,

    pub toast: Option<(String, bool, Instant)>,
    pub confirm: Option<Confirm>,
    pub profile: Option<ProfileForm>,
    pub hub: Hub,
    pub settings: SettingsDialog,
    pub logs: Logs,
    pub system: crate::system::System,
    pub inbox: crate::inbox::Inbox,
    pub vision: Vision,
    pub flow: crate::flow::Flow,
    pub map: crate::map::Map,
    pub wide: Option<Wide>,
    pub shot: Option<TextureHandle>,

    pub hero: Swarm,
    pub small: Swarm,
    pub mini: Swarm,
    pub voice: Voice,

    next_activity: Instant,
    asking_activity: bool,
    focused: bool,
}

/// The panel that takes the whole screen.
#[derive(Clone, Copy, PartialEq)]
pub enum Wide {
    Flow,
    Map,
}

impl App {
    pub fn new(api: Api, jobs: Receiver<Job>, ctx: egui::Context) -> Self {
        let mut app = App {
            canvas: None,
            api, jobs, ctx, state: Value::Null, ready: false, gone: None, closed: false,
            chat: Vec::new(), next_key: 0, tool_keys: HashMap::new(), streaming: false, watching: false,
            in_flight: None, waiting: false, answer: None, thinking: None, live: Vec::new(), followed: 0, shown_run: 0,
            used: 0, context: None, speed: "– tok/s".into(), worked: 0.0, started_at: None, started: None,
            title_from_chat: String::new(),
            input: String::new(), attached: empty_message(), queued: Vec::new(), focus_input: true, planning: false, goal: None, ids: 0,
            tab: 0, task: None, shown_chat: String::new(), skill_filter: String::new(), syncing_skills: false, workspace: String::new(),
            rename: None, served: Default::default(), probed: String::new(), dot: (0, "Checking…".into()),
            loaded: Vec::new(), download: Value::Null, log_alert: false,
            toast: None, confirm: None, profile: None, hub: Hub::default(), settings: SettingsDialog::default(),
            logs: Logs::default(), system: Default::default(), inbox: Default::default(), vision: Vision::default(), flow: Default::default(), map: Default::default(), wide: None, shot: None,
            hero: Swarm::new(1300), small: Swarm::new(110), mini: Swarm::new(90),
            voice: Voice::default(),
            next_activity: Instant::now(), asking_activity: false, focused: true,
        };
        app.api.presence();
        app.api.follow_voice();
        app.refresh_then(true, |_| {});
        app
    }

    pub fn say(&mut self, message: impl Into<String>, bad: bool) {
        self.toast = Some((message.into(), bad, Instant::now()));
    }

    pub fn fail(&mut self, message: impl Into<String>) {
        self.say(message, true);
        self.log_alert = true;
    }

    /// A request whose failure is shown, and nothing else to do when it works.
    pub fn send_then(&mut self, path: &str, body: Value, then: impl FnOnce(&mut App, Value) + Send + 'static) {
        self.api.call(path, Some(body), move |app, result| match result {
            Ok(data) => then(app, data),
            Err(error) => app.fail(error),
        });
    }

    pub fn settings_change(&mut self, body: Value) {
        self.api.call("/api/settings", Some(body), |app, result| {
            if let Err(error) = result {
                app.fail(error);
            }
            app.refresh();
        });
    }

    pub fn server_gone(&mut self) {
        if !self.closed {
            self.gone = Some("Argos is not running. Open it again from its shortcut or argos.bat.".into());
        }
    }

    pub fn quit(&mut self) {
        self.closed = true;
        self.api.call("/api/system/quit", Some(json!({})), |app, result| match result {
            Ok(_) => app.ctx.send_viewport_cmd(egui::ViewportCommand::Close),
            Err(error) => {
                app.closed = false;
                app.fail(error);
            }
        });
    }

    pub fn config(&self) -> &Value {
        &self.state["config"]
    }

    pub fn option(&self, name: &str) -> &Value {
        &self.state["app"][name]
    }

    pub fn active_profile(&self) -> Value {
        let active = &self.config()["active"];
        let profiles = list(&self.config()["profiles"]);
        profiles.iter().find(|p| &p["name"] == active).or(profiles.first()).cloned().unwrap_or(Value::Null)
    }

    // -- state ------------------------------------------------------------------
    pub fn refresh(&mut self) {
        self.refresh_then(false, |_| {});
    }

    pub fn refresh_then(&mut self, chat: bool, then: impl FnOnce(&mut App) + Send + 'static) {
        self.api.call("/api/state", None, move |app, result| {
            match result {
                Ok(state) => app.apply(state, chat, None),
                Err(error) => app.fail(error),
            }
            then(app);
        });
    }

    fn apply(&mut self, mut state: Value, mut draw_chat: bool, only: Option<usize>) {
        let chat = text(&state["chat"]["id"]);
        draw_chat |= chat != self.shown_chat && !self.streaming;
        if draw_chat {
            self.shown_chat = chat.to_owned();
        }
        let messages = state["chat"]["messages"].take();
        let messages = list(&messages);
        self.state = state;
        let first = !self.ready;
        self.ready = true;
        if first {
            self.vision.confidence = self.config()["vision"]["confidence"].as_f64().unwrap_or(0.4);
        }
        if draw_chat {
            self.load_flow();
            if only.is_none() {
                self.shown_run = self.state["run"]["id"].as_u64().unwrap_or(0);
                self.context = None;
                self.speed = "– tok/s".into();
            }
            self.render_chat(&messages[..only.unwrap_or(messages.len()).min(messages.len())]);
        }
        self.worked = messages.iter().filter_map(|m| m["stats"]["took"].as_f64()).sum();
        self.started = messages.iter().find_map(|m| m["time"].as_f64());
        self.title_from_chat = messages.iter().find(|m| m["role"] == "user")
            .map(|m| text(&m["content"]).chars().take(60).collect()).unwrap_or_default();
        self.workspace = text(&self.config()["workspace"]).into();
        self.loaded_now();
        if self.context.is_some() {
            self.context = self.active_profile()["context"].as_u64();
        }
        self.settings.step_limit = self.option("step_limit").to_string();
        self.settings.spend = ["spend_answer", "spend_day"].map(|key| self.option(key).to_string());
        self.planning = self.state["planning"] == true;
        self.goal = goal_of(&self.state["goal"]);
        let voice = self.state["voice"].take();
        self.voice_status(voice);
        self.phone_picture();
        if !self.state["vision"].is_null() {
            let status = self.state["vision"].clone();
            self.vision_status(status);
        }
        self.probe(false);
    }

    fn loaded_now(&mut self) {
        let (loaded, download) = (self.state["loaded"].clone(), self.state["download"].clone());
        self.activity(&loaded, &download);
    }

    fn activity(&mut self, loaded: &Value, download: &Value) {
        self.loaded = list(loaded).iter().map(|v| text(v).to_owned()).collect();
        let was = self.download["running"] == true;
        self.download = download.clone();
        if was && download["running"] != true {
            let error = text(&download["error"]).to_owned();
            if !error.is_empty() && !self.hub.open {
                self.say(error.clone(), true);
            }
            if error.is_empty() {
                self.refresh(); // a model that arrived is now in the list
            }
            self.hub.error = error;
            self.reload_files();
        }
    }

    /// The models the active provider offers, to switch without opening its settings.
    pub fn probe(&mut self, force: bool) {
        let profile = self.active_profile();
        let key = format!("{}|{}|{}", text(&profile["name"]), text(&profile["url"]), profile["has_key"]);
        if profile.is_null() || (key == self.probed && !force) {
            return;
        }
        self.probed = key.clone();
        self.dot = (0, "Checking…".into());
        let name = text(&profile["name"]).to_owned();
        self.api.call("/api/profile/inspect", Some(json!({"profile": profile, "old_name": name})), move |app, result| {
            if app.probed != key {
                return;
            }
            match result {
                Ok(data) => {
                    app.served = (name, list(&data["models"]).iter().map(|m| text(m).to_owned()).collect());
                    app.dot = (1, "The server is responding".into());
                }
                Err(error) => {
                    app.served = (name, Vec::new());
                    app.dot = (2, error);
                }
            }
        });
    }

    pub fn forget_probe(&mut self) {
        self.probed.clear();
    }

    pub fn new_chat(&mut self) {
        self.api.call("/api/chat/new", Some(json!({})), |app, result| match result {
            Ok(_) => app.refresh_then(true, |app| app.focus_input = true),
            Err(error) => app.fail(error),
        });
    }

    pub fn open_chat(&mut self, id: String) {
        self.send_then("/api/chat/open", json!({"id": id}), |app, _| app.refresh_then(true, |_| {}));
    }

    // -- conversation -----------------------------------------------------------
    pub fn add(&mut self, item: Item) -> u64 {
        self.next_key += 1;
        self.chat.push(Entry::new(self.next_key, item));
        self.next_key
    }

    pub fn entry(&mut self, key: u64) -> Option<&mut Entry> {
        self.chat.iter_mut().rev().find(|e| e.key == key)
    }

    fn render_chat(&mut self, messages: &[Value]) {
        self.chat.clear();
        self.tool_keys.clear();
        for message in messages {
            match text(&message["role"]) {
                "user" => {
                    if message["auto"] != true {
                        self.add(Item::user(text(&message["content"]), message["time"].as_f64()));
                    }
                }
                "assistant" => {
                    if !text(&message["content"]).is_empty() {
                        self.add(Item::assistant(text(&message["content"])));
                    }
                    for call in list(&message["tool_calls"]) {
                        let tool = Tool::new(text(&call["name"]), &call["args"]);
                        let key = self.add(Item::Tool(Box::new(tool)));
                        self.tool_keys.insert(text(&call["id"]).into(), key);
                    }
                }
                _ => {
                    let content = text(&message["content"]);
                    let ok = message["ok"].as_bool().unwrap_or_else(|| !failed(content));
                    self.tool_result(text(&message["id"]), ok, content, &[]);
                }
            }
            if message["stats"].is_object() {
                self.add(Item::Stats(stats_line(&message["stats"])));
            }
        }
    }

    fn tool_result(&mut self, id: &str, ok: bool, out: &str, images: &[Value]) {
        let Some(&key) = self.tool_keys.get(id) else { return };
        let ctx = self.ctx.clone();
        let pictures: Vec<TextureHandle> = images.iter()
            .filter_map(|data| texture(&ctx, &BASE64.decode(text(data)).ok()?)).collect();
        if let Some(entry) = self.entry(key) {
            if let Item::Tool(tool) = &mut entry.item {
                tool.ok = Some(ok);
                tool.out = out.to_owned();
                tool.background = false;
                tool.images = pictures;
                entry.height = 0.0;
            }
        }
    }

    pub fn submit(&mut self) {
        let value = self.input.trim().to_owned();
        if value.is_empty() && self.attached.images.is_empty() && self.attached.files.is_empty() {
            return;
        }
        let mut message = std::mem::replace(&mut self.attached, empty_message());
        message.text = value;
        self.input.clear();
        self.deliver(message);
    }

    /// Words from another part of the window, as if written in the composer.
    pub fn say_to_agent(&mut self, words: String) {
        let mut message = empty_message();
        message.text = words;
        self.deliver(message);
    }

    /// Sends a message, or queues it while the model works.
    fn deliver(&mut self, mut message: Message) {
        if !self.streaming {
            return self.send(message);
        }
        message.id = self.new_id();
        // The model takes it between two commands; if there are none left, it is sent after the task
        let mut body = message.body();
        body["id"] = json!(message.id);
        body["wait"] = json!(true);
        self.api.call("/api/chat/steer", Some(body), |_, _| {});
        self.queued.push(message);
    }

    fn new_id(&mut self) -> String {
        self.ids += 1;
        format!("pc-{}-{}", now() as u64, self.ids)
    }

    pub fn send_now(&mut self, index: usize) {
        let Some(message) = self.queued.get_mut(index) else { return };
        message.sending = true;
        let id = message.id.clone();
        let mut body = message.body();
        body["id"] = json!(id);
        self.api.call("/api/chat/steer", Some(body), move |app, result| {
            if let Err(error) = result {
                if let Some(message) = app.queued.iter_mut().find(|m| m.id == id) {
                    message.sending = false; // it stays queued
                }
                app.say(error, true);
            }
        });
    }

    pub fn unqueue(&mut self, index: usize) {
        let message = self.queued.remove(index);
        self.api.call("/api/chat/unsteer", Some(json!({"id": message.id})), |_, _| {});
    }

    pub fn stop(&mut self) {
        self.queued.clear();
        self.send_then("/api/stop", json!({}), |_, _| {});
    }

    pub fn background(&mut self) {
        self.send_then("/api/background", json!({}), |_, _| {});
    }

    pub fn permission_answer(&mut self, id: String, decision: &str) {
        let answered = id.clone();
        self.send_then("/api/permission", json!({"id": id, "decision": decision}), move |app, _| {
            app.drop_permission(&answered);
        });
    }

    fn drop_permission(&mut self, id: &str) {
        self.chat.retain(|e| !matches!(&e.item, Item::Permission { id: other, .. } if other == id));
    }

    fn begin_reply(&mut self) {
        self.streaming = true;
        self.hero.burst();
        self.small.burst();
        self.started_at = Some(Instant::now());
        self.waiting = true;
        self.answer = None;
        self.thinking = None;
        self.live.clear();
        self.followed = 0;
    }

    fn send(&mut self, message: Message) {
        let mut names: Vec<String> = Vec::new();
        if !message.images.is_empty() {
            names.push(format!("{} image(s)", message.images.len()));
        }
        names.extend(message.files.iter().map(|f| f.0.clone()));
        let shown = if names.is_empty() { message.text.clone() } else { format!("{}\n[{}]", message.text, names.join(", ")) };
        self.add(Item::user(&shown, Some(now())));
        self.watching = false;
        self.begin_reply();
        self.api.stream("/api/chat", Some(message.body()));
        self.in_flight = Some(message);
    }

    /// A run started somewhere else (the phone): show what there was before it and follow it.
    fn follow_run(&mut self) {
        self.streaming = true;
        self.api.call("/api/state", None, |app, result| match result {
            Ok(state) => {
                let base = state["run"]["base"].as_u64().unwrap_or(0) as usize;
                let elapsed = state["run"]["elapsed"].as_f64().unwrap_or(0.0);
                app.apply(state, true, Some(base));
                app.watching = true;
                app.begin_reply();
                // The run began before this window did: count from the server's figure
                app.started_at = Instant::now().checked_sub(Duration::from_secs_f64(elapsed));
                app.api.stream("/api/watch", None);
            }
            Err(_) => app.streaming = false,
        });
    }

    pub fn event(&mut self, event: Value) {
        let kind = text(&event["type"]);
        if kind != "ping" {
            self.waiting = false;
        }
        match kind {
            "text" => {
                let key = match self.answer {
                    Some(key) => key,
                    None => {
                        let key = self.add(Item::assistant(""));
                        self.answer = Some(key);
                        key
                    }
                };
                if let Some(entry) = self.entry(key) {
                    if let Item::Assistant { value, blocks } = &mut entry.item {
                        value.push_str(text(&event["text"]));
                        *blocks = None;
                        entry.height = 0.0;
                    }
                }
            }
            "thinking" => {
                let key = match self.thinking {
                    Some(key) => key,
                    None => {
                        let key = self.add(Item::Thinking { value: String::new(), open: false, blocks: None });
                        self.thinking = Some(key);
                        key
                    }
                };
                if let Some(entry) = self.entry(key) {
                    if let Item::Thinking { value, blocks, .. } = &mut entry.item {
                        value.push_str(text(&event["text"]));
                        *blocks = None;
                        entry.height = 0.0;
                    }
                }
            }
            "message_end" => {
                // A tool call written as text is removed from the message here
                if let Some(key) = self.answer.take() {
                    let content = text(&event["content"]).to_owned();
                    if content.is_empty() {
                        self.chat.retain(|e| e.key != key);
                    } else if let Some(entry) = self.entry(key) {
                        entry.item = Item::assistant(&content);
                        entry.height = 0.0;
                    }
                }
                self.thinking = None;
            }
            "call" => {
                let call = &event["text"];
                let index = call["index"].as_u64().unwrap_or(0);
                self.flow.building |= call["name"] == "n8n";
                let key = match self.live.iter().find(|(i, _)| *i == index) {
                    Some(&(_, key)) => key,
                    None => {
                        let key = self.add(Item::Tool(Box::new(Tool::new(text(&call["name"]), &Value::Null))));
                        self.live.push((index, key));
                        key
                    }
                };
                if let Some(entry) = self.entry(key) {
                    if let Item::Tool(tool) = &mut entry.item {
                        tool.writing(text(&call["name"]), text(&call["delta"]));
                        entry.height = 0.0;
                    }
                }
            }
            "tool" => {
                // Calls run in the order the model wrote them
                let (name, args) = (text(&event["name"]), &event["args"]);
                self.flow.building |= name == "n8n";
                let key = if self.live.is_empty() {
                    self.add(Item::Tool(Box::new(Tool::new(name, args))))
                } else {
                    self.live.remove(0).1
                };
                self.tool_keys.insert(text(&event["id"]).into(), key);
                if let Some(entry) = self.entry(key) {
                    if let Item::Tool(tool) = &mut entry.item {
                        tool.fill(name, args);
                        tool.background = name == "run_command" || args["action"] == "wait";
                        entry.height = 0.0;
                    }
                }
            }
            "tool_result" => {
                let images = list(&event["images"]).to_vec();
                self.tool_result(text(&event["id"]), event["ok"] == true, text(&event["text"]), &images);
                self.waiting = true;
                if self.flow.building {
                    self.load_flow();
                }
            }
            "permission" => {
                self.widen(None); // it is answered in the chat
                self.add(Item::permission(&event));
            }
            "permission_done" => self.drop_permission(text(&event["id"])),
            "user" => {
                self.followed = event["run"].as_u64().unwrap_or(0);
                if self.watching {
                    self.add(Item::user(text(&event["text"]), event["time"].as_f64()));
                }
            }
            "steered" => {
                self.cut_live();
                self.thinking = None;
                let shown = match self.queued.iter().position(|m| m.id == text(&event["id"])) {
                    Some(at) => {
                        let message = self.queued.remove(at);
                        let extra = message.images.len() + message.files.len();
                        if extra > 0 { format!("{}\n[{extra} attachment(s)]", message.text) } else { message.text }
                    }
                    None => text(&event["text"]).to_owned(), // sent from the phone
                };
                self.add(Item::user(&shown, Some(now())));
            }
            "notice" => {
                self.add(Item::Notice { value: text(&event["text"]).into(), error: false });
            }
            "error" => {
                self.add(Item::Notice { value: text(&event["text"]).into(), error: true });
                self.log_alert = true;
            }
            "plan_mode" => self.planning = event["on"] == true,
            "goal" => self.goal = goal_of(&event),
            "usage" => {
                self.used = event["used"].as_u64().unwrap_or(0);
                self.context = event["context"].as_u64();
            }
            "stats" => {
                self.add(Item::Stats(stats_line(&event)));
            }
            "speed" => {
                let about = if event["exact"] == true { "" } else { "≈ " };
                self.speed = format!("{about}{:.1} tok/s", event["tps"].as_f64().unwrap_or(0.0));
            }
            _ => {}
        }
    }

    /// Calls the model was still writing never run.
    fn cut_live(&mut self) {
        for (_, key) in std::mem::take(&mut self.live) {
            if let Some(entry) = self.entry(key) {
                if let Item::Tool(tool) = &mut entry.item {
                    tool.ok = Some(false);
                }
            }
        }
    }

    pub fn stream_ended(&mut self, error: Option<String>) {
        if let Some(error) = error {
            // The phone got there first: keep the message and send it when its task ends
            if error.contains("already in progress") {
                if let Some(message) = self.in_flight.take() {
                    self.queued.insert(0, message);
                }
            }
            self.add(Item::Notice { value: error, error: true });
        }
        self.in_flight = None;
        self.started_at = None; // the saved figure replaces the running one
        self.cut_live();
        self.waiting = false;
        self.streaming = false;
        self.watching = false;
        self.flow.building = false;
        for entry in &mut self.chat {
            if let Item::Tool(tool) = &mut entry.item {
                tool.background = false;
            }
        }
        self.chat.retain(|e| !matches!(e.item, Item::Permission { .. }));
        if self.followed > 0 {
            self.shown_run = self.followed;
        }
        self.refresh_then(false, |app| {
            if !app.queued.is_empty() && !app.streaming {
                let next = app.queued.remove(0);
                app.send(next);
            }
        });
    }

    /// The phone (or another window) may run a task this one did not ask for.
    fn check_activity(&mut self) {
        if self.asking_activity || !self.ready {
            return;
        }
        self.asking_activity = true;
        self.api.call("/api/activity", None, |app, result| {
            app.asking_activity = false;
            let Ok(data) = result else { return };
            app.activity(&data["loaded"], &data["download"]);
            app.voice_notices(&data["notices"]);
            app.inbox_unread(&data["calls"]);
            if app.streaming {
                return;
            }
            let run = data["run"].as_u64().unwrap_or(0);
            if data["busy"] == true {
                app.follow_run();
            } else if run != app.shown_run {
                app.api.call("/api/state", None, move |app, result| {
                    if let (Ok(state), false) = (result, app.streaming) {
                        let all = list(&state["chat"]["messages"]).len();
                        app.apply(state, true, Some(all));
                        app.shown_run = run;
                    }
                });
            }
        });
    }

    fn tick(&mut self) {
        let now = Instant::now();
        let focused = self.ctx.input(|i| i.focused);
        if focused && !self.focused && self.ready {
            self.probe(true); // a server such as LM Studio gains and loses models while Argos is open
            self.next_activity = now;
        }
        self.focused = focused;
        let wait = Duration::from_secs(if self.download["running"] == true { 1 } else { 2 });
        if now >= self.next_activity {
            self.next_activity = now + wait;
            self.check_activity();
        }
        let mut next = self.next_activity.saturating_duration_since(now);
        next = next.min(self.poll_vision()).min(self.poll_logs()).min(self.poll_system());
        if self.started_at.is_some() {
            next = next.min(Duration::from_secs(1));
        }
        if let Some((_, _, since)) = &self.toast {
            if since.elapsed() > Duration::from_secs(6) {
                self.toast = None;
            } else {
                next = next.min(Duration::from_secs(1));
            }
        }
        self.ctx.request_repaint_after(next);
    }
}

fn empty_message() -> Message {
    Message { text: String::new(), images: Vec::new(), files: Vec::new(), id: String::new(), sending: false }
}

/// Chats saved before each result recorded whether it worked.
fn failed(content: &str) -> bool {
    content.starts_with("Error:")
        || content.split("\n[").skip(1).any(|part| {
            (part.starts_with("exit code ") && !part.starts_with("exit code 0]"))
                || part.starts_with("still running") || part.starts_with("cancelled by")
        })
}

/// Dollars, with cents or with what is needed to see them.
pub fn dollars(amount: f64) -> String {
    if amount >= 0.1 || amount == 0.0 { format!("${amount:.2}") } else { format!("${amount:.4}") }
}

fn stats_line(stats: &Value) -> String {
    let about = if stats["exact"] == true { "" } else { "≈ " };
    let mut parts = Vec::new();
    if let Some(input) = stats["input"].as_u64().filter(|n| *n > 0) {
        let cached = stats["cached"].as_u64().unwrap_or(0);
        let share = if cached > 0 { format!(" ({}% from the cache)", (cached * 100 + input / 2) / input) } else { String::new() };
        parts.push(format!("{} tokens read{share}", thousands(input)));
    }
    parts.push(format!("{about}{} written", thousands(stats["output"].as_u64().unwrap_or(0))));
    if let Some(tps) = stats["tps"].as_f64().filter(|n| *n > 0.0) {
        parts.push(format!("{about}{tps:.1} tok/s"));
    }
    if let Some(took) = stats["took"].as_f64().filter(|n| *n > 0.0) {
        parts.push(format!("took {}", duration(took)));
    }
    if let Some(cost) = stats["cost"].as_f64().filter(|n| *n > 0.0) {
        parts.push(dollars(cost));
    }
    if let Some(time) = stats["time"].as_f64() {
        parts.push(clock(time));
    }
    parts.join("  ·  ")
}

/// Where each frame is painted before it is shown.
pub struct Canvas {
    size: [i32; 2],
    buffer: eframe::glow::Framebuffer,
    pixels: eframe::glow::Renderbuffer,
}

impl Canvas {
    unsafe fn new(gl: &eframe::glow::Context, size: [i32; 2]) -> Option<Self> {
        use eframe::glow::{self, HasContext};

        unsafe {
            let pixels = gl.create_renderbuffer().ok()?;
            let buffer = gl.create_framebuffer().ok()?;
            gl.bind_renderbuffer(glow::RENDERBUFFER, Some(pixels));
            gl.renderbuffer_storage(glow::RENDERBUFFER, glow::RGBA8, size[0], size[1]);
            gl.bind_framebuffer(glow::FRAMEBUFFER, Some(buffer));
            gl.framebuffer_renderbuffer(glow::FRAMEBUFFER, glow::COLOR_ATTACHMENT0, glow::RENDERBUFFER, Some(pixels));
            let canvas = Canvas { size, buffer, pixels };
            if gl.check_framebuffer_status(glow::FRAMEBUFFER) == glow::FRAMEBUFFER_COMPLETE {
                return Some(canvas);
            }
            canvas.delete(gl);
        }
        None
    }

    unsafe fn delete(&self, gl: &eframe::glow::Context) {
        use eframe::glow::{self, HasContext};

        unsafe {
            gl.bind_framebuffer(glow::FRAMEBUFFER, None);
            gl.delete_framebuffer(self.buffer);
            gl.delete_renderbuffer(self.pixels);
        }
    }
}

/// Some drivers show the picture while it is being made. eframe starts each one by clearing it, and a dialog darkens what
/// was painted bright before it: the window flashed. So it is painted apart and handed over at once, finished.
fn whole_frames(canvas: &mut Option<Canvas>, ctx: &egui::Context, frame: &eframe::Frame) {
    use eframe::glow::{self, HasContext};

    let Some(gl) = frame.gl() else { return };
    let size = (ctx.screen_rect().size() * ctx.pixels_per_point()).round();
    let size = [(size.x as i32).max(1), (size.y as i32).max(1)];
    unsafe {
        if canvas.as_ref().is_none_or(|c| c.size != size) {
            if let Some(old) = canvas.take() {
                old.delete(gl);
            }
            *canvas = Canvas::new(gl, size);
        }
        match canvas {
            Some(canvas) => gl.bind_framebuffer(glow::FRAMEBUFFER, Some(canvas.buffer)),
            None => gl.draw_buffer(glow::BACK),
        }
    }
    let made = canvas.as_ref().map(|c| c.buffer);
    let last = egui::LayerId::new(egui::Order::Debug, egui::Id::new("whole frames"));
    ctx.layer_painter(last).add(egui::PaintCallback {
        rect: ctx.screen_rect(),
        callback: std::sync::Arc::new(eframe::egui_glow::CallbackFn::new(move |_, painter| unsafe {
            let gl = painter.gl();
            if made.is_some() {
                gl.bind_framebuffer(glow::DRAW_FRAMEBUFFER, None);
                gl.draw_buffer(glow::BACK);
                gl.disable(glow::SCISSOR_TEST);
                gl.blit_framebuffer(0, 0, size[0], size[1], 0, 0, size[0], size[1], glow::COLOR_BUFFER_BIT, glow::NEAREST);
                gl.bind_framebuffer(glow::FRAMEBUFFER, None);
            }
            gl.finish();
            gl.draw_buffer(glow::NONE); // until the next one is ready: eframe tries to clear it before
        })),
    });
}

impl eframe::App for App {
    fn update(&mut self, ctx: &egui::Context, frame: &mut eframe::Frame) {
        whole_frames(&mut self.canvas, ctx, frame);
        while let Ok(job) = self.jobs.try_recv() {
            job(self);
        }
        if let Some(message) = &self.gone {
            egui::CentralPanel::default().show(ctx, |ui| {
                ui.centered_and_justified(|ui| ui.label(egui::RichText::new(message).size(15.0).color(crate::theme::SOFT)));
            });
            return;
        }
        if !self.ready {
            egui::CentralPanel::default().show(ctx, |_| {});
            return;
        }
        self.tick();
        self.draw(ctx);
    }
}

pub fn goal_of(value: &serde_json::Value) -> Option<String> {
    (value["on"] == true).then(|| text(&value["text"]).to_owned())
}
