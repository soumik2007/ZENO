@echo off
setlocal enabledelayedexpansion

title [Android Voice Agent] Live On-Device Brain Monitor

echo ========================================================
echo       LIVE ON-DEVICE AGENT MONITOR (FROM PHONE)
echo ========================================================
echo.

set "ADB_PATH=%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe"

if exist "%ADB_PATH%" (
    set "ADB=%ADB_PATH%"
) else (
    where adb >nul 2>&1
    if !errorlevel! equ 0 (
        set "ADB=adb"
    ) else (
        echo [ERROR] ADB not found!
        echo Please ensure Android SDK platform-tools is installed or plug your phone via USB.
        echo.
        pause
        exit /b 1
    )
)

echo [*] Checking for connected Android phone via ADB...
"%ADB%" devices
echo.

echo ========================================================
echo  STREAMING LIVE DECISIONS FROM YOUR PHONE'S ON-DEVICE ENGINE
echo  (Press Ctrl+C to stop)
echo ========================================================
echo.

"%ADB%" logcat -c
"%ADB%" logcat -v time -s OnDeviceEngine:I OnDevicePlanner:I OnDeviceExecutor:I AgentA11yService:I

pause
