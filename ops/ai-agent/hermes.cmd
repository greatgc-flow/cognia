@echo off
rem hermes.cmd [ARGS]: Hermes CLI (chat, config, ...) in the Engram env with HERMES_HOME=%~dp0hermes.
setlocal
if not defined ENGRAM_ROOT set "ENGRAM_ROOT=D:\Engram2"
call "%~dp0_env.cmd" -- "%~dp0hermes\bin\hermes.exe" %*
