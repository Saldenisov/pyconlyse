@echo off
REM DS_iTest_PSU Wrapper for Astor
setlocal
set "INSTANCE_NAME=%~1"
if not defined INSTANCE_NAME (
    echo ERROR: No instance name provided.
    exit /b 1
)
if not defined PYCONLYSE set "PYCONLYSE=C:\dev\pyconlyse"
if not defined PYCONLYSE_ENV set "PYCONLYSE_ENV=pyconlyse312"
set "PYCONLYSE_DS_LOG_MAX_BYTES=5242880"
call "%PYCONLYSE%\DeviceServers\launch_device_server.cmd" "DS_iTest_PSU [%INSTANCE_NAME%]" "DS_iTest_PSU" "%INSTANCE_NAME%" "%PYCONLYSE%\DeviceServers\power\iTest" "DS_itest_psu.py" "DISABLE_ARCHIVE=1"
set "EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %EXIT_CODE%
