@echo off
rem localai.cmd [start|stop|restart|status] [profile]: local llama-server (localai\llm-profiles.json) in the Engram env.
setlocal
if not defined ENGRAM_ROOT set "ENGRAM_ROOT=D:\Engram2"
set "ACT=%~1" & if "%~1"=="" set "ACT=start"
set "PRO=%~2" & if "%~2"=="" set "PRO=qwen4"
set "SERVE=pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0localai\llm-serve.ps1" -Profile %PRO%"
if /i "%ACT%"=="start"   ( call "%~dp0_env.cmd" -- %SERVE% & exit /b )
if /i "%ACT%"=="stop"    ( call "%~dp0_env.cmd" -- %SERVE% -Stop & exit /b )
if /i "%ACT%"=="restart" ( call "%~dp0_env.cmd" -- %SERVE% -Stop & call "%~dp0_env.cmd" -- %SERVE% & exit /b )
if /i "%ACT%"=="status"  ( call "%~dp0_env.cmd" -- %SERVE% -Status & exit /b )
echo usage: localai.cmd [start^|stop^|restart^|status] [profile] & exit /b 2
