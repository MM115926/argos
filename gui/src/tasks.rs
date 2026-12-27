//! Scheduled tasks: their list in the left bar and the window where one is written.

use chrono::TimeZone;
use eframe::egui::{self, RichText, Ui};
use serde_json::{json, Value};

use crate::app::{list, text, App};
use crate::dialogs::{buttons_row, field, head, modal, Confirm};
use crate::theme::*;

const DAYS: [&str; 7] = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const KINDS: [&str; 3] = ["On some days", "Only once", "Every so often"];

pub struct TaskForm {
    id: String,
    what: String,
    name: String,
    /// One of KINDS
    kind: usize,
    at: String,
    date: String,
    minutes: String,
    days: [bool; 7],
    goal: bool,
    error: String,
}

impl TaskForm {
    fn new(task: Option<&Value>) -> Self {
        let t = task.cloned().unwrap_or(Value::Null);
        let or = |value: &Value, other: &str| if text(value).is_empty() { other.to_owned() } else { text(value).to_owned() };
        TaskForm {
            id: text(&t["id"]).into(),
            what: text(&t["text"]).into(),
            name: text(&t["name"]).into(),
            kind: if t["minutes"].is_u64() { 2 } else if t["date"].is_string() { 1 } else { 0 },
            at: or(&t["at"], "08:00"),
            date: or(&t["date"], &chrono::Local::now().format("%Y-%m-%d").to_string()),
            minutes: t["minutes"].as_u64().unwrap_or(60).to_string(),
            days: std::array::from_fn(|i| !t["days"].is_array() || list(&t["days"]).iter().any(|d| d.as_u64() == Some(i as u64))),
            goal: t["goal"] == true,
            error: String::new(),
        }
    }

    fn value(&self) -> Value {
        let mut task = json!({"id": self.id, "text": self.what, "name": self.name, "goal": self.goal});
        match self.kind {
            2 => task["minutes"] = json!(self.minutes.trim()),
            1 => (task["at"], task["date"]) = (json!(self.at), json!(self.date)),
            _ => {
                let days: Vec<usize> = (0..7).filter(|i| self.days[*i]).collect();
                (task["at"], task["days"]) = (json!(self.at), json!(days));
            }
        }
        task
    }
}

fn moment(seconds: &Value) -> String {
    chrono::Local.timestamp_opt(seconds.as_f64().unwrap_or(0.0) as i64, 0).single()
        .map(|t| t.format("%-d %b %H:%M").to_string()).unwrap_or_default()
}

impl App {
    pub fn draw_tasks(&mut self, ui: &mut Ui) {
        let width = ui.available_width();
        if ui.add_sized([width, 30.0], egui::Button::new("New task")).clicked() {
            self.task = Some(TaskForm::new(None));
        }
        let tasks = list(&self.state["schedule"]).to_vec();
        egui::ScrollArea::vertical().id_salt("tasks").auto_shrink([false, false]).show(ui, |ui| {
            for task in &tasks {
                self.draw_task(ui, task);
            }
            let mut hint = String::new();
            if tasks.is_empty() {
                hint += "What Argos does by itself, at its hour. You can also ask for it in the chat. ";
            }
            if self.option("keep_running") != true {
                hint += "They only run while Argos is open: turn on “Keep running when closed” in Settings.";
            }
            ui.add(egui::Label::new(dim(hint)).wrap());
        });
    }

    fn draw_task(&mut self, ui: &mut Ui, task: &Value) {
        let (id, name) = (text(&task["id"]).to_owned(), text(&task["name"]).to_owned());
        let last = &task["last"];
        let mut detail = text(&task["when"]).to_owned();
        if last.is_object() {
            detail += &format!(" · {} {}", text(&last["state"]), moment(&last["time"]));
        }
        ui.push_id(id.clone(), |ui| {
            let mut on = task["on"] == true;
            let shown = ui.scope(|ui| toggle(ui, &mut on, &name, &detail, ACCENT, false));
            let next = if task["next"].is_number() { format!("\nNext: {}", moment(&task["next"])) } else { String::new() };
            shown.response.on_hover_text(format!("{}\n\n{}{next}", text(&task["text"]), text(&task["folder"])));
            if shown.inner {
                self.task_change("switch", json!({"id": id, "on": on}));
            }
            ui.horizontal(|ui| {
                if link(ui, "Run now").clicked() {
                    self.task_change("run", json!({"id": id}));
                }
                let chat = text(&last["chat"]).to_owned();
                if !chat.is_empty() && link(ui, "Last result").clicked() {
                    self.open_chat(chat);
                }
                if link(ui, "Edit").clicked() {
                    self.task = Some(TaskForm::new(Some(task)));
                }
                if link(ui, "Delete").clicked() {
                    self.confirm = Some(Confirm::new("Delete task", format!("“{name}” will not run again."), "Delete",
                        move |app| app.task_change("remove", json!({"id": id}))));
                }
            });
            ui.separator();
        });
    }

    fn task_change(&mut self, what: &str, body: Value) {
        self.api.call(&format!("/api/schedule/{what}"), Some(body), |app, result| {
            if let Err(error) = result {
                app.say(error, true);
            }
            app.refresh();
        });
    }

    pub fn draw_task_form(&mut self, ctx: &egui::Context) {
        let Some(mut form) = self.task.take() else { return };
        let (mut close, mut save) = (false, false);
        close |= modal(ctx, "task", 516.0, |ui| {
            close |= head(ui, "Task");
            ui.label(RichText::new("What to do").size(12.0).color(SOFT));
            egui::ScrollArea::vertical().id_salt("task-text").max_height(220.0).show(ui, |ui| {
                ui.add(egui::TextEdit::multiline(&mut form.what).margin(FIELD).desired_rows(5).desired_width(f32::INFINITY)
                    .char_limit(8000).hint_text("Run the tests. If one fails, find out why and tell me"));
            });
            ui.columns(2, |half| {
                field(&mut half[0], "Name", &mut form.name, "Optional", false);
                half[1].label(RichText::new("When").size(12.0).color(SOFT));
                let width = half[1].available_width();
                egui::ComboBox::from_id_salt("when").width(width).selected_text(KINDS[form.kind]).show_ui(&mut half[1], |ui| {
                    for (i, label) in KINDS.iter().enumerate() {
                        ui.selectable_value(&mut form.kind, i, *label);
                    }
                });
            });
            if form.kind == 0 {
                ui.horizontal(|ui| {
                    ui.spacing_mut().item_spacing.x = 6.0;
                    let width = (ui.available_width() - 36.0) / 7.0;
                    for (day, on) in DAYS.iter().zip(&mut form.days) {
                        let button = egui::Button::new(RichText::new(*day).size(12.0).color(if *on { ACCENT } else { DIM }))
                            .stroke(egui::Stroke::new(1.0, if *on { ACCENT } else { LINE }));
                        if ui.add_sized([width, 28.0], button).clicked() {
                            *on = !*on;
                        }
                    }
                });
            }
            ui.columns(2, |half| {
                if form.kind == 2 {
                    field(&mut half[0], "Minutes between two runs", &mut form.minutes, "60", false);
                    return;
                }
                field(&mut half[0], "Time", &mut form.at, "08:00", false);
                if form.kind == 1 {
                    field(&mut half[1], "Day", &mut form.date, "2027-01-31", false);
                }
            });
            toggle(ui, &mut form.goal, "Goal", "Work until it is reached, with no step limit. The spending limits still apply", ACCENT, false);
            if !form.error.is_empty() {
                ui.add(egui::Label::new(RichText::new(&form.error).size(12.0).color(BAD)).wrap());
            }
            ui.add_space(8.0);
            buttons_row(ui, |ui| save = primary(ui, "Save").clicked());
        });
        if close {
            return;
        }
        if save && form.kind == 0 && !form.days.contains(&true) {
            form.error = "Choose at least one day".into();
        } else if save {
            self.api.call("/api/schedule/save", Some(json!({"task": form.value()})), |app, result| match result {
                Ok(_) => {
                    app.task = None;
                    app.refresh();
                }
                Err(error) => {
                    if let Some(form) = &mut app.task {
                        form.error = error;
                    }
                }
            });
        }
        self.task = Some(form);
    }
}
