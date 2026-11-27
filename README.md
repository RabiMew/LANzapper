# LANzapper

**轻量级局域网手机遥控 PC 视频播放器工具** | *Lightweight LAN Phone Remote Control for PC Video Players*

在床上、沙发上或外接大屏看动漫、电影时，无需起身碰鼠标键盘——PC 端运行轻量后台服务，手机浏览器扫码即连（零 App 安装，支持 PWA 添加至主屏幕），纯黑 OLED 护眼界面支持盲操手势、一键跳 OP、字幕/音轨秒切、名场面截图回传、虚拟触控板、本地选集与定时休眠。

---

## 核心特性 (Features)

- **零安装扫码即连 (Zero-Install PWA)**：PC 端启动后自动识别真实局域网 IP 并生成带 Token 的二维码；手机浏览器扫码直达，支持添加至主屏幕沉浸全屏运行。
- **OLED 纯黑暗光护眼与盲操体验**：`#000000` 纯黑背景 + 低饱和度强调色，底部高频金刚区 + 中部盲操手势板（左右滑动快进退、右侧上下调音量、双击暂停/播放、长按 `2.0x` 倍速松手恢复）。
- **追番 / 观影特化功能**：
  - **一键跳过 OP/ED**：默认 `+85s`，可在网页设置中自定义时长并持久化。
  - **字幕与音轨切换**：实时读取并选择内封/外挂字幕及多音轨，支持字幕延迟 `±0.1s` 微调与重置。
  - **一键截图回传**：触发播放器截图并保存至 PC，同时在手机端弹出预览与一键下载保存。
  - **本地文件夹选集**：手机端直接浏览 PC 配置的媒体目录，按自然集数排序（`EP2` 排在 `EP10` 前），点击即播。
- **虚拟触控板 & 软键盘**：手机屏幕秒变 PC 触控板（单指移动、轻点左键、双指轻点右键、双指滚轮）与中英文文本输入/常用快捷键（`Esc`、`Enter`、`Space`、`Alt+Tab` 等），轻松处理网页视频弹窗与搜番。
- **定时休眠 / 关屏 / 关机**：支持 `15 / 30 / 60 / 90` 分钟倒计时或 **「播完本集后」** 自动触发 PC 休眠、关屏或关机。
- **多适配器自动识别与无感重连**：
  - 自动按优先级切换 `MPV -> PotPlayer -> VLC -> 全局快捷键 (KeySim)`。
  - 监听 `visibilitychange` 与 `online` 事件，手机锁屏唤醒后毫秒级无感重连 WebSocket，支持可选 Screen Wake Lock 屏幕常亮。
- **安全鉴权 & Windows 系统托盘**：默认开启随机 6 位 Token + 4 位 PIN 码保护（恒定时间校验），支持托盘常驻、右键弹窗扫码、切换适配器/网卡 IP 与开机自启。

---

## 播放器适配能力对比 (Player Adapters)

| 适配器 | 模式值 | 原理 | 后台免焦点 | 双向进度/片名 | 字幕/音轨列表 | 适用场景 |
| :--- | :--- | :--- | :---: | :---: | :---: | :--- |
| **MPV** | `mpv` | JSON IPC（Windows Named Pipe） | ✅ | ✅ | ✅ | **看番首选**，全功能双向精准控制 |
| **PotPlayer** | `potplayer` | Win32 `WM_USER` / `WM_COMMAND` | ✅ | ✅ | 循环切换 | Windows 主流本地播放器，开箱即用 |
| **VLC** | `vlc` | VLC HTTP Web API | ✅ | ✅ | ✅ | 跨平台本地播放器 |
| **全局快捷键** | `keysim` | Win32 `SendInput` + CoreAudio 主音量 | ❌（需焦点） | 单向兜底 | 快捷键 | B站 / YouTube / Netflix / 任意播放器 |

默认使用 `auto` 模式，服务端会自动检测正在运行的播放器（优先级：`MPV > PotPlayer > VLC > KeySim`），也可在手机端顶部胶囊按钮或 PC 托盘菜单随时手动切换。

---

## 快速开始 (Quick Start)

### 环境要求 (Prerequisites)

- **Windows 10 / 11**（完整支持 Win32 键鼠、CoreAudio 音量、PotPlayer IPC 与系统托盘）
- **Python >= 3.11**（已验证兼容 Python 3.11 ~ 3.14）
- **Node.js >= 18**（用于构建前端 PWA 静态资源）

### 1. 安装依赖与构建前端

```powershell
# 克隆仓库
git clone https://github.com/RabiMew/LANzapper.git
cd LANzapper

# 创建并激活 Python 虚拟环境
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 安装后端包（含所有运行依赖）
pip install -e .

# 构建前端并内嵌到 server/lanzapper/static/
python scripts/build.py
```

### 2. 启动服务端

```powershell
# 默认模式（启动 HTTP/WS 服务 + 终端打印二维码 + Windows 系统托盘）
lanzapper
# 或使用模块方式启动
python -m lanzapper
```

打开手机浏览器扫描终端或托盘弹窗中的二维码，或手动访问显示的局域网地址并输入 4 位 PIN 码即可开始遥控！

### 3. 可选：打包单文件 `.exe`

```powershell
pip install -e ".[build]"

# 带控制台窗口（可查看终端二维码与日志）
python scripts/build.py --exe

# 纯托盘无控制台窗口模式
python scripts/build.py --exe --windowed
```

生成的单文件可执行程序位于 `dist/LANzapper.exe`，已自动内嵌前端静态资源。

---

## 命令行参数与环境变量 (CLI & Configuration)

配置文件默认持久化在 `~/.lanzapper/config.json`，支持通过 Web 设置页实时修改；CLI 参数为单次临时覆盖，不会污染已保存的默认配置。

| CLI 参数 | 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `--host` | `LANZAPPER_HOST` | `0.0.0.0` | 监听地址（必须 `0.0.0.0` 才能被手机访问） |
| `--port` | `LANZAPPER_PORT` | `8765` | 监听 TCP 端口 |
| `--adapter` | `LANZAPPER_ADAPTER_MODE` | `auto` | 适配器模式：`auto` / `mpv` / `potplayer` / `vlc` / `keysim` |
| `--ip` | `LANZAPPER_PREFERRED_IP` | 自动优选 | 手动指定用于二维码展示的局域网 IP |
| `--token` | `LANZAPPER_TOKEN` | 随机 6 位 | 固定 URL Token |
| `--pin` | `LANZAPPER_PIN` | 随机 4 位 | 固定 4 位数字 PIN |
| `--no-auth` | `LANZAPPER_REQUIRE_AUTH=false` | 开启鉴权 | 关闭 Token/PIN 校验（仅限可信家庭网络） |
| `--no-tray` | — | 启用托盘 | 无托盘纯命令行模式 |
| `--open-qr` | — | 关闭 | 启动时自动弹出桌面二维码窗口 |
| `--config` | — | `~/.lanzapper/config.json` | 自定义配置文件路径 |
| `--log-level` | — | `warning` | 日志级别：`debug` / `info` / `warning` / `error` |

更多可配置环境变量：`LANZAPPER_SKIP_OP_SECONDS`、`LANZAPPER_MPV_PIPE`、`LANZAPPER_VLC_URL`、`LANZAPPER_VLC_PASSWORD`、`LANZAPPER_MEDIA_DIRS`（用 `;` 分隔多个目录）、`LANZAPPER_SCREENSHOT_DIR`。

---

## 各播放器配置指南 (Player Setup)

### MPV（强烈推荐，完整双向同步）

只需让 MPV 开启 Named Pipe IPC 即可，有两种方式：

1. **永久配置（推荐）**：在 `%APPDATA%\mpv\mpv.conf` 中添加一行：
   ```ini
   input-ipc-server=\\.\pipe\mpvsocket
   ```
2. **命令行临时启动**：
   ```powershell
   mpv --input-ipc-server=\\.\pipe\mpvsocket "D:\Anime\Episode01.mkv"
   ```

若修改了自定义管道名，请在 `~/.lanzapper/config.json` 中同步修改 `mpv_pipe`（或设置 `LANZAPPER_MPV_PIPE`）。

### PotPlayer（开箱即用）

无需任何额外设置！只要 PotPlayer 窗口处于运行状态，LANzapper 会自动通过 Win32 `WM_USER` / `WM_COMMAND` 读取片名、播放状态、总时长/当前进度与音量，并支持后台免焦点控制。

### VLC（开启 HTTP 接口）

1. 打开 VLC → **工具 (Tools)** → **偏好设置 (Preferences)** → 左下角切换到 **全部 (All)**。
2. 进入 **界面 (Interface)** → **主界面 (Main interfaces)**，勾选 **Web**。
3. 展开 **主界面** → **Lua**，在 **Lua HTTP 密码 (Password)** 中填入自定义密码（例如 `lanzapper`），保存并重启 VLC。
4. 在 `~/.lanzapper/config.json` 中设置 `"vlc_password": "lanzapper"`（或启动前设置环境变量 `LANZAPPER_VLC_PASSWORD=lanzapper`），默认连接 `http://127.0.0.1:8080`。

### 网页视频 / 全局通用模式 (`keysim`)

适用于 Bilibili、YouTube、Netflix 等浏览器视频页面或其他未专门适配的播放器：
- 保持播放器窗口处于前台焦点，即可通过 `Space` / `←` / `→` / `F` 等快捷键及 Windows CoreAudio 系统主音量进行遥控。
- 搭配 **「触控板」** Tab，躺着也能移动鼠标关闭弹窗、点选集数或输入片名搜索。

---

## 常见问题排查 (Troubleshooting)

### 1. 手机扫码一直转圈 / 连接超时（Windows 防火墙）

PC 本机访问 `http://127.0.0.1:8765` 正常，但手机同 Wi-Fi 下打不开，通常是 Windows 防火墙拦截了入站连接。请以**管理员身份**运行 PowerShell 放行端口（默认 `8765`）：

```powershell
New-NetFirewallRule -DisplayName "LANzapper" -Direction Inbound -Protocol TCP -LocalPort 8765 -Action Allow
```

### 2. 多网卡 / VPN / WSL / Docker 导致二维码 IP 不对

如果电脑同时运行了 WSL、Hyper-V、Docker、VMware、VirtualBox、Tailscale、ZeroTier 或代理软件的 TUN 模式（Clash / Mihomo 等）：
- LANzapper 会自动过滤 `vEthernet`、`WSL`、`tun`、`tap`、`VMware`、`Clash`、`Mihomo`、`169.254.x.x`、`198.18.x.x` 等虚拟网卡，并优先推荐默认路由对应的物理 `192.168.x.x` / `10.x.x.x` 局域网 IP。
- 如果仍需切换网卡，可直接通过：
  - **系统托盘右键 → 切换网卡 IP**；
  - **手机端设置面板 → 局域网连接与网卡切换**；
  - 或启动时指定 `lanzapper --ip 192.168.1.105`。

### 3. 校园网 / 公共 Wi-Fi / 访客网络无法互通（AP 隔离）

部分路由器或校园网开启了「AP 隔离 / 客户端隔离」，禁止同一 Wi-Fi 下的设备互访。请确保手机与 PC 处于家庭主路由同一网段（PC 插网线 + 手机连同路由 Wi-Fi 通常可互通），或在 Windows 中开启「移动热点」供手机直连。

### 4. 手机锁屏后断连 / 希望屏幕常亮

- 重新点亮屏幕时，前端会自动监听 `visibilitychange` 立即无感重连 WebSocket 并同步最新进度。
- 如需频繁操作（例如连续微调或使用触控板），可点击顶部状态栏的 **常亮图标** 开启浏览器 Screen Wake Lock（依赖浏览器/HTTPS 或支持该 API 的移动端环境）。

---

## 本地开发与测试 (Development & Testing)

```powershell
# 安装开发测试依赖
pip install -e ".[dev]"

# 运行后端单元测试（65 tests，完全隔离系统键鼠/电源操作）
.\.venv\Scripts\pytest server/tests -v

# 启动后端开发服务（无托盘，方便调试）
.\.venv\Scripts\python -m lanzapper --no-tray --port 8765 --token devtoken --pin 1234

# 启动前端 Vite 热更新开发服务器（自动代理 /api 与 /ws -> 127.0.0.1:8765）
cd web
npm install
npm run dev

# 前端类型检查、单元测试与生产构建
npm run typecheck
npm test
npm run build
```

---

## 项目结构 (Project Layout)

```text
LANzapper/
├── LICENSE                     # MIT 开源许可证
├── pyproject.toml              # Python 包元数据与依赖定义
├── scripts/
│   └── build.py                # 前端构建、静态资源内嵌与可选 PyInstaller 打包脚本
├── server/
│   ├── lanzapper/
│   │   ├── main.py             # CLI 入口、启动横幅与 ASCII 二维码
│   │   ├── server.py           # FastAPI HTTP REST + WebSocket 实时广播与 SPA 托管
│   │   ├── protocol.py         # WS/REST 消息协议定义
│   │   ├── auth.py             # Token / PIN 恒定时间鉴权
│   │   ├── network.py          # 多网卡智能过滤排名与二维码生成
│   │   ├── config.py           # JSON 配置持久化、环境变量与临时 CLI 覆盖
│   │   ├── files.py            # 安全本地目录浏览与自然集数排序
│   │   ├── power.py            # 倒计时 / 播完本集自动休眠、关屏、关机
│   │   ├── tray.py             # Windows 系统托盘、二维码弹窗与开机自启
│   │   └── adapters/           # MPV / PotPlayer / VLC / KeySim + Win32 键鼠与 CoreAudio
│   └── tests/                  # 后端 pytest 测试套件
└── web/                        # React + TypeScript + Vite + Tailwind OLED PWA 前端
```

---

## License

本项目基于 [MIT License](LICENSE) 开源许可发布 — Copyright (c) 2026 RabiMew。
