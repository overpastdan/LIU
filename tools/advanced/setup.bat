@echo off
setlocal enabledelayedexpansion
set "NO_PAUSE=0"
if /i "%~1"=="--no-pause" set "NO_PAUSE=1"

for %%I in ("%~dp0..\..") do set "ROOT=%%~fI"
set "VENV_DIR=!ROOT!\.venv"
set "VENV_PY=!VENV_DIR!\Scripts\python.exe"
set "TARGET_PY="
set "BASE_PY="
set "UV_EXE="
set "NEED_VENV=0"

for /f "delims=" %%u in ('where uv 2^>nul') do if not defined UV_EXE set "UV_EXE=%%u"

echo LIU setup check
echo.

if defined SMOOTH_PYTHON (
  if exist "!SMOOTH_PYTHON!" set "TARGET_PY=!SMOOTH_PYTHON!"
)
if not defined TARGET_PY if exist "!VENV_PY!" set "TARGET_PY=!VENV_PY!"
if not defined TARGET_PY (
  set "NEED_VENV=1"
  for /f "delims=" %%p in ('where python 2^>nul') do (
    if not defined BASE_PY echo %%p | findstr /i /c:"\WindowsApps\python.exe" >nul || set "BASE_PY=%%p"
  )
  if not defined BASE_PY if not defined UV_EXE (
    echo Python was not found. Install Python 3.13 from python.org, tick "Add python.exe to PATH", then run this again.
    pause
    exit /b 1
  )
)

where ffmpeg >nul 2>&1 || echo WARNING: ffmpeg was not found on PATH. Install it and add it to PATH.
where ffprobe >nul 2>&1 || echo WARNING: ffprobe was not found on PATH. Install it and add it to PATH.

if "!NEED_VENV!"=="1" (
  if defined UV_EXE (
    echo Found uv: !UV_EXE! ^(will use uv for faster setup and cached package hardlinks^)
  ) else (
    echo Found Python: !BASE_PY!
    "!BASE_PY!" -E -P -V
    if errorlevel 1 (
      echo Could not start Python. Install Python 3.13 from python.org, then run this again.
      pause
      exit /b 1
    )
  )
  echo.
  echo LIU will create a local virtual environment ^(.venv^) in this folder and install the required
  echo Python packages ^(several GB, including PyTorch with CUDA^). Your system Python will not be modified.
  echo.
  set "ANS="
  set /p "ANS=Create .venv and install packages now? (Y/n): "
  if defined ANS set "ANS=!ANS: =!"
  if defined ANS if /i not "!ANS:~0,1!"=="y" (
    echo Nothing was installed.
    if "!NO_PAUSE!"=="0" pause
    exit /b 1
  )
  echo.
  echo Creating .venv...
  if defined UV_EXE (
    "!UV_EXE!" venv --seed --python 3.13 "!VENV_DIR!"
  ) else (
    "!BASE_PY!" -E -P -m venv "!VENV_DIR!"
  )
  if errorlevel 1 (
    echo Failed to create .venv.
    pause
    exit /b 1
  )
  set "TARGET_PY=!VENV_PY!"
  echo Installing packages from requirements.txt...
  if defined UV_EXE (
    "!UV_EXE!" pip install --python "!TARGET_PY!" --index-strategy unsafe-best-match -r "!ROOT!\requirements.txt"
  ) else (
    "!TARGET_PY!" -E -P -m pip install -r "!ROOT!\requirements.txt"
  )
  if errorlevel 1 (
    echo Package installation failed. Review the errors above.
    pause
    exit /b 1
  )
  "!TARGET_PY!" -E -P -c "import torch, sys; sys.exit(0 if torch.cuda.is_available() else 2)" >nul 2>&1
  if "!ERRORLEVEL!"=="2" echo WARNING: PyTorch is installed without CUDA support ^(CPU-only or no NVIDIA GPU detected^).
  echo.
  echo Setup complete.
  if "!NO_PAUSE!"=="0" pause
  exit /b 0
)

echo Using Python: !TARGET_PY!
"!TARGET_PY!" -E -P -V
if errorlevel 1 (
  echo Could not start !TARGET_PY!.
  pause
  exit /b 1
)
"!TARGET_PY!" -E -P -c "import importlib.util as u; m=['torch','numpy','cv2','spandrel','spandrel_extra_arches','safetensors','scipy']; miss=[x for x in m if u.find_spec(x) is None]; print('Missing Python packages: ' + (', '.join(miss) if miss else 'none')); raise SystemExit(1 if miss else 0)"
set "MISSING=!ERRORLEVEL!"
"!TARGET_PY!" -E -P -c "import importlib.util as u, sys; sys.exit(0 if u.find_spec('torch') is None else (0 if __import__('torch').cuda.is_available() else 2))" >nul 2>&1
if "!ERRORLEVEL!"=="2" echo WARNING: PyTorch is installed without CUDA support ^(CPU-only or no NVIDIA GPU detected^).
if "!MISSING!"=="0" (
  echo All Python packages are present.
  if "!NO_PAUSE!"=="0" pause
  exit /b 0
)
echo.
set "ANS="
set /p "ANS=Install the missing packages now? (Y/n): "
if defined ANS set "ANS=!ANS: =!"
if defined ANS if /i not "!ANS:~0,1!"=="y" (
  echo Nothing was installed.
  if "!NO_PAUSE!"=="0" pause
  exit /b 1
)
if defined UV_EXE (
  "!UV_EXE!" pip install --python "!TARGET_PY!" --index-strategy unsafe-best-match -r "!ROOT!\requirements.txt"
) else (
  "!TARGET_PY!" -E -P -m pip install -r "!ROOT!\requirements.txt"
)
if errorlevel 1 (
  echo Package installation failed. Review the errors above.
  pause
  exit /b 1
)
echo Package installation finished.
if "!NO_PAUSE!"=="0" pause
exit /b 0
