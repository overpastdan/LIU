@echo off
setlocal
for %%I in ("%~dp0..\..") do set "ROOT=%%~fI"
if not defined SMOOTH_PYTHON set "SMOOTH_PYTHON=python"
echo LIU setup check
echo.
"%SMOOTH_PYTHON%" -V
if errorlevel 1 (
  echo Python was not found. Install Python 3.13 from python.org, then run this again.
  pause
  exit /b 1
)
"%SMOOTH_PYTHON%" -c "import importlib.util as u; m=['torch','numpy','cv2','spandrel','spandrel_extra_arches','safetensors','scipy']; miss=[x for x in m if u.find_spec(x) is None]; print('Missing Python packages: ' + (', '.join(miss) if miss else 'none')); raise SystemExit(1 if miss else 0)"
set "MISSING=%ERRORLEVEL%"
where ffmpeg >nul 2>&1 || echo ffmpeg was not found on PATH. Install it and add it to PATH.
where ffprobe >nul 2>&1 || echo ffprobe was not found on PATH.
if "%MISSING%"=="0" (
  echo All Python packages are present.
  pause
  exit /b 0
)
set /p "ANS=Install the missing packages now? (y/N): "
if /i not "%ANS%"=="y" (
  echo Nothing was installed.
  pause
  exit /b 0
)
"%SMOOTH_PYTHON%" -m pip install -r "%ROOT%\requirements.txt"
pause
