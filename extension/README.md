# LANzapper Browser Bridge (Chrome / Edge Manifest V3)

双向控制网页视频播放的浏览器桥接扩展。连接本地 LANzapper PC 服务端后，即使浏览器窗口在后台或未获得焦点，手机端也能实时同步播放进度并精准控制网页 `<video>`。

Bidirectional Chrome / Edge Manifest V3 bridge extension for LANzapper. Syncs live playback state and controls webpage HTML5 `<video>` elements even when the browser window is in the background.

## 支持站点 / Supported Sites

- **Bilibili** (`bilibili.com`)：播放/暂停、进度跳转、音量/静音、倍速、全屏、上/下一集、字幕切换、截图
- **YouTube** (`youtube.com`)：播放/暂停、进度跳转、音量/静音、倍速、全屏、下一个视频、CC 字幕切换、截图
- **Netflix** (`netflix.com`)：播放/暂停、进度跳转、音量/静音、倍速、全屏、下一集、截图（受 DRM/CORS 限制时自动回退为可见标签页截图）
- **Jellyfin / Emby Web** 与任意标准 HTML5 `<video>` 网页播放器

## 安装步骤 / Unpacked Installation

### Google Chrome

1. 打开 `chrome://extensions/`
2. 打开右上角 **开发者模式 (Developer mode)**
3. 点击 **加载已解压的扩展程序 (Load unpacked)**
4. 选择本仓库的 `extension/` 目录

### Microsoft Edge

1. 打开 `edge://extensions/`
2. 打开左侧 **开发人员模式 (Developer mode)**
3. 点击 **加载解压缩的扩展 (Load unpacked)**
4. 选择本仓库的 `extension/` 目录

## 连接配置 / Quick Setup

1. 启动 PC 端 LANzapper 服务端（默认监听 `http://127.0.0.1:8765`）。
2. 点击浏览器工具栏上的 **LANzapper** 图标打开弹窗（自动跟随系统浅色/深色主题）。
3. 确认服务端地址（默认 `http://127.0.0.1:8765`）：
   - **推荐（PIN 码）**：输入 PC 端二维码弹窗上的 4 位 PIN 码，点击 **验证并连接**（自动调用 `/api/auth/verify` 获取会话 Token）。
   - **Token 直连**：切换到 **Token 直连** 标签页，粘贴会话 Token（若服务端以 `--no-auth` 启动可留空），点击 **保存并连接**。
4. 状态徽章变为 **已连接** 后，在手机端切换到 **自动检测** 或 **浏览器扩展** 模式即可遥控网页视频。

## 常见问题 / Troubleshooting

- **鉴权失败 (4401)**：PC 端重启后随机 Token / PIN 会更新，请在扩展弹窗重新输入最新的 4 位 PIN 码。
- **全屏被浏览器拦截**：部分站点首次调用 `requestFullscreen()` 需要页面内至少发生过一次鼠标点击；Bilibili / YouTube / Netflix / Jellyfin 会优先触发原生播放器全屏按钮。
- **后台标签页截图**：普通 HTML5 视频直接通过离屏 `<canvas>` 抓取帧（后台可用）；遇到跨域（CORS）或 DRM 保护的视频时，会自动回退至 `chrome.tabs.captureVisibleTab` 截取当前可见标签页画面。
