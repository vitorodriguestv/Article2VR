@echo off
rem Article2VR with the old window.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" call Setup.bat
start "" ".venv\Scripts\pythonw.exe" app.py --classic
