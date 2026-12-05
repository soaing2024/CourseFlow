# -*- coding: utf-8 -*-
"""
web_agent.py —— 用浏览器操控代替键鼠模拟（CDP，纯标准库）

为什么更准：
    键鼠模拟是在“屏幕上猜像素”，改了窗口大小/滚动位置就全错；
    这里直接用 Chrome DevTools Protocol 读 DOM、按元素点击：
        document.querySelector('video').ended        ← 视频是否播完
        xxx.click()                                  ← 点“下一节”，精确到元素
        读取题目 DOM 文本交给 AI 判断                 ← 不用看图里的坐标

用法：
    python web_agent.py --start "课程URL"     启动带调试端口的 Edge（首次要在这个窗口里登录一次）
    python web_agent.py --probe              打印当前页面结构（video 状态 / iframe / 按钮 / 目录）
    python web_agent.py --state              只看视频状态
    python web_agent.py --js "document.title"  执行任意 JS

端口可用 COURSEFLOW_CDP_PORT 覆盖；配置目录默认在 %LOCALAPPDATA%\\CourseFlow\\edge-profile
"""

import base64
import json
import os
import socket
import struct
import subprocess
import sys
import time
import urllib.request

# 浏览器：优先常规安装路径，找不到再交给系统 PATH / 注册表
EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]
EDGE = next((p for p in EDGE_CANDIDATES if os.path.isfile(p)), EDGE_CANDIDATES[0])

# 调试端口可用环境变量覆盖（同时开多个浏览器实例时有用）
PORT = int(os.environ.get("COURSEFLOW_CDP_PORT", "9222"))

# 自动化专用配置目录（不和日常浏览器共用，避免登录态互相影响）
# 老版本把 profile 放在脚本目录下的 .edge-profile，这里保持兼容，免得重新登录
_LEGACY_PROFILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".edge-profile")
PROFILE_DIR = os.environ.get("COURSEFLOW_PROFILE") or (
    _LEGACY_PROFILE if os.path.isdir(_LEGACY_PROFILE) else
    os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "CourseFlow", "edge-profile"))
os.makedirs(PROFILE_DIR, exist_ok=True)
DEBUG_PROFILE = PROFILE_DIR
DEFAULT_PROFILE = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\User Data")


# ------------------------------ 浏览器 ------------------------------
def port_open(port=PORT) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), 0.5).close()
        return True
    except OSError:
        return False


def http_json(path, port=PORT):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def start_browser(url=None, profile="debug", headless=False):
    """拉起一个带调试端口的 Edge。profile=debug 用独立配置（首次需登录），
    profile=default 用你平时那个（必须先关掉所有 Edge 窗口，否则端口不会开）。"""
    if port_open():
        print(f"端口 {PORT} 已就绪")
    else:
        user_dir = DEBUG_PROFILE if profile == "debug" else DEFAULT_PROFILE
        args = [EDGE, f"--remote-debugging-port={PORT}", f"--user-data-dir={user_dir}",
                "--no-first-run", "--no-default-browser-check", "--disable-sync",
                "--restore-last-session=false"]
        if headless:
            args.append("--headless=new")
        if url:
            args.append(url)
        subprocess.Popen(args, close_fds=True)
        for _ in range(80):
            if port_open():
                break
            time.sleep(0.25)
        else:
            raise RuntimeError(
                "Edge 没起来。若用 profile=default，请先把所有 Edge 窗口关掉；"
                "或者换 profile=debug（首次在那个窗口里登录一次）。")

    if url:
        # 命令行 URL 可能被首次运行页吞掉，这里再用 CDP 显式导航一次
        cdp = attach(part=None)
        try:
            cdp.call("Page.enable")
            cdp.call("Page.navigate", url=url)
            time.sleep(2.5)
        finally:
            cdp.close()


# ------------------------------ WebSocket ------------------------------
class WS:
    """够用就行的 WebSocket 客户端（文本帧 + 分片 + ping）。"""

    def __init__(self, url, timeout=30):
        assert url.startswith("ws://"), url
        hostport, _, path = url[5:].partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port or 80)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(
            (f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n"
             f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
             f"Sec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("握手时连接被关闭")
            buf += chunk
        head, _, self.buf = buf.partition(b"\r\n\r\n")
        if b"101" not in head.split(b"\r\n")[0]:
            raise RuntimeError("WebSocket 握手失败：" + head.decode("utf-8", "replace")[:200])

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("连接已关闭")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _frame(self, opcode, data: bytes):
        n = len(data)
        if n < 126:
            hdr = struct.pack("!BB", 0x80 | opcode, 0x80 | n)
        elif n < 65536:
            hdr = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, n)
        else:
            hdr = struct.pack("!BBQ", 0x80 | opcode, 0x80 | 127, n)
        mask = os.urandom(4)
        body = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
        self.sock.sendall(hdr + mask + body)

    def send(self, text: str):
        self._frame(0x1, text.encode())

    def recv(self) -> str:
        parts = []
        while True:
            b1, b2 = self._read(2)
            fin, op = b1 & 0x80, b1 & 0x0F
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack("!H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack("!Q", self._read(8))[0]
            data = self._read(ln) if ln else b""
            if op == 0x8:
                raise ConnectionError("服务端关闭了 WebSocket")
            if op == 0x9:
                self._frame(0xA, data)
                continue
            if op in (0x0, 0x1, 0x2):
                parts.append(data)
                if fin:
                    return b"".join(parts).decode("utf-8", "replace")

    def close(self):
        try:
            self._frame(0x8, b"")
            self.sock.close()
        except Exception:
            pass


# ------------------------------ CDP ------------------------------
class CDP:
    def __init__(self, ws_url):
        self.ws = WS(ws_url)
        self.n = 0

    def call(self, method, **params):
        self.n += 1
        mid = self.n
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method} 失败：{msg['error']}")
                return msg.get("result", {})

    def js(self, expr, await_promise=False):
        r = self.call("Runtime.evaluate", expression=expr,
                      returnByValue=True, awaitPromise=await_promise)
        if r.get("exceptionDetails"):
            d = r["exceptionDetails"]
            desc = (d.get("exception") or {}).get("description") or d.get("text") or "未知异常"
            raise RuntimeError("JS 异常：" + str(desc)[:300])
        return r.get("result", {}).get("value")

    def close(self):
        self.ws.close()

    def screenshot(self, clip=None, beyond=True, fmt="png"):
        """截一张 PNG。clip = {x, y, width, height, scale}，坐标是页面 CSS 像素。"""
        params = {"format": fmt}
        if clip:
            params["clip"] = clip
        if beyond:
            params["captureBeyondViewport"] = True
        r = self.call("Page.captureScreenshot", **params)
        return base64.b64decode(r["data"])


def attach(part="chaoxing", port=PORT):
    """挑一个网页标签页：优先 URL 含 part 的，其次任意 http 页面，最后才退回其它页。"""
    pages = [t for t in http_json("/json", port) if t.get("type") == "page"]
    http_pages = [t for t in pages if (t.get("url") or "").startswith("http")]
    pool = http_pages or pages
    if not pool:
        raise RuntimeError("没有可用的标签页")
    target = next((t for t in pool if part and part in (t.get("url") or "")), pool[0])
    return CDP(target["webSocketDebuggerUrl"])


def list_pages(part="chaoxing", port=PORT):
    """列出可用的网页标签（URL 含 part 的排在前面）。"""
    pages = [t for t in http_json("/json", port) if t.get("type") == "page"]
    pages = [t for t in pages if (t.get("url") or "").startswith("http")]
    if part:
        pages.sort(key=lambda t: 0 if part in (t.get("url") or "") else 1)
    return pages


def new_tab(url, port=PORT):
    """用 DevTools HTTP 接口开一个新标签（浏览器必须已经在调试端口上）。"""
    from urllib.parse import quote
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/json/new?{quote(url, safe='')}", method="PUT")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def attach_target(target_id, port=PORT):
    """连到指定 id 的标签页（避免多个标签时连错）。"""
    for t in http_json("/json", port):
        if t.get("id") == target_id and t.get("webSocketDebuggerUrl"):
            return CDP(t["webSocketDebuggerUrl"])
    raise RuntimeError(f"标签页 {target_id} 不存在（可能已关闭）")


# ------------------------------ 探测 ------------------------------
PROBE_JS = r"""
(() => {
  const short = (s, n) => (s || '').replace(/\s+/g, ' ').trim().slice(0, n);
  const info = el => ({
    tag: el.tagName.toLowerCase(),
    cls: short(String(el.className || ''), 50),
    id: el.id || '',
    txt: short(el.innerText, 28)
  });
  const vids = [...document.querySelectorAll('video')].map(v => ({
    src: short(v.currentSrc || v.src, 60),
    t: +v.currentTime.toFixed(1), d: +(v.duration || 0).toFixed(1),
    paused: v.paused, ended: v.ended, readyState: v.readyState
  }));
  const btns = [...document.querySelectorAll('button,a,[class*=btn],[class*=Btn],[role=button]')]
      .filter(e => short(e.innerText, 40)).slice(0, 40).map(info);
  const lis = [...document.querySelectorAll('li,[class*=chapter],[class*=catalog],[class*=list] li')]
      .filter(e => short(e.innerText, 40)).slice(0, 30).map(info);
  return JSON.stringify({
    url: location.href, title: document.title,
    iframes: [...document.querySelectorAll('iframe')].slice(0, 8)
        .map(f => ({id: f.id, cls: short(f.className, 40), src: short(f.src, 80)})),
    videos: vids, buttons: btns, list: lis,
    bodyLen: (document.body ? document.body.innerText.length : 0)
  }, null, 1);
})()
"""


def probe():
    cdp = attach()
    data = json.loads(cdp.js(PROBE_JS))
    print("URL  :", data["url"])
    print("标题 :", data["title"])
    print("正文 :", data["bodyLen"], "字")
    print("\n<video>:", json.dumps(data["videos"], ensure_ascii=False) or "无")
    print("\niframe:")
    for f in data["iframes"]:
        print("  ", f)
    print("\n按钮/链接:")
    for b in data["buttons"]:
        print(f"   {b['tag']:6s} {b['txt']!r:32s} id={b['id']!r} cls={b['cls']!r}")
    print("\n列表项:")
    for b in data["list"]:
        print(f"   {b['tag']:6s} {b['txt']!r:40s} cls={b['cls']!r}")
    cdp.close()


def video_state():
    cdp = attach()
    v = cdp.js("""(() => { const v = document.querySelector('video');
        return v ? JSON.stringify({t: v.currentTime, d: v.duration, paused: v.paused,
                                   ended: v.ended, rs: v.readyState}) : 'null'; })()""")
    print("video:", v)
    cdp.close()


def main():
    argv = sys.argv[1:]
    if not argv:
        print(__doc__)
        return
    cmd = argv[0]
    if cmd == "--start":
        url = argv[1] if len(argv) > 1 else None
        profile = "debug"
        if "--default-profile" in argv:
            profile = "default"
        start_browser(url, profile=profile)
        print("已启动，端口", PORT)
        if profile == "debug":
            print("首次使用：在这个窗口里登录一次超星，之后 cookie 会留在", DEBUG_PROFILE)
    elif cmd == "--probe":
        probe()
    elif cmd == "--state":
        video_state()
    elif cmd == "--js":
        cdp = attach()
        print(cdp.js(argv[1], await_promise="--await" in argv))
        cdp.close()
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
