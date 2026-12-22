@echo off
rem agent.cmd [start|stop|restart|status]: Hermes gateway (same as: ai.cmd gateway hermes ACTION).
setlocal
if not defined ENGRAM_ROOT for %%I in ("%~dp0..\..") do set "ENGRAM_ROOT=%%~fI"
set "ENGRAM_HIDDEN_LAUNCH=1"
set "ACT=%~1"
if "%~1"=="" set "ACT=start"
call "%ENGRAM_ROOT%\_sys\cli\engram.cmd" open "%~dp0ai.py" gateway hermes %ACT%
