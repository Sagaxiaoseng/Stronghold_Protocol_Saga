@echo off
setlocal
set "PYEXE=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%PYEXE%" (
    "%PYEXE%" -B -X utf8 "%~dp0MaaFramework\planner_ui.py" --shop
) else (
    py -3 -B -X utf8 "%~dp0MaaFramework\planner_ui.py" --shop
)
if errorlevel 1 pause
endlocal
