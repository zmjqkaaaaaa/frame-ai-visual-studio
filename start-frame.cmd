@echo off
setlocal
title FRAME
cd /d "%~dp0"
set "FRAME_PYTHON=python"
if exist ".venv\Scripts\python.exe" (
    set "FRAME_PYTHON=.venv\Scripts\python.exe"
) else (
    where python >nul 2>nul
    if errorlevel 1 (
        echo Python was not found on PATH. See README.md.
        pause
        exit /b 1
    )
)
"%FRAME_PYTHON%" frame.py %*
if errorlevel 1 (
    pause
    exit /b 1
)
