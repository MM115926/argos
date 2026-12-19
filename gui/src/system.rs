//! The System panel: how the PC is doing and which model answers.

use std::collections::VecDeque;
use std::time::{Duration, Instant};

use eframe::egui::{self, Color32, Margin, Sense, Stroke, Ui};
use serde_json::Value;

use crate::app::{list, text, App};
use crate::theme::*;

const KEPT: usize = 60; // readings in each small chart, one a second
const SHOW: &str = "Show";

#[derive(Default)]
pub struct System {
    pub open: bool,
    data: Value,
    past: Vec<VecDeque<f32>>,
    next: Option<Instant>,
    asking: bool,
}

fn size(bytes: &Value) -> f64 {
    bytes.as_f64().unwrap_or(0.0) / 1_073_741_824.0
}

/// Calm, busy or too much.
fn state(value: f32, busy: f32, much: f32) -> Color32 {
    if value >= much { BAD } else if value >= busy { ACCENT } else { OK }
}

fn heat(value: &Value) -> Option<(String, Color32)> {
    let degrees = value.as_f64()?;
    Some((format!("{degrees:.0} °C"), state(degrees as f32, 75.0, 88.0)))
}

/// One part of the PC: how much of it is in use, what it is and its last minute.
fn card(ui: &mut Ui, title: &str, name: &str, used: Option<f32>, past: &VecDeque<f32>, facts: &[(&str, String, Color32)]) -> bool {
    let mut asked = false;
    frame(SURFACE, LINE, 12, 12).show(ui, |ui| {
        ui.set_width(ui.available_width());
        let color = used.map_or(DIM, |u| state(u, 70.0, 92.0));
        ui.horizontal(|ui| {
            let (rect, _) = ui.allocate_exact_size(egui::vec2(58.0, 58.0), Sense::hover());
            let arc = |part: f32| -> Vec<egui::Pos2> {
                (0..=48).map(|n| {
                    let a = (0.75 + n as f32 / 48.0 * part * 1.5) * std::f32::consts::PI;
                    rect.center() + egui::vec2(a.cos(), a.sin()) * 25.0
                }).collect()
            };
            ui.painter().add(egui::Shape::line(arc(1.0), Stroke::new(4.5, LINE_STRONG)));
            if let Some(used) = used.filter(|u| *u > 0.5) {
                ui.painter().add(egui::Shape::line(arc(used / 100.0), Stroke::new(4.5, color)));
            }
            let shown = used.map_or("–".to_owned(), |u| format!("{u:.0}%"));
            ui.painter().text(rect.center(), egui::Align2::CENTER_CENTER, shown,
                              egui::FontId::new(14.0, egui::FontFamily::Name("bold".into())), TEXT);
            ui.vertical(|ui| {
                ui.spacing_mut().item_spacing.y = 2.0;
                ui.label(bold(title, 13.0));
                ui.add(egui::Label::new(dim(name)).truncate());
                let (rect, _) = ui.allocate_exact_size(egui::vec2(ui.available_width(), 18.0), Sense::hover());
                if past.len() > 1 {
                    let step = rect.width() / (KEPT - 1) as f32;
                    let first = KEPT - past.len();
                    let points = past.iter().enumerate().map(|(n, v)| {
                        egui::pos2(rect.left() + (first + n) as f32 * step, rect.bottom() - 1.0 - v / 100.0 * (rect.height() - 2.0))
                    }).collect();
                    ui.painter().add(egui::Shape::line(points, Stroke::new(1.3, color)));
                }
            });
        });
        ui.spacing_mut().interact_size.y = 17.0;
        ui.spacing_mut().item_spacing.y = 3.0;
        for (what, value, color) in facts {
            ui.horizontal(|ui| {
                ui.label(dim(*what));
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    let shown = ui.add(egui::Label::new(egui::RichText::new(value).size(12.0).color(*color)).truncate()
                        .sense(if value == SHOW { Sense::click() } else { Sense::hover() }));
                    if value == SHOW {
                        asked = shown.on_hover_cursor(egui::CursorIcon::PointingHand)
                            .on_hover_text("Windows will ask for permission: only administrators can read it").clicked();
                    }
                });
            });
        }
    });
    ui.add_space(8.0);
    asked
}

impl App {
    /// Nothing is measured while the panel is closed.
    pub fn poll_system(&mut self) -> Duration {
        if !self.system.open {
            return Duration::from_secs(30);
        }
        let now = Instant::now();
        if !self.system.asking && self.system.next.is_none_or(|n| now >= n) {
            self.system.asking = true;
            self.api.call("/api/system", None, |app, result| {
                app.system.asking = false;
                app.system.next = Some(Instant::now() + Duration::from_secs(1));
                let Ok(data) = result else { return };
                let part = |v: &Value| (size(&v["used"]) / size(&v["total"]).max(0.001) * 100.0) as f32;
                let mut now = vec![data["cpu"]["use"].as_f64().unwrap_or(0.0) as f32, part(&data["memory"])];
                now.extend(list(&data["gpus"]).iter().map(|g| g["use"].as_f64().unwrap_or(0.0) as f32));
                app.system.past.resize_with(now.len(), VecDeque::new);
                for (past, value) in app.system.past.iter_mut().zip(now) {
                    past.push_back(value);
                    if past.len() > KEPT {
                        past.pop_front();
                    }
                }
                app.system.data = data;
            });
        }
        Duration::from_secs(1)
    }

    pub fn draw_system(&mut self, ctx: &egui::Context) {
        egui::SidePanel::right("system").resizable(false).exact_width(300.0)
            .frame(egui::Frame::new().fill(SIDE).inner_margin(Margin { left: 14, right: 14, top: 12, bottom: 12 }))
            .show(ctx, |ui| {
                ui.horizontal(|ui| {
                    ui.label(bold("System", 15.0));
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        if icon_button(ui, icon::X, "Close").clicked() {
                            self.system.open = false;
                        }
                    });
                });
                ui.add_space(8.0);
                egui::ScrollArea::vertical().id_salt("system-list").auto_shrink([false, false]).show(ui, |ui| {
                    self.draw_system_cards(ui);
                    self.draw_system_model(ui);
                });
            });
    }

    fn draw_system_cards(&self, ui: &mut Ui) {
        let data = &self.system.data;
        if data.is_null() {
            ui.label(dim("Reading the sensors…"));
            return;
        }
        let none = VecDeque::new();
        let past = |n: usize| self.system.past.get(n).unwrap_or(&none);
        let cpu = &data["cpu"];
        let mut facts = vec![];
        let unread = match text(&cpu["heat"]) { "ask" => SHOW, "waiting" => "waiting for Windows…", _ => "not readable here" };
        let (degrees, color) = heat(&cpu["temperature"]).unwrap_or((unread.into(), if unread == SHOW { ACCENT } else { DIM }));
        facts.push(("Temperature", degrees, color));
        if let Some(speed) = cpu["speed"].as_f64() {
            facts.push(("Speed", format!("{speed:.1} GHz"), SOFT));
        }
        facts.push(("Threads", cpu["threads"].to_string(), SOFT));
        let ask = card(ui, "CPU", text(&cpu["name"]), cpu["use"].as_f64().map(|u| u as f32), past(0), &facts);
        if ask {
            self.api.call("/api/system/temperature", Some(serde_json::json!({})), |_, _| {});
        }
        for (n, gpu) in list(&data["gpus"]).iter().enumerate() {
            let mut facts = vec![];
            if let Some((degrees, color)) = heat(&gpu["temperature"]) {
                facts.push(("Temperature", degrees, color));
            }
            let (used, total) = (size(&gpu["memory_used"]), size(&gpu["memory_total"]));
            if total > 0.0 {
                facts.push(("Memory", format!("{used:.1} of {total:.1} GB"), state((used / total * 100.0) as f32, 80.0, 95.0)));
            }
            if let Some(power) = gpu["power"].as_f64() {
                facts.push(("Power", format!("{power:.0} W"), SOFT));
            }
            card(ui, "GPU", text(&gpu["name"]), gpu["use"].as_f64().map(|u| u as f32), past(n + 2), &facts);
        }
        let (used, total) = (size(&data["memory"]["used"]), size(&data["memory"]["total"]));
        let (disk, disk_total) = (size(&data["disk"]["used"]), size(&data["disk"]["total"]));
        let part = (used / total.max(0.001) * 100.0) as f32;
        let full = state((disk / disk_total.max(0.001) * 100.0) as f32, 85.0, 95.0);
        card(ui, "RAM", &format!("{used:.1} of {total:.1} GB"), Some(part), past(1),
             &[("Free", format!("{:.1} GB", total - used), SOFT), ("Disk free", format!("{:.0} GB", disk_total - disk), full)]);
    }

    fn draw_system_model(&self, ui: &mut Ui) {
        frame(SURFACE, LINE, 12, 12).show(ui, |ui| {
            ui.set_width(ui.available_width());
            let profile = self.active_profile();
            let model = text(&profile["model"]);
            ui.label(bold("Model", 13.0));
            ui.add(egui::Label::new(if model.is_empty() { text(&profile["name"]) } else { model }).wrap());
            let host = text(&profile["url"]).split("://").last().unwrap_or("").split(['/', ':']).next().unwrap_or("").to_owned();
            let here = text(&profile["type"]) == "llama" || matches!(host.as_str(), "" | "localhost" | "127.0.0.1");
            let mut facts = vec![("Runs on", if here { "this PC".to_owned() } else { host })];
            if let Some(context) = self.context.filter(|c| *c > 0) {
                facts.push(("Context", format!("{:.1}k of {:.0}k", self.used as f64 / 1000.0, context as f64 / 1000.0)));
            }
            if self.speed.starts_with(|c: char| c.is_ascii_digit()) {
                facts.push(("Speed", self.speed.clone()));
            }
            let loaded: Vec<&str> = list(&self.state["loaded"]).iter().map(text).collect();
            facts.push(("In memory", if loaded.is_empty() { "nothing".into() } else { loaded.join(", ") }));
            ui.spacing_mut().interact_size.y = 17.0;
            ui.spacing_mut().item_spacing.y = 3.0;
            for (what, value) in facts {
                ui.horizontal(|ui| {
                    ui.label(dim(what));
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        ui.add(egui::Label::new(egui::RichText::new(value).size(12.0).color(SOFT)).truncate());
                    });
                });
            }
        });
    }
}
