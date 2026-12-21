@echo off
setlocal DisableDelayedExpansion
title Trim MKV
echo Keep the start of an MKV recording
echo.
py -3 "%~dp0trim_mkv.py" %*
set "result=%errorlevel%"
if "%~2"=="" pause
exit /b %result%
