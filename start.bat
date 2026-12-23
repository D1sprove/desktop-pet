@echo off
cd /d "%~dp0"
set "PY=C:\Users\weida\.workbuddy\binaries\python\envs\default\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" main.py
if errorlevel 1 pause
