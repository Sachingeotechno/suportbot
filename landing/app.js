// Hero: a scripted phone call. Each spoken word raises `level`; the canvas draws the last few seconds
// of it as rows of lines, newest in front, coloured by who was speaking (pale = bot, gold = caller).
(() => {
  const $ = (id) => document.getElementById(id);
  const canvas = $("voice"), ctx = canvas.getContext("2d");
  const caption = document.querySelector(".caption");
  const fills = Object.fromEntries([...document.querySelectorAll("[data-fill]")].map((e) => [e.dataset.fill, e]));
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;

  const call = [
    ["bot", "City Hospital. Main aapki kya madad kar sakta hoon?"],
    ["caller", "Kal subah Dr. Mehta ka appointment chahiye.", ["doctor"]],
    ["bot", "Dr. Mehta kal 10:20 par available hain. Patient ka naam?", ["time"]],
    ["caller", "Ramesh Kumar.", ["patient"]],
    ["bot", "Mobile number wahi jisse aap call kar rahe hain, ending 3210?"],
    ["caller", "Haan, wahi.", ["mobile"]],
    ["bot", "Ramesh Kumar, Dr. Mehta, kal 10:20. Book kar doon?"],
    ["caller", "Haan, kar dijiye."],
    ["bot", "Aapka token OPD-014 hai. SMS bhej diya hai.", ["token"]],
  ];
  const WORD = 0.3, GAP = 0.75, END = 5;
  let at = 0.6;
  const lines = call.map(([who, text, fill = []]) => {
    const words = text.split(" ");
    const line = { who, words, fill, start: at, end: at + words.length * WORD };
    at = line.end + GAP;
    return line;
  });
  const total = at + END;

  // Voice level (0..1) and speaker at time t; smooth syllable bumps while a line is being spoken.
  function voiceAt(t) {
    t = ((t % total) + total) % total;
    for (const l of lines) {
      if (t < l.start - 0.1 || t > l.end + 0.25) continue;
      const edge = Math.min(1, (t - l.start + 0.1) / 0.2, (l.end + 0.25 - t) / 0.3);
      const syll = 0.55 + 0.3 * Math.sin(t * 13.1) + 0.25 * Math.sin(t * 7.3 + 1.7);
      return { v: Math.max(0.12, syll) * Math.max(0, edge), who: l.who };
    }
    return { v: 0, who: null };
  }

  let W = 0, H = 0;
  function resize() {
    const dpr = Math.min(devicePixelRatio || 1, 2);
    W = canvas.clientWidth; H = canvas.clientHeight;
    canvas.width = W * dpr; canvas.height = H * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function draw(t) {
    ctx.clearRect(0, 0, W, H);
    const narrow = W < 860, ROWS = narrow ? 26 : 38, step = narrow ? 3 : 7, f = narrow ? 0.55 : 1;
    const centre = narrow ? 0.5 : 0.56, spread = narrow ? 0.3 : 0.2;
    for (let r = ROWS - 1; r >= 0; r--) {         // back to front
      const d = r / (ROWS - 1);                   // 0 = front (now), 1 = back (oldest)
      const { v, who } = voiceAt(t - d * 4.2);
      const y0 = H - 6 - (1 - Math.pow(1 - d, 1.5)) * H * 0.62;
      const amp = (9 + v * H * 0.5) * (1 - d * 0.45);
      const ridge = new Path2D(), body = new Path2D();
      body.moveTo(-step, H);
      for (let x = -step; x <= W + step; x += step) {
        const u = x / W, k = (u - centre) / spread;
        const env = Math.exp(-k * k) + 0.06;
        const n = 0.5 + 0.28 * Math.sin(u * 31 * f + r * 0.55 + t * 0.9) + 0.2 * Math.sin(u * 67 * f - r * 0.9 + t * 1.4) + 0.14 * Math.sin(u * 121 * f + r * 1.7);
        const y = y0 - Math.max(0, n) * env * amp;
        x < 0 ? ridge.moveTo(x, y) : ridge.lineTo(x, y);
        body.lineTo(x, y);
      }
      body.lineTo(W + step, H);
      ctx.globalAlpha = 1;
      ctx.fillStyle = "#0b3327";                  // hides the rows behind this one
      ctx.fill(body);
      ctx.strokeStyle = who === "caller" ? "#f7b32b" : "#d3e8dd";
      ctx.globalAlpha = (who ? 0.95 : 0.34) * (1 - d * 0.72);
      ctx.lineWidth = 1.6 - d * 0.8;
      ctx.stroke(ridge);
    }
    ctx.globalAlpha = 1;
  }

  let shown = null;
  function text(t) {
    let cur = lines[0], n = 0;
    for (const l of lines) if (t >= l.start) { cur = l; n = Math.min(l.words.length, Math.floor((t - l.start) / WORD) + 1); }
    const s = cur.words.slice(0, n).join(" ");
    if (s !== shown) {
      shown = s;
      $("line").textContent = s || " ";
      $("who").textContent = cur.who === "bot" ? "Bot" : "Caller";
      caption.classList.toggle("caller", cur.who === "caller");
    }
    for (const l of lines) for (const f of l.fill) fills[f].classList.toggle("empty", t < l.end - 0.15);
    const sec = Math.floor(Math.min(t, total - END));
    $("clock").textContent = `0:${String(sec).padStart(2, "0")}`;
  }

  let t = lines[2].start + 1.4, last = 0, playing = !still, visible = true, raf = 0;
  function frame(now) {
    raf = 0;
    if (!playing || !visible) return;
    t += Math.min(0.05, (now - last) / 1000); last = now;
    if (t >= total) t = 0;
    text(t); draw(t);
    raf = requestAnimationFrame(frame);
  }
  const start = () => { if (!raf && playing && visible) { last = performance.now(); raf = requestAnimationFrame(frame); } };

  new ResizeObserver(() => { resize(); draw(t); }).observe(canvas);
  resize();
  if (still) { t = lines[8].start + 1.2; draw(t); $("clock").textContent = "0:30"; } else text(t);   // open mid-call, so there is something to see at once
  new IntersectionObserver((e) => { visible = e[0].isIntersecting; start(); }).observe(canvas);

  const btn = $("toggle");
  const label = () => { btn.textContent = playing ? "Pause" : "Play"; btn.setAttribute("aria-label", (playing ? "Pause" : "Play") + " the sample call"); };
  btn.hidden = false;
  btn.onclick = () => { playing = !playing; label(); start(); };
  label();

  const film = $("film");
  if (still) { film.autoplay = false; film.pause(); }
  else new IntersectionObserver((e) => { e[0].isIntersecting ? film.play().catch(() => {}) : film.pause(); }).observe(film);
})();
