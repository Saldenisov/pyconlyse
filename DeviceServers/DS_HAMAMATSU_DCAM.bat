@echo off
setlocal EnableExtensions
if /I not "%~1"=="standalone" (
    echo DS_HAMAMATSU_DCAM requires the standalone Tango instance.
    exit /b 2
)

set "VD2_RELEASE=D:\dev\pyconlyse-releases\vd2-paired-dcam-20261118"
if not exist "%VD2_RELEASE%\DeviceServers\cameras\hamamatsu_streak\DS_HAMAMATSU_DCAM.py" (
    echo The VD2 device-server release is missing.
    exit /b 2
)

call "%~dp0run_logged_server.cmd" "DS_HAMAMATSU_DCAM" "standalone" "%VD2_RELEASE%" "-B -m DeviceServers.cameras.hamamatsu_streak.DS_HAMAMATSU_DCAM" "" ""
exit /b %ERRORLEVEL%
