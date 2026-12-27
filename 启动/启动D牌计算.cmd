@echo off
setlocal
chcp 65001 >nul
call "%~dp0_python.cmd" -m stronghold.ui.planner_ui --shop
if errorlevel 1 goto failed
exit /b 0
:failed
pause
exit /b 1
