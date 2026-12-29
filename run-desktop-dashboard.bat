@echo off
setlocal
set "PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo Desktop environment not found. See the Windows setup instructions in README.md.
    pause
    exit /b 1
)
"%PYTHON%" "%~dp0wind_desktop.py" %*
if errorlevel 1 (
    echo Dashboard exited with an error.
    pause
    exit /b 1
)
