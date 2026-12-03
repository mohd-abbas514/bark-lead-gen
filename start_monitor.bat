@echo off
title Bark Lead Monitor
cd /d "%~dp0"
cls
echo ===================================================================
echo               STARTING BARK LEADS BACKGROUND MONITOR
echo ===================================================================
echo Checking for new leads every 10 minutes...
echo (You can minimize this window. Double-click 'Stop Bark Monitor.bat' to stop).
echo ===================================================================
python monitor.py
pause
