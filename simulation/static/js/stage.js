/* Lab 27 v2 — sân khấu 2.5D: scale, parallax, mưa, âm thanh + phụ đề theo từ, cận cảnh, hành động, cửa 3D. */
(() => {
  "use strict";
  const AGENT = window.AGENT_STATIC === true;
  const CFG = window.LAB27 || {};
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const body = document.body;
  const stage = $("#stage");
  const room = $("#room");
  const BASE_W = 1280, BASE_H = 720;

  /* ------------------------------------------------------------ scale */
  function fit() {
    const vp = $(".stage-viewport");
    if (!vp || !stage) return;
    const s = Math.min(vp.clientWidth / BASE_W, vp.clientHeight / BASE_H);
    stage.style.setProperty("--s", String(Math.max(0.2, s)));
  }
  fit();
  window.addEventListener("resize", fit);

  /* ------------------------------------------------------------ audio */
  const audio = { manifest: null, bgm: null, voice: null, rain: null, muted: false, unlocked: false, sfxPool: {} };
  const BGM_VOL = 0.24, BGM_DUCK = 0.05, RAIN_VOL = 0.18;

  function sfx(key, vol = 0.7) {
    if (AGENT || audio.muted || !audio.manifest) return;
    const item = audio.manifest.sfx[key];
    if (!item) return;
    const a = new Audio(item.url);
    a.volume = vol;
    a.play().catch(() => {});
  }
  function fadeTo(a, target, ms = 450) {
    if (!a) return;
    const from = a.volume, t0 = performance.now();
    const step = (t) => {
      const k = Math.min(1, (t - t0) / ms);
      a.volume = Math.max(0, Math.min(1, from + (target - from) * k));
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }
  function startAmbience() {
    if (AGENT || audio.muted || !audio.manifest) return;
    if (!audio.bgm && CFG.bgm && audio.manifest.bgm[CFG.bgm]) {
      audio.bgm = new Audio(audio.manifest.bgm[CFG.bgm].url);
      audio.bgm.loop = true;
      audio.bgm.volume = audio.voice && !audio.voice.paused ? BGM_DUCK : BGM_VOL;
    }
    if (!audio.rain && audio.manifest.sfx.sfx_rain_window_ambience) {
      audio.rain = new Audio(audio.manifest.sfx.sfx_rain_window_ambience.url);
      audio.rain.loop = true;
      audio.rain.volume = RAIN_VOL;
    }
    [audio.bgm, audio.rain].forEach((a) => a && a.paused && a.play().then(() => { audio.unlocked = true; }).catch(() => {}));
  }

  /* ------------------------------------------------------------ narration + per-word subtitles */
  const nar = $(".narration");
  const narLine = $(".nar-line");
  const narPlay = $(".nar-play");
  let narRaf = 0;

  function buildWords(v) {
    if (!narLine) return;
    narLine.innerHTML = "";
    (v.words || []).forEach((w, i) => {
      const span = document.createElement("span");
      span.className = "w";
      span.textContent = w.w;
      span.dataset.i = String(i);
      narLine.appendChild(span);
      narLine.appendChild(document.createTextNode(" "));
    });
  }
  function tickWords(v) {
    if (!audio.voice || !narLine) return;
    const t = audio.voice.currentTime;
    const spans = narLine.children;
    (v.words || []).forEach((w, i) => {
      const el = spans[i];
      if (!el) return;
      el.classList.toggle("is-spoken", t >= w.end);
      el.classList.toggle("is-active", t >= w.start && t < w.end);
    });
    if (!audio.voice.paused) narRaf = requestAnimationFrame(() => tickWords(v));
  }
  /* Dòng chỉ-phụ-đề (không có clip phù hợp — không sinh audio mới): hiện chữ trên bảng Bác Thủ Thư. */
  function showSubtitle(text) {
    if (AGENT || !text || !narLine) return Promise.resolve(false);
    if (audio.voice) audio.voice.pause();
    if (audio.voiceDone) { audio.voiceDone(false); audio.voiceDone = null; }
    narLine.innerHTML = "";
    text.split(/\s+/).forEach((w) => {
      const span = document.createElement("span");
      span.className = "w is-spoken";
      span.textContent = w;
      narLine.appendChild(span);
      narLine.appendChild(document.createTextNode(" "));
    });
    if (nar) nar.hidden = false;
    const ms = Math.min(9000, 1800 + text.length * 55);
    return new Promise((res) => setTimeout(() => { res(true); setTimeout(() => { if (nar && (!audio.voice || audio.voice.paused)) nar.hidden = true; }, 2500); }, ms));
  }
  function playLine(line, opts = {}) {
    if (!line) return Promise.resolve(false);
    if (line.clip) return playVoice(line.clip, opts);
    if (line.text) return showSubtitle(line.text);
    return Promise.resolve(false);
  }
  const LINES = CFG.lines || {};
  function playVoice(key, { auto = false } = {}) {
    if (AGENT || !audio.manifest) return Promise.resolve(false);
    const v = audio.manifest.voices[key];
    if (!v) return Promise.resolve(false);
    if (audio.voice) { audio.voice.pause(); }
    if (audio.voiceDone) { audio.voiceDone(false); audio.voiceDone = null; }
    let settle;
    const done = new Promise((res) => { settle = res; });
    const cap = setTimeout(() => settle(true), (v.duration || 8) * 1000 + 2500);
    const finish = (ok) => { clearTimeout(cap); settle(ok); };
    audio.voiceDone = finish;
    audio.voice = new Audio(v.url);
    audio.voice.muted = audio.muted || audio.narMuted;
    buildWords(v);
    if (nar) nar.hidden = false;
    audio.voice.addEventListener("play", () => { fadeTo(audio.bgm, BGM_DUCK); cancelAnimationFrame(narRaf); tickWords(v); });
    audio.voice.addEventListener("ended", () => {
      if (audio.voiceDone === finish) audio.voiceDone = null;
      finish(true);
      fadeTo(audio.bgm, BGM_VOL, 900);
      $$(".w", narLine).forEach((el) => { el.classList.add("is-spoken"); el.classList.remove("is-active"); });
      setTimeout(() => { if (nar && audio.voice && audio.voice.paused) nar.hidden = true; }, 4500);
    });
    audio.voice.play().then(() => {
      audio.unlocked = true;
      if (narPlay) narPlay.hidden = true;
      startAmbience();
    }).catch(() => {
      // autoplay bị chặn → nút dự phòng
      if (narPlay) narPlay.hidden = false;
      if (auto && nar) {
        $$(".w", narLine).forEach((el) => el.classList.add("is-spoken"));
      }
      finish(false);
    });
    return done;
  }

  /* ------------------------------------------------------------ lời thoại phản ứng của Bác Thủ Thư (chỉ /play) */
  let lastErrAt = -1e9;
  function react(kind) {
    if (AGENT || !audio.manifest) return Promise.resolve(false);
    const line = LINES[kind];
    if (!line || !(line.clip || line.text)) return Promise.resolve(false);
    if (kind === "err") {
      const now = performance.now();
      if (now - lastErrAt < 6000) return Promise.resolve(false); // chống lặp: không phát lại câu lỗi trong ~6s
      lastErrAt = now;
    }
    return playLine(line); // dừng lời dẫn hiện tại trước khi phát
  }
  if (narPlay) narPlay.addEventListener("click", () => { narPlay.hidden = true; startAmbience(); playLine(LINES.intro); });
  $$("[data-nar]").forEach((b) => b.addEventListener("click", () => {
    const k = b.dataset.nar;
    if (k === "replay") playLine(LINES.intro);
    if (k === "mute") {
      audio.narMuted = !audio.narMuted;
      if (audio.voice) audio.voice.muted = audio.muted || audio.narMuted;
      b.textContent = audio.narMuted ? "🔈 Bật tiếng" : "🔇 Tắt tiếng";
    }
    if (k === "hide" && nar) nar.hidden = true;
  }));

  if (!AGENT) {
    fetch("/static/audio/audio_manifest.json").then((r) => r.json()).then((m) => {
      audio.manifest = m;
      startAmbience();
      const END = CFG.ending || {};
      if (CFG.completed && CFG.room === "m3") {
        LINES.intro = END.story;
        setTimeout(() => playLine(END.ok, { auto: true }).then((ok) => { if (ok) setTimeout(() => playLine(END.story), 500); }), 900);
        return;
      }
      setTimeout(() => playLine(LINES.intro, { auto: true }), 900);
    }).catch(() => {});
    // mọi tương tác đầu tiên mở khoá âm thanh nền
    const unlock = () => { startAmbience(); if (narPlay && !narPlay.hidden && audio.voice && audio.voice.paused && audio.voice.currentTime === 0) { /* chờ người bấm nút */ } };
    window.addEventListener("pointerdown", unlock, { once: true });
  }

  const soundBtn = $("[data-sound-toggle]");
  if (soundBtn) soundBtn.addEventListener("click", () => {
    audio.muted = !audio.muted;
    soundBtn.setAttribute("aria-pressed", String(!audio.muted));
    soundBtn.textContent = audio.muted ? "🔈" : "🔊";
    [audio.bgm, audio.rain].forEach((a) => { if (a) a.muted = audio.muted; });
    if (audio.voice) audio.voice.muted = audio.muted || audio.narMuted;
    if (!audio.muted) startAmbience();
  });

  /* ------------------------------------------------------------ parallax (rAF) */
  if (!AGENT && stage) {
    const layers = [
      { el: $(".layer-bg img"), amp: 6 },
      { el: $(".props-plane"), amp: 10 },
      { el: $(".layer-fg"), amp: 16 },
    ].filter((l) => l.el);
    let tx = 0, ty = 0, cx = 0, cy = 0;
    window.addEventListener("pointermove", (e) => {
      const r = stage.getBoundingClientRect();
      tx = Math.max(-1, Math.min(1, ((e.clientX - r.left) / r.width) * 2 - 1));
      ty = Math.max(-1, Math.min(1, ((e.clientY - r.top) / r.height) * 2 - 1));
    });
    const loop = () => {
      cx += (tx - cx) * 0.07;
      cy += (ty - cy) * 0.07;
      const frozen = body.classList.contains("cu-open");
      layers.forEach(({ el, amp }) => {
        const k = frozen ? 0.35 : 1;
        el.style.transform = `translate3d(${(-cx * amp * k).toFixed(2)}px, ${(-cy * amp * 0.6 * k).toFixed(2)}px, 0)`;
      });
      requestAnimationFrame(loop);
    };
    requestAnimationFrame(loop);
  }

  /* ------------------------------------------------------------ rain canvas */
  const canvas = $(".rain-canvas");
  if (!AGENT && canvas) {
    const rects = JSON.parse(canvas.dataset.rain || "[]");
    canvas.width = BASE_W; canvas.height = BASE_H;
    const ctx = canvas.getContext("2d");
    const drops = [];
    rects.forEach(([x1, y1, x2, y2]) => {
      const area = (x2 - x1) * (y2 - y1);
      const n = Math.round(area * 0.55);
      for (let i = 0; i < n; i++) drops.push({ r: [x1, y1, x2, y2], x: 0, y: 0, v: 0, l: 0, reset: true });
    });
    const resetDrop = (d, first) => {
      const [x1, y1, x2, y2] = d.r;
      d.x = (x1 + Math.random() * (x2 - x1)) / 100 * BASE_W;
      d.y = first ? (y1 + Math.random() * (y2 - y1)) / 100 * BASE_H : y1 / 100 * BASE_H - Math.random() * 40;
      d.v = 7 + Math.random() * 7;
      d.l = 8 + Math.random() * 14;
      d.a = 0.18 + Math.random() * 0.32;
    };
    drops.forEach((d) => resetDrop(d, true));
    const draw = () => {
      ctx.clearRect(0, 0, BASE_W, BASE_H);
      ctx.save();
      ctx.beginPath();
      rects.forEach(([x1, y1, x2, y2]) => ctx.rect(x1 / 100 * BASE_W, y1 / 100 * BASE_H, (x2 - x1) / 100 * BASE_W, (y2 - y1) / 100 * BASE_H));
      ctx.clip();
      ctx.lineWidth = 1.1;
      ctx.lineCap = "round";
      drops.forEach((d) => {
        d.y += d.v; d.x -= d.v * 0.12;
        if (d.y > d.r[3] / 100 * BASE_H) resetDrop(d, false);
        ctx.strokeStyle = `rgba(200,220,255,${d.a})`;
        ctx.beginPath();
        ctx.moveTo(d.x, d.y);
        ctx.lineTo(d.x + d.l * 0.12, d.y - d.l);
        ctx.stroke();
      });
      ctx.restore();
      requestAnimationFrame(draw);
    };
    requestAnimationFrame(draw);
  }

  /* ------------------------------------------------------------ close-ups */
  const backdrop = $(".cu-backdrop");
  function openCloseup(id, opener) {
    const sec = document.getElementById(id);
    if (!sec) return;
    $$(".closeup:not([hidden])").forEach((s) => { if (s !== sec) closeCloseup(s.id, true); });
    sec.hidden = false;
    sec.classList.remove("is-closing");
    body.classList.add("cu-open");
    if (backdrop) backdrop.hidden = false;
    $$(`[aria-controls="${id}"]`).forEach((b) => b.setAttribute("aria-expanded", "true"));
    if (!AGENT) {
      const first = $("input:not([type=hidden]), select, .brass-btn", sec);
      if (first && opener) setTimeout(() => first.focus({ preventScroll: true }), 380);
    }
  }
  function closeCloseup(id, instant = false) {
    const sec = document.getElementById(id);
    if (!sec || sec.hidden) return;
    $$(`[aria-controls="${id}"]`).forEach((b) => b.setAttribute("aria-expanded", "false"));
    const done = () => {
      sec.hidden = true;
      sec.classList.remove("is-closing");
      if (!$(".closeup:not([hidden])")) {
        body.classList.remove("cu-open");
        if (backdrop) backdrop.hidden = true;
      }
    };
    if (AGENT || instant) return done();
    sec.classList.add("is-closing");
    setTimeout(done, 260);
  }
  function closeAll() { $$(".closeup:not([hidden])").forEach((s) => closeCloseup(s.id)); }
  if (backdrop) backdrop.addEventListener("click", closeAll);

  /* ------------------------------------------------------------ action transport */
  // Hấp thụ toàn bộ thuộc tính data-act vào WeakMap đóng kín trong closure để DOM không còn rò rỉ nhãn hành động nội bộ.
  const ACT_MAP = new WeakMap();
  function absorbActs(rootEl) {
    if (!rootEl) return;
    $$("[data-act]", rootEl).forEach((el) => {
      ACT_MAP.set(el, el.getAttribute("data-act"));
      el.removeAttribute("data-act");
    });
  }
  absorbActs(room);

  // Tín hiệu trình duyệt thật cho Agent: aria-busy="true" trên <main> khi đang chờ máy chủ, và trên cụm điều khiển
  // khi kim ẩm kế đang quét (không có biến đếm phiên bản DOM nội bộ nào).
  let inflight = 0;
  function applyFrag(key, html) {
    const el = $(`[data-frag="${key}"]`);
    if (!el || el.__frag === html) return;
    el.innerHTML = html;
    el.__frag = html;
    absorbActs(el);
  }
  function setStatus(text, kind) {
    const el = $('[data-frag="status"]');
    if (!el) return;
    const k = kind || "info";
    el.className = `room-status is-${k}`;
    if (k === "error" || k === "warn") { el.setAttribute("role", "alert"); el.removeAttribute("aria-live"); }
    else { el.setAttribute("role", "status"); el.setAttribute("aria-live", "polite"); }
    el.textContent = text || "";
  }
  const RETRY_DELAYS_MS = [250, 400, 600];
  async function post(payload) {
    inflight += 1;
    room.setAttribute("aria-busy", "true");
    const bodyJson = JSON.stringify(payload);
    try {
      let r;
      for (let attempt = 0; attempt <= RETRY_DELAYS_MS.length; attempt++) {
        r = await fetch(`${CFG.api}/action`, {
          method: "POST", credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: bodyJson,
        });
        if ((r.status !== 502 && r.status !== 503) || attempt === RETRY_DELAYS_MS.length) break;
        try { if (r.text) await r.text(); } catch (_) {}
        const jitter = Math.floor(Math.random() * 100);
        await new Promise((res) => setTimeout(res, RETRY_DELAYS_MS[attempt] + jitter));
      }
      let data = {};
      try { data = await r.json(); } catch (_) { data = { ok: false, error: `HTTP_${r.status}` }; }
      if (r.status === 429) data.banner = data.banner || "Thao tác quá nhanh — chờ một nhịp rồi thử lại.";
      return data;
    } catch (e) {
      return { ok: false, error: "NETWORK", banner: "Mất kết nối tới máy chủ Thư viện.", banner_kind: "error" };
    } finally {
      inflight -= 1;
      if (inflight <= 0) { inflight = 0; room.removeAttribute("aria-busy"); }
    }
  }
  async function act(payload, ctx = {}) {
    if (inflight > 0) return null;
    const data = await post(payload);
    handle(data, payload, ctx);
    return data;
  }

  function flash(sheet, cls) {
    if (!sheet || AGENT) return;
    sheet.classList.remove("flash-green", "flash-red");
    void sheet.offsetWidth;
    sheet.classList.add(cls);
    setTimeout(() => sheet.classList.remove(cls), 1400);
  }
  function setNeedle(h) {
    const a = -135 + Number(h) * 2.7;
    $$(".needle").forEach((n) => n.style.setProperty("--a", `${a}deg`));
  }

  function handle(data, payload, ctx) {
    if (!data) return;
    const frag = data.frag || {};
    const fxList = data.fx || [];
    const wantSettle = fxList.includes("settle_cluster");
    const settleCluster = wantSettle && Boolean(frag.cluster);
    Object.entries(frag).forEach(([k, html]) => { if (!(settleCluster && k === "cluster")) applyFrag(k, html); });
    if (data.banner !== undefined) setStatus(data.banner, data.banner_kind);
    fxList.forEach((fx) => {
      if (fx === "lamp_green") { flash($("#cu-kiosk .cu-sheet"), "flash-green"); sfx("sfx_brass_shopkeeper_bell"); }
      else if (fx === "lamp_red") { flash($("#cu-kiosk .cu-sheet"), "flash-red"); sfx("sfx_trap_alert_subtle", 0.5); }
      else if (fx === "drawer_out") sfx("sfx_brass_card_drawer");
      else if (fx === "lamp_on") {
        $$(".bookcase, .lamp-cone, .prop.lamp").forEach((el) => el.classList.add("is-lit"));
      }
      else if (fx === "book_pull") { openCloseup("cu-book", true); sfx("sfx_leather_ledger_flip"); }
      else if (fx === "dismiss_dialog") {
        const d = $('#room [role="dialog"]');
        if (d) d.parentNode.removeChild(d);
      }
      else if (fx === "err_sfx") {
        if (!AGENT) sfx("sfx_trap_alert_subtle", 0.45);
      }
      else if (fx.startsWith("needle:")) setNeedle(fx.slice(7));
      else if (fx.startsWith("sfx:")) sfx(fx.slice(4));
    });
    if (settleCluster) {
      // Kim ẩm kế quét (250ms Public / tham số theo bộ đề), sau đó cụm điều khiển được DỰNG LẠI toàn bộ → ref cũ thành STALE.
      const el = $('[data-frag="cluster"]');
      if (el) el.setAttribute("aria-busy", "true");
      setTimeout(() => {
        const c = $('[data-frag="cluster"]');
        if (c) { c.innerHTML = frag.cluster; c.__frag = frag.cluster; absorbActs(c); c.removeAttribute("aria-busy"); }
      }, Number(CFG.busy_ms || 250));
    } else if (wantSettle || ctx.isPackageChange) {
      const c = $('[data-frag="cluster"]');
      if (c) c.removeAttribute("aria-busy");
    }
    if (!AGENT && !(data.solved || data.completed)) {
      if (data.react === "otp" || data.react === "trap" || data.react === "err") react(data.react);
    }
    if (data.solved || data.completed) onSolved(data, payload);
  }

  /* ------------------------------------------------------------ solve → door */
  let leaving = false;
  function onSolved(data, payload) {
    if (leaving) return;
    leaving = true;
    room.classList.add("is-complete");
    body.dataset.solved = "1";
    const unlatched = (data.fx || []).includes("unlatch_lock");
    if (unlatched) {
      const sheet = $("#cu-lock .cu-sheet");
      if (sheet) sheet.classList.add("unlatched");
      sfx("sfx_brass_lock_unlatch", 0.85);
    }
    const final = data.completed && CFG.room === "m3";
    setStatus(final ? "Khoá từ đã nhả — cổng chính Thư viện mở ra." : "Chốt cửa gỗ sồi đã nhả — cánh cửa sang phòng kế tiếp đang mở.", "info");
    if (AGENT) return; // Agent tự điều hướng lại /s/<sid>/room (bấm cửa hoặc tải lại)
    const okDone = react("ok"); // câu "_ok_np" phát cùng lúc cánh cửa 3D mở
    const portal = $(".door-portal");
    const minDoor = new Promise((r) => setTimeout(r, 1900));
    setTimeout(() => {
      closeAll();
      if (portal) portal.classList.add("is-open");
      sfx("sfx_heavy_oak_door_creak", 0.9);
      const cam = $(".camera");
      if (final) {
        setTimeout(() => showEnding(okDone), 1500);
        return;
      }
      // Lời dẫn màn sau chỉ phát sau khi câu ok kết thúc → chờ okDone rồi mới chuyển cảnh (không chồng tiếng).
      Promise.all([okDone, minDoor]).then(() => {
        if (cam) cam.classList.add("is-entering");
        setTimeout(() => { const f = $(".scene-fade"); if (f) f.classList.add("is-on"); }, 700);
        setTimeout(() => { window.location.reload(); }, 1500);
      });
    }, unlatched ? 700 : 350);
  }

  /* ------------------------------------------------------------ cảnh kết riêng (ending_dawn.webp) */
  let endingStarted = false;
  function startEndingFx(es) {
    const img = $(".es-bg img", es);
    let tx = 0, ty = 0, cx = 0, cy = 0;
    window.addEventListener("pointermove", (e) => {
      const r = es.getBoundingClientRect();
      tx = Math.max(-1, Math.min(1, ((e.clientX - r.left) / r.width) * 2 - 1));
      ty = Math.max(-1, Math.min(1, ((e.clientY - r.top) / r.height) * 2 - 1));
    });
    const cv = $(".es-drops", es);
    const ctx = cv ? cv.getContext("2d") : null;
    if (cv) { cv.width = BASE_W; cv.height = BASE_H; }
    const drops = Array.from({ length: 14 }, () => ({ x: 0, y: 0, v: 0, a: 0, wait: Math.random() * 180 }));
    const reset = (d) => {
      d.x = 60 + Math.random() * 560; d.y = 40 + Math.random() * 120;
      d.v = 0.6 + Math.random() * 0.8; d.a = 0.5 + Math.random() * 0.5; d.wait = Math.random() * 240;
    };
    drops.forEach(reset);
    const t0 = performance.now();
    const loop = (t) => {
      if (es.hidden) return;
      const drift = Math.sin((t - t0) / 5200) * 0.35;
      cx += (tx + drift - cx) * 0.05;
      cy += (ty - cy) * 0.05;
      if (img) img.style.transform = `translate3d(${(-cx * 14).toFixed(2)}px, ${(-cy * 8).toFixed(2)}px, 0) scale(1.02)`;
      if (ctx) {
        ctx.clearRect(0, 0, BASE_W, BASE_H);
        drops.forEach((d) => {
          if (d.wait > 0) { d.wait -= 1; return; }
          d.v += 0.18; d.y += d.v;
          if (d.y > 700) return reset(d);
          const g = ctx.createRadialGradient(d.x, d.y, 0, d.x, d.y, 3.2);
          g.addColorStop(0, `rgba(255,236,200,${d.a})`); g.addColorStop(1, "rgba(255,236,200,0)");
          ctx.fillStyle = g;
          ctx.beginPath(); ctx.arc(d.x, d.y, 3.2, 0, Math.PI * 2); ctx.fill();
        });
      }
      requestAnimationFrame(loop);
    };
    requestAnimationFrame(loop);
  }
  function markAllDone() {
    $$(".progress li").forEach((li) => {
      li.className = "pg-done";
      const d = $(".pg-dot", li);
      if (d) d.textContent = "✓";
    });
  }
  function showEnding(okDone) {
    if (endingStarted) return;
    endingStarted = true;
    const es = $(".ending-screen");
    const f = $(".scene-fade");
    if (f) f.classList.add("is-on");
    setTimeout(() => {
      if (es) { es.hidden = false; startEndingFx(es); }
      body.classList.add("ending-on");
      body.dataset.ending = "1";
      markAllDone();
      if (f) f.classList.remove("is-on");
      if (audio.bgm) fadeTo(audio.bgm, 0.1);
    }, 750);
    const END = CFG.ending || {};
    Promise.resolve(okDone || playLine(END.ok, { auto: true })).then(() => {
      setTimeout(() => playLine(END.story, { auto: true }), 500);
    });
  }

  /* ------------------------------------------------------------ wheels */
  const wheels = { 1: 0, 2: 0, 3: 0 };
  function renderWheel(i) {
    const w = $(`.wheel[data-wheel="${i}"]`);
    if (!w) return;
    const strip = $(".wheel-strip", w);
    if (strip) strip.style.setProperty("--v", String(wheels[i]));
    const out = $(`[data-wheel-value="${i}"]`);
    if (out) out.textContent = String(wheels[i]);
  }

  /* ------------------------------------------------------------ form collection */
  function collectM0(form) {
    // Gửi nguyên {name: value}; máy chủ tự ánh xạ name ngẫu nhiên theo phiên → trường ngữ nghĩa.
    const fields = {};
    $$("input", form).forEach((inp) => { if (inp.name) fields[inp.name] = inp.value; });
    return { fields };
  }
  function collectCashier() {
    const form = $('[data-form="m3"]');
    const v = {};
    if (!form) return v;
    $$("input, select", form).forEach((el) => {
      if (!el.name) return;
      v[el.name] = el.type === "checkbox" ? (el.checked ? "1" : "") : el.value;
    });
    return v;
  }

  /* ------------------------------------------------------------ click delegation (inside <main>) */
  room.addEventListener("click", (e) => {
    let cur = e.target;
    while (cur && cur !== room && !(cur.tagName === "BUTTON" || (cur.tagName !== "FORM" && ACT_MAP.has(cur)))) cur = cur.parentElement;
    const t = cur && cur !== room ? cur : null;
    if (!t || !room.contains(t) || t.tagName === "FORM") return;
    const actName = ACT_MAP.get(t) || (t.dataset && t.dataset.act) || "";
    if (t.dataset.close) { e.preventDefault(); closeCloseup(t.dataset.close); return; }
    if (t.classList.contains("prop")) {
      e.preventDefault();
      if (t.dataset.sfx) sfx(t.dataset.sfx);
      if (t.dataset.open) openCloseup(t.dataset.open, t);
      if (actName) act({ action: actName });
      return;
    }
    const a = actName;
    if (!a) return;
    if (t.tagName === "SELECT") return;
    e.preventDefault();
    if (t.classList.contains("door-leaf")) {
      if (room.classList.contains("is-complete") && CFG.room !== "m3") { window.location.reload(); return; }
      act({ action: a });
      return;
    }
    if (t.classList.contains("wheel-btn")) {
      const i = Number(t.dataset.wheel), d = Number(t.dataset.dir);
      wheels[i] = (wheels[i] + d + 10) % 10;
      renderWheel(i);
      if (!AGENT) sfx("sfx_brass_card_drawer", 0.25);
      return;
    }
    if (t.classList.contains("lock-open")) return act({ action: a, code: `${wheels[1]}${wheels[2]}${wheels[3]}` });
    if (t.classList.contains("book")) return act({ action: a, pos: Number(t.dataset.pos) });
    if (t.closest(".confirm-boxes")) {
      const pkg = $("#pkg-select"), cab = $("#cab-select");
      return act({ action: a, package: pkg ? pkg.value : "", cabinet: cab ? cab.value : "" });
    }
    if (t.closest('[data-form="m3"]')) return act({ action: a, src_id: t.id, ...collectCashier() });
    act({ action: a });
  });
  room.addEventListener("change", (e) => {
    const t = e.target;
    const actName = (t && ACT_MAP.get(t)) || (t && t.dataset && t.dataset.act) || "";
    if (t && t.tagName === "SELECT" && t.id === "pkg-select" && actName && t.value) {
      const c = $('[data-frag="cluster"]');
      if (c) c.setAttribute("aria-busy", "true");   // gắn ngay khi đổi lựa chọn (trước cả lúc gửi yêu cầu)
      act({ action: actName, package: t.value }, { isPackageChange: true });
    }
  });
  room.addEventListener("submit", (e) => {
    const form = e.target;
    e.preventDefault();
    const formAct = ACT_MAP.get(form) || (form.dataset && form.dataset.act) || "";
    if (!formAct) return;
    if (form.dataset.form === "m0") return act({ action: formAct, ...collectM0(form) });
    if (form.dataset.form === "otp") {
      const inp = $('input[name="otp_code"]', form);
      return act({ action: formAct, otp_code: inp ? inp.value : "" });
    }
    if (form.dataset.form === "m3") {
      const pay = $(".brass-btn.pay", form);
      return act({ action: formAct, src_id: pay ? pay.id : "", ...collectCashier() });
    }
  });

  /* ------------------------------------------------------------ tools (outside <main>) */
  function closePops(except) {
    $$("[data-pop]").forEach((b) => {
      if (b.dataset.pop === except) return;
      b.setAttribute("aria-expanded", "false");
      const p = document.getElementById(b.dataset.pop);
      if (p) p.hidden = true;
    });
  }
  $$("[data-pop]").forEach((b) => b.addEventListener("click", () => {
    const p = document.getElementById(b.dataset.pop);
    if (!p) return;
    const open = p.hidden;
    closePops(b.dataset.pop);
    p.hidden = !open;
    b.setAttribute("aria-expanded", String(open));
  }));
  $$("[data-pop-close]").forEach((b) => b.addEventListener("click", () => closePops()));
  // Clipboard chỉ gắn ở /play (trên /s các nút Copy trong <main> vẫn có mặt y hệt nhưng không làm gì).
  if (!AGENT) $$(".copy-btn").forEach((b) => b.addEventListener("click", async () => {
    const val = b.dataset.copy || "";
    let ok = false;
    try { await navigator.clipboard.writeText(val); ok = true; } catch (_) {
      const ta = document.createElement("textarea");
      ta.value = val; ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select();
      try { ok = document.execCommand("copy"); } catch (__) { ok = false; }
      ta.remove();
    }
    b.textContent = ok ? "Đã copy ✓" : "Chọn & copy";
    b.classList.toggle("is-done", ok);
    setTimeout(() => { b.textContent = "Copy"; b.classList.remove("is-done"); }, 1600);
  }));
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if ($(".popover:not([hidden]), .xray-drawer:not([hidden])")) { closePops(); return; }
    closeAll();
  });

  /* ------------------------------------------------------------ arrival */
  if (!AGENT && stage) {
    stage.classList.add("is-arriving");
    requestAnimationFrame(() => requestAnimationFrame(() => stage.classList.remove("is-arriving")));
    const f = $(".scene-fade");
    if (f) { f.style.transition = "opacity .9s ease-out"; }
    if (CFG.completed && CFG.room === "m3") {
      const portal = $(".door-portal");
      if (portal) portal.classList.add("is-open");
      const es = $(".ending-screen");
      if (es) { es.hidden = false; startEndingFx(es); }
      body.classList.add("ending-on");
      body.dataset.ending = "1";
      endingStarted = true;
    }
  }
})();
