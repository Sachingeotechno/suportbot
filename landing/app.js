// Hero: a scripted phone call. Each spoken word raises `level`; the canvas draws the last few seconds
// of it as rows of lines, newest in front, coloured by who was speaking (pale = bot, gold = caller).
(() => {
  document.documentElement.classList.add("js");   // scroll-in effects apply only when this script runs
  const $ = (id) => document.getElementById(id);
  const canvas = $("voice"), ctx = canvas.getContext("2d");
  const caption = document.querySelector(".caption"), slip = document.querySelector(".slip");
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
    slip.classList.toggle("done", !fills.token.classList.contains("empty"));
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

  // Scroll-in: sections fade up, chat bubbles appear one after another. Running call timers tick.
  const show = (e) => e.classList.add("in");
  const targets = document.querySelectorAll(".reveal, .reveal-kids");
  if (still || !("IntersectionObserver" in window)) targets.forEach(show);
  else {
    const io = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { show(e.target); io.unobserve(e.target); } }), { threshold: 0.2 });
    targets.forEach((e) => io.observe(e));
  }
  if (!still) document.querySelectorAll("[data-tick]").forEach((el) => {
    let s = +el.dataset.tick;
    setInterval(() => { s = (s + 1) % 600; el.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; }, 1000);
  });

  if (still) return;
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  // Resolves once el is on screen, so off-screen demos do not run.
  const seen = new WeakMap();
  const onScreen = (el) => new Promise((r) => {
    if (seen.get(el)) return r();
    const io = new IntersectionObserver((es) => { const v = es[0].isIntersecting; seen.set(el, v); if (v) { io.disconnect(); r(); } });
    io.observe(el);
  });
  const watch = (el) => new IntersectionObserver((es) => seen.set(el, es[0].isIntersecting)).observe(el);

  // Chats replay like real ones: the customer writes, the bot "types", then answers. Loops while visible.
  document.querySelectorAll(".chat").forEach(async (c) => {
    if (c.closest(".slip")) return;
    const botSel = c.dataset.bot;
    const isBot = (e) => botSel ? e.matches(botSel) : e.tagName === "P" && !e.classList.contains("me");
    const items = [...c.children];
    const status = c.closest(".widget, .wa")?.querySelector(".status");
    const idle = status?.textContent;
    const dots = document.createElement("p");
    dots.className = "typing" + (botSel ? " me" : "");
    dots.innerHTML = "<i></i><i></i><i></i>";
    const pop = async (e) => { e.classList.remove("hide"); e.classList.add("pop"); e.offsetWidth; e.classList.remove("pop"); };
    c.classList.add("play");
    watch(c);
    for (;;) {
      items.forEach((e) => e.classList.add("hide"));
      c.querySelectorAll(".read").forEach((e) => e.classList.remove("read"));
      c.querySelector(".confirm")?.classList.remove("tap");
      await onScreen(c);
      await wait(500);
      for (const e of items) {
        if (isBot(e)) {
          c.appendChild(dots); pop(dots);
          if (status) status.textContent = "typing…";
          await wait(900 + Math.min(1200, e.textContent.length * 18));
          dots.remove();
          if (status) status.textContent = idle;
          c.querySelectorAll(".me").forEach((m) => m.classList.add("read"));
        }
        await pop(e);
        if (e.classList.contains("confirm")) { await wait(1300); e.classList.add("tap"); await wait(500); }
        else await wait(isBot(e) ? 1400 : 1100);
      }
      await wait(5000);
      c.classList.add("fadeall"); await wait(600); c.classList.remove("fadeall");
    }
  });

  // Phone mockup: the call talks, with a level meter in the speaker's colour.
  const callBox = document.querySelector(".call");
  if (callBox) (async () => {
    const say = [["Bot", "City Hospital. Main aapki kya madad kar sakta hoon?"], ["Caller", "Kal Dr. Mehta ka appointment chahiye."],
      ["Bot", "Kal 10:20 khaali hai. Patient ka naam?"], ["Caller", "Ramesh Kumar."],
      ["Bot", "Ramesh Kumar, Dr. Mehta, kal 10:20. Haan boliye, ya 1 dabaiye."], ["Caller", "Haan."],
      ["Bot", "Token OPD-014. SMS bhej diya hai."]];
    const who = callBox.querySelector(".speaker"), line = $("callLine"), bars = callBox.querySelector(".bars");
    watch(callBox);
    for (let i = 0; ; i = (i + 1) % say.length) {
      await onScreen(callBox);
      const [w, t] = say[i];
      line.classList.add("fade"); await wait(250);
      who.textContent = w; who.classList.toggle("caller", w === "Caller"); bars.classList.toggle("caller", w === "Caller");
      line.textContent = t; line.classList.remove("fade");
      callBox.classList.add("talking");
      await wait(700 + t.length * 45);
      callBox.classList.remove("talking");
      await wait(600);
    }
  })();

  // Hero: bookings and answers come in as notifications.
  const feed = document.querySelector(".feed");
  if (feed) (async () => {
    const PH = '<path d="M5 4h3l2 5-2.5 1.5a11 11 0 0 0 6 6L15 14l5 2v3a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z"/>';
    const WA = '<path d="M4 20l1.3-4A8.5 8.5 0 1 1 8.2 19z"/>';
    const WEB = '<path d="M4 5h16v11H9l-5 4z"/>';
    const news = [["wa", WA, "Token OPD-017 booked", "WhatsApp · Sunita Devi, Dr. Rao"],
      ["call", PH, "Call answered in Hindi", "Phone · 0:52 · OPD timings"],
      ["web", WEB, "Question answered", "Website chat · Fees for Dr. Iqbal"],
      ["call", PH, "Token OPD-018 booked", "Phone · Arif Khan, Dr. Mehta"],
      ["wa", WA, "Report status sent", "WhatsApp · Pooja Singh"],
      ["web", WEB, "Handed to staff", "Website chat · Neha took over"]];
    const shown = [];
    watch(feed);
    for (let i = 0; ; i = (i + 1) % news.length) {
      await onScreen(feed);
      const [k, icon, title, sub] = news[i];
      const t = document.createElement("div");
      t.className = `toast ${k} enter`;
      t.innerHTML = `<i class="badge"><svg class="ic" viewBox="0 0 24 24">${icon}</svg></i><div><b>${title}</b><span>${sub}</span></div><time>just now</time>`;
      feed.prepend(t); t.offsetWidth;
      shown.unshift(t);
      shown.forEach((e, n) => { e.classList.remove("enter", "p0", "p1"); e.classList.add(n === 0 ? "p0" : n === 1 ? "p1" : "out"); if (n === 1) e.querySelector("time").textContent = "a few sec ago"; });
      if (shown.length > 2) { const old = shown.pop(); setTimeout(() => old.remove(), 600); }
      await wait(3600);
    }
  })();

  // Cards lean a little toward the pointer.
  if (matchMedia("(pointer: fine)").matches) document.querySelectorAll(".tilt").forEach((el) => {
    el.addEventListener("pointermove", (e) => {
      const r = el.getBoundingClientRect(), x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5;
      el.style.setProperty("--rx", `${(-y * 5).toFixed(2)}deg`); el.style.setProperty("--ry", `${(x * 7).toFixed(2)}deg`);
    });
    el.addEventListener("pointerleave", () => { el.style.removeProperty("--rx"); el.style.removeProperty("--ry"); });
  });
})();
