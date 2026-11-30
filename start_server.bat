@echo off
title Android Voice Agent Server
color 0b

echo ========================================================
echo        STARTING ANDROID VOICE AGENT SERVER
echo ========================================================
echo.

cd /d "%~dp0server"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found in server\.venv!
    echo Please make sure the virtual environment exists.
    pause
    exit /b 1
)

echo [*] Checking for connected Android devices via ADB...
set "ADB_PATH=%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe"
if exist "%ADB_PATH%" (
    "%ADB_PATH%" reverse tcp:8000 tcp:8000 >nul 2>&1
    if %ERRORLEVEL% EQU 0 (
        echo [OK] ADB reverse tunnel enabled for port 8000.
    ) else (
        echo [INFO] No ADB device connected right now.
    )
)

echo.
echo ========================================================
echo  CONNECTIVITY INFO FOR YOUR PHONE AND BROWSER:
echo ========================================================
echo  * Laptop Control Console:  http://localhost:8000
echo  * Phone Wi-Fi URL:         ws://192.168.29.82:8000/ws/agent
echo  * Phone USB Cable URL:     ws://127.0.0.1:8000/ws/agent
echo ========================================================
echo.
echo [*] Starting Uvicorn server on port 8000...
echo.

.\.venv\Scripts\python.exe -m uvicorn main:app --host 0.0.0.0 --port 8000

pause
