@echo off
rem agent.cmd [start|stop|restart|status]: Hermes gateway (Telegram) in the Engram env; HERMES_HOME=%~dp0hermes.
setlocal
if not defined ENGRAM_ROOT set "ENGRAM_ROOT=D:\Engram2"
set "ACT=%~1" & if "%~1"=="" set "ACT=start"
set "HX=%~dp0hermes\bin\hermes.exe"
if /i "%ACT%"=="start"   goto :start
if /i "%ACT%"=="stop"    ( call "%~dp0_env.cmd" -- "%HX%" gateway stop & exit /b )
if /i "%ACT%"=="restart" ( call "%~dp0_env.cmd" -- "%HX%" gateway stop & goto :start )
if /i "%ACT%"=="status"  ( call "%~dp0_env.cmd" -- "%HX%" gateway status & exit /b )
echo usage: agent.cmd [start^|stop^|restart^|status] & exit /b 2
:start
call "%~dp0_env.cmd" -- "%HX%" gateway status | findstr /c:"Gateway process running" >nul && ( echo ALREADY_RUNNING & exit /b 0 )
call "%~dp0_env.cmd" --detach "%~dp0hermes\logs\agent-gateway.out" "%HX%" gateway run
