//! Talking to the Argos server. Every request runs in its own thread and comes back to the
//! window as a closure, so the interface never waits.

use std::io::{BufRead, BufReader, Read};
use std::net::ToSocketAddrs;
use std::sync::mpsc::Sender;
use std::time::Duration;

use serde_json::Value;

use crate::app::App;

pub type Job = Box<dyn FnOnce(&mut App) + Send>;

#[derive(Clone)]
pub struct Api {
    base: String,
    token: String,
    agent: ureq::Agent,
    jobs: Sender<Job>,
    ctx: eframe::egui::Context,
}

fn failure(error: ureq::Error) -> String {
    match error {
        ureq::Error::Status(code, response) => response
            .into_string()
            .ok()
            .and_then(|text| serde_json::from_str::<Value>(&text).ok())
            .and_then(|data| data["error"].as_str().map(str::to_owned))
            .unwrap_or_else(|| format!("HTTP {code}")),
        other => other.to_string(),
    }
}

impl Api {
    pub fn new(port: u16, token: String, jobs: Sender<Job>, ctx: eframe::egui::Context) -> Self {
        let agent = ureq::AgentBuilder::new()
            .timeout_connect(Duration::from_secs(5))
            // IPv4 only: trying IPv6 first costs seconds per request on Windows
            .resolver(|netloc: &str| netloc.to_socket_addrs().map(|found| found.filter(|a| a.is_ipv4()).collect()))
            .build();
        Api { base: format!("http://localhost:{port}"), token, agent, jobs, ctx }
    }

    /// Run something on the window's thread.
    pub fn post(&self, job: impl FnOnce(&mut App) + Send + 'static) {
        if self.jobs.send(Box::new(job)).is_ok() {
            self.ctx.request_repaint();
        }
    }

    fn open(&self, path: &str, body: Option<&Value>) -> Result<ureq::Response, String> {
        let url = format!("{}{path}", self.base);
        let request = self
            .agent
            .request(if body.is_some() { "POST" } else { "GET" }, &url)
            .set("X-Argos-Token", &self.token);
        match body {
            Some(body) => request.send_string(&body.to_string()),
            None => request.call(),
        }
        .map_err(failure)
    }

    fn json(&self, path: &str, body: Option<&Value>) -> Result<Value, String> {
        let text = self.open(path, body)?.into_string().map_err(|e| e.to_string())?;
        serde_json::from_str(&text).map_err(|e| e.to_string())
    }

    pub fn call(&self, path: impl Into<String>, body: Option<Value>,
                then: impl FnOnce(&mut App, Result<Value, String>) + Send + 'static) {
        let (api, path) = (self.clone(), path.into());
        std::thread::spawn(move || {
            let result = api.json(&path, body.as_ref());
            api.post(move |app| then(app, result));
        });
    }

    pub fn bytes(&self, path: &str, then: impl FnOnce(&mut App, Option<Vec<u8>>) + Send + 'static) {
        let (api, path) = (self.clone(), path.to_owned());
        std::thread::spawn(move || {
            let data = api.open(&path, None).ok().and_then(|response| {
                let mut data = Vec::new();
                response.into_reader().take(64 << 20).read_to_end(&mut data).ok()?;
                Some(data)
            });
            api.post(move |app| then(app, data));
        });
    }

    /// A reply arrives as one JSON event per line until the run ends.
    pub fn stream(&self, path: &str, body: Option<Value>) {
        let (api, path) = (self.clone(), path.to_owned());
        std::thread::spawn(move || {
            let outcome = api.open(&path, body.as_ref()).and_then(|response| {
                for line in BufReader::new(response.into_reader()).lines() {
                    let line = line.map_err(|e| e.to_string())?;
                    if let Ok(event) = serde_json::from_str::<Value>(&line) {
                        api.post(move |app| app.event(event));
                    }
                }
                Ok(())
            });
            api.post(move |app| app.stream_ended(outcome.err()));
        });
    }

    /// What the voice hears and says, as it happens; it starts again when the server cuts it.
    pub fn follow_voice(&self) {
        let api = self.clone();
        std::thread::spawn(move || loop {
            match api.open("/api/voice/watch", None) {
                Ok(response) => {
                    for line in BufReader::new(response.into_reader()).lines() {
                        let Ok(line) = line else { break };
                        if let Ok(now) = serde_json::from_str::<Value>(&line) {
                            api.post(move |app| app.voice_live(now));
                        }
                    }
                }
                Err(error) if error == "Forbidden" => return,
                Err(_) => {}
            }
            std::thread::sleep(Duration::from_millis(1500));
        });
    }

    /// Tells the server a window is open; it closes itself when the last one goes away.
    pub fn presence(&self) {
        let api = self.clone();
        std::thread::spawn(move || {
            let mut failures = 0;
            while failures < 5 {
                match api.open("/api/presence", None) {
                    Ok(response) => {
                        let mut reader = response.into_reader();
                        let mut byte = [0u8; 16];
                        while matches!(reader.read(&mut byte), Ok(n) if n > 0) {
                            failures = 0;
                        }
                    }
                    Err(error) if error == "Forbidden" => break,
                    Err(_) => {}
                }
                failures += 1;
                std::thread::sleep(Duration::from_secs(1));
            }
            api.post(|app| app.server_gone());
        });
    }
}
