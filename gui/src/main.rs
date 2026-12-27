// No console window behind the interface
#![windows_subsystem = "windows"]

mod api;
mod app;
mod center;
mod chat;
mod dialogs;
mod flow;
mod inbox;
mod map;
mod markdown;
mod panels;
mod side;
mod stage;
mod swarm;
mod system;
mod tasks;
mod theme;
mod voice;

use eframe::egui;

/// Where the server is: the address Argos passes when it opens the window, or its runtime file.
fn address() -> Option<(u16, String)> {
    if let Some(url) = std::env::args().nth(1) {
        let (address, token) = url.split_once("/#")?;
        return Some((address.rsplit(':').next()?.parse().ok()?, token.to_owned()));
    }
    let home = std::env::var("ARGOS_HOME")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|_| std::path::Path::new(&std::env::var("LOCALAPPDATA").unwrap_or_default()).join("argos"));
    let data: serde_json::Value = serde_json::from_slice(&std::fs::read(home.join("runtime.json")).ok()?).ok()?;
    Some((data["port"].as_u64()? as u16, data["token"].as_str()?.to_owned()))
}

fn icon() -> Option<egui::IconData> {
    let picture = image::load_from_memory(include_bytes!("../../argos/web/icon.ico")).ok()?.to_rgba8();
    let (width, height) = picture.dimensions();
    Some(egui::IconData { rgba: picture.into_raw(), width, height })
}

fn main() -> eframe::Result {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().is_some_and(|a| a == "map") {
        // The agent asks about the project: an answer on standard output and no window
        use std::io::Write;
        // This answer ends at once: the compiler goes on in another one
        let _ = ripplemap::check::LAUNCH.set(vec!["map".to_owned()]);
        match ripplemap::run(&args[1..]) {
            Ok(text) => _ = writeln!(std::io::stdout(), "{text}"),
            Err(error) => {
                _ = writeln!(std::io::stderr(), "{error}");
                std::process::exit(1);
            }
        }
        return Ok(());
    }
    let mut viewport = egui::ViewportBuilder::default()
        .with_title("Argos")
        .with_app_id("argos")
        .with_inner_size([1280.0, 800.0])
        .with_min_inner_size([760.0, 500.0]);
    if let Some(icon) = icon() {
        viewport = viewport.with_icon(icon);
    }
    let options = eframe::NativeOptions { viewport, ..Default::default() };
    eframe::run_native(
        "Argos",
        options,
        Box::new(|cc| {
            theme::install(&cc.egui_ctx);
            cc.egui_ctx.send_viewport_cmd(egui::ViewportCommand::SetTheme(egui::SystemTheme::Dark));
            let (jobs, inbox) = std::sync::mpsc::channel();
            let found = address();
            let (port, token) = found.clone().unwrap_or((0, String::new()));
            let api = api::Api::new(port, token, jobs, cc.egui_ctx.clone());
            let mut app = app::App::new(api, inbox, cc.egui_ctx.clone());
            if found.is_none() {
                app.server_gone();
            }
            Ok(Box::new(app))
        }),
    )
}
