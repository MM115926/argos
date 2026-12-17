//! The same small Markdown as markdown.js: paragraphs, lists, headings, quotes, code, bold.

use eframe::egui::text::{LayoutJob, TextFormat};
use eframe::egui::{self, Color32, FontFamily, FontId, RichText, Ui};

use crate::theme::*;

#[derive(Clone)]
pub enum Block {
    Paragraph(String),
    Item(String, String), // marker, text
    Heading(String),
    Quote(String),
    Code(String, String), // language, code
}

fn prose(out: &mut Vec<Block>, text: &str) {
    let mut paragraph: Vec<&str> = Vec::new();
    let mut number = 0;
    let flush = |out: &mut Vec<Block>, paragraph: &mut Vec<&str>| {
        if !paragraph.is_empty() {
            out.push(Block::Paragraph(paragraph.join("\n")));
            paragraph.clear();
        }
    };
    for line in text.split('\n') {
        let trimmed = line.trim_start();
        let bullet = trimmed.strip_prefix("- ").or_else(|| trimmed.strip_prefix("* "));
        let digits = trimmed.len() - trimmed.trim_start_matches(|c: char| c.is_ascii_digit()).len();
        let ordered = (digits > 0).then(|| &trimmed[digits..])
            .and_then(|rest| rest.strip_prefix(". ").or_else(|| rest.strip_prefix(") ")));
        let hashes = line.len() - line.trim_start_matches('#').len();
        if let Some(item) = bullet {
            flush(out, &mut paragraph);
            number = 0;
            out.push(Block::Item("•".into(), item.trim_start().into()));
        } else if let Some(item) = ordered {
            flush(out, &mut paragraph);
            number = if number == 0 { trimmed[..digits].parse().unwrap_or(1) } else { number + 1 };
            out.push(Block::Item(format!("{number}."), item.trim_start().into()));
        } else if (1..=4).contains(&hashes) && line[hashes..].starts_with(' ') {
            flush(out, &mut paragraph);
            out.push(Block::Heading(line[hashes..].trim_start().into()));
        } else if let Some(quote) = line.strip_prefix('>') {
            flush(out, &mut paragraph);
            out.push(Block::Quote(quote.trim_start().into()));
        } else if line.trim().is_empty() {
            flush(out, &mut paragraph);
            number = 0;
        } else {
            number = 0;
            paragraph.push(line);
        }
    }
    flush(out, &mut paragraph);
}

pub fn parse(text: &str) -> Vec<Block> {
    let mut out = Vec::new();
    let mut plain = String::new();
    let mut code: Option<(String, String)> = None;
    for line in text.split('\n') {
        if let Some(rest) = line.trim_start().strip_prefix("```") {
            match code.take() {
                Some((language, body)) => out.push(Block::Code(language, body.trim_end_matches('\n').into())),
                None => {
                    prose(&mut out, &plain);
                    plain.clear();
                    code = Some((rest.trim().into(), String::new()));
                }
            }
        } else if let Some((_, body)) = &mut code {
            body.push_str(line);
            body.push('\n');
        } else {
            plain.push_str(line);
            plain.push('\n');
        }
    }
    match code {
        Some((language, body)) => out.push(Block::Code(language, body.trim_end_matches('\n').into())),
        None => prose(&mut out, &plain),
    }
    out
}

/// Text with `code` and **bold** runs.
fn inline(text: &str, size: f32, color: Color32, strong: bool) -> LayoutJob {
    let mut job = LayoutJob::default();
    let family = |b: bool| if b { FontFamily::Name("bold".into()) } else { FontFamily::Proportional };
    let format = |font: FontId, color, background| TextFormat {
        font_id: font, color, background, line_height: Some(size * 1.6), valign: egui::Align::Center,
        ..Default::default()
    };
    let mut rest = text;
    while !rest.is_empty() {
        let code = rest.find('`').and_then(|a| {
            let end = rest[a + 1..].find(['`', '\n'])?;
            (end > 0 && rest[a + 1 + end..].starts_with('`')).then_some((a, a + 1 + end + 1, 1, true))
        });
        let bold = rest.find("**").and_then(|a| {
            let end = rest[a + 2..].find(['*', '\n'])?;
            (end > 0 && rest[a + 2 + end..].starts_with("**")).then_some((a, a + 2 + end + 2, 2, false))
        });
        let found = [code, bold].into_iter().flatten().min_by_key(|f| f.0);
        let Some((start, end, mark, is_code)) = found else { break };
        job.append(&rest[..start], 0.0, format(FontId::new(size, family(strong)), color, Color32::TRANSPARENT));
        let inner = &rest[start + mark..end - mark];
        if is_code {
            // no line height of its own, so the highlight hugs the letters
            let tight = TextFormat { line_height: None, ..format(FontId::monospace(size * 0.9), color, RAISED) };
            job.append(inner, 0.0, tight);
        } else {
            job.append(inner, 0.0, format(FontId::new(size, family(true)), color, Color32::TRANSPARENT));
        }
        rest = &rest[end..];
    }
    job.append(rest, 0.0, format(FontId::new(size, family(strong)), color, Color32::TRANSPARENT));
    job
}

fn text(ui: &mut Ui, value: &str, size: f32, color: Color32, strong: bool) {
    let mut job = inline(value, size, color, strong);
    job.wrap.max_width = ui.available_width();
    ui.add(egui::Label::new(job).wrap());
}

pub fn show(ui: &mut Ui, blocks: &[Block], id: egui::Id) {
    render(ui, blocks, id, 13.5, TEXT);
}

/// The same, smaller and dimmer: what the model thinks, not what it answers.
pub fn show_dim(ui: &mut Ui, blocks: &[Block], id: egui::Id) {
    render(ui, blocks, id, 12.0, DIM);
}

fn render(ui: &mut Ui, blocks: &[Block], id: egui::Id, size: f32, color: Color32) {
    ui.spacing_mut().item_spacing.y = 8.0;
    for (n, block) in blocks.iter().enumerate() {
        match block {
            Block::Paragraph(value) => text(ui, value, size, color, false),
            Block::Item(marker, value) => {
                ui.horizontal_top(|ui| {
                    ui.add_space(6.0);
                    ui.label(RichText::new(marker).color(SOFT));
                    ui.vertical(|ui| text(ui, value, size, color, false));
                });
            }
            Block::Heading(value) => {
                ui.add_space(6.0);
                text(ui, value, size + 1.5, color, true);
            }
            Block::Quote(value) => {
                let shown = ui.horizontal_top(|ui| {
                    ui.add_space(14.0);
                    ui.vertical(|ui| text(ui, value, size, if color == TEXT { SOFT } else { color }, false));
                });
                let r = shown.response.rect;
                ui.painter().vline(r.left() + 2.0, r.y_range(), egui::Stroke::new(2.0, LINE_STRONG));
            }
            Block::Code(language, code) => {
                frame(CODE_BG, LINE, 10, 0).show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    ui.spacing_mut().item_spacing.y = 0.0;
                    egui::Frame::new().fill(SURFACE).inner_margin(egui::Margin::symmetric(12, 3)).show(ui, |ui| {
                        ui.horizontal(|ui| {
                            let name = if language.is_empty() { "text" } else { language };
                            ui.label(RichText::new(name).monospace().size(11.0).color(DIM));
                            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                                if link(ui, "Copy").clicked() {
                                    ui.ctx().copy_text(code.clone());
                                }
                            });
                        });
                    });
                    scroll_text(ui, id.with(n), code, SOFT, 420.0, 12);
                });
            }
        }
    }
}

/// Monospace text that scrolls on its own past a height.
pub fn scroll_text(ui: &mut Ui, id: egui::Id, value: &str, color: Color32, height: f32, margin: i8) {
    egui::Frame::new().inner_margin(egui::Margin::same(margin)).show(ui, |ui| {
        egui::ScrollArea::vertical().id_salt(id).max_height(height).auto_shrink([false, true]).show(ui, |ui| {
            ui.add(egui::Label::new(RichText::new(value).monospace().color(color)).wrap());
        });
    });
}
