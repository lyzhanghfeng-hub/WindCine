import json
import logging
import os
import re
import sqlite3
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

import requests

logger = logging.getLogger("windcine.scanner")

VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".ts", ".m2ts", ".webm", ".iso"}
SUBTITLE_EXTS = {".srt", ".ass", ".ssa", ".vtt", ".sub"}
SKIP_DIR_NAMES = {
    "$recycle.bin",
    "system volume information",
    "recovery",
    "msocache",
    "perflogs",
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "appdata",
    "@eadir",
    "#recycle",
    ".ds_store",
    "bdmv",
    "certificate",
}

SCAN_STATE = {
    "status": "idle",
    "running": False,
    "current_dir": "",
    "scanned_dirs": 0,
    "remaining_dirs": 0,
    "found_videos": 0,
    "added_items": 0,
    "skipped_items": 0,
    "tmdb_matched": 0,
    "tmdb_fallback": 0,
    "last_error": "",
}


def format_file_size(size_bytes: int) -> str:
    if not size_bytes or size_bytes <= 0:
        return ""
    units = ["B", "KB", "MB", "GB", "TB"]
    val = float(size_bytes)
    idx = 0
    while val >= 1024.0 and idx < len(units) - 1:
        val /= 1024.0
        idx += 1
    return f"{val:.2f} {units[idx]}" if idx >= 2 else f"{int(val)} {units[idx]}"


def init_db(db_path: Path):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS media (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            original_title TEXT,
            media_type TEXT DEFAULT 'movie',
            year TEXT,
            rating REAL DEFAULT 0,
            overview TEXT,
            genres TEXT,
            countries TEXT,
            cast_json TEXT,
            subtitles_json TEXT DEFAULT '[]',
            poster_file TEXT,
            backdrop_file TEXT,
            file_path TEXT UNIQUE,
            file_size INTEGER DEFAULT 0,
            tmdb_id INTEGER,
            created_at INTEGER DEFAULT (strftime('%s', 'now'))
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS episodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            media_id INTEGER NOT NULL,
            season INTEGER NOT NULL DEFAULT 1,
            episode INTEGER NOT NULL DEFAULT 1,
            title TEXT DEFAULT '',
            file_path TEXT UNIQUE NOT NULL,
            file_size INTEGER DEFAULT 0,
            subtitles_json TEXT DEFAULT '[]',
            created_at INTEGER DEFAULT (strftime('%s', 'now')),
            FOREIGN KEY (media_id) REFERENCES media(id) ON DELETE CASCADE
        )
        """
    )
    cur.execute("CREATE INDEX IF NOT EXISTS idx_media_tmdb_type ON media(tmdb_id, media_type)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_episodes_media_id ON episodes(media_id)")

    cur.execute("PRAGMA table_info(media)")
    cols = {row[1] for row in cur.fetchall()}
    if "subtitles_json" not in cols:
        cur.execute("ALTER TABLE media ADD COLUMN subtitles_json TEXT DEFAULT '[]'")
    if "file_size" not in cols:
        cur.execute("ALTER TABLE media ADD COLUMN file_size INTEGER DEFAULT 0")
    conn.commit()
    conn.close()


def _should_skip_dir(dir_path: str, skip_keywords: list) -> bool:
    name = os.path.basename(dir_path.rstrip("/\\")).lower()
    if not name:
        return False
    if name in SKIP_DIR_NAMES or name.startswith(".") or name.startswith("$"):
        return True
    for kw in skip_keywords:
        if kw and kw.lower() in name:
            return True
    return False


def _is_local_drive_path(p: str) -> bool:
    if not p:
        return False
    return bool(re.match(r"^[a-zA-Z]:([/\\]|$)", p.strip()))


def _match_subtitles_for_video(video_path: str, dir_files: list, sub_exts: set) -> list:
    """在同目录文件中匹配与当前视频文件同前缀的外挂字幕"""
    v_stem = Path(video_path).stem.lower()
    matched = []
    for f_info in dir_files:
        f = f_info["path"] if isinstance(f_info, dict) else f_info
        p = Path(f)
        ext = p.suffix.lower()
        if ext not in sub_exts:
            continue
        s_stem = p.stem.lower()
        if s_stem == v_stem or s_stem.startswith(v_stem + ".") or s_stem.startswith(v_stem + "_"):
            suffix_tag = p.stem[len(Path(video_path).stem):].lstrip("._- ")
            label = f"{suffix_tag} {ext.lstrip('.').upper()}".strip() if suffix_tag else ext.lstrip(".").upper()
            matched.append({"lang": label, "file_path": f})
    return matched


def parse_media_filename(full_path: str):
    """
    解析文件名与父目录信息：
    返回 (clean_title, year, is_tv, season_num, episode_num)
    """
    p = Path(full_path)
    stem = p.stem
    parent_name = p.parent.name

    # 识别季集编号：S01E02 / S1E2 / 1x02 / EP02 / 第02集
    season_num = None
    episode_num = None
    is_tv = False

    se_match = re.search(r"(?:^|[._\s\-\[\(])S(\d{1,2})[._\-]?E(\d{1,3})(?:$|[._\s\-\]\)])", stem, flags=re.I)
    if not se_match:
        se_match = re.search(r"(?:^|[._\s\-\[\(])(\d{1,2})x(\d{1,3})(?:$|[._\s\-\]\)])", stem, flags=re.I)
    if se_match:
        is_tv = True
        season_num = int(se_match.group(1))
        episode_num = int(se_match.group(2))
    else:
        ep_match = re.search(r"(?:^|[._\s\-\[\(])(?:EP?|第)\s*(\d{1,3})\s*(?:集|话)?(?:$|[._\s\-\]\)])", stem, flags=re.I)
        if ep_match:
            is_tv = True
            episode_num = int(ep_match.group(1))
            # 尝试从父目录识别 Season 文件夹 (如 Season 02 / S02 / 第二季)
            s_dir = re.search(r"(?:Season|S)[._\s\-]*(\d{1,2})", parent_name, flags=re.I)
            season_num = int(s_dir.group(1)) if s_dir else 1

    # 提取年份
    year_match = re.search(r"(19\d{2}|20\d{2})", stem)
    if not year_match and parent_name:
        year_match = re.search(r"(19\d{2}|20\d{2})", parent_name)
    year = year_match.group(1) if year_match else ""

    # 截断技术规格、季集标签及年份后的多余缀词
    cut_pattern = (
        r"(?:[._\s\-\[\(]+)(?:"
        r"S\d{1,2}[._\-]?E\d{1,3}|\d{1,2}x\d{1,3}|EP?\d{1,3}|第\d{1,3}[集话]|"
        r"19\d{2}|20\d{2}|"
        r"1080p|2160p|720p|4K|8K|UHD|HDR10\+?|HDR|DV|Dolby[._\s]?Vision|"
        r"BluRay|BDRip|REMUX|WEB-?DL|WEBRip|HDTV|DVDRip|"
        r"x264|x265|H\.?264|H\.?265|HEVC|AVC|AV1|10bit|"
        r"DTS-?HD|TrueHD|Atmos|AAC|FLAC|AC3"
        r")(?:$|[._\s\-\]\)])"
    )
    cleaned = re.split(cut_pattern, stem, maxsplit=1, flags=re.I)[0]
    cleaned = re.sub(r"[._\[\]()【】]+", " ", cleaned).strip()

    # 若单集文件名仅包含 "E01" / "第01集" 导致清洗后为空，则回退使用上级剧集文件夹名
    if (not cleaned or re.fullmatch(r"(?:EP?|第)?\d{1,3}(?:[集话])?", cleaned, flags=re.I)) and parent_name:
        target_dir_name = parent_name
        if re.fullmatch(r"(?:Season|S)[._\s\-]*\d{1,2}|第[一二三四五六七八九十\d]+季", parent_name, flags=re.I):
            target_dir_name = p.parent.parent.name or parent_name
        dir_cleaned = re.split(cut_pattern, target_dir_name, maxsplit=1, flags=re.I)[0]
        dir_cleaned = re.sub(r"[._\[\]()【】]+", " ", dir_cleaned).strip()
        if dir_cleaned:
            cleaned = dir_cleaned

    return (cleaned or stem), year, is_tv, season_num, episode_num


def search_tmdb(title: str, year: str, config: dict, images_dir: Path, prefer_tv: bool = False) -> dict:
    tmdb_cfg = config.get("tmdb", {})
    api_key = tmdb_cfg.get("api_key", "")
    if not api_key:
        return {}

    scan_cfg = config.get("scan", {})
    retry_count = max(0, int(scan_cfg.get("retry_count", 2)))
    retry_delay = max(0.2, float(scan_cfg.get("retry_delay", 2.0)))

    proxy = tmdb_cfg.get("proxy", "").strip()
    proxies = {"http": proxy, "https": proxy} if proxy else None
    lang = tmdb_cfg.get("language", "zh-CN")
    params = {"api_key": api_key, "query": title, "language": lang}
    if year:
        params["year"] = year
        if prefer_tv:
            params["first_air_date_year"] = year

    for attempt in range(retry_count + 1):
        try:
            resp = requests.get(
                "https://api.themoviedb.org/3/search/multi",
                params=params,
                proxies=proxies,
                timeout=12,
            )
            resp.raise_for_status()
            results = resp.json().get("results", [])
            if not results:
                return {}

            valid_results = [r for r in results if r.get("media_type") in ("movie", "tv")]
            if not valid_results:
                return {}

            # 优先匹配媒体类型（如含 S01E01 则优先选 tv）以及年份吻合的条目
            hit = valid_results[0]
            expected_type = "tv" if prefer_tv else "movie"
            for cand in valid_results:
                c_type = cand.get("media_type")
                c_date = cand.get("release_date") or cand.get("first_air_date") or ""
                c_year = c_date[:4]
                if c_type == expected_type and (not year or c_year == year):
                    hit = cand
                    break
            else:
                for cand in valid_results:
                    if cand.get("media_type") == expected_type:
                        hit = cand
                        break

            mtype = hit.get("media_type", "movie")
            tmdb_id = hit.get("id")

            detail_resp = requests.get(
                f"https://api.themoviedb.org/3/{mtype}/{tmdb_id}",
                params={"api_key": api_key, "language": lang, "append_to_response": "credits"},
                proxies=proxies,
                timeout=12,
            )
            detail = detail_resp.json() if detail_resp.ok else hit

            poster_file = ""
            poster_path = detail.get("poster_path")
            if poster_path:
                posters_dir = images_dir / "posters"
                posters_dir.mkdir(parents=True, exist_ok=True)
                poster_file = f"{mtype}_{tmdb_id}_poster.jpg"
                local_img = posters_dir / poster_file
                if not local_img.exists():
                    img_r = requests.get(f"https://image.tmdb.org/t/p/w500{poster_path}", proxies=proxies, timeout=15)
                    if img_r.ok:
                        local_img.write_bytes(img_r.content)

            genres = ",".join([g.get("name", "") for g in detail.get("genres", []) if g.get("name")])
            countries = ",".join([c.get("iso_3166_1", "") for c in detail.get("production_countries", []) if c.get("iso_3166_1")])
            if not countries and detail.get("origin_country"):
                countries = ",".join(detail.get("origin_country", []))

            avatars_dir = images_dir / "avatars"
            avatars_dir.mkdir(parents=True, exist_ok=True)
            cast_list = []

            for crew in detail.get("credits", {}).get("crew", []):
                if crew.get("job") == "Director":
                    pid = crew.get("id")
                    p_path = crew.get("profile_path")
                    av_file = ""
                    if p_path and pid:
                        av_file = f"{pid}.jpg"
                        av_local = avatars_dir / av_file
                        if not av_local.exists():
                            try:
                                av_r = requests.get(f"https://image.tmdb.org/t/p/w185{p_path}", proxies=proxies, timeout=10)
                                if av_r.ok:
                                    av_local.write_bytes(av_r.content)
                            except Exception:
                                pass
                    cast_list.append({
                        "person_id": pid,
                        "name": crew.get("name", ""),
                        "role_type": "director",
                        "role_name": "导演",
                        "avatar_file": av_file,
                    })
                    break

            for c in detail.get("credits", {}).get("cast", [])[:12]:
                pid = c.get("id")
                p_path = c.get("profile_path")
                av_file = ""
                if p_path and pid:
                    av_file = f"{pid}.jpg"
                    av_local = avatars_dir / av_file
                    if not av_local.exists():
                        try:
                            av_r = requests.get(f"https://image.tmdb.org/t/p/w185{p_path}", proxies=proxies, timeout=10)
                            if av_r.ok:
                                av_local.write_bytes(av_r.content)
                        except Exception:
                            pass
                cast_list.append({
                    "person_id": pid,
                    "name": c.get("name", ""),
                    "role_type": "actor",
                    "role_name": c.get("character", ""),
                    "character": c.get("character", ""),
                    "avatar_file": av_file,
                })

            release_date = detail.get("release_date") or detail.get("first_air_date") or ""
            parsed_year = release_date[:4] if len(release_date) >= 4 else year

            return {
                "title": detail.get("title") or detail.get("name") or title,
                "original_title": detail.get("original_title") or detail.get("original_name") or "",
                "media_type": mtype,
                "year": parsed_year,
                "rating": round(float(detail.get("vote_average") or 0), 1),
                "overview": detail.get("overview") or "",
                "genres": genres,
                "countries": countries,
                "cast_json": json.dumps(cast_list, ensure_ascii=False),
                "poster_file": poster_file,
                "tmdb_id": tmdb_id,
            }
        except Exception as e:
            if attempt < retry_count:
                logger.warning("TMDB 刮削异常，准备第 %d/%d 次重试 [%s]: %s", attempt + 1, retry_count, title, e)
                time.sleep(retry_delay)
            else:
                logger.warning("TMDB 刮削失败（已重试 %d 次）[%s]: %s", retry_count, title, e)
                return {}
    return {}


def list_webdav_dir(dir_path: str, config: dict):
    webdav_cfg = config.get("webdav", {})
    base_url = webdav_cfg.get("url", "").rstrip("/")
    if not base_url:
        raise ValueError("未配置 WebDAV 地址，且本地目录不存在")
    user = webdav_cfg.get("username", "")
    password = webdav_cfg.get("password", "")
    auth = (user, password) if user else None

    rel = dir_path if dir_path.startswith("/") else f"/{dir_path}"
    url = f"{base_url}{urllib.parse.quote(rel)}"
    headers = {"Depth": "1"}

    resp = requests.request("PROPFIND", url, auth=auth, headers=headers, timeout=15)
    resp.raise_for_status()

    subdirs = []
    files = []
    root = ET.fromstring(resp.text)
    for response in root.findall(".//{DAV:}response"):
        href_el = response.find("{DAV:}href")
        if href_el is None or not href_el.text:
            continue
        decoded_href = urllib.parse.unquote(href_el.text).rstrip("/")
        norm_rel = rel.rstrip("/")
        if decoded_href.endswith(norm_rel) and len(decoded_href) <= len(norm_rel) + 16:
            continue
        is_dir = response.find(".//{DAV:}collection") is not None
        name = decoded_href.split("/")[-1]
        if not name:
            continue
        full_rel = f"{norm_rel}/{name}"
        if is_dir:
            subdirs.append(full_rel)
        else:
            size_el = response.find(".//{DAV:}getcontentlength")
            fsize = int(size_el.text) if (size_el is not None and size_el.text and size_el.text.isdigit()) else 0
            files.append({"path": full_rel, "size": fsize})
    return subdirs, files


def _read_dir_with_retry(current: str, config: dict, skip_keywords: list, retry_count: int, retry_delay: float):
    last_exc = None
    for attempt in range(retry_count + 1):
        try:
            if _is_local_drive_path(current) or (os.path.exists(current) and os.path.isdir(current)):
                if not os.path.exists(current):
                    raise FileNotFoundError(f"本地路径不存在或挂载盘未就绪: {current}")
                entries = list(os.scandir(current))
                subdirs = [e.path for e in entries if e.is_dir() and not _should_skip_dir(e.path, skip_keywords)]
                files = []
                for e in entries:
                    if e.is_file():
                        try:
                            fsize = e.stat().st_size
                        except OSError:
                            fsize = 0
                        files.append({"path": e.path, "size": fsize})
                return subdirs, files
            else:
                raw_subdirs, files = list_webdav_dir(current, config)
                subdirs = [sd for sd in raw_subdirs if not _should_skip_dir(sd, skip_keywords)]
                return subdirs, files
        except PermissionError:
            raise
        except Exception as e:
            last_exc = e
            if attempt < retry_count:
                logger.warning("读取目录异常，准备第 %d/%d 次重试 [%s]: %s", attempt + 1, retry_count, current, e)
                time.sleep(retry_delay)
    raise last_exc


def run_scan(base_dir: Path, config: dict, target_path: str = "", storage: dict = None):
    if SCAN_STATE["running"]:
        return
    SCAN_STATE.update({
        "status": "running",
        "running": True,
        "current_dir": "",
        "scanned_dirs": 0,
        "remaining_dirs": 0,
        "found_videos": 0,
        "added_items": 0,
        "skipped_items": 0,
        "tmdb_matched": 0,
        "tmdb_fallback": 0,
        "last_error": "",
    })

    st = storage or {}
    db_path = Path(st.get("db_path", base_dir / "windcine.db"))
    images_dir = Path(st.get("images_dir", base_dir / "images"))
    state_dir = Path(st.get("state_dir", base_dir / "state"))

    state_dir.mkdir(parents=True, exist_ok=True)
    images_dir.mkdir(parents=True, exist_ok=True)
    init_db(db_path)

    queue_file = state_dir / "scan_queue.txt"
    cursor_file = state_dir / "scan_cursor.txt"

    scan_cfg = config.get("scan", {})
    video_exts = {ext.lower() for ext in scan_cfg.get("video_exts", VIDEO_EXTS)}
    sub_exts = {ext.lower() for ext in scan_cfg.get("subtitle_exts", SUBTITLE_EXTS)}
    skip_keywords = scan_cfg.get("skip_keywords", [])
    # 默认不截断子目录（0 表示不限制），避免平铺电影目录丢失
    max_sub_dirs = int(scan_cfg.get("max_sub_dirs", 0))
    sleep_normal = float(scan_cfg.get("scan_interval", scan_cfg.get("sleep_seconds", 1.0)))
    sleep_skip = float(scan_cfg.get("skip_interval", 0.4))
    tmdb_delay = float(scan_cfg.get("tmdb_delay", 0.4))
    retry_count = max(0, int(scan_cfg.get("retry_count", 2)))
    retry_delay = max(0.2, float(scan_cfg.get("retry_delay", 2.0)))
    max_empty = int(scan_cfg.get("max_consecutive_empty", 50))
    max_errors = int(scan_cfg.get("max_consecutive_errors", 3))

    final_status = "finished"

    try:
        default_root = config.get("webdav", {}).get("root_path", "/")
        if target_path:
            norm_target = os.path.normpath(target_path) if _is_local_drive_path(target_path) else target_path
            queue = [norm_target]
            cursor = 0
        elif queue_file.exists() and cursor_file.exists():
            queue = [line.strip() for line in queue_file.read_text(encoding="utf-8").splitlines() if line.strip()]
            cursor = int(cursor_file.read_text(encoding="utf-8").strip() or "0")
            if cursor >= len(queue):
                queue = [default_root]
                cursor = 0
        else:
            queue = [default_root]
            cursor = 0

        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        consecutive_empty = 0
        consecutive_errors = 0

        # 当前扫描会话内剧集刮削缓存，避免同一部剧集每集重复请求 TMDB
        tv_meta_cache = {}

        while cursor < len(queue):
            current = queue[cursor]
            SCAN_STATE["current_dir"] = current
            SCAN_STATE["remaining_dirs"] = max(0, len(queue) - cursor)

            if _should_skip_dir(current, skip_keywords):
                logger.info("跳过系统/忽略目录 (%d/%d): %s", cursor + 1, len(queue), current)
                cursor += 1
                if not target_path:
                    cursor_file.write_text(str(cursor), encoding="utf-8")
                continue

            logger.info("扫描目录 (%d/%d): %s", cursor + 1, len(queue), current)

            try:
                subdirs, files = _read_dir_with_retry(current, config, skip_keywords, retry_count, retry_delay)
                consecutive_errors = 0
            except PermissionError as e:
                logger.warning("无权限访问目录，已自动跳过 [%s]: %s", current, e)
                cursor += 1
                if not target_path:
                    cursor_file.write_text(str(cursor), encoding="utf-8")
                continue
            except Exception as e:
                consecutive_errors += 1
                logger.error("读取目录失败 (%d/%d) [%s]: %s", consecutive_errors, max_errors, current, e)
                SCAN_STATE["last_error"] = str(e)
                if consecutive_errors >= max_errors:
                    # 仅在全库模式下保存断点，避免指定路径扫描污染全库断点
                    if not target_path:
                        queue_file.write_text("\n".join(queue), encoding="utf-8")
                        cursor_file.write_text(str(cursor), encoding="utf-8")
                    final_status = "paused"
                    break
                cursor += 1
                continue

            if max_sub_dirs > 0 and len(subdirs) > max_sub_dirs:
                logger.warning("子目录数量超过上限 (%d > %d)，已截断保留前 %d 个 [%s]", len(subdirs), max_sub_dirs, max_sub_dirs, current)
                subdirs = subdirs[:max_sub_dirs]

            video_files = [
                f_info for f_info in files
                if Path(f_info["path"]).suffix.lower() in video_exts
                and not any(kw and kw.lower() in os.path.basename(f_info["path"]).lower() for kw in skip_keywords)
            ]
            if not video_files and not subdirs:
                consecutive_empty += 1
                if consecutive_empty >= max_empty:
                    logger.warning("连续空目录达到阈值 (%d)，触发防风控熔断停止", max_empty)
                    final_status = "paused"
                    break
            else:
                consecutive_empty = 0

            for sd in subdirs:
                if sd not in queue:
                    queue.append(sd)

            for f_info in video_files:
                vf = f_info["path"]
                fsize = int(f_info.get("size") or 0)
                SCAN_STATE["found_videos"] += 1

                matched_subs = _match_subtitles_for_video(vf, files, sub_exts)
                subs_json = json.dumps(matched_subs, ensure_ascii=False)

                # 检查是否已存在于 media 或 episodes 表
                cur.execute("SELECT id, file_size FROM media WHERE file_path = ?", (vf,))
                existing_media = cur.fetchone()
                cur.execute("SELECT id, file_size FROM episodes WHERE file_path = ?", (vf,))
                existing_ep = cur.fetchone()

                if existing_media or existing_ep:
                    SCAN_STATE["skipped_items"] += 1
                    if existing_media:
                        if matched_subs:
                            cur.execute("UPDATE media SET subtitles_json = ? WHERE id = ?", (subs_json, existing_media[0]))
                        if fsize > 0 and not existing_media[1]:
                            cur.execute("UPDATE media SET file_size = ? WHERE id = ?", (fsize, existing_media[0]))
                    if existing_ep:
                        if matched_subs:
                            cur.execute("UPDATE episodes SET subtitles_json = ? WHERE id = ?", (subs_json, existing_ep[0]))
                        if fsize > 0 and not existing_ep[1]:
                            cur.execute("UPDATE episodes SET file_size = ? WHERE id = ?", (fsize, existing_ep[0]))
                    conn.commit()
                    continue

                title, year, is_tv, season_num, episode_num = parse_media_filename(vf)
                cache_key = f"{title.lower()}|{year}|{'tv' if is_tv else 'movie'}"

                if is_tv and cache_key in tv_meta_cache:
                    meta = tv_meta_cache[cache_key]
                else:
                    meta = search_tmdb(title, year, config, images_dir, prefer_tv=is_tv)
                    if meta:
                        SCAN_STATE["tmdb_matched"] += 1
                    else:
                        SCAN_STATE["tmdb_fallback"] += 1
                    if is_tv:
                        tv_meta_cache[cache_key] = meta
                    if tmdb_delay > 0:
                        time.sleep(tmdb_delay)

                resolved_type = meta.get("media_type") or ("tv" if is_tv else "movie")
                resolved_title = meta.get("title") or title
                resolved_year = meta.get("year") or year
                tmdb_id = meta.get("tmdb_id")

                if resolved_type == "tv" or is_tv:
                    # 查找已有的主剧集条目（优先按 tmdb_id 聚合，其次按标题+年份聚合）
                    parent_media_id = None
                    if tmdb_id:
                        cur.execute("SELECT id FROM media WHERE tmdb_id = ? AND media_type = 'tv'", (tmdb_id,))
                        row = cur.fetchone()
                        if row:
                            parent_media_id = row[0]
                    if not parent_media_id:
                        cur.execute(
                            "SELECT id FROM media WHERE title = ? AND media_type = 'tv' AND year = ?",
                            (resolved_title, resolved_year),
                        )
                        row = cur.fetchone()
                        if row:
                            parent_media_id = row[0]

                    if not parent_media_id:
                        cur.execute(
                            """
                            INSERT INTO media
                            (title, original_title, media_type, year, rating, overview, genres, countries, cast_json, subtitles_json, poster_file, file_path, file_size, tmdb_id)
                            VALUES (?, ?, 'tv', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                resolved_title,
                                meta.get("original_title", ""),
                                resolved_year,
                                meta.get("rating", 0),
                                meta.get("overview", ""),
                                meta.get("genres", ""),
                                meta.get("countries", ""),
                                meta.get("cast_json", "[]"),
                                subs_json,
                                meta.get("poster_file", ""),
                                vf,
                                fsize,
                                tmdb_id,
                            ),
                        )
                        parent_media_id = cur.lastrowid
                        SCAN_STATE["added_items"] += 1

                    s_no = season_num if season_num is not None else 1
                    e_no = episode_num if episode_num is not None else 1
                    cur.execute(
                        """
                        INSERT OR IGNORE INTO episodes
                        (media_id, season, episode, title, file_path, file_size, subtitles_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (parent_media_id, s_no, e_no, Path(vf).stem, vf, fsize, subs_json),
                    )
                    # 同步更新主剧集总大小
                    cur.execute("SELECT COALESCE(SUM(file_size), 0) FROM episodes WHERE media_id = ?", (parent_media_id,))
                    total_tv_size = cur.fetchone()[0]
                    cur.execute("UPDATE media SET file_size = ? WHERE id = ?", (total_tv_size, parent_media_id))
                    conn.commit()
                else:
                    cur.execute(
                        """
                        INSERT OR IGNORE INTO media
                        (title, original_title, media_type, year, rating, overview, genres, countries, cast_json, subtitles_json, poster_file, file_path, file_size, tmdb_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            resolved_title,
                            meta.get("original_title", ""),
                            "movie",
                            resolved_year,
                            meta.get("rating", 0),
                            meta.get("overview", ""),
                            meta.get("genres", ""),
                            meta.get("countries", ""),
                            meta.get("cast_json", "[]"),
                            subs_json,
                            meta.get("poster_file", ""),
                            vf,
                            fsize,
                            tmdb_id,
                        ),
                    )
                    if cur.rowcount > 0:
                        SCAN_STATE["added_items"] += 1
                    conn.commit()

            cursor += 1
            SCAN_STATE["scanned_dirs"] += 1
            SCAN_STATE["remaining_dirs"] = max(0, len(queue) - cursor)
            if not target_path:
                queue_file.write_text("\n".join(queue), encoding="utf-8")
                cursor_file.write_text(str(cursor), encoding="utf-8")

            time.sleep(sleep_normal if video_files else sleep_skip)

        conn.close()
        logger.info(
            "扫描结束：扫描目录 %d 个，发现视频 %d 个，新增 %d 项，跳过已入库 %d 项，TMDB匹配 %d / 未匹配 %d",
            SCAN_STATE["scanned_dirs"],
            SCAN_STATE["found_videos"],
            SCAN_STATE["added_items"],
            SCAN_STATE["skipped_items"],
            SCAN_STATE["tmdb_matched"],
            SCAN_STATE["tmdb_fallback"],
        )
    finally:
        SCAN_STATE["running"] = False
        SCAN_STATE["status"] = final_status
        SCAN_STATE["current_dir"] = ""
        SCAN_STATE["remaining_dirs"] = 0


def _build_stream_url(file_path: str) -> str:
    if not file_path:
        return ""
    if _is_local_drive_path(file_path) or os.path.exists(file_path):
        return f"/api/stream?path={urllib.parse.quote(file_path)}"
    return file_path


def _parse_subtitles(raw_json: str) -> list:
    try:
        raw_subs = json.loads(raw_json or "[]")
    except Exception:
        raw_subs = []
    subtitles = []
    for s in raw_subs:
        sp = s.get("file_path") or s.get("url") or ""
        if not sp:
            continue
        subtitles.append({"lang": s.get("lang", "字幕"), "url": _build_stream_url(sp)})
    return subtitles


def _enrich_item_for_ui(row_dict: dict, episodes_rows: list = None) -> dict:
    """将数据库记录转换为前端 index.html 所需的完整字段格式"""
    year_str = str(row_dict.get("year") or "").strip()
    release_year = int(year_str) if year_str.isdigit() else None
    genres = [g.strip() for g in str(row_dict.get("genres") or "").split(",") if g.strip()]
    countries = [c.strip() for c in str(row_dict.get("countries") or "").split(",") if c.strip()]
    file_path = row_dict.get("file_path") or ""
    ext = Path(file_path).suffix.lstrip(".").upper() if file_path else ""
    raw_size = int(row_dict.get("file_size") or 0)

    # 若历史数据中 file_size 为 0 但本地文件存在，动态补读一次文件大小
    if raw_size <= 0 and file_path and (_is_local_drive_path(file_path) or os.path.exists(file_path)):
        try:
            if os.path.exists(file_path):
                raw_size = os.path.getsize(file_path)
        except OSError:
            pass

    episodes = []
    if episodes_rows:
        seasons_set = set()
        total_ep_bytes = 0
        for ep in episodes_rows:
            ep_path = ep.get("file_path") or ""
            ep_size = int(ep.get("file_size") or 0)
            if ep_size <= 0 and ep_path and os.path.exists(ep_path):
                try:
                    ep_size = os.path.getsize(ep_path)
                except OSError:
                    pass
            total_ep_bytes += ep_size
            seasons_set.add(int(ep.get("season") or 1))
            episodes.append({
                "id": ep.get("id"),
                "season": int(ep.get("season") or 1),
                "episode": int(ep.get("episode") or 1),
                "title": ep.get("title") or "",
                "file_size": format_file_size(ep_size),
                "stream_url": _build_stream_url(ep_path),
                "subtitles": _parse_subtitles(ep.get("subtitles_json") or "[]"),
            })
        if total_ep_bytes > 0:
            raw_size = total_ep_bytes
        if seasons_set:
            ext = f"{ext} · 共{len(seasons_set)}季{len(episodes)}集".strip(" ·")

    try:
        raw_cast = json.loads(row_dict.get("cast_json") or "[]")
    except Exception:
        raw_cast = []

    credits = []
    for idx, c in enumerate(raw_cast):
        credits.append({
            "person_id": c.get("person_id") or (idx + 1),
            "name": c.get("name", ""),
            "role_type": c.get("role_type", "actor"),
            "role_name": c.get("role_name") or c.get("character") or "",
            "avatar_file": c.get("avatar_file", ""),
        })

    return {
        "id": row_dict.get("id"),
        "media_type": row_dict.get("media_type") or "movie",
        "title": row_dict.get("title") or "",
        "original_title": row_dict.get("original_title") or "",
        "release_year": release_year,
        "year": year_str,
        "rating": float(row_dict.get("rating") or 0),
        "overview": row_dict.get("overview") or "",
        "format_info": ext,
        "file_size": format_file_size(raw_size),
        "genres": genres,
        "countries": countries,
        "poster_file": row_dict.get("poster_file") or "",
        "stream_url": _build_stream_url(file_path),
        "episodes": episodes,
        "subtitles": _parse_subtitles(row_dict.get("subtitles_json") or "[]"),
        "credits": credits,
    }


def get_filters(db_path: Path) -> dict:
    if not db_path.exists():
        return {"genres": [], "countries": []}
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("SELECT genres, countries FROM media")
    genre_set = set()
    country_set = set()
    for g_str, c_str in cur.fetchall():
        for g in str(g_str or "").split(","):
            g = g.strip()
            if g:
                genre_set.add(g)
        for c in str(c_str or "").split(","):
            c = c.strip()
            if c:
                country_set.add(c)
    conn.close()
    return {
        "genres": [{"id": g, "name": g} for g in sorted(genre_set)],
        "countries": [{"code": c, "name": c} for c in sorted(country_set)],
    }


def query_media(
    db_path: Path,
    q: str = "",
    media_type: str = "",
    genre: str = "",
    country: str = "",
    year: str = "",
    person: str = "",
    sort: str = "added",
    page: int = 1,
    page_size: int = 60,
) -> dict:
    if not db_path.exists():
        return {"total": 0, "items": []}
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    where = []
    params = []
    if q:
        where.append("(title LIKE ? OR original_title LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%"])
    if media_type:
        where.append("media_type = ?")
        params.append(media_type)
    if genre:
        where.append("genres LIKE ?")
        params.append(f"%{genre}%")
    if country:
        where.append("countries LIKE ?")
        params.append(f"%{country}%")
    if year:
        if year == "2020s":
            where.append("CAST(year AS INTEGER) >= 2020")
        elif year == "2010s":
            where.append("CAST(year AS INTEGER) BETWEEN 2010 AND 2019")
        elif year == "2000s":
            where.append("CAST(year AS INTEGER) BETWEEN 2000 AND 2009")
        elif year == "1990s":
            where.append("CAST(year AS INTEGER) > 0 AND CAST(year AS INTEGER) < 2000")
        else:
            where.append("year = ?")
            params.append(year)
    if person:
        where.append("cast_json LIKE ?")
        params.append(f"%{person}%")

    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    order_map = {
        "added": "id DESC",
        "release": "year DESC, id DESC",
        "year": "year DESC, id DESC",
        "rating": "rating DESC, id DESC",
    }
    order_sql = order_map.get(sort, "id DESC")

    cur.execute(f"SELECT COUNT(*) FROM media {where_sql}", params)
    total = cur.fetchone()[0]

    offset = max(0, (page - 1) * page_size)
    cur.execute(
        f"SELECT * FROM media {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
        params + [page_size, offset],
    )
    rows = [dict(r) for r in cur.fetchall()]
    items = []
    for row_dict in rows:
        ep_rows = None
        if row_dict.get("media_type") == "tv":
            cur.execute(
                "SELECT * FROM episodes WHERE media_id = ? ORDER BY season ASC, episode ASC, id ASC",
                (row_dict["id"],),
            )
            ep_rows = [dict(er) for er in cur.fetchall()]
        items.append(_enrich_item_for_ui(row_dict, ep_rows))
    conn.close()
    return {"total": total, "items": items}


def get_media_detail(db_path: Path, media_id: int):
    if not db_path.exists():
        return None
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM media WHERE id = ?", (media_id,))
    row = cur.fetchone()
    if not row:
        conn.close()
        return None
    row_dict = dict(row)
    ep_rows = None
    if row_dict.get("media_type") == "tv":
        cur.execute(
            "SELECT * FROM episodes WHERE media_id = ? ORDER BY season ASC, episode ASC, id ASC",
            (media_id,),
        )
        ep_rows = [dict(er) for er in cur.fetchall()]
    conn.close()
    return _enrich_item_for_ui(row_dict, ep_rows)
