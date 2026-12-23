"""L6: requires-python admits only the versions that work."""

import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FILES = ("pyproject.toml", "uv.lock")


def _bounds(name):
    data = tomllib.loads((ROOT / name).read_text(encoding="utf-8"))
    value = data["project"]["requires-python"] if name == "pyproject.toml" else data["requires-python"]
    return {part.replace(" ", "") for part in value.split(",")}


@pytest.mark.parametrize("name", FILES)
def test_python_below_3_15_only(name):
    assert "<3.15" in _bounds(name)


@pytest.mark.parametrize("name", FILES)
def test_python_lower_bound_stays_3_12(name):
    assert ">=3.12" in _bounds(name)
