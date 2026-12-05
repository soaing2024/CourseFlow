/*!
 * Lumo runtime — injected into every document before page scripts run.
 *
 * No dependencies, no build step. Everything hangs off one global:
 *
 *   lumo.call(fn, ...args)     call a Python function, returns a Promise
 *   lumo.state.count           reactive state mirrored to Python
 *   lumo.on('event', fn)       listen for events pushed from Python
 *   lumo.go('/route')          route transition (native View Transitions)
 *   lumo.toast('已保存')        transient notification
 *   lumo.anim(el, kf, opts)    Web Animations wrapper
 *   lumo.$ / lumo.$$           querySelector / querySelectorAll
 */
(function () {
  "use strict";
  if (window.lumo) return;

  var CFG = window.__LUMO_CONFIG__ || {};
  var bridge = window.chrome && window.chrome.webview;
  var seq = 0;
  var pending = new Map();

  /* The runtime is injected at document-creation time, when <head> may not
     exist yet.  Retry on a zero timer until the root element shows up. */
  function ensureStyle() {
    if (!CFG.css) return;
    var existing = document.querySelector("style[data-lumo]");
    if (existing) return;
    var root = document.head || document.documentElement;
    if (!root) { setTimeout(ensureStyle, 0); return; }
    var style = document.createElement("style");
    style.setAttribute("data-lumo", "");
    style.textContent = CFG.css;
    root.appendChild(style);
  }
  ensureStyle();

  /* ------------------------------------------------------------ transport */
  function send(obj) {
    if (!bridge) return;
    try { bridge.postMessage(JSON.stringify(obj)); } catch (e) { /* teardown */ }
  }

  function call(fn) {
    var args = Array.prototype.slice.call(arguments, 1);
    return new Promise(function (resolve, reject) {
      if (!bridge) { reject(new Error("lumo: 没有 WebView2 桥接")); return; }
      var id = ++seq;
      pending.set(id, { resolve: resolve, reject: reject, fn: fn });
      send({ t: "call", id: id, fn: fn, args: args });
    });
  }

  /* --------------------------------------------------------------- state */
  var stateTarget = Object.create(null);
  var watchers = new Map(); // key -> Set(fn)

  function notify(key) {
    var set = watchers.get(key);
    if (set) {
      set.forEach(function (fn) {
        try { fn(stateTarget[key], key); } catch (e) { console.error(e); }
      });
    }
    // Always refresh the DOM: a binding without a watcher is the common case.
    applyBindings(key);
  }

  var state = new Proxy(stateTarget, {
    get: function (t, k) { return typeof k === "string" ? t[k] : undefined; },
    set: function (t, k, v) {
      if (typeof k !== "string") return true;
      if (Object.is(t[k], v)) return true;
      t[k] = v;
      var payload = {}; payload[k] = v;
      send({ t: "state", set: payload });
      notify(k);
      return true;
    },
    has: function (t, k) { return k in t; },
    deleteProperty: function (t, k) { delete t[k]; return true; },
    ownKeys: function (t) { return Reflect.ownKeys(t); },
    getOwnPropertyDescriptor: function (t, k) {
      return { value: t[k], writable: true, enumerable: true, configurable: true };
    }
  });

  function applyState(changes) {
    if (!changes) return;
    Object.keys(changes).forEach(function (key) {
      if (!Object.is(stateTarget[key], changes[key])) {
        stateTarget[key] = changes[key];
        notify(key);
      }
    });
  }

  function watch(key, fn) {
    if (!watchers.has(key)) watchers.set(key, new Set());
    watchers.get(key).add(fn);
    fn(stateTarget[key], key);
    return function () { watchers.get(key).delete(fn); };
  }

  /* ------------------------------------------------------------ dom sync */
  function applyBindings(onlyKey) {
    var nodes = document.querySelectorAll("[data-bind],[data-model],[data-class],[data-slot-text]");
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      var slotKey = el.getAttribute("data-slot-text");
      var key = slotKey || el.getAttribute("data-bind") || el.getAttribute("data-model") || el.getAttribute("data-class");
      if (onlyKey && key !== onlyKey) continue;
      var value = stateTarget[key];
      if (slotKey) {
        setSlotText(el, value);
        continue;
      }
      if (el.hasAttribute("data-class")) {
        var on = el.getAttribute("data-class-on") || "is-on";
        el.classList.toggle(on, !!value);
        continue;
      }
      if (el.hasAttribute("data-model")) {
        if (el.type === "checkbox") el.checked = !!value;
        else if (document.activeElement !== el) el.value = value == null ? "" : value;
        continue;
      }
      var fmt = el.getAttribute("data-format");
      var text = value == null ? "" : String(value);
      if (fmt === "number") text = Number(value).toLocaleString();
      if (fmt === "json") text = JSON.stringify(value, null, 2);
      if (fmt === "time") text = new Date(value).toLocaleTimeString();
      el.textContent = text;
    }
  }

  function wireModels() {
    document.addEventListener("input", function (ev) {
      var el = ev.target;
      if (!el || !el.hasAttribute || !el.hasAttribute("data-model")) return;
      var key = el.getAttribute("data-model");
      state[key] = el.type === "checkbox" ? el.checked : el.value;
    }, true);
  }

  /* Python-rendered elements carry data-lumo-id + data-lumo-events. */
  var EVENT_MAP = ["click", "dblclick", "input", "change", "submit", "keydown", "keyup",
    "focus", "blur", "pointerdown", "pointerup", "wheel", "contextmenu", "mouseenter", "mouseleave"];

  function wireServerEvents() {
    EVENT_MAP.forEach(function (type) {
      document.addEventListener(type, function (ev) {
        var el = ev.target;
        while (el && el.getAttribute) {
          var uid = el.getAttribute("data-lumo-id");
          if (uid) {
            var listed = (el.getAttribute("data-lumo-events") || "").split(",");
            if (listed.indexOf(type) >= 0) {
              send({ t: "evt", id: uid, ev: type, data: eventData(ev, el) });
              if (type === "submit") ev.preventDefault();
            }
            return;
          }
          el = el.parentElement;
        }
      }, type === "focus" || type === "blur" ? true : false);
    });
  }

  function eventData(ev, el) {
    var data = {
      type: ev.type,
      value: el && "value" in el ? el.value : undefined,
      checked: el && "checked" in el ? el.checked : undefined,
      key: ev.key,
      id: el && el.id ? el.id : undefined
    };
    if (el && el.hasAttribute("data-value")) {
      try { data.value = JSON.parse(el.getAttribute("data-value")); } catch (e) { /* plain */ }
    }
    return data;
  }

  /* ---------------------------------------------------------------- motion */
  var EASE = {
    out: "cubic-bezier(.22,1,.36,1)",
    inOut: "cubic-bezier(.65,0,.35,1)",
    spring: "cubic-bezier(.34,1.56,.64,1)"
  };
  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)");

  function anim(el, keyframes, opts) {
    if (!el) return { finished: Promise.resolve(), cancel: function () {} };
    opts = opts || {};
    if (reduced.matches) {
      Object.assign(el.style, keyframes[keyframes.length - 1] || {});
      return { finished: Promise.resolve(), cancel: function () {} };
    }
    return el.animate(keyframes, {
      duration: opts.duration || 260,
      easing: opts.easing || EASE.out,
      delay: opts.delay || 0,
      fill: opts.fill || "both",
      iterations: opts.iterations || 1,
      direction: opts.direction
    });
  }

  function enter(el, opts) {
    opts = opts || {};
    var dy = opts.y == null ? 8 : opts.y;
    return anim(el, [
      { opacity: 0, transform: "translate3d(0," + dy + "px,0) scale(" + (opts.scale || 1) + ")" },
      { opacity: 1, transform: "translate3d(0,0,0) scale(1)" }
    ], opts);
  }

  function stagger(selector, opts) {
    opts = opts || {};
    var items = typeof selector === "string" ? document.querySelectorAll(selector) : selector;
    Array.prototype.forEach.call(items, function (el, i) {
      enter(el, Object.assign({}, opts, { delay: (opts.step || 34) * i, duration: opts.duration || 320 }));
    });
  }

  /* Auto-animate anything marked [data-enter]. */
  function autoEnter() {
    document.querySelectorAll("[data-enter]").forEach(function (el, i) {
      var step = parseInt(el.getAttribute("data-enter-step") || "0", 10);
      enter(el, { delay: step * i, duration: 380 });
    });
  }

  /* ---------------------------------------------------------------- slot text
     Ported from Arc UI's SlotText (MIT).  One reel per character: digits count
     through the wheel in the direction the number moved, letters shuffle
     through the alphabet, and reels land one after another from left to right.
     Reimplemented on the Web Animations API -- no React, no motion package. */
  var SLOT_LANDING = "cubic-bezier(.12,.8,.16,1)";
  var SLOT_CELL = 1.6;
  var SLOT_DIGITS = "0123456789";
  var SLOT_LOWER = "abcdefghijklmnopqrstuvwxyz";
  var SLOT_UPPER = SLOT_LOWER.toUpperCase();
  var slotRoots = new WeakMap();

  function slotCharSet(ch) {
    if (!ch) return null;
    if (SLOT_DIGITS.indexOf(ch) >= 0) return SLOT_DIGITS;
    if (SLOT_LOWER.indexOf(ch) >= 0) return SLOT_LOWER;
    if (SLOT_UPPER.indexOf(ch) >= 0) return SLOT_UPPER;
    return null;
  }

  /* Deterministic shuffle, so the same change always spins the same letters. */
  function slotSeeded(seed) {
    var s = (seed >>> 0) || 1;
    return function () {
      s = (s * 1664525 + 1013904223) >>> 0;
      return s / 4294967296;
    };
  }

  function slotStrip(from, to, spins, rising, seed) {
    if (from === to) return [to];
    var set = slotCharSet(to);
    if (!set) return [from, to];
    if (set === SLOT_DIGITS && slotCharSet(from) === SLOT_DIGITS) {
      var a = Number(from);
      var b = Number(to);
      var steps = spins * 10 + (rising ? (b - a + 10) % 10 : (a - b + 10) % 10);
      var out = [];
      for (var i = 0; i <= steps; i++) out.push(String((a + (rising ? i : -i) + 100) % 10));
      return out;
    }
    var rnd = slotSeeded(seed);
    var count = Math.max(2, spins * 5 + 2);
    var cells = [from];
    for (var j = 0; j < count; j++) cells.push(set[Math.floor(rnd() * set.length)]);
    cells.push(to);
    return cells;
  }

  /* Internal nodes use custom tag names on purpose: app CSS like
     ``.card span { font-size: 11px }`` must not leak into the reels and shrink
     the glyphs (that bug made every sizer measure the wrong width). */
  function slotRoot(el) {
    el.classList.add("lumo-slot-text");
    var sr = document.createElement("lumo-sr");
    sr.className = "lumo-slot-sr";
    var reels = document.createElement("lumo-reels");
    reels.className = "lumo-slot-reels";
    reels.setAttribute("aria-hidden", "true");
    el.textContent = "";
    el.appendChild(sr);
    el.appendChild(reels);
    return { sr: sr, reels: reels, byKey: new Map(), text: null, value: undefined };
  }

  function slotMakeReel() {
    var slot = document.createElement("lumo-reel");
    slot.className = "lumo-slot";
    slot.style.width = "0px";
    var sizer = document.createElement("lumo-sizer");
    sizer.className = "lumo-slot-sizer";
    var win = document.createElement("lumo-window");
    win.className = "lumo-slot-window";
    var strip = document.createElement("lumo-strip");
    strip.className = "lumo-slot-strip";
    win.appendChild(strip);
    slot.appendChild(sizer);
    slot.appendChild(win);
    return { el: slot, sizer: sizer, strip: strip, char: "", cells: [], anim: null, widthAnim: null, settled: true };
  }

  function slotPaint(reel, cells) {
    var frag = document.createDocumentFragment();
    for (var i = 0; i < cells.length; i++) {
      var cell = document.createElement("lumo-cell");
      cell.className = "lumo-slot-cell";
      cell.textContent = cells[i] === " " ? "\u00a0" : cells[i];
      frag.appendChild(cell);
    }
    reel.strip.textContent = "";
    reel.strip.appendChild(frag);
    reel.cells = cells;
  }

  function slotTranslate(reel) {
    var value = getComputedStyle(reel.strip).transform;
    if (!value || value === "none") return 0;
    try {
      return new DOMMatrixReadOnly(value).m42;
    } catch (e) {
      return 0;
    }
  }

  function slotMeasure(reel, ch, em) {
    reel.sizer.textContent = ch === " " ? "\u00a0" : ch;
    var width = reel.sizer.getBoundingClientRect().width;
    return width > 0 ? width : em * 0.6;
  }

  function slotSizeTo(reel, ch, em, seconds, running) {
    var target = slotMeasure(reel, ch, em);
    var current = reel.el.getBoundingClientRect().width;
    if (!current && reel.el.style.width === "0px") current = 0;
    if (reel.widthAnim) {
      try { reel.widthAnim.cancel(); } catch (e) { /* gone */ }
      reel.widthAnim = null;
    }
    if (Math.abs(current - target) < 0.4) {
      reel.el.style.width = target + "px";
      return;
    }
    var anim = reel.el.animate(
      [{ width: current + "px" }, { width: target + "px" }],
      { duration: Math.max(90, seconds * 1000), easing: "cubic-bezier(.2,.8,.25,1)", fill: "both" }
    );
    reel.widthAnim = anim;
    var done = anim.finished.then(function () {
      reel.el.style.width = target + "px";
      try { anim.cancel(); } catch (e) { /* gone */ }
    }).catch(function () {});
    if (running) running.push(done);
  }

  function slotSpin(reel, ch, order, opts, rising, entering, em, running) {
    var reduced = opts.reduced;
    var from = reel.char;
    var cells;
    var startOffset = 0;

    if (reduced) {
      cells = [ch];
    } else {
      if (!entering && reel.anim && !reel.settled && reel.cells.length) {
        /* Interrupted mid-spin: resume from the cell that is on screen now so
           nothing jumps, keeping the sub-cell offset. */
        var offset = -slotTranslate(reel) / (em * SLOT_CELL);
        var index = Math.max(0, Math.min(reel.cells.length - 1, Math.round(offset)));
        from = reel.cells[index] || from;
        startOffset = offset - index;
      }
      cells = slotStrip(entering ? "" : from, ch, opts.spins, rising,
        (ch.charCodeAt(0) || 65) * 31 + order * 7 + 11);
    }

    slotPaint(reel, cells);
    reel.char = ch;
    reel.settled = false;
    var last = cells.length - 1;
    var time = opts.duration + order * opts.stagger;

    if (reel.anim) {
      try { reel.anim.cancel(); } catch (e) { /* gone */ }
      reel.anim = null;
    }

    if (reduced || last === 0) {
      reel.strip.style.transform = "translate3d(0," + (-last * em * SLOT_CELL) + "px,0)";
      reel.strip.style.filter = "none";
      reel.settled = true;
      slotSizeTo(reel, ch, em, 0.25, running);
      return;
    }

    var y0 = -startOffset * em * SLOT_CELL;
    var y1 = -last * em * SLOT_CELL;
    var yMid = y0 + (y1 - y0) * 0.55;
    var anim = reel.strip.animate([
      { transform: "translate3d(0," + y0 + "px,0)", filter: "blur(2.2px)" },
      { transform: "translate3d(0," + yMid + "px,0)", filter: "blur(.7px)", offset: 0.55 },
      { transform: "translate3d(0," + y1 + "px,0)", filter: "blur(0)" }
    ], { duration: Math.max(140, time * 1000), easing: SLOT_LANDING, fill: "both" });
    reel.anim = anim;
    var done = anim.finished.then(function () {
      reel.strip.style.transform = "translate3d(0," + y1 + "px,0)";
      reel.strip.style.filter = "none";
      reel.settled = true;
      try { anim.cancel(); } catch (e) { /* gone */ }
    }).catch(function () {});
    if (running) running.push(done);
    slotSizeTo(reel, ch, em, Math.min(time, 0.6), running);
  }

  function slotDrop(reel) {
    var width = reel.el.getBoundingClientRect().width || 0;
    var anim = reel.el.animate(
      [{ width: width + "px", opacity: 1 }, { width: "0px", opacity: 0 }],
      { duration: 300, easing: "cubic-bezier(.2,.8,.25,1)", fill: "both" }
    );
    anim.finished.then(function () { reel.el.remove(); }).catch(function () { reel.el.remove(); });
  }

  function slotOptions(el, user) {
    var opts = user || {};
    var read = function (name, fallback) {
      var raw = el && el.getAttribute ? el.getAttribute("data-slot-" + name) : null;
      return raw === null || raw === undefined || raw === "" ? fallback : raw;
    };
    var num = function (v, fallback) {
      var n = parseFloat(v);
      return isFinite(n) ? n : fallback;
    };
    return {
      duration: num(opts.duration !== undefined ? opts.duration : read("duration", 0.9), 0.9),
      stagger: num(opts.stagger !== undefined ? opts.stagger : read("stagger", 0.07), 0.07),
      spins: num(opts.spins !== undefined ? opts.spins : read("spins", 1), 1),
      align: opts.align || read("align", ""),
      format: opts.format || read("format", ""),
      announce: opts.announce !== undefined ? opts.announce : read("announce", "") !== "",
      reduced: reduced.matches
    };
  }

  function slotFormatValue(value, opts) {
    if (typeof value === "number") {
      if (typeof opts.format === "function") return String(opts.format(value));
      return value.toLocaleString("en-US");
    }
    return value === null || value === undefined ? "" : String(value);
  }

  function setSlotText(el, value, userOpts) {
    if (!el) return Promise.resolve();
    var opts = slotOptions(el, userOpts);
    var root = slotRoots.get(el) || (function () {
      var fresh = slotRoot(el);
      slotRoots.set(el, fresh);
      return fresh;
    })();
    var text = slotFormatValue(value, opts);
    if (root.text === text) return Promise.resolve();

    var rising = true;
    if (typeof value === "number" && typeof root.value === "number") rising = value >= root.value;
    root.value = value;
    root.text = text;
    root.sr.textContent = text;
    if (opts.announce) root.sr.setAttribute("aria-live", "polite");

    var chars = Array.from(text);
    var fromEnd = (opts.align || (typeof value === "number" ? "end" : "start")) === "end";
    /* A leading run of symbols (currency sign, plus) is keyed from the start and
       never spins into a digit; the rest is keyed from the aligned end so
       separators keep their own reels when the number grows. */
    var lead = 0;
    if (fromEnd) {
      for (var i = 0; i < chars.length; i++) {
        if (/[\p{L}\p{N}]/u.test(chars[i])) { lead = i; break; }
        lead = chars.length;
      }
    }
    var keyOf = function (index) {
      if (index < lead) return "p" + index;
      return fromEnd ? "e" + (chars.length - 1 - index) : "s" + index;
    };

    var em = parseFloat(getComputedStyle(el).fontSize) || 16;
    var running = [];
    var next = new Map();
    for (var index = 0; index < chars.length; index++) {
      var key = keyOf(index);
      var ch = chars[index];
      var reel = root.byKey.get(key);
      if (!reel) {
        reel = slotMakeReel();
        root.reels.appendChild(reel.el);
        slotSpin(reel, ch, index, opts, rising, true, em, running);
      } else if (reel.char !== ch || !reel.settled) {
        slotSpin(reel, ch, index, opts, rising, false, em, running);
      }
      next.set(key, reel);
    }
    root.byKey.forEach(function (reel, key) {
      if (!next.has(key)) slotDrop(reel);
    });
    root.byKey = next;
    next.forEach(function (reel) { root.reels.appendChild(reel.el); });
    return Promise.all(running).then(function () { });
  }

  /* ---------------------------------------------------------------- router */
  var routeListeners = new Set();

  async function go(route, opts) {
    opts = opts || {};
    if (!route) return;
    var data;
    try { data = await call("$route", route); } catch (e) { console.error(e); return; }
    var host = document.getElementById("lumo-app") || document.body;
    var apply = function () { host.innerHTML = data.html; afterRender(); };
    if (document.startViewTransition && !opts.instant && !reduced.matches) {
      var transition = document.startViewTransition(apply);
      await transition.finished.catch(function () {});
    } else {
      apply();
    }
    window.__lumo_route = route;
    routeListeners.forEach(function (fn) { fn(route); });
  }

  function wireLinks() {
    document.addEventListener("click", function (ev) {
      var a = ev.target && ev.target.closest ? ev.target.closest("[data-route]") : null;
      if (!a) return;
      ev.preventDefault();
      go(a.getAttribute("data-route"));
    });
  }

  /* ----------------------------------------------------------- error overlay
     Errors must never disappear into a console nobody is looking at.  Any
     uncaught JS error and any Python exception escapes into a visible panel. */
  var MAX_ERRORS = 3;
  var pendingErrors = [];

  function showError(where, message, detail, kind) {
    var parent = document.body || document.documentElement;
    if (!parent) {
      pendingErrors.push([where, message, detail, kind]);
      return null;
    }
    var host = document.getElementById("lumo-errors");
    if (!host) {
      host = document.createElement("div");
      host.id = "lumo-errors";
      host.className = "lumo-errors";
      parent.appendChild(host);
    }
    var card = document.createElement("div");
    card.className = "lumo-error " + (kind === "py" ? "lumo-error-py" : "");
    var head = document.createElement("div");
    head.className = "lumo-error-head";
    head.textContent = (kind === "py" ? "Python 异常" : "JavaScript 异常") +
      (where ? " · " + where : "");
    var body = document.createElement("div");
    body.className = "lumo-error-msg";
    body.textContent = message || "";
    card.appendChild(head);
    card.appendChild(body);
    if (detail) {
      var pre = document.createElement("pre");
      pre.className = "lumo-error-trace";
      pre.textContent = detail;
      card.appendChild(pre);
    }
    var actions = document.createElement("div");
    actions.className = "lumo-error-actions";
    var copy = document.createElement("button");
    copy.className = "lumo-btn lumo-btn-sm";
    copy.textContent = "复制";
    copy.addEventListener("click", function () {
      try {
        navigator.clipboard.writeText([where, message, detail].filter(Boolean).join("\n\n"));
      } catch (e) { /* ignore */ }
    });
    var close = document.createElement("button");
    close.className = "lumo-btn lumo-btn-sm lumo-btn-ghost";
    close.textContent = "关闭";
    close.addEventListener("click", function () { card.remove(); });
    actions.appendChild(copy);
    actions.appendChild(close);
    card.appendChild(actions);
    host.appendChild(card);
    while (host.children.length > MAX_ERRORS) host.firstElementChild.remove();
    enter(card, { y: 10, duration: 220 });
    return card;
  }

  function installErrorTraps() {
    window.addEventListener("error", function (ev) {
      var err = ev.error;
      showError("window", (err && err.message) || ev.message || "脚本错误",
        err && err.stack || "", "js");
    });
    window.addEventListener("unhandledrejection", function (ev) {
      var reason = ev.reason;
      showError("promise", (reason && reason.message) || String(reason),
        reason && reason.stack || "", "js");
    });
    // Dropping a file outside a drop zone must not navigate the window away.
    window.addEventListener("dragover", function (e) { e.preventDefault(); });
    window.addEventListener("drop", function (e) {
      if (!e.target || !e.target.closest || !e.target.closest(".lumo-drop")) e.preventDefault();
    });
  }

  /* -------------------------------------------------------------------- drop */
  function readFile(file, mode) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onerror = function () { reject(reader.error || new Error("read failed")); };
      reader.onload = function () { resolve(reader.result); };
      if (mode === "text") reader.readAsText(file);
      else reader.readAsDataURL(file);
    });
  }

  var TEXT_EXT = /\.(txt|md|json|csv|tsv|log|py|js|ts|css|html|htm|xml|yml|yaml|ini|toml)$/i;

  function dropZone(el, handler, opts) {
    if (!el) return function () {};
    opts = opts || {};
    el.classList.add("lumo-drop");
    var hot = function (e) { e.preventDefault(); el.classList.add("lumo-drop-hot"); };
    var cool = function () { el.classList.remove("lumo-drop-hot"); };
    var onDrop = async function (e) {
      e.preventDefault();
      e.stopPropagation();
      cool();
      var list = (e.dataTransfer && e.dataTransfer.files) || [];
      var out = [];
      for (var i = 0; i < list.length; i++) {
        var f = list[i];
        var item = { name: f.name, size: f.size, type: f.type, lastModified: f.lastModified };
        if (opts.read !== false) {
          try {
            var mode = opts.as || ((f.type && f.type.indexOf("text/") === 0) || TEXT_EXT.test(f.name) ? "text" : "base64");
            item.data = await readFile(f, mode);
            item.mode = mode;
          } catch (err) {
            item.error = String(err);
          }
        }
        out.push(item);
      }
      handler(out, e);
    };
    el.addEventListener("dragover", hot);
    el.addEventListener("dragenter", hot);
    el.addEventListener("dragleave", cool);
    el.addEventListener("drop", onDrop);
    return function () {
      el.removeEventListener("dragover", hot);
      el.removeEventListener("dragenter", hot);
      el.removeEventListener("dragleave", cool);
      el.removeEventListener("drop", onDrop);
      el.classList.remove("lumo-drop", "lumo-drop-hot");
    };
  }

  /* ---------------------------------------------------------------- shell ops */
  function pickFile(opts) {
    opts = opts || {};
    return call("$pickFile", opts.filters || null, !!opts.multiple,
      opts.initial || "", opts.title || "打开文件");
  }
  function pickFolder(opts) {
    opts = opts || {};
    return call("$pickFolder", opts.initial || "", opts.title || "选择文件夹");
  }
  function saveFile(opts) {
    opts = opts || {};
    return call("$saveFile", opts.filters || null, opts.defaultName || "",
      opts.initial || "", opts.title || "保存文件");
  }
  var clipboard = {
    read: function () { return call("$clipRead"); },
    write: function (text) { return call("$clipWrite", String(text == null ? "" : text)); }
  };
  /* NOTE: don't call this ``notify`` -- the state layer already owns that name
     and a later function declaration would silently replace it. */
  function notifySystem(title, message) {
    return call("$notify", title || CFG.title || "Lumo", message || "");
  }
  function openWindow(opts) {
    opts = opts || {};
    return call("$newWindow", opts.title || CFG.title, opts.width || 900, opts.height || 640,
      opts.start || null);
  }

  /* Desktop-widget mode: the whole surface drags the window except real
     controls, so a shaped widget can be moved without a title bar. */
  function enableWidgetDrag() {
    document.addEventListener("pointerdown", function (ev) {
      if (ev.button !== 0) return;
      var el = ev.target;
      if (el && el.closest && el.closest(
        "button,a,input,textarea,select,label,[data-no-drag],.lumo-resize,#lumo-titlebar"
      )) return;
      call("$drag");
    });
  }

  /* ---------------------------------------------------------------- titlebar */
  var ICONS = {
    min: '<svg viewBox="0 0 12 12"><path d="M2.5 6h7"/></svg>',
    max: '<svg viewBox="0 0 12 12"><rect x="2.6" y="2.6" width="6.8" height="6.8" rx="1.2"/></svg>',
    restore: '<svg viewBox="0 0 12 12"><rect x="2.2" y="3.4" width="5.6" height="5.6" rx="1"/><path d="M4.4 3.2V2.6a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v4a1 1 0 0 1-1 1h-.6"/></svg>',
    close: '<svg viewBox="0 0 12 12"><path d="M3 3l6 6M9 3l-6 6"/></svg>'
  };

  function buildTitlebar() {
    if (!CFG.titlebar) { document.documentElement.classList.add("lumo-no-titlebar"); return; }
    if (document.getElementById("lumo-titlebar")) return;
    var bar = document.createElement("div");
    bar.id = "lumo-titlebar";
    bar.innerHTML =
      '<div class="lumo-tb-mark"></div>' +
      '<div class="lumo-tb-title">' + (CFG.title || "") + "</div>" +
      '<div class="lumo-tb-actions">' +
      '<button class="lumo-tb-btn" data-act="min" title="最小化">' + ICONS.min + "</button>" +
      '<button class="lumo-tb-btn" data-act="max" title="最大化">' + ICONS.max + "</button>" +
      '<button class="lumo-tb-btn lumo-tb-close" data-act="close" title="关闭">' + ICONS.close + "</button>" +
      "</div>";
    document.body.insertBefore(bar, document.body.firstChild);

    bar.addEventListener("click", function (ev) {
      var btn = ev.target.closest("[data-act]");
      if (!btn) return;
      var act = btn.getAttribute("data-act");
      if (act === "min") call("$minimize");
      else if (act === "max") call("$maximize");
      else if (act === "close") call("$close");
    });

    /* Belt and braces for dragging.
       When WebView2's non-client-region support is active the CSS rule
       `app-region: drag` already hands the click to the window manager and this
       handler never fires.  When it is not, the page gets the pointer event and
       we start the OS move loop ourselves -- same feel, native snap included. */
    var dragging = false;
    bar.addEventListener("pointerdown", function (ev) {
      if (ev.button !== 0 || ev.target.closest("[data-act]")) return;
      if (ev.target.closest("input,textarea,a,select")) return;
      dragging = true;
      call("$drag").catch(function () { dragging = false; });
    });
    window.addEventListener("pointerup", function () { dragging = false; });
    /* Double-click-to-maximise is left to Windows: both paths above end up in a
       native caption drag, whose double-click already restores/maximises. Doing
       it in JS as well would toggle twice. */

    var title = bar.querySelector(".lumo-tb-title");
    lumo.on("title", function (payload) { title.textContent = payload || CFG.title; });
    refreshMaxIcon();
  }

  function refreshMaxIcon() {
    call("$isMaximized").then(function (max) {
      document.documentElement.classList.toggle("lumo-maximized", !!max);
      var btn = document.querySelector('#lumo-titlebar [data-act="max"]');
      if (btn) btn.innerHTML = max ? ICONS.restore : ICONS.max;
    }).catch(function () {});
  }

  function buildResizers() {
    if (!CFG.frameless) return;
    ["n", "s", "w", "e", "nw", "ne", "sw", "se"].forEach(function (edge) {
      var d = document.createElement("div");
      d.className = "lumo-resize";
      d.setAttribute("data-edge", edge);
      d.addEventListener("pointerdown", function (ev) {
        ev.preventDefault();
        call("$resize", edge);
      });
      document.documentElement.appendChild(d);
    });
  }

  /* ---------------------------------------------------------------- toast */
  function toast(message, kind) {
    var host = document.querySelector(".lumo-toasts");
    if (!host) {
      host = document.createElement("div");
      host.className = "lumo-toasts";
      document.body.appendChild(host);
    }
    var el = document.createElement("div");
    el.className = "lumo-toast lumo-toast-" + (kind || "info");
    el.textContent = message;
    host.appendChild(el);
    enter(el, { y: 14, duration: 240 });
    setTimeout(function () {
      anim(el, [{ opacity: 1, transform: "translate3d(0,0,0)" }, { opacity: 0, transform: "translate3d(0,10px,0)" }],
        { duration: 200 }).finished.then(function () { el.remove(); });
    }, 2600);
    return el;
  }

  /* ----------------------------------------------------------------- store */
  var store = {
    get: function (key, fallback) {
      return call("$storeGet", key).then(function (v) { return v == null ? fallback : v; });
    },
    set: function (key, value) { return call("$storeSet", key, value); }
  };

  /* ------------------------------------------------------------ misc utils */
  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }
  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  function debounce(fn, ms) {
    var t; return function () {
      var a = arguments, self = this;
      clearTimeout(t); t = setTimeout(function () { fn.apply(self, a); }, ms || 120);
    };
  }
  function throttle(fn, ms) {
    var last = 0, timer;
    return function () {
      var now = Date.now(), self = this, a = arguments;
      if (now - last >= (ms || 60)) { last = now; fn.apply(self, a); }
      else { clearTimeout(timer); timer = setTimeout(function () { last = Date.now(); fn.apply(self, a); }, ms || 60); }
    };
  }

  /* ----------------------------------------------------------- inbound bus */
  function handleMessage(raw) {
    var msg = raw;
    if (typeof raw === "string") { try { msg = JSON.parse(raw); } catch (e) { return; } }
    if (!msg || typeof msg !== "object") return;
    switch (msg.t) {
      case "result": {
        var p = pending.get(msg.id);
        if (p) { pending.delete(msg.id); p.resolve(msg.value); }
        break;
      }
      case "error": {
        var q = pending.get(msg.id);
        if (q) { pending.delete(msg.id); q.reject(new Error(msg.message || "lumo error")); }
        else console.error("[lumo]", msg.message);
        break;
      }
      case "state": applyState(msg.set); break;
      case "boot": applyState(msg.state); break;
      case "emit": emitLocal(msg.event, msg.payload); break;
      case "pyerror":
        showError(msg.where || "Python", msg.message || "", msg.traceback || "", "py");
        break;
      case "patch": {
        var target = typeof msg.target === "string" ? document.querySelector(msg.target) : null;
        if (target) target.innerHTML = msg.html;
        break;
      }
      case "window":
        if (msg.payload) {
          document.documentElement.classList.toggle("lumo-maximized", !!msg.payload.maximized);
          refreshMaxIcon();
        }
        break;
      case "toast": toast(msg.message, msg.kind); break;
      case "title": {
        var t = document.querySelector("#lumo-titlebar .lumo-tb-title");
        if (t) t.textContent = msg.payload;
        document.title = msg.payload;
        break;
      }
    }
  }

  var localListeners = new Map();
  function emitLocal(event, payload) {
    var set = localListeners.get(event);
    if (set) set.forEach(function (fn) { try { fn(payload); } catch (e) { console.error(e); } });
    window.dispatchEvent(new CustomEvent("lumo:" + event, { detail: payload }));
  }
  /* Outbound emit: fire local listeners *and* tell Python, so @app.on sees it.
     The inbound handler uses emitLocal directly, which is why this cannot loop. */
  function emit(event, payload) {
    send({ t: "emit", event: event, payload: payload === undefined ? null : payload });
    emitLocal(event, payload);
  }
  function on(event, fn) {
    if (!localListeners.has(event)) localListeners.set(event, new Set());
    localListeners.get(event).add(fn);
    return function () { localListeners.get(event).delete(fn); };
  }

  function afterRender() {
    autoEnter();
    applyBindings();
  }

  /* ------------------------------------------------------------ public api */
  var lumo = {
    version: (CFG.version || "0.1.0"),
    config: CFG,
    call: call,
    send: send,
    state: state,
    watch: watch,
    on: on,
    emit: emit,
    emitLocal: emitLocal,
    go: go,
    route: function () { return window.__lumo_route || "/"; },
    anim: anim,
    enter: enter,
    stagger: stagger,
    ease: EASE,
    toast: toast,
    store: store,
    pickFile: pickFile,
    pickFiles: function (opts) {
      return pickFile(Object.assign({}, opts, { multiple: true }));
    },
    pickFolder: pickFolder,
    saveFile: saveFile,
    clipboard: clipboard,
    notify: notifySystem,
    openWindow: openWindow,
    dropZone: dropZone,
    showError: showError,
    slotText: setSlotText,
    $: $,
    $$: $$,
    sleep: sleep,
    debounce: debounce,
    throttle: throttle,
    refresh: function () { applyBindings(); autoEnter(); },
    minimize: function () { return call("$minimize"); },
    maximize: function () { return call("$maximize"); },
    close: function () { return call("$close"); },
    devtools: function () { return call("$devtools"); },
    info: function () { return call("$info"); }
  };
  window.lumo = lumo;

  /* --------------------------------------------------------------- startup */
  if (bridge) bridge.addEventListener("message", function (ev) { handleMessage(ev.data); });
  installErrorTraps();

  function boot() {
    if (window.__lumo_booted__) return;
    window.__lumo_booted__ = true;
    ensureStyle();
    while (pendingErrors.length) {
      showError.apply(null, pendingErrors.shift());
    }
    document.documentElement.classList.add("lumo-host");
    if (CFG.transparent) document.documentElement.classList.add("lumo-transparent");
    if (CFG.theme) document.documentElement.setAttribute("data-theme", CFG.theme);
    var route = (location.hash || "").replace(/^#/, "");
    if (route) window.__lumo_route = route;
    if (document.body) {
      buildTitlebar();
      buildResizers();
      wireModels();
      wireServerEvents();
      wireLinks();
      applyBindings();
      autoEnter();
      if (CFG.widget) enableWidgetDrag();
    }
    send({ t: "ready" });
    if (CFG.dev) {
      window.addEventListener("keydown", function (ev) {
        if (ev.key === "F12") { ev.preventDefault(); call("$devtools"); }
        if (ev.key === "F5" || (ev.ctrlKey && ev.key.toLowerCase() === "r")) {
          ev.preventDefault(); call("$reload");
        }
      });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, { once: true });
  } else {
    setTimeout(boot, 0);
  }
})();
