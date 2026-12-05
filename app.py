# -*- coding: utf-8 -*-
"""
lumo_app/app.py —— 课流 CourseFlow

界面在 ui/ 里（index.html + app.css + app.js），Lumo 负责窗口与 Python↔JS 桥。
Python 这边只做一件事：管一个 Bot（绑定一个浏览器标签），
每 400ms 把状态快照 emit 给页面。
"""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
import urllib.parse
from datetime import datetime

# 打包后（PyInstaller 单文件）源码在临时解包目录里，用 _MEIPASS；
# 开发时用脚本所在目录。两种情况都能找到 ui/ 和被一起打进去的 shuake_web。
HERE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
for _p in (HERE, os.path.dirname(HERE),
           os.path.join(HERE, "vendor"), os.path.join(os.path.dirname(HERE), "vendor")):
    if _p and os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from lumo import App

import shuake_web as SW
import web_agent as W

SPEED_MIN, SPEED_MAX = 1.0, 16.0     # 倍速范围（16 是 Chromium 播放器上限）

app = App("课流", size=(1280, 820), min_size=(1040, 700),
          accent="#7c9cff", theme="dark",
          titlebar=False,          # 不要系统那条标题栏，界面自己顶格画
          ui=os.path.join(HERE, "ui"))

START_AT = time.time()

# ------------------------------------------------------------------ 配置
PARAMS = {   # 界面可调：名字 → (模块常量, 最小, 最大, 步长)
    "poll": ("POLL", 0.2, 2.0, 0.1),
    "cooldown": ("NEXT_COOLDOWN", 0.0, 5.0, 0.1),
    "stall": ("STALL_SECONDS", 20, 300, 10),
    "load": ("LOAD_GRACE", 5, 60, 1),
    "unsupported": ("UNSUPPORTED_GRACE", 30, 600, 30),
}
ACCENTS = ["#7c9cff", "#6ee7b7", "#f0abfc", "#fbbf24", "#56c8f5", "#fb7185"]

CFG_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "CourseFlow")
CFG_FILE = os.path.join(CFG_DIR, "config.json")
_cfg = {"theme": "dark", "api_key": ""}
_accent = {"v": ACCENTS[0]}
_anim = {"v": True}

HIST: list = []          # [(秒, 进度%)]
JUMPS: list = []         # 跳节时刻（秒）
_hist_at = {"v": 0.0}
_last_chapter = {"v": None}


def load_cfg() -> None:
    try:
        with open(CFG_FILE, encoding="utf-8-sig") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            _cfg.update({k: v for k, v in data.items() if k in _cfg})
    except Exception:
        pass


def _mask_key(key: str) -> str:
    """只回显头尾，完整 key 不出现在界面上。"""
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 12:
        return k[:3] + "***"
    return k[:6] + "…" + k[-4:]


def save_cfg() -> None:
    try:
        os.makedirs(CFG_DIR, exist_ok=True)
        with open(CFG_FILE, "w", encoding="utf-8") as fh:
            json.dump(_cfg, fh, ensure_ascii=False, indent=1)
    except Exception:
        pass


# ------------------------------------------------------------------ 通道
class Lane:
    def __init__(self, key: str, title: str):
        self.key = key
        self.title = title
        self.q: queue.Queue = queue.Queue()
        self.bot = None
        self.thread = None
        self.target = None
        self.url = ""
        self.log: list[tuple[str, str]] = []
        self.state = "待机"
        self.msg = "未绑定"
        self.chapter = "—"
        self.t = 0.0
        self.d = 0.0

    @property
    def alive(self) -> bool:
        return bool(self.thread and self.thread.is_alive())

    def snapshot(self) -> dict:
        if self.bot:
            self.chapter = self.bot.chapter or "—"
            info = getattr(self.bot, "last_info", None)
            if info:
                self.t, self.d = info.get("t", 0), info.get("d", 0)
        stats = {"next": 0, "quiz": 0, "exam": 0}
        if self.bot:
            stats.update({k: int(v) for k, v in self.bot.stats.items() if k in stats})
        return {
            "key": self.key,
            "title": self.title,
            "state": self.state,
            "msg": self.msg,
            "chapter": self.chapter,
            "alive": self.alive,
            "stats": stats,
            "t": round(self.t, 1),
            "d": round(self.d, 1),
            "log": self.log[-14:],
        }


LANES = [Lane("A", "当前通道")]
_last_log: dict[str, float] = {}

LOGIN_URL = "https://i.chaoxing.com"     # 未登录会跳到登录页
SCAN_EVERY = 2.0                         # 后台扫描标签页的间隔
OPEN_LOGIN_COOLDOWN = 45                 # 自动开登录页的最小间隔

_PAGES: dict = {"list": [], "at": 0.0, "err": "", "opened": 0.0}
_PAGES_LOCK = threading.Lock()
_STOP = threading.Event()


# ------------------------------------------------------------------ 工具
def push(lane: Lane, text: str) -> None:
    """写一条通道日志（1.5 秒内同文去重）。"""
    if len(text) > 10 and text[0] == "[" and text[9] == "]":
        text = text[10:].strip()
    key = lane.key + text
    now = time.time()
    if now - _last_log.get(key, 0) < 1.5:
        return
    _last_log[key] = now
    lane.log.append((datetime.now().strftime("%H:%M:%S"), text))
    del lane.log[:-80]


def drain(lane: Lane) -> None:
    while True:
        try:
            kind, payload = lane.q.get_nowait()
        except queue.Empty:
            return
        if kind == "status":
            if isinstance(payload, (list, tuple)) and payload:
                lane.state = str(payload[0])
        elif kind == "log":
            push(lane, payload)


def is_course_page(url: str) -> bool:
    """只认真正的课程播放页（登录页 refer 里也会出现 studentstudy，要排除）。"""
    if not url.startswith("http"):
        return False
    if "passport" in url or "/login" in url:
        return False
    try:
        path = urllib.parse.urlparse(url).path
    except Exception:
        return False
    return "studentstudy" in path


def course_pages():
    """读缓存（UI 线程绝不发 HTTP）。"""
    with _PAGES_LOCK:
        return list(_PAGES["list"])


def scan_pages_now() -> None:
    """后台线程调用：扫一次标签页，必要时自动打开登录页。"""
    try:
        all_pages = W.list_pages()
        err = ""
    except Exception as exc:
        all_pages, err = [], str(exc)[:80]
    course = [p for p in all_pages if is_course_page(p.get("url") or "")]
    chaoxing = [p for p in all_pages if "chaoxing" in (p.get("url") or "")]
    with _PAGES_LOCK:
        _PAGES["list"] = course
        _PAGES["at"] = time.time()
        _PAGES["err"] = err
        opened = _PAGES["opened"]
    if not chaoxing and time.time() - opened > OPEN_LOGIN_COOLDOWN:
        _open_login()
    if not LANES[0].alive:
        app.call_soon(lambda: rescan())


def _open_login() -> None:
    """没有课程页 → 把登录页拉起来（浏览器没开就先开浏览器）。"""
    with _PAGES_LOCK:
        _PAGES["opened"] = time.time()
    try:
        if W.port_open():
            W.new_tab(LOGIN_URL)
            push(LANES[0], "没检测到课程页 → 已打开登录页")
        else:
            push(LANES[0], "浏览器没开 → 正在启动并打开登录页…")
            W.start_browser(LOGIN_URL, profile="debug")
            push(LANES[0], "浏览器已启动，请登录后打开课程")
    except Exception as exc:
        push(LANES[0], f"自动打开登录页失败：{exc}")


def watcher() -> None:
    while not _STOP.is_set():
        scan_pages_now()
        _STOP.wait(SCAN_EVERY)


def short_label(url: str) -> str:
    if "chapterId=" in url:
        return "chapterId=" + url.split("chapterId=")[-1].split("&")[0]
    return url[:34]


def rescan(force: bool = False) -> int:
    """把缓存里的第一个课程页绑到通道上。

    正在跑的时候不改绑定（force=True 除外）：后台每 2 秒扫一次，
    否则会把用户正盯着的那一页悄悄换掉。
    """
    pages = course_pages()
    lane = LANES[0]
    if lane.alive and not force:
        return len(pages)
    if pages:
        lane.target = pages[0]["id"]
        lane.url = pages[0].get("url", "")
        lane.msg = "已绑定 " + short_label(lane.url)
    else:
        lane.target = None
        lane.url = ""
        lane.msg = "未绑定课程页 · 登录后打开任意课程"
    return len(pages)


def stop_lane(lane: "Lane") -> None:
    """停掉通道：立即失效，不等线程自己退出。"""
    if lane.bot:
        lane.bot.stop()
    lane.bot = None
    lane.thread = None
    if lane.state in ("运行中", "已暂停"):
        lane.state = "待机"
    push(lane, "已停止")


def sample_history(sec: int, lane: "Lane") -> None:
    """每 2 秒记一个点，给主控台画进度曲线。"""
    if sec - _hist_at["v"] < 2:
        return
    _hist_at["v"] = sec
    pct = (lane.t / lane.d * 100) if lane.d > 0 else 0
    HIST.append([sec, round(pct, 1)])
    del HIST[:-120]
    if lane.chapter != _last_chapter["v"]:
        if _last_chapter["v"] is not None:
            JUMPS.append(sec)
            del JUMPS[:-50]
        _last_chapter["v"] = lane.chapter


# ------------------------------------------------------------------ 快照
def snapshot() -> dict:
    for lane in LANES:
        drain(lane)
    sec = int(time.time() - START_AT)
    pages = len(course_pages())
    lane = LANES[0]
    if not lane.alive and lane.state in ("运行中", "已暂停"):
        lane.state = "已停止"
    if lane.alive:
        sample_history(sec, lane)
    return {
        "lanes": [lane.snapshot()],
        "pages": pages,
        "uptime": f"{sec // 60:02d}:{sec % 60:02d}",
        "settings": {
            "speed": float(SW.SPEED),
            "poll": f"{SW.POLL:.1f}s",
            "cd": f"{SW.NEXT_COOLDOWN}s",
            "wd": f"{SW.STALL_SECONDS}s",
            "slice": f"{SW.SHOT_SLICE_H}px",
            "model": SW.API_MODEL,
            "auto": bool(SW.AUTO),
            "mute": bool(SW.MUTE),
            "route": " → ".join(SW.ROUTE_PLAN),
            "params": {k: getattr(SW, v[0]) for k, v in PARAMS.items()},
            "ranges": {k: [v[1], v[2], v[3]] for k, v in PARAMS.items()},
            "accent": _accent["v"],
            "anim": _anim["v"],
            "theme": _cfg["theme"],
            "keySet": bool(SW.API_KEY),
            "keyHint": _mask_key(SW.API_KEY),
        },
        "history": HIST[-60:],
        "jumps": JUMPS[-30:],
    }


# ------------------------------------------------------------------ 能力
@app.expose
def hello() -> dict:
    rescan()
    return snapshot()


@app.expose
def scan() -> dict:
    threading.Thread(target=_scan_then_rescan, daemon=True).start()
    app.toast("正在扫描…", "info")
    return snapshot()


def _scan_then_rescan() -> None:
    scan_pages_now()
    app.call_soon(lambda: rescan())


@app.expose
def start_all() -> dict:
    lane = LANES[0]
    if lane.alive:
        if lane.bot.paused:                 # 暂停中按“开始”= 继续
            lane.bot.resume()
            lane.state = "运行中"
            push(lane, "继续托管")
            app.toast("已继续", "success")
        else:
            app.toast("已经在运行", "info")
        return snapshot()
    rescan()
    if not lane.target:
        # 没有可用课程页 → 直接打开登录页（浏览器没开就先拉起来）
        threading.Thread(target=_open_login, daemon=True).start()
        app.toast("没找到课程页，正在打开登录页…", "info")
        push(lane, "没找到课程页 → 打开登录页")
        return snapshot()
    _start(lane)
    return snapshot()


@app.expose
def pause_all() -> dict:
    lane = LANES[0]
    if not lane.alive:
        app.toast("还没开始", "error")
        return snapshot()
    if lane.bot.paused:
        app.toast("已经是暂停状态", "info")
        return snapshot()
    lane.bot.pause()
    lane.state = "已暂停"
    push(lane, "已暂停")
    app.toast("已暂停", "info")
    return snapshot()


@app.expose
def rebind() -> dict:
    """停掉当前通道 → 重扫 → 绑到最新课程页 → 原来在跑就继续跑。"""
    lane = LANES[0]
    was_running = lane.alive
    stop_lane(lane)
    lane.target = None
    lane.url = ""
    threading.Thread(target=_rebind_worker, args=(was_running,), daemon=True).start()
    app.toast("正在重新绑定…", "info")
    return snapshot()


def _rebind_worker(was_running: bool) -> None:
    scan_pages_now()
    app.call_soon(lambda: _apply_rebind(was_running))


def _apply_rebind(was_running: bool) -> None:
    lane = LANES[0]
    n = rescan(force=True)
    if not n:
        app.toast("没有找到课程页", "error")
        push(lane, "重新绑定：没有找到课程页")
        return
    push(lane, "重新绑定到 " + short_label(lane.url))
    if was_running:
        _start(lane)
    else:
        app.toast("已绑定 " + short_label(lane.url), "success")


@app.expose
def toggle(key: str = "A") -> dict:
    lane = LANES[0]
    if lane.alive:
        if lane.bot.paused:
            lane.bot.resume()
            lane.state = "运行中"
            push(lane, "继续托管")
        else:
            lane.bot.pause()
            lane.state = "已暂停"
            push(lane, "已暂停")
        return snapshot()
    rescan()
    _start(lane)
    return snapshot()


@app.expose
def skip(key: str = "A") -> dict:
    lane = LANES[0]
    if not lane.alive:
        app.toast("先开始托管", "error")
        return snapshot()
    threading.Thread(target=lambda: lane.bot.click_next("手动"), daemon=True).start()
    push(lane, "手动：下一节")
    return snapshot()


@app.expose
def set_speed(v: float) -> dict:
    s = max(SPEED_MIN, min(SPEED_MAX, float(v)))
    SW.SPEED = s
    app.toast(f"倍速 {s:g}×（下一轮生效）", "info")
    return snapshot()


@app.expose
def set_auto(on: bool) -> dict:
    SW.AUTO = bool(on)
    app.toast("安全模式：" + ("只读" if not SW.AUTO else "正常操作"), "info")
    return snapshot()


@app.expose
def set_mute(on: bool) -> dict:
    SW.MUTE = bool(on)
    app.toast("自动静音：" + ("开" if SW.MUTE else "关"), "info")
    return snapshot()


@app.expose
def set_param(name: str, value: float) -> dict:
    spec = PARAMS.get(name)
    if not spec:
        return snapshot()
    attr, lo, hi, step = spec
    v = max(lo, min(hi, round(float(value) / step) * step))
    setattr(SW, attr, round(v, 2))
    return snapshot()


@app.expose
def set_accent(color: str) -> dict:
    if color in ACCENTS:
        _accent["v"] = color
    return snapshot()


@app.expose
def set_api_key(key: str) -> dict:
    """保存 DeepSeek API Key：写进本地配置，并立刻生效（不用重启）。"""
    k = (key or "").strip()
    if k and not k.startswith("sk-"):
        app.toast("Key 一般以 sk- 开头，已照常保存", "info")
    _cfg["api_key"] = k
    save_cfg()
    SW.API_KEY = k
    if k:
        app.toast("已保存 API Key：" + _mask_key(k), "success")
    else:
        app.toast("已清除 API Key", "info")
    return snapshot()


@app.expose
def set_theme(theme: str) -> dict:
    if theme in ("dark", "light"):
        _cfg["theme"] = theme
        save_cfg()
    return snapshot()


@app.expose
def set_anim(on: bool) -> dict:
    _anim["v"] = bool(on)
    return snapshot()


def _start(lane: Lane) -> None:
    if lane.alive:
        return
    if not lane.target:
        lane.msg = "没有可用的课程页"
        app.toast("先在浏览器打开课程页，再点重新绑定", "error")
        return
    lane.bot = SW.Bot(lane.q, target_id=lane.target)
    lane.thread = threading.Thread(target=lane.bot.run, daemon=True)
    lane.thread.start()
    lane.state = "运行中"
    lane.msg = "已连接 " + (short_label(lane.url) if lane.url else lane.target[:8])
    push(lane, "托管启动")
    app.toast("已启动", "success")


# ------------------------------------------------------------------ 推送
def tick() -> None:
    app.emit("tick", snapshot())


app.every(400, tick)


@app.on("ready")
def _ready() -> None:
    load_cfg()
    if _cfg.get("api_key"):
        SW.API_KEY = _cfg["api_key"]
    rescan()
    if "--shot" not in sys.argv:          # 截图模式不启动扫描，免得顺手拉起浏览器
        threading.Thread(target=watcher, daemon=True).start()


@app.on("close")
def _close() -> bool:
    _STOP.set()
    for lane in LANES:
        if lane.bot:
            lane.bot.stop()
    return True


def main() -> None:
    auto = None
    shot = None
    if "--shot" in sys.argv:
        i = sys.argv.index("--shot")
        shot = sys.argv[i + 1] if len(sys.argv) > i + 1 else "preview.png"
        auto = 4.5
    app.run(auto_exit=auto, screenshot=shot)


if __name__ == "__main__":
    main()
