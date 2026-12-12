import base64
import io
import json
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path

import requests
import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse

from log_sanitizer import setup_logging
import scanner


def get_base_dir() -> Path:
    """外部运行目录：存放 config.json, windcine.db, images, state, windcine.log"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_resource_path(filename: str) -> Path:
    """优先读取同目录外部文件（方便热更新 index.html），不存在则回退到 PyInstaller 内嵌资源"""
    external = get_base_dir() / filename
    if external.exists():
        return external
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        internal = Path(sys._MEIPASS) / filename
        if internal.exists():
            return internal
    return external


BASE_DIR = get_base_dir()
os.chdir(BASE_DIR)


def load_env_file(env_path: str):
    if not env_path:
        return
    p = Path(env_path)
    if not p.is_absolute():
        p = BASE_DIR / p
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def resolve_env_placeholders(obj):
    if isinstance(obj, dict):
        return {k: resolve_env_placeholders(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [resolve_env_placeholders(i) for i in obj]
    if isinstance(obj, str):
        def repl(match):
            var_name = match.group(1)
            return os.environ.get(var_name, "")
        return re.sub(r"\$\{([A-Za-z0-9_]+)\}", repl, obj)
    return obj


def load_config() -> dict:
    cfg_path = BASE_DIR / "config.json"
    raw_cfg = {}
    if cfg_path.exists():
        raw_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    env_file = raw_cfg.get("env_file", "D:\\windcine.env")
    load_env_file(env_file)
    return resolve_env_placeholders(raw_cfg)


def resolve_storage_paths(cfg: dict) -> dict:
    storage_cfg = cfg.get("storage", {})
    db_raw = storage_cfg.get("db_path", "windcine.db")
    img_raw = storage_cfg.get("images_dir", "images")
    state_raw = storage_cfg.get("state_dir", "state")

    db_path = Path(db_raw) if os.path.isabs(db_raw) else (BASE_DIR / db_raw)
    images_dir = Path(img_raw) if os.path.isabs(img_raw) else (BASE_DIR / img_raw)
    state_dir = Path(state_raw) if os.path.isabs(state_raw) else (BASE_DIR / state_raw)
    return {
        "db_path": db_path,
        "images_dir": images_dir,
        "state_dir": state_dir,
    }


config = load_config()
STORAGE = resolve_storage_paths(config)
log_filter = setup_logging(log_file=str(BASE_DIR / "windcine.log"), config=config)
logger = logging.getLogger("windcine.main")

app = FastAPI(title="WindCine", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


@app.on_event("startup")
def on_startup():
    STORAGE["db_path"].parent.mkdir(parents=True, exist_ok=True)
    STORAGE["images_dir"].mkdir(parents=True, exist_ok=True)
    STORAGE["state_dir"].mkdir(parents=True, exist_ok=True)
    scanner.init_db(STORAGE["db_path"])
    logger.info("WindCine 服务启动完成，监听端口: %s", config.get("server", {}).get("port", 8080))


@app.get("/", response_class=HTMLResponse)
def serve_index():
    idx = get_resource_path("index.html")
    if not idx.exists():
        raise HTTPException(status_code=404, detail="index.html not found")
    return HTMLResponse(idx.read_text(encoding="utf-8"))


@app.get("/logo.png")
def serve_logo_png():
    p = get_resource_path("logo.png")
    if not p.exists():
        raise HTTPException(status_code=404, detail="logo.png not found")
    return FileResponse(p)


@app.get("/logo.ico")
def serve_logo_ico():
    p = get_resource_path("logo.ico")
    if not p.exists():
        raise HTTPException(status_code=404, detail="logo.ico not found")
    return FileResponse(p)


@app.get("/api/qr")
def api_qr():
    raise HTTPException(status_code=404, detail="Use frontend QR canvas")


@app.get("/api/info")
def api_info():
    port = config.get("server", {}).get("port", 8080)
    lan_ip = get_lan_ip()
    webdav_cfg = config.get("webdav", {})
    player_cfg = config.get("player", {})
    return {
        "version": config.get("version", "1.0.0"),
        "lan_url": f"http://{lan_ip}:{port}/?home=1",
        "show_splash": config.get("ui", {}).get("show_splash", True),
        "scanning": scanner.SCAN_STATE.get("running", False),
        "external_player": player_cfg.get("external_player", ""),
        "players": {
            "pc": player_cfg.get("pc", ""),
            "mobile": player_cfg.get("mobile", ""),
            "tv": player_cfg.get("tv", ""),
        },
        "has_webdav_auth": bool(webdav_cfg.get("username") or webdav_cfg.get("password")),
    }


@app.get("/api/filters")
def api_filters():
    return scanner.get_filters(STORAGE["db_path"])


@app.get("/api/movies")
def api_movies(
    keyword: str = "",
    q: str = "",
    media_type: str = "",
    genre: str = "",
    country: str = "",
    year: str = "",
    person_id: str = "",
    person: str = "",
    sort: str = "added",
    page: int = 1,
    page_size: int = 200,
):
    res = scanner.query_media(
        db_path=STORAGE["db_path"],
        q=(keyword or q).strip(),
        media_type=media_type,
        genre=genre,
        country=country,
        year=year,
        person=(person_id or person).strip(),
        sort=sort,
        page=page,
        page_size=page_size,
    )
    return res.get("items", [])


@app.get("/api/movies/{media_id}")
def api_movie_detail(media_id: int):
    item = scanner.get_media_detail(STORAGE["db_path"], media_id)
    if not item:
        raise HTTPException(status_code=404, detail="Media not found")
    return item


@app.get("/api/media")
def api_media(
    q: str = "",
    media_type: str = "",
    genre: str = "",
    country: str = "",
    year: str = "",
    person: str = "",
    sort: str = "added",
    page: int = 1,
    page_size: int = 60,
):
    return scanner.query_media(
        db_path=STORAGE["db_path"],
        q=q,
        media_type=media_type,
        genre=genre,
        country=country,
        year=year,
        person=person,
        sort=sort,
        page=page,
        page_size=page_size,
    )


@app.get("/api/media/{media_id}")
def api_media_detail(media_id: int):
    item = scanner.get_media_detail(STORAGE["db_path"], media_id)
    if not item:
        raise HTTPException(status_code=404, detail="Media not found")
    return item


@app.get("/images/posters/{filename}")
def serve_poster_image(filename: str):
    safe_name = os.path.basename(filename)
    img_root = STORAGE["images_dir"]
    for candidate in (img_root / "posters" / safe_name, img_root / safe_name):
        if candidate.exists():
            return FileResponse(candidate)
    raise HTTPException(status_code=404, detail="Poster not found")


@app.get("/images/avatars/{filename}")
def serve_avatar_image(filename: str):
    safe_name = os.path.basename(filename)
    img_root = STORAGE["images_dir"]
    for candidate in (img_root / "avatars" / safe_name, img_root / safe_name):
        if candidate.exists():
            return FileResponse(candidate)
    raise HTTPException(status_code=404, detail="Avatar not found")


@app.get("/images/{filename}")
def serve_image(filename: str):
    safe_name = os.path.basename(filename)
    img_root = STORAGE["images_dir"]
    for candidate in (img_root / safe_name, img_root / "posters" / safe_name):
        if candidate.exists():
            return FileResponse(candidate)
    raise HTTPException(status_code=404, detail="Image not found")


@app.post("/api/scan")
def api_scan(path: str = "", target_path: str = ""):
    if scanner.SCAN_STATE.get("running"):
        return {"status": "already_running", "message": "扫描任务正在进行中"}
    scan_dir = (path or target_path).strip()
    t = threading.Thread(
        target=scanner.run_scan,
        args=(BASE_DIR, config, scan_dir, STORAGE),
        daemon=True,
    )
    t.start()
    logger.info("已触发后台媒体库扫描，指定路径: %s", scan_dir or "[全库/断点续扫]")
    return {"status": "started", "path": scan_dir}


@app.get("/api/scan_status")
@app.get("/api/scan/status")
def api_scan_status():
    return scanner.SCAN_STATE


@app.post("/api/play_log")
def api_play_log(payload: dict):
    title = payload.get("title", "")
    mode = payload.get("mode", "web")
    err = payload.get("error", "")
    if err:
        logger.warning("播放异常 [%s] (%s): %s", title, mode, err)
    else:
        logger.info("发起播放 [%s] (%s)", title, mode)
    return {"status": "ok"}


@app.get("/api/stream")
def api_stream(path: str = "", url: str = "", request: Request = None):
    """支持本地文件 Range 流式传输与 WebDAV 302 直链/后端鉴权代理（视频与外挂字幕通用）"""
    raw_target = (url or path).strip()
    if not raw_target:
        raise HTTPException(status_code=400, detail="Missing path or url")

    if os.path.exists(raw_target):
        return FileResponse(raw_target)

    webdav_cfg = config.get("webdav", {})
    base_url = webdav_cfg.get("url", "").rstrip("/")
    user = webdav_cfg.get("username", "")
    password = webdav_cfg.get("password", "")
    redirect_302 = webdav_cfg.get("redirect_302", True)

    if raw_target.startswith("http://") or raw_target.startswith("https://"):
        target_url = raw_target
    else:
        rel = raw_target if raw_target.startswith("/") else f"/{raw_target}"
        target_url = f"{base_url}{urllib.parse.quote(rel)}"

    auth = (user, password) if user else None
    if redirect_302:
        try:
            resp = requests.head(target_url, auth=auth, allow_redirects=False, timeout=10)
            if resp.status_code in (301, 302, 307, 308) and "Location" in resp.headers:
                return RedirectResponse(url=resp.headers["Location"], status_code=302)
        except Exception as e:
            logger.warning("WebDAV 302 探测回退到代理流: %s", e)

    headers = {}
    if request and "range" in request.headers:
        headers["Range"] = request.headers["range"]

    upstream = requests.get(target_url, auth=auth, headers=headers, stream=True, timeout=20)
    resp_headers = {}
    for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
        if h in upstream.headers:
            resp_headers[h] = upstream.headers[h]

    return StreamingResponse(
        upstream.iter_content(chunk_size=1024 * 256),
        status_code=upstream.status_code,
        headers=resp_headers,
        media_type=upstream.headers.get("Content-Type", "video/mp4"),
    )


@app.post("/api/play/external")
def api_play_external(payload: dict):
    """按设备类型 (pc / mobile / tv) 分发外部播放器协议或本地进程"""
    device = payload.get("device", "pc")
    stream_url = payload.get("stream_url", "")
    local_path = payload.get("local_path", "")
    player_name = (config.get("player", {}).get(device, "") or "").strip().lower()

    if not player_name:
        return {"mode": "web", "url": stream_url}

    target = local_path if (device == "pc" and local_path and os.path.exists(local_path)) else stream_url
    encoded = urllib.parse.quote(target, safe="")

    scheme_map = {
        "potplayer": f"potplayer://{target}",
        "nplayer": f"nplayer-{target}",
        "infuse": f"infuse://x-callback-url/play?url={encoded}",
        "vlc": f"vlc://{target}",
        "mpv": f"mpv://{target}",
        "kodi": f"kodi://{target}",
    }
    launch_url = scheme_map.get(player_name, target)
    logger.info("外部播放器调度 [%s -> %s]", device, player_name)
    return {"mode": "external", "player": player_name, "launch_url": launch_url}


@app.post("/api/shutdown")
def api_shutdown():
    logger.info("收到安全退出指令，正在关闭 WindCine 服务...")
    threading.Timer(0.5, lambda: os._exit(0)).start()
    return {"status": "shutting_down"}


def start_tray_icon(port: int):
    try:
        import pystray
        from PIL import Image

        ico_path = get_resource_path("logo.png")
        image = Image.open(ico_path) if ico_path.exists() else Image.new("RGB", (64, 64), (30, 144, 255))

        def on_open(icon, item):
            webbrowser.open(f"http://127.0.0.1:{port}")

        def on_exit(icon, item):
            logger.info("用户通过系统托盘退出 WindCine")
            icon.stop()
            os._exit(0)

        menu = pystray.Menu(
            pystray.MenuItem("打开 WindCine", on_open, default=True),
            pystray.MenuItem("退出服务", on_exit),
        )
        icon = pystray.Icon("WindCine", image, "WindCine 风影库", menu)
        icon.run()
    except Exception as e:
        logger.warning("系统托盘初始化跳过: %s", e)


if __name__ == "__main__":
    port = int(config.get("server", {}).get("port", 8080))
    threading.Thread(target=start_tray_icon, args=(port,), daemon=True).start()
    if config.get("server", {}).get("auto_open_browser", True):
        threading.Timer(1.2, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()

    uvicorn.run(
        app,
        host=config.get("server", {}).get("host", "0.0.0.0"),
        port=port,
        log_config=None,
    )
