#!/usr/bin/env bash
set -e

# 1. Lock working directory to script folder
cd "$(dirname "$0")"

echo "========================================================"
echo "         WindCine Media Library Linux Launcher (Python)"
echo "========================================================"

# 2. Check Python3 environment
if ! command -v python3 >/dev/null 2>&1; then
    echo "[ERROR] python3 not found. Run: sudo apt update && sudo apt install -y python3 python3-pip"
    exit 1
fi

# 3. Check and auto-install required packages
if ! python3 -c "import fastapi, uvicorn, requests, pystray, PIL" >/dev/null 2>&1; then
    echo "[INFO] Missing dependencies detected. Installing packages..."
    if [ -f "requirements.txt" ]; then
        python3 -m pip install -r requirements.txt
    else
        python3 -m pip install fastapi uvicorn requests pystray pillow
    fi
fi

# 4. Start silently in background (application writes logs to windcine.log)
nohup python3 main.py >/dev/null 2>&1 &
echo "[OK] WindCine started in background (PID: $!)"
