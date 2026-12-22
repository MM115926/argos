//! The Calls panel: what Argos was told in each call, to read later.

use chrono::TimeZone;
use eframe::egui::{self, Margin, RichText, Ui};
use serde_json::{json, Value};

use crate::app::{duration, list, text, App};
use crate::dialogs::Confirm;
use crate::theme::*;

#[derive(Default)]
pub struct Inbox {
    pub open: bool,
    /// Calls that came after the last time it was opened
    unread: u64,
    calls: Value,
    /// New ones since it was opened: they stay marked although they are read already
    fresh: Vec<String>,
    asking: bool,
}

impl App {
    /// With every look at what is going on.
    pub fn inbox_unread(&mut self, unread: &Value) {
        self.inbox.unread = unread.as_u64().unwrap_or(0);
        if self.inbox.open && self.inbox.unread > 0 {
            self.load_inbox();
        }
    }

    /// What is shown counts as read.
    fn load_inbox(&mut self) {
        if self.inbox.asking {
            return;
        }
        self.inbox.asking = true;
        self.api.call("/api/calls", None, |app, result| {
            app.inbox.asking = false;
            match result {
                Ok(data) => {
                    let newest = data["calls"][0]["id"].clone();
                    app.inbox.calls = data["calls"].clone();
                    app.inbox.fresh.extend(list(&data["calls"]).iter().filter(|c| c["new"] == true).map(|c| text(&c["id"]).to_owned()));
                    if app.inbox.open && !newest.is_null() {
                        app.send_then("/api/calls/read", json!({"id": newest}), |app, data| app.inbox.unread = data["unread"].as_u64().unwrap_or(0));
                    }
                }
                Err(error) => app.fail(error),
            }
        });
    }

    pub fn draw_inbox_button(&mut self, ui: &mut Ui) {
        let unread = self.inbox.unread;
        let (label, color) = if unread > 0 { (format!("Calls  {unread}"), ON_ACCENT) } else { ("Calls".to_owned(), TEXT) };
        let button = egui::Button::new(RichText::new(label).color(color))
            .fill(if unread > 0 { ACCENT } else { egui::Color32::TRANSPARENT });
        if ui.add(button).on_hover_text("What Argos was told in each call").clicked() {
            self.inbox.open = !self.inbox.open;
            if self.inbox.open {
                self.inbox.fresh.clear();
                self.load_inbox();
            }
        }
    }

    pub fn draw_inbox(&mut self, ctx: &egui::Context) {
        egui::SidePanel::right("inbox").resizable(false).exact_width(360.0)
            .frame(egui::Frame::new().fill(SIDE).inner_margin(Margin { left: 14, right: 14, top: 12, bottom: 12 }))
            .show(ctx, |ui| {
                ui.horizontal(|ui| {
                    ui.label(bold("Calls", 15.0));
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        if icon_button(ui, icon::X, "Close").clicked() {
                            self.inbox.open = false;
                        }
                    });
                });
                ui.add_space(6.0);
                let calls = self.inbox.calls.clone();
                if list(&calls).is_empty() {
                    ui.label(dim("No calls yet. When Argos talks with someone, what they wanted stays here."));
                    return;
                }
                egui::ScrollArea::vertical().id_salt("inbox").auto_shrink([false, false]).show(ui, |ui| {
                    for call in list(&calls) {
                        self.draw_kept_call(ui, call);
                    }
                });
            });
    }

    fn draw_kept_call(&mut self, ui: &mut Ui, call: &Value) {
        let id = text(&call["id"]).to_owned();
        let when = chrono::Local.timestamp_opt(call["at"].as_f64().unwrap_or(0.0) as i64, 0).single()
            .map(|t| t.format("%Y-%m-%d %H:%M").to_string()).unwrap_or_default();
        frame(SURFACE, if self.inbox.fresh.contains(&id) { ACCENT } else { LINE }, 12, 12).show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.horizontal(|ui| {
                ui.label(bold(text(&call["app"]), 13.0));
                ui.label(dim(format!("{when}  ·  {}", duration(call["seconds"].as_f64().unwrap_or(0.0)))));
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if icon_button(ui, icon::X, "Delete call").clicked() {
                        let id = id.clone();
                        self.confirm = Some(Confirm::new("Delete call", "Its summary and what was said will be deleted for good.".into(),
                            "Delete", move |app| {
                                app.send_then("/api/calls/delete", json!({"id": id}), |app, _| app.load_inbox());
                            }));
                    }
                });
            });
            ui.add(egui::Label::new(RichText::new(text(&call["summary"])).size(13.0).color(TEXT)).wrap());
            let said = list(&call["messages"]);
            if !said.is_empty() {
                egui::CollapsingHeader::new(dim("What was said")).id_salt(("said", &id)).show(ui, |ui| {
                    for message in said {
                        let (who, color) = if message["role"] == "user" { ("Caller", TEXT) } else { ("Argos", ACCENT) };
                        ui.label(bold(who, 12.0).color(color));
                        ui.add(egui::Label::new(RichText::new(text(&message["content"])).size(12.5).color(SOFT)).wrap());
                    }
                });
            }
        });
        ui.add_space(8.0);
    }
}
