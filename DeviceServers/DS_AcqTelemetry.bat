@echo off
REM Persistent receive-only Tango server for Starter/Astor. No timed soak runner.
setlocal EnableExtensions
set "INSTANCE_NAME=%~1"
if not defined INSTANCE_NAME set "INSTANCE_NAME=everest"
if not defined PYCONLYSE set "PYCONLYSE=C:\dev\pyconlyse"
REM Everest uses the deployed receiver with SuperVision camera ingress.
if /i "%INSTANCE_NAME%"=="everest" set "PYCONLYSE=F:\ELYSE_Telemetry_Server\postgres_v3"
if not exist "%PYCONLYSE%\DeviceServers\control\elyse_acq\DS_AcqTelemetry.py" (
    echo ERROR: Deployed DS_AcqTelemetry entrypoint missing under "%PYCONLYSE%".
    exit /b 2
)
:run
call "%~dp0run_logged_server.cmd" "DS_AcqTelemetry" "%INSTANCE_NAME%" "%PYCONLYSE%\DeviceServers\control\elyse_acq" "DS_AcqTelemetry.py" "" ""
set "EXIT_CODE=%ERRORLEVEL%"
REM A normal Tango/Astor shutdown exits zero and must stay stopped.
REM Retry only unexpected process failure; do not alter Starter-wide restart policy.
if "%EXIT_CODE%"=="0" goto done
timeout /t 5 /nobreak >nul
goto run
:done
endlocal & exit /b %EXIT_CODE%
