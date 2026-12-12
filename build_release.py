import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
os.chdir(BASE_DIR)


def get_version() -> str:
    cfg_path = BASE_DIR / "config.json"
    if cfg_path.exists():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            ver = str(cfg.get("version", "1.0.0")).strip()
            if ver:
                return ver
        except Exception as e:
            print(f"[WARN] 读取 config.json 版本号失败，使用默认版本 1.0.0: {e}")
    return "1.0.0"


def write_version_file(ver: str, target: Path):
    nums = [int(x) for x in re.findall(r"\d+", ver)]
    nums = (nums + [0, 0, 0, 0])[:4]
    ver_tuple = tuple(nums)

    content = f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={ver_tuple},
    prodvers={ver_tuple},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '080404b0',
        [
          StringStruct('CompanyName', 'WindCine'),
          StringStruct('FileDescription', 'WindCine 风影库'),
          StringStruct('FileVersion', '{ver}'),
          StringStruct('InternalName', 'WindCine'),
          StringStruct('OriginalFilename', 'WindCine.exe'),
          StringStruct('ProductName', 'WindCine 风影库'),
          StringStruct('ProductVersion', '{ver}')
        ]
      )
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""
    target.write_text(content, encoding="utf-8")


def clean_paths(paths):
    for p in paths:
        path_obj = BASE_DIR / p
        if path_obj.is_dir():
            shutil.rmtree(path_obj, ignore_errors=True)
        elif path_obj.exists():
            try:
                path_obj.unlink()
            except OSError:
                pass


def main():
    print("========================================================")
    print("         WindCine Release and GitHub Sync Tool")
    print("========================================================")
    print()

    if shutil.which("pyinstaller") is None:
        print("[ERROR] pyinstaller not found. Run: pip install pyinstaller")
        sys.exit(1)

    ver = get_version()
    ver_file = BASE_DIR / "_version_info.tmp"

    clean_paths(["build", "dist", "WindCine_Release", "WindCine.spec", "_version_info.tmp"])

    try:
        print(f"[1/4] Generating PE version info (v{ver}) and building WindCine.exe ...")
        write_version_file(ver, ver_file)

        cmd = [
            "pyinstaller",
            "--noconfirm",
            "--onefile",
            "--windowed",
            "--name", "WindCine",
            "--icon", "logo.ico",
            "--version-file", str(ver_file),
            "--add-data", "index.html;.",
            "--add-data", "logo.png;.",
            "--add-data", "logo.ico;.",
            "--hidden-import", "log_sanitizer",
            "--hidden-import", "scanner",
            "--hidden-import", "pystray",
            "--hidden-import", "PIL",
            "--hidden-import", "uvicorn.logging",
            "--hidden-import", "uvicorn.loops",
            "--hidden-import", "uvicorn.loops.auto",
            "--hidden-import", "uvicorn.protocols",
            "--hidden-import", "uvicorn.protocols.http",
            "--hidden-import", "uvicorn.protocols.http.auto",
            "--hidden-import", "uvicorn.protocols.websockets",
            "--hidden-import", "uvicorn.protocols.websockets.auto",
            "--hidden-import", "uvicorn.lifespan",
            "--hidden-import", "uvicorn.lifespan.on",
            "main.py",
        ]
        res = subprocess.run(cmd)
        if res.returncode != 0:
            print("\n[ERROR] Build failed. Check the log above.")
            sys.exit(res.returncode)

        print("\n[2/4] Preparing WindCine_Release folder ...")
        rel_dir = BASE_DIR / "WindCine_Release"
        rel_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(BASE_DIR / "dist" / "WindCine.exe", rel_dir / "WindCine.exe")

        for fname in ["index.html", "config.json", "logo.ico", "logo.png"]:
            src = BASE_DIR / fname
            if src.exists():
                shutil.copy2(src, rel_dir / fname)

        for txt in BASE_DIR.glob("*.txt"):
            if txt.name.lower() not in ("requirements.txt", "_version_info.tmp"):
                shutil.copy2(txt, rel_dir / txt.name)

        print("[3/4] Syncing clean GitHub files to D:\\git ...")
        git_dir = Path(r"D:\git")
        git_dir.mkdir(parents=True, exist_ok=True)
        for item in git_dir.iterdir():
            if item.is_file():
                try:
                    item.unlink()
                except OSError:
                    pass

        repo_files = [
            "main.py",
            "scanner.py",
            "log_sanitizer.py",
            "build_release.py",
            "build_release.bat",
            "index.html",
            "config.json",
            "logo.ico",
            "logo.png",
            "start.vbs",
            "start.sh",
            "README.md",
            "README_ZH.md",
            "requirements.txt",
            "Dockerfile",
            "docker-compose.yml",
        ]
        for fname in repo_files:
            src = BASE_DIR / fname
            if src.exists():
                shutil.copy2(src, git_dir / fname)

        for txt in BASE_DIR.glob("*.txt"):
            if txt.name != "_version_info.tmp":
                shutil.copy2(txt, git_dir / txt.name)

        print("[4/4] Cleaning build cache ...")
    finally:
        clean_paths(["build", "dist", "WindCine.spec", "_version_info.tmp"])

    print()
    print("========================================================")
    print(f"Build Complete! (v{ver})")
    print("  1. Release folder : WindCine_Release\\ (includes index.html)")
    print("  2. GitHub folder  : D:\\git\\ (clean repo files only)")
    print("========================================================")


if __name__ == "__main__":
    main()
