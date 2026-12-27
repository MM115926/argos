//! Talking with Argos: the bar with what it hears and says, the microphone button and its settings.

use std::time::Instant;

use eframe::egui::{self, RichText, Sense, Ui};
use serde_json::{json, Value};

use crate::app::{clock, list, text, App};
use crate::dialogs::{buttons_row, group, searching, setting, wanted};
use crate::stage::Stage;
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
const LINGER: f32 = 1.2; // the bar stays this long: between one turn and the next the chat must not jump

pub struct Voice {
    /// The latest line of /api/voice/watch
    pub live: Value,
    pub orb: Swarm,
    /// Voice mode: its scene, and whether it fills the place of the chat
    pub stage: Stage,
    pub open: bool,
    bar: Option<(Instant, String, String)>,
    pressed: Option<Instant>,
    holding: bool,
    shortcut: String,
    speed: f32,
    call_name: String,
    call_notes: String,
    /// The slider of Settings while it is being moved
    pub react: Option<f64>,
    noticed: Option<Vec<String>>,
    next_status: Option<Instant>,
}

impl Default for Voice {
    fn default() -> Self {
        Voice { live: Value::Null, orb: Swarm::new(90), stage: Stage::new(), open: false, bar: None, pressed: None, holding: false, shortcut: String::new(),
                speed: 1.0, call_name: String::new(), call_notes: String::new(), react: None, noticed: None, next_status: None }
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
        let react = self.option("reactivity").as_f64().unwrap_or(40.0) as f32 / 100.0;
        for swarm in [&mut self.hero, &mut self.small, &mut self.mini, &mut self.voice.orb] {
            swarm.voice(&turn, level, react);
        }
        self.voice.stage.voice(&turn, level, text(&now["form"]), react);
        self.voice.stage.look(text(&now["shape"]), text(&now["tint"]));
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
        self.voice.call_name = text(&status["settings"]["call_name"]).into();
        self.voice.call_notes = text(&status["settings"]["call_notes"]).into();
        self.state["voice"] = status;
    }

    /// Reminders that came due since the last look.
    pub fn voice_notices(&mut self, notices: &Value) {
        let ids: Vec<String> = list(notices).iter().map(|n| text(&n["id"]).to_owned()).collect();
        if let Some(before) = &self.voice.noticed {
            if let Some(new) = list(notices).iter().rev().find(|n| !before.iter().any(|id| id == text(&n["id"]))) {
                let what = text(&new["text"]);
                let message = if what.is_empty() {
                    "Time's up".to_owned()
                } else if new["call"] == true || new["task"] == true {
                    what.to_owned()
                } else {
                    format!("Reminder: {what}")
                };
                self.say(message, false);
            }
        }
        self.voice.noticed = Some(ids);
    }

    /// Whose turn it is, for people, and what is being heard or said. None when there is nothing to show.
    fn voice_words(&self) -> Option<(String, String)> {
        let (turn, live) = (self.voice_turn(), &self.voice.live);
        let title = TURNS.iter().find(|t| t.0 == turn)?.1;
        let words = text(&live[match turn {
            "speaking" | "asking" => "said",
            "listening" => "partial",
            _ => "last",
        }]);
        if turn == "thinking" && words.is_empty() {
            return None;
        }
        Some((if live["dictating"] == true { "Dictating" } else { title }.to_owned(), words.to_owned()))
    }

    /// Opens voice mode, which starts listening, or goes back to the chat, which leaves it listening.
    pub fn open_voice(&mut self) {
        self.voice.open = !self.voice.open;
        self.voice.stage.greet();
        if self.voice.open && self.voice.live["conversation"] != true {
            self.voice_call("/conversation", json!({"on": true}));
        }
    }

    pub fn draw_voice_button(&mut self, ui: &mut Ui) {
        let on = self.voice.live["conversation"] == true;
        let color = if on { ON_ACCENT } else { TEXT };
        let button = egui::Button::new(RichText::new(if on { "Voice on" } else { "Voice" }).color(color))
            .fill(if on { ACCENT } else { egui::Color32::TRANSPARENT });
        if ui.add(button).on_hover_text("Voice mode: just talk, with no button").clicked() {
            self.open_voice();
        }
    }

    /// Voice mode, in the place of the chat.
    pub fn draw_voice_mode(&mut self, ui: &mut Ui) {
        let on = self.voice.live["conversation"] == true;
        let mode = text(self.option("animations")).to_owned();
        let (title, words) = if on {
            self.voice_words().unwrap_or_else(|| (if self.voice_turn() == "waiting" { "Say \"Argos\"" } else { "Getting ready" }.into(), String::new()))
        } else {
            ("Voice mode is off".into(), String::new())
        };
        let rect = ui.max_rect();
        let figure = ui.allocate_rect(rect, Sense::click());
        self.voice.stage.show(ui, rect, self.streaming, &mode);
        if figure.clicked() {
            self.voice.stage.greet();
        }
        while let Some(form) = self.voice.stage.missing() {
            let path: String = form.bytes().map(|b| format!("%{b:02X}")).collect();
            self.api.call(format!("/api/voice/shape?text={path}"), None, move |app, result| {
                let Ok(points) = result else { return app.voice.stage.forget(&form) };
                if points.is_object() {
                    return app.voice.stage.learn_figure(form, &points);
                }
                let numbers: Vec<f32> = list(&points).iter().map(|v| v.as_f64().unwrap_or(0.0) as f32).collect();
                app.voice.stage.learn(form, numbers.chunks_exact(6).map(|at| [0, 1, 2, 3, 4, 5].map(|n| at[n])).collect());
            });
        }
        let wide = (rect.width() - 80.0).min(760.0);
        let band = egui::Rect::from_center_size(egui::pos2(rect.center().x, rect.bottom() - 104.0), egui::vec2(wide, 176.0));
        ui.scope_builder(egui::UiBuilder::new().max_rect(band), |ui| {
            ui.vertical_centered(|ui| {
                ui.spacing_mut().item_spacing.y = 6.0;
                ui.label(bold(title.to_uppercase(), 13.0).extra_letter_spacing(4.0).color(SOFT));
                let size = if words.chars().count() > 150 { 14.0 } else { 19.0 };
                ui.allocate_ui(egui::vec2(wide, 78.0), |ui| {
                    ui.set_min_height(78.0);
                    ui.add(egui::Label::new(RichText::new(words).size(size).color(TEXT)).wrap().selectable(false));
                });
                let buttons = if on { "Turn off voice mode" } else { "Turn on voice mode" };
                let stops = matches!(self.voice_turn(), "speaking" | "thinking");
                ui.allocate_ui(egui::vec2(if stops { 370.0 } else { 300.0 }, 34.0), |ui| {
                    ui.horizontal(|ui| {
                        if stops && ui.add(egui::Button::new(RichText::new("Stop").color(ON_ACCENT)).fill(ACCENT)).clicked() {
                            self.voice_call("/stop", json!({}));
                        }
                        if ghost(ui, "Back to the chat").clicked() {
                            self.voice.open = false;
                        }
                        if ghost(ui, buttons).clicked() {
                            self.voice_call("/conversation", json!({"on": !on}));
                            self.voice.open = !on;
                        }
                    });
                });
            });
        });
        if ui.input(|i| i.key_pressed(egui::Key::Escape)) {
            self.voice.open = false;
        }
    }

    /// A call that rings, or the one Argos is taking part in.
    fn draw_call_bar(&mut self, ui: &mut Ui) {
        let call = self.voice.live["call"].clone();
        if call.is_null() {
            return;
        }
        let ringing = call["state"] == "ringing";
        let name = text(&call["app"]);
        let title = if ringing { format!("{name} call") } else { format!("On a {name} call") };
        frame(SIDE, ACCENT, 22, 0).show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.horizontal(|ui| {
                ui.set_height(44.0);
                ui.add_space(14.0);
                ui.label(bold(title, 13.0));
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    ui.add_space(10.0);
                    let choices = if ringing { [("Ignore", "ignore"), ("Let Argos answer", "answer")] }
                                  else { [("Hang up", "hang"), ("I'll take over", "leave")] };
                    for (label, order) in choices {
                        if ghost(ui, label).clicked() {
                            self.voice_call("/call", json!({"do": order}));
                        }
                    }
                    ui.with_layout(egui::Layout::left_to_right(egui::Align::Center), |ui| {
                        ui.add(egui::Label::new(RichText::new(text(&call["text"])).size(13.0).color(SOFT)).truncate());
                    });
                });
            });
        });
        ui.add_space(6.0);
    }

    pub fn draw_voice_bar(&mut self, ui: &mut Ui) {
        self.draw_call_bar(ui);
        let turn = self.voice_turn().to_owned();
        if let Some((title, words)) = self.voice_words() {
            self.voice.bar = Some((Instant::now(), title, words));
        }
        let Some((since, title, words)) = self.voice.bar.clone() else { return };
        if since.elapsed().as_secs_f32() > LINGER {
            self.voice.bar = None;
            return;
        }
        ui.ctx().request_repaint_after(std::time::Duration::from_millis(200));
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
        if wanted(ui, title, detail) && toggle(ui, &mut on, title, detail, ACCENT, false) {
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
        let voice = self.state["voice"].clone();
        let mut on = !matches!(self.voice_turn(), "" | "off");
        let about = if voice["installed"] == true {
            "Everything is recognized and spoken on this PC, without the GPU"
        } else {
            "Missing package. Run: uv pip install sherpa-onnx"
        };
        if wanted(ui, "Talk with Argos", about) && toggle(ui, &mut on, "Talk with Argos", about, ACCENT, false) {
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
        let named = |pairs: &[(&str, &str)]| pairs.iter().map(|(v, l)| (json!(v), (*l).to_owned())).collect::<Vec<_>>();
        group(ui, "Conversation");
        self.voice_switch(ui, "wake", "Listen for its name",
                          "Say \"Argos\" and what you need, also in voice mode. Off: voice mode answers everything");
        self.voice_switch(ui, "follow_up", "Keep the conversation open",
                          "After answering it listens a few seconds without its name");
        self.voice_choice(ui, "speak", "Read replies aloud", "",
                          named(&[("voice", "When I ask by voice"), ("always", "Always"), ("never", "Never")]));
        let refused = text(&voice["shortcut_error"]);
        let detail = if refused.is_empty() { "Tap it to be heard once, hold it to talk" } else { refused };
        setting(ui, "Shortcut", detail, |ui| {
            let field = ui.add(egui::TextEdit::singleline(&mut self.voice.shortcut).margin(FIELD).desired_width(110.0));
            if field.lost_focus() && self.voice.shortcut != text(&voice["settings"]["shortcut"]) {
                self.voice_call("", json!({"shortcut": self.voice.shortcut}));
            }
        });
        group(ui, "Its voice");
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
        group(ui, "Microphone and speaker");
        for (name, key, title) in [("microphone", "microphones", "Microphone"), ("speaker", "speakers", "Speaker")] {
            let mut devices = named(&[("", "The one in Windows")]);
            devices.extend(list(&voice[key]).iter().filter(|d| !text(d).is_empty()).map(|d| (d.clone(), text(d).to_owned())));
            self.voice_choice(ui, name, title, "", devices);
        }
        group(ui, "Your voice");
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

    pub fn call_settings(&mut self, ui: &mut Ui) {
        let voice = self.state["voice"].clone();
        let named = |pairs: &[(&str, &str)]| pairs.iter().map(|(v, l)| (json!(v), (*l).to_owned())).collect::<Vec<_>>();
        if matches!(self.voice_turn(), "" | "off") {
            setting(ui, "Discord and WhatsApp calls", "They need the voice of Argos", |ui| {
                if ghost(ui, "Turn on the voice").clicked() {
                    self.voice_call("", json!({"enabled": true}));
                }
            });
            return;
        }
        self.voice_choice(ui, "calls", "Discord and WhatsApp calls",
                          "Argos talks with whoever calls, with the chosen model and without access to your PC. It says it is an AI",
                          named(&[("off", "Leave them alone"), ("ask", "Ask me first"), ("auto", "Answer by itself")]));
        if voice["settings"]["calls"] == "off" {
            return;
        }
        let line = &voice["line"];
        if !searching() && !line.is_null() {
            let (mark, color) = if line["ok"] == true { (icon::CHECK, OK) } else { (icon::X, BAD) };
            ui.horizontal(|ui| {
                ui.label(glyph(mark, 13.0, color));
                ui.add(egui::Label::new(dim(text(&line["text"]))).wrap());
            });
            ui.add(egui::Label::new(dim("Argos connects them by itself during the call. In Discord and WhatsApp leave the microphone and \
                                         the speaker on their default ones")).wrap());
        }
        setting(ui, "Current call", "Hand Argos the call you are in", |ui| {
            if ghost(ui, "Let Argos talk").clicked() {
                self.voice_call("/call", json!({"do": "join"}));
            }
        });
        group(ui, "What Argos says");
        let waits = [0, 4, 8, 12, 20, 30].map(|n| (json!(n), format!("{n} seconds"))).to_vec();
        self.voice_choice(ui, "call_wait", "Wait before answering", "Time for you to answer first", waits);
        setting(ui, "Answers for", "Your name, as the caller will hear it", |ui| {
            let field = ui.add(egui::TextEdit::singleline(&mut self.voice.call_name).margin(FIELD).desired_width(170.0));
            if field.lost_focus() && self.voice.call_name != text(&voice["settings"]["call_name"]) {
                self.voice_call("", json!({"call_name": self.voice.call_name}));
            }
        });
        setting(ui, "What to say or ask", "The caller may get to hear anything written here", |ui| {
            let field = ui.add(egui::TextEdit::multiline(&mut self.voice.call_notes).margin(FIELD).desired_rows(3).desired_width(230.0));
            if field.lost_focus() && self.voice.call_notes != text(&voice["settings"]["call_notes"]) {
                self.voice_call("", json!({"call_notes": self.voice.call_notes}));
            }
        });
        if voice["own_voice"] == true {
            self.voice_choice(ui, "call_voice", "Voice in calls", "With yours it still says that it is an AI",
                              named(&[("", "The usual one"), ("mine", "My voice")]));
        }
        group(ui, "Sound");
        self.voice_switch(ui, "call_aloud", "Let me hear the call",
                          "Also when WhatsApp sounds where only Argos can hear it");
        let mut devices = named(&[("", "Found by itself")]);
        devices.extend(list(&voice["speakers"]).iter().filter(|d| !text(d).is_empty()).map(|d| (d.clone(), text(d).to_owned())));
        self.voice_choice(ui, "call_device", "Speaks through",
                          "The virtual cable that reaches the call", devices);
    }

    fn reminder_list(&mut self, ui: &mut Ui, voice: &Value) {
        let reminders = list(&voice["reminders"]);
        if reminders.is_empty() || searching() {
            return;
        }
        group(ui, "Reminders");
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
