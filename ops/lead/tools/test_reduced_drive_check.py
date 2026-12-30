"""RP2 contract tests. Every path and product response is disposable and invented.

The runner test interface is run(argv, *, execute, checkout_state, fingerprint),
returning exit_code, shared and private receipt mappings. execute accepts an
argv, env, timeout and observe callback and returns (exit, stdout, stderr). The guard is exercised
directly via allocate_run, allocate_backup and guard_backup. guard_backup raises
Refused with a reason code. probe_target is the scoped filesystem probe seam.
These Python seams leave the planned CLI unchanged.
"""

import builtins
from copy import deepcopy
import errno
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest


CANDIDATE = "1" * 40
FINGERPRINT = "2" * 64
MARKER = ".cognia-rp2-owner"
MANIFEST = "cognia-backup.json"
NOTE = "An invented turnstone rests here.\n".encode("utf-8")
SENTINEL = b"invented pre-existing content\n"


def runner(monkeypatch, expected):
    path = Path(__file__).with_name("reduced_drive_check.py")
    try:
        path.stat()
    except FileNotFoundError:
        raise AssertionError(f"expected {expected}; got UNIMPLEMENTED") from None
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, path.stem, module)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    spec.loader.exec_module(module)
    return module


def forbidden(*args, **kwargs):
    pytest.fail("unexpected real process launch or write", pytrace=False)


def write_json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def inventory(root):
    return {
        path.relative_to(root).as_posix(): None if path.is_dir() else path.read_bytes()
        for path in root.rglob("*")
    }


@pytest.fixture
def layout(tmp_path):
    target, local, repo, kb, install, evidence = (
        tmp_path / name for name in (
            "mounted parent", "local parent", "checkout", "KB area/invented KB", "install", "evidence"
        )
    )
    for parent in (target, local, repo, kb, install, evidence):
        parent.mkdir(parents=True)
    for parent in (target, local, kb, repo):
        (parent / "keep.txt").write_bytes(SENTINEL)
    occupied, outside = target / "occupied", target / "outside-empty"
    occupied.mkdir()
    (occupied / "keep.txt").write_bytes(SENTINEL)
    outside.mkdir()
    protected = [
        {"kind": kind, "path": str(path)}
        for kind, path in (("repository", repo), ("knowledge_base", kb),
                           ("install", install), ("evidence", evidence))
    ]
    venv = install / "venv"
    exe = venv / "Scripts" / "cognia.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"invented launcher; never executed")
    runtime = install / "python.exe"
    runtime.write_bytes(b"invented runtime; never executed")
    policy = evidence / "policy.json"
    write_json(policy, {"approved_target_parent": str(target),
                        "approved_local_parent": str(local), "protected_roots": protected})
    receipt = evidence / "install-receipt.json"
    install_facts = {"status": "pass", "minor": "3.13", "candidate": CANDIDATE,
                     "venv": str(venv), "fingerprint": FINGERPRINT, "readme_launcher": True,
                     "version": "Python 3.13.0", "runtime": str(runtime)}
    write_json(receipt, install_facts)
    return SimpleNamespace(root=tmp_path, target=target, local=local, repo=repo, kb=kb,
                           occupied=occupied, outside=outside, protected=protected,
                           exe=exe, venv=venv, runtime=runtime, policy=policy, receipt=receipt,
                           install_facts=install_facts, before=(inventory(target), inventory(local)))


def run(tool, layout, execute, *, target=None, local=None, candidate=CANDIDATE,
        checkout_overrides=None, measured_fingerprint=FINGERPRINT, use_git=False):
    def checkout_state(repo):
        assert Path(repo) == layout.repo
        return {"top": str(layout.repo), "head": CANDIDATE, "tracked": ""} | (checkout_overrides or {})

    def fingerprint(venv):
        assert Path(venv) == layout.venv
        return measured_fingerprint

    return tool.run(
        ["--repo", str(layout.repo), "--candidate", candidate,
         "--install-receipt", str(layout.receipt), "--local-parent", str(layout.local if local is None else local),
         "--target-parent", str(layout.target if target is None else target),
         "--private-policy", str(layout.policy)],
        execute=execute, checkout_state=tool.checkout if use_git else checkout_state,
        fingerprint=fingerprint,
    )


def receipt(result, status, exit_code, cleanup):
    assert result["shared"]["status"] == status
    assert result["exit_code"] == exit_code
    assert result["shared"]["cleanup_verified"] is cleanup
    assert result["shared"]["candidate"] == CANDIDATE
    assert result["shared"]["tool_revision"]


def clean(layout):
    assert layout.target.is_dir() and layout.local.is_dir()
    assert (inventory(layout.target), inventory(layout.local)) == layout.before


def watch_paths(patch, paths, *, no_reads=False):
    """Block transient mutations too, which an after-the-fact inventory misses."""
    def under(value):
        if not isinstance(value, (str, bytes, os.PathLike)):
            return False
        path = Path(os.fsdecode(value))
        return any(path == root or root in path.parents for root in paths)

    def block(owner, name, applies):
        original = getattr(owner, name)

        def guarded(*args, **kwargs):
            assert not applies(args, kwargs), f"unexpected {name} on planted path"
            return original(*args, **kwargs)

        patch.setattr(owner, name, guarded)

    for name in ("mkdir", "rmdir", "unlink", "remove", "chmod"):
        block(os, name, lambda args, kwargs: under(args[0] if args else kwargs["path"]))
    for name in ("rename", "replace"):
        block(os, name, lambda args, kwargs: any(under(path) for path in (
            args[:2] if args else (kwargs["src"], kwargs["dst"])
        )))
    block(os, "open", lambda args, kwargs: under(args[0]) and (
        no_reads or (args[1] if len(args) > 1 else kwargs["flags"]) != os.O_RDONLY
    ))
    block(Path, "open", lambda args, kwargs: under(args[0]) and (
        no_reads or any(flag in (args[1] if len(args) > 1 else kwargs.get("mode", "r"))
                        for flag in "wax+")
    ))
    block(builtins, "open", lambda args, kwargs: under(args[0]) and (
        no_reads or any(flag in (args[1] if len(args) > 1 else kwargs.get("mode", "r"))
                        for flag in "wax+")
    ))
    if no_reads:
        for name in ("lstat", "stat", "scandir", "listdir", "readlink"):
            block(os, name, lambda args, kwargs: under(args[0] if args else kwargs.get("path")))


def test_disposable_fixture_keeps_parents_and_sentinels_distinct(layout):
    roots = [layout.local, layout.target, *(Path(item["path"]) for item in layout.protected)]
    assert all(path.is_absolute() and path.is_relative_to(layout.root) for path in roots)
    assert all(not p.is_relative_to(q) for i, p in enumerate(roots)
               for j, q in enumerate(roots) if i != j)
    assert inventory(layout.occupied) == inventory(layout.repo) == inventory(layout.kb) == {
        "keep.txt": SENTINEL
    }
    assert layout.outside.is_dir() and inventory(layout.outside) == {}
    clean(layout)


def assert_install_refused(layout, monkeypatch, reason, **run_options):
    tool = runner(monkeypatch, f"{reason} before allocation")
    with monkeypatch.context() as patch:
        watch_paths(patch, (layout.target, layout.local))
        result = run(tool, layout, forbidden, **run_options)
    receipt(result, "FAIL", 1, True)
    assert result["shared"]["reason"] == reason
    assert result["shared"]["stage"] == "release_binding"
    assert result["shared"]["exits"] == {}
    clean(layout)


@pytest.mark.parametrize("field,value,reason,measured", [
    pytest.param("status", "fail", "INVALID_INSTALL_RECEIPT", FINGERPRINT, id="status"),
    pytest.param("candidate", "3" * 40, "INVALID_INSTALL_RECEIPT", FINGERPRINT, id="sha"),
    pytest.param("minor", "3.12", "INVALID_INSTALL_RECEIPT", FINGERPRINT, id="minor"),
    pytest.param("readme_launcher", False, "INVALID_INSTALL_RECEIPT", FINGERPRINT, id="launcher"),
    pytest.param("version", "Python 3.12.0", "INVALID_INSTALL_RECEIPT", FINGERPRINT, id="version"),
    # Match the simulated measurement to isolate the format guard from the comparison.
    pytest.param("fingerprint", "bad", "INVALID_INSTALL_RECEIPT", "bad", id="fingerprint-format"),
    pytest.param("fingerprint", "4" * 64, "INSTALL_FINGERPRINT_MISMATCH", FINGERPRINT, id="fingerprint"),
])
def test_refuses_invalid_install_binding_before_any_write(layout, monkeypatch, field, value, reason, measured):
    write_json(layout.receipt, layout.install_facts | {field: value})
    assert_install_refused(layout, monkeypatch, reason, measured_fingerprint=measured)


@pytest.mark.parametrize("field,value", [
    pytest.param("top", None, id="top"),
    pytest.param("head", "3" * 40, id="head"),
    pytest.param("tracked", " M invented.txt", id="tracked"),
])
def test_refuses_checkout_mismatch_before_any_write(layout, monkeypatch, field, value):
    if field == "top":
        value = str(layout.local)
    assert_install_refused(layout, monkeypatch, "CHECKOUT_MISMATCH", checkout_overrides={field: value})


@pytest.mark.parametrize("kind,path_field,reason", [
    pytest.param("repository", "repo", "RELEASE_PATH_UNAPPROVED", id="unapproved-repo"),
    pytest.param("evidence", "receipt", "RELEASE_PATH_UNAPPROVED", id="unapproved-receipt"),
    pytest.param("install", "venv", "INSTALL_PATH_UNAPPROVED", id="unapproved-venv"),
    pytest.param("knowledge_base", "repo", "RELEASE_KB", id="kb-repo"),
    pytest.param("knowledge_base", "receipt", "RELEASE_KB", id="kb-receipt"),
    pytest.param("knowledge_base", "venv", "RELEASE_KB", id="kb-venv"),
    pytest.param("knowledge_base", "runtime", "RELEASE_KB", id="kb-runtime"),
])
def test_refuses_install_binding_paths_before_any_write(layout, monkeypatch, kind, path_field, reason):
    policy = json.loads(layout.policy.read_text(encoding="utf-8"))
    if kind == "knowledge_base":
        policy["protected_roots"].append({"kind": kind, "path": str(getattr(layout, path_field))})
    elif kind == "evidence":
        layout.receipt = layout.root / "unapproved-receipt.json"
        write_json(layout.receipt, layout.install_facts)
    else:
        policy["protected_roots"] = [item for item in policy["protected_roots"] if item["kind"] != kind]
    write_json(layout.policy, policy)
    assert_install_refused(layout, monkeypatch, reason)


def test_cli_invalid_arguments_emit_shared_failure_receipt():
    script = Path(__file__).with_name("reduced_drive_check.py")
    result = subprocess.run([sys.executable, "-I", "-B", str(script)], capture_output=True, text=True, timeout=10)

    assert result.returncode == 1
    assert result.stderr == ""
    assert json.loads(result.stdout) == {
        "status": "FAIL",
        "stage": "release_binding",
        "reason": "INVALID_ARGUMENTS",
        "candidate": None,
        "tool_revision": hashlib.sha256(script.read_bytes()).hexdigest(),
        "exits": {},
        "cleanup_verified": True,
        "not_checked": ["unplugging", "replugging", "changing the drive letter", "NTFS behavior"],
        "outside_scope": ["physical media", "other filesystem behavior", "remote sync completion",
                          "sync durability", "offline access", "live KB on a synced volume"],
    }


@pytest.mark.parametrize("case,code", [
    ("nonempty", "TARGET_NOT_EMPTY"), ("outside-marker", "TARGET_OUTSIDE_MARKER"),
    ("repository", "TARGET_REPOSITORY"), ("real-kb", "TARGET_KB"),
], ids=["nonempty", "outside-marker", "repository", "real-kb"])
def test_refuses_unsafe_backup_target(layout, monkeypatch, case, code):
    tool = runner(monkeypatch, f"{code} and an untouched {case} guard target")
    owner = tool.allocate_run(layout.target)
    target = tool.allocate_backup(owner)
    if case == "nonempty":
        (target / "keep.txt").write_bytes(SENTINEL)
        candidates = [target]
    elif case == "real-kb":
        candidates = [layout.kb, layout.kb / "descendant", layout.kb.parent]
    else:
        candidates = [layout.outside if case == "outside-marker" else layout.repo]
    for candidate in candidates:
        watch = (layout.kb, candidate) if case == "real-kb" else (candidate,)
        before = inventory(candidate) if candidate in (target, layout.outside) else None
        with monkeypatch.context() as patch:
            watch_paths(patch, watch, no_reads=case in {"repository", "real-kb"})
            with pytest.raises(tool.Refused) as refused:
                tool.guard_backup(candidate, owner, layout.protected)
        assert refused.value.code == code
        if before is not None:
            assert candidate.is_dir() and inventory(candidate) == before


def reparse_metadata(patch, path):
    lstat = os.lstat

    def alias(candidate, *args, **kwargs):
        result = lstat(candidate, *args, **kwargs)
        planted = path() if callable(path) else path
        if not isinstance(candidate, (str, os.PathLike)) or Path(candidate) != planted:
            return result
        fields = {name: getattr(result, name) for name in dir(result) if name.startswith("st_")}
        fields["st_file_attributes"] = stat.FILE_ATTRIBUTE_REPARSE_POINT
        fields["st_reparse_tag"] = stat.IO_REPARSE_TAG_MOUNT_POINT
        return SimpleNamespace(**fields)

    patch.setattr(os, "lstat", alias)


@pytest.fixture
def git_path(layout, monkeypatch):
    (layout.repo / ".git" / "objects" / "info").mkdir(parents=True)
    git = layout.root / "invented git.exe"
    git.write_bytes(b"invented Git executable")
    monkeypatch.setattr("shutil.which", lambda name: str(git) if name == "git.exe" else None)
    return git


def test_checkout_admits_hard_linked_git(layout, git_path, monkeypatch):
    tool = runner(monkeypatch, "checkout with a hard-linked Git executable")
    os.link(git_path, git_path.with_name("other git.exe"))
    answers = iter((str(layout.repo), CANDIDATE, ""))

    def launch(argv, **kwargs):
        assert argv[0] == str(git_path)
        return 0, next(answers), ""

    monkeypatch.setattr(tool, "launch", launch)
    assert tool.checkout(layout.repo) == {"top": str(layout.repo), "head": CANDIDATE, "tracked": ""}


@pytest.mark.parametrize("entry", ["reparse", "directory"])
def test_git_unsafe_reason_identifies_role_without_path(layout, git_path, monkeypatch, entry):
    tool = runner(monkeypatch, "sanitized GIT_UNSAFE refusal")
    monkeypatch.setattr(tool, "launch", forbidden)
    if entry == "reparse":
        reparse_metadata(monkeypatch, git_path)
    else:
        git_path.unlink()
        git_path.mkdir()
    with monkeypatch.context() as patch:
        watch_paths(patch, (layout.target, layout.local))
        result = run(tool, layout, forbidden, use_git=True)
    receipt(result, "FAIL", 1, True)
    assert result["shared"]["stage"] == "release_binding"
    assert result["shared"]["reason"] == "GIT_UNSAFE"
    assert result["shared"]["exits"] == {}
    assert git_path.name not in json.dumps(result["shared"])
    clean(layout)


@pytest.mark.parametrize("field,reason", [("policy", "POLICY_UNSAFE"), ("receipt", "RECEIPT_UNSAFE")])
def test_refuses_hard_linked_admission_data(layout, monkeypatch, field, reason):
    tool = runner(monkeypatch, f"{reason} before allocation")
    path = getattr(layout, field)
    os.link(path, layout.root / f"other {path.name}")
    with monkeypatch.context() as patch:
        watch_paths(patch, (layout.target, layout.local))
        result = run(tool, layout, forbidden)
    receipt(result, "FAIL", 1, True)
    assert result["shared"]["stage"] == "release_binding"
    assert result["shared"]["reason"] == reason
    assert result["shared"]["exits"] == {}
    clean(layout)


@pytest.mark.parametrize("case,code,status,stage,candidate", [
    ("local-unapproved", "LOCAL_UNAPPROVED", "FAIL", "local_admission", CANDIDATE),
    ("target-overlaps-local", "TARGET_OVERLAPS_LOCAL", "NOT_RUN", "target_admission", CANDIDATE),
    ("invalid-candidate", "INVALID_CANDIDATE", "FAIL", "release_binding", "invalid"),
], ids=["local-unapproved", "target-overlaps-local", "invalid-candidate"])
def test_refuses_invalid_run_inputs_before_any_write(layout, monkeypatch, case, code, status, stage, candidate):
    tool = runner(monkeypatch, f"{code} before any writes")
    local, target = layout.local, layout.target
    if case == "local-unapproved":
        local = layout.local / "unapproved"
        local.mkdir()
    if case == "target-overlaps-local":
        target = layout.local / "nested mount"
        target.mkdir()
        policy = json.loads(layout.policy.read_bytes())
        write_json(layout.policy, policy | {"approved_target_parent": str(target)})
    before = inventory(layout.root)
    with monkeypatch.context() as patch:
        watch_paths(patch, (layout.root,))
        result = run(tool, layout, forbidden, local=local, target=target, candidate=candidate)
    assert result["shared"]["reason"] == code
    assert result["shared"]["stage"] == stage
    assert result["shared"]["status"] == status
    assert result["exit_code"] == (1 if status == "FAIL" else 2)
    assert result["shared"]["exits"] == {}
    assert result["shared"]["cleanup_verified"] is True
    assert inventory(layout.root) == before


@pytest.mark.parametrize("case", ["approved-parent", "proposed-local"])
def test_refuses_evidence_overlapping_local_before_any_write(layout, monkeypatch, case):
    tool = runner(monkeypatch, "EVIDENCE_OVERLAPS_LOCAL before any writes")
    local = layout.local
    if case == "approved-parent":
        layout.policy = local / "nested evidence" / "policy.json"
        layout.policy.parent.mkdir()
        policy = json.loads((layout.receipt.parent / "policy.json").read_bytes())
        policy["protected_roots"].append({"kind": "evidence", "path": str(layout.policy.parent)})
        write_json(layout.policy, policy)
        local = layout.root / "other local"
        local.mkdir()
    else:
        local = layout.policy.parent / "nested local"
        local.mkdir()
    before = inventory(layout.root)
    with monkeypatch.context() as patch:
        watch_paths(patch, (layout.root,))
        result = run(tool, layout, forbidden, local=local)
    receipt(result, "FAIL", 1, True)
    assert result["shared"]["reason"] == "EVIDENCE_OVERLAPS_LOCAL"
    assert result["shared"]["exits"] == {}
    assert inventory(layout.root) == before


@pytest.mark.parametrize("case", ["owned", "unowned", "missing-marker", "wrong-marker",
                                  "replaced", "traversal", "alias"])
def test_requires_new_empty_target_with_current_marker_and_identity(layout, monkeypatch, case):
    tool = runner(monkeypatch, f"owned target admission or boundary refusal for {case}")
    owner = tool.allocate_run(layout.target)
    if case == "unowned":
        [folder] = layout.target.glob("cognia-rp2-*")
        target = folder / "backup"
        target.mkdir()
        with pytest.raises(tool.Refused) as refused:
            tool.allocate_backup(owner)
        assert refused.value.code == "TARGET_ALREADY_EXISTS"
    else:
        target = tool.allocate_backup(owner)
    marker = target.parent / MARKER
    assert target.is_dir() and not list(target.iterdir())
    if case == "owned":
        tool.guard_backup(target, owner, layout.protected)
        return
    if case == "missing-marker":
        marker.unlink()
    if case == "wrong-marker":
        marker.write_bytes(b"invented wrong owner token")
    if case == "replaced":
        target.rename(target.with_name("original-identity"))
        target.mkdir()
    if case == "traversal":
        target = target.parent / ".." / target.parent.name / target.name
    with monkeypatch.context() as patch:
        if case == "alias":
            reparse_metadata(patch, target)
        with pytest.raises(tool.Refused) as refused:
            tool.guard_backup(target, owner, layout.protected)
    assert refused.value.code == {
        "unowned": "TARGET_NOT_OWNED",
        "missing-marker": "TARGET_UNVERIFIED",
        "wrong-marker": "MARKER_CHANGED",
        "replaced": "TARGET_NOT_OWNED",
        "traversal": "UNSAFE_PATH",
        "alias": "UNSAFE_ENTRY",
    }[case]


WORKFLOW = ("setup", "ingest", "search", "backup", "restore", "rebind", "search",
            "rebind", "search")
HIT = {
    "target": {"kind": "span", "id": "invented-span", "revision": 1},
    "anchors": [{"source": {"kind": "source", "id": "invented-source", "revision": 1},
                 "location": {"path": "notes.txt", "start": 12, "end": 21}}],
}


class Product:
    """Subprocess double with a real local file footprint for every stage."""

    def __init__(self, layout, fault=None):
        self.layout = layout
        self.fault = fault
        self.calls = []
        self.manifest_reads = []

    def observe_manifest(self, monkeypatch):
        original = Path.open

        def opened(path, mode="r", *args, **kwargs):
            handle = original(path, mode, *args, **kwargs)
            if path.name == MANIFEST and mode in {"r", "rb"}:
                self.manifest_reads.append((path, tuple(self.calls), handle))
            return handle

        monkeypatch.setattr(Path, "open", opened)

    def __call__(self, argv, *, env, timeout, observe=None):
        exe, group, command, *args = list(map(str, argv))
        assert (Path(exe), group) == (self.layout.exe, "kb")
        assert timeout > 0
        index = len(self.calls)
        assert command == WORKFLOW[index]
        self.calls.append(command)
        self.check_environment(env, index)
        if self.fault == "interrupt" and command == "ingest":
            raise KeyboardInterrupt
        data = self.backup(args, observe) if command == "backup" else getattr(self, command)(args, index)
        if (self.fault, command) in {("after-backup", "backup"), ("staged-backup-failure", "backup"),
                                     ("during-restore", "restore"),
                                     ("product-failure", "restore")}:
            return 17, "", f"invented product error at {self.backup_path}"
        return 0, json.dumps({"status": "OK", "error": None, "data": data}), ""

    def check_environment(self, env, index):
        [local_run] = self.layout.local.glob("cognia-rp2-*")
        for name in ("USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
            assert Path(env[name]).is_relative_to(local_run)
        assert "COGNIA_SERVICE_CONFIG" not in env
        assert env.get("COGNIA_NAMESPACE", "local") == "local"
        assert env.get("SYNTHETIC_INHERITED_SECRET") is None
        if index == 0:
            assert "COGNIA_HOME" not in env
            self.profile = {name: env[name] for name in (
                "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP"
            )}
            self.config = Path(env["LOCALAPPDATA"]) / "cognia" / "service.toml"
        else:
            assert {name: env[name] for name in self.profile} == self.profile
            selected = self.original if index <= 4 else self.restored
            if index >= 7:
                selected = self.moved if index == 8 else self.layout_from_selector(env)
            assert Path(env["COGNIA_HOME"]) == selected / "service"

    def layout_from_selector(self, env):
        self.moved = Path(env["COGNIA_HOME"]).parent
        assert self.moved != self.restored and self.moved.parent == self.restored.parent
        assert not self.restored.exists()
        assert self.moved.is_dir()
        return self.moved

    def write_config(self, root):
        self.config.parent.mkdir(parents=True, exist_ok=True)
        service, docs = map(str, (root / "service", root / "documents"))
        with self.config.open("a", encoding="utf-8") as file:
            file.write(f"[[evidence]]\nservice_root = {json.dumps(service)}\n"
                       f"import_roots = {{ documents = {json.dumps(docs)} }}\n")

    def setup(self, args, index):
        [path] = args
        self.original = Path(path)
        self.create_layout(self.original)
        self.write_config(self.original)
        return {"service_root": str(self.original / "service"),
                "documents": str(self.original / "documents")}

    def create_layout(self, root):
        [local_run] = self.layout.local.glob("cognia-rp2-*")
        assert root.parent == local_run and not root.exists()
        (root / "service").mkdir(parents=True)
        (root / "documents").mkdir()

    def ingest(self, args, index):
        assert args == ["--root-id", "documents"]
        assert (self.original / "documents" / "notes.txt").read_bytes() == NOTE
        return {"files": [{"path": "notes.txt", "status": "added"}], "counts": {"added": 1}}

    def search(self, args, index):
        assert args == ["turnstone"]
        hit = deepcopy(HIT)
        stage = {2: "original", 6: "restore", 8: "move"}[index]
        if self.fault == f"{stage}-source":
            hit["anchors"][0]["source"]["revision"] += 1
        if self.fault == f"{stage}-anchor":
            hit["anchors"][0]["location"]["end"] += 1
        if self.fault == "guard-before-backup" and stage == "original":
            [run_folder] = self.layout.target.glob("cognia-rp2-*")
            self.foreign = run_folder / "backup" / "keep.txt"
            self.foreign.write_bytes(SENTINEL)
        if stage == "move":
            self.assert_bound(self.moved)
            self.plant_cleanup_fault()
        if stage == "restore":
            self.assert_bound(self.restored)
        return {"hits": [hit]}

    def plant_cleanup_fault(self):
        if self.fault == "foreign-entry":
            self.foreign = self.backup_path.parent / "unattributed.txt"
            self.foreign.write_bytes(SENTINEL)
        if self.fault == "replaced-entry":
            self.backup_path.rename(self.layout.root / "retired-bundle")
            self.backup_path.mkdir()
            self.foreign = self.backup_path / "notes.txt"
            self.foreign.write_bytes(SENTINEL)

    def assert_bound(self, root):
        config = self.config.read_text(encoding="utf-8")
        assert json.dumps(str(root / "service")) in config
        assert json.dumps(str(root / "documents")) in config

    def backup(self, args, observe):
        [path] = args
        self.backup_path = Path(path)
        [target_run] = self.layout.target.glob("cognia-rp2-*")
        assert self.backup_path == target_run / "backup"
        assert (target_run / MARKER).is_file()
        assert self.backup_path.is_dir() and not list(self.backup_path.iterdir())
        output = self.backup_path
        if self.fault in {"staged-backup", "staged-backup-failure"}:
            output = target_run / (".kb-output-" + "1" * 32)
            output.mkdir()
        manifest = output / MANIFEST
        files = []
        if self.fault != "empty-manifest":
            (output / "notes.txt").write_bytes(NOTE)
            files = [{"path": "notes.txt", "size": len(NOTE)}]
        if self.fault == "malformed-manifest":
            manifest.write_bytes(b"{")
        else:
            write_json(manifest, {"files": files})
        if output != self.backup_path:
            if observe is not None:
                observe()
            self.backup_path.rmdir()
            output.rename(self.backup_path)
        if self.fault == "staged-backup-failure":
            leftover = target_run / (".kb-output-" + "2" * 32)
            leftover.mkdir()
            (leftover / "notes.txt").write_bytes(NOTE)
            if observe is not None:
                observe()
        if self.fault in {"alias-entry", "deletion-error"}:
            self.foreign = self.backup_path / "notes.txt"
        return {"backup": str(self.backup_path),
                "files": len(files) + (self.fault == "wrong-file-total"),
                "bytes": sum(row["size"] for row in files) + (self.fault == "wrong-byte-total")}

    def restore(self, args, index):
        source, destination = map(Path, args)
        assert source == self.backup_path
        assert any(path == source / MANIFEST and calls == WORKFLOW[:4] and handle.closed
                   for path, calls, handle in self.manifest_reads)
        self.restored = destination
        self.create_layout(destination)
        (destination / "documents" / "notes.txt").write_bytes(
            b"invented changed note" if self.fault == "restore-note" else NOTE
        )
        return {"service_root": str(destination / "service"),
                "import_roots": {"documents": str(destination / "documents")}}

    def rebind(self, args, index):
        root = self.moved if index == 7 else self.restored
        assert args == (["--from", str(self.restored / "service")] if index == 7 else [])
        assert (root / "documents" / "notes.txt").is_file()
        self.write_config(root)
        if self.fault == "move-note" and index == 7:
            (root / "documents" / "notes.txt").write_bytes(b"invented moved note change")
        return {"service_root": str(root / "service"), "rebound": True, "config_written": True}


@pytest.mark.parametrize("fault,last", [
    (None, 9), ("malformed-manifest", 4), ("empty-manifest", 4), ("wrong-file-total", 4),
    ("wrong-byte-total", 4), ("restore-source", 7), ("restore-anchor", 7),
    ("restore-note", 7), ("move-source", 9), ("move-anchor", 9), ("move-note", 9),
    ("guard-before-backup", 3), ("guard-at-launch", 3),
], ids=lambda value: "success" if value is None else str(value))
def test_backup_restore_and_move_preserve_note(layout, monkeypatch, fault, last):
    expected = "completed and cleaned backup/restore/move" if fault is None else f"FAIL for {fault}"
    tool = runner(monkeypatch, expected)
    monkeypatch.setenv("COGNIA_HOME", str(layout.kb))
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(layout.kb / "service.toml"))
    monkeypatch.setenv("COGNIA_NAMESPACE", "inherited")
    monkeypatch.setenv("SYNTHETIC_INHERITED_SECRET", "invented")
    product = Product(layout, fault)
    product.observe_manifest(monkeypatch)
    if fault == "guard-at-launch":
        check_observation = tool.check_observation

        def plant_after_observation(owner, found):
            check_observation(owner, found)
            backup = owner.folder / "backup"
            if owner.parent == layout.target and backup in found:
                # The earlier guard and the observer both saw an empty target.
                product.foreign = backup / "keep.txt"
                product.foreign.write_bytes(SENTINEL)

        monkeypatch.setattr(tool, "check_observation", plant_after_observation)
    result = run(tool, layout, product)
    if fault is None:
        receipt(result, "PASS", 0, True)
        assert tuple(product.calls) == WORKFLOW
        assert len(result["shared"]["exits"]) == len(WORKFLOW)
    else:
        assert (result["shared"]["status"], result["exit_code"]) == ("FAIL", 1)
        if fault == "restore-note":
            assert tuple(product.calls) in (WORKFLOW[:5], WORKFLOW[:6], WORKFLOW[:7])
        elif fault == "move-note":
            assert tuple(product.calls) in (WORKFLOW[:8], WORKFLOW[:9])
        else:
            assert tuple(product.calls) == WORKFLOW[:last]
    if fault in {"guard-before-backup", "guard-at-launch"}:
        assert result["shared"]["cleanup_verified"] is False
        assert product.foreign.read_bytes() == SENTINEL
        workflow = result["private"]["workflow_result"]
        expected_stage = "backup_guard" if fault == "guard-before-backup" else "backup"
        assert (workflow["stage"], workflow["reason"]) == (expected_stage, "TARGET_NOT_EMPTY")
    else:
        assert result["shared"]["cleanup_verified"] is True
        clean(layout)


@pytest.mark.parametrize("fault,last", [
    ("marker-write", 0), ("after-backup", 4), ("during-restore", 5), ("interrupt", 2),
])
def test_partial_stage_cleans_only_owned_paths(layout, monkeypatch, fault, last):
    tool = runner(monkeypatch, f"verified partial-failure teardown for {fault}")
    product = Product(layout, fault)
    product.observe_manifest(monkeypatch)
    marker_attempts = []
    if fault == "marker-write":
        def fail_marker(original):
            def opened(path, *args, **kwargs):
                if Path(path).name == MARKER:
                    marker_attempts.append(Path(path))
                    raise OSError(errno.EIO, "invented marker write failure")
                return original(path, *args, **kwargs)
            return opened

        monkeypatch.setattr(Path, "open", fail_marker(Path.open))
        monkeypatch.setattr(os, "open", fail_marker(os.open))
        monkeypatch.setattr(builtins, "open", fail_marker(builtins.open))
    result = run(tool, layout, product)
    receipt(result, "FAIL", 1, True)
    assert tuple(product.calls) == WORKFLOW[:last]
    if fault == "marker-write":
        assert marker_attempts
    if fault in {"after-backup", "during-restore"}:
        assert 17 in result["shared"]["exits"].values()
    clean(layout)


@pytest.mark.parametrize("fault", ["staged-backup", "staged-backup-failure"])
def test_observes_staged_backup_replacement_and_cleans_failed_leftover(layout, monkeypatch, fault):
    tool = runner(monkeypatch, "verified cleanup of an observed backup replacement and staging tree")
    product = Product(layout, fault)
    product.observe_manifest(monkeypatch)
    result = run(tool, layout, product)
    if fault == "staged-backup-failure":
        assert tuple(product.calls) == WORKFLOW[:4]
        assert result["shared"]["exits"]["backup"] == 17
        assert result["shared"]["reason"] == "PRODUCT_EXIT"
        receipt(result, "FAIL", 1, True)
    else:
        assert tuple(product.calls) == WORKFLOW
        receipt(result, "PASS", 0, True)
    clean(layout)


def test_admits_hard_linked_candidate_and_runtime(layout, monkeypatch):
    tool = runner(monkeypatch, "workflow with hard-linked installed executables")
    for path in (layout.exe, layout.runtime):
        os.link(path, path.with_name(f"other {path.name}"))
    product = Product(layout, None)
    product.observe_manifest(monkeypatch)
    result = run(tool, layout, product)
    receipt(result, "PASS", 0, True)
    assert tuple(product.calls) == WORKFLOW
    clean(layout)


def test_cleanup_preserves_entry_hard_linked_after_attribution(tmp_path, monkeypatch):
    tool = runner(monkeypatch, "cleanup refuses an attributed file after a hard link is added")
    owner = tool.allocate_run(tmp_path)
    entry = owner.folder / "owned.txt"
    tool.create_file(owner, entry, SENTINEL)
    other = tmp_path / "other.txt"
    os.link(entry, other)
    assert "UNSAFE_ENTRY" in tool.cleanup(owner, time.monotonic() + 10)
    assert entry.read_bytes() == other.read_bytes() == SENTINEL
    assert owner.marker.read_bytes() == owner.token


@pytest.mark.parametrize("fault", ["foreign-entry", "alias-entry", "replaced-entry", "deletion-error"])
def test_cleanup_refuses_unverified_entries_and_reports_failure(layout, monkeypatch, fault):
    tool = runner(monkeypatch, f"preservation and cleanup FAIL for {fault}")
    product = Product(layout, fault)
    product.observe_manifest(monkeypatch)
    attempts = []
    if fault == "deletion-error":
        def reject_deletion(original):
            def unlink(path, *args, **kwargs):
                if Path(path) == getattr(product, "foreign", None):
                    attempts.append(Path(path))
                    raise PermissionError(errno.EACCES, "invented permission denial")
                return original(path, *args, **kwargs)
            return unlink

        monkeypatch.setattr(os, "unlink", reject_deletion(os.unlink))
        monkeypatch.setattr(os, "remove", reject_deletion(os.remove))
    with monkeypatch.context() as patch:
        if fault == "alias-entry":
            # Introduce the alias only when the workflow has completed.
            reparse_metadata(patch, lambda: product.foreign if tuple(product.calls) == WORKFLOW else None)
        result = run(tool, layout, product)
    receipt(result, "FAIL", 1, False)
    assert tuple(product.calls) == WORKFLOW
    assert all(code == 0 for code in result["shared"]["exits"].values())
    assert product.foreign.read_bytes() == (NOTE if fault in {"alias-entry", "deletion-error"} else SENTINEL)
    private = json.dumps(result["private"], ensure_ascii=False).replace("\\\\", "\\")
    assert str(product.backup_path.parent) in private
    if fault == "deletion-error":
        assert 1 <= len(attempts) <= 2
    assert inventory(layout.local) == layout.before[1]
    assert (layout.target / "keep.txt").read_bytes() == SENTINEL
    assert inventory(layout.occupied) == {"keep.txt": SENTINEL}
    assert layout.outside.is_dir() and inventory(layout.outside) == {}


@pytest.mark.parametrize("case", ["missing", "unapproved", "probe-error", "product-failure"])
def test_drive_omission_and_failure_receipts(layout, monkeypatch, capsys, case):
    status = "FAIL" if case == "product-failure" else "NOT_RUN"
    tool = runner(monkeypatch, f"classified and sanitized {status} receipt for {case}")
    product = Product(layout, case)
    product.observe_manifest(monkeypatch)
    failure_text = "invented drive probe read-back failure"
    if case == "missing":
        missing = layout.root / "missing mount"
        policy = json.loads(layout.policy.read_bytes())
        write_json(layout.policy, policy | {"approved_target_parent": str(missing)})
        result = run(tool, layout, forbidden, target=missing)
        assert not missing.exists()
    elif case == "unapproved":
        result = run(tool, layout, forbidden, target=layout.outside)
    elif case == "probe-error":
        def failed_probe(*args, **kwargs):
            # Exercise the classification after both allocations have taken place.
            for parent in (layout.target, layout.local):
                [run_folder] = parent.glob("cognia-rp2-*")
                assert (run_folder / MARKER).is_file()
            raise OSError(errno.EIO, f"{failure_text} at {layout.target}")

        monkeypatch.setattr(tool, "probe_target", failed_probe)
        result = run(tool, layout, forbidden)
    else:
        result = run(tool, layout, product)
    receipt(result, status, 1 if status == "FAIL" else 2, True)
    shared = result["shared"]
    assert shared["stage"] and shared["reason"]
    if case == "product-failure":
        assert tuple(product.calls) == WORKFLOW[:5]
        assert 17 in shared["exits"].values()
        assert "invented product error" in str(result["private"])
    else:
        assert shared["exits"] == {}
        assert result["private"]["observation"]
        assert result["private"]["cleanup_verified"] is True
    if case == "probe-error":
        assert failure_text in str(result["private"])
    output = capsys.readouterr()
    for public in (json.dumps(shared, ensure_ascii=False), output.out, output.err):
        for path in (layout.root, layout.target, layout.local, layout.repo, layout.kb, layout.exe):
            assert not any(form.casefold() in public.casefold() for form in (
                str(path), path.as_posix(), json.dumps(str(path), ensure_ascii=False)[1:-1]
            ))
        assert failure_text not in public and "invented product error" not in public
    clean(layout)
