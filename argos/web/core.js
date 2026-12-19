"use strict";
// The Argos core: a particle swarm that morphs between 3D shapes. Plain 2D canvas, no GPU shaders.
const Core = (() => {
  const TAU = Math.PI * 2;
  const COLORS = ["255,184,76", "255,92,138", "164,108,255", "72,214,255"];
  const cores = [];
  let mode = "full", energy = 0, target = 0, burst = 0, swell = 0, last = 0, clock = 0;
  // The voice: whose turn it is, how loud it sounds now, and how much of the swarm wears its colour
  const TURNS = { listening: 3, thinking: 2, speaking: 0, asking: 1 };
  let turn = "", loud = 0, sound = 0, tint = 0, hue = 3;

  const sprites = COLORS.map((color) => {
    const c = document.createElement("canvas");
    c.width = c.height = 32;
    const g = c.getContext("2d");
    const fade = g.createRadialGradient(16, 16, 0, 16, 16, 16);
    fade.addColorStop(0, `rgba(255,255,255,0.95)`);
    fade.addColorStop(0.18, `rgba(${color},0.9)`);
    fade.addColorStop(0.45, `rgba(${color},0.22)`);
    fade.addColorStop(1, `rgba(${color},0)`);
    g.fillStyle = fade;
    g.fillRect(0, 0, 32, 32);
    return c;
  });

  // Every shape maps particle i of n to a point inside the unit ball
  const SHAPES = [
    (i, n) => { // sphere
      const y = 1 - (2 * (i + 0.5)) / n, r = Math.sqrt(1 - y * y), a = i * 2.39996;
      return [r * Math.cos(a), y, r * Math.sin(a)];
    },
    (i, n) => { // trefoil knot
      const t = (i / n) * TAU, a = i * 2.39996, w = 0.1;
      return [(Math.sin(t) + 2 * Math.sin(2 * t)) / 3.1 + w * Math.cos(a),
        (Math.cos(t) - 2 * Math.cos(2 * t)) / 3.1 + w * Math.sin(a), -Math.sin(3 * t) / 2.4 + w * Math.cos(a * 1.7)];
    },
    (i, n) => { // spiral galaxy
      const r = Math.sqrt(i / n), a = r * 7 + ((i % 3) * TAU) / 3 + Math.sin(i * 12.9) * 0.28;
      return [r * Math.cos(a), Math.sin(i * 78.2) * 0.12 * (1 - r), r * Math.sin(a)];
    },
    (i, n) => { // double helix
      const t = i / n, a = t * TAU * 3.2 + (i % 2) * Math.PI, rung = i % 9 === 0 ? (i % 27) / 13 - 1 : 1;
      return [0.45 * rung * Math.cos(a), t * 1.9 - 0.95, 0.45 * rung * Math.sin(a)];
    },
    (i, n) => { // torus
      const u = (i / n) * TAU * 23, v = (i / n) * TAU, r = 0.7 + 0.27 * Math.cos(u);
      return [r * Math.cos(v), 0.27 * Math.sin(u), r * Math.sin(v)];
    },
  ];

  class Swarm {
    constructor(canvas, count) {
      this.canvas = canvas;
      this.g = canvas.getContext("2d");
      this.count = count;
      this.shape = 0;
      this.since = 0;
      this.angle = 0;
      this.phase = 0;
      this.mix = 1;
      this.bolts = [];
      this.born = 0;
      this.pointer = null;
      this.p = Array.from({ length: count }, (_, i) => ({
        x: Math.random() * 0.3 - 0.15, y: Math.random() * 0.3 - 0.15, z: Math.random() * 0.3 - 0.15,
        vx: 0, vy: 0, vz: 0, color: Math.floor((i / count) * COLORS.length), phase: Math.random() * TAU,
      }));
      this.aim();
      canvas.addEventListener("pointermove", (e) => {
        const box = canvas.getBoundingClientRect();
        this.pointer = [(e.clientX - box.left) / box.width - 0.5, (e.clientY - box.top) / box.height - 0.5];
      });
      canvas.addEventListener("pointerleave", () => (this.pointer = null));
      canvas.addEventListener("click", () => { this.next(); swell = 1; });
    }

    aim() {
      this.goal = this.p.map((_, i) => SHAPES[this.shape](i, this.count));
      this.from = this.goal;
    }

    // Morph from wherever the swarm is heading now, so a change never jumps
    next() {
      const now = this.p.map((_, i) => this.target(i));
      this.shape = (this.shape + 1) % SHAPES.length;
      this.aim();
      this.from = now;
      this.mix = 0;
      this.since = 0;
    }

    // Particle i leaves a little later than the previous one and eases in and out
    target(i) {
      const delay = (i / this.count) * 0.35;
      const k = Math.min(1, Math.max(0, (this.mix - delay) / 0.65)), e = k * k * (3 - 2 * k);
      const a = this.from[i], b = this.goal[i];
      return [a[0] + (b[0] - a[0]) * e, a[1] + (b[1] - a[1]) * e, a[2] + (b[2] - a[2]) * e];
    }

    draw(dt) {
      const { canvas, g } = this;
      const width = canvas.clientWidth, height = canvas.clientHeight;
      if (!width || !height) return;
      const ratio = Math.min(devicePixelRatio || 1, 1.5);
      if (canvas.width !== Math.round(width * ratio)) {
        canvas.width = Math.round(width * ratio);
        canvas.height = Math.round(height * ratio);
      }
      g.setTransform(ratio, 0, 0, ratio, 0, 0);
      g.clearRect(0, 0, width, height);
      g.globalCompositeOperation = "lighter";

      this.since += dt;
      this.born = Math.min(1, this.born + dt / 1.8);
      this.mix = Math.min(1, this.mix + dt / (3.4 - energy * 1.4));
      if (this.mix === 1 && this.since > 6 - energy * 2.5) this.next();
      this.angle += dt * (0.3 + energy * 1.1);
      this.phase += dt * (1.6 + energy * 3.5); // accumulated, so a speed change does not skip
      const size = Math.min(width, height), radius = size * 0.3, cx = width / 2, cy = height / 2;
      const big = size > 100;
      const cos = Math.cos(this.angle), sin = Math.sin(this.angle);
      const tilt = 0.45 + Math.sin(clock * 0.4) * 0.35, ct = Math.cos(tilt), st = Math.sin(tilt);
      const beat = 1 + Math.sin(this.phase) * (0.02 + energy * 0.04) + burst * 0.16 + sound * 0.22;

      // glowing heart
      const heart = g.createRadialGradient(cx, cy, 0, cx, cy, radius * (0.75 + energy * 0.35 + sound * 0.5) * beat);
      heart.addColorStop(0, `rgba(${tint > 0.5 ? COLORS[hue] : "255,214,150"},${Math.min(0.34 + energy * 0.25 + sound * 0.4, 0.9)})`);
      heart.addColorStop(0.35, "rgba(255,92,138,0.10)");
      heart.addColorStop(1, "rgba(72,214,255,0)");
      g.fillStyle = heart;
      g.fillRect(0, 0, width, height);

      const dots = [];
      for (let i = 0; i < this.count; i++) {
        const p = this.p[i], t = this.target(i);
        // spring towards the shape, with turbulence while working
        p.vx += (t[0] - p.x) * 0.03; p.vy += (t[1] - p.y) * 0.03; p.vz += (t[2] - p.z) * 0.03;
        const shake = 0.0025 + energy * 0.012;
        p.vx += Math.sin(clock * 3 + p.phase) * shake;
        p.vy += Math.cos(clock * 2.3 + p.phase * 1.7) * shake;
        p.vx *= 0.84; p.vy *= 0.84; p.vz *= 0.84;
        p.x += p.vx; p.y += p.vy; p.z += p.vz;

        const x = p.x * cos - p.z * sin, z0 = p.x * sin + p.z * cos;
        const y = p.y * ct - z0 * st, z = p.y * st + z0 * ct;
        const depth = 2.6 / (2.6 + z);
        // Each word runs through the swarm as a wave, from the centre out
        const wave = 1 + sound * 0.4 * Math.sin(Math.hypot(x, y) * 7 - clock * 13 + p.phase * 0.4);
        let sx = cx + x * radius * depth * beat * wave, sy = cy + y * radius * depth * beat * wave;
        if (this.pointer && big) {
          const dx = sx - (cx + this.pointer[0] * width), dy = sy - (cy + this.pointer[1] * height);
          const d = Math.hypot(dx, dy) || 1, push = Math.max(0, 1 - d / (size * 0.22)) * size * 0.11;
          sx += (dx / d) * push; sy += (dy / d) * push;
        }
        dots.push([sx, sy, depth, p.phase / TAU < tint ? hue : p.color]);
      }

      for (const [x, y, depth, color] of dots) {
        const s = (big ? size * 0.028 : size * 0.13) * depth * depth * (1 + sound * 0.6);
        g.globalAlpha = Math.min(1, 0.25 + depth * depth * 0.55) * this.born;
        g.drawImage(sprites[color], x - s / 2, y - s / 2, s, s);
      }

      // lightning between particles, fading in and out
      g.globalAlpha = 1;
      if (big && Math.random() < dt * (0.5 + energy * 7)) {
        this.bolts.push({
          a: (Math.random() * this.count) | 0, z: (Math.random() * this.count) | 0, age: 0,
          color: COLORS[(Math.random() * 4) | 0],
          kinks: Array.from({ length: 6 }, () => [(Math.random() - 0.5) * 16, (Math.random() - 0.5) * 16]),
        });
      }
      this.bolts = this.bolts.filter((bolt) => (bolt.age += dt) < 0.8);
      for (const bolt of this.bolts) {
        const a = dots[bolt.a], z = dots[bolt.z];
        g.strokeStyle = `rgba(${bolt.color},${0.5 * Math.sin((Math.PI * bolt.age) / 0.8)})`;
        g.lineWidth = 0.8;
        g.beginPath();
        g.moveTo(a[0], a[1]);
        bolt.kinks.forEach(([dx, dy], s) => {
          const k = (s + 1) / 7;
          g.lineTo(a[0] + (z[0] - a[0]) * k + dx, a[1] + (z[1] - a[1]) * k + dy);
        });
        g.lineTo(z[0], z[1]);
        g.stroke();
      }

      // Sparks fly past the canvas: fade them out before they reach its edge, or the square shows
      g.globalCompositeOperation = "destination-in";
      const edge = g.createRadialGradient(cx, cy, size * 0.3, cx, cy, size * 0.5);
      edge.addColorStop(0, "#000");
      edge.addColorStop(1, "rgba(0,0,0,0)");
      g.fillStyle = edge;
      g.fillRect(0, 0, width, height);
    }
  }

  function frame(now) {
    requestAnimationFrame(frame);
    const step = mode === "calm" ? 66 : 25;
    if (document.hidden || now - last < step) return;
    const dt = Math.min((now - last) / 1000, 0.08) * (mode === "calm" ? 0.4 : 1);
    last = now;
    if (mode === "off") return;
    clock += dt;
    energy += (target - energy) * 0.025;
    sound += (loud - sound) * (loud > sound ? 0.5 : 0.16); // jumps with the word, falls softly
    tint += ((turn in TURNS ? 0.85 : 0) - tint) * 0.08;
    swell *= Math.exp(-dt * 3); // a pulse that swells and settles over about a second
    burst += (swell - burst) * 0.12;
    for (const core of cores) core.draw(dt);
  }
  requestAnimationFrame(frame);

  // A still picture when animations are off
  function still() {
    burst = swell = 0;
    for (const core of cores) core.born = 1;
    for (let i = 0; i < 90; i++) for (const core of cores) core.draw(0);
  }

  return {
    add(canvas, count) {
      const swarm = new Swarm(canvas, count);
      cores.push(swarm);
      return swarm;
    },
    remove(swarm) {
      const at = cores.indexOf(swarm);
      if (at >= 0) cores.splice(at, 1);
    },
    busy(value) { target = value ? 1 : 0; },
    burst() { swell = 1; },
    voice(now, level) {
      if (now !== turn && now in TURNS) hue = TURNS[now];
      turn = now;
      loud = now in TURNS ? level : 0;
    },
    mode(value) {
      if (value === mode) return;
      mode = value;
      if (mode === "off") requestAnimationFrame(still);
    },
    still() { if (mode === "off") still(); },
  };
})();
