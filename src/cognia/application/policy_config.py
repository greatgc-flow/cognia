"""Load the operator settings consumed by review, Wiki, guard, and admission."""

import os
import tomllib
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import cast

from cognia.compiler.wiki import DEFAULT_WIKI_COOLDOWN_SECONDS
from cognia.domain.review import DEFAULT_APPROVAL_TTL_MAX_SECONDS


class PolicyConfigError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class PolicyConfig:
    approval_ttl_max_seconds: int = DEFAULT_APPROVAL_TTL_MAX_SECONDS
    wiki_cooldown_seconds: int = DEFAULT_WIKI_COOLDOWN_SECONDS


@dataclass(frozen=True)
class SloConfig:
    query_fanout_cap: int = 8
    query_hard_deadline_ms: int = 5000
    disk_free_floor_bytes: int = 20 * 1024**3


@dataclass(frozen=True)
class RuntimePolicySloConfig:
    policy: PolicyConfig = PolicyConfig()
    slo: SloConfig = SloConfig()


_DEFAULTS = RuntimePolicySloConfig()
_MAX_SECONDS = timedelta.max.days * 86_400 + timedelta.max.seconds
_SETTINGS = {
    "policy": {
        "approval_ttl_max_seconds": (int, _DEFAULTS.policy.approval_ttl_max_seconds, 1, _MAX_SECONDS),
        "wiki_cooldown_seconds": (int, _DEFAULTS.policy.wiki_cooldown_seconds, 0, _MAX_SECONDS),
    },
    "slo": {
        "query_fanout_cap": (int, _DEFAULTS.slo.query_fanout_cap, 1, 128),
        "query_hard_deadline_ms": (int, _DEFAULTS.slo.query_hard_deadline_ms, 1, _MAX_SECONDS * 1000),
        "disk_free_floor_bytes": (int, _DEFAULTS.slo.disk_free_floor_bytes, 0, None),
    },
}


def _reject_unknown(values: dict, allowed, prefix: str = "") -> None:
    unknown = values.keys() - allowed
    if unknown:
        raise PolicyConfigError("UNKNOWN_CONFIG_KEY", prefix + min(unknown))


def validate_setting(table: str, key: str, value: object) -> int:
    """Validate a configured value or a direct consumer override."""
    kind, _, minimum, maximum = _SETTINGS[table][key]
    if type(value) is not kind:
        raise PolicyConfigError("INVALID_CONFIG_TYPE", f"{table}.{key}")
    number = cast(int, value)
    if number < minimum or (maximum is not None and number > maximum):
        raise PolicyConfigError("OUT_OF_RANGE", f"{table}.{key}")
    return number


def _read_table(document: dict, table: str) -> dict[str, int]:
    values = document.get(table, {})
    if not isinstance(values, dict):
        raise PolicyConfigError("INVALID_CONFIG_TYPE", table)
    settings = _SETTINGS[table]
    _reject_unknown(values, settings.keys(), table + ".")
    return {
        key: validate_setting(table, key, values.get(key, default))
        for key, (_, default, _, _) in settings.items()
    }


def service_config_path() -> Path | None:
    """Resolve the operator's service.toml path."""
    override = os.environ.get("COGNIA_SERVICE_CONFIG")
    if override is not None:
        return Path(override) if override else None
    local_app_data = os.environ.get("LOCALAPPDATA")
    return Path(local_app_data) / "cognia" / "service.toml" if local_app_data else None


def load_policy_slo_config(path: Path | None = None) -> RuntimePolicySloConfig:
    source = path if path is not None else service_config_path()
    if source is None:
        return _DEFAULTS
    try:
        with source.open("rb") as stream:
            document = tomllib.load(stream)
    except FileNotFoundError:
        return _DEFAULTS
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        raise PolicyConfigError("INVALID_CONFIG_SYNTAX", "Invalid service TOML") from None
    _reject_unknown(document, {"evidence", *_SETTINGS})
    return RuntimePolicySloConfig(
        policy=PolicyConfig(**_read_table(document, "policy")),
        slo=SloConfig(**_read_table(document, "slo")),
    )
