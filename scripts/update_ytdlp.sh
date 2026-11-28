#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
venv/bin/python -m pip install --upgrade "yt-dlp[default]"
venv/bin/python -m pip check
venv/bin/python -m yt_dlp --version
