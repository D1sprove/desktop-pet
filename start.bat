@echo off
cd /d "%~dp0"
REM 优先使用项目内的虚拟环境；没有则使用系统 PATH 里的 python
set "PY=python"
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
"%PY%" main.py
if errorlevel 1 pause
