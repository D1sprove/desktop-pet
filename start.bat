@echo off
cd /d "%~dp0"
setlocal enabledelayedexpansion
REM Pick an interpreter that really has deps (PySide6 / yaml); prefer project .venv
set "PYW="
if exist "%~dp0.venv\Scripts\pythonw.exe" (
  "%~dp0.venv\Scripts\pythonw.exe" -c "import PySide6, yaml" >nul 2>nul
  if not errorlevel 1 set "PYW=%~dp0.venv\Scripts\pythonw.exe"
)
if not defined PYW (
  for /f "delims=" %%i in ('where pythonw 2^>nul') do (
    if not defined PYW (
      "%%i" -c "import PySide6, yaml" >nul 2>nul
      if not errorlevel 1 set "PYW=%%i"
    )
  )
)
REM Start with pythonw: no console window; logs still go to data\app.log
if defined PYW (
  start "" "!PYW!" "%~dp0main.py"
  exit /b 0
)

REM Fallback: use python.exe; the app hides its own console window at startup
set "PY="
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if not defined PY (
  for /f "delims=" %%i in ('where python 2^>nul') do (
    if not defined PY (
      "%%i" -c "import PySide6, yaml" >nul 2>nul
      if not errorlevel 1 set "PY=%%i"
    )
  )
)
if not defined PY set "PY=python"
set "PET_HIDE_CONSOLE=1"
"%PY%" "%~dp0main.py"
if errorlevel 1 pause
