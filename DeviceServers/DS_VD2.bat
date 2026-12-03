@echo off
setlocal EnableExtensions
if /I not "%~1"=="standalone" (
    echo DS_VD2 requires the standalone Tango instance.
    exit /b 2
)

set "VD2_RELEASE=D:\dev\pyconlyse-releases\vd2-paired-dcam-20261118"
if not exist "%VD2_RELEASE%\DeviceServers\experiments\DS_VD2.py" (
    echo The VD2 device-server release is missing.
    exit /b 2
)

call "%~dp0run_logged_server.cmd" "DS_VD2" "standalone" "%VD2_RELEASE%" "-B -m DeviceServers.experiments.DS_VD2" "" ""
exit /b %ERRORLEVEL%
