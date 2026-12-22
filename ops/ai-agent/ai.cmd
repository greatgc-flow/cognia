@echo off
rem ai.cmd COMMAND [ARGS]: manage the test bed (ai.cmd help). Runs ai.py through `engram open`.
setlocal
if not defined ENGRAM_ROOT for %%I in ("%~dp0..\..") do set "ENGRAM_ROOT=%%~fI"
set "ENGRAM_HIDDEN_LAUNCH=1"
rem Arguments travel in a variable: engram open would take a --help meant for the agent as its own.
set AI_ARGS=%*
call "%ENGRAM_ROOT%\_sys\cli\engram.cmd" open "%~dp0ai.py"
