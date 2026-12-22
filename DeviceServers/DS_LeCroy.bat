@echo off
setlocal
if /I not "%~1"=="WS10" exit /b 1
if not defined PYCONLYSE set "PYCONLYSE=C:\dev\pyconlyse"
if not defined PYCONLYSE_ENV set "PYCONLYSE_ENV=pyconlyse312"
call "%PYCONLYSE%\DeviceServers\launch_device_server.cmd" "DS_LeCroy [WS10]" "DS_LeCroy" "WS10" "%PYCONLYSE%\DeviceServers\instruments\lecroy" "DS_LeCroy.py" "DISABLE_ARCHIVE=1"
endlocal & exit /b %ERRORLEVEL%
