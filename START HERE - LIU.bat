@echo off
setlocal
set "PYEXE="
if defined SMOOTH_PYTHON if exist "%SMOOTH_PYTHON%" set "PYEXE=%SMOOTH_PYTHON%"
if not defined PYEXE for /f "delims=" %%p in ('where python 2^>nul') do if not defined PYEXE set "PYEXE=%%p"
if not defined PYEXE (
  echo Python was not found. Install Python 3.13, then run tools\advanced\setup.bat, or set SMOOTH_PYTHON.
  pause
  exit /b 1
)
for %%d in ("%PYEXE%") do set "PYDIR=%%~dpd"
set "PYW=%PYDIR%pythonw.exe"
if not exist "%PYW%" set "PYW=%PYEXE%"
set "SMOOTH_PYTHON=%PYEXE%"
start "" "%PYW%" -I "%~dp0tools\scripts\gui.py"
exit /b 0
