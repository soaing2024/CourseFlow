/* ============================================================
   课流 · 页面逻辑
   Python 每 400ms 推一次快照：lumo.emit('tick', snapshot)
   ============================================================ */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

/* 元素可能被删掉，绑定前先确认存在 */
const on = (sel, ev, fn) => {
  const el = $(sel);
  if (el) el.addEventListener(ev, fn);
  return el;
};

const TITLES = { home: "概览", console: "主控台", settings: "设置" };
let current = "home";

/* ---------------------------------------------------------------- 路由 */
/* 滑动高亮框：跟随当前页签 */
function moveGlow() {
  const glow = $("#nav-glow");
  const active = $(".nav-item.is-active");
  if (!glow || !active) return;
  glow.style.height = active.offsetHeight + "px";
  glow.style.transform = `translateY(${active.offsetTop}px)`;
  glow.style.opacity = "1";
}

function switchView(name) {
  if (!TITLES[name] || name === current) return;
  current = name;
  $$(".view").forEach(v => v.classList.toggle("is-active", v.id === `view-${name}`));
  $$(".nav-item").forEach(b => b.classList.toggle("is-active", b.dataset.view === name));
  $("#tb-title").textContent = TITLES[name];
  moveGlow();
}

addEventListener("load", moveGlow);
addEventListener("resize", moveGlow);
if (document.fonts && document.fonts.ready) document.fonts.ready.then(moveGlow);
moveGlow();

on("#nav", "click", e => {
  const btn = e.target.closest(".nav-item");
  if (btn) switchView(btn.dataset.view);
});

/* ---------------------------------------------------------------- 动作 */
const call = (fn, ...args) => {
  if (!window.lumo || !lumo.call) return Promise.resolve(null);
  return lumo.call(fn, ...args).catch(err => {
    console.warn(fn, err);
    return null;
  });
};

/* 首页「开始」= 主控台「开始托管」：先启动，再滑到主控台 */
on("#btn-launch", "click", () => {
  const wrap = $("#launch");
  if (wrap.classList.contains("launching")) return;
  wrap.classList.add("launching");
  call("start_all");
  setTimeout(() => {
    wrap.classList.remove("launching");
    switchView("console");
    const view = $("#view-console");
    view.classList.add("slide-in");
    setTimeout(() => view.classList.remove("slide-in"), 520);
  }, 480);
});

/* API Key：输入后点保存（留空保存 = 清除） */
function saveKey() {
  const input = $("#key-input");
  if (!input) return;
  call("set_api_key", input.value.trim());
  input.value = "";
  input.blur();
}
on("#btn-key-save", "click", saveKey);
on("#key-input", "keydown", e => {
  if (e.key === "Enter") saveKey();
});

on("#btn-scan", "click", () => call("scan"));
on("#btn-rebind", "click", () => call("rebind"));
on("#btn-all-start", "click", () => call("start_all"));
on("#btn-all-pause", "click", () => call("pause_all"));
on("#btn-skip", "click", () => call("skip", "A"));

$$("[data-act]").forEach(btn => {
  btn.addEventListener("click", () => call(btn.dataset.act, "A"));
});

$$(".wc").forEach(btn => {
  btn.addEventListener("click", () => {
    const act = btn.dataset.win;
    if (!window.lumo) return;
    if (act === "min") lumo.minimize();
    else if (act === "max") lumo.maximize();
    else if (act === "close") lumo.close();
  });
});

/* ---------------------------------------------------------------- 倍速 */
const speedInput = $("#speed-input");
const clampSpeed = v => Math.min(16, Math.max(1, Number(v) || 2));

function applySpeed(v) {
  const s = clampSpeed(v);
  speedInput.value = String(s);
  $$("#seg-speed button").forEach(b =>
    b.classList.toggle("on", Number(b.dataset.speed) === s));
  call("set_speed", s);
}

on("#seg-speed", "click", e => {
  const b = e.target.closest("button[data-speed]");
  if (b) applySpeed(b.dataset.speed);
});
if (speedInput) {
  speedInput.addEventListener("change", () => applySpeed(speedInput.value));
  speedInput.addEventListener("keydown", e => {
    if (e.key === "Enter") applySpeed(speedInput.value);
  });
}

/* ---------------------------------------------------------------- 开关 */
const bindSwitch = (id, fn) => {
  const el = $(id);
  if (!el) return;
  el.addEventListener("click", () => {
    const next = el.getAttribute("aria-pressed") !== "true";
    el.setAttribute("aria-pressed", String(next));
    fn(next);
  });
};
bindSwitch("#sw-mute", on => call("set_mute", on));
bindSwitch("#sw-auto", safe => call("set_auto", !safe));     // 开关 = 安全模式
bindSwitch("#sw-anim", on => {
  document.documentElement.classList.toggle("no-anim", !on);
  call("set_anim", on);
});

/* ---------------------------------------------------------------- 节奏滑块 */
const SLIDERS = [
  ["poll", "v-poll", v => v.toFixed(1) + "s"],
  ["cooldown", "v-cooldown", v => v.toFixed(1) + "s"],
  ["stall", "v-stall", v => Math.round(v) + "s"],
  ["load", "v-load", v => Math.round(v) + "s"],
  ["unsupported", "v-unsupported", v => Math.round(v) + "s"],
];
SLIDERS.forEach(([key, label, fmt]) => {
  const input = $(`#p-${key}`);
  if (!input) return;
  input.addEventListener("input", () => {
    const lab = $(`#${label}`);
    if (lab) lab.textContent = fmt(Number(input.value));
  });
  input.addEventListener("change", () => call("set_param", key, Number(input.value)));
});

/* 亮暗：从点击处圆形扩散切换（View Transition，不支持就直切） */
function applyTheme(next) {
  document.documentElement.classList.toggle("light", next === "light");
  $$("#seg-theme button").forEach(x => x.classList.toggle("on", x.dataset.theme === next));
}

on("#seg-theme", "click", e => {
  const btn = e.target.closest("button[data-theme]");
  if (!btn) return;
  const next = btn.dataset.theme;
  const quiet = document.documentElement.classList.contains("no-anim");
  call("set_theme", next);

  if (!document.startViewTransition || quiet) { applyTheme(next); return; }

  const r = btn.getBoundingClientRect();
  const cx = r.left + r.width / 2;
  const cy = r.top + r.height / 2;
  const radius = Math.hypot(Math.max(cx, innerWidth - cx), Math.max(cy, innerHeight - cy));
  const vt = document.startViewTransition(() => applyTheme(next));
  vt.ready
    .then(() => {
      document.documentElement.animate(
        { clipPath: [`circle(0px at ${cx}px ${cy}px)`, `circle(${radius}px at ${cx}px ${cy}px)`] },
        { duration: 480, easing: "cubic-bezier(.4,0,.2,1)",
          pseudoElement: "::view-transition-new(root)" }
      );
    })
    .catch(() => {});
});

/* ---------------------------------------------------------------- 渲染 */
const esc = s => String(s).replace(/[&<>]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
const fmtTime = (t, d) => {
  const f = n => `${Math.floor(n / 60)}:${String(Math.floor(n % 60)).padStart(2, "0")}`;
  return d > 0 ? `${f(t)} / ${f(d)}` : "0:00 / 0:00";
};

function renderLane(lane) {
  const k = lane.key;
  const set = (sel, val) => { const el = $(sel); if (el) el.textContent = val; };
  set(`[data-state="${k}"]`, lane.state || "待机");
  const dot = $(`[data-dot="${k}"]`);
  if (dot) dot.classList.toggle("on", !!lane.alive);
  const pill = $(`[data-pill="${k}"]`);
  if (pill) {
    pill.textContent = lane.alive ? "运行中" : "空闲";
    pill.classList.toggle("on", !!lane.alive);
  }
  const pill2 = $(`[data-pill2="${k}"]`);
  if (pill2) {
    pill2.textContent = lane.alive ? (lane.state || "运行中") : "空闲";
    pill2.classList.toggle("on", !!lane.alive);
  }
  set(`[data-sub="${k}"]`, lane.msg || "未绑定");
  const meta = $(`[data-meta="${k}"]`);
  if (meta) {
    meta.innerHTML =
      `章节 <b>${lane.chapter || "—"}</b> · 已跳 <b>${lane.stats.next}</b>` +
      ` · 弹题 <b>${lane.stats.quiz}</b> · 测验 <b>${lane.stats.exam}</b>`;
  }
  const pct = lane.d > 0 ? Math.min(100, (lane.t / lane.d) * 100) : 0;
  const bar = $(`[data-bar="${k}"]`);
  if (bar) bar.style.width = pct.toFixed(1) + "%";
  set(`[data-time="${k}"]`, fmtTime(lane.t, lane.d));

  const box = $(`[data-log="${k}"]`);
  if (!box) return;
  const html = (lane.log || []).slice().reverse().map(([ts, text]) => {
    const kind = /下一节|提交/.test(text) ? "ok"
      : /⚠|失败|出错/.test(text) ? "warn"
      : /AI|测验|题目/.test(text) ? "ai"
      : /播放/.test(text) ? "run" : "dim";
    return `<div class="lg ${kind}"><span class="t">${ts}</span><span class="m">${esc(text)}</span></div>`;
  }).join("") || '<div class="lg dim"><span class="m">等待日志…</span></div>';
  if (box.dataset.sig !== html) {
    box.dataset.sig = html;
    box.innerHTML = html;
  }
}

function renderSettings(snap) {
  const s = snap.settings || {};

  document.documentElement.classList.toggle("light", s.theme === "light");
  $$("#seg-theme button").forEach(b =>
    b.classList.toggle("on", b.dataset.theme === (s.theme || "dark")));

  if (s.anim !== undefined) {
    document.documentElement.classList.toggle("no-anim", !s.anim);
    const sw = $("#sw-anim");
    if (sw) sw.setAttribute("aria-pressed", String(!!s.anim));
  }
  if (s.params) {
    SLIDERS.forEach(([key, label, fmt]) => {
      const v = s.params[key];
      if (v === undefined) return;
      const input = $(`#p-${key}`);
      if (input && document.activeElement !== input) input.value = v;
      const lab = $(`#${label}`);
      if (lab) lab.textContent = fmt(Number(v));
    });
  }
  if (s.speed !== undefined) {
    if (speedInput && document.activeElement !== speedInput) speedInput.value = String(s.speed);
    $$("#seg-speed button").forEach(b =>
      b.classList.toggle("on", Number(b.dataset.speed) === Number(s.speed)));
  }
  const mute = $("#sw-mute");
  if (mute) mute.setAttribute("aria-pressed", String(!!s.mute));
  const auto = $("#sw-auto");
  if (auto) auto.setAttribute("aria-pressed", String(!s.auto));

  const keyState = $("#key-state");
  if (keyState) {
    keyState.textContent = s.keySet ? ("已配置 " + (s.keyHint || "")) : "未配置";
    keyState.style.color = s.keySet ? "" : "";
  }

  const kv = { "set-model": s.model, "set-route": s.route, "set-slice": s.slice };
  Object.entries(kv).forEach(([id, val]) => {
    const el = document.getElementById(id);
    if (el && val) el.textContent = val;
  });
}

function render(snap) {
  const lanes = snap.lanes || [];
  lanes.forEach(renderLane);
  const lane = lanes[0] || {};

  const alive = !!lane.alive;
  $("#side-dot").classList.toggle("on", alive);
  $("#side-state").textContent = alive ? (lane.state || "运行中") : "空闲";
  $("#side-sub").textContent = lane.msg || (snap.pages ? "已绑定课程页" : "尚未连接");
  $("#nav-badge").textContent = alive ? "●" : "·";
  $("#chip-pages").textContent = snap.pages ?? 0;
  $("#chip-uptime").textContent = snap.uptime || "00:00";

  renderSettings(snap);
}

/* ---------------------------------------------------------------- 订阅 */
if (window.lumo) {
  lumo.on("tick", render);
  lumo.call("hello").then(d => d && render(d));
}
