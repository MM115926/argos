//! The colours, fonts and controls of the web interface, drawn natively.

use eframe::egui::{self, Color32, CornerRadius, FontData, FontDefinitions, FontFamily, FontId, Margin, RichText,
                   Sense, Stroke, Ui, Vec2};

pub const BG: Color32 = Color32::from_rgb(0x0b, 0x0d, 0x11);
pub const SIDE: Color32 = Color32::from_rgb(0x10, 0x13, 0x19);
pub const SURFACE: Color32 = Color32::from_rgb(0x15, 0x19, 0x22);
pub const RAISED: Color32 = Color32::from_rgb(0x1b, 0x20, 0x2b);
pub const LINE: Color32 = Color32::from_rgb(0x23, 0x29, 0x36);
pub const LINE_STRONG: Color32 = Color32::from_rgb(0x32, 0x3a, 0x4b);
pub const TEXT: Color32 = Color32::from_rgb(0xe8, 0xea, 0xf0);
pub const SOFT: Color32 = Color32::from_rgb(0xb6, 0xbc, 0xcb);
pub const DIM: Color32 = Color32::from_rgb(0x7d, 0x86, 0x9a);
pub const ACCENT: Color32 = Color32::from_rgb(0xe3, 0xab, 0x52);
pub const ON_ACCENT: Color32 = Color32::from_rgb(0x1a, 0x12, 0x04);
pub const OK: Color32 = Color32::from_rgb(0x55, 0xc5, 0x8a);
pub const BAD: Color32 = Color32::from_rgb(0xec, 0x6a, 0x73);
pub const CODE_BG: Color32 = Color32::from_rgb(0x08, 0x0a, 0x0e);
pub const ADD: Color32 = Color32::from_rgb(0x9e, 0xe6, 0xbf);
pub const DEL: Color32 = Color32::from_rgb(0xf6, 0xa7, 0xad);

pub fn soft_fill(color: Color32) -> Color32 {
    Color32::from_rgba_unmultiplied(color.r(), color.g(), color.b(), 0x1c)
}

// Segoe MDL2 Assets, present in every Windows 10 and 11
pub mod icon {
    pub const LOGS: &str = "\u{EA37}";
    pub const COG: &str = "\u{E713}";
    pub const PLUS: &str = "\u{E710}";
    pub const EYE: &str = "\u{E890}";
    pub const UNDO: &str = "\u{E7A7}";
    pub const GEAR: &str = "\u{E9E9}";
    pub const FOLDER: &str = "\u{F12B}";
    pub const IMAGE: &str = "\u{EB9F}";
    pub const SEND: &str = "\u{E74A}";
    pub const STOP: &str = "\u{E71A}";
    pub const X: &str = "\u{E711}";
    pub const CHECK: &str = "\u{E73E}";
    pub const FILE: &str = "\u{E8A5}";
    pub const PEN: &str = "\u{E70F}";
    pub const TERM: &str = "\u{E756}";
    pub const SEARCH: &str = "\u{E721}";
    pub const BOOK: &str = "\u{E8F1}";
    pub const EXPAND: &str = "\u{E740}";
    pub const SHRINK: &str = "\u{E73F}";
    pub const FIT: &str = "\u{E9A6}";
    pub const SHIELD: &str = "\u{EA18}";
    pub const BOLT: &str = "\u{E945}";
    pub const MIC: &str = "\u{E720}";
    pub const COPY: &str = "\u{E8C8}";
    pub const CALL: &str = "\u{E717}";
    pub const PHONE: &str = "\u{E8EA}";
    pub const LINK: &str = "\u{E71B}";
    pub const LOOKS: &str = "\u{E790}";
}

pub fn install(ctx: &egui::Context) {
    let mut fonts = FontDefinitions::default();
    let mut load = |name: &str, files: &[&str]| -> bool {
        let folder = std::env::var("WINDIR").unwrap_or_else(|_| r"C:\Windows".into()) + r"\Fonts\";
        for file in files {
            if let Ok(data) = std::fs::read(folder.clone() + file) {
                // Segoe UI sits low in the boxes this toolkit draws it in
                let lift = if name.starts_with("ui") || name == "mono" { -0.08 } else { 0.0 };
                let tweak = egui::FontTweak { y_offset_factor: lift, ..Default::default() };
                fonts.font_data.insert(name.into(), std::sync::Arc::new(FontData::from_owned(data).tweak(tweak)));
                return true;
            }
        }
        false
    };
    let text = load("ui", &["segoeui.ttf"]);
    let bold = load("ui-bold", &["seguisb.ttf", "segoeuib.ttf"]);
    let mono = load("mono", &["CascadiaMono.ttf", "consola.ttf"]);
    let symbols = load("symbols", &["seguisym.ttf"]);
    let icons = load("icons", &["segmdl2.ttf"]);
    let fallback: Vec<String> = fonts.families[&FontFamily::Proportional].clone();
    let family = |first: &[(&str, bool)]| -> Vec<String> {
        let mut list: Vec<String> = first.iter().filter(|(_, there)| *there).map(|(n, _)| n.to_string()).collect();
        list.extend(fallback.iter().cloned());
        list
    };
    let proportional = family(&[("ui", text), ("symbols", symbols)]);
    let strong = family(&[("ui-bold", bold), ("ui", text), ("symbols", symbols)]);
    let monospace = family(&[("mono", mono), ("symbols", symbols)]);
    let glyphs = family(&[("icons", icons)]);
    fonts.families.insert(FontFamily::Proportional, proportional);
    fonts.families.insert(FontFamily::Monospace, monospace);
    fonts.families.insert(FontFamily::Name("bold".into()), strong);
    fonts.families.insert(FontFamily::Name("icons".into()), glyphs);
    ctx.set_fonts(fonts);

    let mut style = (*ctx.style()).clone();
    use egui::TextStyle::*;
    style.text_styles = [
        (Heading, FontId::proportional(15.0)),
        (Body, FontId::proportional(13.5)),
        (Button, FontId::proportional(13.0)),
        (Small, FontId::proportional(11.5)),
        (Monospace, FontId::monospace(12.5)),
    ]
    .into();
    style.spacing.item_spacing = Vec2::new(6.0, 6.0);
    style.spacing.button_padding = Vec2::new(11.0, 6.0);
    style.spacing.interact_size.y = 30.0;
    style.spacing.scroll = egui::style::ScrollStyle::thin();
    let visuals = &mut style.visuals;
    *visuals = egui::Visuals::dark();
    visuals.panel_fill = BG;
    visuals.window_fill = SURFACE;
    visuals.window_stroke = Stroke::new(1.0, LINE_STRONG);
    visuals.window_corner_radius = CornerRadius::same(16);
    visuals.extreme_bg_color = BG;
    visuals.code_bg_color = RAISED;
    visuals.override_text_color = None;
    visuals.selection.bg_fill = Color32::from_rgba_unmultiplied(0xe3, 0xab, 0x52, 0x55);
    visuals.selection.stroke = Stroke::new(1.0, ACCENT);
    visuals.hyperlink_color = ACCENT;
    for (widget, fill, line, fore) in [
        (&mut visuals.widgets.noninteractive, SURFACE, LINE, TEXT),
        (&mut visuals.widgets.inactive, RAISED, LINE, TEXT),
        (&mut visuals.widgets.hovered, Color32::from_rgb(0x22, 0x28, 0x35), LINE_STRONG, TEXT),
        (&mut visuals.widgets.active, LINE_STRONG, ACCENT, TEXT),
        (&mut visuals.widgets.open, RAISED, LINE_STRONG, TEXT),
    ] {
        widget.bg_fill = fill;
        widget.weak_bg_fill = fill;
        widget.bg_stroke = Stroke::new(1.0, line);
        widget.fg_stroke = Stroke::new(1.0, fore);
        widget.corner_radius = CornerRadius::same(8);
    }
    ctx.set_style(style);
}

/// The padding of the web page's text fields.
pub const FIELD: egui::Margin = egui::Margin::symmetric(10, 6);

/// A key name in a box, like the page's <kbd>, centred on the left of `at`.
pub fn kbd_at(painter: &egui::Painter, at: egui::Pos2, text: &str) {
    let galley = painter.layout_no_wrap(text.to_owned(), FontId::monospace(10.5), DIM);
    let size = galley.size() + Vec2::new(10.0, 2.0);
    let rect = egui::Rect::from_min_size(at - Vec2::new(0.0, size.y / 2.0), size);
    painter.rect_stroke(rect, 5.0, Stroke::new(1.0, LINE_STRONG), egui::StrokeKind::Inside);
    painter.galley(rect.min + Vec2::new(5.0, 1.0), galley, DIM);
}

/// The width `kbd_at` takes.
pub fn kbd_width(painter: &egui::Painter, text: &str) -> f32 {
    painter.layout_no_wrap(text.to_owned(), FontId::monospace(10.5), DIM).size().x + 10.0
}

pub fn kbd(ui: &mut egui::Ui, text: &str) {
    let width = kbd_width(ui.painter(), text);
    let (rect, _) = ui.allocate_exact_size(Vec2::new(width, 17.0), egui::Sense::hover());
    kbd_at(ui.painter(), rect.left_center(), text);
}

pub fn bold(text: impl Into<String>, size: f32) -> RichText {
    RichText::new(text).family(FontFamily::Name("bold".into())).size(size)
}

pub fn glyph(code: &str, size: f32, color: Color32) -> RichText {
    RichText::new(code).family(FontFamily::Name("icons".into())).size(size).color(color)
}

pub fn dim(text: impl Into<String>) -> RichText {
    RichText::new(text).color(DIM).size(11.5)
}

pub fn caption(ui: &mut Ui, text: &str) {
    ui.label(bold(text.to_uppercase(), 11.0).color(DIM));
}

pub fn frame(fill: Color32, line: Color32, radius: u8, margin: i8) -> egui::Frame {
    egui::Frame::new()
        .fill(fill)
        .stroke(Stroke::new(1.0, line))
        .corner_radius(CornerRadius::same(radius))
        .inner_margin(Margin::same(margin))
}

/// A square button that only shows its shape under the pointer.
pub fn icon_button(ui: &mut Ui, code: &str, tip: &str) -> egui::Response {
    let (rect, response) = ui.allocate_exact_size(Vec2::splat(28.0), Sense::click());
    let hover = response.hovered();
    if hover {
        ui.painter().rect(rect, CornerRadius::same(8), RAISED, Stroke::new(1.0, LINE), egui::StrokeKind::Inside);
    }
    let color = if !ui.is_enabled() { LINE_STRONG } else if hover { TEXT } else { DIM };
    ui.painter().text(rect.center(), egui::Align2::CENTER_CENTER, code,
                      FontId::new(14.0, FontFamily::Name("icons".into())), color);
    response.on_hover_cursor(egui::CursorIcon::PointingHand).on_hover_text(tip)
}

pub fn primary(ui: &mut Ui, text: &str) -> egui::Response {
    ui.add(egui::Button::new(bold(text, 13.0).color(ON_ACCENT)).fill(ACCENT).stroke(Stroke::NONE))
}

pub fn ghost(ui: &mut Ui, text: &str) -> egui::Response {
    ui.add(egui::Button::new(text).fill(Color32::TRANSPARENT))
}

pub fn danger(ui: &mut Ui, text: &str) -> egui::Response {
    ui.add(egui::Button::new(RichText::new(text).color(BAD)).fill(Color32::TRANSPARENT))
}

pub fn link(ui: &mut Ui, text: &str) -> egui::Response {
    ui.add(egui::Button::new(RichText::new(text).size(12.0).color(DIM)).frame(false))
}

pub fn tag(ui: &mut Ui, text: &str) {
    frame(soft_fill(ACCENT), Color32::TRANSPARENT, 4, 0)
        .inner_margin(Margin::symmetric(5, 0))
        .show(ui, |ui| ui.label(bold(text, 10.0).color(ACCENT)));
}

/// The switch with its title and explanation. Returns true when it was flipped.
pub fn toggle(ui: &mut Ui, on: &mut bool, title: &str, detail: &str, accent: Color32, one_line: bool) -> bool {
    let mut changed = false;
    let width = ui.available_width();
    let inner = ui.horizontal(|ui| {
        ui.vertical(|ui| {
            ui.set_width(width - 44.0);
            ui.spacing_mut().item_spacing.y = 0.0;
            let mode = if one_line { egui::TextWrapMode::Truncate } else { egui::TextWrapMode::Wrap };
            ui.add(egui::Label::new(title).selectable(false).wrap_mode(mode));
            ui.add(egui::Label::new(dim(detail)).selectable(false).wrap_mode(mode));
        });
        let (rect, _) = ui.allocate_exact_size(Vec2::new(34.0, 20.0), Sense::hover());
        let t = ui.ctx().animate_bool(ui.id().with(title), *on);
        ui.painter().rect_filled(rect, 10.0, if *on { accent } else { LINE_STRONG });
        ui.painter().circle_filled(egui::pos2(rect.left() + 10.0 + 14.0 * t, rect.center().y), 7.0, Color32::WHITE);
    });
    let response = ui
        .interact(inner.response.rect, ui.id().with(("toggle", title)), Sense::click())
        .on_hover_cursor(egui::CursorIcon::PointingHand);
    if response.clicked() {
        *on = !*on;
        changed = true;
    }
    changed
}
