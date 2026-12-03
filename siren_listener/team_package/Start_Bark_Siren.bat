@echo off
wscript.exe "%~dp0Start_Bark_Siren.vbs"
echo.
echo Bark Lead Siren is now running in the background!
echo Look for the red siren icon in your Windows system tray (near the clock).
echo It will also start automatically every time Windows boots.
echo.
timeout /t 4 >nul
