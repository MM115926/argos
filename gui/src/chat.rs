//! The conversation: messages, tool cards, permission requests and notices.

use eframe::egui::text::{LayoutJob, TextFormat};
use eframe::egui::{self, Color32, FontId, Margin, RichText, Sense, TextureHandle, Ui};
use serde_json::{json, Value};

use crate::app::{clock, text, App};
use crate::dialogs::Confirm;
use crate::markdown::{self, Block};
use crate::theme::*;

#[derive(Clone, Copy, PartialEq)]
pub enum Line {
    Plain,
    Add,
    Del,
    Hunk,
}

pub struct Tool {
    name: String,
    target: String,
    source: Vec<(Line, String)>,
    pub out: String,
    pub ok: Option<bool>,
    pub images: Vec<TextureHandle>,
    /// What the user chose by hand; otherwise the settings decide
    open: Option<bool>,
    json: String,
    pub background: bool,
}

/// The value of a string argument while its JSON is still arriving.
fn partial_value(json: &str, key: &str) -> String {
    let marker = format!("\"{key}\"");
    let Some(at) = json.find(&marker) else { return String::new() };
    let rest = json[at + marker.len()..].trim_start();
    let Some(rest) = rest.strip_prefix(':').map(str::trim_start).and_then(|r| r.strip_prefix('"')) else {
        return String::new();
    };
    let mut end = rest.len();
    let mut escaped = false;
    for (i, c) in rest.char_indices() {
        if escaped {
            escaped = false;
        } else if c == '\\' {
            escaped = true;
        } else if c == '"' {
            end = i;
            break;
        }
    }
    let mut raw = &rest[..end];
    if escaped {
        raw = &raw[..raw.len() - 1];
    }
    if let Some(at) = raw.rfind("\\u") {
        if raw.len() - at < 6 {
            raw = &raw[..at];
        }
    }
    serde_json::from_str::<String>(&format!("\"{raw}\"")).unwrap_or_else(|_| raw.to_owned())
}

fn words(value: &Value) -> String {
    match value {
        Value::String(s) => s.clone(),
        Value::Null => String::new(),
        other => other.to_string(),
    }
}

impl Tool {
    pub fn new(name: &str, args: &Value) -> Self {
        let mut tool = Tool { name: String::new(), target: String::new(), source: Vec::new(), out: String::new(),
                              ok: None, images: Vec::new(), open: None, json: String::new(), background: false };
        tool.fill(name, args);
        tool
    }

    pub fn fill(&mut self, name: &str, args: &Value) {
        self.name = name.to_owned();
        self.target = ["path", "pattern", "name", "question", "query", "url", "command", "prompt", "action"]
            .iter().map(|k| words(&args[*k])).find(|v| !v.is_empty())
            .or_else(|| args["monitor"].as_u64().filter(|m| *m > 0).map(|m| format!("monitor {m}")))
            .unwrap_or_default()
            .replace('\n', " ");
        let mut blocks: Vec<(Line, String, String)> = Vec::new();
        match name {
            "write_file" => blocks.push((Line::Plain, String::new(), words(&args["content"]))),
            "edit_file" => {
                blocks.push((Line::Del, "- ".into(), words(&args["old"])));
                blocks.push((Line::Add, "+ ".into(), words(&args["new"])));
            }
            "run_command" => blocks.push((Line::Plain, String::new(), words(&args["command"]))),
            "todo" if args["items"].is_array() => {
                let items: Vec<&Value> = args["items"].as_array().into_iter().flatten()
                    .filter(|i| !words(&i["text"]).is_empty()).collect();
                let done = items.iter().filter(|i| i["status"] == "done").count();
                self.target = format!("{done}/{} done", items.len());
                for item in items {
                    let (kind, mark) = match item["status"].as_str() {
                        Some("done") => (Line::Add, "☑ "),
                        Some("active") => (Line::Plain, "▶ "),
                        _ => (Line::Plain, "☐ "),
                    };
                    blocks.push((kind, mark.into(), words(&item["text"])));
                }
            }
            _ => {
                for (key, value) in args.as_object().into_iter().flatten() {
                    blocks.push((Line::Plain, format!("{key}: "), words(value)));
                }
            }
        }
        self.source = blocks.iter().filter(|b| !b.2.is_empty())
            .flat_map(|(kind, mark, body)| {
                body.strip_suffix('\n').unwrap_or(body).split('\n').map(move |line| (*kind, format!("{mark}{line}")))
            })
            .collect();
    }

    /// The model is still writing this call.
    pub fn writing(&mut self, name: &str, delta: &str) {
        self.json.push_str(delta);
        let mut args = serde_json::Map::new();
        for key in ["path", "content", "old", "new", "command"] {
            args.insert(key.into(), partial_value(&self.json, key).into());
        }
        self.fill(name, &Value::Object(args));
    }

    fn label(&self) -> (&str, &'static str) {
        match self.name.as_str() {
            "read_file" => ("Read file", icon::FILE),
            "write_file" => ("Write file", icon::PEN),
            "edit_file" => ("Edit file", icon::PEN),
            "list_dir" => ("List folder", icon::FOLDER),
            "glob" => ("Find files", icon::SEARCH),
            "grep" => ("Search code", icon::SEARCH),
            "run_command" => ("Run command", icon::TERM),
            "look" => ("Look", icon::EYE),
            "screen" => ("Screenshot", icon::IMAGE),
            "process" => ("Background command", icon::TERM),
            "web_search" => ("Search the web", icon::SEARCH),
            "web_fetch" => ("Read web page", icon::FILE),
            "browser" => ("Browser", icon::SEARCH),
            "computer" => ("Mouse and keyboard", icon::BOLT),
            "task" => ("Helper agent", icon::BOOK),
            "skill" => ("Load skill", icon::BOOK),
            "memory" => ("Memory", icon::BOOK),
            "todo" => ("Checklist", icon::CHECK),
            "propose_plan" => ("Proposed plan", icon::CHECK),
            "ask_user" => ("Question", icon::BOOK),
            "clipboard" => ("Clipboard", icon::COPY),
            "hooks" => ("Hooks", icon::BOLT),
            "n8n" => ("n8n workflow", icon::BOLT),
            "code_map" => ("Project map", icon::SEARCH),
            other => (other, icon::BOLT),
        }
    }
}

pub enum Item {
    /// time: when it was sent, to rewind the chat to before it
    User { value: String, when: String, time: Option<f64> },
    Assistant { value: String, blocks: Option<Vec<Block>> },
    Thinking { value: String, open: bool, blocks: Option<Vec<Block>> },
    Tool(Box<Tool>),
    /// rule: the lasting permission it may be given; plan: a plan to approve, not an action;
    /// options: a question of the model (ask_user), answered with one of them or with other
    Permission { id: String, what: String, lines: Vec<(Line, String)>, seen: bool, rule: String, plan: bool,
                 options: Option<Vec<String>>, other: String },
    Notice { value: String, error: bool },
    Stats(String),
}

impl Item {
    pub fn user(value: &str, time: Option<f64>) -> Item {
        Item::User { value: value.to_owned(), when: time.map(clock).unwrap_or_default(), time }
    }

    pub fn assistant(value: &str) -> Item {
        Item::Assistant { value: value.to_owned(), blocks: None }
    }

    pub fn permission(event: &Value) -> Item {
        let (tool, preview) = (text(&event["tool"]), text(&event["preview"]));
        let diff = tool.ends_with("_file") && preview.starts_with("---");
        let lines = preview.split('\n').enumerate().map(|(i, line)| {
            let kind = match () {
                _ if !diff => Line::Plain,
                _ if i < 2 || line.starts_with("@@") => Line::Hunk,
                _ if line.starts_with('+') => Line::Add,
                _ if line.starts_with('-') => Line::Del,
                _ => Line::Plain,
            };
            (kind, line.to_owned())
        }).collect();
        let what = match tool {
            "run_command" => "running this command",
            "write_file" => "writing this file",
            "edit_file" => "editing this file",
            "look" => "turning on the camera",
            "screen" => "taking a screenshot",
            "process" => "controlling this background command",
            "web_search" => "searching the web for this",
            "web_fetch" => "reading this web page",
            "browser" => "doing this in its browser",
            "schedule" => "a task that it will do by itself",
            "n8n" => "changing your n8n workflows",
            "hooks" => "changing your hooks, which run by themselves",
            "code_map" => "reading which files these folders have",
            "computer" => "using the mouse and keyboard",
            t if t.starts_with("mcp__") => "using this MCP tool",
            _ => "reading outside the working folder",
        };
        Item::Permission { id: text(&event["id"]).to_owned(), what: what.to_owned(), lines, seen: false,
                           rule: text(&event["rule"]).to_owned(), plan: tool == "propose_plan",
                           options: (tool == "ask_user").then(|| event["options"].as_array().into_iter().flatten()
                               .map(|o| text(o).to_owned()).collect()),
                           other: String::new() }
    }
}

pub struct Entry {
    pub key: u64,
    pub item: Item,
    /// Last measured height, so what is off screen is not laid out every frame
    pub height: f32,
    width: f32,
}

impl Entry {
    pub fn new(key: u64, item: Item) -> Self {
        Entry { key, item, height: 0.0, width: 0.0 }
    }
}

enum Action {
    Background,
    Answer(String, &'static str),
    /// The text answered to a question of the model
    Reply(String, String),
    /// Back to before the message sent then, with these words
    Rewind(f64, String),
    Enlarge(TextureHandle),
}

fn lines_job(lines: &[(Line, String)], color: Color32, width: f32) -> LayoutJob {
    let mut job = LayoutJob::default();
    job.wrap.max_width = width;
    for (n, (kind, line)) in lines.iter().enumerate() {
        let (fore, back) = match kind {
            Line::Plain => (color, Color32::TRANSPARENT),
            Line::Add => (ADD, soft_fill(OK)),
            Line::Del => (DEL, soft_fill(BAD)),
            Line::Hunk => (DIM, Color32::TRANSPARENT),
        };
        let end = if n + 1 < lines.len() { "\n" } else { "" };
        job.append(&format!("{line}{end}"), 0.0, TextFormat {
            font_id: FontId::monospace(12.5), color: fore, background: back, line_height: Some(19.0),
            ..Default::default()
        });
    }
    job
}

fn scroll_lines(ui: &mut Ui, id: egui::Id, lines: &[(Line, String)], height: f32) {
    egui::Frame::new().inner_margin(Margin::symmetric(12, 8)).show(ui, |ui| {
        egui::ScrollArea::vertical().id_salt(id).max_height(height).stick_to_bottom(true).auto_shrink([false, true])
            .show(ui, |ui| {
                let job = lines_job(lines, SOFT, ui.available_width());
                ui.add(egui::Label::new(job));
            });
    });
}

fn separator(ui: &mut Ui) {
    let (rect, _) = ui.allocate_exact_size(egui::vec2(ui.available_width(), 1.0), Sense::hover());
    ui.painter().rect_filled(rect, 0.0, LINE);
}

fn tool_card(ui: &mut Ui, key: u64, tool: &mut Tool, open_tools: bool, actions: &mut Vec<Action>) {
    let changes = matches!(tool.name.as_str(), "write_file" | "edit_file" | "run_command" | "memory" | "todo");
    let open = tool.open.unwrap_or(open_tools && (changes || !tool.images.is_empty()));
    let line = if tool.ok == Some(false) { BAD.gamma_multiply(0.35) } else { LINE };
    frame(SURFACE, line, 10, 0).show(ui, |ui| {
        ui.set_width(ui.available_width());
        ui.spacing_mut().item_spacing.y = 0.0;
        // The click belongs to the whole header, under the button it holds
        let builder = egui::UiBuilder::new().id_salt(("card", key)).sense(Sense::click());
        let header = ui.scope_builder(builder, |ui| egui::Frame::new().inner_margin(Margin::symmetric(12, 7)).show(ui, |ui| {
            ui.horizontal(|ui| {
                ui.set_width(ui.available_width());
                ui.set_height(20.0);
                ui.spacing_mut().item_spacing.x = 9.0;
                let (verb, symbol) = tool.label();
                ui.add(egui::Label::new(glyph(symbol, 13.0, DIM)).selectable(false));
                ui.add(egui::Label::new(verb).selectable(false));
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    match tool.ok {
                        None => {
                            ui.add(egui::Spinner::new().size(12.0).color(ACCENT));
                        }
                        Some(ok) => {
                            let (dot, _) = ui.allocate_exact_size(egui::vec2(14.0, 14.0), Sense::hover());
                            ui.painter().circle_filled(dot.center(), 4.0, if ok { OK } else { BAD });
                        }
                    }
                    if tool.background {
                        // as tall as the row, or what is after it drops below the name
                        ui.spacing_mut().button_padding.y = 0.0;
                        ui.spacing_mut().interact_size.y = 20.0;
                        let button = egui::Button::new(RichText::new("To background").size(11.0))
                            .min_size(egui::vec2(0.0, 20.0)).fill(Color32::TRANSPARENT);
                        if ui.add(button).on_hover_text("Stop waiting and let the model go on (Ctrl+B)").clicked() {
                            actions.push(Action::Background);
                        }
                    }
                    ui.with_layout(egui::Layout::left_to_right(egui::Align::Center), |ui| {
                        let target = RichText::new(&tool.target).monospace().size(12.0).color(DIM);
                        ui.add(egui::Label::new(target).truncate().selectable(false));
                    });
                });
            });
        }));
        if header.response.on_hover_cursor(egui::CursorIcon::PointingHand).clicked() {
            tool.open = Some(!open);
        }
        if !open {
            return;
        }
        if !tool.source.is_empty() {
            separator(ui);
            scroll_lines(ui, egui::Id::new(("source", key)), &tool.source, 300.0);
        }
        for (n, picture) in tool.images.iter().enumerate() {
            egui::Frame::new().inner_margin(Margin::symmetric(12, 6)).show(ui, |ui| {
                let image = egui::Image::new(picture).max_height(320.0).max_width(ui.available_width())
                    .sense(Sense::click()).corner_radius(8);
                if ui.push_id(n, |ui| ui.add(image)).inner.on_hover_cursor(egui::CursorIcon::ZoomIn)
                    .on_hover_text("Click to enlarge").clicked() {
                    actions.push(Action::Enlarge(picture.clone()));
                }
            });
        }
        if !tool.out.is_empty() {
            separator(ui);
            markdown::scroll_text(ui, egui::Id::new(("out", key)), &tool.out, SOFT, 300.0, 10);
        }
    });
}

impl App {
    /// The messages, inside the scrolling area.
    pub fn draw_chat(&mut self, ui: &mut Ui) {
        let open_tools = self.option("open_tools") != false;
        let width = ui.available_width();
        let clip = ui.clip_rect();
        let mut actions = Vec::new();
        ui.spacing_mut().item_spacing.y = 0.0;
        for entry in &mut self.chat {
            let top = ui.cursor().top();
            let hidden = entry.height > 0.0 && entry.width == width
                && (top + entry.height < clip.top() - 300.0 || top > clip.bottom() + 300.0);
            if hidden {
                ui.add_space(entry.height);
                continue;
            }
            let key = entry.key;
            let shown = ui.push_id(key, |ui| {
                ui.spacing_mut().item_spacing.y = 6.0;
                match &mut entry.item {
                    Item::User { value, when, time } => {
                        ui.with_layout(egui::Layout::top_down(egui::Align::Max), |ui| {
                            let bubble = frame(RAISED, LINE, 14, 0).inner_margin(Margin::symmetric(14, 9)).show(ui, |ui| {
                                ui.set_max_width(width * 0.82 - 28.0);
                                ui.with_layout(egui::Layout::top_down(egui::Align::Min), |ui| {
                                    ui.add(egui::Label::new(value.as_str()).wrap());
                                    if !when.is_empty() {
                                        ui.label(RichText::new(when.as_str()).size(10.0).color(DIM));
                                    }
                                });
                            });
                            // Shown while the pointer is on the message, at its left
                            if let Some(time) = time {
                                let near = ui.rect_contains_pointer(bubble.response.rect.expand2(egui::vec2(40.0, 0.0)));
                                if near {
                                    let place = egui::Rect::from_min_size(bubble.response.rect.left_top() + egui::vec2(-34.0, 2.0),
                                                                          egui::vec2(28.0, 28.0));
                                    let button = ui.put(place, egui::Button::new(glyph(icon::UNDO, 13.0, DIM)).frame(false));
                                    if button.on_hover_text("Rewind here: back to before this message").clicked() {
                                        actions.push(Action::Rewind(*time, value.clone()));
                                    }
                                }
                            }
                        });
                        ui.add_space(18.0);
                    }
                    Item::Assistant { value, blocks } => {
                        let blocks = blocks.get_or_insert_with(|| markdown::parse(value));
                        markdown::show(ui, blocks, egui::Id::new(("code", key)));
                        ui.add_space(18.0);
                    }
                    Item::Thinking { value, open, blocks } => {
                        let arrow = if *open { "⏷" } else { "⏵" };
                        let title = egui::Label::new(dim(format!("{arrow} Reasoning"))).selectable(false)
                            .sense(Sense::click());
                        if ui.add(title).on_hover_cursor(egui::CursorIcon::PointingHand).clicked() {
                            *open = !*open;
                        }
                        if *open {
                            let blocks = blocks.get_or_insert_with(|| markdown::parse(value));
                            markdown::show_dim(ui, blocks, egui::Id::new(("think", key)));
                        }
                        ui.add_space(10.0);
                    }
                    Item::Tool(tool) => {
                        tool_card(ui, key, tool, open_tools, &mut actions);
                        ui.add_space(8.0);
                    }
                    Item::Permission { id, lines, seen, options: Some(options), other, .. } => {
                        let shown = frame(SURFACE, ACCENT, 12, 0).show(ui, |ui| {
                            ui.set_width(ui.available_width());
                            egui::Frame::new().inner_margin(Margin::symmetric(14, 10)).show(ui, |ui| {
                                ui.horizontal(|ui| {
                                    ui.label(glyph(icon::BOOK, 15.0, ACCENT));
                                    let question = lines.iter().map(|l| l.1.as_str()).collect::<Vec<_>>().join("\n");
                                    ui.add(egui::Label::new(bold(question, 13.5)).wrap());
                                });
                                ui.add_space(6.0);
                                ui.horizontal_wrapped(|ui| {
                                    for option in options.iter() {
                                        if ui.button(option.as_str()).clicked() {
                                            actions.push(Action::Reply(id.clone(), option.clone()));
                                        }
                                    }
                                });
                                ui.add_space(6.0);
                                ui.horizontal(|ui| {
                                    let field = ui.add(egui::TextEdit::singleline(other).hint_text("Or write your own answer")
                                        .margin(Margin::symmetric(8, 5)).desired_width(ui.available_width() - 150.0));
                                    let entered = field.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter));
                                    if (primary(ui, "Answer").clicked() || entered) && !other.trim().is_empty() {
                                        actions.push(Action::Reply(id.clone(), other.trim().to_owned()));
                                    }
                                    if danger(ui, "Skip").clicked() {
                                        actions.push(Action::Answer(id.clone(), "deny"));
                                    }
                                });
                            });
                        });
                        if !*seen {
                            shown.response.scroll_to_me(None);
                            *seen = true;
                        }
                        ui.add_space(16.0);
                    }
                    Item::Permission { id, what, lines, seen, rule, plan, .. } => {
                        let shown = frame(SURFACE, ACCENT, 12, 0).show(ui, |ui| {
                            ui.set_width(ui.available_width());
                            egui::Frame::new().inner_margin(Margin::symmetric(14, 10)).show(ui, |ui| {
                                ui.horizontal(|ui| {
                                    ui.label(glyph(if *plan { icon::CHECK } else { icon::SHIELD }, 15.0, ACCENT));
                                    let title = if *plan { "Approve this plan?".to_owned() } else { format!("Allow {what}?") };
                                    ui.label(bold(title, 13.5));
                                });
                            });
                            egui::Frame::new().fill(CODE_BG).show(ui, |ui| {
                                scroll_lines(ui, egui::Id::new(("preview", key)), lines, if *plan { 480.0 } else { 340.0 });
                            });
                            egui::Frame::new().inner_margin(Margin::symmetric(14, 10)).show(ui, |ui| {
                                ui.horizontal(|ui| {
                                    if *plan {
                                        if primary(ui, "Approve and start").clicked() {
                                            actions.push(Action::Answer(id.clone(), "allow"));
                                        }
                                        if ui.button("Keep planning").clicked() {
                                            actions.push(Action::Answer(id.clone(), "deny"));
                                        }
                                        return;
                                    }
                                    if primary(ui, "Allow").clicked() {
                                        actions.push(Action::Answer(id.clone(), "allow"));
                                    }
                                    if ui.button("Always in this chat").clicked() {
                                        actions.push(Action::Answer(id.clone(), "always"));
                                    }
                                    if !rule.is_empty() && ui.button(format!("Always allow {rule}"))
                                        .on_hover_text("Saved for every chat; remove it in Settings → Agent").clicked() {
                                        actions.push(Action::Answer(id.clone(), "rule"));
                                    }
                                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                                        if danger(ui, "Deny").clicked() {
                                            actions.push(Action::Answer(id.clone(), "deny"));
                                        }
                                    });
                                });
                            });
                        });
                        if !*seen {
                            shown.response.scroll_to_me(None);
                            *seen = true;
                        }
                        ui.add_space(16.0);
                    }
                    Item::Notice { value, error } => {
                        if *error {
                            frame(soft_fill(BAD), BAD.gamma_multiply(0.35), 10, 0)
                                .inner_margin(Margin::symmetric(14, 10)).show(ui, |ui| {
                                    ui.set_width(ui.available_width());
                                    ui.add(egui::Label::new(RichText::new(value.as_str()).size(12.0).color(DEL)).wrap());
                                });
                        } else {
                            ui.add(egui::Label::new(dim(value.as_str())).wrap());
                        }
                        ui.add_space(12.0);
                    }
                    Item::Stats(value) => {
                        ui.add(egui::Label::new(dim(value.as_str())).wrap());
                        ui.add_space(12.0);
                    }
                }
            });
            entry.height = shown.response.rect.height();
            entry.width = width;
        }
        if self.waiting {
            let busy = self.streaming;
            let mode = text(self.option("animations")).to_owned();
            self.mini.show(ui, egui::vec2(56.0, 56.0), busy, &mode).on_hover_text("Thinking");
        }
        for action in actions {
            match action {
                Action::Background => self.background(),
                Action::Answer(id, decision) => self.permission_answer(id, decision),
                Action::Reply(id, answer) => self.permission_answer(id, &answer),
                Action::Rewind(time, words) => {
                    self.confirm = Some(Confirm::new("Rewind here",
                        "The chat goes back to before this message, and the files Argos changed since are restored. \
                         Commands run outside the working folder are not undone.".to_owned(), "Rewind", move |app| {
                            app.send_then("/api/chat/rewind", json!({"time": time, "text": words}), |app, done| {
                                app.input = text(&done["text"]).to_owned();
                                app.focus_input = true;
                                let restored = done["restored"].as_u64().unwrap_or(0);
                                app.say(if restored > 0 { format!("Rewound; {restored} file(s) restored") } else { "Rewound".into() }, false);
                                app.refresh_then(true, |_| {});
                            });
                        }));
                }
                Action::Enlarge(picture) => self.shot = Some(picture),
            }
        }
    }
}
