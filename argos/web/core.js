"use strict";
// The Argos core: a particle swarm that morphs between 3D shapes, never the same ones. Plain 2D canvas, no GPU shaders.
const Core = (() => {
  const TAU = Math.PI * 2;
  const COLORS = ["255,184,76", "255,92,138", "164,108,255", "72,214,255"];
  const cores = [];
  let mode = "full", energy = 0, target = 0, burst = 0, swell = 0, last = 0, clock = 0;
  // The voice: whose turn it is, how loud it sounds now, and how much of the swarm wears its colour
  const TURNS = { listening: 3, thinking: 2, speaking: 0, asking: 1 };
  let turn = "", loud = 0, sound = 0, tint = 0, hue = 3, react = 0.4;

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

  // Each shape is a family and where it falls between its limits, so that two of the same family are not alike.
  // It maps particle i of n to a place inside the unit ball and to where its surface faces
  const ball = (y, round) => { const r = Math.sqrt(Math.max(0, 1 - y * y)); return [r * Math.cos(round), y, r * Math.sin(round)]; };
  const around = (i) => (i * 2.399963) % TAU;
  // A thread with some body: the particles stand around the line
  function thread(i, x, y, z, wide) {
    const out = ball(((i * 0.618034) % 1) * 2 - 1, around(i));
    return [x + out[0] * wide, y + out[1] * wide, z + out[2] * wide, ...out];
  }
  const FAMILIES = [
    (a, b, c) => (i, n) => { // sphere, from smooth to a flower
      const round = around(i), out = ball(1 - (2 * (i + 0.5)) / n, round), high = a * 0.32, petals = 2 + Math.floor(b * 5);
      const size = (1 + high * Math.sin(petals * round + out[1] * c * 5) * (1 - out[1] ** 2)) / (1 + high);
      return [...out.map((v) => v * size), ...out];
    },
    (a, b) => (i, n) => { // knot that winds p times one way and q the other
      const [p, q] = [[2, 3], [3, 2], [2, 5], [3, 4], [3, 5]][Math.floor(a * 5)], t = (i / n) * TAU, r = (2 + Math.cos(q * t)) / 3.1;
      return thread(i, r * Math.cos(p * t), r * Math.sin(p * t), -Math.sin(q * t) / 2.6, 0.05 + b * 0.06);
    },
    (a, b, c) => (i, n) => { // spiral galaxy
      const arms = 2 + Math.floor(a * 4), r = Math.sqrt(i / n), side = Math.sin(i * 78.2);
      const angle = r * (4 + b * 5) + ((i % arms) * TAU) / arms + Math.sin(i * 12.9) * 0.28;
      return [r * Math.cos(angle), side * (0.08 + c * 0.12) * (1 - r), r * Math.sin(angle), 0, Math.sign(side), 0];
    },
    (a, b, c) => (i, n) => { // helix of two or three strands, wider or narrower in the middle
      const strands = 2 + Math.floor(a * 2), angle = (i / n) * TAU * (2 + b * 2.5) + ((i % strands) * TAU) / strands;
      const rung = strands === 2 && i % 9 === 0 ? (i % 27) / 13 - 1 : 1, y = (i / n) * 1.9 - 0.95;
      const r = 0.45 * rung * (1 + (c - 0.5) * Math.cos(y * 3.1) * 0.8);
      return thread(i, r * Math.cos(angle), y, r * Math.sin(angle), 0.03);
    },
    (a, b) => (i, n) => { // ring, smooth or with waves
      const u = (i / n) * TAU * 23, v = (i / n) * TAU, waves = Math.floor(b * 7);
      const tube = (0.16 + a * 0.16) * (waves > 1 ? 1 + 0.3 * Math.sin(waves * v) : 1), r = 0.68 + tube * Math.cos(u);
      return [r * Math.cos(v), tube * Math.sin(u), r * Math.sin(v), Math.cos(u) * Math.cos(v), Math.sin(u), Math.cos(u) * Math.sin(v)];
    },
    (a, b, c) => (i, n) => { // orbits around a heart
      const round = around(i);
      if (i % 4 === 0) {
        const out = ball(1 - (2 * (i + 0.5)) / n, round);
        return [...out.map((v) => v * 0.3), ...out];
      }
      const orbits = 3 + Math.floor(a * 3), k = Math.floor(i / 4) % orbits, lean = (k * Math.PI) / orbits + b, r = 0.95 - k * 0.1 * c;
      const x = r * Math.cos(round), deep = r * Math.sin(round), y = -deep * Math.sin(lean), z = deep * Math.cos(lean), way = k * 1.3;
      return thread(i, x * Math.cos(way) - z * Math.sin(way), y, x * Math.sin(way) + z * Math.cos(way), 0.022);
    },
    (a, b, c) => (i, n) => { // a ribbon that crosses itself
      const [p, q, r] = [[3, 2, 5], [2, 3, 4], [3, 4, 5], [1, 2, 3], [2, 3, 5]][Math.floor(a * 5)], t = (i / n) * TAU;
      return thread(i, Math.sin(p * t + c * 1.5) * 0.74, Math.sin(q * t + 0.6) * 0.74, Math.sin(r * t) * 0.74, 0.03 + b * 0.05);
    },
  ];
  // What suits each moment: round and calm to listen, busy to think
  const MOODS = { listening: [0, 4, 5], asking: [0, 4, 5], thinking: [1, 2, 3, 6] };
  // By chance, but never one of the last two families and often one that suits the moment
  function pick(before, now) {
    const mood = MOODS[now], any = (list) => list[Math.floor(Math.random() * list.length)];
    for (;;) {
      const kind = mood && Math.random() < 0.75 ? any(mood) : Math.floor(Math.random() * FAMILIES.length);
      if (!before.includes(kind)) return { kind, at: FAMILIES[kind](Math.random(), Math.random(), Math.random()) };
    }
  }
  const sphere = FAMILIES[0](0, 0, 0);

  class Swarm {
    constructor(canvas, count) {
      this.canvas = canvas;
      this.g = canvas.getContext("2d");
      this.count = count;
      this.before = [0, 0]; // the last two families
      this.form = sphere;
      this.stay = 6;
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
      this.goal = this.p.map((_, i) => this.form(i, this.count));
      this.from = this.goal;
    }

    // Morph from wherever the swarm is heading now, so a change never jumps
    next() {
      const now = this.p.map((_, i) => this.target(i));
      const { kind, at } = pick(this.before, energy > 0.4 ? "thinking" : turn);
      this.before = [this.before[1], kind];
      this.form = at;
      this.stay = 8 + Math.random() * 6;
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
      this.mix = Math.min(1, this.mix + dt / (6.5 - energy * 2));
      if (this.mix === 1 && this.since > this.stay - energy * 2.5) this.next();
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
        const wave = 1 + sound * 0.28 * Math.sin(Math.hypot(x, y) * 6 - clock * 8 + p.phase * 0.4);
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
    sound += (loud - sound) * (loud > sound ? 0.06 + 0.34 * react : 0.04 + 0.1 * react); // rises with the word, falls softly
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
    pick, sphere, MOODS,
    named(name) { // the one the model asked for
      const kind = ["sphere", "knot", "galaxy", "helix", "ring", "orbits", "ribbon"].indexOf(name);
      return kind < 0 ? null : { kind, at: FAMILIES[kind](Math.random(), Math.random(), Math.random()) };
    },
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
    voice(now, level, reactivity) {
      react = reactivity;
      if (now !== turn && now in TURNS) hue = TURNS[now];
      turn = now;
      loud = now in TURNS ? Math.min(level * react * 2, 1.3) : 0;
    },
    mode(value) {
      if (value === mode) return;
      mode = value;
      if (mode === "off") requestAnimationFrame(still);
    },
    still() { if (mode === "off") still(); },
  };
})();
