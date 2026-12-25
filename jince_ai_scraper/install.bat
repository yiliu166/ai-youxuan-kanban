@echo off
cd /d "%~dp0"
setlocal EnableExtensions

set "PY="
if exist "%~dp0python\python.exe" set "PY=%~dp0python\python.exe"
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY (
    for /f "delims=" %%P in ('where python 2^>nul') do (
        if not defined PY set "PY=%%P"
    )
)
if not defined PY (
    echo Python not found. Install Python 3.12 64-bit, then run this file again.
    pause
    exit /b 100
)
echo Python: %PY%
echo.

echo [1/2] Install playwright from local wheels ...
set "PIP_OK="
if exist "%~dp0wheels\playwright-1.63.0-py3-none-win_amd64.whl" (
    "%PY%" -m pip install --disable-pip-version-check --no-index --find-links="%~dp0wheels" -r "%~dp0requirements.txt"
    if not errorlevel 1 set "PIP_OK=1"
)
if not defined PIP_OK call :pip_from "https://pypi.tuna.tsinghua.edu.cn/simple" "pypi.tuna.tsinghua.edu.cn" "Tsinghua"
if not defined PIP_OK call :pip_from "https://mirrors.aliyun.com/pypi/simple" "mirrors.aliyun.com" "Aliyun"
if not defined PIP_OK call :pip_from "https://pypi.mirrors.ustc.edu.cn/simple" "pypi.mirrors.ustc.edu.cn" "USTC"
if not defined PIP_OK (
    echo Mirrors failed. Trying PyPI, this can be slow ...
    "%PY%" -m pip install --disable-pip-version-check --find-links="%~dp0wheels" --timeout 60 --retries 1 -r "%~dp0requirements.txt"
    if not errorlevel 1 set "PIP_OK=1"
)
if not defined PIP_OK (
    echo pip install failed
    pause
    exit /b 1
)

echo.
echo [2/2] Check browser ...
set "BROWSER="
if exist "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" set "BROWSER=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
if not defined BROWSER if exist "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" set "BROWSER=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
if not defined BROWSER if exist "%LocalAppData%\Google\Chrome\Application\chrome.exe" set "BROWSER=%LocalAppData%\Google\Chrome\Application\chrome.exe"
if not defined BROWSER if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "BROWSER=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if not defined BROWSER if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" set "BROWSER=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if not defined BROWSER (
    for /d %%D in ("%LocalAppData%\ms-playwright\chromium-*") do (
        if exist "%%D\chrome-win64\chrome.exe" set "BROWSER=%%D\chrome-win64\chrome.exe"
        if not defined BROWSER if exist "%%D\chrome-win\chrome.exe" set "BROWSER=%%D\chrome-win\chrome.exe"
    )
)
if defined BROWSER (
    echo Browser already present, skip Chromium download:
    echo   %BROWSER%
    echo.
    echo OK
    pause
    exit /b 0
)

echo Edge/Chrome not found. Downloading Chromium from mirror ...
set "PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright"
"%PY%" -m playwright install chromium
if errorlevel 1 (
    echo Mirror failed. Trying official host, this can be slow ...
    set "PLAYWRIGHT_DOWNLOAD_HOST="
    "%PY%" -m playwright install chromium
    if errorlevel 1 (
        echo Chromium download failed. Install Edge or Chrome, then run again. No Chromium download is required.
        pause
        exit /b 1
    )
)
echo OK
pause
exit /b 0

:pip_from
echo Local wheels did not match this Python. Trying %~3 ...
"%PY%" -m pip install --disable-pip-version-check --find-links="%~dp0wheels" -i "%~1" --trusted-host "%~2" --timeout 30 --retries 1 -r "%~dp0requirements.txt"
if not errorlevel 1 set "PIP_OK=1"
exit /b 0
