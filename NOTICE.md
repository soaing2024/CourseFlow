# 第三方组件

## vendor/lumo/

- 项目：Lumo（`lumo-gui` 0.3.1）
- 用途：Windows 桌面窗口 + WebView2 渲染 + Python↔JS 桥
- 许可证：MIT（见 `vendor/lumo/LICENSE`）
- 说明：为了做到「标准库之外零依赖」，这里直接内置了一份源码副本。
  如需升级，用 pip 装新版本后覆盖该目录即可。

## 运行环境依赖（非源码依赖）

- Microsoft Edge 或其它 Chromium 内核浏览器（自动化通过 CDP 驱动）
- Microsoft Edge WebView2 Runtime（Windows 11 自带；Windows 10 一般随 Edge 已安装）
