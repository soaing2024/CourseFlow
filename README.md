# 课流 CourseFlow —— 超星学习通自动刷课

> **超星学习通自动刷课**桌面工具。自动播放网课、自动跳下一节、自动答弹题和章节测验，全程可视化。

课流（CourseFlow）是一个开源的**超星学习通自动刷课**客户端，用 Chrome DevTools Protocol 直连浏览器内核，
靠读 DOM 判断任务点状态，不靠截图比对像素。界面用 Lumo（WebView2 内核）写成，
Windows 下双击即用。

![首页](docs/home.png)

---

## 这个自动刷课工具能做什么

| 模块 | 行为 |
| --- | --- |
| **自动刷课** | 自动播放视频、自动跳到下一节、自动处理章节间的各种阻挡 |
| **自动跳节** | 站点把任务点标记为「已完成」时立刻跳下一节，不等视频尾巴 |
| **自动答弹题** | 播放中弹出的选择题自动作答并继续播放 |
| **自动答测验** | 章节测验支持单选 / 多选 / 判断 / 填空 / 简答；整页截图交给视觉模型，字体混淆也不影响 |
| **自动换线路** | 视频下载失败时切「公网2 → 公网1」，都失败就退避重试 |
| **自动恢复** | 播放卡住时自动恢复，看门狗只恢复播放、**绝不误跳未完成的章节** |
| **可调节奏** | 轮询间隔、跳节冷却、看门狗超时等参数实时生效 |

![主控台](docs/console.png)

![设置](docs/settings.png)

---

## 为什么刷课要用 CDP 而不是截图比对

传统刷课脚本是在屏幕上猜像素，窗口一改大小、页面一滚就全错。课流直接读 DOM：

```js
document.querySelector('video').ended        // 视频是否播完
document.querySelectorAll('.ans-job-icon')   // 每个任务点的完成状态
nextBtn.click()                              // 精确点“下一节”，不靠坐标
```

截图只用在一个地方：**章节测验**。超星用自定义字体做字符混淆（DOM 里是「懝懛交懠」这种字），
只有渲染出来的画面才是真题目，所以整页截图交给视觉模型识别。

---

## 下载安装（推荐）

到 [Releases](https://github.com/soaing2024/CourseFlow/releases) 下载：

| 文件 | 说明 |
| --- | --- |
| `CourseFlow-Setup.exe` | 安装版，装到 `%LOCALAPPDATA%\Programs\CourseFlow`，自动建桌面快捷方式 |
| `CourseFlow.exe` | 绿色版，双击即用，不写注册表 |

运行要求：Windows 10 / 11 64 位 + Microsoft Edge + WebView2 运行时（Win11 自带）。

> 安装包没有代码签名，首次运行 Windows SmartScreen 可能提示「未知发布者」，
> 点「更多信息 → 仍要运行」即可。

## 从源码运行

```bash
git clone https://github.com/soaing2024/CourseFlow.git
cd CourseFlow
python app.py
```

需要 Python 3.10+。**零第三方依赖**：`lumo` 已内置在 `vendor/` 里，标准库之外不需要装任何包。

自己打包：

```bash
pip install pyinstaller
python build.py            # → dist/CourseFlow.exe
python make_installer.py   # → dist/CourseFlow-Setup.exe（可选）
```

---

## 配置 API Key（答题功能需要）

自动答题要调用大模型（默认 DeepSeek `deepseek-flash` 视觉模型）。二选一：

**环境变量**（推荐）

```bash
set DEEPSEEK_API_KEY=sk-xxxxxxxx
```

**本地文件**：在程序目录新建 `_local_key.py`

```python
API_KEY = "sk-xxxxxxxx"
```

没配 Key 也能刷课，只是跳过自动答题并在日志里提示一次。

---

## 怎么用

1. 打开课流 → 点「开始」
2. 没检测到课程页时，自动拉起一个带调试端口的浏览器并打开超星登录页
3. 登录学习通，进入任意课程的「学生学习页面」
4. 2 秒内自动绑定，之后全自动刷课

自动化用的是**独立浏览器配置目录**（`%LOCALAPPDATA%\CourseFlow\edge-profile`），
和你日常浏览器的登录态互不影响，第一次需要在这个窗口里登录一次。

---

## 可调参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `POLL` | 0.4s | 轮询间隔，越小反应越快 |
| `NEXT_COOLDOWN` | 0.5s | 同一瞬间不连点下一节 |
| `STALL_SECONDS` | 60s | 这么久没进展 → 尝试恢复播放（不跳节） |
| `LOAD_GRACE` | 20s | 切章后等 iframe 挂载的宽限 |
| `UNSUPPORTED_GRACE` | 120s | 文档类任务点无法自动完成时的等待上限 |

环境变量：`DEEPSEEK_API_KEY`、`COURSEFLOW_CDP_PORT`（默认 9222）、`COURSEFLOW_PROFILE`。

---

## 目录结构

```
CourseFlow/
├─ app.py              # Lumo 界面 + 状态机壳
├─ ui/                 # index.html / app.css / app.js
├─ shuake_web.py       # 核心：DOM 状态机、跳节判定、自动答题
├─ web_agent.py        # 手写 WebSocket 的 CDP 客户端（纯标准库）
├─ build.py            # PyInstaller 打包
├─ make_installer.py   # IExpress 安装包
├─ vendor/lumo/        # 内置的 Lumo GUI 库（MIT）
└─ docs/               # 截图
```

---

## 已知限制

- **倍速受站点校验影响。** 超星按真实时间校验观看进度，超过 2× 时进度可能被判无效，
  程序检测到会退回 1× 把这一节跑完。
- **简答题需要老师批阅**，提交后任务点可能仍显示未完成，程序提交成功即视为完成，不会重复提交。
- **文档 / 附件类任务点**无法自动完成，等待上限后记录日志并跳过。
- 只适配**超星学习通**页面结构；站点改版可能导致选择器失效，需要更新 `shuake_web.py` 里的 JS 常量。
- 目前只测试过 Windows + Edge。

---

## 免责声明

本项目仅用于**个人学习与技术研究**（浏览器自动化、CDP 协议、DOM 状态机）。

- 使用自动刷课工具可能违反学校的学术规范与平台的服务条款，**由此产生的一切后果由使用者自行承担**。
- 作者不对因使用本工具导致的成绩、账号或学籍问题负责。
- 请勿用于代刷、售卖或其他商业用途。

---

## 许可证

MIT License，详见 [LICENSE](LICENSE)。

内置的 `vendor/lumo/` 来自 Lumo 项目，同样以 MIT 分发，见 [vendor/lumo/LICENSE](vendor/lumo/LICENSE)。
