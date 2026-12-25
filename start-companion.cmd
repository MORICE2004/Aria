@echo off
rem ARIA's desktop companion. Off until you switch it on in its panel.
cd /d "%~dp0apps\desktop"
if not exist ".venv\Scripts\pythonw.exe" python -m venv .venv || (pause & exit /b 1)
rem Only the companion's own needs are checked, so this costs nothing on a normal start.
".venv\Scripts\python.exe" -c "import httpx, win32api, comtypes, PIL, sherpa_onnx, sounddevice, numpy" 2>nul || ".venv\Scripts\python.exe" -m pip install -r requirements.txt || (pause & exit /b 1)
start "" ".venv\Scripts\pythonw.exe" -m aria_desktop
