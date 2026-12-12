@echo off
setlocal
rem The app lives one folder up from this "optional" folder.
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
cd /d "%ROOT%"
title OBS Subtitles

rem --- Find a working Python (ignore the Microsoft Store stub) ---
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY python --version >nul 2>nul && set "PY=python"

rem --- Not found: install Python 3.12 with winget (built into Windows 10/11) ---
if not defined PY (
    echo Python was not found. Installing Python 3.12 - this happens only once...
    winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
    if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
)
if not defined PY (
    echo.
    echo Could not install Python automatically.
    echo Please install Python 3.12 from https://www.python.org/downloads/
    echo ^(tick "Add python.exe to PATH"^), then double-click this file again.
    pause
    exit /b 1
)

rem --- Run it. The script installs its own packages on the first run. ---
%PY% "%ROOT%\obs_subtitles_v1.py" %*
if errorlevel 1 (
    echo.
    echo Something went wrong - see the messages above.
    pause
)
