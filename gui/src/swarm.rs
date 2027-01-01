//! The Argos core: a particle swarm that morphs between 3D shapes, never the same ones. The same motion as core.js.

use eframe::egui::epaint::{Mesh, Vertex};
use eframe::egui::{self, pos2, vec2, Color32, Pos2, Rect, Sense, Shape, Stroke, TextureHandle, Ui};

const TAU: f32 = std::f32::consts::TAU;
const COLORS: [[u8; 3]; 4] = [[255, 184, 76], [255, 92, 138], [164, 108, 255], [72, 214, 255]];
const KINDS: usize = 7;
const NAMES: [&str; KINDS] = ["sphere", "knot", "galaxy", "helix", "ring", "orbits", "ribbon"];
/// What suits each moment: round and calm to listen, busy to think.
pub const CALM: &[usize] = &[0, 4, 5];
pub const BUSY: &[usize] = &[1, 2, 3, 6];

/// One shape: a family and where it falls between its limits, so that two of the same family are not alike.
pub struct Form {
    pub kind: usize,
    a: f32,
    b: f32,
    c: f32,
}

impl Form {
    /// By chance, but never one of the last two families and often one that suits the moment.
    pub fn pick(random: &mut Random, before: [usize; 2], mood: &[usize]) -> Form {
        loop {
            let chance = random.next();
            let kind = if !mood.is_empty() && random.next() < 0.75 { mood[(chance * mood.len() as f32) as usize % mood.len()] }
                       else { (chance * KINDS as f32) as usize % KINDS };
            if !before.contains(&kind) {
                return Form { kind, a: random.next(), b: random.next(), c: random.next() };
            }
        }
    }

    /// The one with this name.
    pub fn named(name: &str, random: &mut Random) -> Option<Form> {
        let kind = NAMES.iter().position(|n| *n == name)?;
        Some(Form { kind, a: random.next(), b: random.next(), c: random.next() })
    }

    pub fn sphere() -> Form {
        Form { kind: 0, a: 0.0, b: 0.0, c: 0.0 }
    }

    /// Place of particle i of n, inside the unit ball, and where its surface faces.
    pub fn at(&self, i: usize, n: usize) -> [f32; 6] {
        let (a, b, c) = (self.a, self.b, self.c);
        let (fi, part) = (i as f32, i as f32 / n as f32);
        let round = (fi * 2.399_963) % TAU;
        let ball = |y: f32| {
            let r = (1.0 - y * y).max(0.0).sqrt();
            [r * round.cos(), y, r * round.sin()]
        };
        // A thread with some body: the particles stand around the line
        let thread = |x: f32, y: f32, z: f32, wide: f32| {
            let out = ball(((fi * 0.618_034).fract()) * 2.0 - 1.0);
            [x + out[0] * wide, y + out[1] * wide, z + out[2] * wide, out[0], out[1], out[2]]
        };
        match self.kind {
            0 => {
                // sphere, from smooth to a flower
                let out = ball(1.0 - 2.0 * (fi + 0.5) / n as f32);
                let (high, petals) = (a * 0.32, 2.0 + (b * 5.0).floor());
                let size = (1.0 + high * (petals * round + out[1] * c * 5.0).sin() * (1.0 - out[1] * out[1])) / (1.0 + high);
                [out[0] * size, out[1] * size, out[2] * size, out[0], out[1], out[2]]
            }
            1 => {
                // knot that winds p times one way and q the other
                let (p, q) = [(2.0, 3.0), (3.0, 2.0), (2.0, 5.0), (3.0, 4.0), (3.0, 5.0)][(a * 5.0) as usize % 5];
                let t = part * TAU;
                let r = (2.0 + (q * t).cos()) / 3.1;
                thread(r * (p * t).cos(), r * (p * t).sin(), -(q * t).sin() / 2.6, 0.05 + b * 0.06)
            }
            2 => {
                // spiral galaxy
                let arms = 2 + (a * 4.0) as usize % 4;
                let r = part.sqrt();
                let angle = r * (4.0 + b * 5.0) + (i % arms) as f32 * TAU / arms as f32 + (fi * 12.9).sin() * 0.28;
                let side = (fi * 78.2).sin();
                [r * angle.cos(), side * (0.08 + c * 0.12) * (1.0 - r), r * angle.sin(), 0.0, side.signum(), 0.0]
            }
            3 => {
                // helix of two or three strands, wider or narrower in the middle
                let strands = 2 + (a * 2.0) as usize % 2;
                let angle = part * TAU * (2.0 + b * 2.5) + (i % strands) as f32 * TAU / strands as f32;
                let rung = if strands == 2 && i % 9 == 0 { (i % 27) as f32 / 13.0 - 1.0 } else { 1.0 };
                let y = part * 1.9 - 0.95;
                let r = 0.45 * rung * (1.0 + (c - 0.5) * (y * 3.1).cos() * 0.8);
                thread(r * angle.cos(), y, r * angle.sin(), 0.03)
            }
            4 => {
                // ring, smooth or with waves
                let (u, v) = (part * TAU * 23.0, part * TAU);
                let waves = (b * 7.0).floor();
                let tube = (0.16 + a * 0.16) * if waves > 1.0 { 1.0 + 0.3 * (waves * v).sin() } else { 1.0 };
                let r = 0.68 + tube * u.cos();
                [r * v.cos(), tube * u.sin(), r * v.sin(), u.cos() * v.cos(), u.sin(), u.cos() * v.sin()]
            }
            5 => {
                // orbits around a heart
                if i % 4 == 0 {
                    let out = ball(1.0 - 2.0 * (fi + 0.5) / n as f32);
                    return [out[0] * 0.3, out[1] * 0.3, out[2] * 0.3, out[0], out[1], out[2]];
                }
                let orbits = 3 + (a * 3.0) as usize % 3;
                let k = (i / 4 % orbits) as f32;
                let (lean, r) = (k * std::f32::consts::PI / orbits as f32 + b, 0.95 - k * 0.10 * c);
                let (x, z) = (r * round.cos(), r * round.sin());
                let (y, z) = (-z * lean.sin(), z * lean.cos());
                let way = k * 1.3;
                thread(x * way.cos() - z * way.sin(), y, x * way.sin() + z * way.cos(), 0.022)
            }
            _ => {
                // a ribbon that crosses itself
                let (p, q, r) = [(3.0, 2.0, 5.0), (2.0, 3.0, 4.0), (3.0, 4.0, 5.0), (1.0, 2.0, 3.0), (2.0, 3.0, 5.0)][(a * 5.0) as usize % 5];
                let t = part * TAU;
                thread((p * t + c * 1.5).sin() * 0.74, (q * t + 0.6).sin() * 0.74, (r * t).sin() * 0.74, 0.03 + b * 0.05)
            }
        }
    }
}

pub struct Random(u64);

impl Random {
    /// Different every time Argos opens.
    pub fn new(salt: u64) -> Self {
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(1, |t| t.as_nanos() as u64);
        Random((now ^ 0x9e37_79b9_7f4a_7c15 ^ salt) | 1)
    }

    pub fn next(&mut self) -> f32 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        (self.0 % 100_000) as f32 / 100_000.0
    }
}

fn place(form: &Form, i: usize, n: usize) -> [f32; 3] {
    let [x, y, z, ..] = form.at(i, n);
    [x, y, z]
}

struct Particle {
    at: [f32; 3],
    speed: [f32; 3],
    color: usize,
    phase: f32,
}

struct Bolt {
    a: usize,
    z: usize,
    age: f32,
    color: usize,
    kinks: [(f32, f32); 6],
}

pub struct Swarm {
    particles: Vec<Particle>,
    goal: Vec<[f32; 3]>,
    from: Vec<[f32; 3]>,
    /// The last two families, and how long this one stays
    before: [usize; 2],
    stay: f32,
    since: f32,
    angle: f32,
    phase: f32,
    mix: f32,
    born: f32,
    clock: f32,
    energy: f32,
    swell: f32,
    burst: f32,
    /// The voice: how loud it is now, the same smoothed, how much of the swarm wears its colour, and which
    loud: f32,
    react: f32,
    sound: f32,
    talking: bool,
    tint: f32,
    hue: usize,
    bolts: Vec<Bolt>,
    random: Random,
    last: f64,
    settled: bool,
    sprites: Option<Vec<TextureHandle>>,
}

impl Swarm {
    pub fn new(count: usize) -> Self {
        let mut random = Random::new(count as u64);
        let particles = (0..count)
            .map(|i| Particle {
                at: [random.next() * 0.3 - 0.15, random.next() * 0.3 - 0.15, random.next() * 0.3 - 0.15],
                speed: [0.0; 3],
                color: i * COLORS.len() / count,
                phase: random.next() * TAU,
            })
            .collect();
        let goal: Vec<[f32; 3]> = (0..count).map(|i| place(&Form::sphere(), i, count)).collect();
        Swarm { particles, from: goal.clone(), goal, before: [0, 0], stay: 6.0, since: 0.0, angle: 0.0, phase: 0.0, mix: 1.0, born: 0.0,
                clock: 0.0, energy: 0.0, swell: 0.0, burst: 0.0,
                loud: 0.0, react: 0.4, sound: 0.0, talking: false, tint: 0.0, hue: 3, bolts: Vec::new(), random, last: 0.0,
                settled: false, sprites: None }
    }

    pub fn burst(&mut self) {
        self.swell = 1.0;
    }

    /// Whose turn it is to talk, how loud it sounds and how much it should be followed (0 to 1).
    pub fn voice(&mut self, turn: &str, level: f32, react: f32) {
        self.react = react;
        let hue = match turn {
            "listening" => Some(3),
            "thinking" => Some(2),
            "speaking" => Some(0),
            "asking" => Some(1),
            _ => None,
        };
        self.talking = hue.is_some();
        self.hue = hue.unwrap_or(self.hue);
        self.loud = if self.talking { (level * react * 2.0).min(1.3) } else { 0.0 };
    }

    fn target(&self, i: usize) -> [f32; 3] {
        let delay = i as f32 / self.particles.len() as f32 * 0.35;
        let k = ((self.mix - delay) / 0.65).clamp(0.0, 1.0);
        let e = k * k * (3.0 - 2.0 * k);
        let (a, b) = (self.from[i], self.goal[i]);
        [a[0] + (b[0] - a[0]) * e, a[1] + (b[1] - a[1]) * e, a[2] + (b[2] - a[2]) * e]
    }

    /// Morph from wherever the swarm is heading now, so a change never jumps.
    fn next(&mut self) {
        let now: Vec<[f32; 3]> = (0..self.particles.len()).map(|i| self.target(i)).collect();
        let mood = if self.energy > 0.4 || self.talking && self.hue == 2 { BUSY } else if self.talking && self.hue == 3 { CALM } else { &[] };
        let form = Form::pick(&mut self.random, self.before, mood);
        self.before = [self.before[1], form.kind];
        self.stay = 8.0 + self.random.next() * 6.0;
        let count = self.particles.len();
        self.goal = (0..count).map(|i| place(&form, i, count)).collect();
        self.from = now;
        self.mix = 0.0;
        self.since = 0.0;
    }

    fn step(&mut self, dt: f32, busy: bool) {
        self.clock += dt;
        self.energy += (if busy { 1.0 } else { 0.0 } - self.energy) * 0.025;
        self.sound += (self.loud - self.sound) * if self.loud > self.sound { 0.06 + 0.34 * self.react } else { 0.04 + 0.10 * self.react };
        self.tint += (if self.talking { 0.85 } else { 0.0 } - self.tint) * 0.08;
        self.swell *= (-dt * 3.0).exp();
        self.burst += (self.swell - self.burst) * 0.12;
        self.since += dt;
        self.born = (self.born + dt / 1.8).min(1.0);
        self.mix = (self.mix + dt / (6.5 - self.energy * 2.0)).min(1.0);
        if self.mix >= 1.0 && self.since > self.stay - self.energy * 2.5 {
            self.next();
        }
        self.angle += dt * (0.3 + self.energy * 1.1);
        self.phase += dt * (1.6 + self.energy * 3.5);
        let shake = 0.0025 + self.energy * 0.012;
        for i in 0..self.particles.len() {
            let t = self.target(i);
            let clock = self.clock;
            let p = &mut self.particles[i];
            for axis in 0..3 {
                p.speed[axis] += (t[axis] - p.at[axis]) * 0.03;
            }
            p.speed[0] += (clock * 3.0 + p.phase).sin() * shake;
            p.speed[1] += (clock * 2.3 + p.phase * 1.7).cos() * shake;
            for axis in 0..3 {
                p.speed[axis] *= 0.84;
                p.at[axis] += p.speed[axis];
            }
        }
    }

    fn sprites(&mut self, ctx: &egui::Context) -> &[TextureHandle] {
        self.sprites.get_or_insert_with(|| {
            COLORS
                .iter()
                .map(|color| {
                    let stops = [(0.0, [255.0, 255.0, 255.0], 0.95),
                                 (0.18, color.map(f32::from), 0.9),
                                 (0.45, color.map(f32::from), 0.22),
                                 (1.0, color.map(f32::from), 0.0)];
                    let pixels = (0..32 * 32)
                        .map(|n| {
                            let (x, y) = ((n % 32) as f32 - 15.5, (n / 32) as f32 - 15.5);
                            let d = ((x * x + y * y).sqrt() / 16.0).min(1.0);
                            let k = stops.windows(2).find(|w| d <= w[1].0).unwrap_or(&stops[2..]);
                            let f = (d - k[0].0) / (k[1].0 - k[0].0);
                            let alpha = k[0].2 + (k[1].2 - k[0].2) * f;
                            let part = |c: usize| ((k[0].1[c] + (k[1].1[c] - k[0].1[c]) * f) * alpha) as u8;
                            Color32::from_rgba_premultiplied(part(0), part(1), part(2), (alpha * 255.0) as u8)
                        })
                        .collect();
                    let image = egui::ColorImage { size: [32, 32], source_size: vec2(32.0, 32.0), pixels };
                    ctx.load_texture("spark", image, egui::TextureOptions::LINEAR)
                })
                .collect()
        })
    }

    /// Draws into `size` and animates according to the Animations setting.
    pub fn show(&mut self, ui: &mut Ui, size: egui::Vec2, busy: bool, mode: &str) -> egui::Response {
        let (rect, response) = ui.allocate_exact_size(size, Sense::click());
        if response.clicked() {
            self.next();
            self.swell = 1.0;
        }
        if !ui.is_rect_visible(rect) {
            return response;
        }
        let now = ui.input(|i| i.time);
        if mode == "off" {
            if !self.settled {
                for _ in 0..90 {
                    self.step(0.0, false);
                }
                self.born = 1.0;
                self.settled = true;
            }
        } else {
            let calm = mode == "calm";
            // Every frame of a swarm draws the whole window again: smooth only while it is looked at
            let watched = ui.input(|i| i.focused) && (self.talking || rect.width().min(rect.height()) > 100.0);
            let step = if calm || !watched { 0.066 } else { 0.025 };
            if now - self.last >= step - 0.004 {
                let dt = ((now - self.last) as f32).min(0.08) * if calm { 0.4 } else { 1.0 };
                self.last = now;
                self.step(dt, busy);
                let chance = dt * (0.5 + self.energy * 7.0);
                if rect.width().min(rect.height()) > 100.0 && self.random.next() < chance {
                    let count = self.particles.len() as f32;
                    let mut kinks = [(0.0, 0.0); 6];
                    for kink in &mut kinks {
                        *kink = ((self.random.next() - 0.5) * 16.0, (self.random.next() - 0.5) * 16.0);
                    }
                    let bolt = Bolt { a: (self.random.next() * count) as usize, z: (self.random.next() * count) as usize,
                                      age: 0.0, color: (self.random.next() * 4.0) as usize % 4, kinks };
                    self.bolts.push(bolt);
                }
                for bolt in &mut self.bolts {
                    bolt.age += dt;
                }
                self.bolts.retain(|b| b.age < 0.8);
            }
            ui.ctx().request_repaint_after(std::time::Duration::from_secs_f64(step));
        }
        let pointer = response.hover_pos();
        self.paint(ui, rect, pointer);
        response
    }

    fn paint(&mut self, ui: &mut Ui, rect: Rect, pointer: Option<Pos2>) {
        let ctx = ui.ctx().clone();
        let sprites: Vec<egui::TextureId> = self.sprites(&ctx).iter().map(|t| t.id()).collect();
        let painter = ui.painter_at(rect);
        let size = rect.width().min(rect.height());
        let radius = size * 0.3;
        let center = rect.center();
        let big = size > 100.0;
        let (cos, sin) = (self.angle.cos(), self.angle.sin());
        let tilt = 0.45 + (self.clock * 0.4).sin() * 0.35;
        let (ct, st) = (tilt.cos(), tilt.sin());
        let beat = 1.0 + self.phase.sin() * (0.02 + self.energy * 0.04) + self.burst * 0.16 + self.sound * 0.22;

        // glowing heart: additive (alpha 0 in premultiplied colours)
        let reach = radius * (0.75 + self.energy * 0.35 + self.sound * 0.5) * beat;
        let core = if self.tint > 0.5 { COLORS[self.hue].map(f32::from) } else { [255.0, 214.0, 150.0] };
        let rings = [(0.0, core, (0.34 + self.energy * 0.25 + self.sound * 0.4).min(0.9)),
                     (0.35, [255.0, 92.0, 138.0], 0.10),
                     (1.0, [72.0, 214.0, 255.0], 0.0)];
        let mut mesh = Mesh::default();
        const SIDES: u32 = 36;
        for (at, color, alpha) in rings {
            let tint = Color32::from_rgba_premultiplied((color[0] * alpha) as u8, (color[1] * alpha) as u8,
                                                        (color[2] * alpha) as u8, 0);
            for n in 0..SIDES {
                let a = n as f32 / SIDES as f32 * TAU;
                mesh.vertices.push(Vertex { pos: center + vec2(a.cos(), a.sin()) * (reach * at),
                                            uv: egui::epaint::WHITE_UV, color: tint });
            }
        }
        for ring in 0..2u32 {
            for n in 0..SIDES {
                let (a, b) = (ring * SIDES + n, ring * SIDES + (n + 1) % SIDES);
                mesh.add_triangle(a, b, a + SIDES);
                mesh.add_triangle(b, b + SIDES, a + SIDES);
            }
        }
        painter.add(Shape::mesh(mesh));

        // Sparks fly far: fade them out before the edge, or the square shows
        let fade = |p: Pos2| (1.0 - (p.distance(center) - size * 0.3) / (size * 0.2)).clamp(0.0, 1.0);
        let mut meshes: Vec<Mesh> = sprites.iter().map(|t| Mesh::with_texture(*t)).collect();
        let mut dots = Vec::with_capacity(self.particles.len());
        for p in &self.particles {
            let x = p.at[0] * cos - p.at[2] * sin;
            let z0 = p.at[0] * sin + p.at[2] * cos;
            let y = p.at[1] * ct - z0 * st;
            let z = p.at[1] * st + z0 * ct;
            let depth = 2.6 / (2.6 + z);
            // Each word runs through the swarm as a wave, from the centre out
            let wave = 1.0 + self.sound * 0.28 * (x.hypot(y) * 6.0 - self.clock * 8.0 + p.phase * 0.4).sin();
            let mut at = center + vec2(x, y) * (radius * depth * beat * wave);
            if let (Some(pointer), true) = (pointer, big) {
                let away = at - pointer;
                let d = away.length().max(1.0);
                let push = (1.0 - d / (size * 0.22)).max(0.0) * size * 0.11;
                at += away / d * push;
            }
            dots.push(at);
            let s = (if big { size * 0.028 } else { size * 0.13 }) * depth * depth * (1.0 + self.sound * 0.6);
            let alpha = (0.25 + depth * depth * 0.55).min(1.0) * self.born * fade(at);
            let v = (alpha * 255.0) as u8;
            let tint = Color32::from_rgba_premultiplied(v, v, v, 0);
            let color = if p.phase / TAU < self.tint { self.hue } else { p.color };
            meshes[color].add_rect_with_uv(Rect::from_center_size(at, vec2(s, s)),
                                             Rect::from_min_max(pos2(0.0, 0.0), pos2(1.0, 1.0)), tint);
        }
        for mesh in meshes {
            painter.add(Shape::mesh(mesh));
        }

        // lightning between particles, fading in and out
        for bolt in &self.bolts {
            let (Some(&a), Some(&z)) = (dots.get(bolt.a), dots.get(bolt.z)) else { continue };
            let [r, g, b] = COLORS[bolt.color];
            let alpha = 0.5 * (std::f32::consts::PI * bolt.age / 0.8).sin() * fade(a).min(fade(z));
            let color = Color32::from_rgba_unmultiplied(r, g, b, (alpha * 255.0) as u8);
            let mut points = vec![a];
            for (s, (dx, dy)) in bolt.kinks.iter().enumerate() {
                let k = (s + 1) as f32 / 7.0;
                points.push(a + (z - a) * k + vec2(*dx, *dy));
            }
            points.push(z);
            painter.add(Shape::line(points, Stroke::new(0.8, color)));
        }
    }
}
