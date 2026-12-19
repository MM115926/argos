//! Talking with Argos: the bar with what it hears and says, the microphone button and its settings.

use std::time::Instant;

use eframe::egui::{self, RichText, Sense, Ui};
use serde_json::{json, Value};

use crate::app::{clock, list, text, App};
use crate::dialogs::{buttons_row, setting};
use crate::swarm::Swarm;
use crate::theme::*;

const TURNS: [(&str, &str); 4] =
    [("listening", "Listening"), ("thinking", "Working"), ("speaking", "Argos"), ("asking", "Yes or no?")];
const LANGUAGES: [(&str, &str); 32] = [
    ("", "The one in Windows"), ("ar", "Arabic"), ("bg", "Bulgarian"), ("hr", "Croatian"), ("cs", "Czech"),
    ("da", "Danish"), ("nl", "Dutch"), ("en", "English"), ("et", "Estonian"), ("fi", "Finnish"), ("fr", "French"),
    ("de", "German"), ("el", "Greek"), ("hi", "Hindi"), ("hu", "Hungarian"), ("id", "Indonesian"), ("it", "Italian"),
    ("ja", "Japanese"), ("ko", "Korean"), ("lv", "Latvian"), ("lt", "Lithuanian"), ("pl", "Polish"),
    ("pt", "Portuguese"), ("ro", "Romanian"), ("ru", "Russian"), ("sk", "Slovak"), ("sl", "Slovenian"),
    ("es", "Spanish"), ("sv", "Swedish"), ("tr", "Turkish"), ("uk", "Ukrainian"), ("vi", "Vietnamese"),
];
const HOLD: f32 = 0.3; // seconds: a shorter press is a click

pub struct Voice {
    /// The latest line of /api/voice/watch
    pub live: Value,
    pub orb: Swarm,
    pressed: Option<Instant>,
    holding: bool,
    shortcut: String,
    speed: f32,
    noticed: Option<Vec<String>>,
    next_status: Option<Instant>,
}

impl Default for Voice {
    fn default() -> Self {
        Voice { live: Value::Null, orb: Swarm::new(90), pressed: None, holding: false, shortcut: String::new(),
                speed: 1.0, noticed: None, next_status: None }
    }
}

impl App {
    fn voice_turn(&self) -> &str {
        text(&self.voice.live["turn"])
    }

    /// Everything that moves follows the voice.
    pub fn voice_live(&mut self, now: Value) {
        let turn = text(&now["turn"]).to_owned();
        let level = now["level"].as_f64().unwrap_or(0.0) as f32;
        for swarm in [&mut self.hero, &mut self.small, &mut self.mini, &mut self.voice.orb] {
            swarm.voice(&turn, level);
        }
        let error = text(&now["error"]);
        if !error.is_empty() && error != text(&self.voice.live["error"]) {
            self.say(error.to_owned(), true);
        }
        let learned = !self.voice.live["enrolling"].is_null() && now["enrolling"].is_null();
        let switched = (self.voice_turn() == "off") != (turn == "off");
        self.voice.live = now;
        if (learned || switched) && self.ready {
            self.refresh();
        }
    }

    fn voice_call(&mut self, path: &str, body: Value) {
        self.api.call(format!("/api/voice{path}"), Some(body), |app, result| match result {
            Ok(status) => app.voice_status(status),
            Err(error) => {
                app.fail(error);
                app.refresh();
            }
        });
    }

    /// The answer to every order, and part of /api/state.
    pub fn voice_status(&mut self, status: Value) {
        self.voice.shortcut = text(&status["settings"]["shortcut"]).into();
        self.voice.speed = status["settings"]["speed"].as_f64().unwrap_or(1.0) as f32;
        self.state["voice"] = status;
    }

    /// Reminders that came due since the last look.
    pub fn voice_notices(&mut self, notices: &Value) {
        let ids: Vec<String> = list(notices).iter().map(|n| text(&n["id"]).to_owned()).collect();
        if let Some(before) = &self.voice.noticed {
            if let Some(new) = list(notices).iter().rev().find(|n| !before.iter().any(|id| id == text(&n["id"]))) {
                let what = text(&new["text"]);
                let message = if what.is_empty() { "Time's up".to_owned() } else { format!("Reminder: {what}") };
                self.say(message, false);
            }
        }
        self.voice.noticed = Some(ids);
    }

    pub fn draw_voice_bar(&mut self, ui: &mut Ui) {
        let turn = self.voice_turn().to_owned();
        let Some((_, title)) = TURNS.iter().find(|t| t.0 == turn) else { return };
        let live = &self.voice.live;
        let words = text(&live[match turn.as_str() {
            "speaking" | "asking" => "said",
            "listening" => "partial",
            _ => "last",
        }]).to_owned();
        if turn == "thinking" && words.is_empty() {
            return;
        }
        let title = if live["dictating"] == true { "Dictating" } else { title };
        let mode = text(self.option("animations")).to_owned();
        let busy = self.streaming;
        frame(SIDE, LINE, 22, 0).show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.horizontal(|ui| {
                ui.add_space(4.0);
                self.voice.orb.show(ui, egui::vec2(44.0, 44.0), busy, &mode);
                ui.label(bold(title, 13.0));
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    ui.add_space(10.0);
                    if turn == "speaking" && ghost(ui, "Stop talking").clicked() {
                        self.voice_call("/hush", json!({}));
                    }
                    ui.with_layout(egui::Layout::left_to_right(egui::Align::Center), |ui| {
                        ui.add(egui::Label::new(RichText::new(words).size(13.0).color(SOFT)).truncate());
                    });
                });
            });
        });
        ui.add_space(6.0);
    }

    /// A click is heard once; held down, until it is released.
    pub fn draw_mic(&mut self, ui: &mut Ui) {
        let turn = self.voice_turn().to_owned();
        let (off, on) = (matches!(turn.as_str(), "" | "off" | "loading"), turn == "listening");
        let color = if on { ON_ACCENT } else if off { DIM } else { TEXT };
        let button = egui::Button::new(glyph(icon::MIC, 15.0, color)).fill(if on { ACCENT } else { RAISED })
            .stroke(egui::Stroke::NONE).corner_radius(10).sense(Sense::click_and_drag());
        let response = ui.add_sized(egui::vec2(32.0, 32.0), button).on_hover_text("Talk: click and speak, or hold it down");
        let down = response.is_pointer_button_down_on();
        if off {
            if response.clicked() {
                self.say("Turn on the voice in Settings", true);
            }
            return;
        }
        match (down, self.voice.pressed) {
            (true, None) => self.voice.pressed = Some(Instant::now()),
            (true, Some(since)) => {
                if !self.voice.holding && since.elapsed().as_secs_f32() >= HOLD {
                    self.voice.holding = true;
                    self.voice_call("/talk", json!({"on": true}));
                }
                ui.ctx().request_repaint_after(std::time::Duration::from_millis(50));
            }
            (false, Some(_)) => {
                self.voice.pressed = None;
                if std::mem::take(&mut self.voice.holding) {
                    self.voice_call("/talk", json!({"on": false}));
                } else {
                    self.voice_call("/listen", json!({}));
                }
            }
            // Pressed and released between two frames
            (false, None) if response.clicked() => self.voice_call("/listen", json!({})),
            _ => {}
        }
    }

    pub fn voice_switch(&mut self, ui: &mut Ui, name: &str, title: &str, detail: &str) {
        let mut on = self.state["voice"]["settings"][name] == true;
        if toggle(ui, &mut on, title, detail, ACCENT, false) {
            self.voice_call("", json!({name: on}));
        }
    }

    fn voice_choice(&mut self, ui: &mut Ui, name: &str, title: &str, detail: &str, choices: Vec<(Value, String)>) {
        setting(ui, title, detail, |ui| {
            let now = self.state["voice"]["settings"][name].clone();
            let shown = choices.iter().find(|c| c.0 == now).map_or_else(|| text(&now).to_owned(), |c| c.1.clone());
            let mut chosen = None;
            egui::ComboBox::from_id_salt(("voice", name)).width(170.0).selected_text(shown).truncate().show_ui(ui, |ui| {
                for (value, label) in &choices {
                    if ui.selectable_label(*value == now, label).clicked() {
                        chosen = Some(value.clone());
                    }
                }
            });
            if let Some(value) = chosen {
                self.voice_call("", json!({name: value}));
            }
        });
    }

    pub fn voice_settings(&mut self, ui: &mut Ui) {
        ui.add_space(8.0);
        caption(ui, "Voice");
        let voice = self.state["voice"].clone();
        let mut on = !matches!(self.voice_turn(), "" | "off");
        let about = if voice["installed"] == true {
            "Everything is recognized and spoken on this PC, without the GPU"
        } else {
            "Missing package. Run: uv pip install sherpa-onnx"
        };
        if toggle(ui, &mut on, "Talk with Argos", about, ACCENT, false) {
            self.voice_call("", json!({"enabled": on}));
        }
        let models = &voice["models"];
        if models["missing"] == true {
            let megabytes = |name: &str| (models[name].as_f64().unwrap_or(0.0) / 1e6).round();
            let running = models["running"] == true;
            let detail = if running {
                format!("{} of {} MB", megabytes("done"), megabytes("total"))
            } else if !text(&models["error"]).is_empty() {
                text(&models["error"]).to_owned()
            } else {
                format!("{} MB, only once", megabytes("total"))
            };
            setting(ui, "Voice models", &detail, |ui| {
                if ghost(ui, if running { "Stop" } else { "Download" }).clicked() {
                    self.voice_call(if running { "/cancel" } else { "/download" }, json!({}));
                }
            });
            if running {
                ui.ctx().request_repaint_after(std::time::Duration::from_secs(1));
                if self.voice.next_status.is_none_or(|at| Instant::now() >= at) {
                    self.voice.next_status = Some(Instant::now() + std::time::Duration::from_secs(1));
                    self.api.call("/api/voice", None, |app, result| {
                        if let Ok(status) = result {
                            app.voice_status(status);
                        }
                    });
                }
            }
        }
        if matches!(self.voice_turn(), "" | "off") {
            self.reminder_list(ui, &voice);
            return;
        }
        self.voice_switch(ui, "wake", "Listen for its name",
                          "Say \"Argos\" and what you need. Off: only with the button or the shortcut");
        self.voice_switch(ui, "follow_up", "Keep the conversation open",
                          "After answering it listens a few seconds without its name");
        let named = |pairs: &[(&str, &str)]| pairs.iter().map(|(v, l)| (json!(v), (*l).to_owned())).collect::<Vec<_>>();
        self.voice_choice(ui, "speak", "Read replies aloud", "",
                          named(&[("voice", "When I ask by voice"), ("always", "Always"), ("never", "Never")]));
        for (name, key, title) in [("microphone", "microphones", "Microphone"), ("speaker", "speakers", "Speaker")] {
            let mut devices = named(&[("", "The one in Windows")]);
            devices.extend(list(&voice[key]).iter().filter(|d| !text(d).is_empty()).map(|d| (d.clone(), text(d).to_owned())));
            self.voice_choice(ui, name, title, "", devices);
        }
        let voices = (0..voice["voices"].as_u64().unwrap_or(0)).map(|n| (json!(n), format!("Voice {}", n + 1))).collect();
        self.voice_choice(ui, "voice", "Voice", "", voices);
        self.voice_choice(ui, "language", "Language of the voice", "", named(&LANGUAGES));
        setting(ui, "Speed", "", |ui| {
            if ghost(ui, "Listen").clicked() {
                self.voice_call("/test", json!({}));
            }
            let slider = ui.add(egui::Slider::new(&mut self.voice.speed, 0.7..=1.6).step_by(0.05));
            if slider.drag_stopped() || (slider.changed() && !slider.dragged()) {
                self.voice_call("", json!({"speed": self.voice.speed}));
            }
        });
        let refused = text(&voice["shortcut_error"]);
        let detail = if refused.is_empty() { "Tap it to be heard once, hold it to talk" } else { refused };
        setting(ui, "Shortcut", detail, |ui| {
            let field = ui.add(egui::TextEdit::singleline(&mut self.voice.shortcut).margin(FIELD).desired_width(110.0));
            if field.lost_focus() && self.voice.shortcut != text(&voice["settings"]["shortcut"]) {
                self.voice_call("", json!({"shortcut": self.voice.shortcut}));
            }
        });
        self.voice_switch(ui, "only_me", "Only my voice", "Others are ignored. It learns yours from four sentences");
        let enrolling = self.voice.live["enrolling"].clone();
        let detail = if enrolling.is_null() {
            "Say four normal sentences, one after another".to_owned()
        } else {
            format!("Listening: {} of {}", enrolling[0], enrolling[1])
        };
        setting(ui, "Your voice", &detail, |ui| {
            if voice["known"] == true && ghost(ui, "Forget").clicked() {
                self.voice_call("/forget", json!({}));
            }
            if ghost(ui, if enrolling.is_null() { "Teach" } else { "Cancel" }).clicked() {
                self.voice_call("/enroll", json!({"on": enrolling.is_null()}));
            }
        });
        let dictating = self.voice.live["dictating"] == true;
        setting(ui, "Dictation", "Types what you say in the window in front, until you say stop", |ui| {
            if ghost(ui, if dictating { "Stop" } else { "Start" }).clicked() {
                self.voice_call("/dictate", json!({"on": !dictating}));
            }
        });
        self.reminder_list(ui, &voice);
    }

    fn reminder_list(&mut self, ui: &mut Ui, voice: &Value) {
        let reminders = list(&voice["reminders"]);
        if reminders.is_empty() {
            return;
        }
        ui.label("Reminders");
        for item in reminders {
            buttons_row(ui, |ui| {
                if icon_button(ui, icon::X, "Remove").clicked() {
                    self.send_then("/api/reminders/remove", json!({"id": item["id"]}), |app, _| app.refresh());
                }
                ui.with_layout(egui::Layout::left_to_right(egui::Align::Center), |ui| {
                    let what = if text(&item["text"]).is_empty() { "Timer" } else { text(&item["text"]) };
                    let when = clock(item["at"].as_f64().unwrap_or(0.0));
                    ui.add(egui::Label::new(dim(format!("{when}  {what}"))).truncate());
                });
            });
        }
    }
}
