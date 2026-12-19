//! The Argos core: a particle swarm that morphs between 3D shapes. The same motion as core.js.

use eframe::egui::epaint::{Mesh, Vertex};
use eframe::egui::{self, pos2, vec2, Color32, Pos2, Rect, Sense, Shape, Stroke, TextureHandle, Ui};

const TAU: f32 = std::f32::consts::TAU;
const COLORS: [[u8; 3]; 4] = [[255, 184, 76], [255, 92, 138], [164, 108, 255], [72, 214, 255]];
const SHAPES: usize = 5;

fn shape(kind: usize, i: usize, n: usize) -> [f32; 3] {
    let (fi, fnn) = (i as f32, n as f32);
    let a = fi * 2.39996;
    match kind {
        0 => {
            // sphere
            let y = 1.0 - (2.0 * (fi + 0.5)) / fnn;
            let r = (1.0 - y * y).max(0.0).sqrt();
            [r * a.cos(), y, r * a.sin()]
        }
        1 => {
            // trefoil knot
            let t = (fi / fnn) * TAU;
            let w = 0.1;
            [(t.sin() + 2.0 * (2.0 * t).sin()) / 3.1 + w * a.cos(),
             (t.cos() - 2.0 * (2.0 * t).cos()) / 3.1 + w * a.sin(),
             -(3.0 * t).sin() / 2.4 + w * (a * 1.7).cos()]
        }
        2 => {
            // spiral galaxy
            let r = (fi / fnn).sqrt();
            let angle = r * 7.0 + ((i % 3) as f32 * TAU) / 3.0 + (fi * 12.9).sin() * 0.28;
            [r * angle.cos(), (fi * 78.2).sin() * 0.12 * (1.0 - r), r * angle.sin()]
        }
        3 => {
            // double helix
            let t = fi / fnn;
            let angle = t * TAU * 3.2 + (i % 2) as f32 * std::f32::consts::PI;
            let rung = if i % 9 == 0 { (i % 27) as f32 / 13.0 - 1.0 } else { 1.0 };
            [0.45 * rung * angle.cos(), t * 1.9 - 0.95, 0.45 * rung * angle.sin()]
        }
        _ => {
            // torus
            let u = (fi / fnn) * TAU * 23.0;
            let v = (fi / fnn) * TAU;
            let r = 0.7 + 0.27 * u.cos();
            [r * v.cos(), 0.27 * u.sin(), r * v.sin()]
        }
    }
}

struct Random(u64);

impl Random {
    fn next(&mut self) -> f32 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        (self.0 % 100_000) as f32 / 100_000.0
    }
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
    shape: usize,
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
        let mut random = Random(0x9e3779b97f4a7c15 ^ count as u64);
        let particles = (0..count)
            .map(|i| Particle {
                at: [random.next() * 0.3 - 0.15, random.next() * 0.3 - 0.15, random.next() * 0.3 - 0.15],
                speed: [0.0; 3],
                color: i * COLORS.len() / count,
                phase: random.next() * TAU,
            })
            .collect();
        let goal: Vec<[f32; 3]> = (0..count).map(|i| shape(0, i, count)).collect();
        Swarm { particles, from: goal.clone(), goal, shape: 0, since: 0.0, angle: 0.0, phase: 0.0, mix: 1.0, born: 0.0,
                clock: 0.0, energy: 0.0, swell: 0.0, burst: 0.0,
                loud: 0.0, sound: 0.0, talking: false, tint: 0.0, hue: 3, bolts: Vec::new(), random, last: 0.0,
                settled: false, sprites: None }
    }

    pub fn burst(&mut self) {
        self.swell = 1.0;
    }

    /// Whose turn it is to talk and how loud it sounds (0 to 1).
    pub fn voice(&mut self, turn: &str, level: f32) {
        let hue = match turn {
            "listening" => Some(3),
            "thinking" => Some(2),
            "speaking" => Some(0),
            "asking" => Some(1),
            _ => None,
        };
        self.talking = hue.is_some();
        self.hue = hue.unwrap_or(self.hue);
        self.loud = if self.talking { level } else { 0.0 };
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
        self.shape = (self.shape + 1) % SHAPES;
        let count = self.particles.len();
        self.goal = (0..count).map(|i| shape(self.shape, i, count)).collect();
        self.from = now;
        self.mix = 0.0;
        self.since = 0.0;
    }

    fn step(&mut self, dt: f32, busy: bool) {
        self.clock += dt;
        self.energy += (if busy { 1.0 } else { 0.0 } - self.energy) * 0.025;
        self.sound += (self.loud - self.sound) * if self.loud > self.sound { 0.5 } else { 0.16 };
        self.tint += (if self.talking { 0.85 } else { 0.0 } - self.tint) * 0.08;
        self.swell *= (-dt * 3.0).exp();
        self.burst += (self.swell - self.burst) * 0.12;
        self.since += dt;
        self.born = (self.born + dt / 1.8).min(1.0);
        self.mix = (self.mix + dt / (3.4 - self.energy * 1.4)).min(1.0);
        if self.mix >= 1.0 && self.since > 6.0 - self.energy * 2.5 {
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
            let step = if calm { 0.066 } else { 0.025 };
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
            let wave = 1.0 + self.sound * 0.4 * (x.hypot(y) * 7.0 - self.clock * 13.0 + p.phase * 0.4).sin();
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
