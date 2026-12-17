//! The left bar: chats, skills, model, working folder and switches.

use eframe::egui::{self, Margin, RichText, Sense, Ui};
use serde_json::json;

use crate::app::{list, text, App, Rename};
use crate::dialogs::{Confirm, ProfileForm};
use crate::theme::*;

fn group(id: &str) -> &'static str {
    let today = chrono::Local::now().date_naive();
    let day = |d: chrono::NaiveDate| d.format("%Y%m%d").to_string();
    if id.starts_with(&day(today)) {
        "Today"
    } else if today.pred_opt().is_some_and(|d| id.starts_with(&day(d))) {
        "Yesterday"
    } else {
        "Earlier"
    }
}

impl App {
    /// A name being edited: Enter or clicking away keeps it, Escape does not.
    pub fn rename_field(&mut self, ui: &mut Ui) {
        let Some(rename) = &mut self.rename else { return };
        let response = ui.add(egui::TextEdit::singleline(&mut rename.value).char_limit(60)
            .margin(FIELD).desired_width(f32::INFINITY));
        if rename.focus {
            response.request_focus();
            rename.focus = false;
            return;
        }
        if response.lost_focus() {
            let keep = !ui.input(|i| i.key_pressed(egui::Key::Escape));
            let Some(rename) = self.rename.take() else { return };
            let title = rename.value.trim().to_owned();
            if keep && !title.is_empty() && title != rename.old {
                self.send_then("/api/chat/rename", json!({"id": rename.id, "title": title}), |app, _| app.refresh());
            }
        }
    }

    pub fn draw_side(&mut self, ui: &mut Ui) {
        egui::Frame::new().inner_margin(Margin { left: 10, right: 8, top: 10, bottom: 6 }).show(ui, |ui| {
            ui.horizontal(|ui| {
                let busy = self.streaming;
                let mode = text(self.option("animations")).to_owned();
                self.small.show(ui, egui::vec2(46.0, 46.0), busy, &mode);
                ui.vertical(|ui| {
                    ui.spacing_mut().item_spacing.y = 0.0;
                    ui.add_space(5.0);
                    ui.label(bold("Argos", 15.0));
                    ui.label(dim("Local agent"));
                });
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if icon_button(ui, icon::COG, "Settings").clicked() {
                        self.settings.open = true;
                        self.settings.editing_memory = [false; 2];
                        self.refresh();
                    }
                    let logs = icon_button(ui, icon::LOGS, "Logs");
                    if self.log_alert {
                        ui.painter().circle_filled(logs.rect.right_top() + egui::vec2(-6.0, 6.0), 3.5, BAD);
                    }
                    if logs.clicked() {
                        self.toggle_logs();
                    }
                });
            });
        });

        egui::Frame::new().inner_margin(Margin::symmetric(12, 0)).show(ui, |ui| {
            let width = ui.available_width();
            let new_chat = ui.add_sized([width, 36.0], egui::Button::new(""));
            ui.painter().text(new_chat.rect.left_center() + egui::vec2(12.0, 0.0), egui::Align2::LEFT_CENTER,
                              "+   New chat", egui::FontId::proportional(13.0), TEXT);
            let room = kbd_width(ui.painter(), "Ctrl K") + 10.0;
            kbd_at(ui.painter(), egui::pos2(new_chat.rect.right() - room, new_chat.rect.center().y), "Ctrl K");
            if new_chat.clicked() {
                self.new_chat();
            }
            ui.add_space(6.0);
            frame(BG, BG, 9, 3).show(ui, |ui| {
                ui.horizontal(|ui| {
                    ui.spacing_mut().item_spacing.x = 2.0;
                    let half = (ui.available_width() - 2.0) / 2.0;
                    let skills = list(&self.state["skills"]);
                    let count = if skills.is_empty() {
                        String::new()
                    } else {
                        format!("  {}/{}", skills.iter().filter(|s| s["enabled"] == true).count(), skills.len())
                    };
                    for (skills_tab, label) in [(false, "Chats".to_owned()), (true, format!("Skills{count}"))] {
                        let chosen = self.tab_skills == skills_tab;
                        let (rect, response) = ui.allocate_exact_size(egui::vec2(half, 26.0), Sense::click());
                        if chosen {
                            ui.painter().rect_filled(rect, 8.0, RAISED);
                        }
                        ui.painter().text(rect.center(), egui::Align2::CENTER_CENTER, label,
                            egui::FontId::proportional(12.5), if chosen { TEXT } else { DIM });
                        if response.on_hover_cursor(egui::CursorIcon::PointingHand).clicked() {
                            self.tab_skills = skills_tab;
                        }
                    }
                });
            });
        });
    }

    pub fn draw_side_list(&mut self, ui: &mut Ui) {
        egui::Frame::new().inner_margin(Margin::symmetric(12, 4)).show(ui, |ui| {
            if self.tab_skills {
                self.draw_skills(ui);
            } else {
                self.draw_chats(ui);
            }
        });
    }

    fn draw_chats(&mut self, ui: &mut Ui) {
        let chats = list(&self.state["chats"]).to_vec();
        let current = text(&self.state["chat"]["id"]).to_owned();
        egui::ScrollArea::vertical().id_salt("chats").auto_shrink([false, false]).show(ui, |ui| {
            ui.spacing_mut().item_spacing.y = 1.0;
            if chats.is_empty() {
                ui.label(dim("No conversations yet."));
            }
            let mut last = "";
            for chat in &chats {
                let (id, title) = (text(&chat["id"]), text(&chat["title"]));
                let next = group(id);
                if next != last {
                    last = next;
                    ui.add_space(8.0);
                    caption(ui, next);
                }
                if self.rename.as_ref().is_some_and(|r| !r.in_title && r.id == id) {
                    self.rename_field(ui);
                    continue;
                }
                let (rect, response) = ui.allocate_exact_size(egui::vec2(ui.available_width(), 29.0), Sense::click());
                let hover = ui.rect_contains_pointer(rect);
                if hover || id == current {
                    ui.painter().rect_filled(rect, 8.0, RAISED);
                }
                let room = if hover { 58.0 } else { 12.0 };
                let shown = if title.is_empty() { "(untitled)" } else { title };
                let color = if id == current { TEXT } else { SOFT };
                // Painted from the middle of the row: a label placed in a rectangle sat low
                let mut job = egui::text::LayoutJob::simple_singleline(
                    shown.into(), egui::FontId::proportional(13.5), color);
                job.wrap = egui::text::TextWrapping::truncate_at_width(rect.width() - room - 9.0);
                let galley = ui.painter().layout_job(job);
                let at = egui::pos2(rect.left() + 9.0, rect.center().y - galley.size().y / 2.0);
                ui.painter().galley(at, galley, color);
                let mut used = false;
                if hover {
                    let spot = |right: f32| egui::Rect::from_center_size(
                        egui::pos2(rect.right() - right, rect.center().y), egui::vec2(24.0, 24.0));
                    let pen = ui.interact(spot(42.0), ui.id().with(("pen", id)), Sense::click());
                    let cross = ui.interact(spot(16.0), ui.id().with(("del", id)), Sense::click());
                    for (button, code, at) in [(&pen, icon::PEN, 42.0), (&cross, icon::X, 16.0)] {
                        ui.painter().text(spot(at).center(), egui::Align2::CENTER_CENTER, code,
                            egui::FontId::new(12.0, egui::FontFamily::Name("icons".into())),
                            if button.hovered() { TEXT } else { DIM });
                    }
                    if pen.on_hover_text("Rename chat").clicked() {
                        used = true;
                        self.rename = Some(Rename { id: id.into(), value: title.into(), old: title.into(),
                                                    in_title: false, focus: true });
                    }
                    if cross.on_hover_text("Delete chat").clicked() {
                        used = true;
                        let id = id.to_owned();
                        self.confirm = Some(Confirm::new("Delete chat", format!("“{title}” will be deleted for good."),
                            "Delete", move |app| {
                                app.send_then("/api/chat/delete", json!({"id": id}), |app, _| app.refresh_then(true, |_| {}));
                            }));
                    }
                }
                if response.on_hover_text(shown).on_hover_cursor(egui::CursorIcon::PointingHand).clicked() && !used {
                    self.open_chat(id.to_owned());
                }
            }
        });
    }

    fn draw_skills(&mut self, ui: &mut Ui) {
        ui.add(egui::TextEdit::singleline(&mut self.skill_filter).hint_text("Search skills…").margin(FIELD)
            .desired_width(f32::INFINITY));
        ui.horizontal(|ui| {
            let half = (ui.available_width() - 6.0) / 2.0;
            for (origin, label) in [("claude", "Sync Claude"), ("codex", "Sync Codex")] {
                let button = egui::Button::new(RichText::new(label).size(12.0));
                if ui.add_enabled_ui(!self.syncing_skills, |ui| ui.add_sized([half, 30.0], button)).inner.clicked() {
                    self.sync_skills(origin);
                }
            }
        });
        let skills = list(&self.state["skills"]).to_vec();
        let mut all = None;
        ui.horizontal(|ui| {
            if link(ui, "Enable all").clicked() {
                all = Some(true);
            }
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if link(ui, "Disable all").clicked() {
                    all = Some(false);
                }
            });
        });
        if let Some(enabled) = all {
            let names: Vec<&str> = skills.iter().map(|s| text(&s["name"])).collect();
            self.send_then("/api/skills/toggle", json!({"names": names, "enabled": enabled}), |app, _| app.refresh());
        }
        let filter = self.skill_filter.trim().to_lowercase();
        let shown: Vec<_> = skills.iter().filter(|s| {
            filter.is_empty() || format!("{} {}", text(&s["name"]), text(&s["description"])).to_lowercase().contains(&filter)
        }).collect();
        egui::ScrollArea::vertical().id_salt("skills").auto_shrink([false, false]).show(ui, |ui| {
            if shown.is_empty() {
                ui.label(dim(if skills.is_empty() { "Sync them from Claude or Codex." } else { "No match." }));
            }
            for skill in shown {
                let name = text(&skill["name"]).to_owned();
                let mut on = skill["enabled"] == true;
                ui.push_id(&name, |ui| {
                    let title = if skill["partial"] == true { format!("{name}  · partial") } else { name.clone() };
                    let mut detail: String = text(&skill["description"]).replace('\n', " ");
                    detail.truncate(detail.char_indices().nth(120).map_or(detail.len(), |c| c.0));
                    if toggle(ui, &mut on, &title, &detail, ACCENT, true) {
                        self.send_then("/api/skills/toggle", json!({"names": [name], "enabled": on}), |app, _| app.refresh());
                    }
                });
            }
        });
    }

    fn sync_skills(&mut self, origin: &'static str) {
        self.syncing_skills = true;
        self.api.call("/api/skills/sync", Some(json!({"origins": [origin]})), move |app, result| {
            app.syncing_skills = false;
            match result {
                Err(error) => app.fail(error),
                Ok(data) => {
                    let r = &data[origin];
                    let n = |k: &str| list(&r[k]).len();
                    let failed: Vec<&str> = list(&r["failed"]).iter().map(text).collect();
                    let message = if n("new") + n("updated") + n("same") + n("kept") + failed.len() == 0 {
                        format!("No {origin} skills found on this PC")
                    } else {
                        let mut line = format!("{origin}: {} new, {} updated, {} unchanged, {} kept (yours)",
                                               n("new"), n("updated"), n("same"), n("kept"));
                        if !failed.is_empty() {
                            line += &format!("\nFailed:\n{}", failed.join("\n"));
                        }
                        line
                    };
                    app.say(message, false);
                    app.refresh();
                }
            }
        });
    }

    pub fn draw_side_footer(&mut self, ui: &mut Ui) {
        egui::Frame::new().inner_margin(Margin::symmetric(12, 10)).show(ui, |ui| {
            ui.spacing_mut().item_spacing.y = 5.0;
            caption(ui, "Model");
            let profile = self.active_profile();
            // Models downloaded from Hugging Face go together under their own heading
            let (downloaded, own): (Vec<&serde_json::Value>, Vec<&serde_json::Value>) =
                list(&self.config()["profiles"]).iter().partition(|p| !p["local"].is_null());
            let names: Vec<String> = own.iter().map(|p| text(&p["name"]).to_owned()).collect();
            let from_hub: Vec<String> = downloaded.iter().map(|p| text(&p["name"]).to_owned()).collect();
            ui.horizontal(|ui| {
                ui.spacing_mut().item_spacing.x = 4.0;
                let (dot, response) = ui.allocate_exact_size(egui::vec2(16.0, 30.0), Sense::hover());
                let color = [DIM, OK, BAD][self.dot.0 as usize];
                ui.painter().circle_filled(dot.center(), 4.0, color);
                response.on_hover_text(&self.dot.1);
                let width = ui.available_width() - 64.0;
                let mut chosen = None;
                // A long name must not push the buttons beside the box out of the panel: it fills the
                // width it is given, so that is all it may take
                ui.scope(|ui| {
                    ui.set_max_width(width);
                    egui::ComboBox::from_id_salt("profile").width(width).truncate()
                        .selected_text(text(&profile["name"])).show_ui(ui, |ui| {
                            for name in &names {
                                if ui.selectable_label(name == text(&profile["name"]), name).clicked() {
                                    chosen = Some(name.clone());
                                }
                            }
                            if !from_hub.is_empty() {
                                ui.separator();
                                caption(ui, "Hugging Face");
                                for name in &from_hub {
                                    if ui.selectable_label(name == text(&profile["name"]), name).clicked() {
                                        chosen = Some(name.clone());
                                    }
                                }
                            }
                        });
                });
                if let Some(name) = chosen {
                    self.settings_change(json!({"active": name}));
                }
                if icon_button(ui, icon::GEAR, "Configure this model").clicked() {
                    self.profile = Some(ProfileForm::new(Some(&profile)));
                    self.list_models();
                }
                if icon_button(ui, icon::PLUS, "Add model").clicked() {
                    self.profile = Some(ProfileForm::new(None));
                }
            });
            if self.served.0 == text(&profile["name"]) && !self.served.1.is_empty() {
                let model = text(&profile["model"]).to_owned();
                let shown = if model.is_empty() {
                    "Model: the server decides".into()
                } else if !self.served.1.contains(&model) {
                    format!("{model} (not on the server)")
                } else {
                    model.clone()
                };
                let mut chosen = None;
                egui::ComboBox::from_id_salt("served").width(ui.available_width()).truncate()
                    .selected_text(RichText::new(shown).size(12.0)).show_ui(ui, |ui| {
                        for name in &self.served.1 {
                            if ui.selectable_label(*name == model, name).clicked() {
                                chosen = Some(name.clone());
                            }
                        }
                    }).response.on_hover_text("Models this server offers");
                if let Some(name) = chosen {
                    let mut changed = profile.clone();
                    changed["model"] = json!(name);
                    let old = profile["name"].clone();
                    self.send_then("/api/profile", json!({"profile": changed, "old_name": old}), |app, _| app.refresh());
                }
            }
            ui.horizontal(|ui| {
                let unload = !self.loaded.is_empty();
                let width = if unload { (ui.available_width() - ui.spacing().item_spacing.x) / 2.0 } else { ui.available_width() };
                let label = if self.download["running"] == true {
                    let (done, total) = (self.download["done"].as_f64().unwrap_or(0.0),
                                         self.download["total"].as_f64().unwrap_or(0.0));
                    format!("Downloading {}%", if total > 0.0 { (done / total * 100.0) as u64 } else { 0 })
                } else {
                    "Hugging Face".into()
                };
                if ui.add_sized([width, 30.0], egui::Button::new(RichText::new(label).size(12.0))).clicked() {
                    self.open_hub();
                }
                if unload && ui.add_sized([width, 30.0], egui::Button::new(RichText::new("Unload").size(12.0)))
                    .on_hover_text(format!("Take out of memory: {}", self.loaded.join(", "))).clicked() {
                    self.send_then("/api/unload", json!({}), |app, _| {
                        app.say("Models unloaded", false);
                        app.refresh();
                    });
                }
            });
            ui.add_space(4.0);
            caption(ui, "Working folder");
            ui.horizontal(|ui| {
                ui.spacing_mut().item_spacing.x = 4.0;
                ui.label(glyph(icon::FOLDER, 15.0, DIM));
                let field = ui.add(egui::TextEdit::singleline(&mut self.workspace).margin(FIELD).desired_width(ui.available_width() - 36.0 - 2.0 * FIELD.leftf()));
                let entered = field.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter));
                field.on_hover_text(text(&self.state["config"]["workspace"]));
                if icon_button(ui, icon::CHECK, "Use this folder").clicked() || entered {
                    let folder = self.workspace.clone();
                    self.settings_change(json!({"workspace": folder}));
                }
            });
            let mut free = self.config()["free_mode"] == true;
            if toggle(ui, &mut free, "Free mode", "Edits and runs without asking", BAD, false) {
                if free {
                    self.confirm = Some(Confirm::new("Turn on free mode",
                        "The model will edit files and run commands without asking. Commands cannot be undone.".into(),
                        "Turn on", |app| app.settings_change(json!({"free_mode": true}))));
                } else {
                    self.settings_change(json!({"free_mode": false}));
                }
            }
            let mut sandbox = self.config()["sandbox"] == true;
            if toggle(ui, &mut sandbox, "Sandbox", "Commands see only the working folder, no network", ACCENT, false) {
                self.settings_change(json!({"sandbox": sandbox}));
            }
        });
    }
}
