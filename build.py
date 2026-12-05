# -*- coding: utf-8 -*-
"""
把 lumo_app 打包成单文件 exe（PyInstaller）。

和 `lumo build` 的区别只有两处：
  · 多带 --paths 指向 shuake_web.py / web_agent.py 所在的目录
  · 多带两个 --hidden-import

用法：
    python lumo_app/build.py                # → lumo_app/dist/网课托管.exe
    python lumo_app/build.py --name CoursePilot
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
# 仓库布局里 app.py 和 shuake_web.py 同级；lumo_app 子目录布局时在上层
APP_DIR = HERE if os.path.isfile(os.path.join(HERE, "shuake_web.py")) else os.path.dirname(HERE)
NAME = "CourseFlow"                      # ASCII 文件名，安装包/SFX 更稳
OUT = os.path.join(HERE, "dist")
WORK = os.path.join(HERE, "build", ".pyinstaller")
SPEC = os.path.join(HERE, "build")

# 仓库里 lumo 放在 vendor/ 下，打包时要能找到
VENDOR = os.path.join(HERE, "vendor")
if os.path.isdir(VENDOR) and VENDOR not in sys.path:
    sys.path.insert(0, VENDOR)

SKIP = ["tkinter", "unittest", "pydoc", "doctest", "pdb", "test", "distutils",
        "setuptools", "pip", "wheel", "lib2to3", "xmlrpc"]


def main() -> int:
    global NAME
    if "--name" in sys.argv:
        NAME = sys.argv[sys.argv.index("--name") + 1]

    import lumo
    pkg = os.path.dirname(os.path.abspath(lumo.__file__))

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--name", NAME,
        "--distpath", OUT,
        "--workpath", WORK,
        "--specpath", SPEC,
        "--onefile",
        "--windowed",
        # Lumo 的运行时资源（JS/CSS + WebView2Loader.dll）
        "--add-data", f"{os.path.join(pkg, 'runtime')};lumo/runtime",
        "--add-data", f"{os.path.join(pkg, '_native')};lumo/_native",
        "--hidden-import", "lumo",
        # 我们的界面与被复用的逻辑
        "--add-data", f"{os.path.join(HERE, 'ui')};ui",
        "--hidden-import", "shuake_web",
        "--hidden-import", "web_agent",
        "--paths", APP_DIR,
    ]
    for m in SKIP:
        cmd += ["--exclude-module", m]
    icon = os.path.join(HERE, "icon.ico")
    if os.path.isfile(icon):
        cmd += ["--icon", icon]
    cmd.append(os.path.join(HERE, "app.py"))

    print("[build] " + " ".join(cmd[:10]) + " …", flush=True)
    t0 = time.perf_counter()
    rc = subprocess.call(cmd, cwd=HERE)
    if rc != 0:
        print("[build] 失败", file=sys.stderr)
        return rc

    exe = os.path.join(OUT, NAME + ".exe")
    if os.path.isfile(exe):
        print(f"[build] 完成：{exe}  "
              f"{os.path.getsize(exe) / 1e6:.1f} MB  "
              f"{time.perf_counter() - t0:.0f}s")
        return 0
    print("[build] 没找到产物", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
