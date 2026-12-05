# -*- coding: utf-8 -*-
"""
shuake_web.py —— 浏览器 DOM 版网课托管（不再依赖截图和坐标）

原理：
    用 CDP（web_agent.py）读超星播放页的 DOM：
        外层 #iframe → 内层 iframe.ans-insertvideo-online → <video>
    video.ended / currentTime / paused / readyState 就是真相，
    点“下一节”点 #prevNextFocusNext，点“播放”点 .vjs-big-play-button。

    章节测验：题干文字被超星用自定义字体替换成了乱码，DOM 里读不出真内容，
    所以改成「整页长截图 → 视觉模型读题 → 按选项字母点击 → 提交」。
    选项字母（span[data]）是明文，用来定位要点的元素。

用法：
    python web_agent.py --start "<课程URL>"     # 先起带调试端口的 Edge 并登录
    python shuake_web.py                       # 再跑本脚本，按 Q 开始
    python shuake_web.py --shot out.png        # 只截一张整页试卷图
"""

import ctypes
import json
import base64
import math
import queue
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

try:                       # 打包版（PyInstaller 会剔除 tkinter）只保留 Bot/Advisor
    import tkinter as tk
except Exception:          # pragma: no cover
    tk = None

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import web_agent as W

# ------------------------------ 配置 ------------------------------
def _load_api_key() -> str:
    """API Key 从环境变量 DEEPSEEK_API_KEY 读；读不到再看本地私钥文件。

    _local_key.py 不进仓库（已在 .gitignore），自己用时放一个即可：
        API_KEY = "sk-..."
    """
    key = (os.environ.get("DEEPSEEK_API_KEY") or "").strip()
    if key:
        return key
    try:
        from _local_key import API_KEY as k      # type: ignore
        return (k or "").strip()
    except Exception:
        return ""


API_KEY = _load_api_key()
API_BASE = "https://api.deepseek.com/chat/completions"
API_MODEL = "deepseek-flash"
API_TIMEOUT = 90

POLL = 0.4              # 轮询间隔（秒）—— 越快发现“任务点已完成/播完”
# 倍速：超星按“墙钟时间”校验观看进度，超过播放器自带档位（2x）时进度会被服务端拒收，
# 表现就是弹题后画面被打回开头、任务点未完成而不能拖拽。16x/3x 都会触发。
SPEED = 2.0
AUTO = True             # False = 只打印不点击
NEXT_COOLDOWN = 0.5     # 同一瞬间不连点（检测到完成就立刻跳，不靠这个兜）
NAV_TIMEOUT = 1.5       # 点了下一节后，等这么久还没换章节就再点一次
NEXT_RETRY_LIMIT = 4    # 连点这么多次章节号都没变 → 退避，避免空转
NEXT_BACKOFF = 15       # 退避时长（秒）
STALL_SECONDS = 60      # 这么久没有任何进展 → 只尝试恢复播放，绝不跳节
ANSWER_MODE = True      # 题目用 AI 答题（False 只记录不答）
JUMP_LIMIT = 20         # 播放位置一次回退超过这么多秒 → 记为异常回退
JUMP_WINDOW = 60        # 60 秒内回退 2 次 → 自动降速到 1x，避免再被重置
SHOT_SLICE_H = 1600     # 整页截图切段高度（px）：太高会被模型压小导致看不清
MUTE = True             # 进入视频页自动静音（volume=0 + muted，播放器重载后自愈）
ROUTE_PLAN = ("公网2", "公网1")   # 视频“网络错误导致下载失败”时，按这个顺序换线路
ROUTE_SWITCH_GRACE = 6  # 换线后等这么多秒，还报错就换下一条
LOAD_GRACE = 20         # 进章节后等这么久才允许判“本节没内容”，避免把慢加载的测验页当空的
SETTLE_SECONDS = 2.0    # 换章节后的静默期：这段时间页面还在换 DOM，不判定“完成/播完”
QUIZ_GRACE = 20         # 视频播完后等这么久站点还不认 → 降 1x 重放一遍
UNSUPPORTED_GRACE = 120 # 只剩文档类任务点（无法自动完成）时，等这么久才跳过

TITLE = "网课托管 · DOM 版"
UI_FONT = "Microsoft YaHei UI"
LOG_FONT = ("Consolas", 10)
C_RUN, C_OK, C_WARN, C_AI, C_DIM = "#f5a623", "#3ddc97", "#e05c5c", "#4a9eff", "#8b909c"


# ------------------------------ DOM 脚本 ------------------------------
JS_STATE = r"""
(() => {
  const out = {ok: true, chapter: null, video: null, bigPlay: false, note: '',
               vis: document.visibilityState};
  const cur = document.getElementById('curChapterId');
  out.chapter = cur ? cur.value : null;
  const outer = document.getElementById('iframe');
  if (!outer) { out.note = '没有 #iframe'; return JSON.stringify(out); }
  let od = null;
  try { od = outer.contentDocument; } catch (e) { out.note = '外层 iframe 跨域'; return JSON.stringify(out); }
  if (!od) { out.note = '外层 iframe 未加载'; return JSON.stringify(out); }
  const fr = od.querySelector('iframe.ans-insertvideo-online');
  if (!fr) {
    out.note = (od.body && /测验|作业|讨论|文档/.test(od.body.innerText)) ? '本节无视频（测验/文档页）' : '无播放器';
    return JSON.stringify(out);
  }
  let pd = null;
  try { pd = fr.contentDocument; } catch (e) { out.note = '播放器跨域'; return JSON.stringify(out); }
  if (!pd) { out.note = '播放器未加载'; return JSON.stringify(out); }
  const v = pd.querySelector('video');
  out.bigPlay = !!pd.querySelector('.vjs-big-play-button');
  if (v) {
    out.video = {
      t: +(v.currentTime || 0).toFixed(1),
      d: isFinite(v.duration) ? +v.duration.toFixed(1) : -1,
      paused: v.paused, ended: v.ended, rs: v.readyState,
      rate: v.playbackRate, muted: v.muted
    };
  }
  return JSON.stringify(out);
})()
"""

JS_CLICK = r"""
(() => {
  const od = document.getElementById('iframe') && document.getElementById('iframe').contentDocument;
  const pd = od && od.querySelector('iframe.ans-insertvideo-online')
             && od.querySelector('iframe.ans-insertvideo-online').contentDocument;
  if (!pd) return 'no player';
  const v = pd.querySelector('video');
  const big = pd.querySelector('.vjs-big-play-button');
  // 先静音再点播放，避免开头 1 秒漏音
  if (v) { try { v.muted = true; v.volume = 0; } catch (e) {} }
  if (big) { big.click(); return 'clicked big play'; }
  if (v && v.paused) { v.play(); return 'video.play()'; }
  return 'already playing';
})()
"""

JS_MUTE = r"""
(() => {
  const od = document.getElementById('iframe') && document.getElementById('iframe').contentDocument;
  const fr = od && od.querySelector('iframe.ans-insertvideo-online');
  const pd = fr && fr.contentDocument;
  const v = pd && pd.querySelector('video');
  if (!v) return 'no video';
  try {
    v.muted = true;
    v.volume = 0;
    // 有些播放器会在 'play' 里把 muted 写回，挂一次钩子兜底
    if (!v.__lumoMuteHooked) {
      v.__lumoMuteHooked = true;
      v.addEventListener('play', function () { v.muted = true; v.volume = 0; });
    }
    return 'muted (volume=' + v.volume + ')';
  } catch (e) { return 'mute error: ' + e.message; }
})()
"""

JS_NEXT = r"""
(() => {
  const big = el => { const r = el.getBoundingClientRect(); return r.width > 2 && r.height > 2; };
  // 只点页面上的主按钮。弹窗（jobFinishTip）里的“下一节”onclick 写死了创建时的
  // 章节号，和主按钮在同一次调用里连点会造成“一次前进一次后退”，章节来回跳。
  // 弹窗交给 JS_DIALOG 在下一轮单独处理。
  const boxes = [...document.querySelectorAll('#prevNextFocusNext')];
  const shown = boxes.find(big);
  if (shown) { shown.click(); return 'clicked prevNextFocusNext'; }

  const hidden = boxes.find(b => typeof b.onclick === 'function');
  if (hidden) { hidden.onclick(); return 'called prevNextFocusNext.onclick()'; }

  const anchor = [...document.querySelectorAll('a.nextChapter')].find(big);
  if (anchor) {
    if (typeof anchor.onclick === 'function') { anchor.onclick(); return 'called a.nextChapter.onclick()'; }
    anchor.click();
    return 'clicked a.nextChapter';
  }
  return 'no next button';
})()
"""

# 超轻量探测：只数题目数量，不跑解密（每轮轮询用这个）
JS_EXAM_QCOUNT = r"""
(() => {
  try {
    const od = document.getElementById('iframe').contentDocument;
    const wf = od.querySelector('iframe');
    const fc = wf && wf.contentDocument && wf.contentDocument.querySelector('#frame_content');
    if (!fc || !fc.contentDocument) return JSON.stringify({ok: false});
    return JSON.stringify({ok: true, tiMu: fc.contentDocument.querySelectorAll('.TiMu').length});
  } catch (e) { return JSON.stringify({ok: false, err: e.message}); }
})()
"""

# 试卷整页的绝对坐标 + 内容高度（跨三层 iframe 累加各层滚动偏移）
JS_EXAM_RECT = r"""
(() => {
  const f0 = document.getElementById('iframe');
  if (!f0) return JSON.stringify({err: 'no iframe'});
  const od = f0.contentDocument;
  const f1 = od && od.querySelector('iframe');
  if (!f1) return JSON.stringify({err: 'no work iframe'});
  const wf = f1.contentDocument;
  const f2 = wf && wf.querySelector('#frame_content');
  if (!f2) return JSON.stringify({err: 'no frame_content'});
  const d = f2.contentDocument;
  if (!d) return JSON.stringify({err: 'no doc'});
  const sx = (window.scrollX || 0) + ((od.defaultView && od.defaultView.scrollX) || 0)
           + ((wf.defaultView && wf.defaultView.scrollX) || 0);
  const sy = (window.scrollY || 0) + ((od.defaultView && od.defaultView.scrollY) || 0)
           + ((wf.defaultView && wf.defaultView.scrollY) || 0);
  const r0 = f0.getBoundingClientRect(), r1 = f1.getBoundingClientRect(), r2 = f2.getBoundingClientRect();
  return JSON.stringify({
    x: Math.round(r0.left + r1.left + r2.left + sx),
    y: Math.round(r0.top + r1.top + r2.top + sy),
    width: Math.round(r2.width),
    height: Math.round(Math.max(d.documentElement.scrollHeight, d.body.scrollHeight, r2.height)),
    tiMu: d.querySelectorAll('.TiMu').length
  });
})()
"""

# 本页类型：有没有 work(测验/作业) 模块、有没有视频播放器
JS_PAGE_KIND = r"""
(() => {
  const out = {ok: false, hasWork: false, hasVideo: false, note: ''};
  let od = null;
  try { od = document.getElementById('iframe').contentDocument; } catch (e) { out.note = 'no outer doc'; return JSON.stringify(out); }
  if (!od) { out.note = 'no outer doc'; return JSON.stringify(out); }
  out.ok = true;
  const frames = [...od.querySelectorAll('iframe')];
  out.hasWork = frames.some(f => /modules\/work/.test(String(f.src))) || !!od.querySelector('#frame_content');
  out.hasVideo = frames.some(f => /modules\/video|ans-insertvideo/.test(String(f.src) + ' ' + String(f.className)));
  return JSON.stringify(out);
})()
"""
# 本章任务点清单：每个 iframe 往上找到它自己的 .ans-job-icon，
# 由此得到「有哪几个任务点、分别是什么类型、各自完成没有」。
JS_TASKS = r"""
(() => {
  let od = null;
  try { od = document.getElementById('iframe').contentDocument; } catch (e) { return JSON.stringify([]); }
  if (!od) return JSON.stringify([]);
  const out = [];
  for (const f of od.querySelectorAll('iframe')) {
    const sig = String(f.getAttribute('src') || '') + ' ' + String(f.className || '');
    let kind = 'other';
    if (/modules\/video|ans-insertvideo/.test(sig)) kind = 'video';
    else if (/modules\/work/.test(sig)) kind = 'work';
    else if (/modules\/doc|pdf|office|document/.test(sig)) kind = 'doc';

    // 往上找最近的任务点图标（最多 6 层）
    let p = f, icon = null;
    for (let i = 0; i < 6 && p; i++, p = p.parentElement) {
      const ic = p.querySelector ? p.querySelector('.ans-job-icon') : null;
      if (ic) { icon = ic; break; }
    }
    if (!icon) continue;                       // 没有任务点图标 → 不算任务点
    const aria = icon.getAttribute('aria-label') || '';
    out.push({
      kind,
      done: aria.indexOf('任务点已完成') >= 0,
      aria,
      holder: icon.parentElement ? String(icon.parentElement.className || '').slice(0, 40) : ''
    });
  }
  return JSON.stringify(out);
})()
"""

# 任务点状态：knowledge/cards 帧里的 .ans-job-icon
# 注意：这个元素的 class 永远是 ans-job-icon-clear，textContent 永远是“完成条件…”提示，
#       真正的状态在 aria-label 上（"任务点已完成" / 空）。
JS_TASK = r"""
(() => {
  let od = null;
  try { od = document.getElementById('iframe').contentDocument; } catch (e) { return JSON.stringify({ok: false}); }
  if (!od) return JSON.stringify({ok: false});
  const icons = [...od.querySelectorAll('.ans-job-icon')];
  const aria = icons.map(e => e.getAttribute('aria-label') || '');
  // 全部渲染出来的任务点都已完成才算完成（有任何一个未完成 → 不跳）
  const ariaDone = aria.length > 0 && aria.every(s => s.indexOf('任务点已完成') >= 0);

  // 左侧目录里当前章节的完成状态：比任务点图标更早更新
  const act = document.querySelector('.posCatalog_active');
  const row = act ? (act.closest('li') || act.parentElement) : null;
  const cntEl = act ? act.querySelector('input.jobUnfinishCount') : null;
  const unfinish = cntEl ? parseInt(cntEl.value, 10) : null;
  const catalogDone = !!(act && act.querySelector('.icon_Completed'));

  // 图标已经渲染出来 + 未完成计数为 0 → 这一节的任务点全做完了
  const countDone = icons.length > 0 && unfinish === 0;
  const done = ariaDone || catalogDone || countDone;

  const icon = icons[0];
  return JSON.stringify({
    ok: true,
    done,
    why: ariaDone ? 'aria' : catalogDone ? 'catalog' : countDone ? 'count' : '',
    count: icons.length,
    unfinish,
    aria
  });
})()
"""

JS_REPLAY = r"""
(() => {
  const od = document.getElementById('iframe') && document.getElementById('iframe').contentDocument;
  const fr = od && od.querySelector('.ans-insertvideo-online');
  const pd = fr && fr.contentDocument;
  const v = pd && pd.querySelector('video');
  if (!v) return 'no video';
  try {
    const d = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, 'playbackRate');
    d.set.call(v, 1);
    Object.defineProperty(v, 'playbackRate', {
      configurable: true, get: function () { return 1; }, set: function () {}
    });
  } catch (e) {}
  try { v.currentTime = 0; } catch (e) {}
  v.muted = true;
  v.volume = 0;
  v.play();
  return 'replay at 1x from 0';
})()
"""

JS_QUIZ_RESUME = r"""
(() => {
  const od = document.getElementById('iframe') && document.getElementById('iframe').contentDocument;
  const fr = od && od.querySelector('.ans-insertvideo-online');
  const pd = fr && fr.contentDocument;
  if (!pd) return '';
  const btn = pd.querySelector('#videoquiz-continue, .ans-videoquiz-continue');
  if (!btn) return '';
  const r = btn.getBoundingClientRect();
  if (r.width < 2 && r.height < 2) return '';
  btn.click();
  return 'clicked 继续学习';
})()
"""

JS_DISMISS_SUBMIT = r"""
(() => {
  const big = e => { const r = e.getBoundingClientRect(); return r.width > 2 && r.height > 2; };
  const cancels = [...document.querySelectorAll('a.btn_92_cancel, a.btnBlue')]
      .filter(e => big(e) && /^\s*取消\s*$/.test(e.textContent || ''));
  for (const c of cancels) {
    let p = c;
    for (let i = 0; i < 5 && p; i++, p = p.parentElement) {
      if (p.textContent && p.textContent.indexOf('确认提交') >= 0) {
        c.click();
        return 'dismissed 确认提交';
      }
    }
  }
  return '';
})()
"""

JS_DIALOG = r"""
(() => {
  const big = el => { const r = el.getBoundingClientRect(); return r.width > 2 && r.height > 2; };
  const dlgs = [...document.querySelectorAll('.jobFinishTip, .popDiv')].filter(big);
  for (const dlg of dlgs) {
    if (!/任务点未完成/.test(dlg.textContent || '')) continue;
    const btnNext = [...dlg.querySelectorAll('a, button')]
        .find(a => big(a) && /^\s*下一节\s*$/.test((a.textContent || '').trim()));
    const btnStay = [...dlg.querySelectorAll('a, button')]
        .find(a => big(a) && /^\s*去学习\s*$/.test((a.textContent || '').trim()));
    if (btnNext || btnStay) return JSON.stringify({open: true, next: !!btnNext, stay: !!btnStay});
  }
  return JSON.stringify({open: false});
})()
"""

JS_DIALOG_ACTION = r"""
(() => {
  const big = el => { const r = el.getBoundingClientRect(); return r.width > 2 && r.height > 2; };
  const dlgs = [...document.querySelectorAll('.jobFinishTip, .popDiv')].filter(big);
  for (const dlg of dlgs) {
    if (!/任务点未完成/.test(dlg.textContent || '')) continue;
    const want = /__ACT__/;
    const btn = [...dlg.querySelectorAll('a, button')]
        .find(a => big(a) && want.test((a.textContent || '').trim()));
    if (btn) { btn.click(); return 'clicked __ACT__'; }
  }
  return 'no dialog';
})()
"""

JS_CONFIRM_NEXT = r"""
(() => {
  const big = el => { const r = el.getBoundingClientRect(); return r.width > 2 && r.height > 2; };
  const dlgs = [...document.querySelectorAll('.jobFinishTip, .popDiv, .popWord')].filter(big);
  for (const dlg of dlgs) {
    if (!/任务点未完成/.test(dlg.textContent || '')) continue;
    const btn = [...dlg.querySelectorAll('a, button')]
        .find(a => big(a) && /^\s*下一节\s*$/.test((a.textContent || '').trim()));
    if (btn) { btn.click(); return 'confirmed 下一节'; }
  }
  return '';
})()
"""

JS_PLAYER_ERROR = r"""
(() => {
  const od = document.getElementById('iframe') && document.getElementById('iframe').contentDocument;
  const fr = od && od.querySelector('.ans-insertvideo-online');
  const pd = fr && fr.contentDocument;
  if (!pd) return JSON.stringify({err: false, lines: []});
  const txt = (pd.body && pd.body.innerText) || '';
  const err = /网络错误导致视频下载中途失败|您可以尝试其他线路/.test(txt);
  const items = [...pd.querySelectorAll('ul.video_line li.vjs-sub-item')];
  const active = items.find(li => li.classList.contains('active'));
  return JSON.stringify({
    err,
    lines: items.map(li => (li.textContent || '').trim()),
    active: active ? (active.textContent || '').trim() : ''
  });
})()
"""

JS_PICK_LINE = r"""
(() => {
  const od = document.getElementById('iframe') && document.getElementById('iframe').contentDocument;
  const fr = od && od.querySelector('.ans-insertvideo-online');
  const pd = fr && fr.contentDocument;
  if (!pd) return 'no player';
  const items = [...pd.querySelectorAll('ul.video_line li.vjs-sub-item')];
  const target = items.find(li => (li.textContent || '').trim() === '__LINE__');
  if (!target) return 'no line __LINE__';
  target.click();
  return 'clicked __LINE__';
})()
"""

JS_POPUPS = r"""
(() => {
  const vis = el => !!(el && (el.offsetWidth || el.offsetHeight));
  const txt = [...document.querySelectorAll('.popDiv, .popWord2')]
    .filter(vis).map(e => (e.innerText || '').replace(/\s+/g, ' ').trim())
    .filter(t => t && t.length < 120);
  return JSON.stringify([...new Set(txt)].slice(0, 4));
})()
"""

# 锁死倍速：超星播放器会在 ratechange 时把 playbackRate 改回 1 并暂停，
# 这里用原型 setter 设真速度 + 屏蔽实例上的 setter/pause，速度就不会被抢回去。
JS_SPEED = r"""
(() => {
  const RATE = __RATE__;
  const od = document.getElementById('iframe') && document.getElementById('iframe').contentDocument;
  const fr = od && od.querySelector('iframe.ans-insertvideo-online');
  const pd = fr && fr.contentDocument;
  const v = pd && pd.querySelector('video');
  if (!v) return 'no video';
  if (v.__speedLocked === RATE) return 'already';
  // Chromium 的 playbackRate 上限是 16，这里再夹一道，避免手填超范围时报错。
  const EFF = Math.min(RATE, 16);
  try {
    const d = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, 'playbackRate');
    if (!v.__origPause) {
      v.__origPause = v.pause;
      v.pause = function () {};                 // 临时屏蔽，挡住 ratechange 时的强行暂停
      setTimeout(function () {                  // 8 秒后还回去，弹题时站点仍能正常暂停
        if (v.__origPause) { try { v.pause = v.__origPause; } catch (e) {} }
      }, 8000);
    }
    d.set.call(v, EFF);
    Object.defineProperty(v, 'playbackRate', {
      configurable: true,
      get: function () { return EFF; },
      set: function () {}
    });
    v.__speedLocked = RATE;
    if (v.paused) v.play();
    return 'locked ' + RATE + 'x';
  } catch (e) { return 'err ' + e.message; }
})()
"""

JS_UNLOCK = r"""
(() => {
  let pd = null;
  try {
    const od = document.getElementById('iframe').contentDocument;
    const fr = od.querySelector('iframe.ans-insertvideo-online');
    pd = fr && fr.contentDocument;
  } catch (e) { return 'no doc'; }
  const v = pd && pd.querySelector('video');
  if (!v) return 'no video';
  delete v.playbackRate;                       // 去掉锁死的 setter
  if (v.__origPause) { try { v.pause = v.__origPause; } catch (e) {} }
  try {
    const d = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, 'playbackRate');
    d.set.call(v, 1);
  } catch (e) {}
  v.__speedLocked = null;
  return 'unlocked, rate=' + v.playbackRate;
})()
"""

JS_QUIZ = r"""
(() => {
  const short = s => (s || '').replace(/\s+/g, ' ').trim();
  const vis = el => !!(el && (el.offsetWidth || el.offsetHeight));
  let pd = null;
  try {
    const od = document.getElementById('iframe').contentDocument;
    const fr = od.querySelector('iframe.ans-insertvideo-online');
    pd = fr && fr.contentDocument;
  } catch (e) { return JSON.stringify({found: false}); }
  if (!pd) return JSON.stringify({found: false});

  // 超星视频弹题的真实结构：div.ans-videoquiz > .tkTopic_title(题型) / .tkItem_title(题干)
  //                                 > li.ans-videoquiz-opt > label > input
  const box = pd.querySelector('.ans-videoquiz');
  if (!box || !vis(box)) return JSON.stringify({found: false});
  const lis = [...box.querySelectorAll('li.ans-videoquiz-opt')];
  const options = lis.map((li, i) => {
    const t = short(li.innerText);
    const m = t.match(/^([A-H])/);
    return {i, letter: m ? m[1] : '', text: t, checked: !!li.querySelector('input:checked')};
  }).filter(o => o.letter);
  if (options.length < 2) return JSON.stringify({found: false});

  const kind = short(box.querySelector('.tkTopic_title') && box.querySelector('.tkTopic_title').innerText);
  const q = short(box.querySelector('.tkItem_title') && box.querySelector('.tkItem_title').innerText);
  const submit = box.querySelector('#videoquiz-submit');
  return JSON.stringify({
    found: true, kind, question: q,
    text: (kind + ' ' + q + ' ' + options.map(o => o.text).join(' ')).trim(),
    options,
    submitVisible: vis(submit),
    answered: vis(box.querySelector('#spanHas')) || vis(box.querySelector('#spanNot'))
  });
})()
"""

JS_QUIZ_PICK = r"""
(() => {
  const L = '__LETTER__';
  let pd = null;
  try {
    const od = document.getElementById('iframe').contentDocument;
    const fr = od.querySelector('iframe.ans-insertvideo-online');
    pd = fr && fr.contentDocument;
  } catch (e) { return 'no doc'; }
  const box = pd && pd.querySelector('.ans-videoquiz');
  if (!box) return 'no quiz';
  const li = [...box.querySelectorAll('li.ans-videoquiz-opt')]
    .find(l => (l.innerText || '').trim().startsWith(L));
  if (!li) return 'no option ' + L;
  const inp = li.querySelector('input');
  if (inp) { if (!inp.checked) inp.click(); }
  else {
    const lab = li.querySelector('label');
    (lab || li).click();
  }
  return `picked ${L} -> checked=${inp ? inp.checked : '?'}`;
})()
"""

JS_QUIZ_SUBMIT = r"""
(() => {
  let pd = null;
  try {
    const od = document.getElementById('iframe').contentDocument;
    const fr = od.querySelector('iframe.ans-insertvideo-online');
    pd = fr && fr.contentDocument;
  } catch (e) { return 'no doc'; }
  const box = pd && pd.querySelector('.ans-videoquiz');
  if (!box) return 'no quiz';
  const s = box.querySelector('#videoquiz-submit');
  if (!s) return 'no submit button';
  s.click();
  return 'clicked submit';
})()
"""

JS_QUIZ_RESULT = r"""
(() => {
  const vis = el => !!(el && (el.offsetWidth || el.offsetHeight));
  let pd = null;
  try {
    const od = document.getElementById('iframe').contentDocument;
    const fr = od.querySelector('iframe.ans-insertvideo-online');
    pd = fr && fr.contentDocument;
  } catch (e) { return JSON.stringify({closed: true}); }
  const box = pd && pd.querySelector('.ans-videoquiz');
  if (!box) return JSON.stringify({closed: true});
  const pick = sel => { const e = box.querySelector(sel); return vis(e) ? e.innerText.trim() : ''; };
  return JSON.stringify({
    right: pick('#spanHas'), wrong: pick('#spanNot'), back: pick('#spanNotBack'),
    cont: !!vis(box.querySelector('#videoquiz-continue')),
    msg: (pick('#spanNotBack') || pick('#spanNot') || pick('#spanHas') || '')
  });
})()
"""

JS_QUIZ_CONTINUE = r"""
(() => {
  let pd = null;
  try {
    const od = document.getElementById('iframe').contentDocument;
    const fr = od.querySelector('iframe.ans-insertvideo-online');
    pd = fr && fr.contentDocument;
  } catch (e) { return 'no doc'; }
  const box = pd && pd.querySelector('.ans-videoquiz');
  const b = box && box.querySelector('#videoquiz-continue');
  if (!b) return 'no continue';
  b.click();
  return 'clicked continue';
})()
"""


# ---------- 章节测验（work 页）：只读结构，题目内容交给视觉模型 ----------
# 注意：题干文字被超星用字体替换成了乱码，DOM 里读不出真内容；
#       但选项字母（span[data]）是明文，够用来点选。题目内容一律走截图。
JS_EXAM_INFO = r"""
(() => {
  let doc = null;
  try {
    const od = document.getElementById('iframe').contentDocument;
    const wf = od.querySelector('iframe').contentDocument;
    doc = wf.querySelector('#frame_content').contentDocument;
  } catch (e) { return JSON.stringify({found: false, why: 'no work frame'}); }
  if (!doc) return JSON.stringify({found: false, why: 'no frame_content'});
  const qs = [...doc.querySelectorAll('.TiMu')];
  if (!qs.length) return JSON.stringify({found: false, why: 'no .TiMu'});

  const questions = qs.map((q, i) => {
    const raws = [...q.querySelectorAll('li')].map(li => {
      const sp = li.querySelector('[data]');
      return sp ? sp.getAttribute('data') : null;
    }).filter(Boolean);
    const opts = raws.map((raw, k) => ({
      letter: /^true$/i.test(raw) ? 'A' : /^false$/i.test(raw) ? 'B' : String.fromCharCode(65 + k),
      raw
    }));
    const blanks = [...q.querySelectorAll('input, textarea, [contenteditable="true"]')]
      .filter(el => {
        if (el.tagName === 'INPUT') {
          const t = (el.getAttribute('type') || 'text').toLowerCase();
          return t === 'text' || t === 'search';
        }
        return true;
      }).length;
    return {i, options: opts, blanks};
  });
  const submit = doc.querySelector('a.btnSubmit');
  return JSON.stringify({
    found: true,
    count: questions.length,
    questions,
    submitVisible: !!(submit && (submit.offsetWidth || submit.offsetHeight))
  });
})()
"""

JS_EXAM_PICK = r"""
(() => {
  let doc = null;
  try {
    const od = document.getElementById('iframe').contentDocument;
    const wf = od.querySelector('iframe').contentDocument;
    doc = wf.querySelector('#frame_content').contentDocument;
  } catch (e) { return 'no doc'; }
  const q = [...doc.querySelectorAll('.TiMu')][__Q__];
  if (!q) return 'no question __Q__';
  const li = [...q.querySelectorAll('li')].find(l => {
    const sp = l.querySelector('[data]');
    return sp && sp.getAttribute('data') === '__RAW__';
  });
  if (!li) return 'no option __RAW__';
  li.click();
  return 'picked __RAW__';
})()
"""

# 填空/简答：把文字写进题目里的输入框（或 contenteditable 富文本）
JS_EXAM_FILL = r"""
(() => {
  let doc = null;
  try {
    const od = document.getElementById('iframe').contentDocument;
    const wf = od.querySelector('iframe').contentDocument;
    doc = wf.querySelector('#frame_content').contentDocument;
  } catch (e) { return 'no doc'; }
  const q = [...doc.querySelectorAll('.TiMu')][__Q__];
  if (!q) return 'no question __Q__';
  const val = __VALUE__;

  // 1) UEditor（超星简答题默认编辑器）：真正可见可编辑的是题目 iframe 里的 body。
  //    必须先写这里 —— 只写隐藏 textarea 的话，提交时 editor.sync() 会把它冲掉。
  const bodies = [...q.querySelectorAll('iframe')].map(f => {
    try {
      const b = f.contentDocument && f.contentDocument.body;
      return b && (b.isContentEditable || b.getAttribute('contenteditable') === 'true') ? b : null;
    } catch (e) { return null; }
  }).filter(Boolean);
  const body = bodies[__IDX__] || bodies[0];
  if (body) {
    body.focus();
    body.innerHTML = String(val).replace(/\n/g, '<br>');
    body.dispatchEvent(new Event('input', {bubbles: true}));
    body.dispatchEvent(new KeyboardEvent('keyup', {bubbles: true, key: 'a'}));
    const ta = q.querySelector('textarea');
    if (ta) ta.value = String(val);       // 顺手镜像一份，双保险
    return 'filled(ueditor) __Q__ = ' + String(val).slice(0, 20);
  }

  // 2) 普通输入框 / 文本域 / contenteditable
  const boxes = [...q.querySelectorAll('input, textarea, [contenteditable="true"]')]
    .filter(el => {
      if (el.tagName === 'INPUT') {
        const t = (el.getAttribute('type') || 'text').toLowerCase();
        return t === 'text' || t === 'search';
      }
      return true;
    });
  const el = boxes[__IDX__];
  if (!el) return 'no input __IDX__ (共 ' + boxes.length + ' 个)';
  if (el.getAttribute('contenteditable') === 'true') {
    el.innerHTML = String(val);
    el.dispatchEvent(new Event('input', {bubbles: true}));
  } else {
    const proto = el.tagName === 'TEXTAREA'
      ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
    setter.call(el, val);
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
    el.dispatchEvent(new Event('blur', {bubbles: true}));
  }
  return 'filled __Q__/' + __IDX__ + ' = ' + String(val).slice(0, 18);
})()
"""

JS_EXAM_SUBMIT = r"""
(async () => {
  let w = null, d = null;
  try {
    const od = document.getElementById('iframe').contentDocument;
    const wf = od.querySelector('iframe').contentDocument;
    const fc = wf.querySelector('#frame_content');
    w = fc.contentWindow;
    d = fc.contentDocument;
  } catch (e) { return 'no doc'; }
  const form = d.querySelector('#form1') || d.querySelector('form');
  if (!form) return 'no form';
  // 站点自己的提交函数（btnBlueSubmit → validateTimeNew → toadd）在自动化下走不通，
  // 这里按它自己的方式提交：version(action) 补参数 + 序列化表单 POST。
  // version() 会追加 &formType=..&saveStatus=1&version=1，少一个就报 “无效的参数：code-1”。
  let action = form.getAttribute('action');
  try { if (typeof w.version === 'function') action = w.version(action); } catch (e) {}
  const url = new URL(action, d.location.href).href;

  // answerwqbid（题目 id 列表）是 toadd() 在提交前填的，少了服务端直接回 code-1
  const aw = d.querySelector('#answerwqbid');
  if (aw && !aw.value) {
    try { if (typeof w.toadd === 'function') w.toadd(['', '']); } catch (e) {}
    await new Promise(r => setTimeout(r, 300));
  }
  if (aw && !aw.value) {
    const ids = [...d.querySelectorAll('.TiMu')].map(q => {
      const li = q.querySelector('li[qid]');
      if (li) return li.getAttribute('qid');
      const sp = q.querySelector('[data]');
      const m = sp && String(sp.className).match(/choice(\d+)/);
      return m ? m[1] : null;
    }).filter(Boolean);
    if (ids.length) aw.value = ids.join(',') + ',';
  }

  let body;
  try { body = w.$ ? w.$(form).serialize() : new URLSearchParams(new FormData(form)).toString(); }
  catch (e) { return 'serialize fail: ' + e.message; }
  const r = await fetch(url, {
    method: 'POST', credentials: 'include',
    headers: {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8'},
    body
  });
  const txt = await r.text();
  let j = {};
  try { j = JSON.parse(txt); } catch (e) {}
  const ok = (j.msg || '').toLowerCase().indexOf('success') >= 0;
  return (ok ? 'submitted ok' : 'submit fail') + ' | ' + txt.slice(0, 140);
})()
"""

JS_EXAM_CONFIRM = r"""
(() => {
  const vis = el => !!(el && (el.offsetWidth || el.offsetHeight));
  const hits = [];
  const scan = d => {
    if (!d) return;
    try {
      for (const el of d.querySelectorAll('a,button,div,span,input')) {
        const t = (el.innerText || el.value || '').trim();
        if ((t === '确定' || t === '确 定' || t === '提交' || t === '是') && vis(el)) {
          hits.push({el, t});
        }
      }
    } catch (e) {}
  };
  scan(document);
  try {
    const od = document.getElementById('iframe').contentDocument;
    scan(od);
    const wf = od.querySelector('iframe').contentDocument;
    scan(wf);
    scan(wf.querySelector('#frame_content').contentDocument);
  } catch (e) {}
  if (!hits.length) return 'no confirm';
  hits[hits.length - 1].el.click();
  return 'confirmed: ' + hits[hits.length - 1].t;
})()
"""


# ------------------------------ AI ------------------------------
class Advisor:
    def __init__(self):
        self.calls = 0
        self.no_key_logged = False

    def require_key(self, where: str) -> bool:
        """没配 API Key 就跳过一次 AI 调用，避免刷屏报错。"""
        if API_KEY:
            return True
        if not self.no_key_logged:
            self.no_key_logged = True
            print(f"[{where}] 未配置 DEEPSEEK_API_KEY，跳过 AI 作答"
                  "（设置环境变量或写 _local_key.py）")
        return False

    def exam_answers_vision(self, images, count) -> dict:
        """把整页/分段截图交给视觉模型，返回 {题号: [字母]}。images = [png字节, ...]"""
        if not self.require_key("测验"):
            return {}
        content = [{"type": "text", "text": (
            f"这是超星学习通“章节测验”的整页截图，共 {count} 道题，题号 1~{count} 印在图上。\n"
            "逐题作答，按题型给答案：\n"
            "  · 单选/判断题：type=choice，letters 里给字母（判断题 A=对、B=错）\n"
            "  · 多选题：type=choice，letters 给多个字母\n"
            "  · 填空题：type=fill，texts 按空的顺序给要填的文本\n"
            "  · 简答题：type=short，texts 给一段简洁答案（不超过 80 字）\n"
            "注意：答题框里可能已经有别的文字（草稿/占位），不要把它当成题目或答案，\n"
            "只根据题干作答；如果题干只是“请提交你的答案”这类占位问题，就给一句 30~60 字的合理作答。\n"
            '只输出 JSON：{"answers":[{"q":1,"type":"choice","letters":["A"]},'
            '{"q":2,"type":"fill","texts":["答案"]},'
            '{"q":3,"type":"short","texts":["……"]}],"reason":"不超过20字"}')}]
        for png in images:
            content.append({"type": "image_url",
                            "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()}})
        payload = {
            "model": API_MODEL,
            "messages": [
                {"role": "system", "content": "你是学科答题助手，看图作答，只输出 JSON。"},
                {"role": "user", "content": content},
            ],
            "max_tokens": 8000, "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        req = urllib.request.Request(
            API_BASE, data=json.dumps(payload).encode(),
            headers={"Authorization": "Bearer " + API_KEY, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=API_TIMEOUT) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            raise RuntimeError("HTTP %s %s" % (e.code, e.read().decode("utf-8", "replace")[:200]))
        ch = data["choices"][0]
        txt = ch["message"].get("content") or "{}"
        i, j = txt.find("{"), txt.rfind("}")
        obj = json.loads(txt[i:j + 1]) if i >= 0 else {}
        out = {}
        for a in obj.get("answers") or []:
            try:
                qi = int(a["q"])
            except Exception:
                continue
            typ = str(a.get("type") or "").strip().lower()
            texts = a.get("texts") or a.get("text")
            if isinstance(texts, str):
                texts = [texts]
            letters = [str(x).strip().upper()[:1] for x in (a.get("letters") or []) if str(x).strip()]
            if typ in ("fill", "short") or (not letters and texts):
                clean = [str(x).strip() for x in (texts or []) if str(x).strip()]
                if clean:
                    out[qi] = {"type": "short" if typ == "short" else "fill", "texts": clean}
            elif letters:
                out[qi] = {"type": "choice", "letters": letters}
        return {"answers": out, "reason": str(obj.get("reason", ""))[:60]}

    def answer(self, question: str, kind, options) -> dict:
        if not self.require_key("弹题"):
            return {}
        opt_text = "\n".join(f"{o['letter']}、{o['text'].lstrip(o['letter']).lstrip('、．. ')}"
                             for o in options)
        prompt = (f"这是一道网课{'多选题' if '多' in (kind or '') else '单选题'}：\n\n{question}\n\n"
                  f"选项：\n{opt_text}\n\n"
                  '只输出 JSON：{"answer":["A"],"reason":"不超过20字"}，'
                  '多选题给多个字母；拿不准也必须选最可能的。')
        payload = {
            "model": API_MODEL,
            "messages": [
                {"role": "system", "content": "你是网课题库助手，只输出要求的 JSON。"},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": 800, "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        req = urllib.request.Request(
            API_BASE, data=json.dumps(payload).encode(),
            headers={"Authorization": "Bearer " + API_KEY, "Content-Type": "application/json"})
        self.calls += 1
        try:
            with urllib.request.urlopen(req, timeout=API_TIMEOUT) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            raise RuntimeError("HTTP %s %s" % (e.code, e.read().decode("utf-8", "replace")[:200]))
        txt = data["choices"][0]["message"].get("content") or "{}"
        i, j = txt.find("{"), txt.rfind("}")
        obj = json.loads(txt[i:j + 1]) if i >= 0 else {}
        ans = [str(a).strip().upper()[:1] for a in (obj.get("answer") or []) if str(a).strip()]
        return {"answer": ans, "reason": str(obj.get("reason", ""))[:60]}


# ------------------------------ 机器人 ------------------------------
class Bot(threading.Thread):
    def __init__(self, out_queue, target_id=None):
        super().__init__(daemon=True)
        self.q = out_queue
        self.target_id = target_id      # 批量模式：绑定到指定标签页
        self.advisor = Advisor()
        self._stop = threading.Event()
        self._pause = threading.Event()
        self.cdp = None
        self.chapter = None       # 当前章节号
        self.last_action = 0
        self.last_next = 0        # 上次点“下一节”的时间（只对它做冷却）
        self._next_since = 0
        self._next_from = None
        self.last_progress = time.time()   # 最近一次“有进展”的时间（看门狗用）
        self._progress_at = 0              # 上次记“有进展”时的播放位置
        self.last_info = {"t": 0, "d": 0, "paused": True, "ended": False}
        self._route_i = 0         # 线路重试游标（0=先试公网2）
        self._route_name = ""     # 当前换到了哪条线
        self._route_until = 0.0   # 换线后的观察期 / 全部失败后的退避截止
        self._video_end_at = 0.0  # 本章视频第一次播完的时间
        self.no_video_at = 0.0    # 本章第一次发现“没播放器”的时间
        self._replayed = False    # 本章是否已经降速重放过
        self._settle_until = 0.0  # 换章节后的静默期截止
        self._unsupported_since = 0.0   # 只剩文档类任务点时的等待起点
        self.last_t = 0           # 已看到的最大位置，用来发现“被打回开头”
        self.jumps = []           # 位置回退的时间戳
        self.safe_mode = False    # 被重置过就按 1x 跑
        self.exam_done = False    # 本章测验是否已提交
        self._seen_popups = set()
        self.stats = {"next": 0, "play": 0, "quiz": 0}

    # ---- 输出 ----
    def log(self, text):
        # 快轮询下同一句话会重复刷屏（比如“视频暂停→继续播放”），1.5 秒内去重
        now = time.time()
        if text == getattr(self, "_last_log_text", None) and now - getattr(self, "_last_log_at", 0) < 1.5:
            return
        self._last_log_text = text
        self._last_log_at = now
        line = f"[{datetime.now():%H:%M:%S}] {text}"
        print(line, flush=True)
        self.q.put(("log", line))

    def status(self, text, color):
        self.q.put(("status", (text, color)))

    # ---- 控制 ----
    def stop(self):
        self._stop.set()
        if self.cdp:
            try:
                self.cdp.close()
            except Exception:
                pass

    def pause(self):
        self._pause.set()

    def resume(self):
        self._pause.clear()

    @property
    def paused(self):
        return self._pause.is_set()

    # ---- CDP ----
    def connect(self):
        self.cdp = W.attach_target(self.target_id) if self.target_id else W.attach()
        # 浏览器窗口被别的窗口挡住 / 标签在后台时，Chromium 会把页面标成 hidden，
        # 视频 play() 返回成功但 currentTime 不动（看起来就像“卡住、不跳节”）。
        # 让页面一直以为自己在前台。
        for method, params in (
            ("Emulation.setFocusEmulationEnabled", {"enabled": True}),
            ("Page.setWebLifecycleState", {"state": "active"}),
        ):
            try:
                self.cdp.call(method, **params)
            except Exception:
                pass
        return self.cdp

    def js(self, code, await_promise=False):
        if self.cdp is None:
            self.connect()
        try:
            return self.cdp.js(code, await_promise=await_promise)
        except Exception:
            self.connect()          # 页面刷新/换标签导致连接失效，重连一次
            return self.cdp.js(code, await_promise=await_promise)

    # ---- 主循环 ----
    def run(self):
        try:
            self.connect()
            self.log("已连接浏览器：" + str(self.js("location.href"))[:70])
        except Exception as exc:
            self.log(f"连不上浏览器：{exc}")
            self.q.put(("busy", False))
            return
        self.q.put(("busy", False))
        while not self._stop.is_set():
            t0 = time.time()
            if not self._pause.is_set():
                try:
                    self.step()
                except Exception as exc:
                    self.log(f"出错：{exc}")
                    self.cdp = None
            self._stop.wait(max(0.0, POLL - (time.time() - t0)))

    def step(self):
        st = json.loads(self.js(JS_STATE))
        if not st.get("ok") and not st.get("video"):
            self.status("页面异常", C_WARN)
            if st.get("note"):
                self.log(st["note"])
            return

        v = st.get("video")
        if st.get("chapter") and st["chapter"] != self.chapter:
            self.chapter = st["chapter"]
            self.last_t = 0
            self.safe_mode = False
            self.exam_done = False
            self.no_video_at = 0.0
            self._exam_wait_logged = False
            self.jumps.clear()
            self.last_progress = time.time()
            self._next_from = None
            self._next_tries = 0
            self._next_backoff_until = 0.0
            self._route_i = 0
            self._route_name = ""
            self._route_until = 0.0
            self._video_end_at = 0.0
            self.no_video_at = 0.0
            self._replayed = False
            self._unsupported_since = 0.0
            self._settle_until = time.time() + SETTLE_SECONDS

        # 换章节后的静默期：旧视频还在 DOM 里（t≈d、任务点还标记为已完成），
        # 这时候如果照常判定，会立刻再点一次“下一节”，把新章节直接跳过。
        if time.time() < getattr(self, "_settle_until", 0):
            if v and v.get("paused"):
                self.play()
            self.status("新章节加载中…", C_AI)
            return

        # “当前章节还有任务点未完成，是否去完成？”——弹窗里的“下一节”才是真按钮。
        # 只有本站真完成时才确认跳转；没完成就点“去学习”取消，绝不硬跳。
        kind = self.page_kind()
        tasks = self.tasks()
        done_all = self.all_tasks_done(tasks)
        pending = [t for t in tasks if not t.get("done")]
        dlg = json.loads(self.js(JS_DIALOG))
        if dlg.get("open"):
            if self.chapter_cleared(v, kind, tasks):
                self.log("确认弹窗 → 本节已完成，跳下一节")
                self.js(JS_DIALOG_ACTION.replace("__ACT__", "下一节"))
            else:
                self.js(JS_DIALOG_ACTION.replace("__ACT__", "去学习"))
                self.log("⚠ 站点提示还有任务点未完成 → 取消跳转，继续本节")
                self.last_progress = time.time()
            return

        # 已经通过 API 提交过，页面上残留的“确认提交？”对话框直接取消，别让它挡住操作
        r = self.js(JS_DISMISS_SUBMIT)
        if r:
            self.log("关掉残留的“确认提交”对话框")
            time.sleep(0.2)
            return

        # 弹题结果面板（“恭喜你，答对了！[继续学习]”）挡住播放器 → 点掉它
        r = self.js(JS_QUIZ_RESUME)
        if r:
            self.log("弹题已答完 → 点“继续学习”接着放")
            self.last_progress = time.time()
            time.sleep(0.2)
            self.play()
            return

        # 看门狗：长时间没有任何进展 → 只做恢复，绝不跳节
        if time.time() - self.last_progress > STALL_SECONDS:
            self.last_progress = time.time()
            if v and v.get("paused"):
                self.log(f"⚠ {STALL_SECONDS}s 没进展 → 尝试恢复播放（不会自动跳节）")
                self.play()
            else:
                self.status("等待中…", C_AI)
            return

        # 章节测验页（work 模块）：本章视频先看完，再做题
        v_finished = self.video_finished(v)
        has_work_task = any(t.get("kind") == "work" and not t.get("done") for t in tasks)
        if (kind.get("hasWork") or has_work_task) and v_finished:
            # 所有任务点都做完才算数（不是“这一个测验做完”就跳）
            if done_all:
                self.status("测验已完成", C_OK)
                if self.can_next():
                    self.log("测验任务点已完成 → 下一节")
                    self.click_next("测验已完成")
                return
            cnt = self.exam_qcount()
            if not cnt.get("ok") or not cnt.get("tiMu"):
                # 测验页还没加载出题目：等，绝不按“无视频”跳走
                self.status("测验页加载中…", C_AI)
                if not getattr(self, "_exam_wait_logged", False):
                    self.log("测验页还没就绪（题目数为 0），等待…")
                    self._exam_wait_logged = True
                return
            self._exam_wait_logged = False
            if self.exam_done:
                self.status("测验已提交", C_OK)
                if self.can_next() and self.chapter_cleared(v, kind, tasks):
                    self.click_next("测验已完成")
                return
            if time.time() - self.last_action > 0.5:
                exam = self.exam_info()          # 只读结构（题目数 + 选项字母）
                if not exam.get("found"):
                    self.log(f"读不到题目：{exam.get('why')}，稍后重试")
                    self.last_action = time.time()
                    return
                self.exam_done = bool(self.handle_exam(exam))   # 只有真提交成功才算完成
                self.last_action = time.time()
            return

        # 做题优先：题目弹出来时视频是暂停的
        quiz = json.loads(self.js(JS_QUIZ))
        if quiz.get("found"):
            if quiz.get("answered"):
                # 已经答过了（比如上次提交完），只负责点“继续”
                self.log("题目已作答 → 点继续")
                self.js(JS_QUIZ_CONTINUE)
                time.sleep(0.25)
                return
            # 同一道题在 30 秒内重复出现（用户手动回退、页面回流）→ 不再重复提交
            qkey = (self.chapter, (quiz.get("question") or "")[:40])
            last = getattr(self, "_quiz_seen", {}).get(qkey, 0)
            if time.time() - last < 30:
                self.log("同一道题刚答过 → 只点继续，不重复提交")
                self.js(JS_QUIZ_CONTINUE)
                time.sleep(0.25)
                return
            seen = getattr(self, "_quiz_seen", {})
            seen[qkey] = time.time()
            if len(seen) > 60:
                self._quiz_seen = {k: v for k, v in seen.items() if time.time() - v < 600}
            else:
                self._quiz_seen = seen
            self.handle_quiz(quiz)
            return

        # 顺便看看有没有挡路的弹窗（任务点上限之类）
        self.check_popups()

        # 还有任务点没完成，但都不是视频/测验（文档之类）→ 自动做不了
        if tasks and pending and all(t.get("kind") not in ("video", "work") for t in pending):
            if not self._unsupported_since:
                self._unsupported_since = time.time()
                kinds = ",".join(sorted({str(t.get("kind")) for t in pending}))
                self.log(f"⚠ 本节还有 {len(pending)} 个无法自动完成的任务点（{kinds}）")
            waited = time.time() - self._unsupported_since
            if waited < UNSUPPORTED_GRACE:
                self.status("等待文档类任务点", C_WARN)
                return
            self.log(f"⚠ 等了 {int(waited)}s 仍未完成 → 跳过本节")
            self._unsupported_since = 0.0
            if self.can_next():
                self.click_next("文档任务点无法自动完成")
            return
        self._unsupported_since = 0.0

        # 站点已把任务点标成“已完成” → 立刻下一节，不再等视频尾巴
        if done_all:
            self.status("任务点已完成", C_OK)
            if self.can_next():
                pos = (f"{v['t']:.0f}/{v['d']:.0f}s"
                       if v and v.get("d", 0) > 0 else "无视频")
                self.log(f"任务点已完成（视频 {pos}）→ 下一节")
                self.click_next("任务点已完成")
            return

        # 视频“网络错误导致视频下载中途失败 / 您可以尝试其他线路” → 自动换线
        if v is not None:
            try:
                pe = json.loads(self.js(JS_PLAYER_ERROR))
            except Exception:
                pe = {"err": False}
            if pe.get("err"):
                self.handle_route(pe)
                return

        if v is None:
            # 刚切章节时 iframe 可能还没挂上，先给一段宽限，避免把测验页当“无视频”跳掉
            if not self.no_video_at:
                self.no_video_at = time.time()
            waited = time.time() - self.no_video_at
            self.status("本节没有视频", C_DIM)
            if (waited >= LOAD_GRACE and not kind.get("hasWork")
                    and not tasks and self.can_next()):
                self.log(f"本节无视频也无测验（等了 {int(waited)}s）→ 点下一节")
                self.click_next("无视频")
            return
        self.no_video_at = 0.0

        # 强制倍速（每轮都检查一次，换章节后播放器重建也能重新锁上）
        if SPEED != 1.0 and not self.safe_mode:
            r = self.js(JS_SPEED.replace("__RATE__", str(SPEED)))
            if r not in ("already", "no video") and not getattr(self, "_speed_logged", False):
                self.log(f"倍速：{r}")
                self._speed_logged = True

        t, d, paused, ended, rs = v["t"], v["d"], v["paused"], v["ended"], v["rs"]
        self.last_info = {"t": t, "d": d, "paused": paused, "ended": ended}

        # 标签页在后台（另一个标签抢了前台 / 浏览器最小化）时，Chromium 会卡住视频：
        # play() 返回成功但 currentTime 不动。把它拉到前台。
        if st.get("vis") == "hidden":
            try:
                self.cdp.call("Page.bringToFront")
                if not getattr(self, "_front_logged", False):
                    self.log("标签页在后台，视频被浏览器挂起 → 已切到前台")
                    self._front_logged = True
            except Exception:
                pass

        # 静音：播放器被站点重新加载后 muted 会丢，这里按状态自愈，不用记“弄过没”
        if MUTE and not v.get("muted"):
            r = self.js(JS_MUTE)
            if str(r).startswith("muted") and not getattr(self, "_mute_logged", False):
                self.log(f"音量已静音（{r}）")
                self._mute_logged = True

        # 播放位置回退监测：超星按墙钟校验进度，速度过快会被打回服务端记录的位置
        if self.last_t and t < self.last_t - JUMP_LIMIT:
            back = self.last_t - t
            self.log(f"⚠ 播放位置从 {self.last_t:.0f}s 回退到 {t:.0f}s（-{back:.0f}s）"
                     f" → 进度被平台重置了")
            self.jumps.append(time.time())
            self.last_t = t
            if len([x for x in self.jumps if time.time() - x < JUMP_WINDOW]) >= 2:
                self.safe_mode = True
                self.log(f"连续回退 → 本节降到 1x（请求的 {SPEED:g}× 被站点判无效），避免再次被重置")
                self.js(JS_UNLOCK)
        else:
            # 播放进度推进 5 秒以上 → 算“有进展”（看门狗重置）
            if t > getattr(self, "_progress_at", 0) + 5:
                self.last_progress = time.time()
                self._progress_at = t
            self.last_t = max(self.last_t, t)

        if (d > 0 and t >= d - 1) or ended:
            if not self._video_end_at:
                self._video_end_at = time.time()
            cleared = self.chapter_cleared(v, kind, tasks)
            if cleared:
                self.status("播放完毕 · 任务点已完成", C_OK)
                if self.can_next():
                    self.log(f"播放完毕（{t}/{d}）→ 点下一节")
                    self.click_next("播放完毕")
                return
            # 还有任务点没完成：多半是本节的测验/作业，等题目出现
            waited = time.time() - self._video_end_at
            if kind.get("hasWork"):
                self.status("视频完毕，等待测验…", C_AI)
                return
            if waited <= QUIZ_GRACE:
                self.status("视频完毕，等站点确认…", C_AI)
                return
            # 播完了站点还不认：最可能是 2x 被墙钟校验拒了 → 降到 1x 从头重放一遍
            if not self._replayed:
                self._replayed = True
                self.safe_mode = True
                r = self.js(JS_REPLAY)
                self.log(f"⚠ 视频播完但站点不认可（2x 被拒的可能性大）→ 降 1x 重放：{r}")
                self._video_end_at = 0
                return
            self.log("⚠ 1x 重放后站点仍未认可 → 保持等待，不会自动跳节")
            self._video_end_at = 0
            return

        if rs < 3 and t == 0:
            self.status("加载中…", C_AI)
            return

        if paused:
            if t <= 1:
                self.status("未开始播放", C_WARN)
                self.log("未开始播放 → 点播放")
            else:
                self.status("已暂停", C_WARN)
                self.log(f"视频暂停在 {t}s → 继续播放")
            self.play()
            return

        self.status(f"播放中 {int(t)}/{int(d) if d > 0 else '?'}s", C_RUN)

    # ---- 判定 ----
    def task_done_state(self):
        try:
            return json.loads(self.js(JS_TASK))
        except Exception:
            return {"done": False}

    @staticmethod
    def video_finished(v):
        if not v:
            return True
        d, t = v.get("d", 0), v.get("t", 0)
        return bool(v.get("ended")) or (d > 0 and t >= d - 1)

    def tasks(self):
        """本章所有任务点：[{kind: video|work|doc|other, done: bool, aria: str}]。"""
        try:
            ts = json.loads(self.js(JS_TASKS))
            return ts if isinstance(ts, list) else []
        except Exception:
            return []

    def all_tasks_done(self, tasks=None):
        """所有任务点都完成了才算完成；识别不到任务点时才退回站点总标记。"""
        ts = self.tasks() if tasks is None else tasks
        if not ts:
            return bool(self.task_done_state().get("done"))
        return all(t.get("done") for t in ts)

    def chapter_cleared(self, v, kind, tasks=None):
        """本节所有任务点是否真的完成：视频看完 + 测验交过（或不存在）。

        只认站点自己的完成标记会漏：视频播完了 site 可能还没结算；
        只看视频又会把后续测验/作业整节跳过。
        """
        if self.all_tasks_done(tasks):
            return True
        if not self.video_finished(v):
            return False
        if kind.get("hasWork") and not self.exam_done:
            return False
        return True

    # ---- 动作 ----
    def handle_route(self, pe):
        """视频下载失败：先换公网2，不行再换公网1，都不行就歇 30 秒重来。"""
        now = time.time()
        if now < self._route_until:            # 刚换过，给播放器一点时间重连
            self.status(f"线路 {self._route_name} 重连中…", C_WARN)
            return
        if self._route_i >= len(ROUTE_PLAN):
            self.log("⚠ 公网2 / 公网1 都连不上 → 30 秒后再试")
            self._route_i = 0
            self._route_name = ""
            self._route_until = now + 30
            self.status("线路全挂，等待重试", C_WARN)
            return
        name = ROUTE_PLAN[self._route_i]
        r = self.js(JS_PICK_LINE.replace("__LINE__", name))
        self._route_i += 1
        self._route_name = name
        self._route_until = now + ROUTE_SWITCH_GRACE
        self.log(f"⚠ 视频下载中途失败 → 换线路 {name}（{r}，当前 {pe.get('active') or '?'}）")
        self.status(f"换线路 {name}", C_WARN)
        time.sleep(0.3)
        self.play()

    def play(self):
        if not AUTO:
            self.log("[调试] 应点击播放")
            return
        self.log("播放：" + str(self.js(JS_CLICK)))
        self.stats["play"] += 1
        self.last_action = time.time()
        time.sleep(0.3)
        if SPEED != 1.0:                       # 播放后再锁一次速度
            self.js(JS_SPEED.replace("__RATE__", str(SPEED)))

    def can_next(self):
        """能不能点“下一节”：检测到完成就立刻点，只有“刚点过还没跳走”才短暂拦住。"""
        now = time.time()
        if self._next_from is not None and self.chapter != self._next_from:
            self._next_tries = 0          # 上一次点击生效了
            return True
        if now - self.last_next < NEXT_COOLDOWN:
            return False                  # 同一瞬间别连点两下
        if now < getattr(self, "_next_backoff_until", 0.0):
            return False                  # 连点无效 → 退避中
        if (self._next_from is not None and self.chapter == self._next_from
                and now - self._next_since < NAV_TIMEOUT):
            return False                  # 刚点过，给页面一点时间跳走
        return True

    def click_next(self, why):
        if not AUTO:
            self.log(f"[调试] 应点击下一节（{why}）")
            self.last_next = time.time()
            return
        r = self.js(JS_NEXT)
        self.log(f"下一节（{why}）：{r}")
        self.stats["next"] += 1
        self.last_next = time.time()
        self._next_since = self.last_next
        self._next_from = self.chapter
        self.last_progress = self.last_next
        self._next_tries = getattr(self, "_next_tries", 0) + 1
        if self._next_tries >= NEXT_RETRY_LIMIT:
            # 连点好几下章节号都不变：可能已经是最后一节，别一直点
            self._next_backoff_until = self.last_next + NEXT_BACKOFF
            self._next_tries = 0
            self.log(f"连点 {NEXT_RETRY_LIMIT} 次都没换章节 → 暂停跳节 {NEXT_BACKOFF}s")
        time.sleep(0.2)          # 只等页面开始跳，后面靠轮询跟进

    # ---- 章节测验（work 页） ----
    def exam_qcount(self):
        """只要题目数量，不跑解密（解密很贵，只在真要答题时才做）。"""
        try:
            return json.loads(self.js(JS_EXAM_QCOUNT))
        except Exception:
            return {"ok": False}

    def page_kind(self):
        """当前章节是视频页还是测验/作业页（用于避免把测验页当成“无视频”跳走）。"""
        try:
            return json.loads(self.js(JS_PAGE_KIND))
        except Exception:
            return {"ok": False, "hasWork": False, "hasVideo": False}

    def capture_exam(self, slices=None):
        """整页长截图。太高就按 slices 段切，避免模型看图时被压得太小。
        返回 ([(png字节, rect), ...], 整页 rect)。"""
        rect = json.loads(self.js(JS_EXAM_RECT))
        if rect.get("err"):
            raise RuntimeError(rect["err"])
        if self.cdp is None:
            self.connect()
        h = rect["height"]
        n = slices or max(1, math.ceil(h / SHOT_SLICE_H))
        out = []
        step = math.ceil(h / n)
        for i in range(n):
            y = rect["y"] + i * step
            hh = min(step, rect["height"] - i * step)
            if hh <= 0:
                break
            png = self.cdp.screenshot(clip={"x": rect["x"], "y": y,
                                            "width": rect["width"], "height": hh,
                                            "scale": 1}, beyond=True)
            out.append((png, {"x": rect["x"], "y": y, "width": rect["width"], "height": hh}))
        return out, rect

    def exam_info(self):
        try:
            r = self.js(JS_EXAM_INFO)
            d = r if isinstance(r, dict) else json.loads(r)
            if not d:
                return {"found": False, "why": "空返回"}
            return d
        except Exception as exc:
            return {"found": False, "why": str(exc)[:60]}

    def handle_exam(self, exam):
        """返回 True 只代表“这次真的提交成功了”，调用方据此决定能不能跳到下一节。"""
        self.status("章节测验", C_AI)
        self.last_progress = time.time()
        self.log(f"章节测验：共 {exam['count']} 题 → 整页截图交给视觉模型")
        if not AUTO:
            self.log("[调试] AUTO=False，不提交")
            return False

        try:
            shots, rect = self.capture_exam()
        except Exception as exc:
            self.log(f"截图失败：{exc}")
            return False
        self.log(f"截图 {rect['width']}x{rect['height']}，切 {len(shots)} 段，"
                 f"共 {sum(len(p) for p, _ in shots) / 1024:.0f} KB")
        try:
            res = self.advisor.exam_answers_vision([p for p, _ in shots], exam["count"])
        except Exception as exc:
            self.log(f"AI 读图失败：{exc}")
            return False
        self.log(f"AI 答案：{res['answers']}（{res['reason']}）")
        if not res["answers"]:
            self.log("模型没给出答案，跳过")
            return False

        for q in exam["questions"]:
            ans = res["answers"].get(q["i"] + 1) or res["answers"].get(q["i"]) or {}
            if isinstance(ans, list):                 # 旧格式兼容
                ans = {"type": "choice", "letters": ans}
            if ans.get("type") in ("fill", "short"):
                texts = ans.get("texts") or []
                if q.get("blanks") and len(texts) > q["blanks"]:
                    texts = texts[:q["blanks"]]
                for k, txt in enumerate(texts):
                    code = (JS_EXAM_FILL.replace("__Q__", str(q["i"]))
                            .replace("__IDX__", str(k))
                            .replace("__VALUE__", json.dumps(txt, ensure_ascii=False)))
                    self.log("  " + str(self.js(code)))
                    time.sleep(0.05)
                continue
            for L in (ans.get("letters") or []):
                target = next((o for o in q["options"] if o["letter"] == L), None)
                if not target:
                    continue
                code = (JS_EXAM_PICK.replace("__Q__", str(q["i"]))
                        .replace("__RAW__", target["raw"]))
                self.log("  " + str(self.js(code)))
                time.sleep(0.04)
        if exam.get("submitVisible"):
            r = self.js(JS_EXAM_SUBMIT, await_promise=True)
            self.log("  " + str(r)[:160])
            if "ok" in str(r):
                self.stats["exam"] = self.stats.get("exam", 0) + 1
                time.sleep(0.3)
                return True
            time.sleep(0.3)
            return False
        self.log("⚠ 没找到提交按钮，这题先不算完成")
        return False

    # ---- 答题 ----
    def check_popups(self):
        """页面上挡路的提示（任务点上限、未保存笔记等），只记录不点，避免误触。"""
        try:
            popups = json.loads(self.js(JS_POPUPS))
        except Exception:
            return
        for t in popups:
            if t and t not in self._seen_popups:
                self._seen_popups.add(t)
                self.log("页面提示：" + t[:100])
                if "上限" in t:
                    self.status("已达上限", C_WARN)

    def handle_quiz(self, quiz):
        self.status("出现题目", C_AI)
        self.log(f"题目[{quiz.get('kind','')}]：" + quiz.get("question", "")[:100])
        for o in quiz["options"]:
            self.log(f"    {o['text'][:60]}")
        if not AUTO:
            self.log("[调试] AUTO=False，不选也不提交")
            self.last_action = time.time()
            return
        letters, reason = [], ""
        if ANSWER_MODE:
            try:
                d = self.advisor.answer(quiz["text"], quiz["kind"], quiz["options"])
                letters, reason = d["answer"], d["reason"]
            except Exception as exc:
                self.log(f"AI 答题失败：{exc}")

        picked = []
        for ch in letters:
            if not any(o["letter"] == ch for o in quiz["options"]):
                continue
            r = self.js(JS_QUIZ_PICK.replace("__LETTER__", ch))
            picked.append(ch)
            self.log("  " + str(r))
            time.sleep(0.05)

        if not picked:
            self.log("没选出有效选项 → 这题不动，交给人工")
            self.last_action = time.time()
            time.sleep(2)
            return

        self.log(f"答案 {'/'.join(picked)}（{reason}）→ 提交")
        time.sleep(0.08)
        self.log("  " + str(self.js(JS_QUIZ_SUBMIT)))
        self.stats["quiz"] += 1

        # 看批改结果，再点“继续”
        res = {}
        for _ in range(14):                  # 面板是异步渲染的，轮询等它出来
            time.sleep(0.25)
            try:
                res = json.loads(self.js(JS_QUIZ_RESULT))
            except Exception:
                res = {}
            if res.get("msg") or res.get("cont"):
                break
        if res.get("msg"):
            self.log("批改：" + str(res["msg"])[:60])
        if res.get("cont"):
            self.log("  " + str(self.js(JS_QUIZ_CONTINUE)))
        self.last_action = time.time()
        time.sleep(0.3)


# ------------------------------ 界面 ------------------------------
class App:
    BG, CARD, FG = "#1b1d23", "#24272f", "#e8eaed"

    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.bot = None
        self.busy = False
        self._build()

    def _build(self):
        r = self.root
        r.title(TITLE)
        r.configure(bg=self.BG)
        r.attributes("-topmost", True)
        w, h = 470, 330
        r.geometry(f"{w}x{h}+{max(0, r.winfo_screenwidth() - w - 40)}+60")

        self.status_lbl = tk.Label(r, text="待机", bg=self.BG, fg=C_DIM,
                                   font=(UI_FONT, 28, "bold"))
        self.status_lbl.pack(pady=(12, 0))
        self.info_lbl = tk.Label(r, text="按 Q 开始（需先启动 web_agent.py）",
                                 bg=self.BG, fg=C_DIM, font=(UI_FONT, 10))
        self.info_lbl.pack(pady=(2, 6))
        tk.Label(r, text="Q 开始 / S 暂停继续 / Esc 退出", bg=self.BG, fg=C_DIM,
                 font=(UI_FONT, 9)).pack(pady=(0, 8))

        box = tk.Frame(r, bg=self.CARD)
        box.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.log = tk.Text(box, bg=self.CARD, fg=self.FG, font=LOG_FONT, relief="flat",
                           bd=0, wrap="none", height=9, takefocus=0, padx=6, pady=6)
        sb = tk.Scrollbar(box, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        self.log.configure(state="disabled")

        r.bind("<KeyPress-q>", self.start)
        r.bind("<KeyPress-Q>", self.start)
        r.bind("<KeyPress-s>", self.toggle)
        r.bind("<KeyPress-S>", self.toggle)
        r.bind("<Escape>", lambda e: self.quit())
        r.protocol("WM_DELETE_WINDOW", self.quit)
        r.after(80, self.poll)
        r.lift()
        r.focus_force()

    def append_log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        n = int(self.log.index("end-1c").split(".")[0])
        if n > 500:
            self.log.delete("1.0", f"{n - 500}.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def start(self, _=None):
        if self.bot is None:
            self.bot = Bot(self.q)
            self.bot.start()
            self.append_log(f"[{datetime.now():%H:%M:%S}] 启动 DOM 托管")
            self.set_status("连接中…", C_AI)
        elif self.bot.paused:
            self.bot.resume()
            self.append_log(f"[{datetime.now():%H:%M:%S}] 继续")
            self.set_status("运行中", C_RUN)

    def toggle(self, _=None):
        if self.bot is None:
            self.start()
            return
        if self.bot.paused:
            self.bot.resume()
            self.set_status("运行中", C_RUN)
            self.append_log(f"[{datetime.now():%H:%M:%S}] 继续")
        else:
            self.bot.pause()
            self.set_status("已暂停", C_DIM)
            self.append_log(f"[{datetime.now():%H:%M:%S}] 已暂停")

    def quit(self):
        if self.bot:
            self.bot.stop()
        self.root.destroy()

    def set_status(self, text, color, info=None):
        self.status_lbl.configure(text=text, fg=color)
        if info is not None:
            self.info_lbl.configure(text=info)

    def poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "status":
                    text, color = payload
                    self.set_status(text, color)
                elif kind == "busy":
                    self.busy = payload
                else:
                    self.append_log(payload)
        except queue.Empty:
            pass
        self.root.after(100, self.poll)


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    if "--dump" in sys.argv:
        cdp = W.attach()
        print("STATE:", cdp.js(JS_STATE))
        print("QUIZ :", cdp.js(JS_QUIZ))
        cdp.close()
        return
    if "--shot" in sys.argv:
        idx = sys.argv.index("--shot")
        path = sys.argv[idx + 1] if len(sys.argv) > idx + 1 else r"D:\PythonProject\test\exam_full.png"
        b = Bot(queue.Queue())
        b.connect()
        shots, rect = b.capture_exam(slices=1)      # 整张不切
        b.stop()
        png = shots[0][0]
        open(path, "wb").write(png)
        print(f"已保存 {path}")
        print(f"裁剪区 {rect}, PNG {len(png) / 1024:.0f} KB")
        return
    if "--exam" in sys.argv:                       # 直接跑一次测验（截图 + 读图 + 提交）
        b = Bot(queue.Queue())
        b.connect()
        info = b.exam_info()
        if not info.get("found"):
            print("当前不是测验页：", info.get("why"))
            b.stop()
            return
        print(f"共 {info['count']} 题")
        b.handle_exam(info)
        b.stop()
        return
    if "--speed" in sys.argv:
        cdp = W.attach()
        print("锁速:", cdp.js(JS_SPEED.replace("__RATE__", str(SPEED))))
        t0 = json.loads(cdp.js(JS_STATE)).get("video", {}).get("t", 0)
        time.sleep(4)
        st = json.loads(cdp.js(JS_STATE)).get("video", {})
        print("4 秒后:", st, "→", round((st.get("t", 0) - t0) / 4, 2), "倍")
        cdp.close()
        return
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()


