# LANzapper

**轻量级局域网手机遥控 PC 视频播放器工具** | *Lightweight LAN Phone Remote Control for PC Video Players*

在床上、沙发上或外接大屏看动漫、电影、刷 B站/YouTube 时，无需起身碰鼠标键盘——PC 端运行轻量后台服务，手机浏览器扫码即连（零 App 安装，支持 PWA 添加至主屏幕），提供**跟随系统浅色/深色主题**（白天清晰亮色 + 夜间 OLED 纯黑护眼）、**Chrome/Edge 网页视频双向控制扩展**、**8 大播放器模式 + 任意 PC 进程自由绑定（独立进程音量）**、盲操手势、一键跳 OP、字幕/音轨秒切、名场面截图回传、虚拟触控板、本地选集与定时休眠。

*Control local PC media players and browser videos from your phone over LAN with zero mobile app installation. Scan the QR code to launch a responsive PWA remote supporting follow-system Light/Dark themes, a Chrome/Edge MV3 browser bridge extension, 8 player adapters, arbitrary PC process binding with per-process WASAPI volume, gesture seek/volume/2x speed, OP skip, subtitle/audio tracks, screenshot preview/download, virtual touchpad, local episode browser, and sleep timers.*

---

## 核心特性 (Features)

- **零安装扫码即连 (Zero-Install PWA)**：PC 端启动后自动识别真实局域网 IP 并生成带 Token 的二维码；手机浏览器扫码直达，支持添加至主屏幕沉浸全屏运行。
- **跟随系统浅色 / 深色主题 (Follow-System Light & Dark Theme)**：
  - **手机端 PWA**：默认跟随手机系统外观（`跟随系统 / 亮色 / 暗色` 三态切换），亮色模式清爽高对比、暗色模式 `#000000` OLED 纯黑护眼，支持设置页与顶栏/登录页一键切换并持久化。
  - **PC 桌面二维码弹窗**：同步跟随 Windows 系统浅色/深色主题（含原生 DWM 标题栏深浅色适配）、Per-Monitor DPI 感知与 Windows 清晰中文字体（优先 `Microsoft YaHei UI`，告别中文字体挤压重叠），弹窗与托盘菜单均可实时切换主题。
- **Chrome / Edge MV3 浏览器扩展 (`extension/`)**：
  - 通过本地 WebSocket（`/ws/extension`）双向桥接 **Bilibili、YouTube、Netflix、Jellyfin/Emby Web** 及任意 HTML5 `<video>`（支持 Shadow DOM、同源 iframe 与 B 站 `bwp-video`）。
  - 浏览器处于后台或未获焦点时依然可实时同步片名、播放进度、总时长、倍速与字幕，并支持一键截图回传（跨域/DRM 自动回退可见标签页截图）与多标签页切换。
  - 无视频播放时自动让出 `auto` 控制权给本地播放器，播放网页视频时自动接管。
- **更广的播放器生态 + 任意 PC 进程绑定 (Expanded Adapters & Process Picker)**：
  - 内置 `Browser (扩展)`、`MPV`、`PotPlayer`、`MPC-HC / MPC-BE`、`VLC`、`Kodi`、`Target Process (绑定进程)`、`KeySim (全局快捷键)` 共 **8 大适配器 + `auto` 智能检测**。
  - **VLC / MPV 开箱即用**：VLC 自动读取 `%APPDATA%\vlc\vlcrc` HTTP 配置，未开启 Web 接口时自动回退为运行进程检测 + 原生快捷键 + 独立音量（同样支持最小化到托盘的后台播放器）；未开启 IPC 的 `mpv.exe` 亦可直接检测控制。
  - **选择任意 PC 进程 / 窗口**：在手机端「控制模式 → 选择进程」或 PC 托盘「选择目标进程」中直接绑定任意播放器或应用（内置弹弹play、恒星播放器、B站客户端、爱奇艺/腾讯视频/优酷、Jellyfin/Plex、KMPlayer、Chrome/Edge/Firefox 等 **18 套快捷键方案**），自动还原并聚焦窗口，并通过 **Windows WASAPI 独立进程音量** 单独调节目标程序音量而不影响系统总音量。
- **盲操手势 & 追番/观影特化功能**：
  - **中部盲操手势板**：左右滑动快进退、右侧上下调音量、双击暂停/播放、长按 `2.0x` 倍速松手恢复。
  - **一键跳过 OP/ED**：默认 `+85s`，可在网页设置中自定义时长并持久化。
  - **字幕与音轨切换**：实时读取并选择内封/外挂字幕及多音轨，支持字幕延迟 `±0.1s` 微调与重置。
  - **一键截图回传**：触发播放器/网页截图并保存至 PC，同时在手机端弹出预览与一键下载保存。
  - **本地文件夹选集**：手机端直接浏览 PC 配置的媒体目录，按自然集数排序（`EP2` 排在 `EP10` 前），点击即播。
- **虚拟触控板 & 软键盘**：手机屏幕秒变 PC 触控板（单指移动、轻点左键、双指轻点右键、双指滚轮）与中英文文本输入/常用快捷键（`Esc`、`Enter`、`Space`、`Alt+Tab` 等）。
- **定时休眠 / 关屏 / 关机**：支持 `15 / 30 / 60 / 90` 分钟倒计时或 **「播完本集后」** 自动触发 PC 休眠、关屏或关机。
- **安全鉴权 & 无感重连**：默认开启随机 6 位 Token + 4 位 PIN 码保护（恒定时间校验）；监听 `visibilitychange` 与 `online` 事件实现锁屏唤醒毫秒级重连，支持可选 Screen Wake Lock 屏幕常亮与 Windows 开机自启。

---

## 播放器适配能力对比 (Player Adapters)

| 适配器 | 模式值 | 控制原理 | 后台免焦点 | 双向进度/片名 | 字幕/音轨 | 适用场景 |
| :--- | :--- | :--- | :---: | :---: | :---: | :--- |
| **浏览器扩展** | `browser` | MV3 扩展 `/ws/extension`（未装扩展时回退快捷键+进程音量） | ✅（扩展） | ✅（扩展） | ✅（扩展） | **网页视频首选**：Bilibili / YouTube / Netflix / Jellyfin 等 |
| **MPV** | `mpv` | JSON IPC Named Pipe + 零配置窗口回退 | ✅（IPC） | ✅（IPC） | ✅（IPC） | **本地看番首选**，全功能双向精准控制 |
| **PotPlayer** | `potplayer` | Win32 `WM_USER` / `WM_COMMAND` | ✅ | ✅ | 循环切换 | Windows 主流本地播放器，开箱即用 |
| **MPC-HC / BE** | `mpc` | Web Interface (`:13579`) + `MediaPlayerClassicW` `WM_COMMAND` 回退 | ✅ | ✅（Web） | 循环切换 | 经典轻量 Windows 本地播放器 |
| **VLC** | `vlc` | 自动读取 `vlcrc` HTTP API + 零配置运行进程回退 | ✅（HTTP） | ✅（HTTP） | ✅（HTTP） | 开箱即用，未开 Web 接口亦可直接遥控与调独立音量 |
| **Kodi** | `kodi` | JSON-RPC HTTP API (`:8080/jsonrpc`) | ✅ | ✅ | ✅ | 家庭影院 / HTPC 媒体中心 |
| **绑定进程** | `process` | 18 套内置快捷键方案 + 自动聚焦 + WASAPI 独立进程音量 | 音量后台 / 按键聚焦 | 窗口标题+进程音量 | 快捷键 | 弹弹play / 恒星播放器 / B站客户端 / 任意 PC 窗口 |
| **全局快捷键** | `keysim` | Win32 `SendInput` + CoreAudio 系统主音量 | ❌（需焦点） | 单向兜底 | 快捷键 | 通用兜底，控制当前前台窗口 |

默认使用 `auto` 模式，服务端按以下优先级自动选择正在活跃的播放器：
`Browser (扩展有视频) > MPV > PotPlayer > MPC-HC/BE > VLC > Kodi > KeySim`

随时可在手机端顶栏胶囊按钮（**控制模式 / 选择进程**）或 PC 系统托盘菜单中手动切换或绑定任意 PC 进程。

---

## 快速开始 (Quick Start)

### 环境要求 (Prerequisites)

- **Windows 10 / 11**（完整支持 Win32 键鼠、WASAPI 独立进程/系统音量、窗口发现、PotPlayer/MPC 消息与系统托盘）
- **Python >= 3.11**（已验证兼容 Python 3.11 ~ 3.14）
- **Node.js >= 18**（用于构建前端 PWA 静态资源）
- **Chrome / Edge**（可选，用于加载 `extension/` 网页视频双向控制扩展）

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

# 构建前端 PWA 并内嵌到 server/lanzapper/static/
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

生成的单文件可执行程序位于 `dist/LANzapper.exe`，已自动内嵌前端静态资源与全部 v2 适配器模块。

---

## Chrome / Edge 浏览器扩展安装 (Browser Extension Setup)

如需在手机端**双向同步进度、后台免焦点控制** Bilibili / YouTube / Netflix / Jellyfin 等网页视频，推荐加载仓库自带的 Manifest V3 扩展（详见 [extension/README.md](extension/README.md)）：

1. **加载扩展 (Load Unpacked)**：
   - **Chrome**：打开 `chrome://extensions/` → 开启右上角 **开发者模式 (Developer mode)** → 点击 **加载已解压的扩展程序 (Load unpacked)** → 选择仓库内的 `extension/` 目录。
   - **Edge**：打开 `edge://extensions/` → 开启左侧 **开发人员模式 (Developer mode)** → 点击 **加载解压缩的扩展 (Load unpacked)** → 选择仓库内的 `extension/` 目录。
2. **连接本地服务端**：
   - 确保 PC 端已启动 `lanzapper`（默认 `http://127.0.0.1:8765`）。
   - 点击浏览器工具栏的 **LANzapper** 图标打开弹窗（自动跟随系统浅色/深色主题）。
   - 输入 PC 二维码弹窗上的 **4 位 PIN 码** 点击 **验证并连接**（或切到 Token 直连标签页粘贴会话 Token；`--no-auth` 模式可留空）。
3. **开始遥控**：状态显示 **已连接** 后，打开任意网页视频即可在手机端实时看到片名、进度条与扩展徽章，支持多视频标签页自由切换。

---

## 命令行参数与环境变量 (CLI & Configuration)

配置文件默认持久化在 `~/.lanzapper/config.json`，支持通过 Web 设置页或 PC 二维码弹窗实时修改；CLI 参数为单次临时覆盖，不会污染已保存的默认配置。

| CLI 参数 | 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `--host` | `LANZAPPER_HOST` | `0.0.0.0` | 监听地址（必须 `0.0.0.0` 才能被手机访问） |
| `--port` | `LANZAPPER_PORT` | `8765` | 监听 TCP 端口 |
| `--adapter` | `LANZAPPER_ADAPTER_MODE` | `auto` | 控制模式：`auto` / `browser` / `mpv` / `potplayer` / `mpc` / `vlc` / `kodi` / `process` / `keysim` |
| `--theme` | `LANZAPPER_THEME` | `system` | 界面主题：`system`（跟随系统）/ `light`（亮色）/ `dark`（暗色） |
| `--ip` | `LANZAPPER_PREFERRED_IP` | 自动优选 | 手动指定用于二维码展示的局域网 IP |
| `--token` | `LANZAPPER_TOKEN` | 随机 6 位 | 固定 URL Token |
| `--pin` | `LANZAPPER_PIN` | 随机 4 位 | 固定 4 位数字 PIN |
| `--no-auth` | `LANZAPPER_REQUIRE_AUTH=false` | 开启鉴权 | 关闭 Token/PIN 校验（仅限可信家庭网络） |
| `--no-tray` | — | 启用托盘 | 无托盘纯命令行模式 |
| `--open-qr` | — | 关闭 | 启动时自动弹出桌面二维码窗口 |
| `--config` | — | `~/.lanzapper/config.json` | 自定义配置文件路径 |
| `--log-level` | — | `warning` | 日志级别：`debug` / `info` / `warning` / `error` |

更多可配置环境变量 / `config.json` 字段：
- `LANZAPPER_SKIP_OP_SECONDS` (`skip_op_seconds`, 默认 `85`)
- `LANZAPPER_MPV_PIPE` (`mpv_pipe`, 默认 `\\.\pipe\mpvsocket`)
- `LANZAPPER_VLC_URL` (`vlc_url`, 默认 `http://127.0.0.1:8080`) / `LANZAPPER_VLC_PASSWORD` (`vlc_password`)
- `LANZAPPER_MPC_URL` (`mpc_url`, 默认 `http://127.0.0.1:13579`)
- `LANZAPPER_KODI_URL` (`kodi_url`, 默认 `http://127.0.0.1:8080/jsonrpc`)
- `LANZAPPER_MEDIA_DIRS` (`media_dirs`, Windows 下用 `;` 分隔多个目录)
- `LANZAPPER_SCREENSHOT_DIR` (`screenshot_dir`, 默认 `~/Pictures/LANzapper`)

---

## 各播放器配置指南 (Player Setup)

### 1. 浏览器网页视频（推荐安装 `extension/` 扩展）

- 安装上文 MV3 扩展后即可获得完整双向同步、后台控制与原画截图。
- 即使暂未安装扩展，手动切换到 `browser` 模式或通过「选择进程」绑定 `chrome.exe` / `msedge.exe` / `firefox.exe`，也可使用快捷键 + 浏览器独立进程音量控制。

### 2. MPV（强烈推荐，完整双向同步 + 零配置回退）

- **完整双向模式（推荐）**：在 `%APPDATA%\mpv\mpv.conf` 中添加一行开启 Named Pipe IPC：
  ```ini
  input-ipc-server=\\.\pipe\mpvsocket
  ```
  或命令行临时启动：
  ```powershell
  mpv --input-ipc-server=\\.\pipe\mpvsocket "D:\Anime\Episode01.mkv"
  ```
- **零配置开箱模式**：即便直接双击运行未配 IPC 的 `mpv.exe` / `mpvnet.exe`，LANzapper 也能自动检测其进程并通过原生 MPV 快捷键与 WASAPI 独立进程音量进行控制。

### 3. PotPlayer（开箱即用）

无需任何额外设置！只要 PotPlayer 窗口运行中，LANzapper 会自动通过 Win32 `WM_USER` / `WM_COMMAND` 读取片名、播放状态、总时长/当前进度与音量，并支持后台免焦点控制。

### 4. MPC-HC / MPC-BE（开箱即用 + 可选 Web 接口双向同步）

- **零配置模式**：运行中自动通过 `MediaPlayerClassicW` Win32 `WM_COMMAND` 免焦点控制。
- **完整双向进度模式（推荐）**：在 MPC-HC / MPC-BE 中打开 **查看 (View) → 选项 (Options) → 播放器 (Player) → 网页界面 (Web Interface)**，勾选 **监听端口 (Listen on port)**（默认 `13579`）即可自动获得精准进度条、绝对跳转与原生 `/snapshot.jpg` 截图；如更改端口可在配置中修改 `mpc_url`（或 `LANZAPPER_MPC_URL`）。

### 5. VLC（开箱即用 + 自动读取 `vlcrc`）

- **零配置开箱即用**：直接打开 VLC 即可被自动识别（即使最小化到托盘或位于其他虚拟桌面），自动读取当前片名并支持精确快进退（`Shift`/`Alt`/`Ctrl` 方向键组合）、原生字幕/音轨/倍速快捷键与 WASAPI 独立进程音量！
- **完整双向 HTTP 模式（可选）**：
  1. 打开 VLC → **工具 (Tools)** → **偏好设置 (Preferences)** → 左下角切换到 **全部 (All)**。
  2. 进入 **界面 (Interface)** → **主界面 (Main interfaces)**，勾选 **Web**。
  3. 展开 **主界面** → **Lua**，在 **Lua HTTP 密码 (Password)** 中填入任意密码，保存并重启 VLC。
  4. **无需再手动抄密码**：LANzapper 会自动读取 `%APPDATA%\vlc\vlcrc` 中的 `http-password` 和 `http-port` 并升级为全功能双向同步（亦支持通过 `vlc_password` / `LANZAPPER_VLC_PASSWORD` 覆盖）。

### 6. Kodi（开启 HTTP JSON-RPC）

1. 在 Kodi 中进入 **设置 (Settings) → 服务 (Services) → 控制 (Control)**，开启 **允许通过 HTTP 远程控制 (Allow remote control via HTTP)**。
2. 默认连接 `http://127.0.0.1:8080/jsonrpc`（内部自动通过 `JSONRPC.Ping` 探测，不会与 VLC 的 8080 端口冲突）；如修改了 Kodi 端口或设置了账密，可在 `~/.lanzapper/config.json` 配置 `kodi_url`（或 `LANZAPPER_KODI_URL`）。

### 7. 选择任意 PC 进程 / 窗口 (`process`)

适用于 **弹弹play (DanDanPlay)、恒星播放器 (StellarPlayer)、哔哩哔哩桌面端、爱奇艺/腾讯视频/优酷客户端、Jellyfin/Plex Desktop、KMPlayer、QQ 影音、Windows 媒体播放器** 或任意桌面应用：
- 在手机端点击顶部控制模式胶囊 → 切换到 **「选择进程」** 标签页（或在 PC 托盘右键 → **选择目标进程**），即可搜索并一键绑定运行中的窗口或发声进程。
- 绑定后每次控制会自动还原并聚焦目标窗口、匹配内置快捷键方案，并通过 **Windows WASAPI 会话接口独立调节该进程音量/静音**，不干扰系统其他软件声音；点击「解除绑定」即可恢复 `auto` 自动模式。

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
- 如需手动切换，可通过 **系统托盘右键 → 切换网卡 IP**、**手机端设置面板 → 局域网连接与网卡切换**，或启动时指定 `lanzapper --ip 192.168.1.105`。

### 3. 校园网 / 公共 Wi-Fi / 访客网络无法互通（AP 隔离）

部分路由器或校园网开启了「AP 隔离 / 客户端隔离」，禁止同一 Wi-Fi 下的设备互访。请确保手机与 PC 处于家庭主路由同一网段（PC 插网线 + 手机连同路由 Wi-Fi 通常可互通），或在 Windows 中开启「移动热点」供手机直连。

### 4. 浏览器扩展提示鉴权失败 (4401) 或全屏无效

- **4401 鉴权失败**：PC 端重启后若未使用固定 `--token` / `--pin`，随机凭证会刷新；打开扩展弹窗重新输入新 4 位 PIN 码点击验证即可。
- **网页全屏拦截**：浏览器安全策略要求首次全屏前页面内至少有过一次用户交互；Bilibili / YouTube / Netflix / Jellyfin 会优先触发站点原生播放器全屏按钮。

### 5. 手机锁屏后断连 / 希望屏幕常亮

- 重新点亮屏幕时，前端会自动监听 `visibilitychange` 立即无感重连 WebSocket 并同步最新进度。
- 如需频繁操作（例如连续微调或使用触控板），可点击顶部状态栏的 **常亮图标** 开启浏览器 Screen Wake Lock。

---

## 本地开发与测试 (Development & Testing)

```powershell
# 安装开发测试依赖
pip install -e ".[dev]"

# 运行后端单元测试（87 tests，完全隔离系统键鼠/电源操作）
.\.venv\Scripts\pytest server/tests -v

# 启动后端开发服务（无托盘，固定测试 Token/PIN）
.\.venv\Scripts\python -m lanzapper --no-tray --port 8765 --token devtoken --pin 1234

# 启动前端 Vite 热更新开发服务器（自动代理 /api 与 /ws -> 127.0.0.1:8765）
cd web
npm install
npm run dev

# 前端类型检查、Vitest 单元测试（24 tests）与生产构建
npx tsc --noEmit
npm test
npm run build

# 浏览器扩展 JS 语法校验
node --check extension/background.js extension/content.js extension/popup.js
```

---

## 项目结构 (Project Layout)

```text
LANzapper/
├── LICENSE                         # MIT 开源许可证
├── pyproject.toml                  # Python 包元数据与依赖定义
├── scripts/
│   └── build.py                    # 前端构建、静态资源内嵌与可选 PyInstaller 单文件打包脚本
├── extension/                      # Chrome / Edge Manifest V3 网页视频双向控制扩展
│   ├── manifest.json               # MV3 清单
│   ├── background.js               # Service Worker WS 桥接、PIN 鉴权、标签页优选与心跳重连
│   ├── content.js                  # <video> / Shadow DOM / iframe 探测与各站点指令执行
│   ├── popup.html / .css / .js     # 跟随系统深浅色的扩展配置与多标签页控制弹窗
│   ├── icons/                      # 16 / 48 / 128px 扩展图标
│   └── README.md                   # 扩展双语安装与使用说明
├── server/
│   ├── lanzapper/
│   │   ├── main.py                 # CLI 入口（含 --theme / --adapter）、启动横幅与 ASCII 二维码
│   │   ├── server.py               # FastAPI REST（含 /api/processes）、手机 /ws 与扩展 /ws/extension
│   │   ├── protocol.py             # WS/REST 消息协议定义
│   │   ├── auth.py                 # Token / PIN 恒定时间鉴权
│   │   ├── network.py              # 多网卡智能过滤排名与二维码生成
│   │   ├── config.py               # JSON 配置持久化（含 theme/mpc_url/kodi_url）、环境变量与临时 CLI 覆盖
│   │   ├── files.py                # 安全本地目录浏览与自然集数排序
│   │   ├── power.py                # 倒计时 / 播完本集自动休眠、关屏、关机
│   │   ├── tray.py                 # Windows 系统托盘、DPI/CJK 字体优化的深浅色二维码弹窗、进程与主题菜单
│   │   └── adapters/
│   │       ├── manager.py          # 多适配器自动优先级路由与进程绑定管理
│   │       ├── browser.py          # MV3 浏览器扩展双向适配器 + 窗口热键回退
│   │       ├── mpv_ipc.py          # MPV Named Pipe IPC + 零配置窗口回退
│   │       ├── potplayer.py        # PotPlayer Win32 WM_USER / WM_COMMAND 适配器
│   │       ├── mpc.py              # MPC-HC / MPC-BE Web Interface + WM_COMMAND 适配器
│   │       ├── vlc.py              # VLC HTTP (自动读 vlcrc) + 零配置窗口/进程回退
│   │       ├── kodi.py             # Kodi JSON-RPC 双向适配器
│   │       ├── process.py          # 任意 PC 进程/窗口适配器（18 套快捷键方案 + 独立音量）
│   │       ├── keysim.py           # 全局快捷键兜底适配器
│   │       ├── win32_process.py    # Win32 可见窗口/运行进程发现、分类与安全聚焦
│   │       ├── win32_audio.py      # Windows CoreAudio 主音量 & WASAPI 独立进程音量控制
│   │       └── win32_input.py      # Win32 SendInput 键鼠与 Unicode 文本输入
│   └── tests/                      # 后端 pytest 测试套件（含 test_adapters / test_server / test_tray 等）
└── web/                            # React + TypeScript + Vite + Tailwind 浅色/OLED暗色双主题 PWA 前端
```

---

## License

本项目基于 [MIT License](LICENSE) 开源许可发布 — Copyright (c) 2026 RabiMew。
