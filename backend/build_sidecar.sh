#!/usr/bin/env bash
set -e

echo "Compiling Python backend into a standalone sidecar binary using PyInstaller..."
pyinstaller --noconfirm --onedir --windowed \
    --name "python-sidecar" \
    --add-data "config.py:." \
    --add-data "dsp.py:." \
    --add-data "audio_support.py:." \
    --add-data "audio_engine.py:." \
    --add-data "ai_pipeline.py:." \
    --add-data "schemas.py:." \
    --add-data "state.py:." \
    --add-data "session_manager.py:." \
    main.py

echo "Build complete. Executable generated in backend/dist/python-sidecar"
