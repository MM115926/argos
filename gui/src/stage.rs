//! The stage of voice mode: the core of Argos over its own landscape. It moves with the voice and turns into what is said.
//! The same scene as stage.js.

use std::collections::HashMap;

use eframe::egui::epaint::{Mesh, Vertex};
use eframe::egui::{self, pos2, vec2, Color32, Pos2, Rect, Shape, TextureHandle, Ui};

use crate::swarm::{Form, Random, BUSY, CALM};

const TAU: f32 = std::f32::consts::TAU;
const COLORS: [[f32; 3]; 4] = [[255.0, 184.0, 76.0], [255.0, 92.0, 138.0], [164.0, 108.0, 255.0], [72.0, 214.0, 255.0]];
const POINTS: usize = 6000;
const HOLD: f32 = 1.6; // seconds a form stays at least
const IDLE: [f32; 3] = [70.0, 130.0, 230.0];

fn noise(n: f32) -> f32 {
    ((n * 12.9898).sin() * 43758.547).rem_euclid(1.0)
}

/// A skeleton whose bones swing, with the particles fixed to them. The shape comes from the server.
struct Figure {
    name: String,
    /// The bone of each point
    owner: Vec<usize>,
    /// The bone it hangs from, where, axis, rest, swing, phase and rate
    bones: Vec<[f32; 9]>,
    speed: f32,
    bob: f32,
    hop: f32,
    float: f32,
    tip: f32,
    /// How each bone is turned now
    turned: Vec<[[f32; 4]; 3]>,
    up: f32,
}

impl Figure {
    fn pose(&mut self, beat: f32) {
        self.turned.clear();
        for &[parent, px, py, pz, axis, rest, swing, phase, rate] in &self.bones {
            let (s, c) = (rest + swing * ((beat * rate + phase) * TAU).sin()).sin_cos();
            let r = match axis as i32 {
                0 => [[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]],
                1 => [[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]],
                _ => [[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]],
            };
            let own = [0, 1, 2].map(|i| [r[i][0], r[i][1], r[i][2], [px, py, pz][i] - r[i][0] * px - r[i][1] * py - r[i][2] * pz]);
            let whole = match self.turned.get(parent.max(0.0) as usize) {
                Some(up) if parent >= 0.0 => [0, 1, 2].map(|i| [0, 1, 2, 3].map(|j| {
                    up[i][0] * own[0][j] + up[i][1] * own[1][j] + up[i][2] * own[2][j] + if j == 3 { up[i][3] } else { 0.0 }
                })),
                _ => own,
            };
            self.turned.push(whole);
        }
        self.up = -self.bob * (beat * 2.0 * TAU).sin() - self.hop * (beat * TAU).sin().abs() - self.float * (beat * 0.35 * TAU).sin();
    }

    fn place(&self, i: usize, at: &Spot) -> Spot {
        let Some(m) = self.owner.get(i).and_then(|bone| self.turned.get(*bone)) else { return *at };
        let turn = |v: &[f32], w: f32| [0, 1, 2].map(|n| m[n][0] * v[0] + m[n][1] * v[1] + m[n][2] * v[2] + m[n][3] * w);
        let (sin, cos) = self.tip.sin_cos();
        let lean = |[x, y, z]: [f32; 3]| [x, y * cos - z * sin, y * sin + z * cos];
        let ([x, y, z], [nx, ny, nz]) = (lean(turn(&at[..3], 1.0)), lean(turn(&at[3..], 0.0)));
        [x, y + self.up, z, nx, ny, nz]
    }
}

/// A place and where its surface faces.
type Spot = [f32; 6];

pub struct Stage {
    places: Vec<Spot>,
    /// What tells each particle from the others: two numbers by chance, its pull, its share of colour and its size
    traits: Vec<[f32; 5]>,
    /// The shape of the core now, the families of the last two and the seconds it has left
    core: Vec<Spot>,
    next: Vec<Spot>,
    mix: f32,
    react: f32,
    before: [usize; 2],
    left: f32,
    /// The shape the model asked for
    asked: String,
    mood: &'static [usize],
    random: Random,
    angle: f32,
    /// How many particles wear the colour of the voice
    tinted: f32,
    /// Clouds of points by the emoji or the letters they draw; None while they are on their way
    forms: HashMap<String, Option<Vec<Spot>>>,
    said: String,
    act: Vec<(&'static str, f32)>,
    now: String,
    figure: Option<Figure>,
    /// The moment of its cycle, and how settled the particles are in it
    beat: f32,
    steady: f32,
    held: f32,
    /// 0 for the orb, 1 for a form
    flat: f32,
    color: [f32; 3],
    wanted: [f32; 3],
    loud: f32,
    sound: f32,
    energy: f32,
    clock: f32,
    last: f64,
    glow: Option<TextureHandle>,
}

impl Stage {
    pub fn new() -> Self {
        let sphere: Vec<Spot> = (0..POINTS).map(|i| Form::sphere().at(i, POINTS)).collect();
        let traits = (0..POINTS).map(|i| i as f32).map(|n| {
            let (seed, other) = (noise(n), noise(n + 0.37));
            [seed, other, 0.05 + noise(n + 0.9) * 0.12, noise(n + 0.5), 0.75 + seed * 0.4 + other.powi(12) * 1.3]
        }).collect();
        Stage { places: vec![[0.0; 6]; POINTS], traits, core: sphere.clone(), next: sphere, mix: 1.0, react: 0.4, before: [0, 0],
                left: 5.0, asked: String::new(), mood: &[], random: Random::new(7), angle: 0.0, tinted: 0.0, forms: HashMap::new(),
            said: String::new(), act: vec![], now: String::new(), figure: None, beat: 0.0, steady: 0.0,
                held: 0.0, flat: 0.0, color: IDLE, wanted: IDLE, loud: 0.0, sound: 0.0, energy: 0.0, clock: 0.0,
                last: 0.0, glow: None }
    }

    pub fn voice(&mut self, turn: &str, level: f32, form: &str, react: f32) {
        self.react = react;
        self.said = form.to_owned();
        self.wanted = match turn {
            "listening" => [64.0, 196.0, 255.0],
            "thinking" => [150.0, 100.0, 255.0],
            "speaking" => [255.0, 172.0, 70.0],
            "asking" => [255.0, 92.0, 138.0],
            _ => IDLE,
        };
        let mood = match turn {
            "listening" | "asking" => CALM,
            "thinking" => BUSY,
            _ => &[],
        };
        if mood != self.mood {
            self.mood = mood;
            if !mood.is_empty() && !mood.contains(&self.before[1]) {
                self.left = self.left.min(0.6);
            }
        }
        self.loud = if self.wanted == IDLE { 0.0 } else { (level * react * 2.0).min(1.3) };
    }

    /// What the model chose: a shape and a colour, or nothing.
    pub fn look(&mut self, shape: &str, tint: &str) {
        let part = |n: usize| tint.get(n..n + 2).and_then(|hex| u8::from_str_radix(hex, 16).ok()).map(f32::from);
        if let (Some(red), Some(green), Some(blue)) = (part(1), part(3), part(5)) {
            self.wanted = [red, green, blue];
        }
        if shape != self.asked {
            self.asked = shape.to_owned();
            if let Some(form) = Form::named(shape, &mut self.random) {
                self.turn_into(form);
            }
        }
    }

    fn turn_into(&mut self, form: Form) {
        self.core = (0..POINTS).map(|i| self.between(i)).collect();
        self.next = (0..POINTS).map(|i| form.at(i, POINTS)).collect();
        self.before = [self.before[1], form.kind];
        self.left = 8.0 + self.random.next() * 6.0;
        self.mix = 0.0;
    }

    /// It changes little by little: each particle leaves a moment after the one before.
    fn between(&self, i: usize) -> Spot {
        let gone = ((self.mix - i as f32 / POINTS as f32 * 0.45) / 0.55).clamp(0.0, 1.0);
        let k = gone * gone * (3.0 - 2.0 * gone);
        let (from, to) = (self.core[i], self.next[i]);
        [0, 1, 2, 3, 4, 5].map(|c| from[c] + (to[c] - from[c]) * k)
    }

    /// A face that winks.
    pub fn greet(&mut self) {
        self.act = vec![("\u{1F642}", 1.1), ("\u{1F609}", 0.9), ("\u{1F642}", 0.6)];
    }

    /// A form that has to be asked for, once.
    pub fn missing(&mut self) -> Option<String> {
        let wanted = self.act.iter().map(|a| a.0).chain([self.said.as_str()]).find(|f| !f.is_empty() && !self.forms.contains_key(*f))?.to_owned();
        self.forms.insert(wanted.clone(), None);
        Some(wanted)
    }

    pub fn learn(&mut self, form: String, points: Vec<Spot>) {
        self.forms.insert(form, Some(points));
    }

    /// A figure that moves; the one before is forgotten.
    pub fn learn_figure(&mut self, name: String, data: &serde_json::Value) {
        let numbers = |value: &serde_json::Value| -> Vec<f32> {
            value.as_array().map(|list| list.iter().map(|v| v.as_f64().unwrap_or(0.0) as f32).collect()).unwrap_or_default()
        };
        let points = numbers(&data["points"]);
        let number = |key: &str| data[key].as_f64().unwrap_or(0.0) as f32;
        if let Some(old) = &self.figure {
            self.forms.remove(&old.name);
        }
        self.figure = Some(Figure {
            owner: points.chunks_exact(7).map(|p| p[0] as usize).collect(),
            bones: data["bones"].as_array().into_iter().flatten().filter_map(|bone| numbers(bone).try_into().ok()).collect(),
            speed: number("speed"), bob: number("bob"), hop: number("hop"), float: number("float"), tip: number("tip"),
            turned: vec![], up: 0.0, name: name.clone(),
        });
        self.learn(name, points.chunks_exact(7).map(|p| [1, 2, 3, 4, 5, 6].map(|n| p[n])).collect());
    }

    /// It did not arrive: to be asked for again when it is needed.
    pub fn forget(&mut self, form: &str) {
        self.forms.remove(form);
    }

    fn change_form(&mut self, dt: f32) {
        let known = |form: &str| self.forms.get(form).and_then(|f| f.as_ref()).map(|points| !points.is_empty());
        if let Some(first) = self.act.first_mut() {
            match known(first.0) {
                Some(true) => first.1 -= dt,
                Some(false) => first.1 = 0.0,
                None => {}
            }
            if first.1 <= 0.0 {
                self.act.remove(0);
            }
        }
        let wanted = self.act.first().map_or(self.said.as_str(), |a| a.0);
        self.held += dt;
        let ready = if wanted.is_empty() { self.held > HOLD } else { known(wanted) == Some(true) };
        if wanted != self.now && ready {
            (self.now, self.held) = (wanted.to_owned(), 0.0);
        }
    }

    /// Where the particle belongs: on its way around the orb, or in its place of the form.
    fn home(&self, i: usize) -> Spot {
        let n = i as f32;
        let [seed, other, ..] = self.traits[i];
        let t = self.clock;
        if let Some(Some(points)) = self.forms.get(&self.now).filter(|_| !self.now.is_empty()) {
            let k = i * points.len() / POINTS;
            let at = points[k];
            if let Some(figure) = self.figure.as_ref().filter(|f| f.name == self.now) {
                let [x, y, z, nx, ny, nz] = figure.place(k, &at);
                let shake = |k: f32| (t * (0.8 + seed) + n * k).sin() * 0.004;
                return [x * 0.78 + shake(1.0), y * 0.78 + shake(1.7), z * 0.78, nx, ny, nz];
            }
            let wave = (at[0] * 6.0 - t * 5.0).sin() * self.sound * 0.02;
            let shake = |k: f32| (t * (0.8 + seed) + n * k).sin() * 0.006;
            return [at[0] * 0.74 + shake(1.0), at[1] * 0.74 + wave + shake(1.7), at[2] * 0.95 + shake(2.3), at[3], at[4], at[5]];
        }
        let [x, y, z, nx, ny, nz] = self.between(i);
        let (sin, cos) = self.angle.sin_cos();
        let (dip, level) = (0.58 + (t * 0.4).sin() * 0.24).sin_cos();
        let turn = |x: f32, y: f32, z: f32| {
            let (x, z) = (x * cos - z * sin, x * sin + z * cos);
            [x, y * level - z * dip, y * dip + z * level]
        };
        let (at, out) = (turn(x, y, z), turn(nx, ny, nz));
        // Each word runs through it as a wave, from the centre out
        let wave = 1.0 + self.sound * 0.14 * (at[0].hypot(at[1]) * 6.0 - t * 6.0 + seed * 2.0).sin();
        let size = 0.64 * wave * (1.0 + (t * 1.6).sin() * 0.02 + self.sound * 0.10);
        let shake = |k: f32| (t * (1.0 + other) + n * k).sin() * (0.008 + self.energy * 0.02);
        [at[0] * size + shake(1.0), at[1] * size + shake(1.7), at[2] * size, out[0], out[1], out[2]]
    }

    fn step(&mut self, dt: f32, busy: bool) {
        self.clock += dt;
        let frames = dt / 0.025;
        let follow = |speed: f32| 1.0 - (1.0 - speed).powf(frames);
        self.sound += (self.loud - self.sound) * follow(if self.loud > self.sound { 0.06 + 0.34 * self.react } else { 0.04 + 0.10 * self.react });
        self.angle += dt * (0.3 + self.energy * 0.6 + self.sound * 0.5);
        self.tinted += (if self.wanted == IDLE { 0.0 } else { 0.8 } - self.tinted) * follow(0.08);
        self.left -= dt * (1.0 + self.energy * 0.6);
        self.mix = (self.mix + dt / if self.asked.is_empty() { 6.5 } else { 3.5 }).min(1.0);
        if self.left <= 0.0 && self.mix >= 1.0 && self.asked.is_empty() {
            let form = Form::pick(&mut self.random, self.before, self.mood);
            self.turn_into(form);
        }
        self.energy += (if busy { 1.0 } else { 0.0 } - self.energy) * follow(0.04);
        for (now, to) in self.color.iter_mut().zip(self.wanted) {
            *now += (to - *now) * follow(0.07);
        }
        match self.figure.as_mut().filter(|f| f.name == self.now) {
            Some(figure) => {
                self.beat += dt * figure.speed;
                self.steady = (self.steady + dt / 1.5).min(1.0);
                figure.pose(self.beat);
            }
            None => (self.beat, self.steady) = (0.0, 0.0),
        }
        self.flat += (if self.now.is_empty() { 0.0 } else { 1.0 } - self.flat) * follow(0.10);
        for i in 0..POINTS {
            let home = self.home(i);
            let at = &mut self.places[i];
            let way = [0, 1, 2, 3, 4, 5].map(|c| home[c] - at[c]);
            let pull = follow(self.traits[i][2] + (0.55 - self.traits[i][2]) * self.steady);
            // They arrive in a curve, not in a straight line
            let swirl = pull * 0.5 * (1.0 - self.steady);
            *at = [at[0] + way[0] * pull - way[1] * swirl, at[1] + way[1] * pull + way[0] * swirl, at[2] + way[2] * pull,
                   at[3] + way[3] * pull, at[4] + way[4] * pull, at[5] + way[5] * pull];
        }
    }

    fn texture(&mut self, ctx: &egui::Context) -> egui::TextureId {
        self.glow.get_or_insert_with(|| {
            let pixels = (0..64 * 64).map(|n| {
                let d = (((n % 64) as f32 - 31.5).hypot((n / 64) as f32 - 31.5) / 32.0).min(1.0);
                // A small solid centre and a wide soft halo
                let light = (1.0 - d / 0.2).clamp(0.0, 1.0).powf(0.7) * 0.75 + (1.0 - d).powi(3) * 0.35;
                let v = (light.min(1.0) * 255.0) as u8;
                Color32::from_rgba_premultiplied(v, v, v, v)
            }).collect();
            let image = egui::ColorImage { size: [64, 64], source_size: vec2(64.0, 64.0), pixels };
            ctx.load_texture("glow", image, egui::TextureOptions::LINEAR)
        }).id()
    }

    /// Fills the rectangle and moves according to the Animations setting.
    pub fn show(&mut self, ui: &mut Ui, rect: Rect, busy: bool, mode: &str) {
        let now = ui.input(|i| i.time);
        if mode == "off" {
            self.color = self.wanted;
            (self.clock, self.now) = (4.0, String::new());
            self.places = (0..POINTS).map(|i| self.home(i)).collect();
        } else {
            let (step, pace) = if mode == "calm" { (0.066, 0.4) } else { (0.025, 1.0) };
            if now - self.last >= step - 0.004 {
                // However slowly it is drawn, a form lasts what it should
                self.change_form(((now - self.last) as f32).min(1.0));
                let dt = ((now - self.last) as f32).min(0.08) * pace;
                self.last = now;
                self.step(dt, busy);
            }
            ui.ctx().request_repaint_after(std::time::Duration::from_secs_f64(step));
        }
        let texture = self.texture(ui.ctx());
        self.paint(&ui.painter_at(rect), rect, texture);
    }

    fn light(&self, strength: f32) -> Color32 {
        tint(self.color, strength)
    }

    fn paint(&self, painter: &egui::Painter, rect: Rect, texture: egui::TextureId) {
        let (w, h, t) = (rect.width(), rect.height(), self.clock);
        let unit = (h * 0.40).min(w * 0.56);
        let center = pos2(rect.center().x, rect.top() + h * 0.44);

        // The sky: darker above, a breath of colour over the horizon
        let horizon = rect.top() + h * 0.69;
        let mut sky = Mesh::default();
        let part = |base: [f32; 3], k: f32| Color32::from_rgb((base[0] + self.color[0] * k) as u8, (base[1] + self.color[1] * k) as u8,
                                                               (base[2] + self.color[2] * k) as u8);
        let rows = [(rect.top(), part([4.0, 5.0, 10.0], 0.0)), (rect.top() + h * 0.38, part([6.0, 8.0, 18.0], 0.02)),
                    (horizon, part([8.0, 10.0, 22.0], 0.10 + self.sound * 0.05)), (horizon + h * 0.10, part([6.0, 7.0, 15.0], 0.03)),
                    (rect.bottom(), part([3.0, 4.0, 8.0], 0.0))];
        for (n, (y, color)) in rows.iter().enumerate() {
            for x in [rect.left(), rect.right()] {
                sky.vertices.push(Vertex { pos: pos2(x, *y), uv: egui::epaint::WHITE_UV, color: *color });
            }
            if n > 0 {
                let a = n as u32 * 2;
                sky.add_triangle(a - 2, a - 1, a);
                sky.add_triangle(a - 1, a + 1, a);
            }
        }
        painter.add(Shape::mesh(sky));

        // Nebulae that drift, and the light behind the figure
        let cloud = |at: Pos2, wide: f32, tall: f32, color: [f32; 3], strength: f32| blob(painter, at, vec2(wide, tall), tint(color, strength));
        cloud(center + vec2(-w * 0.30 + (t * 0.07).sin() * 40.0, -h * 0.10), w * 0.42, h * 0.42, [92.0, 60.0, 220.0], 0.11);
        cloud(center + vec2(w * 0.31 + (t * 0.05).cos() * 40.0, h * 0.04), w * 0.40, h * 0.40, [20.0, 120.0, 190.0], 0.10);
        cloud(center + vec2(0.0, unit * 0.02), unit * 1.25, unit * 1.15, self.color, 0.13 + self.sound * 0.10 + self.energy * 0.04);
        cloud(pos2(center.x, horizon), w * 0.60, h * 0.045, self.color, 0.15 + self.sound * 0.10);

        let mut dots = Mesh::with_texture(texture);
        let mut dot = |at: Pos2, size: f32, color: Color32| {
            dots.add_rect_with_uv(Rect::from_center_size(at, vec2(size, size)), Rect::from_min_max(pos2(0.0, 0.0), pos2(1.0, 1.0)), color);
        };

        for n in 0..120 {
            let n = n as f32;
            let far = noise(n + 0.7);
            let x = rect.left() + (noise(n) + t * 0.0016 * (0.3 + far)).fract() * w;
            let y = rect.top() + noise(n + 300.5).powf(1.2) * h * 0.68;
            let spark = 0.55 + 0.45 * (t * (0.4 + far * 1.3) + n).sin();
            dot(pos2(x, y), 3.0 + far * far * 7.0, tint([190.0, 210.0, 255.0], (0.14 + far * far * 0.5) * spark));
        }

        // A sea of points that the voice raises
        const ROWS: usize = 30;
        let columns = ((w / 15.0) as usize).clamp(50, 120);
        for row in 0..ROWS {
            let near = ((row as f32 + (t * 0.55).fract()) / ROWS as f32).powf(2.1);
            let v = (row as f32 - (t * 0.55).floor()) * 0.42;
            let dim = (near * 9.0).min(1.0) * (1.0 - near * 0.7) * 0.40;
            for column in 0..=columns {
                let u = column as f32 / columns as f32 * 2.0 - 1.0;
                let wave = (u * 7.0 + t * 0.7 + v * 0.35).sin() + (u * 3.1 - t * 0.5 + v).sin() * 1.3
                    + (u * u * 26.0 - t * 5.0 - v).sin() * self.sound * 3.0;
                let rise = wave * (0.004 + 0.030 * near) * h * (0.75 + self.sound * 0.9);
                let at = pos2(center.x + u * w * (0.52 + near * 0.85), horizon + near * h * 0.36 - rise);
                if rect.x_range().contains(at.x) {
                    let crest = 0.55 + 0.45 * (wave / 2.3).clamp(-1.0, 1.0);
                    dot(at, 3.0 + near * 9.0, self.light(dim * crest * (1.0 - u.abs() * 0.45)));
                }
            }
        }

        // A form turns from side to side to show its volume, always readable
        let (sin, cos) = ((t * 0.8).sin() * 0.50 * self.flat).sin_cos();
        let (dip, level) = ((t * 0.55).sin() * 0.16 * self.flat).sin_cos();
        let turn = |x: f32, y: f32, z: f32| {
            let (x, z) = (x * cos - z * sin, x * sin + z * cos);
            (x, y * level + z * dip, z * level - y * dip)
        };
        for (i, own) in self.places.iter().enumerate() {
            let n = i as f32;
            let [seed, other, _, share, big] = self.traits[i];
            let (mut x, mut y, z) = turn(own[0], own[1], own[2]);
            let (nx, ny, nz) = turn(own[3], own[4], own[5]);
            // Some come off and rise like sparks
            let life = if other > 0.94 { (seed * 9.0 + t * (0.12 + seed * 0.1)).fract() } else { 0.0 };
            x *= 1.0 + life * 0.45;
            y = y * (1.0 + life * 0.45) - life * life * 0.2;
            let facing = (-nz).clamp(-1.0, 1.0);

            // A lamp above on the left gives it volume, the outline shines and the back is almost dark
            let lamp = (-0.52 * nx - 0.60 * ny - 0.61 * nz).max(0.0);
            let front = (facing * 4.0 + 0.5).clamp(0.0, 1.0);
            let edge = (1.0 - facing.abs()).powi(2) * (1.0 - 0.45 * self.flat);
            let lit = 0.05 + front * (0.12 + 0.10 * self.flat + lamp * lamp * 0.85) + edge * (0.30 + lamp * 0.45);
            let spark = 0.8 + 0.2 * (t * (1.0 + seed * 2.0) + n).sin();
            let fades = if life > 0.0 { (life * 8.0).min(1.0) * (1.0 - life) } else { 1.0 };
            let strength = (lit * (1.0 + 0.40 * self.flat) + self.sound * 0.16) * spark * fades;
            let depth = 2.0 / (2.0 + z);
            let at = center + vec2(x, y) * (unit * depth);
            let size = unit * (0.027 + edge * 0.008) * depth * depth * big;
            let color = if share < self.tinted.max(self.flat * 0.8) { self.color } else { COLORS[i * COLORS.len() / POINTS] };
            dot(at, size, tint(color, strength * 1.3));
            dot(at, size * 0.38, tint([255.0; 3], strength));
        }

        painter.add(Shape::mesh(dots));
    }
}

/// A colour that adds its light to what is behind.
fn tint(color: [f32; 3], strength: f32) -> Color32 {
    let k = strength.clamp(0.0, 1.0);
    Color32::from_rgba_premultiplied((color[0] * k) as u8, (color[1] * k) as u8, (color[2] * k) as u8, 0)
}

/// A soft stain of light, with no visible edge.
fn blob(painter: &egui::Painter, center: Pos2, reach: egui::Vec2, color: Color32) {
    const SIDES: u32 = 48;
    const RINGS: u32 = 8;
    let mut mesh = Mesh::default();
    mesh.vertices.push(Vertex { pos: center, uv: egui::epaint::WHITE_UV, color });
    for ring in 1..=RINGS {
        let k = ring as f32 / RINGS as f32;
        let fade = (1.0 - k * k).powi(2);
        for n in 0..SIDES {
            let a = n as f32 / SIDES as f32 * TAU;
            mesh.vertices.push(Vertex { pos: center + vec2(a.cos() * reach.x, a.sin() * reach.y) * k, uv: egui::epaint::WHITE_UV,
                                        color: color.gamma_multiply(fade) });
            let (here, next) = (1 + (ring - 1) * SIDES + n, 1 + (ring - 1) * SIDES + (n + 1) % SIDES);
            if ring == 1 {
                mesh.add_triangle(0, here, next);
            } else {
                mesh.add_triangle(here - SIDES, here, next);
                mesh.add_triangle(here - SIDES, next, next - SIDES);
            }
        }
    }
    painter.add(Shape::mesh(mesh));
}
