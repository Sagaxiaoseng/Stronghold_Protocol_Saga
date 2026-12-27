@echo off
setlocal
chcp 65001 >nul
call "%~dp0_python.cmd" -m stronghold.demo --example
if errorlevel 1 goto failed
call "%~dp0_python.cmd" -m stronghold.demo --round 4
if errorlevel 1 goto failed
call "%~dp0_python.cmd" -m stronghold.demo --round 6 --budget-ms 1500
if errorlevel 1 goto failed
call "%~dp0_python.cmd" -m stronghold.demo
if errorlevel 1 goto failed
pause
exit /b 0
:failed
pause
exit /b 1
