"""``lumo`` command line: new / dev / run / build / doctor.

The build step is deliberately boring: it generates a PyInstaller spec that
bundles the two runtime assets Lumo needs and nothing else.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time

from ._edge import runtime_version
from ._paths import bundle_dir

SKIP_MODULES = [
    "tkinter", "unittest", "pydoc", "doctest", "pdb", "test", "distutils",
    "setuptools", "pip", "wheel", "lib2to3", "asyncio.windows_events",
    "multiprocessing.pool", "xmlrpc", "sqlite3.test",
]

ENTRY_CANDIDATES = ("app.py", "main.py", "__main__.py", "run.py")


# --------------------------------------------------------------------------- new
SCAFFOLD_APP = '''"""%(title)s — 由 `lumo new` 生成。"""

from lumo import App, ui, h

app = App("%(title)s", size=(980, 660), accent="#5eead4")

count = app.state(0, "count")


@app.expose
def add(n: int = 1) -> int:
    """页面里：await lumo.call('add', 1)"""
    count.value = int(count.value) + int(n)
    return count.value


@app.on("ready")
def _ready() -> None:
    app.toast("欢迎使用 Lumo", "success")


app.render(
    ui.page(
        ui.badge("LUMO", "accent"),
        ui.title("%(title)s", 1),
        ui.muted("改这个文件，界面立刻变。"),
        ui.divider(),
        ui.row(
            ui.button("+1", on_click=lambda: add(1), kind="primary"),
            h.span("0", data_bind="count", class_="lumo-h2 lumo-mono"),
            gap=3,
        ),
        narrow=True,
    )
)

if __name__ == "__main__":
    raise SystemExit(app.run())
'''

SCAFFOLD_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>{title}</title>
  <link rel="stylesheet" href="style.css">
</head>
<body>
  <main class="wrap">
    <div class="badge">LUMO</div>
    <h1>{title}</h1>
    <p class="sub">这里就是普通网页：HTML、CSS、JS 全都可用。</p>

    <div class="card">
      <div class="row">
        <input id="name" value="世界" spellcheck="false">
        <button id="go">调用 Python</button>
      </div>
      <pre id="out">等待调用…</pre>
    </div>
  </main>
  <script src="app.js"></script>
</body>
</html>
"""

SCAFFOLD_JS = """const out = document.getElementById('out');
const name = document.getElementById('name');

document.getElementById('go').addEventListener('click', async () => {
  const result = await lumo.call('greet', name.value);
  out.textContent = result;
  lumo.toast('已从 Python 返回', 'success');
});

lumo.on('ready', (payload) => {
  out.textContent = '运行时已就绪 · ' + JSON.stringify(payload);
});
"""

SCAFFOLD_CSS = """:root { color-scheme: dark; }

body {
  margin: 0;
  min-height: 100vh;
  display: grid;
  place-items: center;
  font-family: "Segoe UI Variable Text", "Microsoft YaHei UI", system-ui, sans-serif;
  color: #eef2fb;
}

.wrap { width: min(680px, 88vw); padding: 40px 0; }
.badge {
  display: inline-block;
  font: 600 11px/1 ui-monospace, monospace;
  letter-spacing: .16em;
  color: #5eead4;
  border: 1px solid #5eead455;
  background: #5eead414;
  padding: 7px 12px;
  border-radius: 99px;
}
h1 { font-size: 40px; letter-spacing: -.03em; margin: 18px 0 8px; }
.sub { color: #eef2fbaa; margin: 0 0 24px; }

.card {
  border: 1px solid #ffffff18;
  background: #ffffff0a;
  border-radius: 14px;
  padding: 18px;
  backdrop-filter: blur(18px);
}
.row { display: flex; gap: 10px; }
input {
  flex: 1; height: 34px; padding: 0 12px;
  color: inherit; background: #ffffff0d;
  border: 1px solid #ffffff18; border-radius: 9px;
  font: inherit;
}
input:focus { outline: none; border-color: #5eead499; }
button {
  height: 34px; padding: 0 16px; border: 0; border-radius: 9px;
  background: #5eead4; color: #04231f; font: 600 13px/1 inherit;
  cursor: pointer;
}
button:active { transform: scale(.97); }
pre {
  margin: 14px 0 0; padding: 12px 14px; min-height: 44px;
  font: 12.5px/1.6 ui-monospace, monospace;
  color: #eef2fbaa;
  background: #0000002e;
  border: 1px dashed #ffffff26;
  border-radius: 10px;
  white-space: pre-wrap;
}
"""

SCAFFOLD_BACKEND = '''"""%(title)s 的 Python 侧。"""

from lumo import App

app = App("%(title)s", size=(900, 620), ui="ui")


@app.expose
def greet(name: str = "世界") -> str:
    return f"你好，{name}！这条消息来自 Python。"


if __name__ == "__main__":
    raise SystemExit(app.run())
'''

GITIGNORE = """build/
dist/
__pycache__/
*.pyc
*.spec
"""


def cmd_new(args: argparse.Namespace) -> int:
    target = os.path.abspath(args.name)
    if os.path.exists(target) and os.listdir(target) and not args.force:
        print(f"目录已存在且非空：{target}\n用 --force 覆盖。", file=sys.stderr)
        return 1
    os.makedirs(target, exist_ok=True)
    title = args.title or os.path.basename(target)

    if args.python_only:
        _write(os.path.join(target, "app.py"), SCAFFOLD_APP % {"title": title})
    else:
        os.makedirs(os.path.join(target, "ui"), exist_ok=True)
        _write(os.path.join(target, "app.py"), SCAFFOLD_BACKEND % {"title": title})
        _write(os.path.join(target, "ui", "index.html"), SCAFFOLD_HTML.format(title=title))
        _write(os.path.join(target, "ui", "app.js"), SCAFFOLD_JS)
        _write(os.path.join(target, "ui", "style.css"), SCAFFOLD_CSS)

    _write(os.path.join(target, ".gitignore"), GITIGNORE)
    _write(os.path.join(target, "README.md"), _readme(title))

    print(f"已创建 {title} → {target}")
    print("\n下一步：")
    print(f"  cd {os.path.basename(target)}")
    print("  lumo dev")
    print("  lumo build")
    return 0


def _readme(title: str) -> str:
    return f"""# {title}

用 [Lumo](https://pypi.org/project/lumo-gui/) 构建的桌面应用。

```bash
lumo dev      # 开发模式（热重载 + DevTools）
lumo run      # 正常运行
lumo build    # 打包成 exe
```

- `app.py` —— Python 逻辑，`@app.expose` 的函数可被页面调用
- `ui/` —— HTML / CSS / JS，随你写
"""


def _write(path: str, content: str) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)


# ------------------------------------------------------------------- run / dev
def cmd_dev(args: argparse.Namespace) -> int:
    os.environ["LUMO_DEV"] = "1"
    return _run_target(args, dev=True)


def cmd_run(args: argparse.Namespace) -> int:
    return _run_target(args, dev=False)


def _run_target(args: argparse.Namespace, dev: bool) -> int:
    entry = _find_entry(args.target)
    if not entry:
        print("找不到入口文件（app.py / main.py / __main__.py）", file=sys.stderr)
        return 1
    env = dict(os.environ)
    if dev:
        env["LUMO_DEV"] = "1"
    print(f"[lumo] {'dev' if dev else 'run'} → {entry}")
    return subprocess.call([sys.executable, entry], env=env)


def _find_entry(target: str) -> str | None:
    path = os.path.abspath(target or ".")
    if os.path.isfile(path):
        return path
    for name in ENTRY_CANDIDATES:
        candidate = os.path.join(path, name)
        if os.path.isfile(candidate):
            return candidate
    return None


# ----------------------------------------------------------------------- build
def cmd_build(args: argparse.Namespace) -> int:
    entry = _find_entry(args.target)
    if not entry:
        print("找不到入口文件（app.py / main.py / __main__.py）", file=sys.stderr)
        return 1
    if not _has_pyinstaller():
        print(
            "需要 PyInstaller：\n  python -m pip install pyinstaller",
            file=sys.stderr,
        )
        return 2

    project = os.path.dirname(entry) if os.path.isfile(entry) else entry
    package = bundle_dir()
    name = args.name or _safe(os.path.splitext(os.path.basename(entry))[0])
    out_dir = os.path.join(project, args.out)
    work_dir = os.path.join(project, "build", ".pyinstaller")
    spec_dir = os.path.join(project, "build")

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--name", name,
        "--distpath", out_dir,
        "--workpath", work_dir,
        "--specpath", spec_dir,
        "--add-data", f"{package / 'runtime'};lumo/runtime",
        "--add-data", f"{package / '_native'};lumo/_native",
        "--hidden-import", "lumo",
    ]
    cmd += ["--onedir"] if args.onedir else ["--onefile"]
    cmd += ["--windowed"] if args.windowed else ["--console"]
    if args.icon:
        cmd += ["--icon", os.path.abspath(args.icon)]
    for module in SKIP_MODULES:
        cmd += ["--exclude-module", module]
    # Ship the app's own static files (screen assets, ui/, templates…).
    for extra in ("ui", "static", "assets"):
        directory = os.path.join(project, extra)
        if os.path.isdir(directory):
            cmd += ["--add-data", f"{os.path.abspath(directory)};{extra}"]
    if project != ".":
        cmd += ["--paths", os.path.abspath(project)]
    cmd.append(os.path.abspath(entry))

    print("[lumo] " + " ".join(cmd[:8]) + " …")
    started = time.perf_counter()
    result = subprocess.call(cmd, cwd=project)
    if result != 0:
        print("打包失败。", file=sys.stderr)
        return result

    elapsed = time.perf_counter() - started
    produced = _report_output(out_dir, name, elapsed)
    return 0 if produced else 1


def _report_output(out_dir: str, name: str, elapsed: float) -> bool:
    exe = os.path.join(out_dir, name + ".exe")
    folder = os.path.join(out_dir, name)
    if os.path.isfile(exe):
        size = os.path.getsize(exe) / 1e6
        print(f"\n[lumo] 完成：{exe}")
        print(f"[lumo] 体积 {size:.1f} MB · 打包耗时 {elapsed:.1f}s")
        return True
    if os.path.isdir(folder):
        total = sum(
            os.path.getsize(os.path.join(root, f))
            for root, _d, files in os.walk(folder)
            for f in files
        )
        print(f"\n[lumo] 完成：{folder}")
        print(f"[lumo] 体积 {total / 1e6:.1f} MB · 打包耗时 {elapsed:.1f}s")
        return True
    print("没有找到产物。", file=sys.stderr)
    return False


def _has_pyinstaller() -> bool:
    try:
        import PyInstaller  # noqa: F401
        return True
    except Exception:
        return False


def _safe(text: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in text) or "app"


# ---------------------------------------------------------------------- doctor
def cmd_doctor(args: argparse.Namespace) -> int:
    report = {
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "platform": sys.platform,
        "webview2_runtime": runtime_version(),
        "pyinstaller": _pyinstaller_version(),
        "package_dir": str(bundle_dir()),
        "assets": {
            "lumo.js": (bundle_dir() / "runtime" / "lumo.js").exists(),
            "lumo.css": (bundle_dir() / "runtime" / "lumo.css").exists(),
            "WebView2Loader.x64.dll": (bundle_dir() / "_native" / "WebView2Loader.x64.dll").exists(),
        },
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    ok = True
    print("Lumo doctor")
    print("-" * 46)
    print(f"  Python            {report['python']}")
    print(f"  解释器            {report['executable']}")
    print(f"  平台              {report['platform']}")
    runtime = report["webview2_runtime"]
    print(f"  WebView2 运行时   {runtime or '缺失'}")
    ok = ok and bool(runtime)
    print(f"  PyInstaller       {report['pyinstaller'] or '未安装（打包需要）'}")
    print(f"  资源目录          {report['package_dir']}")
    for name, present in report["assets"].items():
        print(f"    [{'ok' if present else 'MISSING'}]  {name}")
        ok = ok and present
    print("-" * 46)
    print("结论：" + ("一切就绪" if ok else "存在问题，请先修复上面标记 MISSING 的项"))
    return 0 if ok else 1


def _pyinstaller_version() -> str | None:
    try:
        import PyInstaller
        return getattr(PyInstaller, "__version__", "installed")
    except Exception:
        return None


# ------------------------------------------------------------------------ main
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lumo",
        description="Lumo —— 零依赖的现代 Python 桌面界面库",
    )
    sub = parser.add_subparsers(dest="command")

    p_new = sub.add_parser("new", help="创建新项目")
    p_new.add_argument("name", help="项目目录")
    p_new.add_argument("--title", help="应用标题")
    p_new.add_argument("--python-only", action="store_true", help="只生成 Python 组件版")
    p_new.add_argument("--force", action="store_true")
    p_new.set_defaults(func=cmd_new)

    for name, func, text in (
        ("dev", cmd_dev, "开发模式：热重载 + DevTools"),
        ("run", cmd_run, "正常运行"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("target", nargs="?", default=".")
        p.set_defaults(func=func)

    p_build = sub.add_parser("build", help="打包成可执行文件")
    p_build.add_argument("target", nargs="?", default=".")
    p_build.add_argument("--name", help="输出文件名")
    p_build.add_argument("--icon", help="图标 .ico")
    p_build.add_argument("--onedir", action="store_true",
                         help="输出文件夹而非单文件（启动更快，占用更大）")
    p_build.add_argument("--console", dest="windowed", action="store_false", help="保留控制台窗口")
    p_build.add_argument("--include-source", action="store_true", help="把源码一并打进包里")
    p_build.add_argument("--out", default="dist", help="输出目录")
    p_build.set_defaults(func=cmd_build, windowed=True)

    p_doc = sub.add_parser("doctor", help="检查环境")
    p_doc.add_argument("--json", action="store_true")
    p_doc.set_defaults(func=cmd_doctor)

    p_ver = sub.add_parser("version", help="显示版本")
    p_ver.set_defaults(func=lambda a: print(__import__("lumo").__version__) or 0)

    return parser


def main(argv: list[str] | None = None) -> int:
    _force_utf8()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    return int(args.func(args) or 0)


def _force_utf8() -> None:
    """Windows consoles default to a legacy code page; never crash on output."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


if __name__ == "__main__":
    raise SystemExit(main())
