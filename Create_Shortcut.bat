@echo off
setlocal
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"

if not exist "%PY%" (
    echo The environment is missing. Run Setup.bat once first.
    pause
    exit /b 1
)

pushd ..
"%PY%" -c "from Article2VR.core.paths import create_shortcuts; create_shortcuts(); print('Shortcuts created on Desktop and Start Menu!')"
popd
pause
