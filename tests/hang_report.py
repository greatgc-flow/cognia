"""What a wait that timed out was waiting for: every thread's stack and the job's row and events."""
import functools
import sys
import threading
import traceback

_LIMIT = 20000


def _job_state(tb):
    """Read the job from the innermost frame that waits on one (locals ``self.store`` and ``job_id``)."""
    found = None
    while tb is not None:
        values = tb.tb_frame.f_locals
        store = getattr(values.get("self"), "store", None)
        if store is not None and isinstance(values.get("job_id"), str):
            found = (values["self"], store, values["job_id"])
        tb = tb.tb_next
    if found is None:
        return []
    service, store, job_id = found
    lines = []
    for name, read in (("row", lambda: store.get(job_id)), ("events", lambda: store.events(job_id)),
                       ("service lock", lambda: service._lock), ("jobs gate", lambda: getattr(store, "_gate", None))):
        try:
            lines.append(f"job {name}: {read()!r}")
        except Exception as exc:  # the report must never replace the failure it describes
            lines.append(f"job {name}: unreadable ({type(exc).__name__}: {exc})")
    return lines


def hang_report(tb) -> str:
    # Stacks first: reading the job can itself wait on a locked database.
    frames = sys._current_frames()
    lines = []
    for thread in threading.enumerate():
        frame = frames.get(thread.ident)
        lines.append(f"thread {thread.name} (daemon={thread.daemon}, id={thread.ident})")
        if frame is not None:
            lines.extend(line.rstrip() for line in traceback.format_stack(frame, limit=15))
    return "\n".join(_job_state(tb) + lines)[:_LIMIT]


def reporting(wait):
    """Add the report as a note when ``wait`` times out, before any caller's cleanup changes the state."""
    if getattr(wait, "_reports", False):
        return wait

    @functools.wraps(wait)
    def reported(*args, **kwargs):
        try:
            return wait(*args, **kwargs)
        except TimeoutError as exc:
            exc.add_note(hang_report(exc.__traceback__))
            raise

    reported._reports = True
    return reported
