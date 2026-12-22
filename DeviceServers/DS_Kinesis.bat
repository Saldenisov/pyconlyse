@echo off
setlocal
set "INSTANCE_NAME=%~1"
if not defined INSTANCE_NAME set "INSTANCE_NAME=ND"
if not defined PYCONLYSE set "PYCONLYSE=C:\dev\pyconlyse"
if not defined PYCONLYSE_ENV set "PYCONLYSE_ENV=pyconlyse312"
call "%PYCONLYSE%\DeviceServers\launch_device_server.cmd" "DS_Kinesis [%INSTANCE_NAME%]" "DS_Kinesis" "%INSTANCE_NAME%" "%PYCONLYSE%\DeviceServers\motion\kinesis" "DS_Kinesis.py" ""
exit /b %ERRORLEVEL%
