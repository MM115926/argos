//! The n8n workflow the agent is drawing: a pill over the composer and a panel where it grows.

use std::collections::{HashMap, HashSet};

use eframe::egui::{self, Color32, Margin, Pos2, Rect, RichText, Sense, Stroke, Ui, Vec2};
use serde_json::{json, Value};

use crate::app::{list, text, App};
use crate::theme::*;

const NODE: Vec2 = Vec2::new(190.0, 64.0);

pub struct Flow {
    pub open: bool,
    /// The agent is working on it in the current reply
    pub building: bool,
    data: Value,
    chosen: String,
    words: String,
    focus: bool,
    /// Zoom and offset; none fits everything
    view: Option<(f32, Vec2)>,
    seen: HashSet<String>,
}

impl Default for Flow {
    fn default() -> Self {
        Flow { open: false, building: false, data: Value::Null, chosen: String::new(), words: String::new(),
               focus: false, view: None, seen: HashSet::new() }
    }
}

fn corner(node: &Value) -> Pos2 {
    egui::pos2(node["x"].as_f64().unwrap_or(0.0) as f32, node["y"].as_f64().unwrap_or(0.0) as f32)
}

fn shorten(value: &str, limit: usize) -> String {
    if value.chars().count() <= limit {
        return value.to_owned();
    }
    value.chars().take(limit - 1).collect::<String>() + "…"
}

impl App {
    pub fn load_flow(&mut self) {
        self.api.call("/api/n8n/flow", None, |app, result| {
            let Ok(mut answer) = result else { return };
            app.flow.data = answer["flow"].take();
            if !list(&app.flow.data["nodes"]).iter().any(|n| text(&n["name"]) == app.flow.chosen) {
                app.flow.chosen.clear();
            }
        });
    }

    pub fn draw_flow_pill(&mut self, ui: &mut Ui) {
        let data = &self.flow.data;
        if data.is_null() && !self.flow.building {
            return;
        }
        let building = self.flow.building;
        let mut label = if building { "Creating in n8n" } else { "n8n workflow" }.to_owned();
        if data.is_null() {
            label.push('…');
        } else {
            let count = list(&data["nodes"]).len();
            label += &format!(" · {} · {count} node{}", shorten(text(&data["name"]), 50), if count == 1 { "" } else { "s" });
        }
        let pulse = if building {
            ui.ctx().request_repaint_after(std::time::Duration::from_millis(50));
            0.6 + 0.4 * (ui.input(|i| i.time) * 3.0).sin() as f32
        } else {
            1.0
        };
        let color = if building { ACCENT } else { OK };
        let button = egui::Button::new(RichText::new(format!("     {label}")).size(12.5)
                .color(if building { ACCENT } else { SOFT }))
            .fill(SURFACE).corner_radius(20).stroke(Stroke::new(1.0, if building { ACCENT } else { LINE_STRONG }));
        let pill = ui.vertical_centered(|ui| ui.add(button)).inner;
        ui.painter().circle_filled(pill.rect.left_center() + egui::vec2(16.0, 0.0), 4.0, color.gamma_multiply(pulse));
        if pill.on_hover_text("See the workflow").clicked() {
            self.flow.open = !self.flow.open;
        }
        ui.add_space(2.0);
    }

    pub fn draw_flow(&mut self, ui: &mut Ui) {
        let data = self.flow.data.clone();
        ui.horizontal(|ui| {
            ui.set_height(56.0);
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if icon_button(ui, icon::X, "Close").clicked() {
                    self.flow.open = false;
                }
                if icon_button(ui, icon::EXPAND, "Show it all").clicked() {
                    self.flow.view = None;
                }
                ui.label(dim(if self.flow.building { "Creating…" } else if data.is_null() { "" }
                             else if data["saved"] == true { "Saved in n8n" } else { "Draft" }));
                ui.with_layout(egui::Layout::left_to_right(egui::Align::Center), |ui| {
                    let name = if data.is_null() { "n8n workflow" } else { text(&data["name"]) };
                    ui.add(egui::Label::new(bold(name, 14.0)).truncate());
                });
            });
        });
        egui::TopBottomPanel::bottom("flow-ask").show_separator_line(false)
            .frame(egui::Frame::new().inner_margin(Margin { left: 0, right: 0, top: 10, bottom: 0 }))
            .show_inside(ui, |ui| self.draw_flow_ask(ui, &data));
        egui::CentralPanel::default().frame(egui::Frame::NONE).show_inside(ui, |ui| self.draw_flow_canvas(ui, &data));
    }

    fn draw_flow_ask(&mut self, ui: &mut Ui, data: &Value) {
        if let Some(node) = list(&data["nodes"]).iter().find(|n| text(&n["name"]) == self.flow.chosen) {
            frame(SURFACE, LINE, 10, 10).show(ui, |ui| {
                ui.set_width(ui.available_width());
                ui.horizontal(|ui| {
                    ui.label(bold(text(&node["name"]), 13.0));
                    ui.label(dim(text(&node["kind"])));
                });
                if !text(&node["run"]["error"]).is_empty() {
                    ui.add(egui::Label::new(RichText::new(text(&node["run"]["error"])).size(12.0).color(BAD)).wrap());
                }
                egui::ScrollArea::vertical().id_salt("flow-node").max_height(150.0).show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    let shown = RichText::new(text(&node["parameters"])).monospace().size(11.5).color(SOFT);
                    ui.add(egui::Label::new(shown).wrap());
                });
            });
            ui.add_space(4.0);
        }
        let id = egui::Id::new("flow-words");
        let mut send = ui.memory(|m| m.has_focus(id))
            && ui.input_mut(|i| !i.modifiers.shift && i.consume_key(egui::Modifiers::NONE, egui::Key::Enter));
        let hint = if self.flow.chosen.is_empty() { "Suggest a change, or pick a node first".to_owned() }
                   else { format!("Suggest a change to “{}”", self.flow.chosen) };
        let field = ui.add(egui::TextEdit::multiline(&mut self.flow.words).id(id).desired_rows(2)
            .desired_width(f32::INFINITY).margin(FIELD).hint_text(hint));
        if std::mem::take(&mut self.flow.focus) {
            field.request_focus();
        }
        ui.horizontal(|ui| {
            if ghost(ui, "Open in n8n").clicked() {
                self.send_then("/api/n8n/open", json!({}), |_, _| {});
            }
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| send |= primary(ui, "Suggest").clicked());
        });
        let words = self.flow.words.trim().to_owned();
        if send && !words.is_empty() {
            self.flow.words.clear();
            let node = if self.flow.chosen.is_empty() { String::new() } else { format!(", node \"{}\"", self.flow.chosen) };
            self.say_to_agent(if data.is_null() { words } else {
                format!("In the n8n workflow \"{}\"{node}: {words}", text(&data["name"]))
            });
        }
    }

    fn draw_flow_canvas(&mut self, ui: &mut Ui, data: &Value) {
        let (area, response) = ui.allocate_exact_size(ui.available_size(), Sense::click_and_drag());
        ui.painter().rect(area, 12.0, BG, Stroke::new(1.0, LINE), egui::StrokeKind::Inside);
        let nodes = list(&data["nodes"]);
        if nodes.is_empty() {
            let note = if self.flow.building { "Creating the workflow…" } else { "Nothing drawn yet" };
            ui.painter().text(area.center(), egui::Align2::CENTER_CENTER, note, egui::FontId::proportional(13.0), DIM);
            return;
        }
        let mut all = Rect::NOTHING;
        for node in nodes {
            all = all.union(Rect::from_min_size(corner(node), NODE));
        }
        let all = all.expand(40.0);
        let (mut zoom, mut offset) = self.flow.view.unwrap_or_else(|| {
            let zoom = (area.width() / all.width()).min(area.height() / all.height()).min(1.2);
            (zoom, area.size() / 2.0 - all.center().to_vec2() * zoom)
        });
        if response.dragged() {
            offset += response.drag_delta();
            self.flow.view = Some((zoom, offset));
        }
        if let Some(pointer) = response.hover_pos() {
            let (scroll, pinch) = ui.input(|i| (i.smooth_scroll_delta.y, i.zoom_delta()));
            let wanted = (zoom * pinch * (scroll / 400.0).exp()).clamp(0.15, 2.5);
            if wanted != zoom && (scroll != 0.0 || pinch != 1.0) {
                let at = pointer - area.min;
                offset = at - (at - offset) * (wanted / zoom);
                zoom = wanted;
                self.flow.view = Some((zoom, offset));
            }
        }
        let place = |p: Pos2| area.min + offset + p.to_vec2() * zoom;
        let painter = ui.painter_at(area.shrink(1.0));
        let places: HashMap<&str, Pos2> = nodes.iter().map(|n| (text(&n["name"]), corner(n))).collect();
        let wires = list(&data["wires"]);
        for wire in wires {
            let (Some(from), Some(to)) = (places.get(text(&wire["from"])), places.get(text(&wire["to"]))) else { continue };
            let output = wire["output"].as_u64().unwrap_or(0);
            let (a, b, bend) = if wire["ai"] == true {
                let a = *from + egui::vec2(NODE.x / 2.0, 0.0);
                let b = *to + egui::vec2(NODE.x / 2.0, NODE.y);
                (a, b, egui::vec2(0.0, -((a.y - b.y).abs() / 2.0).max(30.0)))
            } else {
                let outputs = wires.iter().filter(|w| w["ai"] != true && w["from"] == wire["from"])
                    .filter_map(|w| w["output"].as_u64()).max().unwrap_or(0) + 1;
                let a = *from + egui::vec2(NODE.x, NODE.y * (output + 1) as f32 / (outputs + 1) as f32);
                let b = *to + egui::vec2(0.0, NODE.y / 2.0);
                (a, b, egui::vec2(((b.x - a.x).abs() / 2.0).max(40.0), 0.0))
            };
            let points = [place(a), place(a + bend), place(b - bend), place(b)];
            let stroke = Stroke::new((2.0 * zoom).max(1.0), DIM);
            let curve = egui::epaint::CubicBezierShape::from_points_stroke(points, false, Color32::TRANSPARENT, stroke);
            if wire["ai"] == true {
                painter.extend(egui::Shape::dashed_line(&curve.flatten(Some(0.5)), stroke, 5.0, 5.0));
            } else {
                painter.add(curve);
            }
            if !text(&wire["label"]).is_empty() {
                let (at, side) = if wire["ai"] == true { (a - egui::vec2(0.0, 6.0), egui::Align2::CENTER_BOTTOM) }
                                 else { (a + egui::vec2(8.0, -4.0), egui::Align2::LEFT_BOTTOM) };
                painter.text(place(at), side, text(&wire["label"]), egui::FontId::proportional(13.0 * zoom), SOFT);
            }
        }
        let pointer = response.interact_pointer_pos().or(response.hover_pos());
        let mut under = None;
        for node in nodes {
            let name = text(&node["name"]);
            let rect = Rect::from_min_size(place(corner(node)), NODE * zoom);
            let key = format!("{}\n{name}", text(&data["name"]));
            let id = egui::Id::new(("flow-node", &key));
            if self.flow.seen.insert(key) {
                ui.ctx().animate_value_with_time(id, 0.0, 0.0);
            }
            let mut strength = ui.ctx().animate_value_with_time(id, 1.0, 0.5);
            if node["disabled"] == true {
                strength *= 0.45;
            }
            let run = &node["run"];
            let line = if name == self.flow.chosen { TEXT } else if run["ok"] == true { OK } else if run["ok"] == false { BAD }
                       else if node["trigger"] == true { ACCENT } else { LINE_STRONG };
            let fill = if node["fresh"] == true && self.flow.building { Color32::from_rgb(0x3a, 0x30, 0x20) } else { RAISED };
            let width = if name == self.flow.chosen { 2.5 } else { 1.5 };
            painter.rect(rect, 10.0 * zoom, fill.gamma_multiply(strength), Stroke::new(width, line.gamma_multiply(strength)),
                         egui::StrokeKind::Inside);
            let kind = if run["ok"] == true { format!("{} item(s)", run["items"]) }
                       else if run["ok"] == false { "Failed".to_owned() }
                       else { text(&node["kind"]).rsplit('.').next().unwrap_or("").to_owned() };
            painter.text(rect.min + egui::vec2(12.0, 10.0) * zoom, egui::Align2::LEFT_TOP, shorten(name, 19),
                         egui::FontId::proportional(16.0 * zoom), TEXT.gamma_multiply(strength));
            painter.text(rect.min + egui::vec2(12.0, 34.0) * zoom, egui::Align2::LEFT_TOP, shorten(&kind, 22),
                         egui::FontId::proportional(13.0 * zoom), SOFT.gamma_multiply(strength));
            if pointer.is_some_and(|p| rect.contains(p)) {
                under = Some(name);
            }
        }
        if response.clicked() {
            let name = under.unwrap_or("");
            self.flow.chosen = if name == self.flow.chosen { String::new() } else { name.to_owned() };
            self.flow.focus = !self.flow.chosen.is_empty();
        }
        if let Some(name) = under {
            response.on_hover_cursor(egui::CursorIcon::PointingHand).on_hover_text(name);
        }
    }
}
