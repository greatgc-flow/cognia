# Run pytest and print every facade failure code with its cause to stderr: trace_failure.py PYTEST_ARGS
import sys, traceback, pytest
import cognia.application.facade as f
orig = f._failure
def wrapped(request, code, *a, **k):
    out = sys.stderr
    print(f"\n### _failure code={code}", file=out)
    e = sys.exc_info()[1]; print("ARGS", repr(getattr(e, "errors", None))[:1500], file=out)
    return orig(request, code, *a, **k)
f._failure = wrapped
sys.exit(pytest.main(sys.argv[1:]))
