"""IMP-7 composition with real SQLite files in the M2 private fixture."""

import ast
import errno
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing, contextmanager, nullcontext
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

import pytest

from cognia.contracts.ports import NotFound
from cognia.domain.capture import Capture
from cognia.storage import capture as capture_storage
from cognia.storage import namespace, publish
from cognia.storage.migrations import MIGRATIONS, migrate
from cognia.storage.namespace import open_namespace
from cognia.storage.registered_roots import RegisteredRoots

from .test_capture import _counts, _request, _service
from .test_migrations import add_newer_step, committed, crash_after_newer_step, ledger_files


@pytest.mark.parametrize("private", [False, True])
def test_imp7_first_run_default_layout_with_simulated_acl(tmp_path, monkeypatch, private):
    from cognia.application import wiring

    root = tmp_path / ".cognia"
    registry = root / "namespaces"
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    monkeypatch.setattr(publish, "_private", lambda path, **kw: private or path != tmp_path)
    # Windows mode 0700 excludes the sandbox token. Simulate ACL creation
    # as well as inspection, only for the two synthetic directories.
    mkdir = Path.mkdir

    def simulated_mkdir(path, mode=0o777, **kwargs):
        if path in (root, root / "lab", registry) and not path.exists():
            assert mode == 0o700
            mode = 0o777
        mkdir(path, mode=mode, **kwargs)

    monkeypatch.setattr(Path, "mkdir", simulated_mkdir)
    monkeypatch.setattr(wiring, "_build_owned_service", lambda *args: Mock())
    if private:
        for _ in range(2):
            with wiring.build_service(root).store._ownership:
                assert (root / "lab" / "publication.sqlite").is_file()
                assert len(list(registry.glob("*.binding"))) == 1
    else:
        with pytest.raises(wiring.LabError) as caught:
            wiring.build_service(root)
        assert caught.value.info.code == "STORAGE_UNAVAILABLE"
        assert not root.exists()


@pytest.mark.parametrize("private", [True, False], ids=["private", "unqualified"])
def test_imp7_registry_mkdir_race_requires_private_storage(tmp_path, monkeypatch, private):
    from cognia.application import wiring

    root = tmp_path / "data"
    root.mkdir()
    registry = tmp_path / "registry"
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    qualify = Mock(side_effect=lambda path, **kw: private or path != registry)
    monkeypatch.setattr(publish, "_private", qualify)
    monkeypatch.setattr(wiring, "_build_owned_service", Mock())
    mkdir = Path.mkdir

    def racing_mkdir(path, mode=0o777, **kwargs):
        if path == registry:
            mkdir(registry)
        if path == root / "lab":
            # Simulate private creation without excluding the Windows sandbox token.
            mode = 0o777
        mkdir(path, mode=mode, **kwargs)

    monkeypatch.setattr(Path, "mkdir", racing_mkdir)
    if private:
        with wiring.build_service(root).store._ownership:
            assert (root / "lab" / "publication.sqlite").is_file()
            assert len(list(registry.glob("*.binding"))) == 1
    else:
        with pytest.raises(wiring.LabError) as caught:
            wiring.build_service(root)
        assert caught.value.info.code == "STORAGE_UNAVAILABLE"
        assert "--data-root" in caught.value.info.action
        assert not list(registry.iterdir())
        # At most the empty lab folder, made before the registry is checked.
        assert [path.relative_to(root).as_posix() for path in root.rglob("*")] in ([], ["lab"])
        wiring._build_owned_service.assert_not_called()
    assert any(call.args == (registry,) for call in qualify.call_args_list)


def _race_data_root(tmp_path, monkeypatch, *, position, entry):
    from cognia.application import wiring

    registry = tmp_path / "registry"
    registry.mkdir()
    root = tmp_path / "parent" / "data"
    target = root.parent if position == "intermediate" else root
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    monkeypatch.setattr(wiring, "_build_owned_service", Mock())
    checked = []

    def private(path, **kwargs):
        if path == target:
            checked.append(path)
            return entry != "unqualified"
        return True

    monkeypatch.setattr(publish, "_private", private)
    mkdir = Path.mkdir

    def racing_mkdir(path, mode=0o777, **kwargs):
        if path in (root.parent, root, root / "lab") and not path.exists():
            assert mode == 0o700
            # Simulate private creation without excluding the Windows sandbox token.
            mode = 0o777
            if path == target:
                if entry == "file":
                    path.write_bytes(b"competitor")
                else:
                    mkdir(path)
        mkdir(path, mode=mode, **kwargs)

    monkeypatch.setattr(Path, "mkdir", racing_mkdir)
    return root, registry, checked


@pytest.mark.parametrize("position", ["intermediate", "leaf"])
def test_imp7_data_root_mkdir_race(tmp_path, monkeypatch, position):
    from cognia.application import wiring

    root, registry, checked = _race_data_root(
        tmp_path, monkeypatch, position=position, entry="private",
    )
    prepared = []

    def prepare(path):
        result = namespace.prepare_data_root(path)
        assert checked
        prepared.append(result)
        return result

    monkeypatch.setattr(wiring, "prepare_data_root", prepare)
    with wiring.build_service(root).store._ownership:
        assert prepared == [root.resolve(strict=True), root.resolve(strict=True) / "lab"]
        assert (root / "lab" / "publication.sqlite").is_file()
        assert len(list(registry.glob("*.binding"))) == 1


@pytest.mark.parametrize("entry", ["unqualified", "file"])
def test_imp7_data_root_race_rejects_unsafe(tmp_path, monkeypatch, entry):
    from cognia.application import wiring

    root, registry, checked = _race_data_root(
        tmp_path, monkeypatch, position="intermediate", entry=entry,
    )
    with pytest.raises(wiring.LabError) as caught:
        wiring.build_service(root)
    assert caught.value.info.code == "STORAGE_UNAVAILABLE"
    assert "--data-root" in caught.value.info.action
    assert not any(registry.iterdir())
    wiring._build_owned_service.assert_not_called()
    if entry == "file":
        assert root.parent.read_bytes() == b"competitor"
    else:
        assert not any(root.parent.iterdir())
        assert checked


def test_imp13_busy_namespace_preserves_not_found_with_simulated_acl(tmp_path, monkeypatch):
    from cognia.application import wiring

    registry = tmp_path / "registry"
    registry.mkdir()
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    monkeypatch.setattr(publish, "_private", lambda path, **kw: True)
    monkeypatch.setattr(wiring, "_build_owned_service", Mock())
    with wiring.build_service(tmp_path).store._ownership:
        with pytest.raises(NotFound):
            wiring.build_service(tmp_path)
        wiring._build_owned_service.assert_called_once()


def test_imp13_service_oserror_is_not_a_root_failure(tmp_path, monkeypatch):
    from cognia.application import wiring

    monkeypatch.setattr(wiring, "prepare_data_root", lambda path: path)
    monkeypatch.setattr(wiring, "open_namespace", Mock(return_value=nullcontext()))
    monkeypatch.setattr(wiring, "_build_owned_service", Mock(side_effect=OSError("probe")))
    with pytest.raises(OSError, match="probe"):
        wiring.build_service(tmp_path)


@pytest.mark.parametrize("existing", [False, True])
def test_imp7_first_run_private_storage(publication_root, monkeypatch, existing):
    from cognia.application import wiring

    registry = publication_root / ".cognia" / "namespaces"
    root = publication_root / "data"
    if existing:
        registry.mkdir(parents=True)
        root.mkdir()
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    monkeypatch.setattr(wiring, "_build_owned_service", lambda *args: Mock())
    for _ in range(2):
        service = wiring.build_service(root)
        with service.store._ownership:
            assert (root / "lab" / "publication.sqlite").is_file()
            assert len(list(registry.glob("*.binding"))) == 1


def test_imp7_first_run_unqualified_parent_no_writes(publication_root, monkeypatch):
    from cognia.application import wiring

    registry = publication_root / "registry"
    registry.mkdir()
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    monkeypatch.setattr(publish, "_private", lambda path, **kw: path != publication_root)
    root = publication_root / "data"
    with pytest.raises(wiring.LabError) as caught:
        wiring.build_service(root)
    assert caught.value.info.code == "STORAGE_UNAVAILABLE"
    assert "--data-root" in caught.value.info.action
    assert not root.exists()
    assert not any(registry.iterdir())


def test_imp7_missing_registry_inside_import_stays_absent(layout, monkeypatch):
    registry = layout[1] / ".cognia" / "namespaces"
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    with pytest.raises(NotFound), _open(layout):
        pytest.fail("registry created in import")
    assert not registry.parent.exists()


@pytest.fixture
def layout(publication_root, monkeypatch):
    registry = publication_root / "registry"
    registry.mkdir(mode=0o700)
    monkeypatch.setattr(namespace, "_REGISTRY", registry)
    private = publication_root / "service"
    imports = publication_root / "imports"
    for path in (private, imports):
        path.mkdir(mode=0o700)
    (imports / ".cognia-root").write_bytes(b"fixture")
    return private, imports


def _open(layout, *, legacy=None, extra=()):
    private, imports = layout
    return open_namespace(
        "fixture", authorities=(("fixture", private / "publication.sqlite"), *extra),
        import_roots={("fixture", "fixture"): imports}, legacy_capture=legacy,
    )


def _forbid_sqlite(monkeypatch):
    monkeypatch.setattr(sqlite3, "connect", Mock(side_effect=AssertionError("SQLite opened")))


@pytest.mark.parametrize(("side", "fault"), [
    ("forward", "flush"), ("reverse", "flush"), ("forward", "short"), ("reverse", "short"),
    ("forward", "unsafe-stage"),
])
def test_first_binding_full_can_retry(layout, monkeypatch, side, fault):
    """T8/S4: a short first write leaves the binding absent and the original claim retryable."""
    private, _ = layout
    authority = private / "publication.sqlite"
    forward = namespace._REGISTRY / (sha256(b"fixture").hexdigest() + ".binding")
    reverse = private / ".namespace.binding"
    target = forward if side == "forward" else reverse
    stage = target.with_name(target.name + ".new")
    forward_digest = sha256(os.path.normcase(str(authority)).encode()).digest()
    reverse_digest = sha256(b"fixture").digest()
    original_file = publish._file
    writes = []

    class ShortBinding:
        def __init__(self, stream):
            self.stream = stream

        def write(self, data):
            assert len(data) == 32
            writes.append(self.stream.write(data[:7]))
            return writes[-1]

        def flush(self):
            self.stream.flush()
            if fault == "flush":
                raise OSError(errno.ENOSPC, "synthetic binding storage failure")

        def __getattr__(self, name):
            return getattr(self.stream, name)

    @contextmanager
    def failing_file(path, **kwargs):
        with original_file(path, **kwargs) as stream:
            if path in {stage, target} and kwargs.get("create"):
                yield ShortBinding(stream)
            else:
                yield stream

    if fault == "unsafe-stage":
        backing = namespace._REGISTRY / "stage-backing"
        backing.write_bytes(b"preserve this stage backing")
        os.link(backing, stage)
        try:
            with pytest.raises(NotFound), _open(layout):
                pytest.fail("unsafe fixed binding stage was accepted")
            assert not forward.exists() and not reverse.exists()
            assert backing.read_bytes() == stage.read_bytes() == b"preserve this stage backing"
        finally:
            stage.unlink()
    else:
        raised = None
        with monkeypatch.context() as patch:
            patch.setattr(publish, "_file", failing_file)
            try:
                with _open(layout):
                    pass
            except (OSError, NotFound) as error:
                raised = error
        assert writes == [7]
        assert not target.exists()
        assert isinstance(raised, OSError)
        assert raised.errno == (errno.ENOSPC if fault == "flush" else errno.EIO)
        if side == "reverse":
            assert forward.read_bytes() == forward_digest
        else:
            assert not reverse.exists()
    with _open(layout):
        assert forward.read_bytes() == forward_digest
        assert reverse.read_bytes() == reverse_digest
        assert not stage.exists()


@pytest.fixture
def memory_startup(monkeypatch):
    """Exercise startup transactions without filesystem or OS lock qualification."""
    root = Path.cwd().anchor
    layout = Path(root, "private"), Path(root, "imports")
    files = {
        layout[1] / "capture.sqlite": BytesIO(),
        layout[1].with_name("legacy") / "capture.sqlite": BytesIO(),
    }
    monkeypatch.setattr(namespace, "_REGISTRY", Path(root, "registry"))
    iterdir = Path.iterdir
    monkeypatch.setattr(Path, "iterdir", lambda path: (
        (p for p in files if p.parent == path) if path == namespace._REGISTRY else iterdir(path)
    ))
    monkeypatch.setattr(namespace, "_directory", lambda path: path)
    monkeypatch.setattr(namespace, "_lock", Mock())
    monkeypatch.setattr(publish, "_qualify_tree", Mock())

    def qualify(path, *, directory):
        if not directory and path.name == "capture.sqlite" and path not in files:
            raise FileNotFoundError(path)

    monkeypatch.setattr(publish, "_qualify", qualify)
    monkeypatch.setattr(publish, "_managed_exists", lambda path, **kw: path in files)
    monkeypatch.setattr(publish, "_sync_directory", Mock())
    monkeypatch.setattr(namespace, "fsync", Mock())

    def stream(path, **kwargs):
        data = files.setdefault(path, BytesIO())
        data.seek(0)
        data.fileno = Mock(return_value=-1)
        return nullcontext(data)

    monkeypatch.setattr(publish, "_file", stream)
    replace_file = os.replace

    def replace_stage(source, destination, *args, **kwargs):
        if source in files and source.name.endswith(".new"):
            files[destination] = files.pop(source)
        else:
            replace_file(source, destination, *args, **kwargs)

    monkeypatch.setattr(namespace.os, "replace", replace_stage)
    connect = sqlite3.connect

    def legacy_db(*args, **kwargs):
        if args == (":memory:",):
            return connect(*args, **kwargs)
        source = connect(":memory:")
        source.executescript(capture_storage._SCHEMA)
        source.execute("INSERT INTO raw_object VALUES ('fixture', '[]', 'key', 1, X'01')")
        source.commit()
        return source

    with closing(connect(":memory:", isolation_level=None)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        def authority(path, *, create=True):
            if create:
                files.setdefault(path, BytesIO())
            assert path in files
            return nullcontext(db)

        monkeypatch.setattr(publish, "_connect", authority)
        monkeypatch.setattr(publish, "_inspect", lambda path: authority(path, create=False))
        monkeypatch.setattr(sqlite3, "connect", legacy_db)
        monkeypatch.setattr(namespace, "initialize_capture",
                            lambda conn: conn.executescript(capture_storage._SCHEMA))
        yield layout, db


def test_imp7_memory_registration_rejects_split(memory_startup):
    layout, _ = memory_startup
    private, imports = layout
    with _open(layout):
        pass
    with pytest.raises(NotFound), _open((private.with_name("other"), imports)):
        pytest.fail("split authority")
    with pytest.raises(NotFound), open_namespace(
        "other", authorities=[("other", private / "publication.sqlite")], import_roots={}
    ):
        pytest.fail("reassigned authority")


@pytest.mark.parametrize("boundary", [1, 2])
def test_imp7_memory_binding_exit(memory_startup, monkeypatch, boundary):
    layout, db = memory_startup
    private, imports = layout
    db.execute("CREATE TABLE existing(value)")
    db.execute("INSERT INTO existing VALUES (17)")
    record = namespace._record
    writes = 0

    def interrupt(path, value):
        nonlocal writes
        record(path, value)
        writes += 1
        if writes == boundary:
            raise SystemExit(17)

    with monkeypatch.context() as patch:
        patch.setattr(namespace, "_record", interrupt)
        patch.setattr(publish, "_connect", Mock(side_effect=AssertionError("SQLite opened")))
        with pytest.raises(SystemExit), _open(layout):
            pytest.fail("missed write boundary")
        with pytest.raises(NotFound), open_namespace(
            "other", authorities=[("other", private / "publication.sqlite")], import_roots={}
        ):
            pytest.fail("reassigned authority")
        with pytest.raises(NotFound), _open((private.with_name("other"), imports)):
            pytest.fail("split authority")
    with _open(layout) as owner, owner.connect("authority") as reopened:
        assert reopened.execute("SELECT * FROM existing").fetchall() == [(17,)]


def test_imp7_memory_import_once(memory_startup):
    layout, db = memory_startup
    for _ in range(3):
        with _open(layout, legacy=layout[1] / "capture.sqlite"):
            assert db.execute("SELECT count(*) FROM raw_object").fetchone() == (1,)
    with _open(layout):
        assert db.execute("SELECT count(*) FROM raw_object").fetchone() == (1,)


def test_imp7_memory_missing_legacy_allows_corrected_import(memory_startup, monkeypatch):
    (private, imports), db = memory_startup
    missing = imports.with_name("missing-source")
    roots = {("fixture", "first"): missing, ("fixture", "second"): imports}
    intent = private / ".capture-import"
    record = Mock(wraps=namespace._record)
    monkeypatch.setattr(namespace, "_record", record)

    def start(source):
        return open_namespace(
            "fixture", authorities=[("fixture", private / "publication.sqlite")],
            import_roots=roots, legacy_capture=source,
        )

    with pytest.raises(NotFound), start(missing / "capture.sqlite"):
        pytest.fail("missing legacy file accepted")
    assert all(call.args[0] != intent for call in record.call_args_list)
    assert not publish._managed_exists(intent)

    corrected = imports / "capture.sqlite"
    for _ in range(2):
        with start(corrected):
            assert db.execute("SELECT * FROM raw_object").fetchall() == [
                ("fixture", "[]", "key", 1, b"\x01")
            ]
            assert db.execute("SELECT * FROM namespace_import").fetchall() == [
                (1, str(corrected))
            ]


@pytest.mark.parametrize("invalid", ["unreadable", "missing-schema", "corrupt-capture-page"])
def test_imp7_memory_invalid_legacy_allows_corrected_import(memory_startup, monkeypatch, invalid):
    (private, imports), db = memory_startup
    legacy = imports.with_name("legacy")
    roots = {("fixture", "first"): legacy, ("fixture", "second"): imports}
    rejected = legacy / "capture.sqlite"
    corrected = imports / "capture.sqlite"
    intent = private / ".capture-import"
    record = Mock(wraps=namespace._record)
    monkeypatch.setattr(namespace, "_record", record)
    valid_source = sqlite3.connect
    opened = []

    def connect(uri_path, *, uri=False):
        if uri_path == ":memory:":
            return valid_source(uri_path)
        assert uri
        path, _, options = uri_path.partition("?")
        assert {"mode=ro", "immutable=1"} <= set(options.split("&"))
        opened.append(path)
        source = valid_source(uri_path, uri=uri)
        if path == rejected.as_uri():
            if invalid == "unreadable":
                source.deserialize(b"invalid database".ljust(4096, b"\x00"))
            elif invalid == "missing-schema":
                source.execute("DROP TABLE outbox")
            else:
                (page_size,) = source.execute("PRAGMA page_size").fetchone()
                (root_page,) = source.execute(
                    "SELECT rootpage FROM sqlite_master WHERE name='raw_object'"
                ).fetchone()
                assert root_page > 1
                image = bytearray(source.serialize())
                image[(root_page - 1) * page_size] = 0  # Invalid b-tree page type.
                source.deserialize(bytes(image))
                assert source.execute("PRAGMA table_info(raw_object)").fetchall()
        else:
            assert path == corrected.as_uri()
        return source

    monkeypatch.setattr(sqlite3, "connect", connect)

    def start(source):
        return open_namespace(
            "fixture", authorities=[("fixture", private / "publication.sqlite")],
            import_roots=roots, legacy_capture=source,
        )

    try:
        with start(rejected):
            pytest.fail("invalid legacy database accepted")
    except (NotFound, sqlite3.DatabaseError) as error:
        assert rejected.as_uri() in opened
        assert [call for call in record.call_args_list if call.args[0] == intent] == []
        assert not publish._managed_exists(intent)
        assert isinstance(error, NotFound)

    for table in ("raw_object", "namespace_import"):
        if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)

    for _ in range(2):
        with start(corrected):
            assert db.execute("SELECT * FROM raw_object").fetchall() == [
                ("fixture", "[]", "key", 1, b"\x01")
            ]
            assert db.execute("SELECT * FROM namespace_import").fetchall() == [
                (1, str(corrected))
            ]


def test_imp7_memory_wrong_namespace_does_not_bind(memory_startup, monkeypatch):
    layout, db = memory_startup
    path = layout[0] / "publication.sqlite"
    kept = [("fixture", "kept", 9)]
    with publish._connect(path) as existing:
        migrate(existing, MIGRATIONS)
        existing.executemany("INSERT INTO publication_quarantine VALUES (?, ?, ?)", kept)

    record = Mock(wraps=namespace._record)
    monkeypatch.setattr(namespace, "_record", record)
    with pytest.raises(NotFound), open_namespace(
        "other", authorities=[("other", path)], import_roots={}
    ):
        pytest.fail("wrong namespace opened existing authority")
    record.assert_not_called()
    assert db.execute("SELECT * FROM publication_quarantine").fetchall() == kept
    with _open(layout) as owner, owner.connect("authority") as reopened:
        assert reopened.execute("SELECT * FROM publication_quarantine").fetchall() == kept


def test_imp7_memory_populated_rejects_without_intent(memory_startup, monkeypatch):
    layout, db = memory_startup
    with _open(layout):
        db.execute("INSERT INTO raw_object VALUES ('fixture', '[]', 'kept', 1, X'02')")
    before = list(db.iterdump())
    record = Mock(wraps=namespace._record)
    monkeypatch.setattr(namespace, "_record", record)
    with pytest.raises(NotFound), _open(layout, legacy=layout[1] / "capture.sqlite"):
        pytest.fail("import into populated authority")
    record.assert_not_called()
    assert not publish._managed_exists(layout[0] / ".capture-import")
    assert list(db.iterdump()) == before
    with _open(layout) as owner, owner.connect("authority") as reopened:
        assert list(reopened.iterdump()) == before


def test_imp7_memory_pending_before_initialization(memory_startup, monkeypatch):
    layout, db = memory_startup
    with monkeypatch.context() as patch:
        patch.setattr(namespace, "initialize_capture", Mock(side_effect=InterruptedError))
        with pytest.raises(NotFound), _open(layout, legacy=layout[1] / "capture.sqlite"):
            pytest.fail("interrupted startup")
    with pytest.raises(NotFound), _open(layout):
        pytest.fail("pending import served")
    # Abort the final statement of the copy and prove both rows and completion roll back.
    db.execute(
        "CREATE TRIGGER interrupt_copy BEFORE INSERT ON namespace_import "
        "BEGIN SELECT RAISE(ABORT, 'copy interrupted'); END"
    )
    with pytest.raises(sqlite3.IntegrityError, match="copy interrupted"), _open(
        layout, legacy=layout[1] / "capture.sqlite"
    ):
        pytest.fail("interrupted copy served")
    assert db.execute("SELECT count(*) FROM raw_object").fetchone() == (0,)
    with pytest.raises(NotFound), _open(layout):
        pytest.fail("failed import served")
    db.execute("DROP TRIGGER interrupt_copy")
    with _open(layout, legacy=layout[1] / "capture.sqlite"):
        assert db.execute("SELECT count(*) FROM raw_object").fetchone() == (1,)


def test_imp7_fresh_namespace_opens_one_private_authority(layout):
    private, imports = layout
    with _open(layout) as owner:
        with owner.connect("authority") as db:
            assert Path(db.execute("PRAGMA database_list").fetchone()[2]).samefile(
                private / "publication.sqlite"
            )
            assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)
            assert db.execute("PRAGMA synchronous").fetchone() == (2,)
            assert db.execute("SELECT version, digest FROM schema_migration ORDER BY version").fetchall() == [
                (version, digest) for version, digest, _ in MIGRATIONS
            ]
            for table in ("publication_pointer", "capture_receipt", "outbox"):
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
    assert list(private.rglob("*.sqlite")) == [private / "publication.sqlite"]
    assert list(imports.iterdir()) == [imports / ".cognia-root"]


def test_imp7_populated_upgrade_preserves_authority_state(layout):
    private, imports = layout
    legacy = imports / "capture.sqlite"
    (imports / "a.md").write_bytes(b"before")
    capture, _, ctx = _service(legacy, imports)
    source = capture.execute(_request(), ctx)["data"]["source_ref"]
    original = legacy.read_bytes()
    with closing(sqlite3.connect(private / "publication.sqlite")) as db:
        migrate(db, MIGRATIONS[:5])
        db.execute("INSERT INTO publication_quarantine VALUES ('fixture', 'kept', 9)")
        db.commit()

    for upgrade in (legacy, legacy, legacy, None):
        with _open(layout, legacy=upgrade) as owner:
            version = owner.capture.resolve_source(ctx, source)
            assert owner.capture.get(ctx, version.raw_ref, None) == b"before"
            with owner.connect("authority") as db:
                assert db.execute("SELECT * FROM publication_quarantine").fetchall() == [
                    ("fixture", "kept", 9)
                ]
                assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert legacy.read_bytes() == original
    assert _counts(private / "publication.sqlite") == (1, 1, 1, 1, 1)


def test_imp7_independent_registrations_are_exclusive_and_durable(layout, monkeypatch):
    private, imports = layout
    second = private.parent / "second"
    second.mkdir(mode=0o700)
    with _open(layout):
        _forbid_sqlite(monkeypatch)
        with pytest.raises(NotFound), _open((second, imports)):
            pytest.fail("concurrent split authority")
    with pytest.raises(NotFound), _open((second, imports)):
        pytest.fail("reassigned namespace")
    with pytest.raises(NotFound), open_namespace(
        "different", authorities=[("different", private / "publication.sqlite")], import_roots={}
    ):
        pytest.fail("reassigned authority")


@pytest.mark.parametrize("failure", ["rejected", "interrupted"])
def test_imp7_unfinished_import_blocks_plain_restart(layout, monkeypatch, failure):
    private, imports = layout
    legacy = imports / "capture.sqlite"
    capture, _, ctx = _service(legacy, imports)
    (imports / "a.md").write_bytes(b"before")
    capture.execute(_request(), ctx)
    with monkeypatch.context() as patch:
        if failure == "interrupted":
            patch.setattr(namespace, "initialize_capture", Mock(side_effect=InterruptedError))
        else:
            with closing(sqlite3.connect(legacy)) as db:
                db.execute("UPDATE raw_object SET namespace='other'")
                db.commit()
        with pytest.raises(NotFound), _open(layout, legacy=legacy):
            pytest.fail("invalid import accepted")
    with pytest.raises(NotFound), _open(layout):
        pytest.fail("served incomplete import")
    if failure == "rejected":
        with closing(sqlite3.connect(legacy)) as db:
            db.execute("UPDATE raw_object SET namespace='fixture'")
            db.commit()
    with _open(layout, legacy=legacy):
        pass
    assert _counts(private / "publication.sqlite") == (1, 1, 1, 1, 1)


def test_imp7_rejects_second_authority_before_open(layout, monkeypatch):
    private, _ = layout
    second = private.parent / "second"
    second.mkdir(mode=0o700)
    _forbid_sqlite(monkeypatch)
    with pytest.raises(NotFound):
        with _open(layout, extra=(("fixture", second / "publication.sqlite"),)):
            pytest.fail("duplicate registration accepted")
    assert not any(private.iterdir()) and not any(second.iterdir())


@pytest.mark.parametrize("case", ["same", "inside", "contains", "unqualified"])
def test_imp7_rejects_incompatible_storage_before_open(layout, monkeypatch, case):
    private, imports = layout
    if case == "unqualified":
        monkeypatch.setattr(publish, "_private", lambda path, **kw: path != private)
    target = {"same": imports, "inside": imports / "nested", "contains": imports.parent}.get(
        case, private
    )
    if case == "inside":
        target.mkdir(mode=0o700)
        publish._qualify_tree(target)
    expected = {imports / ".cognia-root"}
    if case == "inside":
        expected.add(target)
    _forbid_sqlite(monkeypatch)
    with pytest.raises(NotFound):
        with _open((target, imports)):
            pytest.fail("incompatible root accepted")
    assert set(imports.iterdir()) == expected
    if case == "inside":
        assert not any(target.iterdir())


def _db_inventory(sources):
    filenames = set()
    sites = []
    for module, source in sources:
        tree = ast.parse(source, filename=module)
        modules = set()
        functions = set()
        # A name built at run time is listed as its template, e.g. "semantic-{}.sqlite".
        parts = {id(part) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for part in node.values}
        for node in ast.walk(tree):
            if isinstance(node, ast.JoinedStr):
                name = "".join(part.value if isinstance(part, ast.Constant) else "{}" for part in node.values)
                if name.lower().endswith((".sqlite", ".sqlite3", ".db")):
                    filenames.add(name)
            if isinstance(node, ast.Import):
                modules.update(a.asname or a.name for a in node.names if a.name == "sqlite3")
            if isinstance(node, ast.ImportFrom) and node.module == "sqlite3":
                functions.update(a.asname or a.name for a in node.names if a.name == "connect")
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in parts:
                if node.value.lower().endswith((".sqlite", ".sqlite3", ".db")):
                    filenames.add(node.value)

        def visit(node, scope):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                scope += "." + node.name
            if isinstance(node, ast.Call):
                fn = node.func
                if (isinstance(fn, ast.Name) and fn.id in functions) or (
                    isinstance(fn, ast.Attribute) and fn.attr == "connect"
                    and isinstance(fn.value, ast.Name) and fn.value.id in modules
                ):
                    sites.append(scope)
            for child in ast.iter_child_nodes(node):
                visit(child, scope)

        visit(tree, module)
    return filenames, sites


def _check_db_inventory(sources):
    filenames, sites = _db_inventory(sources)
    # Each direct connection must have a reviewed purpose, even for dynamic paths.
    producers = {
        # Private in-memory index of one Hermes link session; no file or namespace filename.
        "application.hermes_link.Session.__init__": {":memory:"},
        # Relocation rehearsal opens caller-validated root DBs through one helper.
        "application.portable._open_sqlite": set(),
        # Private in-memory reference for comparing identities after ledger replay.
        "application.portable._replayed_source_ids.connect": {":memory:"},
        # Isolated backup artifact with a caller-selected name and no namespace filename.
        "application.snapshot.build_sqlite_backup_inventory": set(),
        # Ranked search reads the catalogue projection in mode=ro and creates no file or namespace filename.
        "storage.publish._catalogue_ranked_db": set(),
        # The only opener of a ledger for writing: closing it never merges the WAL of a newer format.
        "storage.publish._open": {"publication.sqlite", "lexical.sqlite"},
        "storage.publish._qualified_path": {"capture.sqlite"},
        "storage.namespace._legacy_reader": {"capture.sqlite"},
        "storage.namespace._preflight_legacy": {":memory:"},
        "storage.capture.SQLiteCaptureStore._standalone": {"capture.sqlite"},
        "runtime.jobs.SQLiteJobStore._conn": {"SQLiteJobStore"},
        "runtime.leases.LeaseStore._connect": {"LeaseStore"},
        "lab.artifacts.store.BlobStore.connect": {"artifacts.sqlite3", "lease.sqlite3"},
        "lab.experiments.score._fts_ranking": {":memory:"},
        # Read-only (mode=ro) opener for a caller-selected authority DB path; no namespace filename.
        "application.installcheck._open_read_only": set(),
    }
    assert sorted(sites) == sorted(producers), "unclassified or missing SQLite producer"
    # Publish opens per-generation vectors through _connect and the shared catalogue through _connect or _catalogue_ranked_db.
    projections = {"semantic-{}.sqlite", "lexical-catalogue.sqlite"}
    assert filenames | set().union(*producers.values()) == set(namespace._Namespace.purposes) | projections


def _release_sources():
    root = Path(__file__).resolve().parents[2] / "src" / "cognia"
    for path in root.rglob("*.py"):
        yield ".".join(path.relative_to(root).with_suffix("").parts), path.read_bytes()


def test_imp7_inventory_rejects_unclassified_producer():
    extra = ("other.writer", b"from sqlite3 import connect as db\ndb(path)")
    with pytest.raises(AssertionError, match="unclassified or missing SQLite producer"):
        _check_db_inventory([*_release_sources(), extra])


def test_imp7_inventory_rejects_unclassified_dynamic_name():
    extra = ("other.writer", b'def path(key):\n    return f"other-{key}.sqlite"\n')
    with pytest.raises(AssertionError, match="other-"):
        _check_db_inventory([*_release_sources(), extra])


def test_imp7_release_db_inventory():
    from cognia.application import ingest
    from cognia.runtime.jobs import SQLiteJobStore
    from cognia.runtime.leases import LeaseStore

    _check_db_inventory(_release_sources())
    assert namespace._Namespace.purposes == {
        publish._STATE: "authority", publish._LEXICAL: "projection",
        ingest._CAPTURE_DB: "legacy_capture", SQLiteJobStore.__name__: "jobs",
        LeaseStore.__name__: "leases",
        "jobs.sqlite3": "jobs", "lease.sqlite3": "leases",
        "artifacts.sqlite3": "artifacts", ":memory:": "ranking",
    }


def test_imp7_classifies_release_db_purposes_and_rejects_unknown(layout, monkeypatch):
    with _open(layout) as owner:
        assert owner.purposes[publish._STATE] == "authority"
        assert owner.purposes[publish._LEXICAL] == "projection"
        assert owner.purposes["capture.sqlite"] == "legacy_capture"
        assert all(owner.purposes.values())
        _forbid_sqlite(monkeypatch)
        with pytest.raises(NotFound):
            with owner.connect("unclassified"):
                pytest.fail("unknown purpose accepted")


def test_imp7_owner_lock_fences_competing_startup_and_expired_capture(layout, monkeypatch):
    from cognia.contracts.ports import CaptureContext

    ctx = CaptureContext("actor-1", "fixture", ("engineering",), "M1")
    with _open(layout) as owner:
        store = owner.capture
        with store.unit_of_work(ctx) as unit:
            assert unit.lookup_idempotency(("actor-1", "fixture", "capture"), "missing") is None
        _forbid_sqlite(monkeypatch)
        with pytest.raises(NotFound):
            with _open(layout):
                pytest.fail("concurrent owner accepted")
    with pytest.raises(NotFound):
        with store.unit_of_work(ctx):
            pytest.fail("expired capture factory opened")


def test_imp7_replays_100_historical_capture_receipts(layout):
    private, imports = layout
    legacy = imports / "capture.sqlite"
    capture, _, ctx = _service(legacy, imports)
    receipts = []
    for index in range(100):
        (imports / "a.md").write_bytes(str(index).encode())
        request = _request(key=f"idem-{index}")
        receipts.append((request, capture.execute(request, ctx)["data"]))
    assert _counts(legacy) == (100, 1, 100, 100, 100)
    with _open(layout, legacy=legacy):
        pass
    with _open(layout) as owner:
        reader = RegisteredRoots({("fixture", "fixture"): imports})
        replay = Capture(owner.capture, owner.capture, reader.read)
        for index, (request, expected) in enumerate(receipts):
            assert replay.execute(request, ctx)["data"] == expected
            version = owner.capture.resolve_source(ctx, expected["source_ref"])
            assert owner.capture.get(ctx, version.raw_ref, None) == str(index).encode()
    assert _counts(private / "publication.sqlite") == (100, 1, 100, 100, 100)


def test_imp7_recovers_committed_wal_after_process_exit(layout):
    private, _ = layout
    with _open(layout):
        pass
    path = private / "publication.sqlite"
    child = subprocess.run([sys.executable, "-c", """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute("PRAGMA wal_autocheckpoint=0")
db.execute("INSERT INTO publication_quarantine VALUES ('fixture', 'kept', 9)")
db.commit()
db.execute("DELETE FROM publication_quarantine")
os._exit(17)
""", str(path)], timeout=30)
    assert child.returncode == 17
    assert path.with_name(path.name + "-wal").stat().st_size > 32
    with _open(layout) as owner, owner.connect("authority") as db:
        assert db.execute("SELECT * FROM publication_quarantine").fetchall() == [
            ("fixture", "kept", 9)
        ]
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


def _interrupt_manifest_write(owner):
    with pytest.raises(InterruptedError):
        with owner.connect("authority") as db:
            assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            db.execute("BEGIN IMMEDIATE")
            assert db.execute("UPDATE publication_generation SET manifest = '{}'").rowcount == 1
            raise InterruptedError("before commit")


def test_imp7_100_controlled_restarts_preserve_complete_active_manifests(layout):
    private, _ = layout
    views = {"wiki.md": b"body", "dense.bin": b"vector"}
    with _open(layout) as owner:
        staged = publish.Publisher._staged(private, "a" * 32, create=True)
        lexical = staged.lexical_path
        with closing(sqlite3.connect(lexical)) as index:
            index.execute("CREATE TABLE terms (term TEXT)")
        for name, body in views.items():
            lexical.with_name(name).write_bytes(body)
        manifest = {
            "source": {"namespace": "fixture", "kind": "source_version", "id": "s", "revision": 1},
            "lexical_hash": sha256(lexical.read_bytes()).hexdigest(),
            "files": {name: [sha256(body).hexdigest(), len(body)] for name, body in views.items()},
        }
        with owner.connect("authority") as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO publication_generation VALUES ('fixture', ?, 1, 1, 1, 1, ?)",
                       (lexical.parent.name, json.dumps(manifest)))
            db.execute("INSERT INTO publication_pointer VALUES ('fixture', ?)", (lexical.parent.name,))
            db.commit()
        _interrupt_manifest_write(owner)

    for restart in range(1, 101):
        with _open(layout) as owner:
            with owner.connect("authority") as db:
                rows = db.execute(
                    "SELECT generation, manifest FROM publication_pointer "
                    "JOIN publication_generation USING (namespace, generation) WHERE namespace='fixture'"
                ).fetchall()
                assert rows == [(lexical.parent.name, json.dumps(manifest))]
                assert sha256(lexical.read_bytes()).hexdigest() == manifest["lexical_hash"]
                for name, body in views.items():
                    assert lexical.with_name(name).read_bytes() == body
            if restart < 100:
                _interrupt_manifest_write(owner)


@pytest.mark.skipif(os.name != "nt", reason="Windows NTFS ownership qualification")
def test_imp7_windows_qualifies_service_owner_and_rejects_foreign_writer(layout, monkeypatch):
    private, imports = layout
    with _open(layout) as owner:
        with owner.connect("authority") as db:
            assert db.execute("SELECT 1").fetchone() == (1,)
    # Grant BUILTIN\Users only add-file on an empty disposable sibling.
    foreign = private.parent / "foreign"
    foreign.mkdir()
    assert publish._private(foreign, directory=True)
    sid = "*S-1-5-32-545"
    acl = [str(Path(os.environ["SystemRoot"]) / "System32/icacls.exe"), str(foreign)]
    subprocess.run([*acl, "/grant", f"{sid}:(WD)"], check=True)
    try:
        assert not publish._private(foreign, directory=True)
        _forbid_sqlite(monkeypatch)
        with pytest.raises(NotFound):
            with _open((foreign, imports)):
                pytest.fail("foreign writer accepted")
        assert not any(foreign.iterdir())
    finally:
        subprocess.run([*acl, "/remove:g", sid], check=True)


def _bindings(private):
    return {path.name: path.read_bytes()
            for folder in (namespace._REGISTRY, private) for path in folder.glob("*.binding")}


@pytest.mark.parametrize("registered", [False, True], ids=["unbound", "forward-only"])
def test_newer_unbound_authority_preserves_both_bindings(layout, registered):
    private, _ = layout
    path = private / "publication.sqlite"
    with closing(sqlite3.connect(path)) as db:
        migrate(db, MIGRATIONS)
    if registered:
        with _open(layout):
            pass
        (private / ".namespace.binding").unlink()
    add_newer_step(path)
    bindings, rows = _bindings(private), committed(path)
    assert len(bindings) == int(registered)

    with pytest.raises(ValueError, match="^SCHEMA_NEWER$"), _open(layout):
        pytest.fail("newer authority opened")

    assert _bindings(private) == bindings
    assert committed(path) == rows


@pytest.mark.parametrize("shm", [True, False], ids=["shm", "no-shm"])
@pytest.mark.parametrize("bound", [False, True], ids=["unbound", "bound"])
def test_newer_authority_keeps_its_unmerged_wal(layout, bound, shm):
    path = layout[0] / "publication.sqlite"
    with closing(sqlite3.connect(path)) as db:
        migrate(db, MIGRATIONS)
    if bound:
        with _open(layout):
            pass
    crash_after_newer_step(path, shm=shm)
    before = ledger_files(path)

    with pytest.raises(ValueError, match="^SCHEMA_NEWER$"), _open(layout):
        pytest.fail("newer authority opened")

    assert ledger_files(path) == before


@pytest.mark.parametrize(("change", "code"), [
    ("UPDATE schema_migration SET digest = 'drift' WHERE version = 1", "SCHEMA_DRIFT"),
    ("DELETE FROM schema_migration WHERE version = 1", "SCHEMA_GAP"),
], ids=["drift", "gap"])
def test_faulty_unbound_authority_keeps_migration_diagnosis(layout, change, code):
    path = layout[0] / "publication.sqlite"
    with closing(sqlite3.connect(path)) as db:
        migrate(db, MIGRATIONS)
        with db:
            db.execute(change)
    if code == "SCHEMA_GAP":  # a gap is reported before a newer ledger
        add_newer_step(path)

    with pytest.raises(ValueError, match=f"^{code}$"), _open(layout):
        pytest.fail("faulty authority opened")


def test_newer_legacy_target_leaves_no_import_intent(layout):
    private, imports = layout
    path, legacy = private / "publication.sqlite", imports / "capture.sqlite"
    (imports / "a.md").write_bytes(b"before")
    capture, _, ctx = _service(legacy, imports)
    capture.execute(_request(), ctx)
    with _open(layout):
        pass
    add_newer_step(path)
    bindings, rows, source = _bindings(private), committed(path), legacy.read_bytes()

    with pytest.raises(ValueError, match="^SCHEMA_NEWER$"), _open(layout, legacy=legacy):
        pytest.fail("legacy import into a newer authority")

    assert not (private / ".capture-import").exists()
    assert _bindings(private) == bindings
    assert committed(path) == rows
    assert legacy.read_bytes() == source
