@echo off
setlocal EnableExtensions DisableDelayedExpansion
title Igor Z-scan
cd /d "%~dp0"
set "SELECTED_PYTHON="
rem An explicit override is tried first, then standalone 3.10 and Anaconda.
if defined ZSCAN_PYTHON call :try_python "%ZSCAN_PYTHON%"
if defined SELECTED_PYTHON goto selected
call :try_python "C:\Python 3.10\python.exe"
if defined SELECTED_PYTHON goto selected
call :try_python "%USERPROFILE%\anaconda3\python.exe"
if defined SELECTED_PYTHON goto selected
call :try_python "%ProgramData%\anaconda3\python.exe"
if defined SELECTED_PYTHON goto selected
call :try_python "C:\Anaconda3\python.exe"
if defined SELECTED_PYTHON goto selected
echo No compatible Python with required packages was found.
echo Install the required packages in Python 3.10 or Anaconda, then try again.
if not "%~1"=="--check" pause
exit /b 1

:selected
echo Starting with "%SELECTED_PYTHON%"
if "%~1"=="--check" goto check_only
"%SELECTED_PYTHON%" -E -s run_gui.py %*
if errorlevel 1 (
    echo The interface exited with an error. See the message above.
    pause
    exit /b 1
)
exit /b 0

:check_only
"%SELECTED_PYTHON%" -E -s run_gui.py --version
exit /b %errorlevel%

:try_python
if not exist "%~1" exit /b 0
echo Checking "%~1" ...
"%~1" -E -s tools\check_runtime.py
if errorlevel 1 (
    echo This Python is not ready; trying the next option.
    exit /b 0
)
set "SELECTED_PYTHON=%~1"
exit /b 0
