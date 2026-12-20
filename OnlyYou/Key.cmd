@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "_python="
set "_entry=%~dp0studio\runtime.py"
if defined ONLYYOU_PYTHON call :check "%ONLYYOU_PYTHON%"
for %%P in (python.exe python3.exe) do if not "%%~$PATH:P"=="" call :check "%%~$PATH:P"
for /d %%P in ("%LOCALAPPDATA%\Programs\Python\Python3*" "%ProgramFiles%\Python3*") do call :check "%%~fP\python.exe"
call :check "%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if defined _python goto found
if exist "%SystemRoot%\py.exe" (
  "%SystemRoot%\py.exe" -3 -I -B -c "import sys; sys.exit(sys.version_info[:2] < (3,10))" >nul 2>nul
  if not errorlevel 1 goto legacy
)
for /f "tokens=2 delims=:" %%P in ('chcp') do set "_codepage=%%P"
chcp 65001 >nul
echo OnlyYou
echo Нужен Python 3.10 или новее. Попросите агента настроить Python по modules/SETUP.md.
echo Ключ сюда вводить не нужно. Нажмите любую клавишу, чтобы закрыть окно.
pause >nul
if defined _codepage chcp %_codepage% >nul
exit /b 2

:check
if defined _python exit /b 0
if not exist "%~1" exit /b 0
if /i "%~dp1"=="%LOCALAPPDATA%\Microsoft\WindowsApps\" exit /b 0
"%~1" -I -B -c "import sys; sys.exit(sys.version_info[:2] < (3,10))" >nul 2>nul
if not errorlevel 1 set "_python=%~1"
exit /b 0

:found
"%_python%" -I -B "%_entry%" key
exit /b %errorlevel%

:legacy
"%SystemRoot%\py.exe" -3 -I -B "%_entry%" key
exit /b %errorlevel%
