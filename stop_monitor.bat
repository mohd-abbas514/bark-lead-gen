@echo off
title Stop Bark Monitor
cd /d "%~dp0"
echo ===================================================================
echo               STOPPING BARK LEADS MONITOR
echo ===================================================================
if exist data\monitor.pid (
    for /f "tokens=*" %%a in (data\monitor.pid) do (
        echo Stopping monitor process (PID %%a)...
        taskkill /F /PID %%a >nul 2>&1
    )
    del data\monitor.pid >nul 2>&1
)
taskkill /F /FI "WINDOWTITLE eq Bark Lead Monitor*" >nul 2>&1
echo.
echo [OK] Bark Lead Monitor has been stopped.
echo ===================================================================
timeout /t 3 >nul
