//! The vision panel on the right and the log panel at the bottom.

use std::time::{Duration, Instant};

use eframe::egui::{self, Color32, Margin, RichText, Sense, TextureHandle, Ui};
use serde_json::{json, Value};

use crate::app::{list, text, texture, App};
use crate::theme::*;

#[derive(Default)]
pub struct Vision {
    pub open: bool,
    pub fullscreen: bool,
    pub confidence: f64,
    source: Option<&'static str>,
    frame: Option<TextureHandle>,
    qr: Option<TextureHandle>,
    report: String,
    next: Option<Instant>,
    asking: bool,
}

#[derive(Default)]
pub struct Logs {
    pub open: bool,
    vision: bool,
    text: String,
    offset: i64,
    next: Option<Instant>,
    asking: bool,
}

/// The page's range input. True when a new value has been chosen.
pub fn slider(ui: &mut Ui, value: &mut f64, low: f64, high: f64, step: f64, width: f32) -> bool {
    let (rect, response) = ui.allocate_exact_size(egui::vec2(width, 18.0), Sense::click_and_drag());
    let (left, right) = (rect.left() + 8.0, rect.right() - 8.0);
    if let Some(at) = response.interact_pointer_pos() {
        let part = ((at.x - left) / (right - left)).clamp(0.0, 1.0) as f64;
        *value = low + (part * (high - low) / step).round() * step;
    }
    let x = left + (right - left) * ((*value - low) / (high - low)).clamp(0.0, 1.0) as f32;
    let rail = egui::Rect::from_x_y_ranges(rect.x_range(), rect.center().y - 3.0..=rect.center().y + 3.0);
    let painter = ui.painter();
    painter.rect_filled(rail, 3.0, LINE_STRONG);
    painter.rect_filled(egui::Rect::from_min_max(rail.min, egui::pos2(x, rail.max.y)), 3.0, ACCENT);
    painter.circle_filled(egui::pos2(x, rect.center().y), 8.0, ACCENT);
    let chosen = response.clicked() || response.drag_stopped();
    response.on_hover_cursor(egui::CursorIcon::PointingHand);
    chosen
}

const SOURCES: [(&str, &str); 3] = [("0", "Webcam"), ("1", "Second camera"), ("iphone", "iPhone (Wi-Fi)")];

impl App {
    pub fn vision_status(&mut self, status: Value) {
        if status["running"] != true {
            self.vision.frame = None;
            if self.vision.fullscreen {
                self.fullscreen(false);
            }
        }
        if text(&status["phone_url"]).is_empty() {
            self.vision.qr = None;
        }
        self.state["vision"] = status;
    }

    /// Frames while the camera runs, the status otherwise. Returns when to look again.
    pub fn poll_vision(&mut self) -> Duration {
        let idle = Duration::from_secs(30);
        if self.state["vision"].is_null() || !(self.vision.open || self.vision.fullscreen) {
            return idle;
        }
        let now = Instant::now();
        let next = *self.vision.next.get_or_insert(now);
        if self.vision.asking || now < next {
            return next.saturating_duration_since(now).max(Duration::from_millis(30));
        }
        self.vision.asking = true;
        self.api.call("/api/vision/status", None, |app, result| {
            let Ok(status) = result else {
                app.vision.asking = false;
                app.vision.next = Some(Instant::now() + Duration::from_secs(3));
                return;
            };
            app.vision_status(status.clone());
            if status["running"] != true {
                app.vision.asking = false;
                app.vision.next = Some(Instant::now() + Duration::from_secs(1));
                return;
            }
            let phone = !text(&status["phone_url"]).is_empty();
            app.api.bytes("/api/vision/frame", move |app, data| {
                app.vision.asking = false;
                app.vision.next = Some(Instant::now() + Duration::from_millis(100));
                match data.and_then(|d| texture(&app.ctx, &d)) {
                    Some(frame) => {
                        app.vision.frame = Some(frame);
                        app.vision.qr = None;
                    }
                    None if phone && app.vision.qr.is_none() => {
                        app.vision.next = Some(Instant::now() + Duration::from_secs(1));
                        app.api.bytes("/api/vision/qr", |app, data| {
                            app.vision.qr = data.and_then(|d| texture(&app.ctx, &d));
                        });
                    }
                    None => {}
                }
            });
        });
        Duration::from_millis(100)
    }

    fn vision_action(&mut self, path: &str, body: Value) {
        self.send_then(path, body, |app, _| {
            app.vision.next = None;
        });
    }

    fn fullscreen(&mut self, on: bool) {
        self.vision.fullscreen = on;
        self.ctx.send_viewport_cmd(egui::ViewportCommand::Fullscreen(on));
    }

    pub fn draw_fullscreen(&mut self, ctx: &egui::Context) {
        let mut leave = ctx.input(|i| i.key_pressed(egui::Key::Escape));
        egui::CentralPanel::default().frame(egui::Frame::new().fill(Color32::BLACK)).show(ctx, |ui| {
            if let Some(frame) = &self.vision.frame {
                let room = ui.available_size();
                let size = frame.size_vec2();
                let fit = (room.x / size.x).min(room.y / size.y);
                let shown = ui.centered_and_justified(|ui| {
                    ui.add(egui::Image::new(frame).fit_to_exact_size(size * fit).sense(Sense::click()))
                });
                leave |= shown.inner.double_clicked();
            }
        });
        if leave {
            self.fullscreen(false);
        }
    }

    pub fn draw_vision(&mut self, ui: &mut Ui) {
        let status = self.state["vision"].clone();
        ui.horizontal(|ui| {
            ui.set_height(56.0);
            ui.label(bold("Vision", 14.0));
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if icon_button(ui, icon::X, "Close").clicked() {
                    self.vision.open = false;
                }
            });
        });
        egui::ScrollArea::vertical().id_salt("vision").auto_shrink([false, false]).show(ui, |ui| {
            let width = ui.available_width();
            let running = status["running"] == true;
            let (rect, _) = ui.allocate_exact_size(egui::vec2(width, width * 0.75), Sense::hover());
            ui.painter().rect(rect, 12.0, Color32::from_rgb(6, 8, 11), egui::Stroke::new(1.0, LINE),
                              egui::StrokeKind::Inside);
            if let Some(picture) = self.vision.frame.as_ref().or(self.vision.qr.as_ref()) {
                let size = picture.size_vec2();
                let fit = ((rect.width() - 8.0) / size.x).min((rect.height() - 8.0) / size.y);
                let at = egui::Rect::from_center_size(rect.center(), size * fit);
                let image = ui.place(at, egui::Image::new(picture).fit_to_exact_size(at.size()).sense(Sense::click()));
                if image.double_clicked() && running && self.vision.frame.is_some() {
                    self.fullscreen(true);
                }
            } else {
                let note = if !text(&status["error"]).is_empty() {
                    text(&status["error"]).to_owned()
                } else if !text(&status["phone_url"]).is_empty() {
                    format!("Open on the iPhone: {}", text(&status["phone_url"]))
                } else if running {
                    "Opening the camera…".into()
                } else {
                    "Camera off".into()
                };
                ui.place(rect.shrink(16.0), egui::Label::new(dim(format!("👁\n{note}"))).wrap());
            }
            if running {
                let at = egui::Rect::from_min_size(rect.right_top() + egui::vec2(-40.0, 8.0), egui::vec2(32.0, 32.0));
                let button = egui::Button::new(glyph(icon::EXPAND, 13.0, TEXT))
                    .fill(Color32::from_rgba_unmultiplied(6, 8, 11, 176));
                if ui.place(at, button).on_hover_text("Full screen (Esc to leave)").clicked() {
                    self.fullscreen(true);
                }
            }
            if let Some(labels) = status["labels"].as_object().filter(|l| !l.is_empty()) {
                ui.horizontal_wrapped(|ui| {
                    for (name, n) in labels {
                        frame(RAISED, LINE, 20, 0).inner_margin(Margin::symmetric(8, 2))
                            .show(ui, |ui| ui.label(RichText::new(format!("{n} × {name}")).size(11.5)));
                    }
                });
            }
            ui.horizontal(|ui| {
                let current = self.vision.source.unwrap_or("0");
                let shown = SOURCES.iter().find(|s| s.0 == current).map_or("", |s| s.1);
                egui::ComboBox::from_id_salt("source").width(width - 100.0).selected_text(shown).show_ui(ui, |ui| {
                    for (value, label) in SOURCES {
                        if ui.selectable_label(current == value, label).clicked() {
                            self.vision.source = Some(value);
                        }
                    }
                });
                if primary(ui, if running { "Turn off" } else { "Turn on" }).clicked() {
                    if running {
                        self.vision_action("/api/vision/stop", json!({}));
                    } else {
                        self.vision_action("/api/vision/start", json!({"source": current}));
                    }
                }
            });
            if ui.add_sized([width, 30.0], egui::Button::new("What do you see?").fill(Color32::TRANSPARENT)).clicked() {
                self.vision.report = "Looking… (the first time loads the models)".into();
                self.api.call("/api/vision/look", Some(json!({})), |app, result| {
                    app.vision.report = match result {
                        Ok(data) => text(&data["text"]).to_owned(),
                        Err(error) => error,
                    };
                });
            }
            self.downloads(ui, &status, width);
            if !self.vision.report.is_empty() {
                frame(SURFACE, LINE, 10, 0).show(ui, |ui| {
                    crate::markdown::scroll_text(ui, egui::Id::new("report"), &self.vision.report, SOFT, 260.0, 10);
                });
            }

            ui.add_space(12.0);
            ui.separator();
            ui.label(bold("Analysis", 13.0));
            caption(ui, "Detector");
            let detector = text(&self.config()["vision"]["detector"]).to_owned();
            let names: Vec<String> = list(&self.state["detectors"]).iter().map(|d| text(d).to_owned()).collect();
            let mut chosen = None;
            egui::ComboBox::from_id_salt("detector").width(width).selected_text(&detector).show_ui(ui, |ui| {
                for name in &names {
                    if ui.selectable_label(*name == detector, name).clicked() {
                        chosen = Some(name.clone());
                    }
                }
            });
            if let Some(name) = chosen {
                self.settings_change(json!({"vision": {"detector": name}}));
            }
            ui.add_space(4.0);
            caption(ui, &format!("Minimum confidence  {:.2}", self.vision.confidence));
            if slider(ui, &mut self.vision.confidence, 0.1, 0.9, 0.05, width) {
                self.settings_change(json!({"vision": {"confidence": self.vision.confidence}}));
            }
            for (key, title, detail) in [("ocr", "Read text", "OCR on the image"),
                                         ("describe", "Describe", "With the image model"),
                                         ("describer_gpu", "Use GPU", "For the image model"),
                                         ("attach_camera", "Attach camera", "To every message")] {
                let mut on = self.config()["vision"][key] == true;
                if toggle(ui, &mut on, title, detail, ACCENT, false) {
                    self.settings_change(json!({"vision": {key: on}}));
                }
            }
        });
    }

    fn downloads(&mut self, ui: &mut Ui, status: &Value, width: f32) {
        let model = &status["model"];
        let percent = |v: &Value| {
            let total = v["total"].as_f64().unwrap_or(0.0);
            if total > 0.0 { (v["done"].as_f64().unwrap_or(0.0) / total * 100.0) as u64 } else { 0 }
        };
        // Nothing to download when the main model sees by itself or another server describes
        let needed = model["missing"] == true && self.active_profile()["vision"] != true
            && text(&self.config()["vision"]["describer_url"]).is_empty();
        if needed {
            let running = model["running"] == true;
            let label = if running {
                format!("Downloading… {}%", percent(model))
            } else {
                format!("Download image model ({:.1} GB)", model["total"].as_f64().unwrap_or(0.0) / 1e9)
            };
            let button = egui::Button::new(bold(label, 13.0).color(ON_ACCENT)).fill(ACCENT);
            if ui.add_enabled_ui(!running, |ui| ui.add_sized([width, 30.0], button)).inner.clicked() {
                self.vision_action("/api/vision/download", json!({}));
            }
            if !text(&model["error"]).is_empty() {
                ui.add(egui::Label::new(RichText::new(text(&model["error"])).size(12.0).color(BAD)).wrap());
            }
        }
        let weights = &status["weights"];
        if weights["missing"] == true {
            let running = weights["running"] == true;
            let label = if running {
                format!("Downloading… {}%", percent(weights))
            } else if !text(&weights["error"]).is_empty() {
                text(&weights["error"]).to_owned()
            } else {
                "Download detector and OCR files".into()
            };
            let button = egui::Button::new(label).fill(Color32::TRANSPARENT).wrap();
            if ui.add_enabled_ui(!running, |ui| ui.add_sized([width, 30.0], button)).inner.clicked() {
                self.vision_action("/api/vision/weights", json!({}));
            }
        }
    }

    // -- logs --------------------------------------------------------------------
    pub fn toggle_logs(&mut self) {
        self.logs.open = !self.logs.open;
        self.log_alert = false;
        if self.logs.open {
            self.show_log(self.logs.vision);
        }
    }

    fn show_log(&mut self, vision: bool) {
        self.logs.vision = vision;
        self.logs.offset = -1;
        self.logs.text.clear();
        self.logs.next = None;
        self.logs.asking = false;
    }

    pub fn poll_logs(&mut self) -> Duration {
        if !self.logs.open {
            return Duration::from_secs(30);
        }
        let now = Instant::now();
        if !self.logs.asking && self.logs.next.is_none_or(|n| now >= n) {
            self.logs.asking = true;
            let vision = self.logs.vision;
            let path = format!("/api/logs?source={}&after={}", if vision { "vision" } else { "app" }, self.logs.offset);
            self.api.call(path, None, move |app, result| {
                if app.logs.vision != vision {
                    return;
                }
                app.logs.asking = false;
                app.logs.next = Some(Instant::now() + Duration::from_secs(1));
                let Ok(data) = result else { return };
                app.logs.text.push_str(text(&data["text"]));
                if app.logs.text.len() > 120_000 {
                    let mut cut = app.logs.text.len() - 120_000;
                    while !app.logs.text.is_char_boundary(cut) {
                        cut += 1;
                    }
                    app.logs.text.drain(..cut);
                }
                app.logs.offset = data["offset"].as_i64().unwrap_or(app.logs.offset);
            });
        }
        Duration::from_secs(1)
    }

    pub fn draw_logs(&mut self, ctx: &egui::Context) {
        egui::TopBottomPanel::bottom("logs").exact_height(ctx.screen_rect().height() * 0.46)
            .frame(egui::Frame::new().fill(CODE_BG).inner_margin(Margin::symmetric(12, 6)))
            .show(ctx, |ui| {
                ui.horizontal(|ui| {
                    for (vision, label) in [(false, "Application"), (true, "Image model")] {
                        if ui.selectable_label(self.logs.vision == vision, label).clicked() {
                            self.show_log(vision);
                        }
                    }
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        if icon_button(ui, icon::X, "Close").clicked() {
                            self.logs.open = false;
                        }
                        if ghost(ui, "Open in console").clicked() {
                            self.send_then("/api/system/terminal", json!({}), |_, _| {});
                        }
                        if ghost(ui, "Copy").clicked() {
                            ui.ctx().copy_text(self.logs.text.clone());
                            self.say("Log copied", false);
                        }
                    });
                });
                ui.separator();
                egui::ScrollArea::vertical().id_salt("log-text").stick_to_bottom(true).auto_shrink([false, false])
                    .show(ui, |ui| {
                        if self.logs.text.is_empty() {
                            ui.label(dim("Nothing logged yet."));
                        } else {
                            let body = RichText::new(&self.logs.text).monospace().color(SOFT);
                            ui.add(egui::Label::new(body).wrap());
                        }
                    });
            });
    }
}
