"""Writer of the link export (hermes-export HE1), invented text only.

The new module is imported inside test bodies, so each test reports its own cause.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from cognia.application import hermes_link
from cognia.retrieval.canon_snapshot import (
    Snapshot,
    SnapshotRefused,
    load_allowlist,
    load_snapshot,
    parse_allowlist,
    parse_snapshot,
)
from tests.fixtures.hermes_link.contract import LIMITS, build_export
from tests.retrieval.canon_fixtures import COMMIT1, sha

_FILES = ("export.jsonl", "allowlist.json")


def _item(label: str = "demo-note", text: str = "invented note\n", **changes: str):
    from cognia.application.hermes_link_export import Item

    fields = {"id": label, "path": "notes/note.md", "role": "content", "text": text}
    return Item(**{**fields, **changes})


def _render(items=None, **changes):
    from cognia.application.hermes_link_export import render

    arguments = {"commit": COMMIT1, "withheld": (), "withheld_documents": 0, "synthetic": True}
    arguments.update(changes)
    return render(arguments.pop("commit"), [_item()] if items is None else items, **arguments)


def _parsed(export, commit: str = COMMIT1) -> Snapshot:
    allowlist = parse_allowlist(export.allowlist, recipient="local")
    assert allowlist.commit == commit
    return parse_snapshot(export.snapshot, allowlist)


def _tree(root: Path) -> dict[str, bytes | None]:
    return {
        path.relative_to(root).as_posix(): None if path.is_dir() else path.read_bytes()
        for path in sorted(root.rglob("*"))
    }


def _refusal(call: Callable[[], object]) -> tuple[str, str]:
    with pytest.raises(SnapshotRefused) as caught:
        call()
    return caught.value.code, caught.value.detail


# ---- HE1-1 ----------------------------------------------------------------


def test_invented_sources_give_the_pinned_exports(tmp_path: Path) -> None:
    from cognia.application.hermes_link_export import Item, render, write

    for name in ("A", "B"):
        source = build_export(tmp_path / f"source-{name}", name, synthetic=True)
        lines = (source / "export.jsonl").read_bytes().split(b"\n")[:-1]
        header, *records = [json.loads(line) for line in lines]
        items = [
            Item(r["id"], r["path"], r["role"], r["text"]) for r in records if r["record"] == "entry"
        ]
        export = render(
            header["snapshot"],
            items,
            withheld=[r["id"] for r in records if r["record"] == "withheld"],
            withheld_documents=header["withheld_documents"],
            synthetic=header["synthetic"],
        )
        folder = tmp_path / f"written-{name}"
        write(folder, export)

        for file in _FILES:
            assert (folder / file).read_bytes() == (source / file).read_bytes(), (name, file)
        admitted = hermes_link.admit(folder)
        assert admitted == hermes_link.admit(source)
        if name == "A":
            session = hermes_link.Session(admitted)
            try:
                hit = session.search("spare key")["hits"][0]
            finally:
                session.close()
            assert (hit["label"], hit["line"]) == ("demo-alpha", 2)


# ---- HE1-2 ----------------------------------------------------------------


def test_export_has_the_exact_bytes() -> None:
    commit = "0123456789abcdef" * 4
    text = "보일러 점검 메모\n"
    body = (
        '{"record":"entry","id":"demo-note","path":"notes/note.md","role":"content","sha256":"'
        + sha(text.encode("utf-8"))
        + '","text":"보일러 점검 메모\\n"}\n'
        + '{"record":"withheld","id":"demo-sealed"}\n'
    ).encode("utf-8")
    header = (
        '{"record":"header","schema":"1.0","snapshot":"'
        + commit
        + '","synthetic":true,"withheld_documents":3,"record_count":2,"body_sha256":"'
        + sha(body)
        + '"}\n'
    ).encode("utf-8")
    allowed = (
        '{"allowlist_version": "al-1", "commit": "'
        + commit
        + '", "recipient": "local", "ids": ["demo-note"]}'
    ).encode("utf-8")

    def call():
        return _render(
            [_item(text=text)],
            commit=commit,
            withheld=["demo-sealed"],
            withheld_documents=3,
        )

    first = call()
    assert first.snapshot == header + body
    assert first.allowlist == allowed
    assert call() == first


# ---- HE1-3 ----------------------------------------------------------------


def test_text_and_lines_survive() -> None:
    cases: dict[str, tuple[str, list[str]]] = {
        "bom": ("\ufefffirst\nsecond", ["\ufefffirst", "second"]),
        "crlf": ("one\r\ntwo\r\n", ["one", "two"]),
        "lone-cr": ("one\rtwo\n", ["one\rtwo"]),
        "nul-tab": ("a\x00b\tc", ["a\x00b\tc"]),
        "quote": ('say "x" \\ y', ['say "x" \\ y']),
        "separators": ("a\u2028b\u0085c", ["a\u2028b\u0085c"]),
        "blank": ("\n\n  padded  \n\n", ["", "", "  padded  ", ""]),
        "no-break": ("first\nlast", ["first", "last"]),
        "empty": ("", []),
    }
    export = _render([_item(label, text) for label, (text, _) in cases.items()])
    entries = _parsed(export).entries
    assert list(entries) == list(cases)
    for label, (text, lines) in cases.items():
        entry = entries[label]
        assert entry.raw == text.encode("utf-8"), label
        assert [entry.raw[a:b].decode("utf-8") for a, b in entry.spans] == lines, label


# ---- HE1-4 ----------------------------------------------------------------


def test_allowlist_names_exactly_the_entries() -> None:
    export = _render([_item("demo-two"), _item("demo-one")], withheld=["demo-sealed"])
    assert json.loads(export.allowlist)["ids"] == ["demo-two", "demo-one"]
    snapshot = _parsed(export)
    assert list(snapshot.entries) == ["demo-two", "demo-one"]
    assert dict(snapshot.hidden) == {"demo-sealed": "withheld"}
    code, _ = _refusal(lambda: parse_allowlist(export.allowlist, recipient="cloud"))
    assert code == "RECIPIENT_NOT_ALLOWED"

    for withheld in ([], ["demo-sealed"]):
        empty = _render([], withheld=withheld)
        assert json.loads(empty.allowlist)["ids"] == []
        snapshot = _parsed(empty)
        assert dict(snapshot.entries) == {}
        assert dict(snapshot.hidden) == dict.fromkeys(withheld, "withheld")


# ---- HE1-5 ----------------------------------------------------------------


def test_refuses_what_the_reader_refuses() -> None:
    assert _parsed(_render(withheld=["demo-sealed"])).entries

    def refused(code: str, detail: str, marked: str | None, items=(), **changes) -> None:
        with pytest.raises(SnapshotRefused) as caught:
            _render([_item("demo-good"), *items], **changes)
        assert (caught.value.code, caught.value.detail) == (code, detail), ascii(marked)
        if marked:
            assert marked not in str(caught.value)

    for commit in ("c" * 39, "C" * 40):
        refused("RECORD_INVALID", "line 1 field snapshot", commit, commit=commit)
    bad_ids = (
        "",
        "/MARK",
        "MARK\\x",
        "MARK:x",
        "MARK//x",
        "MARK/../x",
        "MARK\u0085",
        "M" * 256,
    )
    for bad in bad_ids:
        refused("RECORD_INVALID", "line 3 field id", bad, [_item(bad)])
    refused("RECORD_INVALID", "line 3 field path", "../b", [_item(path="../b")])
    refused("RECORD_INVALID", "line 3 field role", "MARK", [_item(role="MARK")])
    refused("RECORD_INVALID", "line 3 field text", None, [_item(text=5)])

    refused("DUPLICATE_ID", "line 3 field id", "demo-good", [_item("demo-good")])
    refused("DUPLICATE_ID", "line 3 field id", "demo-good", withheld=["demo-good"])
    refused("DUPLICATE_ID", "line 4 field id", "MARK", withheld=["MARK", "MARK"])

    for bad in ("-MARK", "M" * 65, "표시"):
        refused("RECORD_INVALID", "line 3 field id", bad, withheld=[bad])
    for count in (-1, True, 1.0):
        refused("RECORD_INVALID", "line 1 field withheld_documents", None, withheld_documents=count)

    refused("ENCODING_INVALID", "line 3", "MARK", [_item(text="MARK\ud800")])
    refused("ENCODING_INVALID", "line 3", "MARK", [_item("MARK\ud800")])


# ---- HE1-6 ----------------------------------------------------------------


def test_limits_are_those_of_the_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    import cognia.application.hermes_link_export as module

    for name in ("MAX_SNAPSHOT_BYTES", "MAX_READ_BYTES"):
        assert getattr(module, name) == LIMITS[name]
        assert getattr(module, name) is getattr(hermes_link, name)

    korean = "가" * 1365 + "a"  # 4,096 bytes in 1,366 characters
    for line in ("a" * 4096, korean):
        assert len(line.encode("utf-8")) == 4096
        for text in (f"ok\n{line}\n", f"ok\n{line}\r\n", f"ok\n{line}"):
            _render([_item(text=text)])
        for text in (f"ok\n{line}a\n", f"ok\n{line}a\r\n", f"ok\n{line}a"):
            assert _refusal(lambda: _render([_item("demo-first"), _item(text=text)])) == (
                "LINE_TOO_LONG",
                "line 3 field text line 2",
            )

    # The snapshot is the larger file for plain names; escaped names make the allowlist larger.
    for name, field, items in (
        ("export.jsonl", "snapshot", [_item()]),
        ("allowlist.json", "allowlist", [_item("\U0001f600" * 200)]),
    ):
        export = _render(items)
        size = len(getattr(export, field))
        assert size == max(len(export.snapshot), len(export.allowlist))
        with monkeypatch.context() as patch:
            patch.setattr(module, "MAX_SNAPSHOT_BYTES", size)
            assert _render(items) == export
            patch.setattr(module, "MAX_SNAPSHOT_BYTES", size - 1)
            assert _refusal(lambda: _render(items)) == ("TOO_LARGE", name)


# ---- HE1-7 ----------------------------------------------------------------


def test_render_requires_synthetic_true() -> None:
    from cognia.application.hermes_link_export import render

    refusal = ("NOT_SYNTHETIC", "line 1 field synthetic")
    for value in (False, None, 1, "true"):
        assert _refusal(lambda: _render(synthetic=value)) == refusal
        assert _refusal(lambda: _render([_item(role="other")], synthetic=value)) == refusal
    arguments = {"withheld": (), "withheld_documents": 0, "synthetic": True}
    for name in arguments:
        rest = {key: value for key, value in arguments.items() if key != name}
        with pytest.raises(TypeError, match=name):
            render(COMMIT1, [_item()], **rest)


# ---- HE1-8 ----------------------------------------------------------------


def test_write_leaves_an_existing_target_alone(tmp_path: Path) -> None:
    from cognia.application.hermes_link_export import Export, write

    export = Export(b"new snapshot\n", b"new allowlist")
    build_export(tmp_path / "export", "A", synthetic=True)
    (tmp_path / "empty").mkdir()
    (tmp_path / "file").write_bytes(b"invented file")
    before = _tree(tmp_path)

    for name in ("export", "empty", "file"):
        with pytest.raises(FileExistsError):
            write(tmp_path / name, export)
        assert _tree(tmp_path) == before, name
    with pytest.raises(FileNotFoundError):
        write(tmp_path / "missing" / "target", export)
    assert _tree(tmp_path) == before

    write(tmp_path / "free", export)
    assert _tree(tmp_path) == {
        **before,
        "free": None,
        "free/export.jsonl": export.snapshot,
        "free/allowlist.json": export.allowlist,
    }


# ---- HE1-9 ----------------------------------------------------------------


class _BreakingHandle:
    """Writes half of the data, lets `before` act, then raises `error`."""

    def __init__(self, handle, error: BaseException, before: Callable[[], object]) -> None:
        self._handle, self._error, self._before = handle, error, before

    def __enter__(self):
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._handle.close()

    def write(self, data: bytes) -> None:
        self._handle.write(data[: len(data) // 2])
        self._handle.flush()
        self._before()
        raise self._error


def _break_second_write(
    patch: pytest.MonkeyPatch, error: BaseException, before: Callable[[], object] = lambda: None
) -> None:
    real = Path.open

    def opening(self: Path, mode: str = "r", *args, **kwargs):
        handle = real(self, mode, *args, **kwargs)
        if self.name == "allowlist.json" and mode == "xb":
            return _BreakingHandle(handle, error, before)
        return handle

    patch.setattr(Path, "open", opening)


def _assert_loaders_refuse(folder: Path) -> None:
    with pytest.raises(SnapshotRefused):
        allowlist = load_allowlist(folder / "allowlist.json", recipient="local")
        load_snapshot(folder / "export.jsonl", allowlist)


def test_failed_write_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from cognia.application.hermes_link_export import write

    export = _render()
    build_export(tmp_path / "neighbour", "A", synthetic=True)
    before = _tree(tmp_path)
    target = tmp_path / "target"

    for error in (OSError("first-mark"), KeyboardInterrupt("first-mark")):
        with monkeypatch.context() as patch:
            _break_second_write(patch, error)
            with pytest.raises(type(error)) as caught:
                write(target, export)
        assert caught.value is error
        assert _tree(tmp_path) == before

    real_unlink = Path.unlink
    for stuck in _FILES:

        def unlink(self: Path, missing_ok: bool = False, stuck: str = stuck) -> None:
            if self.name == stuck:
                raise OSError("second-mark")
            real_unlink(self, missing_ok)

        error = OSError("first-mark")
        with monkeypatch.context() as patch:
            _break_second_write(patch, error)
            patch.setattr(Path, "unlink", unlink)
            with pytest.raises(OSError) as caught:
                write(target, export)
        assert caught.value is error
        assert any("second-mark" in note for note in error.__notes__)
        assert [path.name for path in target.iterdir()] == [stuck]
        _assert_loaders_refuse(target)
        real_unlink(target / stuck)
        target.rmdir()

    # Another writer's file, first beside ours, then under the name we have not yet created.
    error = OSError("first-mark")
    with monkeypatch.context() as patch:
        _break_second_write(patch, error, lambda: (target / "other").write_bytes(b"theirs"))
        with pytest.raises(OSError) as caught:
            write(target, export)
    assert caught.value is error
    assert _tree(target) == {"other": b"theirs"}
    (target / "other").unlink()
    target.rmdir()

    real_open = Path.open

    def opening(self: Path, mode: str = "r", *args, **kwargs):
        if self.name == "allowlist.json" and mode == "xb":
            with real_open(self, "wb") as theirs:
                theirs.write(b"theirs")
        return real_open(self, mode, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", opening)
        with pytest.raises(FileExistsError):
            write(target, export)
    assert _tree(target) == {"allowlist.json": b"theirs"}


class _UnclosableHandle:
    """Closes the real file, then raises `error`; `broken`, if given, fails the write first."""

    def __init__(self, handle, error: BaseException, broken: BaseException | None) -> None:
        self._handle, self._error, self._broken = handle, error, broken

    def __enter__(self):
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def write(self, data: bytes) -> None:
        if self._broken is None:
            self._handle.write(data)
            return
        self._handle.write(data[: len(data) // 2])
        self._handle.flush()
        raise self._broken

    def close(self) -> None:
        if not self._handle.closed:
            self._handle.close()
            raise self._error


def _break_close(
    patch: pytest.MonkeyPatch,
    name: str,
    error: BaseException,
    broken: BaseException | None = None,
) -> None:
    real = Path.open

    def opening(self: Path, mode: str = "r", *args, **kwargs):
        handle = real(self, mode, *args, **kwargs)
        if self.name == name and mode == "xb":
            return _UnclosableHandle(handle, error, broken)
        return handle

    patch.setattr(Path, "open", opening)


@pytest.mark.parametrize("name", _FILES)
@pytest.mark.parametrize("kind", [OSError, KeyboardInterrupt])
def test_write_error_is_reported_when_close_fails_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, kind: type[BaseException]
) -> None:
    from cognia.application.hermes_link_export import write

    export = _render()
    build_export(tmp_path / "neighbour", "A", synthetic=True)
    before = _tree(tmp_path)
    first, second = kind("first-mark"), OSError("second-mark")

    with monkeypatch.context() as patch:
        _break_close(patch, name, second, first)
        with pytest.raises(BaseException) as caught:
            write(tmp_path / "target", export)
    assert caught.value is first
    assert any("second-mark" in note for note in getattr(first, "__notes__", ()))
    assert _tree(tmp_path) == before


@pytest.mark.parametrize("name", _FILES)
def test_close_error_alone_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    from cognia.application.hermes_link_export import write

    export = _render()
    build_export(tmp_path / "neighbour", "A", synthetic=True)
    before = _tree(tmp_path)
    error = OSError("close-mark")

    with monkeypatch.context() as patch:
        _break_close(patch, name, error)
        with pytest.raises(OSError) as caught:
            write(tmp_path / "target", export)
    assert caught.value is error
    assert _tree(tmp_path) == before
