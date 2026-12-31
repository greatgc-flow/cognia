"""Admission and session of the read-only link reader (hermes-reader HR1), invented text only.

Product names are imported inside test bodies, so a missing one fails its own test.
"""

from __future__ import annotations

import builtins
import copy
import io
import json
import os
import re
import sqlite3
import tomllib
from pathlib import Path

import pytest

from cognia.retrieval.lexical import LexicalIndex
from tests.fixtures.hermes_link.contract import LIMITS, QUERIES, build_export
from tests.integration.test_hermes_link_contract import _wheel_names
from tests.retrieval.canon_fixtures import COMMIT1, COMMIT2, entry, sha, write_allowlist, write_export

_ROOT = Path(__file__).resolve().parents[2]
_FILES = ("export.jsonl", "allowlist.json")
_LABELS = {"demo-alpha", "demo-beta", "demo-gamma", "demo-delta"}
_ALPHA_TEXT = (
    "Invented notes about a lake cabin.\n"
    "The spare key hangs in the boat shed.\n"
    "\n"
    "The canoe paddle rests under the north bench.\n"
    "The anchor rope is coiled beside the stove."
)


def _write(folder: Path, texts: dict[str, str]) -> Path:
    """An invented export of one's own, valid for recipient `local`."""
    write_export(folder, [entry(label, text) for label, text in texts.items()], ())
    write_allowlist(folder, texts, recipient="local")
    return folder


def _own(folder: Path, texts: dict[str, str]):
    from cognia.retrieval.canon_snapshot import load_allowlist, load_snapshot

    _write(folder, texts)
    allowlist = load_allowlist(folder / "allowlist.json", recipient="local")
    return load_snapshot(folder / "export.jsonl", allowlist)


def _pair(folder: Path) -> tuple[str, str]:
    return tuple(sha((folder / name).read_bytes()) for name in _FILES)


def _places(found: dict) -> list[tuple[str, int]]:
    return [(hit["label"], hit["line"]) for hit in found["hits"]]


def _tree(root: Path) -> dict[str, bytes | None]:
    return {
        path.relative_to(root).as_posix(): None if path.is_dir() else path.read_bytes()
        for path in sorted(root.rglob("*"))
    }


# ---- HR1-1 ----------------------------------------------------------------


def test_loaders_keep_their_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from cognia.retrieval.canon_snapshot import (
        SnapshotRefused,
        load_allowlist,
        load_snapshot,
        parse_allowlist,
        parse_snapshot,
    )

    missing = tmp_path / "missing"
    reads = []
    with monkeypatch.context() as spy:
        spy.setattr(Path, "read_bytes", lambda self: reads.append(self))
        spy.setattr(Path, "open", lambda self, *a, **k: reads.append(self))
        with pytest.raises(ValueError):
            load_allowlist(missing, recipient="remote")
    assert reads == []
    with pytest.raises(ValueError):
        parse_allowlist(b"not an allowlist", recipient="remote")

    with pytest.raises(SnapshotRefused) as caught:
        load_allowlist(missing)
    assert caught.value.code == "ALLOWLIST_INVALID"

    good = write_allowlist(tmp_path, ["demo-alpha"])
    allowlist = load_allowlist(good)
    assert parse_allowlist(good.read_bytes()) == allowlist
    with pytest.raises(SnapshotRefused) as caught:
        load_snapshot(missing, allowlist)
    assert caught.value.code == "SNAPSHOT_UNAVAILABLE"

    export = write_export(tmp_path, [entry("demo-alpha", "invented line\n")], ())
    export.write_bytes(export.read_bytes().replace(b"invented line", b"invented lime"))
    with pytest.raises(SnapshotRefused) as caught:
        load_snapshot(export, allowlist)
    assert caught.value.code == "DIGEST_MISMATCH"  # the body digest is bad
    for read in (
        lambda: load_snapshot(export, allowlist, echo=COMMIT2),
        lambda: parse_snapshot(export.read_bytes(), allowlist, echo=COMMIT2),
    ):
        with pytest.raises(SnapshotRefused) as caught:
            read()
        assert caught.value.code == "SNAPSHOT_STALE"


# ---- HR1-2 to HR1-4: admission --------------------------------------------


# The invented tile notes of the Windows trial: the first export, then the one after a withdrawal.
_TRIAL_PINS = {
    ("32db670029f618c302b9f880e37157d79a11aad9f72ab4057c5e34cea5f53b42",
     "29ccfd4062ee138b92be713665e44a46ab0121420040c12970b61e61971c4c1f"),
    ("4349e442174d6c72b79a326a06fcb31bd0412fd8cb20480d6b54722802df643a",
     "c78a4ceb63c208b5e6e322bb16312c6f9aeba4cdb4c1565015169a15dcaaa875"),
}


def test_pins_are_the_contract_and_trial_exports(tmp_path: Path) -> None:
    from cognia.application.hermes_link import EXPORTS, admit

    a = build_export(tmp_path / "a", "A", True)
    b = build_export(tmp_path / "b", "B", True)
    assert type(EXPORTS) is frozenset
    assert all(type(pair) is tuple for pair in EXPORTS)
    assert EXPORTS == {_pair(a), _pair(b)} | _TRIAL_PINS
    written = {a: _LABELS, b: {"demo-alpha", "demo-beta", "demo-gamma"}}
    for folder, labels in written.items():
        snapshot = admit(folder)
        assert snapshot.schema == "1.0"
        assert snapshot.allowlist.recipient == "local"
        assert set(snapshot.entries) == snapshot.allowlist.ids == labels


def test_only_a_pinned_export_is_admitted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from cognia.application import hermes_link
    from cognia.retrieval.canon_snapshot import SnapshotRefused, load_allowlist, load_snapshot

    def refused(folder: Path) -> None:
        with pytest.raises(hermes_link.Refused) as caught:
            hermes_link.admit(folder)
        assert caught.value.code == str(caught.value) == "EXPORT_MISMATCH"

    good = build_export(tmp_path / "good", "A", True)
    hermes_link.admit(good)  # control

    for name in _FILES:
        folder = build_export(tmp_path / f"missing-{name}", "A", True)
        (folder / name).unlink()
        refused(folder)

        folder = build_export(tmp_path / f"folder-{name}", "A", True)
        (folder / name).unlink()
        (folder / name).mkdir()
        refused(folder)

        folder = build_export(tmp_path / f"byte-{name}", "A", True)
        data = bytearray((folder / name).read_bytes())
        data[len(data) // 2] ^= 1
        (folder / name).write_bytes(bytes(data))
        refused(folder)

    crossed = build_export(tmp_path / "crossed", "A", True)
    other = build_export(tmp_path / "other", "B", True)
    (crossed / "allowlist.json").write_bytes((other / "allowlist.json").read_bytes())
    refused(crossed)

    refused(build_export(tmp_path / "not-synthetic", "A", False))

    for parser in ("parse_allowlist", "parse_snapshot"):
        def refuse(*args, **kwargs):
            raise SnapshotRefused("RECORD_INVALID", "line 1")

        with monkeypatch.context() as patch:
            patch.setattr(hermes_link, parser, refuse)
            refused(good)

    foreign = _write(tmp_path / "foreign", {"demo-alpha": "An invented sentence about a pier.\n"})
    allowlist = load_allowlist(foreign / "allowlist.json", recipient="local")
    assert set(load_snapshot(foreign / "export.jsonl", allowlist).entries) == {"demo-alpha"}
    refused(foreign)


def test_admitted_bytes_are_the_parsed_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from cognia.application import hermes_link

    folder = build_export(tmp_path / "a", "A", True)
    original = {name: (folder / name).read_bytes() for name in _FILES}
    opened, parsed = [], []
    recording = [True]
    real_open = Path.open

    def open_spy(self, *args, **kwargs):
        if recording[0]:
            opened.append(self)
        return real_open(self, *args, **kwargs)

    def swap() -> None:
        assert sorted(opened) == sorted(folder / name for name in _FILES)  # both reads are done
        recording[0] = False
        for name in _FILES:
            (folder / name).write_bytes(b"replaced after the read\n")
            assert (folder / name).read_bytes() == b"replaced after the read\n"
        recording[0] = True

    def spy(parser):
        real = getattr(hermes_link, parser)

        def record(data, *args, **kwargs):
            if not parsed:
                swap()
            parsed.append((parser, data))
            return real(data, *args, **kwargs)

        monkeypatch.setattr(hermes_link, parser, record)

    spy("parse_allowlist")
    spy("parse_snapshot")
    monkeypatch.setattr(Path, "open", open_spy)
    snapshot = hermes_link.admit(folder)

    assert sorted(opened) == sorted(folder / name for name in _FILES)
    assert sorted(parsed) == [
        ("parse_allowlist", original["allowlist.json"]),
        ("parse_snapshot", original["export.jsonl"]),
    ]
    assert (folder / "export.jsonl").read_bytes() == b"replaced after the read\n"
    session = hermes_link.Session(snapshot)
    try:
        assert _places(session.search("spare key")) == [("demo-alpha", 2)]
    finally:
        session.close()


# ---- HR1-5 to HR1-9: the session ------------------------------------------


def test_queries_find_their_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from cognia.application.hermes_link import Session, admit

    a = admit(build_export(tmp_path / "a", "A", True))
    b = admit(build_export(tmp_path / "b", "B", True))
    staged: list[str] = []
    real_stage = LexicalIndex.stage

    def stage(self, generation, batch, raw, unit_ids, **kwargs):
        staged.extend(unit_ids.values())
        return real_stage(self, generation, batch, raw, unit_ids, **kwargs)

    monkeypatch.setattr(LexicalIndex, "stage", stage)

    def search(snapshot, query: str) -> list[tuple[str, int]]:
        session = Session(snapshot)
        try:
            return _places(session.search(query))
        finally:
            session.close()

    assert len(QUERIES) == 7
    for snapshot in (a, b):
        for query, label, line in QUERIES:
            assert search(snapshot, query)[0] == (label, line), query
    assert search(a, "winter sail cover") == [("demo-delta", 1)]
    assert search(b, "winter sail cover") == []

    assert " demo-alpha:2" in staged
    assert search(a, " demo-alpha:2") == []
    assert search(a, "demo-alpha:2") == []


def test_target_scope(tmp_path: Path) -> None:
    from cognia.application.hermes_link import Refused, Session, admit

    a = admit(build_export(tmp_path / "a", "A", True))
    b = admit(build_export(tmp_path / "b", "B", True))
    one, two, on_b = Session(a), Session(a), Session(b)
    try:
        first = one.search("spare key")["hits"][0]["target"]
        second = one.search("spare key")["hits"][0]["target"]
        assert first != second
        for target in (first, second):
            assert re.fullmatch(r"[0-9a-f]{32}", target)
            assert one.read(target) == {
                "label": "demo-alpha", "first": 1, "last": 5, "text": _ALPHA_TEXT,
            }

        refusals = []
        for session, target in (
            (one, "0" * 32),
            (one, "demo-alpha:2"),
            (two, first),
            (on_b, first),
        ):
            with pytest.raises(Refused) as caught:
                session.read(target)
            refusals.append((caught.value.code, caught.value.args))
        assert refusals == [("UNKNOWN_TARGET", ("UNKNOWN_TARGET",))] * 4
    finally:
        for session in (one, two, on_b):
            session.close()


def test_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from cognia.application import hermes_link
    from cognia.application.hermes_link import Refused, Session

    names = [name for name in LIMITS if name.startswith("MAX_")]
    assert len(names) == 6
    assert {name: getattr(hermes_link, name) for name in names} == {name: LIMITS[name] for name in names}

    # -- the file cap, with a handle spy
    folder = build_export(tmp_path / "a", "A", True)
    export, allowed = ((folder / name).read_bytes() for name in _FILES)
    cap = len(export)
    assert len(allowed) < cap
    requests: list[tuple[str, str, tuple]] = []
    real_open = Path.open

    class Handle:
        def __init__(self, name, inner):
            self.name, self.inner = name, inner

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.inner.close()

        def __getattr__(self, attribute):
            value = getattr(self.inner, attribute)
            if not attribute.startswith("read"):
                return value

            def request(*args):
                requests.append((self.name, attribute, args))
                return value(*args)

            return request

    def admitted(limit: int, allowlist: bytes) -> bool:
        """Admit A with `allowlist` under a test-local pin and a cap of `limit`."""
        (folder / "allowlist.json").write_bytes(allowlist)
        requests.clear()
        with monkeypatch.context() as patch:
            patch.setattr(hermes_link, "MAX_SNAPSHOT_BYTES", limit)
            patch.setattr(hermes_link, "EXPORTS", hermes_link.EXPORTS | {(sha(export), sha(allowlist))})
            patch.setattr(Path, "open", lambda self, *a, **k: Handle(self.name, real_open(self, *a, **k)))
            try:
                hermes_link.admit(folder)
            except Refused as refusal:
                assert refusal.code == "EXPORT_MISMATCH"
                return False
            finally:
                assert requests
                assert all(kind == "read" and args == (limit + 1,) for _, kind, args in requests)
                assert len({name for name, _, _ in requests}) == len(requests)
        assert sorted(name for name, _, _ in requests) == ["allowlist.json", "export.jsonl"]
        return True

    pins = hermes_link.EXPORTS
    padded = allowed + b" " * (cap - len(allowed))
    assert admitted(cap, allowed)
    assert admitted(cap, padded)
    assert not admitted(cap - 1, allowed)  # the export alone is one byte over
    assert not admitted(cap, padded + b" ")  # the allowlist alone is one byte over
    assert hermes_link.EXPORTS == pins

    # -- five of six hits, in the order of the index
    six = _own(tmp_path / "six", {
        "demo-one": "".join(f"kettle note {n}\n" for n in (1, 2, 3)),
        "demo-two": "".join(f"kettle note {n}\n" for n in (4, 5, 6)),
    })
    order = [" demo-two:1", " demo-one:1", " demo-two:3", " demo-one:2", " demo-two:2", " demo-one:3"]
    real_lookup = LexicalIndex.lookup

    def lookup(self, generation, query):
        hits = real_lookup(self, generation, query)
        assert len(hits) == 6
        return sorted(hits, key=lambda hit: order.index(hit.unit_id))

    session = Session(six)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(LexicalIndex, "lookup", lookup)
            assert _places(session.search("kettle")) == [
                ("demo-two", 1), ("demo-one", 1), ("demo-two", 3), ("demo-one", 2), ("demo-two", 2),
            ]
    finally:
        session.close()

    # -- query and excerpt sizes, in UTF-8 bytes
    long_line = "lamp " + "가" * 100
    session = Session(_own(tmp_path / "sizes", {"demo-beta": f"겨울 담요\n{long_line}\n"}))
    try:
        query = "겨울 담요" + " " * (512 - len("겨울 담요".encode()))
        assert len(query.encode()) == 512
        assert _places(session.search(query)) == [("demo-beta", 1)]
        with pytest.raises(Refused) as caught:
            session.search(query + " ")
        assert caught.value.code == "TOO_LARGE"
        excerpt = session.search("lamp")["hits"][0]["excerpt"]
        assert excerpt == "lamp " + "가" * 83
        assert len(excerpt.encode()) == 254
    finally:
        session.close()

    # -- what a read gives
    lines = [f"mark{n:02d} " + "z" * 993 for n in range(1, 11)]
    assert {len(line.encode()) for line in lines} == {1000}
    session = Session(_own(tmp_path / "ten", {"demo-ten": "\n".join(lines) + "\n"}))
    try:
        for query, first, last in (("mark05", 5, 8), ("mark09", 7, 10)):
            target = session.search(query)["hits"][0]["target"]
            assert session.read(target) == {
                "label": "demo-ten", "first": first, "last": last,
                "text": "\n".join(lines[first - 1:last]),
            }
    finally:
        session.close()

    fits, over = "lamp " + "z" * 4091, "flag " + "z" * 4092
    session = Session(_own(tmp_path / "hit", {"demo-fits": fits + "\x01\n", "demo-over": over + "\n"}))
    try:
        target = session.search("lamp")["hits"][0]["target"]
        assert session.read(target) == {"label": "demo-fits", "first": 1, "last": 1, "text": fits}
        target = session.search("flag")["hits"][0]["target"]
        with pytest.raises(Refused) as caught:
            session.read(target)
        assert caught.value.code == "TOO_LARGE"
    finally:
        session.close()


def test_fourth_search_returns_no_text(tmp_path: Path) -> None:
    from cognia.application.hermes_link import Refused, Session, admit

    snapshot = admit(build_export(tmp_path / "a", "A", True))
    whole = {"label": "demo-alpha", "first": 1, "last": 5, "text": _ALPHA_TEXT}
    too_large = "spare key " + "z" * 600

    def refused(session, query: str, code: str) -> None:
        with pytest.raises(Refused) as caught:
            session.search(query)
        assert caught.value.code == code

    for fourth in ("spare key", too_large):
        session = Session(snapshot)
        try:
            found = session.search("spare key")
            assert _places(found) == [("demo-alpha", 2)]
            target = found["hits"][0]["target"]
            assert session.read(target) == whole
            refused(session, too_large, "TOO_LARGE")
            assert session.read(target) == whole
            assert session.search("") == {"hits": []}
            refused(session, fourth, "SEARCH_LIMIT")
            assert session.read(target) == whole
        finally:
            session.close()

    session = Session(snapshot)
    try:
        assert _places(session.search("spare key")) == [("demo-alpha", 2)]
    finally:
        session.close()


def test_controls_are_stripped(tmp_path: Path) -> None:
    from cognia.application.hermes_link import Session

    c0 = "".join(chr(n) for n in range(0x00, 0x20) if n != 0x0A)  # holds tab, and a lone CR
    c1 = "".join(chr(n) for n in range(0x7F, 0xA0))
    line = f"kettle\t{c0}{c1} 겨울"
    session = Session(_own(tmp_path / "c", {"demo-alpha": f"{line}\nsecond\x1bline\n"}))
    try:
        hit = session.search("kettle")["hits"][0]
        assert hit["excerpt"] == "kettle\t\t 겨울"
        assert session.read(hit["target"]) == {
            "label": "demo-alpha", "first": 1, "last": 2, "text": "kettle\t\t 겨울\nsecondline",
        }
    finally:
        session.close()


# ---- HR1-10 ---------------------------------------------------------------


def test_reading_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from cognia.application.hermes_link import Session, admit

    folder = build_export(tmp_path / "a", "A", True)
    baseline = _tree(tmp_path)
    tripped: list[str] = []
    databases: list[tuple] = []
    connections: list[sqlite3.Connection] = []
    real_connect = sqlite3.connect

    def forbid(name: str):
        def stop(*args, **kwargs):
            tripped.append(name)
            raise AssertionError(f"write through {name}")

        return stop

    def reading(name: str, real, mode_at: int):
        def opened(*args, **kwargs):
            mode = args[mode_at] if len(args) > mode_at else kwargs.get("mode", "r")
            if set(mode) & set("wax+"):
                forbid(name)()
            return real(*args, **kwargs)

        return opened

    real_os_open = os.open

    def os_open(path, flags, *args, **kwargs):
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            forbid("os.open")()
        return real_os_open(path, flags, *args, **kwargs)

    def connect(*args, **kwargs):
        databases.append((args, kwargs))
        connections.append(real_connect(*args, **kwargs))
        return connections[-1]

    with monkeypatch.context() as guard:
        guard.setattr(builtins, "open", reading("open", builtins.open, 1))
        guard.setattr(io, "open", reading("io.open", io.open, 1))
        guard.setattr(Path, "open", reading("Path.open", Path.open, 1))
        guard.setattr(os, "open", os_open)
        for name in ("remove", "unlink", "rename", "replace", "mkdir", "rmdir", "truncate", "utime"):
            guard.setattr(os, name, forbid(f"os.{name}"))
        for name in ("write_bytes", "write_text", "touch", "mkdir", "unlink", "rename", "replace", "rmdir"):
            guard.setattr(Path, name, forbid(f"Path.{name}"))
        guard.setattr(sqlite3, "connect", connect)

        session = Session(admit(folder))
        hit = session.search("spare key")["hits"][0]
        session.read(hit["target"])
        temp_store = connections[0].execute("PRAGMA temp_store").fetchone()
        session.close()
        clean = list(tripped)
        with pytest.raises(AssertionError):
            (tmp_path / "planted").write_text("x", encoding="utf-8")
        with pytest.raises(AssertionError):
            open(tmp_path / "planted", "w")
    assert clean == []
    assert tripped == ["Path.write_text", "open"]
    assert databases == [((":memory:",), {})]
    assert temp_store == (2,)  # MEMORY
    assert _tree(tmp_path) == baseline
    (folder / "export.jsonl").write_bytes(b"planted change")
    assert _tree(tmp_path) != baseline


# ---- HR1-14 ---------------------------------------------------------------


def test_real_wheel_has_no_link_module(tmp_path: Path) -> None:
    import cognia

    source = _ROOT / "src" / "cognia"
    assert Path(cognia.__file__).resolve().parent == source
    modules = ("cognia/application/hermes_link.py", "cognia/mcp/hermes_link.py")
    for name in modules:
        assert (_ROOT / "src" / name).is_file(), name

    config = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    without = copy.deepcopy(config)
    del without["tool"]["hatch"]["build"]["targets"]["wheel"]["exclude"]
    names = _wheel_names(_ROOT, config, tmp_path / "project")
    assert "cognia/retrieval/canon_snapshot.py" in names
    assert sorted(name for name in names if "hermes_link" in name) == []
    assert set(modules) <= _wheel_names(_ROOT, without, tmp_path / "control")
