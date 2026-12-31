"""What a wait that timed out was waiting for: every thread's stack and the job's row and events."""
import contextlib
import functools
import sys
import threading
import traceback

_EVENTS, _FIELD, _STACK = 30, 2000, 4000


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
    # Locks first: reading the database can itself wait, and they may have moved by then.
    for name, read in (("service lock", lambda: service._lock), ("jobs gate", lambda: getattr(store, "_gate", None)),
                       ("row", lambda: store.get(job_id)), ("events", lambda: store.events(job_id)[-_EVENTS:])):
        try:
            text = repr(read())
        except Exception as exc:  # one unreadable part must not hide the others
            text = f"unreadable ({type(exc).__name__}: {exc})"
        # The newest events are at the end, so an over-long field keeps its tail.
        lines.append(f"job {name}: {text[-_FIELD:] if name == 'events' else text[:_FIELD]}")
    return lines


def hang_report(tb) -> str:
    # The snapshot comes first and alone decides which threads are listed.
    frames = sys._current_frames()
    names = {thread.ident: f"{thread.name} (daemon={thread.daemon})" for thread in threading.enumerate()}
    stacks = []
    for ident, frame in frames.items():
        stacks.append(f"thread {names.get(ident, 'ended or foreign')} id={ident}")
        # Each thread has its own budget, so neither a long history nor another stack cuts it away.
        stacks.append("".join(traceback.format_stack(frame, limit=15))[-_STACK:].rstrip())
    return "\n".join(_job_state(tb) + stacks)


def reporting(wait):
    """Add the report as a note when ``wait`` times out, before any caller's cleanup changes the state."""

    @functools.wraps(wait)
    def reported(*args, **kwargs):
        try:
            return wait(*args, **kwargs)
        except TimeoutError as exc:
            with contextlib.suppress(Exception):  # the report must never replace the failure it describes
                try:
                    note = hang_report(exc.__traceback__)
                except Exception as failed:
                    note = f"no state report: {type(failed).__name__}"
                exc.add_note(note)
            raise

    return reported
