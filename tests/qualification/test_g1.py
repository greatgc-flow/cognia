"""G1 lean engine gate: import boundaries, freezes and dispositions, all data-driven (stdlib + pytest only)."""
from __future__ import annotations

import ast
import re
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Iterable

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "cognia"

SURFACES = {"web", "cli", "mcp"}
LOWER = {"storage", "retrieval", "compiler", "runtime", "system", "lab"}
LAYERS = {"domain", "contracts", "storage", "retrieval", "compiler", "runtime", "system", "lab",
          "application", "web", "cli", "mcp", "testing", "gather"}
D = {"sqlite3", "socket", "ssl", "http", "urllib", "subprocess", "httpx", "requests",
     "huggingface_hub", "fastapi", "starlette", "uvicorn", "mcp"}
W = {"sqlite3", "subprocess", "shutil", "socket", "ssl", "http", "urllib", "ctypes", "msvcrt",
     "winreg", "multiprocessing"}
CANON_READER = "cognia.retrieval.canon_snapshot"


@dataclass(frozen=True)
class Edge:
    src: str
    dst: str
    path: str
    line: int
    kind: str  # top | lazy | typing | dynamic


@dataclass(frozen=True)
class Exc:
    id: str
    src: str
    dst: str  # prefix
    kinds: frozenset
    status: str  # active | planned
    reason: str


@dataclass(frozen=True)
class Row:
    id: str
    subject: str
    status: str
    kind: str  # test | line
    enforced_by: tuple = ()
    waits_for: str = ""
    note: str = ""


EXCEPTIONS = (
    Exc("V-1", "cognia.cli.main", "cognia.testing.fakes", frozenset({"lazy"}), "active",
        "--fake offline mode; loaded only when args.fake (cli/main.py:41)"),
    Exc("V-2", "cognia.cli.main", "cognia.web.server", frozenset({"typing", "dynamic", "lazy"}), "active",
        "CLI launches the web server; lazy legacy dispatch (cli/main.py:16-35)"),
    Exc("V-3", "cognia.mcp.canon", "cognia.retrieval", frozenset({"top", "lazy"}), "planned",
        "canon MCP server reads the snapshot without the Facade (wave-1231 DESIGN 7.4)"),
    Exc("V-4", "cognia.cli.evidence", "cognia.mcp.stdio", frozenset({"top", "lazy"}), "active",
        "kb mcp launches the read-only stdio server (wave-1234 RCLI)"),
)

FROZEN_GLOBS = ("application/canonical*.py", "storage/review_staging.py", "compiler/knowledge_changes.py",
                "testing/signers.py", "storage/reindex*.py", "application/rehearsal*.py",
                "application/scale*.py")
UNREACHABLE = ("cognia.storage.shadow",)

_G = "tests/qualification/test_g1.py"
_CS = "tests/retrieval/test_canon_snapshot.py"
_CM = "tests/mcp/test_canon_server.py"
DISPOSITIONS = (
    Row("K5", "canonical write, review staging, signers stopped", "stopped", "test", (f"{_G}::test_g1_freezes",)),
    Row("I2a", "shadow rebuild stopped", "stopped", "test", (f"{_G}::test_g1_freezes",),
        note="tests/storage/test_shadow.py is kept as the module's own test"),
    Row("I2", "reindex cutover stopped", "stopped", "test", (f"{_G}::test_g1_freezes",)),
    Row("V1", "rehearsal stopped", "stopped", "test", (f"{_G}::test_g1_freezes",)),
    Row("V2", "scale stopped", "stopped", "test", (f"{_G}::test_g1_freezes",)),
    Row("D7", "audit atom checks stopped", "stopped", "line",
        note="DECISIONS.md:177; compiler/atoms.py stays live; not WP7 application/guard"),
    Row("CANON-W", "the canon reader writes nothing", "guard", "test",
        (f"{_CS}::test_s9_zero_writes", f"{_CS}::test_s9_fingerprint_detects_change", f"{_G}::test_g1_imports")),
    Row("CANON-W-MCP", "the canon MCP session writes only notes; single write site", "guard", "test",
        (f"{_CM}::test_m3_session_writes_only_notes", f"{_CM}::test_m2_single_write_site",
         f"{_CM}::test_m2_import_closure"), waits_for="1231-C"),
    Row("CANON-SYN", "a non-synthetic snapshot is refused with no switch", "guard", "test",
        (f"{_CS}::test_s12_not_synthetic", f"{_CS}::test_s12_no_switch", f"{_CM}::test_m10_not_synthetic"),
        waits_for="1231-C"),
    Row("CANON-IMP", "the reader imports no stopped, storage, SQL, process or network module", "guard", "test",
        (f"{_G}::test_g1_imports",)),
    Row("AGENT-RO", "the agent surface is read-only", "guard", "test",
        ("tests/mcp/test_stdio_readonly.py::test_mfx34_block",)),
    Row("READ-W", "evidence reads write nothing", "guard", "test",
        ("tests/application/test_evidence_read.py::test_u1_reads_write_nothing",
         "tests/application/test_installed_read.py::test_mfx33_u1_reads_agree_and_write_nothing")),
    Row("G-X", "the lead diff gate on 1231 branches", "guard", "line", note="lead diff gate, not a test"),
    Row("P-CATALOG", "HubCatalog fake/real", "port", "test",
        ("tests/application/test_lab_service.py::test_g1_card_keys_match_real",)),
    Row("P-ENGINE", "Engine fake/real", "port", "test",
        ("tests/application/test_fakes_truth.py::test_fake_estimate_equals_real",
         "tests/application/test_fakes_truth.py::test_fake_compat_matches_real")),
    Row("P-JOBS", "JobStore fake/real", "port", "test",
        ("tests/runtime/test_jobstore_contract.py::test_list_is_newest_first_and_limit_keeps_newest",
         "tests/runtime/test_jobstore_contract.py::test_submit_same_key_different_resources_conflicts"),
        note="PLANNED vs QUEUED, Z vs +00:00 and retry CONFLICT have no user effect (ANALYSIS 4)"),
    Row("P-REGISTRY", "ArtifactRegistry fake/real", "port", "test",
        ("tests/lab/artifacts/test_artifacts.py::test_registry_unregister_contract",
         "tests/lab/artifacts/test_artifacts.py::test_ui04_never_registers_partial_or_mismatched_bytes"),
        note="overwrite and CONFLICT are unreachable via LabService"),
    Row("P-OTHER", "Fetcher, CancelToken, HostProbe, EngineRegistry, CKS ports", "port", "line",
        note="no fake or shared logic; follow-ups: Planner (plan_download vs _Planner) and Installer "
             "(FakeInstaller.install vs _Installer.run) (ANALYSIS 4)"),
)


# ---- scanner (PHASE 1 STUBS: return nothing) -------------------------------------------------
def module_name(path: Path) -> str:
    parts = list(path.relative_to(SRC.parent).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def discover() -> dict:
    return {module_name(p): p for p in sorted(SRC.rglob("*.py"))}


def _is_typing_test(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING")


class _Visitor(ast.NodeVisitor):
    def __init__(self, module, path, modules, is_pkg):
        self.module, self.path, self.modules, self.is_pkg = module, path, modules, is_pkg
        self.in_func = False
        self.in_typing = False
        self.edges = []

    def _add(self, dst, line, kind=None):
        if kind is None:
            kind = "typing" if self.in_typing else "lazy" if self.in_func else "top"
        self.edges.append(Edge(self.module, dst, self.path, line, kind))

    def _func(self, node):
        old, self.in_func = self.in_func, True
        self.generic_visit(node)
        self.in_func = old

    visit_FunctionDef = visit_AsyncFunctionDef = visit_Lambda = _func

    def visit_If(self, node):
        self.visit(node.test)
        if _is_typing_test(node.test):
            old, self.in_typing = self.in_typing, True
            for n in node.body:
                self.visit(n)
            self.in_typing = old
        else:
            for n in node.body:
                self.visit(n)
        for n in node.orelse:
            self.visit(n)

    def visit_Import(self, node):
        for a in node.names:
            self._add(a.name, node.lineno)

    def visit_ImportFrom(self, node):
        if node.level:
            pkg = self.module if self.is_pkg else self.module.rsplit(".", 1)[0]
            parts = pkg.split(".")
            parts = parts[: len(parts) - (node.level - 1)]
            base = ".".join(parts + ([node.module] if node.module else []))
        else:
            base = node.module or ""
        for a in node.names:
            full = f"{base}.{a.name}"
            self._add(full if full in self.modules else base, node.lineno)

    def _dyn(self, node):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and node.value.startswith("cognia.") and node.value in self.modules):
            self._add(node.value, node.lineno, "dynamic")

    def visit_Call(self, node):
        f = node.func
        name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
        if name in ("import_module", "__import__") and node.args:
            self._dyn(node.args[0])
        self.generic_visit(node)

    def visit_Dict(self, node):
        for k in list(node.keys) + list(node.values):
            if k is not None:
                self._dyn(k)
        self.generic_visit(node)


def edges_of(module: str, source: str, path: str, modules: set) -> list:
    v = _Visitor(module, path, modules, Path(path).name == "__init__.py")
    v.visit(ast.parse(source))
    return v.edges


def _dotted(f) -> str:
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f"{_dotted(f.value)}.{f.attr}" if isinstance(f.value, (ast.Name, ast.Attribute)) else (
            _dotted(f.value.func) + "." + f.attr if isinstance(f.value, ast.Call) else f.attr)
    return "?"


def _writes_mode(mode) -> bool:
    if mode is None:
        return False
    if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
        return any(ch in mode.value for ch in "wax+")
    return True


def _mode_arg(call: ast.Call, pos: int):
    for kw in call.keywords:
        if kw.arg == "mode":
            return kw.value
    return call.args[pos] if len(call.args) > pos else None


_OS_WRITE = {"open", "remove", "unlink", "rename", "replace", "mkdir", "makedirs", "rmdir", "removedirs",
             "truncate", "write", "chmod", "symlink", "link", "utime"}
_ANY_WRITE = {"write_text", "write_bytes", "unlink", "rename", "mkdir", "rmdir", "touch",
              "chmod", "symlink_to", "hardlink_to"}


def _is_path_call(n) -> bool:
    return isinstance(n, ast.Call) and _dotted(n.func) in {"Path", "PurePath", "pathlib.Path", "pathlib.PurePath"}


def write_hits(module: str, source: str, path: str) -> list:
    if module != CANON_READER:
        return []
    tree = ast.parse(source)
    bound = {t.id for n in ast.walk(tree) if isinstance(n, ast.Assign) and _is_path_call(n.value)
             for t in n.targets if isinstance(t, ast.Name)}
    hits = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f, bad = n.func, False
        if isinstance(f, ast.Name) and f.id == "open":
            bad = _writes_mode(_mode_arg(n, 1))
        elif isinstance(f, ast.Attribute):
            recv = f.value
            if f.attr == "open" and isinstance(recv, ast.Name) and recv.id == "io":
                bad = _writes_mode(_mode_arg(n, 1))
            elif f.attr == "open" and not (isinstance(recv, ast.Name) and recv.id == "os"):
                bad = _writes_mode(_mode_arg(n, 0))
            elif isinstance(recv, ast.Name) and recv.id == "os":
                bad = f.attr in _OS_WRITE
            elif isinstance(recv, ast.Name) and recv.id in {"shutil", "tempfile"}:
                bad = True
            elif f.attr in _ANY_WRITE:
                bad = True
            elif f.attr == "replace":
                bad = _is_path_call(recv) or (isinstance(recv, ast.Name) and recv.id in bound)
        if bad:
            hits.append((n.lineno, n.col_offset,
                         f"{path}:{n.lineno} CS-1: {CANON_READER} writes via {_dotted(f)}"))
    return [h[2] for h in sorted(hits)]


def reader_errors(found) -> list:
    reader = found.get(CANON_READER) if isinstance(found, dict) else None
    if reader is None:
        return [f"CS-1: {CANON_READER} is missing, so its import and write checks cannot run"]
    return write_hits(CANON_READER, reader.read_text(encoding="utf-8"), reader.relative_to(ROOT).as_posix())


def _pkg(m: str) -> str:
    parts = m.split(".")
    return parts[1] if len(parts) > 1 else ""


def _rule(e: Edge):
    src_pkg = _pkg(e.src)
    is_cog = e.dst.startswith("cognia.")
    dst_pkg = _pkg(e.dst) if is_cog else ""
    ext = "" if is_cog else e.dst.split(".")[0]
    if src_pkg not in LAYERS:
        return "IB-0"
    if src_pkg == "contracts" and ((is_cog and dst_pkg != "contracts") or ext in D):
        return "IB-1"
    if src_pkg == "domain" and ((is_cog and dst_pkg not in {"contracts", "domain"}) or ext in D):
        return "IB-2"
    if e.src == CANON_READER and (is_cog or ext in W or (ext != "__future__" and ext not in sys.stdlib_module_names)):
        return "CS-1"
    if is_cog and ((dst_pkg in SURFACES and src_pkg not in SURFACES)
                   or (dst_pkg == "testing" and src_pkg != "testing")):
        return "IB-3"
    if src_pkg in SURFACES and is_cog and dst_pkg not in {"application", "contracts", src_pkg}:
        return "IB-4"
    if src_pkg in LOWER and is_cog and dst_pkg == "application":
        return "IB-5"
    return None


def _matches(x: Exc, e: Edge) -> bool:
    return e.src == x.src and (e.dst == x.dst or e.dst.startswith(x.dst + ".")) and e.kind in x.kinds


def violations(edges: Iterable[Edge], exceptions: Iterable[Exc]) -> list:
    exceptions, out, seen0 = list(exceptions), [], set()
    for e in edges:
        rule = _rule(e)
        if rule == "IB-0":
            if e.src in seen0:
                continue
            seen0.add(e.src)
        elif e.dst == "cognia" or e.dst == e.src:
            continue
        if rule is None or any(_matches(x, e) for x in exceptions):
            continue
        out.append(f"{e.path}:{e.line} {rule}: {e.src} imports {e.dst} ({e.kind})")
    return out


def stale(edges: Iterable[Edge], exceptions: Iterable[Exc]) -> list:
    edges = list(edges)
    return [f"stale exception {x.id}: no edge {x.src} -> {x.dst}" for x in exceptions
            if x.status == "active" and not any(_matches(x, e) for e in edges)]


def frozen_hits(paths: Iterable[str]) -> list:
    return [f"src/cognia/{p} FZ-1: path of a stopped work package exists"
            for p in paths if any(PurePosixPath(p).match(g) for g in FROZEN_GLOBS)]


def unreachable_hits(edges: Iterable[Edge]) -> list:
    return [f"{e.path}:{e.line} FZ-2: {e.src} imports {e.dst} ({e.kind})"
            for e in edges
            if any((e.dst == u or e.dst.startswith(u + ".")) and e.src != u and not e.src.startswith(u + ".")
                   for u in UNREACHABLE)]


def _test_names(path: Path) -> set:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {n.name for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")}


def disposition_errors(rows: Iterable[Row]) -> list:
    errs = []
    for r in rows:
        if r.kind == "line":
            if r.enforced_by or not r.note:
                errs.append(f"{r.id} DS-1: a line row needs no tests and a note")
            continue
        if not r.enforced_by:
            errs.append(f"{r.id} DS-1: a test row needs enforced_by")
        for ref in r.enforced_by:
            rel, _, name = ref.partition("::")
            name = re.sub(r"\[.*\]$", "", name)
            f = ROOT / rel
            exists = f.is_file()
            if exists and name in _test_names(f):
                continue
            if not exists and r.waits_for:
                continue
            errs.append(f"{rel}::{name} DS-1: {r.id} names a missing test")
    return errs


# ---- real checks ------------------------------------------------------------------------------
def _all_edges() -> tuple:
    found = discover()
    modules = set(found)
    edges = []
    for mod, p in found.items():
        if mod == "cognia":
            continue
        rel = p.relative_to(ROOT).as_posix()
        edges += edges_of(mod, p.read_text(encoding="utf-8"), rel, modules)
    return found, edges


def test_g1_imports():
    found, edges = _all_edges()
    bad = violations(edges, EXCEPTIONS)
    bad += [f"{p.relative_to(ROOT).as_posix()}:1 IB-0: {m} is in no known package"
            for m, p in found.items() if m != "cognia" and _pkg(m) not in LAYERS]
    bad += reader_errors(found)
    bad += [f"{e.path}:{e.line} IB-6: {e.src} imports {e.dst} ({e.kind})" for e in edges
            if _pkg(e.src) == "gather" and e.dst.startswith("cognia.") and _pkg(e.dst) != "gather"]
    assert bad == [], "\n".join(bad)


def test_g1_exceptions():
    _, edges = _all_edges()
    assert stale(edges, EXCEPTIONS) == []
    for e in EXCEPTIONS:
        assert e.reason and e.status in {"active", "planned"} and e.kinds, e.id


def test_g1_freezes():
    paths = [p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py")]
    _, edges = _all_edges()
    bad = frozen_hits(paths) + unreachable_hits(edges)
    assert bad == [], "\n".join(bad)


def test_g1_dispositions():
    ids = [r.id for r in DISPOSITIONS]
    assert len(ids) == len(set(ids))
    errs = disposition_errors(DISPOSITIONS)
    assert errs == [], "\n".join(errs)


# ---- negative controls ------------------------------------------------------------------------
MODS = {"cognia.storage.backup", "cognia.storage.shadow", "cognia.storage", "cognia.web.app",
        "cognia.application.redact", "cognia.application", "cognia.testing.fakes", "cognia.testing",
        "cognia.cli.main", "cognia.newpkg.x"}


def _viol(module: str, source: str) -> list:
    pkg = module.split(".")[1]
    path = f"src/cognia/{pkg}/_nc.py"
    return violations(edges_of(module, source, path, MODS | {module}), EXCEPTIONS)


def _has(out, *needles):
    return any(all(n in line for n in needles) for line in out)


def _nc15():
    out = []
    out += _viol("cognia.web._nc", 'import logging\nlogging.getLogger("cognia")')
    out += _viol("cognia.web._nc", 'import logging\nlogging.getLogger("cognia.storage")')
    out += _viol("cognia.web._nc", 'X = "cognia.storage.backup"')
    out += _viol("cognia.cli._nc", "from cognia.application import redact")
    assert out == [], out
    return _viol("cognia.storage._nc", "if TYPE_CHECKING:\n    pass\nelse:\n    import cognia.web.app")


_W20 = 'def f(p):\n    open(p, "w")\n    Path(p).write_text("x")'
_W23 = ('def f(p, s, x):\n    "a.b".replace(".", "/")\n    s.replace("x", "y")\n    open(p, "rb")\n'
        '    Path(p).read_bytes()\n    print(x, file=sys.stderr)')
_R = "src/cognia/retrieval/_nc.py"
_E12 = Edge("cognia.application._nc", "cognia.storage.shadow", "src/cognia/application/_nc.py", 1, "dynamic")

NC = [
    ("nc1_domain_sqlite", lambda: _viol("cognia.domain._nc", "import sqlite3"),
     lambda o: o == ["src/cognia/domain/_nc.py:1 IB-2: cognia.domain._nc imports sqlite3 (top)"]),
    ("nc2_lazy", lambda: _viol("cognia.contracts._nc", "def f():\n    from cognia.storage import x"),
     lambda o: _has(o, "IB-1", "(lazy)")),
    ("nc3_typing", lambda: _viol("cognia.storage._nc", "if TYPE_CHECKING:\n    from cognia.web.app import A"),
     lambda o: _has(o, "IB-3", "(typing)")),
    ("nc4_dynamic", lambda: _viol("cognia.web._nc", '_D = {"b": "cognia.storage.backup"}'),
     lambda o: _has(o, "IB-4", "(dynamic)")),
    ("nc5_from_pkg", lambda: _viol("cognia.mcp._nc", "from cognia.storage import backup"),
     lambda o: _has(o, "IB-4", "cognia.storage.backup")),
    ("nc6_relative", lambda: _viol("cognia.web._nc", "from ..storage import backup"),
     lambda o: _has(o, "IB-4", "cognia.storage.backup")),
    ("nc7_unmapped", lambda: _viol("cognia.newpkg.x", "import cognia.newpkg.x"),
     lambda o: _has(o, "IB-0")),
    ("nc8_canon_reader", lambda: _viol(CANON_READER, "import subprocess"), lambda o: _has(o, "CS-1")),
    ("nc9_stale_exception",
     lambda: stale([], (Exc("V-9", "cognia.x", "cognia.y", frozenset({"top"}), "active", "r"),)),
     lambda o: _has(o, "V-9")),
    ("nc10_kind_mismatch", lambda: _viol("cognia.cli.main", "from cognia.testing import fakes"),
     lambda o: _has(o, "IB-3", "(top)")),
    ("nc11_frozen_path",
     lambda: frozen_hits(["application/lab_service.py", "application/canonical.py"]),
     lambda o: _has(o, "FZ-1", "application/canonical.py")),
    ("nc12_shadow_importer", lambda: unreachable_hits([_E12]), lambda o: _has(o, "FZ-2")),
    ("nc13_missing_test",
     lambda: disposition_errors((Row("X", "s", "a", "test", ("tests/x.py::test_missing",)),)),
     lambda o: _has(o, "DS-1", "test_missing")),
    ("nc15_clean", _nc15, lambda o: len(o) == 1 and _has(o, "(top)")),
    ("nc16_waits_for_file_exists",
     lambda: disposition_errors((Row("X", "s", "a", "test", (f"{_G}::test_g1_renamed",), waits_for="1231-C"),)),
     lambda o: _has(o, "DS-1", "missing test")),
    ("nc17_waits_for_pending",
     lambda: disposition_errors((Row("X", "s", "a", "test",
                                     ("tests/qualification/_absent_nc.py::test_x",), waits_for="LANE"),)),
     lambda o: o == []),
    ("nc18_lower_imports_application",
     lambda: _viol("cognia.lab._nc", "from cognia.application.redact import redact"),
     lambda o: _has(o, "IB-5", "(top)", "cognia.application.redact")),
    ("nc19_import_module", lambda: _viol("cognia.web._nc", 'import_module("cognia.storage.backup")'),
     lambda o: _has(o, "IB-4", "(dynamic)")),
    ("nc20_canon_write", lambda: write_hits(CANON_READER, _W20, _R),
     lambda o: len(o) == 2 and ":2 " in o[0] and ":3 " in o[1] and all("CS-1" in x for x in o)),
    ("nc21_canon_cognia_import", lambda: _viol(CANON_READER, "from cognia.storage import backup"),
     lambda o: _has(o, "CS-1", "cognia.storage.backup")),
    ("nc22_canon_non_stdlib", lambda: _viol(CANON_READER, "import numpy"), lambda o: _has(o, "CS-1")),
    ("nc23_canon_clean", lambda: write_hits(CANON_READER, _W23, _R), lambda o: o == []),
    ("nc24_reader_missing", lambda: reader_errors({"cognia.storage": Path(__file__)}),
     lambda o: len(o) == 1 and "CS-1" in o[0]),
    ("nc25_canon_more_writes",
     lambda: write_hits(CANON_READER, "def f(p):\n    tempfile.mkstemp()\n    os.chmod(p, 1)\n    p.symlink_to(p)", _R),
     lambda o: len(o) == 3 and all("CS-1" in x for x in o)),
]


@pytest.mark.parametrize("run,check", [pytest.param(r, c, id=i) for i, r, c in NC])
def test_g1_negative_controls(run, check):
    out = run()
    assert check(out), out
