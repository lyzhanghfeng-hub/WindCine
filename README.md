# WindCine

**English** | [简体中文](#windcine风影库)

**WindCine** is a lightweight, self-hosted personal movie and TV media library built with Python (FastAPI & SQLite) and a zero-dependency responsive web UI. Designed for local drives, mounted cloud drives, and WebDAV servers, it turns your media folders into a sleek poster wall accessible across PC, mobile, and TV browsers.

---

## Key Features

* **Hybrid Local & WebDAV Scanning (with Resumable Checkpoints):** Scans local folders, mounted drives, and WebDAV directories with cursor-based resumable checkpoints, directory skip rules, and rate-limiting protection.
* **Smart TMDB Scraping & TV Series Aggregation:** Automatically cleans filenames, recognizes season/episode numbering (`S01E01`), scrapes posters, overviews, ratings, genres, countries, and cast avatars from TMDB, and groups multi-season TV episodes under a single main show card.
* **WebDAV 302 Direct Streaming & Auth Proxy:** Supports standard HTTP Range streaming for local files, as well as 302 direct-link redirects or authenticated backend proxying for WebDAV sources, along with automatic matching for same-prefix external subtitles (`.srt`, `.ass`, `.vtt`).
* **Built-in Web Player & Multi-Device External Launchers:** Plays directly in the built-in browser player by default, or launches external players configured per device type (`pc`, `mobile`, `tv`)—including PotPlayer, nPlayer, Infuse, VLC, mpv, and Kodi.
* **Adaptive UI & Instant LAN QR Access:** Renders a real-time Gaussian-blurred poster backdrop, supports stage and full-screen poster grid switching, keyboard/remote navigation, multi-dimensional filtering, and a splash screen with an auto-generated LAN QR code for instant phone scanning.

---

## Quick Start: Docker Deployment

Pre-built multi-architecture images (`linux/amd64` & `linux/arm64`) are published to GitHub Container Registry.

### 1. Prepare Directory & Configuration
Create a deployment directory (e.g., `windcine/`) and place your `config.json` inside it. Make sure `db_path` points to a subdirectory (e.g., `"data/windcine.db"`) so Docker volume mounting works cleanly:

```bash
mkdir -p windcine/data windcine/images windcine/state
cd windcine
```

### 2. Create `docker-compose.yml`

```yaml
services:
  windcine:
    image: ghcr.io/lyzhanghfeng-hub/windcine:latest
    container_name: windcine
    restart: unless-stopped
    ports:
      - "8080:8080"
    environment:
      - TZ=Asia/Shanghai
      - TMDB_API_KEY=your_tmdb_api_key_here
      # Optional WebDAV credentials if referenced via ${ENV_VAR} in config.json
      # - WEBDAV_USER=your_username
      # - WEBDAV_PASS=your_password
    volumes:
      - ./config.json:/app/config.json
      - ./data:/app/data
      - ./images:/app/images
      - ./state:/app/state
      # Mount local media folders if scanning local paths inside container
      # - /path/to/your/media:/media:ro
```

### 3. Start & Update

```bash
# Start in background
docker compose up -d

# View logs
docker compose logs -f

# Pull latest image and restart
docker compose pull && docker compose up -d
```

Open `http://localhost:8080` (or `http://<Server-IP>:8080`) in your browser to access the library.

---

## Quick Start: Windows Desktop Edition

1. Download the latest `WindCine_vX.X.X_Windows.zip` from the [Releases](../../releases) page and extract it to any folder (e.g., `D:\WindCine`).
2. Open `config.json` with a text editor and fill in your `tmdb.api_key` and media `sources`.
3. Double-click `WindCine.exe` to launch:
   * The program runs silently in the background with a system tray icon (right-click the tray icon to open the web UI, trigger a scan, or exit).
   * Your default browser opens `http://127.0.0.1:8080` automatically.
4. **LAN Mobile / TV Access:** Ensure Windows Firewall allows `WindCine.exe` on private networks, then scan the QR code on the startup splash screen with your phone or visit `http://<PC-LAN-IP>:8080` on your TV browser.

---

## Configuration Reference (`config.json`)

Sensitive values support `${ENV_VAR}` placeholders, which are resolved from system environment variables or the file specified in `env_file`.

| Section | Key | Type | Description |
| :--- | :--- | :--- | :--- |
| **`server`** | `host` | String | Listening IP address (`"0.0.0.0"` allows LAN access; `"127.0.0.1"` restricts to localhost). |
| | `port` | Integer | HTTP service port (default: `8080`). |
| | `auto_open_browser` | Boolean | Automatically open the web UI in the default browser on startup (`true` / `false`). |
| **`ui`** | `show_splash` | Boolean | Display the startup splash screen with the LAN QR code (`true` / `false`). |
| | `splash_duration` | Integer | Duration in seconds before the splash screen fades out automatically. |
| **`tmdb`** | `api_key` | String | Your TMDB API v3 key (supports `"${TMDB_API_KEY}"`). |
| | `language` | String | Metadata language code (e.g., `"zh-CN"`, `"en-US"`). |
| | `proxy` | String | Optional HTTP/SOCKS5 proxy URL for TMDB API requests (leave `""` if not needed). |
| **`storage`** | `db_path` | String | SQLite database file path (use `"data/windcine.db"` for Docker deployments). |
| | `images_dir` | String | Directory for cached posters and cast avatars. |
| | `state_dir` | String | Directory for scanner cursor checkpoints and progress state. |
| **`sources`** | `name` | String | Display label for the media source. |
| | `type` | String | Source type: `"local"` (local/mounted drive) or `"webdav"`. |
| | `path` / `url` | String | Folder path for `"local"` (e.g., `"D:\\Movies"` or `"/media"`) or WebDAV endpoint URL. |
| | `username` / `password` | String | Credentials for `"webdav"` sources (supports `"${WEBDAV_USER}"` / `"${WEBDAV_PASS}"`). |
| | `stream_mode` | String | `"302"` (direct link redirect to WebDAV) or `"proxy"` (stream proxied through WindCine backend). |
| **`players`** | `pc` / `mobile` / `tv` | String | External player scheme per device type: `"web"` (built-in), `"potplayer"`, `"nplayer"`, `"infuse"`, `"vlc"`, `"mpv"`, or `"kodi"`. |
| **`scanner`** | `skip_dirs` | Array | Folder names to ignore during scanning (e.g., `["@eaDir", "$RECYCLE.BIN", "extras"]`). |
| | `request_delay` | Float | Delay in seconds between WebDAV/TMDB requests to avoid rate limits. |

---

# WindCine（风影库）

[English](#windcine) | **简体中文**

**WindCine（风影库）** 是一款轻量级、开箱即用的自托管私人影视媒体库，基于 Python（FastAPI 与 SQLite）和零外部依赖的响应式网页界面构建。专为本地硬盘、挂载网盘与 WebDAV 服务器设计，可将媒体文件夹整理为支持电脑、手机与电视浏览器访问的精美海报墙。

---

## 核心特性

* **本地与 WebDAV 双模扫描（支持断点续扫）：** 扫描本地文件夹、挂载盘与 WebDAV 目录，具备游标断点续扫、目录跳过规则与防风控速率限制保护。
* **TMDB 智能刮削与剧集自动聚合：** 自动清洗文件名、识别季集编号（`S01E01`），从 TMDB 刮削海报、简介、评分、类型、国家/地区与演职员头像，并将多季多集剧集自动聚合至同一张主剧集卡片下。
* **WebDAV 302 直链流式播放与鉴权代理：** 本地文件支持标准 HTTP Range 分片流式播放；WebDAV 资源支持 302 直链重定向或后端自动鉴权代理播放，并自动匹配同名前缀外挂字幕（`.srt`、`.ass`、`.vtt`）。
* **内置网页播放器与多端外部播放器调度：** 默认在内置网页播放器中直接播放，也可按终端类型（`pc`、`mobile`、`tv`）分别配置唤起外部播放器——包括 PotPlayer、nPlayer、Infuse、VLC、mpv 与 Kodi。
* **自适应界面与局域网扫码直达：** 实时渲染海报高斯模糊背景，支持主舞台与全屏海报墙切换、键盘/遥控器导航、多维筛选，以及启动页自动生成局域网二维码供手机扫码直达。

---

## 快速开始：Docker 一键部署

GitHub Container Registry 已提供预构建的多架构镜像（支持 `linux/amd64` 与 `linux/arm64`）。

### 1. 准备部署目录与配置文件
新建部署目录（例如 `windcine/`）并将 `config.json` 放入其中。请确保配置中的 `db_path` 指向子目录（例如 `"data/windcine.db"`），以便容器数据卷正常持久化：

```bash
mkdir -p windcine/data windcine/images windcine/state
cd windcine
```

### 2. 创建 `docker-compose.yml`

```yaml
services:
  windcine:
    image: ghcr.io/lyzhanghfeng-hub/windcine:latest
    container_name: windcine
    restart: unless-stopped
    ports:
      - "8080:8080"
    environment:
      - TZ=Asia/Shanghai
      - TMDB_API_KEY=你的TMDB_API密钥
      # 若 config.json 中使用 ${ENV_VAR} 引用账号密码，可在此处传入
      # - WEBDAV_USER=你的账号
      # - WEBDAV_PASS=你的密码
    volumes:
      - ./config.json:/app/config.json
      - ./data:/app/data
      - ./images:/app/images
      - ./state:/app/state
      # 如需扫描宿主机本地或网盘挂载目录，可取消下一行注释并修改左侧路径
      # - /你的媒体目录路径:/media:ro
```

### 3. 启动与版本更新

```bash
# 后台一键启动
docker compose up -d

# 查看实时运行日志
docker compose logs -f

# 拉取最新镜像并升级重启
docker compose pull && docker compose up -d
```

启动后在浏览器访问 `http://localhost:8080`（或 `http://<服务器IP>:8080`）即可进入影视库。

---

## 快速开始：Windows 桌面版使用说明

1. 前往本仓库右侧 [Releases](../../releases) 页面下载最新的 `WindCine_vX.X.X_Windows.zip` 并解压至任意目录（例如 `D:\WindCine`）。
2. 使用文本编辑器打开 `config.json`，填入你的 `tmdb.api_key` 与媒体库路径 `sources`。
3. 双击运行 `WindCine.exe`：
   * 程序将在后台静默运行并显示系统托盘图标（右键托盘图标可快速打开网页、触发扫描或退出程序）。
   * 默认浏览器会自动弹出并打开 `http://127.0.0.1:8080`。
4. **手机与电视局域网访问：** 首次启动时若弹出 Windows 防火墙提示，请勾选允许在专用网络访问；随后直接用手机扫描启动页二维码，或在电视浏览器输入 `http://<电脑局域网IP>:8080` 即可跨屏观看。

---

## 配置项详解 (`config.json`)

敏感字段支持使用 `${ENV_VAR}` 占位符，程序会自动从系统环境变量或 `env_file` 指定的文件中读取实际值。

| 分类 | 配置项 | 类型 | 说明 |
| :--- | :--- | :--- | :--- |
| **`server`** | `host` | 字符串 | 监听地址（`"0.0.0.0"` 允许局域网其他设备访问；`"127.0.0.1"` 仅限本机访问）。 |
| | `port` | 整数 | HTTP 服务端口号（默认：`8080`）。 |
| | `auto_open_browser` | 布尔值 | 启动后是否自动打开默认浏览器（`true` / `false`）。 |
| **`ui`** | `show_splash` | 布尔值 | 是否显示带局域网访问二维码的启动欢迎页（`true` / `false`）。 |
| | `splash_duration` | 整数 | 启动欢迎页自动淡出前的停留秒数。 |
| **`tmdb`** | `api_key` | 字符串 | TMDB API v3 密钥（支持填写 `"${TMDB_API_KEY}"`）。 |
| | `language` | 字符串 | 刮削元数据首选语言（如 `"zh-CN"`、`"en-US"`）。 |
| | `proxy` | 字符串 | 访问 TMDB 接口的可选 HTTP/SOCKS5 代理地址（直连留空 `""` 即可）。 |
| **`storage`** | `db_path` | 字符串 | SQLite 数据库文件路径（Docker 部署建议设为 `"data/windcine.db"`）。 |
| | `images_dir` | 字符串 | 本地缓存的海报与演职员头像存放目录。 |
| | `state_dir` | 字符串 | 扫描游标断点与任务进度状态文件存放目录。 |
| **`sources`** | `name` | 字符串 | 媒体源显示名称。 |
| | `type` | 字符串 | 媒体源类型：`"local"`（本地/挂载磁盘）或 `"webdav"`。 |
| | `path` / `url` | 字符串 | `"local"` 填写文件夹路径（如 `"D:\\Movies"` 或 `"/media"`），`"webdav"` 填写接口 URL。 |
| | `username` / `password` | 字符串 | `"webdav"` 源的认证账号与密码（支持 `"${WEBDAV_USER}"` / `"${WEBDAV_PASS}"`）。 |
| | `stream_mode` | 字符串 | `"302"`（重定向至 WebDAV 直链播放）或 `"proxy"`（经由 WindCine 后端鉴权代理推流）。 |
| **`players`** | `pc` / `mobile` / `tv` | 字符串 | 按终端类型指定默认播放器：`"web"`（内置网页播放）、`"potplayer"`、`"nplayer"`、`"infuse"`、`"vlc"`、`"mpv"` 或 `"kodi"`。 |
| **`scanner`** | `skip_dirs` | 数组 | 扫描时自动跳过的目录名列表（如 `["@eaDir", "$RECYCLE.BIN", "extras"]`）。 |
| | `request_delay` | 浮点数 | 请求 WebDAV/TMDB 接口的间隔秒数，用于防止触发平台风控限流。 |

---

## License / 开源协议

This project is licensed under the terms of the [LICENSE](./LICENSE) file.  
本项目遵循仓库根目录下的 [LICENSE](./LICENSE) 协议开源。
