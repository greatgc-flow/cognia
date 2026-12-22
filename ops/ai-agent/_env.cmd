@rem _env.cmd [--detach LOG] -- CMD [ARGS]: run inside the Engram env + AI_Agent layer (ai_agent.env.json).
@if not defined ENGRAM_ROOT set "ENGRAM_ROOT=D:\Engram2"
@"%ENGRAM_ROOT%\_sys\env\python\python.exe" -I -B "%~dp0engram_env.py" %*
