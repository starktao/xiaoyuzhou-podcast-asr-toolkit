@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul

cd /d "%~dp0"

echo [1/7] Checking prerequisites...
call :check_command node "Node.js"
if errorlevel 1 goto :fail
call :check_command npm "npm"
if errorlevel 1 goto :fail

set "PYTHON_CMD="
where py >nul 2>nul
if not errorlevel 1 set "PYTHON_CMD=py -3"
if not defined PYTHON_CMD (
  where python >nul 2>nul
  if not errorlevel 1 set "PYTHON_CMD=python"
)
if not defined PYTHON_CMD (
  echo [ERROR] Python 3 not found in PATH. Install Python 3.10+ first.
  goto :fail
)

echo [2/7] Preparing Python virtual environment...
if not exist ".venv\Scripts\python.exe" (
  %PYTHON_CMD% -m venv .venv
  if errorlevel 1 (
    echo [ERROR] Failed to create virtual environment .venv.
    goto :fail
  )
)

set "VENV_PY=%CD%\.venv\Scripts\python.exe"
set "VENV_PIP=%CD%\.venv\Scripts\pip.exe"

echo [3/7] Installing backend dependencies...
"%VENV_PIP%" install --upgrade pip
if errorlevel 1 goto :fail
"%VENV_PIP%" install -r backend\requirements.txt
if errorlevel 1 goto :fail

echo [4/7] Installing frontend dependencies...
pushd frontend-vue
call npm install
if errorlevel 1 (
  popd
  goto :fail
)
popd

echo [5/7] Starting backend service at http://127.0.0.1:8000 ...
start "Xiaoyuzhou Backend" cmd /k "cd /d \"%~dp0\" && \"%VENV_PY%\" -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload"

echo [6/7] Starting frontend service at http://127.0.0.1:5173 ...
start "Xiaoyuzhou Frontend" cmd /k "cd /d \"%~dp0frontend-vue\" && npm run dev"

echo [7/7] Opening browser...
timeout /t 3 /nobreak >nul
start "" "http://127.0.0.1:5173"

echo.
echo Done. Keep both service windows open while using the app.
echo To stop services, close "Xiaoyuzhou Backend" and "Xiaoyuzhou Frontend" windows.
goto :eof

:check_command
where %~1 >nul 2>nul
if errorlevel 1 (
  echo [ERROR] %~2 not found in PATH.
  exit /b 1
)
exit /b 0

:fail
echo.
echo Startup failed. Fix the error above and run this script again.
pause
exit /b 1
