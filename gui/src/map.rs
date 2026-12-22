//! The project map: which files use which, live, with a box to ask about the one in the middle.

use std::path::PathBuf;

use eframe::egui::{self, Margin, Ui};
use ripplemap::panel::{Colors, Panel};

use crate::app::{text, App, Wide};
use crate::theme::*;

#[derive(Default)]
pub struct Map {
    pub open: bool,
    panel: Option<Panel>,
    words: String,
}

impl App {
    pub fn draw_map(&mut self, ui: &mut Ui) {
        let folder = PathBuf::from(text(&self.config()["workspace"]));
        if self.map.panel.as_ref().is_none_or(|p| p.roots() != [folder.clone()]) {
            let mut panel = Panel::new(vec![folder], Vec::new());
            panel.colors = Colors { back: BG, card: RAISED, line: LINE_STRONG, text: TEXT, dim: SOFT, accent: ACCENT };
            self.map.panel = Some(panel);
        }
        ui.horizontal(|ui| {
            ui.set_height(56.0);
            ui.label(bold("Project map", 14.0));
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if icon_button(ui, icon::X, "Close").clicked() {
                    self.map.open = false;
                    self.widen(None);
                }
                self.draw_widen(ui, Wide::Map);
            });
        });
        let file = self.map.panel.as_ref().and_then(|p| p.focus()).map(str::to_owned);
        egui::TopBottomPanel::bottom("map-ask").show_separator_line(false)
            .frame(egui::Frame::new().inner_margin(Margin { left: 0, right: 0, top: 10, bottom: 0 }))
            .show_inside(ui, |ui| self.draw_map_ask(ui, file));
        egui::CentralPanel::default().frame(egui::Frame::NONE).show_inside(ui, |ui| {
            if let Some(panel) = &mut self.map.panel {
                panel.ui(ui);
            }
        });
    }

    fn draw_map_ask(&mut self, ui: &mut Ui, file: Option<String>) {
        let id = egui::Id::new("map-words");
        let mut send = ui.memory(|m| m.has_focus(id))
            && ui.input_mut(|i| !i.modifiers.shift && i.consume_key(egui::Modifiers::NONE, egui::Key::Enter));
        let hint = match &file {
            Some(file) => format!("Ask or change something about “{}”", file.rsplit('/').next().unwrap_or(file)),
            None => "Ask about the project, or pick a file first".to_owned(),
        };
        ui.add(egui::TextEdit::multiline(&mut self.map.words).id(id).desired_rows(2).desired_width(f32::INFINITY)
            .margin(FIELD).hint_text(hint));
        ui.with_layout(egui::Layout::right_to_left(egui::Align::TOP), |ui| send |= primary(ui, "Ask").clicked());
        let words = self.map.words.trim().to_owned();
        if send && !words.is_empty() {
            self.map.words.clear();
            self.widen(None); // the answer is in the chat
            self.say_to_agent(file.map_or(words.clone(), |file| format!("About the file {file}: {words}")));
        }
    }
}
