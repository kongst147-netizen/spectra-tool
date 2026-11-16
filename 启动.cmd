@echo off
setlocal EnableExtensions
title SpectraTool
cd /d "%~dp0"

rem ------------------------------------------------------------------
rem Double-click launcher: equivalent to running  python -m spectra
rem   - Arguments are passed through: drag a txt/csv/xlsx onto this file
rem     and it will be opened automatically.
rem   - Set SPECTRA_PY to point at another interpreter, e.g. a venv.
rem NOTE: keep this file ASCII-only. Chinese text in a .cmd can break
rem       cmd.exe parsing: GBK trail bytes collide with | ^ and &.
rem ------------------------------------------------------------------

if not exist "spectra\app.py" (
    echo [ERROR] Put this script in the repository root, next to "spectra".
    echo Current dir: %CD%
    echo.
    pause
    exit /b 1
)

rem 1) Locate Python: SPECTRA_PY > repository .venv > PATH
set "PYEXE="
if defined SPECTRA_PY set "PYEXE=%SPECTRA_PY%"
if not defined PYEXE if exist ".venv\Scripts\python.exe" set "PYEXE=%CD%\.venv\Scripts\python.exe"
if not defined PYEXE for /f "delims=" %%P in ('where python.exe 2^>nul') do if not defined PYEXE set "PYEXE=%%P"

if not defined PYEXE (
    echo [ERROR] Python not found. Follow README.md or set SPECTRA_PY to python.exe.
    echo.
    pause
    exit /b 1
)
if not exist "%PYEXE%" (
    echo [ERROR] Python executable not found. Check SPECTRA_PY.
    pause
    exit /b 1
)

rem 2) Prefer pythonw.exe so no console window is left open after launch.
for %%I in ("%PYEXE%") do set "PYW=%%~dpIpythonw.exe"
if not exist "%PYW%" set "PYW=%PYEXE%"

rem 3) Import self-check: show the real error instead of "nothing happens".
"%PYEXE%" -c "import spectra.app; import tkinter, numpy, matplotlib, PIL, docx" >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Cannot load SpectraTool. Install dependencies as shown in README.md.
    echo.
    "%PYEXE%" -c "import spectra.app; import tkinter, numpy, matplotlib, PIL, docx"
    echo.
    pause
    exit /b 1
)

rem 4) Launch; runtime crashes are logged to %APPDATA%\SpectraTool\crash.log
start "" "%PYW%" -m spectra %*
exit /b 0
