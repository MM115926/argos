//! Confirmations, model configuration, Hugging Face, settings and the enlarged picture.

use eframe::egui::{self, Color32, Margin, RichText, Sense, TextureHandle, Ui};
use serde_json::{json, Value};

use crate::app::{duration, list, text, texture, App};
use crate::theme::*;

pub struct Confirm {
    title: String,
    text: String,
    action: String,
    then: Box<dyn FnOnce(&mut App)>,
}

impl Confirm {
    pub fn new(title: &str, text: String, action: &str, then: impl FnOnce(&mut App) + 'static) -> Self {
        Confirm { title: title.into(), text, action: action.into(), then: Box::new(then) }
    }
}

pub struct ProfileForm {
    editing: Option<String>,
    name: String,
    kind: String,
    url: String,
    key: String,
    model: String,
    context: String,
    tools: String,
    vision: bool,
    has_key: bool,
    probe: (String, Color32),
    models: Vec<String>,
    listing: u64,
}

impl ProfileForm {
    pub fn new(profile: Option<&Value>) -> Self {
        let p = profile.cloned().unwrap_or_else(|| {
            json!({"type": "openai", "url": "http://localhost:8080/v1", "context": 32768, "tools": "native"})
        });
        let tools = text(&p["tools"]);
        ProfileForm {
            editing: profile.map(|p| text(&p["name"]).to_owned()),
            name: text(&p["name"]).into(),
            kind: text(&p["type"]).into(),
            url: text(&p["url"]).into(),
            key: String::new(),
            model: text(&p["model"]).into(),
            context: p["context"].to_string(),
            tools: if tools.is_empty() { "native".into() } else { tools.into() },
            vision: p["vision"] == true,
            has_key: p["has_key"] == true,
            probe: (String::new(), SOFT),
            models: Vec::new(),
            listing: 0,
        }
    }

    fn value(&self) -> Value {
        json!({"name": self.name, "type": self.kind, "url": self.url, "key": self.key, "model": self.model,
               "context": self.context, "tools": self.tools, "vision": self.vision})
    }
}

#[derive(Default, PartialEq)]
enum HubView {
    #[default]
    Results,
    Files,
    Readme,
    Mine,
    Downloads,
}

#[derive(Default)]
pub struct Hub {
    pub open: bool,
    pub error: String,
    query: String,
    format: Option<&'static str>,
    sort: Option<&'static str>,
    size: Option<&'static str>,
    view: HubView,
    repo: String,
    results: Vec<Value>,
    files: Vec<Value>,
    /// How many parameters the open repository's model has, as 7.6B
    params: String,
    active: String,
    /// The model card of the open repository, already parsed
    readme: Option<Vec<crate::markdown::Block>>,
    local: Vec<Value>,
    note: String,
    searches: u64,
}

#[derive(Default)]
pub struct SettingsDialog {
    pub open: bool,
    pub instructions: String,
    pub editing_instructions: bool,
    /// Memory of every chat and of the open one
    pub memory: [String; 2],
    pub editing_memory: [bool; 2],
    pub step_limit: String,
    hf_token: String,
    phone_url: String,
    qr: Option<TextureHandle>,
}

const FORMATS: [(&str, &str); 6] = [("gguf", "GGUF"), ("", "All formats"), ("safetensors", "Safetensors"),
                                    ("mlx", "MLX"), ("onnx", "ONNX"), ("pytorch", "PyTorch")];
const SORTS: [(&str, &str); 4] = [("downloads", "Most downloaded"), ("trendingScore", "Trending"),
                                  ("likes", "Most liked"), ("lastModified", "Recently updated")];
const SIZES: [(&str, &str); 6] = [("", "Any size"), ("s3", "Up to 3B"), ("s8", "3B – 8B"), ("s14", "8B – 14B"),
                                  ("s35", "14B – 35B"), ("big", "Over 35B")];

fn rate(bytes: f64) -> String {
    if bytes >= 1e6 { format!("{:.1} MB/s", bytes / 1e6) } else { format!("{:.0} KB/s", bytes / 1e3) }
}

/// Speed over the last seconds, one bar per second under the line
fn speed_graph(ui: &mut Ui, history: &[Value]) {
    let width = ui.available_width();
    let (rect, _) = ui.allocate_exact_size(egui::vec2(width, 70.0), Sense::hover());
    let painter = ui.painter_at(rect);
    painter.rect(rect, 6.0, RAISED, egui::Stroke::new(1.0, LINE), egui::StrokeKind::Inside);
    let mut values = vec![0.0; 90usize.saturating_sub(history.len())];
    values.extend(history.iter().map(|v| v.as_f64().unwrap_or(0.0)));
    let top = values.iter().cloned().fold(1.0, f64::max);
    let step = rect.width() / (values.len().max(2) - 1) as f32;
    let point = |i: usize, v: f64| egui::pos2(rect.left() + i as f32 * step, rect.bottom() - 2.0 - (v / top) as f32 * (rect.height() - 6.0));
    for (i, v) in values.iter().enumerate() {
        painter.line_segment([egui::pos2(point(i, *v).x, rect.bottom() - 1.0), point(i, *v)],
                             egui::Stroke::new(step.max(1.0), soft_fill(ACCENT)));
    }
    painter.add(egui::Shape::line(values.iter().enumerate().map(|(i, v)| point(i, *v)).collect(),
                                  egui::Stroke::new(1.5, ACCENT)));
}

fn gb(bytes: f64) -> String {
    if bytes >= 1e9 {
        format!("{:.1} GB", bytes / 1e9)
    } else if bytes >= 1e6 {
        format!("{:.0} MB", bytes / 1e6)
    } else {
        format!("{:.0} KB", (bytes / 1e3).ceil())
    }
}

fn compact(n: f64) -> String {
    if n >= 1e6 {
        format!("{:.1}M", n / 1e6).replace(".0M", "M")
    } else if n >= 1e3 {
        format!("{:.1}K", n / 1e3).replace(".0K", "K")
    } else {
        format!("{n:.0}")
    }
}

fn modal(ctx: &egui::Context, name: &str, width: f32, add: impl FnOnce(&mut Ui)) -> bool {
    let limit = ctx.screen_rect().width() * 0.92;
    egui::Modal::new(egui::Id::new(name))
        .backdrop_color(Color32::from_rgba_unmultiplied(5, 7, 10, 200))
        .frame(frame(SURFACE, LINE_STRONG, 16, 0).inner_margin(Margin { left: 22, right: 22, top: 12, bottom: 20 }))
        .show(ctx, |ui| {
            ui.set_width(width.min(limit));
            add(ui);
        })
        .should_close()
}

/// Buttons at the right end of a row.
pub fn buttons_row(ui: &mut Ui, add: impl FnOnce(&mut Ui)) {
    let size = egui::vec2(ui.available_width(), 30.0);
    ui.allocate_ui_with_layout(size, egui::Layout::right_to_left(egui::Align::Center), add);
}

/// The title of a dialog and its close button.
fn head(ui: &mut Ui, title: &str) -> bool {
    let mut close = false;
    ui.horizontal(|ui| {
        ui.set_height(34.0);
        ui.label(bold(title, 14.0));
        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
            close = icon_button(ui, icon::X, "Close").clicked();
        });
    });
    close
}

fn field(ui: &mut Ui, label: &str, value: &mut String, hint: &str, password: bool) -> egui::Response {
    ui.label(RichText::new(label).size(12.0).color(SOFT));
    ui.add(egui::TextEdit::singleline(value).hint_text(hint).password(password).desired_width(f32::INFINITY)
        .margin(FIELD))
}

/// One row of Settings: a title, its explanation and a control on the right.
pub fn setting(ui: &mut Ui, title: &str, detail: &str, control: impl FnOnce(&mut Ui)) {
    let width = ui.available_width();
    ui.horizontal(|ui| {
        ui.vertical(|ui| {
            ui.set_width(width * 0.62);
            ui.spacing_mut().item_spacing.y = 0.0;
            ui.label(title);
            ui.add(egui::Label::new(dim(detail)).wrap());
        });
        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), control);
    });
}

impl App {
    pub fn draw_dialogs(&mut self, ctx: &egui::Context) {
        if self.settings.open {
            self.draw_settings(ctx);
        }
        if self.hub.open {
            self.draw_hub(ctx);
        }
        if self.profile.is_some() {
            self.draw_profile(ctx);
        }
        if let Some(picture) = &self.shot {
            let screen = ctx.screen_rect().size() * 0.96;
            let shown = egui::Modal::new(egui::Id::new("shot")).frame(egui::Frame::new()).show(ctx, |ui| {
                ui.add(egui::Image::new(picture).max_size(screen).sense(Sense::click()))
                    .on_hover_cursor(egui::CursorIcon::ZoomOut).clicked()
            });
            if shown.inner || shown.should_close() {
                self.shot = None;
            }
        }
        self.draw_confirm(ctx);
    }

    fn draw_confirm(&mut self, ctx: &egui::Context) {
        let Some(confirm) = &self.confirm else { return };
        let mut answer = None;
        let closed = modal(ctx, "confirm", 376.0, |ui| {
            ui.add_space(8.0);
            ui.label(bold(confirm.title.as_str(), 15.0));
            ui.add(egui::Label::new(RichText::new(&confirm.text).color(SOFT)).wrap());
            ui.add_space(10.0);
            buttons_row(ui, |ui| {
                if primary(ui, &confirm.action).clicked() {
                    answer = Some(true);
                }
                if ghost(ui, "Cancel").clicked() {
                    answer = Some(false);
                }
            });
        });
        if closed {
            answer = Some(false);
        }
        if let Some(yes) = answer {
            if let Some(confirm) = self.confirm.take() {
                if yes {
                    (confirm.then)(self);
                }
            }
        }
    }

    // -- model profiles ---------------------------------------------------------
    pub fn list_models(&mut self) {
        let Some(form) = &mut self.profile else { return };
        form.listing += 1;
        let mine = form.listing;
        form.probe = ("Connecting…".into(), SOFT);
        let body = json!({"profile": form.value(), "old_name": form.editing});
        self.api.call("/api/profile/inspect", Some(body), move |app, result| {
            let Some(form) = app.profile.as_mut().filter(|f| f.listing == mine) else { return };
            match result {
                Ok(data) => {
                    let context = data["context"].as_u64().filter(|c| *c > 0);
                    if let Some(context) = context {
                        form.context = context.to_string();
                    }
                    if data["vision"] == true {
                        form.vision = true;
                    }
                    form.models = list(&data["models"]).iter().map(|m| text(m).to_owned()).collect();
                    if form.model.is_empty() && form.models.len() == 1 {
                        form.model = form.models[0].clone();
                    }
                    let n = form.models.len();
                    let mut line = format!("Connected. {n} model(s){}", if n > 0 { "; click one to use it" } else { "" });
                    if let Some(context) = context {
                        line += &format!(". Server context: {context}");
                    }
                    form.probe = (line, OK);
                }
                Err(error) => {
                    form.models.clear();
                    form.probe = (error, BAD);
                }
            }
        });
    }

    fn draw_profile(&mut self, ctx: &egui::Context) {
        let Some(mut form) = self.profile.take() else { return };
        let (mut close, mut test, mut save, mut delete) = (false, false, false, false);
        close |= modal(ctx, "profile", 516.0, |ui| {
            close |= head(ui, "Configure model");
            ui.columns(2, |half| {
                field(&mut half[0], "Name", &mut form.name, "", false);
                half[1].label(RichText::new("Type").size(12.0).color(SOFT));
                let kinds = [("openai", "OpenAI compatible"), ("ollama", "Ollama"), ("anthropic", "Claude API")];
                let shown = kinds.iter().find(|k| k.0 == form.kind).map_or("", |k| k.1);
                let width = half[1].available_width();
                egui::ComboBox::from_id_salt("type").width(width).selected_text(shown).show_ui(&mut half[1], |ui| {
                    for (value, label) in kinds {
                        if ui.selectable_label(form.kind == value, label).clicked() {
                            form.kind = value.into();
                            test = true;
                        }
                    }
                });
            });
            test |= field(ui, "Server URL", &mut form.url, "", false).lost_focus();
            let hint = if form.has_key { "Stored. Leave empty to keep it" } else { "Only if the server asks for one" };
            let key = field(ui, "API key", &mut form.key, hint, true);
            test |= key.lost_focus() && !form.key.is_empty();
            ui.columns(2, |half| {
                field(&mut half[0], "Model", &mut form.model, "Empty: the server decides", false);
                field(&mut half[1], "Context (tokens, auto)", &mut form.context, "", false)
                    .on_hover_text("Replaced by the server's own figure when it reports one");
            });
            ui.label(RichText::new("Tools").size(12.0).color(SOFT));
            let tools = [("native", "Native"), ("text", "Text based (for models without tool support)")];
            let shown = tools.iter().find(|k| k.0 == form.tools).map_or("", |k| k.1);
            egui::ComboBox::from_id_salt("tools").width(ui.available_width()).selected_text(shown).show_ui(ui, |ui| {
                for (value, label) in tools {
                    if ui.selectable_label(form.tools == value, label).clicked() {
                        form.tools = value.into();
                    }
                }
            });
            toggle(ui, &mut form.vision, "Understands images", "Sent as they are, without a text report", ACCENT, false);
            if !form.probe.0.is_empty() {
                ui.add(egui::Label::new(RichText::new(&form.probe.0).size(12.0).color(form.probe.1)).wrap());
            }
            if !form.models.is_empty() {
                frame(SURFACE, LINE, 8, 2).show(ui, |ui| {
                    egui::ScrollArea::vertical().max_height(180.0).show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        for model in &form.models {
                            let color = if *model == form.model { ACCENT } else { TEXT };
                            if ui.selectable_label(false, RichText::new(model).size(12.0).color(color)).clicked() {
                                form.model = model.clone();
                            }
                        }
                    });
                });
            }
            ui.add_space(10.0);
            ui.horizontal(|ui| {
                if form.editing.is_some() {
                    delete = link(ui, "Delete model").clicked();
                }
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    save = primary(ui, "Save").clicked();
                    test |= ghost(ui, "Test connection").clicked();
                });
            });
        });
        if delete {
            let name = form.editing.clone().unwrap_or_default();
            self.confirm = Some(Confirm::new("Delete model", format!("The configuration of “{name}” will be deleted."),
                "Delete", move |app| app.send_then("/api/profile/delete", json!({"name": name}), |app, _| app.refresh())));
            return;
        }
        if close {
            return;
        }
        if save {
            if form.name.trim().is_empty() || form.url.trim().is_empty() {
                form.probe = ("Name and server URL are required".into(), BAD);
            } else {
                let body = json!({"profile": form.value(), "old_name": form.editing});
                let name = form.name.trim().to_owned();
                self.api.call("/api/profile", Some(body), move |app, result| match result {
                    Ok(_) => {
                        app.profile = None;
                        app.forget_probe();
                        app.settings_change(json!({"active": name}));
                    }
                    Err(error) => {
                        if let Some(form) = &mut app.profile {
                            form.probe = (error, BAD);
                        }
                    }
                });
            }
        }
        self.profile = Some(form);
        if test {
            self.list_models();
        }
    }

    // -- models from Hugging Face ----------------------------------------------
    pub fn open_hub(&mut self) {
        self.hub.open = true;
        if self.hub.results.is_empty() {
            self.search_hub();
        }
    }

    fn search_hub(&mut self) {
        self.hub.searches += 1;
        let mine = self.hub.searches;
        self.hub.view = HubView::Results;
        self.hub.error.clear();
        self.hub.note = "Searching…".into();
        let body = json!({"query": self.hub.query, "format": self.hub.format.unwrap_or("gguf"),
                          "sort": self.hub.sort.unwrap_or("downloads"), "size": self.hub.size.unwrap_or("")});
        // Only the latest search may draw: an older, slower reply must not replace it
        self.api.call("/api/hub/search", Some(body), move |app, result| {
            if app.hub.searches != mine {
                return;
            }
            match result {
                Ok(data) => {
                    app.hub.results = list(&data["models"]).to_vec();
                    app.hub.note = if app.hub.results.is_empty() { "No models found.".into() } else { String::new() };
                }
                Err(error) => {
                    app.hub.results.clear();
                    app.hub.note = error;
                }
            }
        });
    }

    fn show_files(&mut self, repo: String) {
        self.hub.searches += 1;
        self.hub.view = HubView::Files;
        self.hub.repo = repo.clone();
        self.hub.files.clear();
        self.hub.params.clear();
        self.hub.active.clear();
        self.hub.readme = None;
        self.hub.note = "Reading the files…".into();
        self.api.call("/api/hub/files", Some(json!({"repo": repo})), move |app, result| {
            if app.hub.repo != repo || app.hub.view != HubView::Files {
                return;
            }
            match result {
                Ok(data) => {
                    app.hub.files = list(&data["files"]).to_vec();
                    app.hub.params = text(&data["params"]).to_owned();
                    app.hub.active = text(&data["active"]).to_owned();
                    app.hub.note.clear();
                }
                Err(error) => app.hub.note = error,
            }
        });
    }

    fn show_readme(&mut self) {
        let repo = self.hub.repo.clone();
        self.hub.view = HubView::Readme;
        self.hub.readme = None;
        self.hub.note = "Reading the README…".into();
        self.api.call("/api/hub/readme", Some(json!({"repo": repo})), move |app, result| {
            if app.hub.repo != repo || app.hub.view != HubView::Readme {
                return;
            }
            match result {
                Ok(data) => {
                    let value = text(&data["text"]);
                    if value.is_empty() {
                        app.hub.note = "This repository has no README.".into();
                    } else {
                        app.hub.readme = Some(crate::markdown::parse(value));
                        app.hub.note.clear();
                    }
                }
                Err(error) => app.hub.note = error,
            }
        });
    }

    pub fn reload_files(&mut self) {
        if self.hub.view == HubView::Files && !self.hub.repo.is_empty() {
            self.show_files(self.hub.repo.clone());
        }
    }

    fn show_mine(&mut self) {
        self.hub.searches += 1;
        self.hub.view = HubView::Mine;
        self.hub.error.clear();
        self.hub.local.clear();
        self.hub.note = "Reading…".into();
        self.api.call("/api/hub/local", Some(json!({})), |app, result| match result {
            Ok(data) => {
                app.hub.local = list(&data["models"]).to_vec();
                app.hub.note = if app.hub.local.is_empty() { "Nothing downloaded yet.".into() } else { String::new() };
            }
            Err(error) => app.hub.note = error,
        });
    }

    fn download_file(&mut self, name: String) {
        self.hub.error.clear();
        let body = json!({"repo": self.hub.repo, "name": name});
        self.api.call("/api/hub/download", Some(body), |app, result| match result {
            Ok(_) => {
                app.download = json!({"running": true});
            }
            Err(error) => app.hub.error = error,
        });
    }

    fn use_file(&mut self, name: String) {
        let body = json!({"repo": self.hub.repo, "name": name});
        self.api.call("/api/hub/use", Some(body), |app, result| match result {
            Ok(_) => {
                app.hub.open = false;
                app.refresh();
                app.say("Model added. It loads with your next message", false);
            }
            Err(error) => app.hub.error = error,
        });
    }

    fn delete_download(&mut self, repo: String) {
        self.confirm = Some(Confirm::new("Delete download",
            format!("All downloaded files of “{repo}” will be deleted for good."), "Delete", move |app| {
                app.api.call("/api/hub/delete", Some(json!({"repo": repo})), |app, result| match result {
                    Ok(_) => {
                        app.refresh();
                        app.show_mine();
                    }
                    Err(error) => app.hub.error = error,
                });
            }));
    }

    fn draw_hub(&mut self, ctx: &egui::Context) {
        let mut close = false;
        let height = ctx.screen_rect().height() * 0.84 - 60.0;
        enum Do {
            Search,
            Mine,
            Downloads,
            Back,
            ToFiles,
            Readme,
            Files(String),
            Download(String),
            Use(String),
            Delete(String),
            Cancel,
        }
        let mut todo = None;
        let escaped = modal(ctx, "hub", 800.0, |ui| {
            ui.set_height(height);
            close |= head(ui, "Models on Hugging Face");
            if self.hub.view == HubView::Results {
                ui.horizontal(|ui| {
                    let query = ui.add(egui::TextEdit::singleline(&mut self.hub.query).hint_text("Search models…").margin(FIELD)
                        .desired_width(ui.available_width() - 610.0));
                    if query.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter)) {
                        todo = Some(Do::Search);
                    }
                    for (salt, chosen, options) in [("format", &mut self.hub.format, &FORMATS[..]),
                                                    ("sort", &mut self.hub.sort, &SORTS[..]),
                                                    ("size", &mut self.hub.size, &SIZES[..])] {
                        let current = chosen.unwrap_or(options[0].0);
                        let shown = options.iter().find(|o| o.0 == current).map_or("", |o| o.1);
                        egui::ComboBox::from_id_salt(salt).selected_text(shown).show_ui(ui, |ui| {
                            for (value, label) in options {
                                if ui.selectable_label(current == *value, *label).clicked() {
                                    *chosen = Some(*value);
                                    todo = Some(Do::Search);
                                }
                            }
                        });
                    }
                    if primary(ui, "Search").clicked() {
                        todo = Some(Do::Search);
                    }
                    if ghost(ui, "On this PC").clicked() {
                        todo = Some(Do::Mine);
                    }
                    if ghost(ui, "Downloads").clicked() {
                        todo = Some(Do::Downloads);
                    }
                });
            } else {
                ui.horizontal(|ui| {
                    if ghost(ui, "Back").clicked() {
                        todo = Some(if self.hub.view == HubView::Readme { Do::ToFiles } else { Do::Back });
                    }
                    let title = match self.hub.view {
                        HubView::Mine => "On this PC",
                        HubView::Downloads => "Downloads",
                        _ => self.hub.repo.as_str(),
                    };
                    ui.label(bold(title, 13.5));
                    if matches!(self.hub.view, HubView::Files | HubView::Readme) {
                        if !self.hub.params.is_empty() {
                            kbd(ui, &format!("{} parameters", self.hub.params));
                        }
                        if !self.hub.active.is_empty() {
                            kbd(ui, &format!("{} active", self.hub.active));
                        }
                    }
                    if self.hub.view == HubView::Files && !self.hub.files.is_empty() {
                        let total: f64 = self.hub.files.iter().filter_map(|f| f["size"].as_f64()).sum();
                        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                            if ghost(ui, &format!("Download all ({})", gb(total))).clicked() {
                                todo = Some(Do::Download(String::new()));
                            }
                            if ghost(ui, "README").clicked() {
                                todo = Some(Do::Readme);
                            }
                        });
                    }
                });
            }
            if !self.hub.error.is_empty() {
                ui.add(egui::Label::new(RichText::new(&self.hub.error).size(12.0).color(BAD)).wrap());
            }
            let running = self.download["running"] == true && self.hub.view != HubView::Downloads;
            let room = ui.available_height() - if running { 40.0 } else { 0.0 };
            egui::ScrollArea::vertical().id_salt("hub-list").max_height(room).auto_shrink([false, false]).show(ui, |ui| {
                if !self.hub.note.is_empty() {
                    ui.label(dim(self.hub.note.as_str()));
                    return;
                }
                let row = |ui: &mut Ui, title: &str, detail: Vec<String>, side: &mut dyn FnMut(&mut Ui)| {
                    ui.horizontal(|ui| {
                        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                            side(ui);
                            ui.with_layout(egui::Layout::top_down(egui::Align::Min), |ui| {
                                ui.spacing_mut().item_spacing.y = 0.0;
                                ui.add(egui::Label::new(title).wrap());
                                ui.add_space(3.0);
                                ui.horizontal_wrapped(|ui| {
                                    ui.spacing_mut().item_spacing = egui::vec2(5.0, 3.0);
                                    for piece in &detail {
                                        kbd(ui, piece);
                                    }
                                });
                            });
                        });
                    });
                    let y = ui.cursor().top();
                    ui.painter().hline(ui.max_rect().x_range(), y, egui::Stroke::new(1.0, LINE));
                    ui.add_space(4.0);
                };
                match self.hub.view {
                    HubView::Results => for m in &self.hub.results {
                        let id = text(&m["id"]);
                        let mut parts = vec![format!("↓ {} downloads", compact(m["downloads"].as_f64().unwrap_or(0.0))),
                                             format!("♥ {}", compact(m["likes"].as_f64().unwrap_or(0.0)))];
                        if !text(&m["active"]).is_empty() {
                            parts.insert(0, format!("{} active", text(&m["active"])));
                        }
                        if !text(&m["params"]).is_empty() {
                            parts.insert(0, format!("{} parameters", text(&m["params"])));
                        }
                        parts.extend([text(&m["task"]), text(&m["updated"])].iter().filter(|p| !p.is_empty())
                            .map(|p| p.to_string()));
                        if m["gated"] != Value::Null && m["gated"] != false {
                            parts.push("gated: needs an account".into());
                        }
                        let top = ui.cursor().top();
                        row(ui, id, parts, &mut |ui| {
                            for format in list(&m["formats"]) {
                                tag(ui, text(format));
                            }
                        });
                        let rect = egui::Rect::from_x_y_ranges(ui.max_rect().x_range(), top..=ui.cursor().top() - 4.0);
                        let click = ui.interact(rect, ui.id().with(("model", id)), Sense::click())
                            .on_hover_cursor(egui::CursorIcon::PointingHand);
                        if click.clicked() {
                            todo = Some(Do::Files(id.to_owned()));
                        }
                    },
                    HubView::Files => for f in &self.hub.files {
                        let name = text(&f["name"]);
                        let mut detail = Vec::new();
                        if !text(&f["quant"]).is_empty() {
                            detail.push(text(&f["quant"]).to_owned());
                        }
                        detail.push(gb(f["size"].as_f64().unwrap_or(0.0)));
                        if f["projector"] == true {
                            detail.push("image projector".into());
                        }
                        row(ui, name, detail, &mut |ui| {
                            if f["downloaded"] == true && f["usable"] == true {
                                if primary(ui, "Use").clicked() {
                                    todo = Some(Do::Use(name.to_owned()));
                                }
                            } else if f["downloaded"] == true {
                                ui.label(dim("Downloaded"));
                            } else if ui.button("Download").clicked() {
                                todo = Some(Do::Download(name.to_owned()));
                            }
                            if !text(&f["format"]).is_empty() {
                                tag(ui, text(&f["format"]));
                            }
                        });
                    },
                    HubView::Readme => {
                        if let Some(blocks) = &self.hub.readme {
                            crate::markdown::show(ui, blocks, egui::Id::new("readme"));
                        }
                    }
                    HubView::Downloads => {
                        let d = &self.download;
                        let number = |key: &str| d[key].as_f64().unwrap_or(0.0);
                        let active = d["running"] == true;
                        ui.label(bold(if active { rate(number("speed")) } else { "Nothing downloading".into() }, 26.0));
                        if active {
                            let (done, total) = (number("done"), number("total"));
                            let fraction = if total > 0.0 { (done / total) as f32 } else { 0.0 };
                            ui.add(egui::Label::new(dim(text(&d["label"]))).wrap());
                            ui.add_space(4.0);
                            ui.add(egui::ProgressBar::new(fraction).desired_height(6.0).fill(ACCENT));
                            ui.add_space(6.0);
                            ui.horizontal_wrapped(|ui| {
                                ui.spacing_mut().item_spacing = egui::vec2(5.0, 3.0);
                                let mut pieces = vec![format!("{}%", (fraction * 100.0).floor()),
                                                      format!("{} of {}", gb(done), gb(total))];
                                if !d["eta"].is_null() {
                                    pieces.push(format!("{} left", duration(number("eta"))));
                                }
                                pieces.push(format!("{} elapsed", duration(number("elapsed"))));
                                if number("average") > 0.0 {
                                    pieces.push(format!("average {}", rate(number("average"))));
                                }
                                if number("peak") > 0.0 {
                                    pieces.push(format!("peak {}", rate(number("peak"))));
                                }
                                if d["queued"].as_u64().unwrap_or(0) > 0 {
                                    pieces.push(format!("{} waiting", d["queued"]));
                                }
                                for piece in &pieces {
                                    kbd(ui, piece);
                                }
                            });
                            ui.add_space(8.0);
                            speed_graph(ui, list(&d["history"]));
                            ui.label(dim("Speed over the last 90 seconds"));
                            ui.add_space(8.0);
                            if ghost(ui, "Stop").clicked() {
                                todo = Some(Do::Cancel);
                            }
                            ui.add_space(8.0);
                            caption(ui, "Files");
                            for f in list(&d["files"]) {
                                let (done, size) = (f["done"].as_f64().unwrap_or(0.0), f["size"].as_f64().unwrap_or(0.0));
                                let state = match text(&f["state"]) {
                                    "downloading" => "Downloading", "checking" => "Checking", "done" => "Done",
                                    "partial" => "Partial", _ => "Waiting",
                                };
                                ui.add_space(4.0);
                                ui.add(egui::Label::new(text(&f["name"])).wrap());
                                ui.horizontal_wrapped(|ui| {
                                    ui.spacing_mut().item_spacing = egui::vec2(5.0, 3.0);
                                    kbd(ui, state);
                                    kbd(ui, &format!("{} of {}", gb(done), gb(size)));
                                });
                                ui.add(egui::ProgressBar::new(if size > 0.0 { (done / size) as f32 } else { 0.0 })
                                    .desired_height(5.0).fill(ACCENT));
                                ui.add_space(4.0);
                            }
                        }
                        let waiting: Vec<&Value> = list(&d["jobs"]).iter().filter(|j| text(&j["state"]) == "waiting").collect();
                        if !waiting.is_empty() {
                            ui.add_space(10.0);
                            caption(ui, "Waiting");
                            for job in waiting {
                                ui.add_space(4.0);
                                ui.add(egui::Label::new(text(&job["label"])).wrap());
                                ui.horizontal_wrapped(|ui| kbd(ui, &gb(job["total"].as_f64().unwrap_or(0.0))));
                            }
                        }
                        if !list(&d["recent"]).is_empty() {
                            ui.add_space(10.0);
                            caption(ui, "Finished");
                            for r in list(&d["recent"]) {
                                ui.add_space(4.0);
                                ui.add(egui::Label::new(text(&r["label"])).wrap());
                                ui.horizontal_wrapped(|ui| {
                                    ui.spacing_mut().item_spacing = egui::vec2(5.0, 3.0);
                                    kbd(ui, match text(&r["outcome"]) { "finished" => "Finished", "failed" => "Failed", _ => "Stopped" });
                                    kbd(ui, &gb(r["total"].as_f64().unwrap_or(0.0)));
                                    if r["seconds"].as_f64().unwrap_or(0.0) > 0.0 {
                                        kbd(ui, &duration(r["seconds"].as_f64().unwrap_or(0.0)));
                                    }
                                    if r["average"].as_f64().unwrap_or(0.0) > 0.0 {
                                        kbd(ui, &format!("average {}", rate(r["average"].as_f64().unwrap_or(0.0))));
                                    }
                                });
                                if !text(&r["error"]).is_empty() {
                                    ui.add(egui::Label::new(RichText::new(text(&r["error"])).size(11.5).color(BAD)).wrap());
                                }
                            }
                        }
                    }
                    HubView::Mine => for m in &self.hub.local {
                        let id = text(&m["id"]);
                        row(ui, id, vec![gb(m["size"].as_f64().unwrap_or(0.0))], &mut |ui| {
                            if danger(ui, "Delete").clicked() {
                                todo = Some(Do::Delete(id.to_owned()));
                            }
                            if ui.button("Open").clicked() {
                                todo = Some(Do::Files(id.to_owned()));
                            }
                        });
                    },
                }
            });
            if running {
                let d = &self.download;
                let (done, total) = (d["done"].as_f64().unwrap_or(0.0), d["total"].as_f64().unwrap_or(0.0));
                let waiting = d["queued"].as_u64().unwrap_or(0);
                let mut line = format!("{} · {} of {}", text(&d["label"]), gb(done), gb(total));
                if d["speed"].as_f64().unwrap_or(0.0) > 0.0 {
                    line += &format!(" · {}", rate(d["speed"].as_f64().unwrap_or(0.0)));
                }
                if let Some(eta) = d["eta"].as_f64() {
                    line += &format!(" · {} left", duration(eta));
                }
                if waiting > 0 {
                    line += &format!(" · {waiting} waiting");
                }
                ui.horizontal(|ui| {
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        if ghost(ui, "Stop").clicked() {
                            todo = Some(Do::Cancel);
                        }
                        ui.add(egui::ProgressBar::new(if total > 0.0 { (done / total) as f32 } else { 0.0 })
                            .desired_width(180.0).desired_height(6.0).fill(ACCENT));
                        let label = ui.add(egui::Label::new(RichText::new(line).size(12.0)).truncate().sense(Sense::click()))
                            .on_hover_cursor(egui::CursorIcon::PointingHand);
                        if label.clicked() {
                            todo = Some(Do::Downloads);
                        }
                    });
                });
            }
        });
        if close || (escaped && self.confirm.is_none()) {
            self.hub.open = false;
        }
        match todo {
            Some(Do::Search) => self.search_hub(),
            Some(Do::Mine) => self.show_mine(),
            Some(Do::Downloads) => {
                self.hub.searches += 1;
                self.hub.view = HubView::Downloads;
                self.hub.error.clear();
                self.hub.note.clear();
            }
            Some(Do::Back) => {
                self.hub.view = HubView::Results;
                self.hub.repo.clear();
                self.hub.error.clear();
                self.hub.note = if self.hub.results.is_empty() { "No models found.".into() } else { String::new() };
            }
            Some(Do::ToFiles) => {
                self.hub.view = HubView::Files;
                self.hub.note.clear();
            }
            Some(Do::Readme) => self.show_readme(),
            Some(Do::Files(id)) => self.show_files(id),
            Some(Do::Download(name)) => self.download_file(name),
            Some(Do::Use(name)) => self.use_file(name),
            Some(Do::Delete(id)) => self.delete_download(id),
            Some(Do::Cancel) => self.send_then("/api/hub/cancel", json!({}), |_, _| {}),
            None => {}
        }
    }

    // -- settings ----------------------------------------------------------------
    pub fn phone_picture(&mut self) {
        let phone = &self.state["phone"];
        let url = text(&phone["url"]).to_owned();
        if phone["running"] != true {
            self.settings.qr = None;
            self.settings.phone_url.clear();
        } else if url != self.settings.phone_url {
            self.settings.phone_url = url;
            self.api.bytes("/api/phone/qr", |app, data| {
                app.settings.qr = data.and_then(|d| texture(&app.ctx, &d));
            });
        }
    }

    pub fn app_setting(&mut self, name: &str, value: Value) {
        self.api.call("/api/app-settings", Some(json!({name: value})), |app, result| {
            if let Err(error) = result {
                app.fail(error);
            }
            app.refresh();
        });
    }

    fn set_phone(&mut self, enabled: bool, renew: bool) {
        self.api.call("/api/phone", Some(json!({"enabled": enabled, "renew": renew})), |app, result| {
            if let Err(error) = result {
                app.fail(error);
            }
            app.refresh();
        });
    }

    fn draw_settings(&mut self, ctx: &egui::Context) {
        let mut close = false;
        let height = ctx.screen_rect().height() * 0.92 - 70.0;
        let escaped = modal(ctx, "settings", 516.0, |ui| {
            close |= head(ui, "Settings");
            egui::ScrollArea::vertical().id_salt("settings").max_height(height).min_scrolled_height(height).show(ui, |ui| {
                ui.set_width(ui.available_width());
                self.settings_body(ui);
            });
        });
        if close || (escaped && self.confirm.is_none()) {
            self.settings.open = false;
        }
    }

    fn settings_body(&mut self, ui: &mut Ui) {
        let switch = |app: &mut App, ui: &mut Ui, name: &str, title: &str, detail: &str| {
            let mut on = app.option(name) == true;
            if toggle(ui, &mut on, title, detail, ACCENT, false) {
                app.app_setting(name, json!(on));
            }
        };
        caption(ui, "General");
        switch(self, ui, "start_with_windows", "Start with Windows", "Launch Argos when you sign in");
        switch(self, ui, "start_minimized", "Start silently", "At sign-in, stay in the background without a window");
        switch(self, ui, "keep_running", "Keep running when closed", "Reopening is instant; models stay loaded");
        setting(ui, "Desktop shortcut", "Opens Argos without any console", |ui| {
            if ghost(ui, "Create").clicked() {
                self.send_then("/api/system/shortcut", json!({}), |app, data| {
                    app.say(format!("Shortcut created: {}", text(&data["path"])), false);
                });
            }
        });

        ui.add_space(8.0);
        caption(ui, "Phone");
        let phone = self.state["phone"].clone();
        let mut running = phone["running"] == true;
        if toggle(ui, &mut running, "Access from your phone",
                  "Tailscale or the same Wi-Fi, while Argos is open. Whoever scans the code controls the agent", ACCENT, false) {
            self.set_phone(running, false);
        }
        if phone["running"] == true {
            ui.vertical_centered(|ui| {
                if let Some(qr) = &self.settings.qr {
                    ui.add(egui::Image::new(qr).fit_to_exact_size(egui::vec2(200.0, 200.0)).corner_radius(8));
                }
            });
            ui.add(egui::Label::new(dim(text(&phone["url"]))).wrap());
            ui.label(dim(if phone["via"] == "tailscale" {
                "Through Tailscale: the phone needs it turned on, and can be anywhere"
            } else {
                "Same Wi-Fi only: this PC has no Tailscale with HTTPS"
            }));
            if ghost(ui, "New code").clicked() {
                self.set_phone(true, true);
            }
        } else if !text(&phone["error"]).is_empty() {
            ui.add(egui::Label::new(dim(text(&phone["error"]))).wrap());
        }

        self.voice_settings(ui);

        ui.add_space(8.0);
        caption(ui, "Interface");
        setting(ui, "Animations", "Lower them while the GPU is busy elsewhere", |ui| {
            let modes = [("full", "Full"), ("calm", "Calm"), ("off", "Off")];
            let current = text(self.option("animations")).to_owned();
            let shown = modes.iter().find(|m| m.0 == current).map_or("Full", |m| m.1);
            egui::ComboBox::from_id_salt("animations").width(90.0).selected_text(shown).show_ui(ui, |ui| {
                for (value, label) in modes {
                    if ui.selectable_label(current == value, label).clicked() {
                        self.app_setting("animations", json!(value));
                    }
                }
            });
        });
        setting(ui, "Reactivity", "How much the particles follow the voices", |ui| {
            let mut value = self.voice.react.unwrap_or_else(|| self.option("reactivity").as_f64().unwrap_or(40.0));
            let chosen = crate::panels::slider(ui, &mut value, 0.0, 100.0, 5.0, 120.0);
            self.voice.react = Some(value);
            if chosen {
                self.state["app"]["reactivity"] = json!(value);
                self.app_setting("reactivity", json!(value));
            }
        });
        self.voice_switch(ui, "overlay", "Companion on the screen",
                          "Follows your voice and shows where it is going to click");
        switch(self, ui, "open_tools", "Open tool cards", "Show code, output and images without clicking");
        switch(self, ui, "enter_sends", "Enter sends", "Otherwise Ctrl+Enter sends");

        ui.add_space(8.0);
        caption(ui, "Agent");
        setting(ui, "Maximum steps", "Tool rounds before the agent pauses; 0 = no limit", |ui| {
            let field = ui.add(egui::TextEdit::singleline(&mut self.settings.step_limit).margin(FIELD).desired_width(80.0));
            if field.lost_focus() {
                let value = self.settings.step_limit.trim().to_owned();
                if value != self.option("step_limit").to_string() {
                    self.app_setting("step_limit", json!(value));
                }
            }
        });
        ui.label("Custom instructions");
        ui.label(dim("Markdown added to every chat, in any folder"));
        let field = egui::ScrollArea::vertical().id_salt("instructions").max_height(150.0).show(ui, |ui| {
            ui.add(egui::TextEdit::multiline(&mut self.settings.instructions).margin(FIELD).desired_rows(7).char_limit(20000)
                .desired_width(f32::INFINITY).hint_text("# How I want you to work"))
        }).inner;
        if field.changed() {
            self.settings.editing_instructions = true;
        }
        buttons_row(ui, |ui| {
            if ghost(ui, "Save").clicked() {
                let value = self.settings.instructions.clone();
                self.send_then("/api/instructions", json!({"text": value}), |app, _| {
                    app.settings.editing_instructions = false;
                    app.say("Instructions saved", false);
                    app.refresh();
                });
            }
            if ghost(ui, "Load .md file").clicked() {
                let api = self.api.clone();
                std::thread::spawn(move || {
                    let chosen = rfd::FileDialog::new().add_filter("Markdown", &["md", "markdown", "txt"]).pick_file();
                    let Some(path) = chosen else { return };
                    let content = std::fs::read(path).map(|d| String::from_utf8_lossy(&d).into_owned());
                    api.post(move |app| match content {
                        Ok(content) => {
                            app.settings.instructions = content;
                            app.settings.editing_instructions = true;
                            app.say("Loaded: press Save to use it", false);
                        }
                        Err(error) => app.say(error.to_string(), true),
                    });
                });
            }
        });
        for (i, scope, title, detail) in [
            (0, "global", "Memory", "What Argos keeps for every chat; it writes here by itself"),
            (1, "chat", "Memory of this chat", "Only the open conversation"),
        ] {
            ui.label(title);
            ui.label(dim(detail));
            let field = egui::ScrollArea::vertical().id_salt(scope).max_height(110.0).show(ui, |ui| {
                ui.add(egui::TextEdit::multiline(&mut self.settings.memory[i]).margin(FIELD).desired_rows(5)
                    .char_limit(6000).desired_width(f32::INFINITY))
            }).inner;
            if field.changed() {
                self.settings.editing_memory[i] = true;
            }
            buttons_row(ui, |ui| {
                if ghost(ui, "Save").clicked() {
                    let body = json!({"scope": scope, "text": self.settings.memory[i]});
                    self.send_then("/api/memory", body, move |app, _| {
                        app.settings.editing_memory[i] = false;
                        app.say("Memory saved", false);
                        app.refresh();
                    });
                }
            });
        }
        setting(ui, "MCP servers", "Extra tools, listed in mcp.json", |ui| {
            if ghost(ui, "Edit").clicked() {
                self.send_then("/api/system/mcp", json!({}), |_, _| {});
            }
        });
        let token = if self.config()["has_hf_token"] == true {
            "Saved. Empty and Save to remove it"
        } else {
            "For private or gated models"
        };
        setting(ui, "Hugging Face token", token, |ui| {
            if ghost(ui, "Save").clicked() {
                let value = std::mem::take(&mut self.settings.hf_token);
                self.send_then("/api/hub/token", json!({"token": value}), |app, _| app.refresh());
            }
            ui.add(egui::TextEdit::singleline(&mut self.settings.hf_token).margin(FIELD).password(true).desired_width(100.0));
        });

        ui.add_space(8.0);
        caption(ui, "System");
        let folder = text(self.option("data_folder")).to_owned();
        setting(ui, "Data folder", &folder, |ui| {
            if ghost(ui, "Open").clicked() {
                self.send_then("/api/system/folder", json!({}), |_, _| {});
            }
        });
        let version = format!("Version {}", text(self.option("version")));
        setting(ui, "Quit Argos", &version, |ui| {
            if danger(ui, "Quit").clicked() {
                self.settings.open = false;
                self.confirm = Some(Confirm::new("Quit Argos",
                    "The agent, the camera and the image model will stop.".into(), "Quit", |app| app.quit()));
            }
        });
    }
}
