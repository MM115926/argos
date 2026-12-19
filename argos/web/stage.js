"use strict";
// The stage of voice mode: the core of Argos over its own landscape. It moves with the voice and turns into what is said.
// The same scene as stage.rs.
const Stage = (() => {
  const TAU = Math.PI * 2, POINTS = 4600, HOLD = 1.6, IDLE = [70, 130, 230];
  const COLORS = [[255, 184, 76], [255, 92, 138], [164, 108, 255], [72, 214, 255]];
  const TURNS = { listening: [64, 196, 255], thinking: [150, 100, 255], speaking: [255, 172, 70], asking: [255, 92, 138] };
  const noise = (n) => { const v = Math.sin(n * 12.9898) * 43758.547; return v - Math.floor(v); };
  const rgba = (c, a) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${Math.min(1, Math.max(0, a))})`;

  const spots = Array.from({ length: POINTS }, (_, i) => ({
    seed: noise(i), other: noise(i + 0.37), pull: 0.05 + noise(i + 0.9) * 0.12, share: noise(i + 0.5),
    tone: Math.floor((i * COLORS.length) / POINTS), at: new Float32Array(6), // its place and where its surface faces
  }));

  // A soft dot of each colour, drawn again only when the colour has changed enough to be seen
  function sprite(color) {
    const c = document.createElement("canvas"), g = c.getContext("2d");
    c.width = c.height = 48;
    const light = g.createRadialGradient(24, 24, 0, 24, 24, 24);
    for (const [at, alpha, tone] of [[0, 1, [255, 255, 255]], [0.14, 0.95, color], [0.4, 0.22, color], [1, 0, color]]) {
      light.addColorStop(at, rgba(tone, alpha));
    }
    g.fillStyle = light;
    g.fillRect(0, 0, 48, 48);
    return c;
  }
  const fixed = COLORS.map(sprite), star = sprite([190, 210, 255]);

  const canvas = document.querySelector("#stage"), g = canvas.getContext("2d");
  let wanted = IDLE, color = [...IDLE], loud = 0, sound = 0, clock = 0, last = 0, mode = "full";
  const forms = new Map(); // clouds of points by the emoji or the letters they draw
  let said = "", act = [], now = "", held = 0, flat = 0; // flat: 0 for the orb, 1 for a form
  // The shape of the core now, the families of the last two and the seconds it has left
  let core = spots.map((_, i) => Core.sphere(i, POINTS)), next = core, mix = 1, react = 0.4, before = [0, 0], left = 5, turn = "", angle = 0, tinted = 0;
  let own = sprite(color), drawn = color;

  function known(form) {
    if (!forms.has(form)) {
      forms.set(form, null);
      api(`/api/voice/shape?text=${encodeURIComponent(form)}`).then((points) => forms.set(form, points), () => setTimeout(() => forms.delete(form), 1000));
    }
    return forms.get(form);
  }
  function changeForm(dt) {
    act.forEach(([form]) => known(form));
    if (act.length) {
      const points = known(act[0][0]);
      if (points) act[0][1] -= points.length ? dt : 99;
      if (act[0][1] <= 0) act.shift();
    }
    const wanted = act.length ? act[0][0] : said;
    held += dt;
    if (wanted !== now && (wanted ? known(wanted)?.length : held > HOLD)) [now, held] = [wanted, 0];
  }
  // Where each particle belongs: on its way around the orb, or in its place of the form
  function home(spot, n) {
    const { seed, other } = spot, t = clock, points = now && forms.get(now);
    if (points) {
      const at = Math.floor((n * points.length) / 6 / POINTS) * 6, shake = (k) => Math.sin(t * (0.8 + seed) + n * k) * 0.006;
      return [points[at] * 0.74 + shake(1), points[at + 1] * 0.74 + Math.sin(points[at] * 6 - t * 5) * sound * 0.02 + shake(1.7), points[at + 2] * 0.95 + shake(2.3),
        points[at + 3], points[at + 4], points[at + 5]];
    }
    const from = core[n], to = next[n];
    // It changes little by little: each particle leaves a moment after the one before
    const gone = Math.min(1, Math.max(0, (mix - (n / POINTS) * 0.45) / 0.55)), k = gone * gone * (3 - 2 * gone);
    const [x, y, z, nx, ny, nz] = k === 0 ? from : k === 1 ? to : from.map((v, c) => v + (to[c] - v) * k), sin = Math.sin(angle), cos = Math.cos(angle);
    const lean = 0.58 + Math.sin(t * 0.4) * 0.24, dip = Math.sin(lean), level = Math.cos(lean);
    const back = x * sin + z * cos, behind = nx * sin + nz * cos, ox = x * cos - z * sin, oy = y * level - back * dip;
    // Each word runs through it as a wave, from the centre out
    const wave = 1 + sound * 0.14 * Math.sin(Math.hypot(ox, oy) * 6 - t * 6 + seed * 2);
    const size = 0.64 * wave * (1 + Math.sin(t * 1.6) * 0.02 + sound * 0.1), shake = (k) => Math.sin(t * (1 + other) + n * k) * 0.008;
    return [ox * size + shake(1), oy * size + shake(1.7), (y * dip + back * level) * size,
      nx * cos - nz * sin, ny * level - behind * dip, ny * dip + behind * level];
  }

  function step(dt) {
    clock += dt;
    const follow = (speed) => 1 - (1 - speed) ** (dt / 0.025);
    sound += (loud - sound) * follow(loud > sound ? 0.06 + 0.34 * react : 0.04 + 0.1 * react);
    angle += dt * (0.3 + sound * 0.5);
    tinted += ((wanted === IDLE ? 0 : 0.8) - tinted) * follow(0.08); // how many particles wear the colour of the voice
    mix = Math.min(1, mix + dt / 6.5);
    left -= dt;
    if (left <= 0 && mix === 1) {
      const form = Core.pick(before, turn);
      before = [before[1], form.kind];
      left = 8 + Math.random() * 6;
      [core, mix] = [next, 0];
      next = spots.map((_, i) => form.at(i, POINTS));
    }
    color = color.map((v, n) => v + (wanted[n] - v) * follow(0.07));
    changeForm(dt);
    flat += ((now ? 1 : 0) - flat) * follow(0.1);
    spots.forEach((spot, n) => {
      const to = home(spot, n), at = spot.at, pull = follow(spot.pull), dx = to[0] - at[0], dy = to[1] - at[1];
      for (let c = 0; c < 6; c++) at[c] += (to[c] - at[c]) * pull;
      // They arrive in a curve, not in a straight line
      at[0] -= dy * pull * 0.5;
      at[1] += dx * pull * 0.5;
    });
  }

  function paint() {
    const w = canvas.clientWidth, h = canvas.clientHeight, t = clock;
    if (!w || !h) return;
    const ratio = Math.min(devicePixelRatio || 1, 1.5);
    if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(h * ratio)) {
      canvas.width = Math.round(w * ratio);
      canvas.height = Math.round(h * ratio);
    }
    if (Math.max(...color.map((v, n) => Math.abs(v - drawn[n]))) > 5) { own = sprite(color); drawn = color; }
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    const unit = Math.min(h * 0.4, w * 0.56), cx = w / 2, cy = h * 0.44, horizon = h * 0.69;

    // The sky: darker above, a breath of colour over the horizon
    g.globalCompositeOperation = "source-over";
    g.globalAlpha = 1;
    const sky = g.createLinearGradient(0, 0, 0, h);
    const part = (base, k) => rgba(base.map((v, n) => v + color[n] * k), 1);
    sky.addColorStop(0, part([4, 5, 10], 0));
    sky.addColorStop(0.38, part([6, 8, 18], 0.02));
    sky.addColorStop(0.69, part([8, 10, 22], 0.1 + sound * 0.05));
    sky.addColorStop(0.79, part([6, 7, 15], 0.03));
    sky.addColorStop(1, part([3, 4, 8], 0));
    g.fillStyle = sky;
    g.fillRect(0, 0, w, h);
    g.globalCompositeOperation = "lighter";
    const cloud = (x, y, wide, tall, tone, strength) => {
      g.save();
      g.translate(x, y);
      g.scale(wide, tall);
      const light = g.createRadialGradient(0, 0, 0, 0, 0, 1);
      for (let k = 0; k <= 1; k += 0.2) light.addColorStop(k, rgba(tone, strength * (1 - k * k) ** 2));
      g.fillStyle = light;
      g.fillRect(-1, -1, 2, 2);
      g.restore();
    };
    cloud(cx - w * 0.3 + Math.sin(t * 0.07) * 40, cy - h * 0.1, w * 0.42, h * 0.42, [92, 60, 220], 0.11);
    cloud(cx + w * 0.31 + Math.cos(t * 0.05) * 40, cy + h * 0.04, w * 0.4, h * 0.4, [20, 120, 190], 0.1);
    cloud(cx, cy, unit * 1.25, unit * 1.15, color, 0.13 + sound * 0.1);
    cloud(cx, horizon, w * 0.6, h * 0.045, color, 0.15 + sound * 0.1);

    const dot = (image, x, y, size, strength) => {
      if (strength < 0.02) return;
      g.globalAlpha = Math.min(1, strength);
      g.drawImage(image, x - size / 2, y - size / 2, size, size);
    };
    for (let n = 0; n < 120; n++) {
      const far = noise(n + 0.7), spark = 0.55 + 0.45 * Math.sin(t * (0.4 + far * 1.3) + n);
      dot(star, ((noise(n) + t * 0.0016 * (0.3 + far)) % 1) * w, noise(n + 300.5) ** 1.2 * h * 0.68, 3 + far * far * 7, (0.14 + far * far * 0.5) * spark);
    }

    // A sea of points that the voice raises
    const rows = 26, columns = Math.min(90, Math.max(50, (w / 17) | 0));
    for (let row = 0; row < rows; row++) {
      const near = ((row + ((t * 0.55) % 1)) / rows) ** 2.1, v = (row - Math.floor(t * 0.55)) * 0.42;
      const dim = Math.min(near * 9, 1) * (1 - near * 0.7) * 0.4;
      for (let column = 0; column <= columns; column++) {
        const u = (column / columns) * 2 - 1, x = cx + u * w * (0.52 + near * 0.85);
        if (x < 0 || x > w) continue;
        const wave = Math.sin(u * 7 + t * 0.7 + v * 0.35) + Math.sin(u * 3.1 - t * 0.5 + v) * 1.3 + Math.sin(u * u * 26 - t * 5 - v) * sound * 3;
        const crest = 0.55 + 0.45 * Math.min(1, Math.max(-1, wave / 2.3));
        dot(own, x, horizon + near * h * 0.36 - wave * (0.004 + 0.03 * near) * h * (0.75 + sound * 0.9), 3 + near * 9, dim * crest * (1 - Math.abs(u) * 0.45));
      }
    }

    // A form turns from side to side to show its volume, always readable
    const yaw = Math.sin(t * 0.8) * 0.5 * flat, sin = Math.sin(yaw), cos = Math.cos(yaw);
    const tilt = Math.sin(t * 0.55) * 0.16 * flat, dip = Math.sin(tilt), level = Math.cos(tilt);
    spots.forEach(({ seed, other, share, tone, at }, n) => {
      // Some come off and rise like sparks
      const life = other > 0.94 ? (seed * 9 + t * (0.12 + seed * 0.1)) % 1 : 0, out = 1 + life * 0.45;
      const back = at[0] * sin + at[2] * cos, z = back * level - at[1] * dip;
      const x = (at[0] * cos - at[2] * sin) * out, y = (at[1] * level + back * dip) * out - life * life * 0.2;
      const behind = at[3] * sin + at[5] * cos, facing = at[4] * dip - behind * level;
      // A lamp above on the left gives it volume, the outline shines and the back is almost dark
      const lamp = Math.max(0, -0.52 * (at[3] * cos - at[5] * sin) - 0.6 * (at[4] * level + behind * dip) + 0.61 * facing);
      const front = Math.min(1, Math.max(0, facing * 4 + 0.5)), edge = (1 - Math.min(1, Math.abs(facing))) ** 2 * (1 - 0.45 * flat);
      const lit = 0.05 + front * (0.12 + 0.1 * flat + lamp * lamp * 0.85) + edge * (0.3 + lamp * 0.45);
      const strength = (lit * (1 + 0.4 * flat) + sound * 0.16) * (0.8 + 0.2 * Math.sin(t * (1 + seed * 2) + n)) * (life ? (1 - life) * Math.min(1, life * 8) : 1);
      const depth = 2 / (2 + z);
      dot(share < Math.max(tinted, flat * 0.8) ? own : fixed[tone], cx + x * unit * depth, cy + y * unit * depth,
        unit * (0.033 + edge * 0.01) * depth * depth * (0.75 + seed * 0.4 + other ** 12 * 1.3), strength * 1.3);
    });
  }

  function frame(now) {
    requestAnimationFrame(frame);
    if (document.hidden || mode === "off" || canvas.offsetParent === null || now - last < (mode === "calm" ? 66 : 25)) return;
    const dt = Math.min((now - last) / 1000, 0.08) * (mode === "calm" ? 0.4 : 1);
    last = now;
    step(dt);
    paint();
  }
  requestAnimationFrame(frame);

  function still() {
    if (mode !== "off") return;
    color = wanted;
    clock = 4;
    sound = 0;
    now = "";
    spots.forEach((spot, n) => spot.at.set(home(spot, n)));
    paint();
  }
  return {
    greet() { // a face that winks
      act = [["\u{1F642}", 1.1], ["\u{1F609}", 0.9], ["\u{1F642}", 0.6]];
      still();
    },
    voice(whose, level, form, reactivity) {
      react = reactivity;
      said = form || "";
      if (whose !== turn && Core.MOODS[whose] && !Core.MOODS[whose].includes(before[1])) left = Math.min(left, 0.6);
      turn = whose;
      const colour = wanted;
      wanted = TURNS[turn] || IDLE;
      loud = turn in TURNS ? Math.min(level * react * 2, 1.3) : 0;
      if (wanted !== colour) still();
    },
    mode(value) { mode = value; still(); },
  };
})();
