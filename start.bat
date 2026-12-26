@echo off
setlocal
title SPCardlog - Silver Palace Gacha Tracker
cd /d "%~dp0"

echo ====================================================================
echo   SPCardlog - System Prerequisite Check and Auto-Setup
echo ====================================================================

rem Add common uv install directories to PATH for this session
set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%LOCALAPPDATA%\Programs\uv;%PATH%"

rem 1) Check if SPCardlog is already running on port 8765
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8765/api/health' -TimeoutSec 2 -UseBasicParsing; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>nul
if not errorlevel 1 (
    echo [INFO] SPCardlog is already running on http://127.0.0.1:8765
    echo [INFO] Opening browser...
    start "" "http://127.0.0.1:8765"
    goto :end
)

rem 2) Check existing .venv and verify core packages are importable
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import fastapi, uvicorn, httpx, mitmproxy, yaml, pydantic" >nul 2>nul
    if not errorlevel 1 (
        echo [OK] Local virtual environment and dependencies verified.
        goto :run_venv
    )
    echo [WARN] Existing .venv is incomplete. Re-syncing dependencies...
)

rem 3) Check if uv is installed (preferred: manages Python 3.13 + deps automatically)
where uv >nul 2>nul
if not errorlevel 1 goto :setup_uv

rem 4) Check if system Python >= 3.11 is installed
where python >nul 2>nul
if not errorlevel 1 (
    python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
    if not errorlevel 1 goto :setup_py
    echo [WARN] System Python is older than 3.11. Will install uv to manage Python 3.13 automatically.
)

rem 5) Neither uv nor Python 3.11+ found -> auto-install uv
echo [INFO] Python 3.11+ / uv not found. Auto-installing uv...
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%LOCALAPPDATA%\Programs\uv;%PATH%"
where uv >nul 2>nul
if not errorlevel 1 (
    echo [OK] uv installed successfully.
    goto :setup_uv
)

echo [WARN] PowerShell uv installer failed. Trying winget...
where winget >nul 2>nul
if not errorlevel 1 (
    winget install --id astral-sh.uv -e --accept-source-agreements --accept-package-agreements
    set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%LOCALAPPDATA%\Programs\uv;%PATH%"
    where uv >nul 2>nul
    if not errorlevel 1 (
        echo [OK] uv installed via winget.
        goto :setup_uv
    )
)

echo [ERROR] Auto-installation of uv failed.
echo Please check your network connection or manually install Python 3.11+ from https://www.python.org/
goto :end

:setup_uv
echo [INFO] Using uv to install Python 3.13 and sync dependencies (Tsinghua mirror)...
uv sync --python 3.13 --default-index https://pypi.tuna.tsinghua.edu.cn/simple
if not errorlevel 1 goto :run_venv
echo [WARN] Tsinghua mirror failed, falling back to official PyPI...
uv sync --python 3.13
if errorlevel 1 (
    echo [ERROR] uv sync failed. Please check your network connection.
    goto :end
)
goto :run_venv

:setup_py
echo [INFO] Found system Python 3.11+. Creating virtual environment (.venv)...
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv.
        goto :end
    )
)
echo [INFO] Installing dependencies via Tsinghua PyPI mirror...
".venv\Scripts\python.exe" -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple --timeout 30 fastapi "uvicorn[standard]" httpx mitmproxy pyyaml pydantic
if not errorlevel 1 goto :run_venv
echo [WARN] Tsinghua mirror failed, falling back to official PyPI...
".venv\Scripts\python.exe" -m pip install --timeout 30 fastapi "uvicorn[standard]" httpx mitmproxy pyyaml pydantic
if errorlevel 1 (
    echo [ERROR] Dependency installation failed. Please check your network connection.
    goto :end
)
goto :run_venv

:run_venv
echo [INFO] Starting SPCardlog web console...
".venv\Scripts\python.exe" main.py serve
if errorlevel 1 (
    echo [ERROR] SPCardlog exited with an error. Check logs\spcardlog.log for details.
)

:end
pause
