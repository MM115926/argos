"use strict";
// The Panoptes core: a particle swarm that morphs between 3D shapes. Plain 2D canvas, no GPU shaders.
const Core = (() => {
  const TAU = Math.PI * 2;
  const COLORS = ["255,184,76", "255,92,138", "164,108,255", "72,214,255"];
  const cores = [];
  let mode = "full", energy = 0, target = 0, burst = 0, last = 0, clock = 0;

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
      this.pointer = null;
      this.p = Array.from({ length: count }, (_, i) => ({
        x: Math.random() * 4 - 2, y: Math.random() * 4 - 2, z: Math.random() * 4 - 2,
        vx: 0, vy: 0, vz: 0, color: Math.floor((i / count) * COLORS.length), phase: Math.random() * TAU,
      }));
      this.aim();
      canvas.addEventListener("pointermove", (e) => {
        const box = canvas.getBoundingClientRect();
        this.pointer = [(e.clientX - box.left) / box.width - 0.5, (e.clientY - box.top) / box.height - 0.5];
      });
      canvas.addEventListener("pointerleave", () => (this.pointer = null));
      canvas.addEventListener("click", () => { this.next(); burst = 1; });
    }

    aim() {
      this.goal = this.p.map((_, i) => SHAPES[this.shape](i, this.count));
      this.since = 0;
    }

    next() {
      this.shape = (this.shape + 1) % SHAPES.length;
      this.aim();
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
      if (this.since > (energy > 0.5 ? 1.6 : 4.5)) this.next();
      this.angle += dt * (0.35 + energy * 1.8);
      const size = Math.min(width, height), radius = size * 0.34, cx = width / 2, cy = height / 2;
      const big = size > 100;
      const cos = Math.cos(this.angle), sin = Math.sin(this.angle);
      const tilt = 0.45 + Math.sin(clock * 0.4) * 0.35, ct = Math.cos(tilt), st = Math.sin(tilt);
      const beat = 1 + Math.sin(clock * (2 + energy * 7)) * (0.025 + energy * 0.06);

      // glowing heart
      const heart = g.createRadialGradient(cx, cy, 0, cx, cy, radius * (0.75 + energy * 0.35) * beat);
      heart.addColorStop(0, `rgba(255,214,150,${0.34 + energy * 0.25})`);
      heart.addColorStop(0.35, "rgba(255,92,138,0.10)");
      heart.addColorStop(1, "rgba(72,214,255,0)");
      g.fillStyle = heart;
      g.fillRect(0, 0, width, height);

      const dots = [];
      for (let i = 0; i < this.count; i++) {
        const p = this.p[i], t = this.goal[i];
        // spring towards the shape, with turbulence while working
        p.vx += (t[0] - p.x) * 0.055; p.vy += (t[1] - p.y) * 0.055; p.vz += (t[2] - p.z) * 0.055;
        const shake = 0.0025 + energy * 0.012;
        p.vx += Math.sin(clock * 3 + p.phase) * shake;
        p.vy += Math.cos(clock * 2.3 + p.phase * 1.7) * shake;
        if (burst > 0.98) {
          const k = 0.12 + Math.random() * 0.14;
          p.vx += p.x * k; p.vy += p.y * k; p.vz += p.z * k;
        }
        p.vx *= 0.84; p.vy *= 0.84; p.vz *= 0.84;
        p.x += p.vx; p.y += p.vy; p.z += p.vz;

        const x = p.x * cos - p.z * sin, z0 = p.x * sin + p.z * cos;
        const y = p.y * ct - z0 * st, z = p.y * st + z0 * ct;
        const depth = 2.6 / (2.6 + z);
        let sx = cx + x * radius * depth * beat, sy = cy + y * radius * depth * beat;
        if (this.pointer && big) {
          const dx = sx - (cx + this.pointer[0] * width), dy = sy - (cy + this.pointer[1] * height);
          const d = Math.hypot(dx, dy) || 1, push = Math.max(0, 1 - d / (size * 0.22)) * size * 0.11;
          sx += (dx / d) * push; sy += (dy / d) * push;
        }
        dots.push([sx, sy, depth, p.color]);
      }

      for (const [x, y, depth, color] of dots) {
        const s = (big ? size * 0.028 : size * 0.13) * depth * depth;
        g.globalAlpha = Math.min(1, 0.25 + depth * depth * 0.55);
        g.drawImage(sprites[color], x - s / 2, y - s / 2, s, s);
      }

      // orbit rings with comets
      g.globalAlpha = 1;
      for (let ring = 0; ring < 3; ring++) {
        const r = radius * (1.18 + ring * 0.13), squash = 0.22 + ring * 0.14;
        const turn = ring * 2.1 + clock * (ring % 2 ? -0.22 : 0.17);
        g.strokeStyle = `rgba(${COLORS[(ring + 1) % 4]},0.13)`;
        g.lineWidth = 1;
        g.beginPath();
        g.ellipse(cx, cy, r, r * squash, turn, 0, TAU);
        g.stroke();
        const head = clock * (0.9 + ring * 0.35) * (1 + energy * 2.5) * (ring % 2 ? -1 : 1);
        for (let tail = 0; tail < (big ? 14 : 5); tail++) {
          const a = head - tail * 0.045 * (ring % 2 ? -1 : 1);
          const ex = Math.cos(a) * r, ey = Math.sin(a) * r * squash;
          const s = (big ? size * 0.05 : size * 0.17) * (1 - tail / 16);
          g.globalAlpha = 1 - tail / (big ? 14 : 5);
          g.drawImage(sprites[(ring + 1) % 4], cx + ex * Math.cos(turn) - ey * Math.sin(turn) - s / 2,
            cy + ex * Math.sin(turn) + ey * Math.cos(turn) - s / 2, s, s);
        }
      }

      // lightning between particles
      g.globalAlpha = 1;
      const bolts = big ? (energy > 0.5 ? 7 : Math.random() < 0.06 ? 1 : 0) : 0;
      for (let b = 0; b < bolts; b++) {
        const a = dots[(Math.random() * this.count) | 0], z = dots[(Math.random() * this.count) | 0];
        g.strokeStyle = `rgba(${COLORS[(Math.random() * 4) | 0]},0.55)`;
        g.lineWidth = 0.8;
        g.beginPath();
        g.moveTo(a[0], a[1]);
        for (let s = 1; s < 7; s++) {
          const k = s / 7;
          g.lineTo(a[0] + (z[0] - a[0]) * k + (Math.random() - 0.5) * 16, a[1] + (z[1] - a[1]) * k + (Math.random() - 0.5) * 16);
        }
        g.lineTo(z[0], z[1]);
        g.stroke();
      }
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
    energy += (target - energy) * 0.08;
    for (const core of cores) core.draw(dt);
    burst = Math.max(0, burst - 0.5);
  }
  requestAnimationFrame(frame);

  // A still picture when animations are off
  function still() {
    burst = 0;
    for (let i = 0; i < 40; i++) for (const core of cores) core.draw(0);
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
    burst() { burst = 1; },
    mode(value) {
      if (value === mode) return;
      mode = value;
      if (mode === "off") requestAnimationFrame(still);
    },
    still() { if (mode === "off") still(); },
  };
})();
