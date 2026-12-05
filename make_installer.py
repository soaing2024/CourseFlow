# -*- coding: utf-8 -*-
"""生成安装包：payload + IExpress SED → dist/CoursePilot-Setup.exe"""

from __future__ import annotations

import os
import shutil
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
PAYLOAD = os.path.join(HERE, "installer", "payload")
DIST = os.path.join(HERE, "dist")
EXE = os.path.join(DIST, "CourseFlow.exe")
SETUP = os.path.join(DIST, "CourseFlow-Setup.exe")

INSTALL_PS1 = r"""$ErrorActionPreference = 'Stop'

$src = Join-Path $PSScriptRoot 'CourseFlow.exe'
$dir = Join-Path $env:LOCALAPPDATA 'Programs\CourseFlow'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$exe = Join-Path $dir 'CourseFlow.exe'
Copy-Item $src $exe -Force

# 卸载脚本一起装进去
Copy-Item (Join-Path $PSScriptRoot 'uninstall.ps1') (Join-Path $dir 'uninstall.ps1') -Force

# 桌面 + 开始菜单快捷方式
$ws = New-Object -ComObject WScript.Shell
$links = @(
  (Join-Path ([Environment]::GetFolderPath('Desktop')) '课流.lnk'),
  (Join-Path ([Environment]::GetFolderPath('StartMenu')) 'Programs\课流.lnk')
)
foreach ($path in $links) {
  $s = $ws.CreateShortcut($path)
  $s.TargetPath = $exe
  $s.WorkingDirectory = $dir
  $s.IconLocation = "$exe,0"
  $s.Description = '课流 CourseFlow'
  $s.Save()
}

# 控制面板 → 应用 里的卸载项
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\CourseFlow'
New-Item -Path $key -Force | Out-Null
Set-ItemProperty -Path $key -Name DisplayName -Value '课流 CourseFlow'
Set-ItemProperty -Path $key -Name DisplayVersion -Value '1.0.0'
Set-ItemProperty -Path $key -Name Publisher -Value 'Course Pilot'
Set-ItemProperty -Path $key -Name InstallLocation -Value $dir
Set-ItemProperty -Path $key -Name DisplayIcon -Value $exe
Set-ItemProperty -Path $key -Name UninstallString -Value "powershell -NoProfile -ExecutionPolicy Bypass -File `"$dir\uninstall.ps1`""
New-ItemProperty -Path $key -Name NoModify -Value 1 -PropertyType DWord -Force | Out-Null
New-ItemProperty -Path $key -Name NoRepair -Value 1 -PropertyType DWord -Force | Out-Null

Start-Process $exe
"""

UNINSTALL_PS1 = r"""$ErrorActionPreference = 'SilentlyContinue'
$dir = Join-Path $env:LOCALAPPDATA 'Programs\CourseFlow'

Get-Process CourseFlow -ErrorAction SilentlyContinue | Stop-Process -Force
Remove-Item (Join-Path ([Environment]::GetFolderPath('Desktop')) '课流.lnk') -Force
Remove-Item (Join-Path ([Environment]::GetFolderPath('StartMenu')) 'Programs\课流.lnk') -Force
Remove-Item 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\CourseFlow' -Recurse -Force
Start-Sleep -Milliseconds 300
Remove-Item $dir -Recurse -Force
"""

INSTALL_CMD = """@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
exit
"""

SED = """[Version]
Class=IEXPRESS
SEDVersion=3
[Options]
PackagePurpose=InstallApp
ShowInstallProgramWindow=1
HideExtractAnimation=1
UseLongFileName=1
InsideCompressed=0
CAB_FixedSize=0
CAB_ResvCodeSigning=0
RebootMode=N
InstallPrompt=
DisplayLicense=
FinishMessage=
TargetName={setup}
FriendlyName=CourseFlow Setup
AppLaunched=install.cmd
PostInstallCmd=<None>
AdminQuietInstCmd=
UserQuietInstCmd=
SourceFiles=SourceFiles
[Strings]
FILE0="CourseFlow.exe"
FILE1="install.cmd"
FILE2="install.ps1"
FILE3="uninstall.ps1"
[SourceFiles]
SourceFiles0={payload}\\

[SourceFiles0]
%FILE0%=
%FILE1%=
%FILE2%=
%FILE3%=
"""


def write(path: str, text: str, bom: bool = False) -> None:
    with open(path, "w", encoding="utf-8-sig" if bom else "utf-8", newline="\r\n") as fh:
        fh.write(text)


def main() -> int:
    if not os.path.isfile(EXE):
        raise SystemExit("先跑 build.py 生成 dist/CourseFlow.exe")

    shutil.rmtree(PAYLOAD, ignore_errors=True)
    os.makedirs(PAYLOAD, exist_ok=True)
    shutil.copy2(EXE, os.path.join(PAYLOAD, "CourseFlow.exe"))
    write(os.path.join(PAYLOAD, "install.cmd"), INSTALL_CMD)
    write(os.path.join(PAYLOAD, "install.ps1"), INSTALL_PS1, bom=True)      # PS5.1 需要 BOM 才认中文
    write(os.path.join(PAYLOAD, "uninstall.ps1"), UNINSTALL_PS1, bom=True)

    sed_path = os.path.join(HERE, "installer", "setup.sed")
    write(sed_path, SED.format(setup=SETUP, payload=PAYLOAD))

    if os.path.exists(SETUP):
        os.remove(SETUP)
    print("[installer] 调用 iexpress 打包 …", flush=True)
    rc = subprocess.call(["iexpress", "/N", sed_path])
    if rc != 0 or not os.path.isfile(SETUP):
        print(f"[installer] 失败 rc={rc}", flush=True)
        return 1
    print(f"[installer] 完成：{SETUP}  {os.path.getsize(SETUP) / 1e6:.1f} MB", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
