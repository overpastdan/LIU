@echo off
setlocal enabledelayedexpansion
set "PYEXE="

if defined SMOOTH_PYTHON if exist "!SMOOTH_PYTHON!" (
  set "PYEXE=!SMOOTH_PYTHON!"
  goto :launch
)

set "VENV_PY=%~dp0.venv\Scripts\python.exe"
if exist "!VENV_PY!" (
  "!VENV_PY!" -E -P -c "import importlib.util as u; m=['torch','numpy','cv2','spandrel','spandrel_extra_arches','safetensors','scipy']; raise SystemExit(0 if all(u.find_spec(x) is not None for x in m) else 1)" >nul 2>&1
  if not errorlevel 1 (
    set "PYEXE=!VENV_PY!"
    goto :launch
  )
)

call "%~dp0tools\advanced\setup.bat" --no-pause
if errorlevel 1 exit /b 1

if exist "!VENV_PY!" set "PYEXE=!VENV_PY!"
if not defined PYEXE (
  echo Could not find the local virtual environment ^(.venv^). Run tools\advanced\setup.bat or set SMOOTH_PYTHON.
  pause
  exit /b 1
)

:launch
for %%d in ("!PYEXE!") do set "PYDIR=%%~dpd"
set "PYW=!PYDIR!pythonw.exe"
if not exist "!PYW!" set "PYW=!PYEXE!"
set "SMOOTH_PYTHON=!PYEXE!"
start "" "!PYW!" -E -P "%~dp0tools\scripts\gui.py"
exit /b 0
