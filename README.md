# 课流 CourseFlow

> 用 CDP 直连浏览器内核，把超星学习通的网课播放、弹题、章节测验串成一条可观察的自动化流水线。

![首页](docs/home.png)

界面用 [Lumo](https://github.com/)（WebView2 内核，零第三方依赖）写成，深色/浅色双主题。

---

## 它做什么

| 模块 | 行为 |
| --- | --- |
| **播放控制** | 自动接管视频播放，倍速 1–16×（默认 2×），进页面自动静音 |
| **跳节** | 站点把任务点标记为「已完成」时立刻跳下一节，不等视频尾巴 |
| **弹题** | 播放中弹出的选择题自动作答并继续播放 |
| **章节测验** | 单选 / 多选 / 判断 / 填空 / 简答；整页截图交给视觉模型，字体混淆也不影响 |
| **线路切换** | 视频下载失败时自动切「公网2 → 公网1」，都失败就退避重试 |
| **断线恢复** | 看门狗只做恢复播放，**绝不主动跳节**（避免误跳未完成的章节） |
| **界面** | 实时状态、章节进度、日志流、可调节奏参数 |

![主控台](docs/console.png)

![设置](docs/settings.png)

---

## 为什么用 CDP 而不是截图比对

传统方案是在屏幕上猜像素，窗口一改大小、页面一滚动就全错。这里直接读 DOM：

```js
document.querySelector('video').ended        // 视频是否播完
document.querySelectorAll('.ans-job-icon')   // 每个任务点的完成状态
nextBtn.click()                              // 精确点“下一节”，不靠坐标
```

截图只用在**一个地方**：章节测验。因为超星用自定义字体做字符混淆（DOM 里是「懝懛交懠」这种字），只有渲染出来的画面才是真题目，所以整页截图交给视觉模型。

---

## 快速开始

### 方式一：直接跑源码

需要 Python 3.10+ 和 Windows 10/11。

```bash
git clone <本仓库地址>
cd CourseFlow
python app.py
```

零第三方依赖：`lumo` 已经内置在 `vendor/` 里，标准库之外不需要任何包。

### 方式二：自己打包 exe

```bash
pip install pyinstaller
python build.py            # → dist/CourseFlow.exe
python make_installer.py   # → dist/CourseFlow-Setup.exe（可选，IExpress 安装包）
```

---

## 配置 API Key

测验和弹题要调用大模型（默认 DeepSeek 的 `deepseek-flash` 视觉模型）。二选一：

**环境变量**（推荐）

```bash
set DEEPSEEK_API_KEY=sk-xxxxxxxx
```

**本地文件**

在项目根目录新建 `_local_key.py`：

```python
API_KEY = "sk-xxxxxxxx"
```

这个文件已经在 `.gitignore` 里。没有配 Key 也能运行，只是跳过 AI 作答并在日志里提示一次。

---

## 使用流程

1. 打开程序 → 点「开始」
2. 没检测到课程页时，会自动拉起一个带调试端口的浏览器并打开登录页
3. 登录超星，进入任意课程的「学生学习页面」
4. 2 秒内自动绑定，之后全自动

自动化使用的是**独立的浏览器配置目录**（`%LOCALAPPDATA%\CourseFlow\edge-profile`），
和你日常用的浏览器登录态互不影响，第一次需要在这个窗口里登录一次。

---

## 可调参数

设置页里的滑块实时生效，对应 `shuake_web.py` 顶部的常量：

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `POLL` | 0.4s | 轮询间隔，越小反应越快 |
| `NEXT_COOLDOWN` | 0.5s | 同一瞬间不连点下一节 |
| `STALL_SECONDS` | 60s | 这么久没进展 → 尝试恢复播放（不跳节） |
| `LOAD_GRACE` | 20s | 切章后等 iframe 挂载的宽限 |
| `UNSUPPORTED_GRACE` | 120s | 文档类任务点无法自动完成时的等待上限 |

其他环境变量：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `COURSEFLOW_CDP_PORT` | 9222 | 调试端口，同时开多个浏览器实例时用 |
| `COURSEFLOW_PROFILE` | 见上 | 自动化专用浏览器配置目录 |

---

## 目录结构

```
CourseFlow/
├─ app.py              # Lumo 界面 + 状态机壳
├─ ui/                 # index.html / app.css / app.js
├─ shuake_web.py       # 核心：DOM 状态机、跳节判定、答题
├─ web_agent.py        # 手写 WebSocket 的 CDP 客户端（纯标准库）
├─ build.py            # PyInstaller 打包
├─ make_installer.py   # IExpress 安装包
├─ vendor/lumo/        # 内置的 Lumo GUI 库（MIT）
└─ docs/               # 截图
```

---

## 已知限制

- **倍速上限受站点校验影响。** 超星按真实时间校验观看进度，超过 2× 时进度可能被判无效（表现为进度回退）。程序检测到会退回 1× 把这一节跑完，「安全模式」可以固定 1×。
- **简答题需要老师批阅**，提交后任务点可能仍显示未完成，程序提交成功即视为完成，不会重复提交。
- **文档 / 附件类任务点**无法自动完成，等待 `UNSUPPORTED_GRACE` 后会记录日志并跳过。
- 只适配**超星学习通**页面结构；站点改版可能导致选择器失效，需要更新 `shuake_web.py` 里的 JS 常量。
- 目前只测试过 Windows + Edge（Chromium 内核）。

---

## 免责声明

本项目仅用于**个人学习与技术研究**（浏览器自动化、CDP 协议、DOM 状态机）。

- 自动化观看、自动答题可能违反学校的学术规范与平台的服务条款，**由此产生的一切后果由使用者自行承担**。
- 作者不对因使用本工具导致的成绩、账号或学籍问题负责。
- 请勿用于代刷、售卖或其他商业用途。

如果你要的只是学习效率，建议把里面的想法用在**笔记整理、错题回顾**这类不违规的方向上。

---

## 许可证

MIT License，详见 [LICENSE](LICENSE)。

内置的 `vendor/lumo/` 来自 Lumo 项目，同样以 MIT 许可证分发，见 [vendor/lumo/LICENSE](vendor/lumo/LICENSE)。
