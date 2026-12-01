@echo off
chcp 65001 >nul
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo Python not found. Install Python 3.11+ and try again.
    pause
    exit /b 1
)

where pythonw >nul 2>nul
if errorlevel 1 (
    start "" python "%~dp0launcher.pyw"
) else (
    start "" pythonw "%~dp0launcher.pyw"
)
exit /b 0
