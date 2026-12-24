//! The window's layout, the header, the empty screen and the composer.

use eframe::egui::{self, Color32, Margin, RichText, Sense, Ui};
use serde_json::json;

use crate::app::{duration, text, texture, App, Rename, Wide};
use crate::theme::*;

/// Whether the agent asks before acting.
fn badge(ui: &mut Ui, free: bool) {
    let color = if free { BAD } else { SOFT };
    let mut job = egui::text::LayoutJob::default();
    let mut add = |text: &str, family: egui::FontFamily, size: f32| {
        job.append(text, 0.0, egui::TextFormat {
            font_id: egui::FontId::new(size, family), color, valign: egui::Align::Center, ..Default::default()
        });
    };
    add(if free { icon::BOLT } else { icon::SHIELD }, egui::FontFamily::Name("icons".into()), 11.0);
    add(if free { "  Free mode" } else { "  Asks first" }, egui::FontFamily::Proportional, 11.5);
    let pill = egui::Button::new(job).corner_radius(20).sense(Sense::hover())
        .fill(if free { soft_fill(BAD) } else { Color32::TRANSPARENT })
        .stroke(egui::Stroke::new(1.0, if free { BAD } else { LINE }));
    ui.add(pill);
}

const SUGGESTIONS: [(&str, &str, &str, &str); 4] = [
    (icon::FOLDER, "Understand the project", "Structure and main parts", "Explain the structure of this project."),
    (icon::SEARCH, "Hunt bugs", "Review and propose fixes", "Look for bugs in the code and propose fixes."),
    (icon::TERM, "Write tests", "Create and run them",
     "Write tests for the most important part of the code and run them."),
    (icon::EYE, "Use the camera", "Turn it on in Vision", "Look through the camera and tell me what you see."),
];

fn column(ui: &mut Ui, limit: f32, add: impl FnOnce(&mut Ui)) {
    let width = (ui.available_width() - 48.0).min(limit);
    let side = ((ui.available_width() - width) / 2.0).max(0.0);
    ui.horizontal_top(|ui| {
        ui.spacing_mut().item_spacing.x = 0.0;
        ui.add_space(side);
        ui.vertical(|ui| {
            ui.set_width(width);
            ui.spacing_mut().item_spacing.x = 6.0;
            add(ui);
        });
    });
}

impl App {
    pub fn draw(&mut self, ctx: &egui::Context) {
        self.keys(ctx);
        self.receive_files(ctx);
        if self.vision.fullscreen {
            self.draw_fullscreen(ctx);
            return;
        }
        if let Some(wide) = self.wide {
            self.draw_wide(ctx, wide);
            return;
        }
        let narrow = ctx.screen_rect().width() < 1150.0;
        egui::SidePanel::left("side").resizable(false)
            .exact_width(if ctx.screen_rect().width() < 760.0 { 220.0 } else { 272.0 })
            .frame(egui::Frame::new().fill(SIDE))
            .show(ctx, |ui| {
                egui::TopBottomPanel::top("brand").show_separator_line(false)
                    .frame(egui::Frame::new().fill(SIDE)).show_inside(ui, |ui| self.draw_side(ui));
                egui::TopBottomPanel::bottom("footer").frame(egui::Frame::new().fill(SIDE))
                    .show_inside(ui, |ui| self.draw_side_footer(ui));
                egui::CentralPanel::default().frame(egui::Frame::new().fill(SIDE))
                    .show_inside(ui, |ui| self.draw_side_list(ui));
            });
        if self.logs.open {
            self.draw_logs(ctx);
        }
        if self.vision.open && !self.state["vision"].is_null() {
            egui::SidePanel::right("vision").resizable(false).exact_width(340.0)
                .frame(egui::Frame::new().fill(SIDE).inner_margin(Margin { left: 16, right: 16, top: 0, bottom: 12 }))
                .show(ctx, |ui| self.draw_vision(ui));
        }
        if self.flow.open {
            egui::SidePanel::right("flow").resizable(true).default_width((ctx.screen_rect().width() * 0.42).min(620.0))
                .width_range(320.0..=(ctx.screen_rect().width() * 0.6).max(320.0))
                .frame(egui::Frame::new().fill(SIDE).inner_margin(Margin { left: 16, right: 16, top: 0, bottom: 16 }))
                .show(ctx, |ui| self.draw_flow(ui));
        }
        if self.map.open {
            egui::SidePanel::right("map").resizable(true).default_width((ctx.screen_rect().width() * 0.5).min(760.0))
                .width_range(360.0..=(ctx.screen_rect().width() * 0.7).max(360.0))
                .frame(egui::Frame::new().fill(SIDE).inner_margin(Margin { left: 16, right: 16, top: 0, bottom: 16 }))
                .show(ctx, |ui| self.draw_map(ui));
        }
        if self.system.open {
            self.draw_system(ctx);
        }
        if self.inbox.open {
            self.draw_inbox(ctx);
        }
        egui::TopBottomPanel::top("bar").exact_height(56.0)
            .frame(egui::Frame::new().fill(BG).inner_margin(Margin { left: 22, right: 16, top: 0, bottom: 0 }))
            .show(ctx, |ui| self.draw_header(ui, narrow));
        if self.voice.open {
            egui::CentralPanel::default().frame(egui::Frame::NONE).show(ctx, |ui| self.draw_voice_mode(ui));
            self.draw_dialogs(ctx);
            self.draw_toast(ctx);
            return;
        }
        egui::TopBottomPanel::bottom("dock").show_separator_line(false)
            .frame(egui::Frame::new().fill(BG).inner_margin(Margin { left: 0, right: 0, top: 4, bottom: 18 }))
            .show(ctx, |ui| column(ui, 780.0, |ui| self.draw_composer(ui, narrow)));
        egui::CentralPanel::default().frame(egui::Frame::new().fill(BG)).show(ctx, |ui| {
            if self.chat.is_empty() && !self.streaming {
                egui::ScrollArea::vertical().id_salt("empty").auto_shrink([false, false])
                    .show(ui, |ui| self.draw_empty(ui));
            } else {
                egui::ScrollArea::vertical().id_salt("log").stick_to_bottom(true).auto_shrink([false, false])
                    .show(ui, |ui| {
                        ui.add_space(26.0);
                        column(ui, 780.0, |ui| self.draw_chat(ui));
                        ui.add_space(12.0);
                    });
            }
        });
        self.draw_dialogs(ctx);
        self.draw_toast(ctx);
    }

    /// Gives the whole screen to a panel, or takes it back.
    pub fn widen(&mut self, wide: Option<Wide>) {
        if self.wide != wide {
            self.wide = wide;
            self.ctx.send_viewport_cmd(egui::ViewportCommand::Fullscreen(wide.is_some()));
        }
    }

    fn draw_wide(&mut self, ctx: &egui::Context, wide: Wide) {
        egui::CentralPanel::default().frame(egui::Frame::new().fill(SIDE).inner_margin(Margin { left: 16, right: 16, top: 0, bottom: 16 }))
            .show(ctx, |ui| match wide {
                Wide::Flow => self.draw_flow(ui),
                Wide::Map => self.draw_map(ui),
            });
        self.draw_dialogs(ctx);
        self.draw_toast(ctx);
        if ctx.input(|i| i.key_pressed(egui::Key::Escape)) {
            self.widen(None);
        }
    }

    /// The button of a panel that takes it to the whole screen and back.
    pub fn draw_widen(&mut self, ui: &mut Ui, wide: Wide) {
        let on = self.wide.is_some();
        let (code, tip) = if on { (icon::SHRINK, "Leave full screen (Esc)") } else { (icon::EXPAND, "Full screen") };
        if icon_button(ui, code, tip).clicked() {
            self.widen(if on { None } else { Some(wide) });
        }
    }

    fn keys(&mut self, ctx: &egui::Context) {
        let ctrl = egui::Modifiers::CTRL;
        if ctx.input_mut(|i| i.consume_key(ctrl, egui::Key::K)) {
            self.new_chat();
        }
        let waiting = self.chat.iter().any(|e| matches!(&e.item, crate::chat::Item::Tool(t) if t.background));
        if waiting && ctx.input_mut(|i| i.consume_key(ctrl, egui::Key::B)) {
            self.background();
        }
    }

    fn draw_header(&mut self, ui: &mut Ui, narrow: bool) {
        ui.horizontal_centered(|ui| {
            ui.spacing_mut().item_spacing.x = 12.0;
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if !self.state["vision"].is_null()
                    && ui.add(egui::Button::new(format!("👁  Vision")).fill(Color32::TRANSPARENT)).clicked() {
                    self.vision.open = !self.vision.open;
                }
                if ui.add(egui::Button::new("System").fill(Color32::TRANSPARENT)).on_hover_text("CPU, GPU, temperatures, memory and model")
                    .clicked() {
                    self.system.open = !self.system.open;
                }
                self.draw_inbox_button(ui);
                if ui.add(egui::Button::new("Map").fill(Color32::TRANSPARENT)).on_hover_text("Which files of the project use which")
                    .clicked() {
                    self.map.open = !self.map.open;
                }
                self.draw_voice_button(ui);
                if icon_button(ui, icon::UNDO, "Undo the agent's last edit").clicked() {
                    self.send_then("/api/undo", serde_json::json!({}), |app, data| {
                        app.say(text(&data["message"]).to_owned(), false);
                    });
                }
                if let Some(context) = self.context.filter(|c| *c > 0) {
                    if ui.ctx().screen_rect().width() >= 760.0 {
                        // A plain vertical block here would take the whole bar and hide the title
                        let size = egui::vec2(132.0, 56.0);
                        ui.allocate_ui_with_layout(size, egui::Layout::top_down(egui::Align::Min), |ui| {
                            ui.spacing_mut().item_spacing.y = 3.0;
                            ui.add_space(13.0);
                            ui.label(dim(format!("{:.1}k / {:.0}k tokens", self.used as f64 / 1000.0,
                                                 context as f64 / 1000.0)));
                            let (rect, _) = ui.allocate_exact_size(egui::vec2(132.0, 4.0), Sense::hover());
                            ui.painter().rect_filled(rect, 4.0, LINE);
                            let part = (self.used as f32 / context as f32).min(1.0);
                            let mut fill = rect;
                            fill.set_width(rect.width() * part);
                            ui.painter().rect_filled(fill, 4.0, ACCENT);
                        });
                    }
                }
                ui.label(RichText::new(&self.speed).size(11.0).color(SOFT)).on_hover_text("Tokens per second");
                let total = self.worked + self.started_at.map_or(0.0, |s| s.elapsed().as_secs_f64());
                if total > 0.0 {
                    let mut tip = "Time Argos has worked in this chat".to_owned();
                    if let Some(start) = self.started {
                        tip += &format!(" · started {}", crate::app::clock(start));
                    }
                    ui.label(RichText::new(format!("⏱ {}", duration(total))).size(11.0).color(SOFT)).on_hover_text(tip);
                }
                let free = self.config()["free_mode"] == true;
                if free || !narrow {
                    badge(ui, free);
                }
                ui.with_layout(egui::Layout::left_to_right(egui::Align::Center), |ui| {
                    ui.vertical(|ui| {
                        ui.spacing_mut().item_spacing.y = 0.0;
                        ui.add_space(9.0);
                        self.draw_title(ui);
                    });
                });
            });
        });
    }

    fn draw_title(&mut self, ui: &mut Ui) {
        let id = text(&self.state["chat"]["id"]).to_owned();
        if self.rename.as_ref().is_some_and(|r| r.in_title) {
            self.rename_field(ui);
        } else {
            let saved = crate::app::list(&self.state["chats"]).iter().find(|c| text(&c["id"]) == id)
                .map(|c| text(&c["title"]).to_owned());
            let title = [saved.unwrap_or_default(), text(&self.state["chat"]["title"]).to_owned(),
                         self.title_from_chat.clone(), "New chat".into()]
                .into_iter().find(|t| !t.is_empty()).unwrap_or_default().replace('\n', " ");
            let label = ui.add(egui::Label::new(bold(title.as_str(), 14.0)).truncate().selectable(false)
                .sense(Sense::click()));
            if label.on_hover_text("Double-click to rename").double_clicked() {
                self.rename = Some(Rename { id, value: title.clone(), old: title, in_title: true, focus: true });
            }
        }
        let profile = self.active_profile();
        let model = if text(&profile["model"]).is_empty() { text(&profile["name"]) } else { text(&profile["model"]) };
        let folder = text(&self.config()["workspace"]).split(['\\', '/']).filter(|p| !p.is_empty()).last().unwrap_or("");
        let line = [model, folder].into_iter().filter(|p| !p.is_empty()).collect::<Vec<_>>().join("  ·  ");
        ui.add(egui::Label::new(dim(line)).truncate());
    }

    fn draw_empty(&mut self, ui: &mut Ui) {
        let height = ui.available_height();
        let short = ui.ctx().screen_rect().height() < 760.0;
        let hero = if short { 170.0 } else { (ui.ctx().screen_rect().height() * 0.38).clamp(180.0, 340.0) };
        let content = hero + 60.0 + 20.0 + 140.0;
        ui.add_space(((height - content) / 2.0).max(12.0));
        ui.vertical_centered(|ui| {
            let busy = self.streaming;
            let mode = text(self.option("animations")).to_owned();
            let width = (ui.available_width() * 0.9).min(440.0);
            self.hero.show(ui, egui::vec2(width, hero), busy, &mode);
            // the title's moving rainbow
            let time = if mode == "off" { 0.0 } else { ui.input(|i| i.time) as f32 };
            let stops = [[255.0, 184.0, 76.0], [255.0, 92.0, 138.0], [164.0, 108.0, 255.0], [72.0, 214.0, 255.0]];
            let title = "What are we building?";
            let mut job = egui::text::LayoutJob::default();
            for (i, c) in title.chars().enumerate() {
                let at = ((i as f32 / title.len() as f32) * 1.4 + time / 3.0).rem_euclid(4.0);
                let (a, b) = (stops[at as usize % 4], stops[(at as usize + 1) % 4]);
                let mix = |n: usize| (a[n] + (b[n] - a[n]) * at.fract()) as u8;
                job.append(&c.to_string(), 0.0, egui::TextFormat {
                    font_id: egui::FontId::new(24.0, egui::FontFamily::Name("bold".into())),
                    color: Color32::from_rgb(mix(0), mix(1), mix(2)),
                    ..Default::default()
                });
            }
            ui.add(egui::Label::new(job).selectable(false));
            ui.label(RichText::new("Your folder, your model, your machine.").color(DIM));
        });
        ui.add_space(20.0);
        let width = (ui.available_width() - 48.0).min(560.0);
        let two = ui.ctx().screen_rect().width() >= 760.0;
        column(ui, 560.0, |ui| {
            let card = if two { (width - 10.0) / 2.0 } else { width };
            for pair in SUGGESTIONS.chunks(if two { 2 } else { 1 }) {
                ui.horizontal(|ui| {
                    ui.spacing_mut().item_spacing.x = 10.0;
                    for (symbol, title, detail, prompt) in pair {
                        let (rect, response) = ui.allocate_exact_size(egui::vec2(card, 58.0), Sense::click());
                        let line = if response.hovered() { LINE_STRONG } else { LINE };
                        ui.painter().rect(rect, 10.0, SURFACE, egui::Stroke::new(1.0, line), egui::StrokeKind::Inside);
                        let painter = ui.painter_at(rect);
                        painter.text(rect.min + egui::vec2(22.0, 21.0), egui::Align2::CENTER_CENTER, symbol,
                            egui::FontId::new(15.0, egui::FontFamily::Name("icons".into())), ACCENT);
                        painter.text(rect.min + egui::vec2(42.0, 12.0), egui::Align2::LEFT_TOP, title,
                            egui::FontId::new(13.0, egui::FontFamily::Name("bold".into())), TEXT);
                        painter.text(rect.min + egui::vec2(42.0, 31.0), egui::Align2::LEFT_TOP, detail,
                            egui::FontId::proportional(12.0), DIM);
                        if response.on_hover_cursor(egui::CursorIcon::PointingHand).clicked() {
                            self.input = (*prompt).to_owned();
                            self.focus_input = true;
                        }
                    }
                });
                ui.add_space(4.0);
            }
        });
    }

    fn draw_composer(&mut self, ui: &mut Ui, narrow: bool) {
        let id = egui::Id::new("composer-input");
        let focused = ui.memory(|m| m.has_focus(id));
        let line = if focused { ACCENT } else { LINE_STRONG };
        let enter_sends = self.option("enter_sends") != false;
        // Before the field sees the key, or Enter would add a line
        let mut send = focused && ui.input_mut(|i| {
            let wanted = if enter_sends { !i.modifiers.shift && !i.modifiers.ctrl } else { i.modifiers.ctrl };
            wanted && i.consume_key(if enter_sends { egui::Modifiers::NONE } else { egui::Modifiers::CTRL },
                                    egui::Key::Enter)
        });
        let mut plan = focused && ui.input_mut(|i| i.consume_key(egui::Modifiers::SHIFT, egui::Key::Tab));
        self.draw_voice_bar(ui);
        self.draw_flow_pill(ui);
        frame(SURFACE, line, 16, 6).show(ui, |ui| {
            ui.set_width(ui.available_width());
            self.draw_queue(ui);
            self.draw_thumbs(ui);
            egui::ScrollArea::vertical().id_salt("input").max_height(220.0).show(ui, |ui| {
                let field = ui.add(egui::TextEdit::multiline(&mut self.input).id(id).frame(false).desired_rows(1)
                    .desired_width(f32::INFINITY).margin(Margin::symmetric(10, 8))
                    .font(egui::FontId::proportional(14.0))
                    .hint_text(if self.planning { "Describe the task: Argos looks and proposes a plan first" }
                               else if self.goal.as_ref().is_some_and(String::is_empty) { "Say the goal: Argos works until it is reached" }
                               else { "Ask anything, or type /skill…" }));
                if self.focus_input {
                    field.request_focus();
                    self.focus_input = false;
                }
            });
            ui.horizontal(|ui| {
                if icon_button(ui, icon::IMAGE, "Attach images, video or documents").clicked() {
                    self.pick_files();
                }
                let (fill, color) = if self.planning { (soft_fill(ACCENT), ACCENT) } else { (Color32::TRANSPARENT, DIM) };
                let button = egui::Button::new(RichText::new("Plan").size(12.0).color(color)).fill(fill)
                    .stroke(egui::Stroke::new(1.0, if self.planning { ACCENT } else { LINE })).corner_radius(8);
                plan |= ui.add(button).on_hover_text("Plan mode: it only looks and proposes a plan; nothing changes \
                                                       until you approve it (Shift+Tab)").clicked();
                let (fill, color) = if self.goal.is_some() { (soft_fill(ACCENT), ACCENT) } else { (Color32::TRANSPARENT, DIM) };
                let button = egui::Button::new(RichText::new("Goal").size(12.0).color(color)).fill(fill)
                    .stroke(egui::Stroke::new(1.0, if self.goal.is_some() { ACCENT } else { LINE })).corner_radius(8);
                let about = match &self.goal {
                    Some(goal) if !goal.is_empty() => format!("Working until this is reached: {goal}\nClick to give the goal up"),
                    _ => "Goal mode: your next message is a goal, and Argos does not stop until it is reached and checked \
                          (/goal)".to_owned(),
                };
                if ui.add(button).on_hover_text(about).clicked() {
                    self.focus_input = true;
                    self.send_then("/api/goal", json!({"on": self.goal.is_none()}), |app, reply| {
                        app.goal = crate::app::goal_of(&reply);
                    });
                }
                if enter_sends && !narrow {
                    for (key, what) in [("Enter", "send"), ("Shift Enter", "new line")] {
                        kbd(ui, key);
                        ui.label(dim(what));
                    }
                }
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    let size = egui::vec2(32.0, 32.0);
                    if self.streaming {
                        let stop = egui::Button::new(glyph(icon::STOP, 12.0, TEXT)).fill(RAISED)
                            .stroke(egui::Stroke::NONE).corner_radius(10);
                        if ui.add_sized(size, stop).on_hover_text("Stop").clicked() {
                            self.stop();
                        }
                    } else {
                        let button = egui::Button::new(glyph(icon::SEND, 14.0, ON_ACCENT)).fill(ACCENT)
                            .stroke(egui::Stroke::NONE).corner_radius(10);
                        send |= ui.add_sized(size, button).on_hover_text("Send").clicked();
                    }
                    self.draw_mic(ui);
                });
            });
        });
        if send {
            self.submit();
        }
        if plan {
            self.planning = !self.planning;
            self.send_then("/api/plan", json!({"on": self.planning}), |app, reply| {
                app.planning = reply["planning"] == true;
            });
        }
    }

    fn draw_queue(&mut self, ui: &mut Ui) {
        let mut now = None;
        let mut remove = None;
        for (i, message) in self.queued.iter().enumerate() {
            ui.horizontal(|ui| {
                tag(ui, if message.sending { "Sending" } else { "Queued" });
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if icon_button(ui, icon::X, "Remove from the queue").clicked() {
                        remove = Some(i);
                    }
                    if self.streaming && !message.sending
                        && ghost(ui, "Send now").on_hover_text("Interrupt and give it to the model now").clicked() {
                        now = Some(i);
                    }
                    ui.with_layout(egui::Layout::left_to_right(egui::Align::Center), |ui| {
                        let shown = if message.text.is_empty() {
                            format!("{} attachment(s)", message.images.len() + message.files.len())
                        } else {
                            message.text.replace('\n', " ")
                        };
                        ui.add(egui::Label::new(RichText::new(shown).size(12.0).color(SOFT)).truncate());
                    });
                });
            });
        }
        if let Some(i) = now {
            self.send_now(i);
        }
        if let Some(i) = remove {
            self.unqueue(i);
        }
    }

    fn draw_thumbs(&mut self, ui: &mut Ui) {
        if self.attached.images.is_empty() && self.attached.files.is_empty() {
            return;
        }
        ui.horizontal_wrapped(|ui| {
            let mut picture = None;
            for (i, (_, thumbnail)) in self.attached.images.iter().enumerate() {
                let response = match thumbnail {
                    Some(t) => ui.add(egui::Image::new(t).max_height(52.0).corner_radius(8).sense(Sense::click())),
                    None => ui.button("image"),
                };
                if response.on_hover_text("Remove").clicked() {
                    picture = Some(i);
                }
            }
            let mut file = None;
            for (i, (name, _)) in self.attached.files.iter().enumerate() {
                if ui.button(RichText::new(name).size(12.0)).on_hover_text("Remove").clicked() {
                    file = Some(i);
                }
            }
            if let Some(i) = picture {
                self.attached.images.remove(i);
            }
            if let Some(i) = file {
                self.attached.files.remove(i);
            }
        });
    }

    // -- attachments ------------------------------------------------------------
    fn pick_files(&mut self) {
        let api = self.api.clone();
        std::thread::spawn(move || {
            for path in rfd::FileDialog::new().set_title("Attach").pick_files().unwrap_or_default() {
                api.post(move |app| app.attach_path(&path));
            }
        });
    }

    fn attach_path(&mut self, path: &std::path::Path) {
        let name = path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
        if std::fs::metadata(path).is_ok_and(|m| m.len() > 100_000_000) {
            return self.say(format!("{name} is larger than 100 MB"), true);
        }
        match std::fs::read(path) {
            Ok(data) => self.attach_bytes(name, data),
            Err(error) => self.say(format!("{name}: {error}"), true),
        }
    }

    fn attach_bytes(&mut self, name: String, data: Vec<u8>) {
        use base64::Engine;
        let encoded = base64::engine::general_purpose::STANDARD.encode(&data);
        let lower = name.to_lowercase();
        if [".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"].iter().any(|e| lower.ends_with(e)) {
            let thumbnail = texture(&self.ctx, &data);
            self.attached.images.push((encoded, thumbnail));
        } else {
            self.attached.files.push((name, encoded));
        }
    }

    /// Files dropped on the window and pictures pasted from the clipboard.
    fn receive_files(&mut self, ctx: &egui::Context) {
        for file in ctx.input(|i| i.raw.dropped_files.clone()) {
            if let Some(path) = file.path {
                self.attach_path(&path);
            }
        }
        // egui swallows Ctrl+V when the clipboard holds no text, but the key release still arrives
        let pasted = ctx.input(|i| {
            i.events.iter().any(|e| matches!(e, egui::Event::Key { key: egui::Key::V, pressed: false, modifiers, .. }
                if modifiers.ctrl))
        });
        if !pasted {
            return;
        }
        let Ok(mut clipboard) = arboard::Clipboard::new() else { return };
        if let Ok(picture) = clipboard.get_image() {
            let (width, height) = (picture.width as u32, picture.height as u32);
            if let Some(rgba) = image::RgbaImage::from_raw(width, height, picture.bytes.into_owned()) {
                let mut png = std::io::Cursor::new(Vec::new());
                if rgba.write_to(&mut png, image::ImageFormat::Png).is_ok() {
                    self.attach_bytes("pasted.png".into(), png.into_inner());
                }
            }
        }
    }

    fn draw_toast(&mut self, ctx: &egui::Context) {
        let Some((message, bad, _)) = &self.toast else { return };
        egui::Area::new(egui::Id::new("toast")).anchor(egui::Align2::RIGHT_TOP, [-18.0, 66.0])
            .order(egui::Order::Tooltip).show(ctx, |ui| {
                let shown = frame(RAISED, LINE_STRONG, 10, 0).inner_margin(Margin::symmetric(15, 11)).show(ui, |ui| {
                    ui.set_max_width(350.0);
                    ui.add(egui::Label::new(message.as_str()).wrap());
                });
                let r = shown.response.rect;
                ui.painter().vline(r.left() + 1.5, r.y_range().shrink(6.0),
                                   egui::Stroke::new(3.0, if *bad { BAD } else { ACCENT }));
            });
    }
}
