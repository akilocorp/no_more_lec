#!/bin/bash
set -e
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! command -v ffmpeg >/dev/null; then
    echo 'Install FFmpeg with brew install ffmpeg, then double-click this launcher again.'
    exit 1
fi
if [ ! -x .venv/bin/python ] || ! .venv/bin/python -c 'import streamlit, playwright, yt_dlp, faster_whisper' >/dev/null 2>&1; then
    if ! command -v uv >/dev/null; then
        echo 'Install uv with brew install uv, then double-click this launcher again.'
        exit 1
    fi
    uv venv --allow-existing --python 3.12 .venv
    uv pip install --python .venv/bin/python -r requirements.txt
fi
exec .venv/bin/python -m streamlit run app.py --server.address 127.0.0.1 --server.headless false --browser.serverAddress localhost
