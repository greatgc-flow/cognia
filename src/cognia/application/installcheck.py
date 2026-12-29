"""Offline checks used by future installation admission."""

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Protocol
import sqlite3

from cognia.application import ingest, schema_refusal
from cognia.application.install_lock import check_offline_lock
from cognia.contracts import cks
from cognia.contracts.ports import CaptureContext, NotFound
from cognia.storage import migrations


class _SQLiteConnection(Protocol):
    def execute(self, statement: str) -> object: ...

    def close(self) -> None: ...


def probe_fts5(
    connection_factory: Callable[[str], _SQLiteConnection] = sqlite3.connect,
) -> dict[str, object]:
    """Report whether this SQLite build can create an FTS5 virtual table."""
    connection = connection_factory(":memory:")
    try:
        connection.execute("CREATE VIRTUAL TABLE probe USING fts5(content)")
    except sqlite3.OperationalError as error:
        if "no such module: fts5" not in str(error).lower():
            raise
        return {
            "available": False,
            "reason": "SQLite was built without the FTS5 module. Use a Python runtime whose SQLite is built with FTS5 enabled.",
        }
    else:
        return {"available": True, "reason": None}
    finally:
        connection.close()


@dataclass(frozen=True)
class StartupAdmission:
    admitted: bool
    checks: dict[str, dict[str, object]]
    reasons: tuple[str, ...]


def check_startup_admission(
    *,
    ctx: CaptureContext,
    root_id: str,
    import_root: Path,
    authority_db: Path | None = None,
    connection_factory: Callable[[str], _SQLiteConnection] = sqlite3.connect,
    qualifier: Callable[..., object] | None = None,
    contracts_factory: Callable[[], object] = cks.Contracts,
    allow_pending: bool = True,
    migration_connection: Callable[[Path], sqlite3.Connection] | None = None,
    lock_path: Path | None = None,
    profile_check: Callable[[], Mapping[str, object] | bool] | None = None,
) -> StartupAdmission:
    """Run read-only startup checks, including closure for an optional trusted lock path."""
    checks: dict[str, dict[str, object]] = {}
    reasons: list[str] = []

    try:
        fts = probe_fts5(connection_factory)
        checks["fts5"] = fts
        if not fts["available"]:
            reasons.append("fts5 unavailable")
    except sqlite3.OperationalError as error:
        if "no such module: fts5" not in str(error).lower():
            raise
        checks["fts5"] = {"available": False, "reason": "SQLite FTS5 is unavailable."}
        reasons.append("fts5 unavailable")

    qualify = qualifier or ingest.qualify_import_root
    try:
        qualified_root, _reader = qualify(ctx, root_id, import_root)
        marker = qualified_root.joinpath(".cognia-root").read_bytes()
        if marker != b"registered":
            raise ValueError("Invalid import root marker.")
        checks["root"] = {"available": True, "reason": None}
    except (NotFound, ValueError, OSError):
        checks["root"] = {"available": False, "reason": "Import root is not qualified."}
        reasons.append("import root unavailable")

    if authority_db is None:
        checks["migrations"] = {"available": True, "pending": (), "version": None, "reason": None}
    elif not authority_db.exists():
        checks["migrations"] = {"available": False, "pending": (), "version": None, "reason": "Authority database is missing."}
        reasons.append("authority database unavailable")
    else:
        opener = migration_connection or _open_read_only
        try:
            with closing(opener(authority_db)) as connection:
                version, pending = migrations.inspect_migrations(connection, migrations.MIGRATIONS)
        except (sqlite3.DatabaseError, OSError):
            checks["migrations"] = {
                "available": False, "version": None, "pending": (),
                "reason": "Authority database could not be read.",
            }
            reasons.append("authority database unavailable")
        except ValueError as error:
            reason = str(error)
            if isinstance(error, migrations.SchemaNewer):
                reason = schema_refusal.message(kb=False)
            elif reason not in {"SCHEMA_DRIFT", "SCHEMA_GAP"}:
                raise
            checks["migrations"] = {"available": False, "version": None, "pending": (), "reason": reason}
            reasons.append(reason)
        else:
            available = allow_pending or not pending
            checks["migrations"] = {
                "available": available, "version": version, "pending": pending,
                "reason": None if available else "Pending migrations are not allowed.",
            }
            if not available:
                reasons.append("pending migrations")
    try:
        contracts = contracts_factory()
        names = contracts.schema_names()
        for name in names:
            contracts.schema(name)
        checks["schemas"] = {"available": True, "count": len(names), "reason": None}
    except cks.ContractIntegrityError:
        checks["schemas"] = {"available": False, "count": 0, "reason": "Contract integrity check failed."}
        reasons.append("contract schemas unavailable")

    admitted = all(bool(checks[name]["available"]) for name in ("fts5", "root", "migrations", "schemas"))
    if lock_path is not None:
        try:
            report = check_offline_lock(lock_path)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            available = False
            reason = "Offline lock could not be read or is invalid."
            checks["lock"] = {"available": available, "reason": reason}
        else:
            available = not (report.missing or report.no_wheel)
            reason = None if available else "Offline lock is missing required packages or compatible wheels."
            checks["lock"] = {
                "available": available,
                "missing": report.missing,
                "no_wheel": report.no_wheel,
                "reason": reason,
            }
        if reason is not None:
            reasons.append(reason)
        admitted = admitted and available

    if profile_check is not None:
        try:
            profile = profile_check()
            if profile is True:
                profile_result: dict[str, object] = {"available": True, "reason": None}
            elif isinstance(profile, Mapping) and profile.get("available") is True:
                profile_result = {"available": True, "reason": None}
                profile_id = profile.get("profile_id")
                if isinstance(profile_id, str):
                    profile_result["profile_id"] = profile_id
            else:
                raise ValueError
        except Exception:
            checks["profile"] = {"available": False, "reason": "Profile check failed."}
            reasons.append("profile unavailable")
            admitted = False
        else:
            checks["profile"] = profile_result

    return StartupAdmission(admitted, checks, tuple(reasons))


def _open_read_only(path: Path) -> sqlite3.Connection:
    uri = f"file:{path.resolve().as_posix()}?mode=ro"
    return sqlite3.connect(uri, uri=True)
