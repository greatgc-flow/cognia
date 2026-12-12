import hashlib
import json
from pathlib import Path

DIR = Path(__file__).resolve().parents[2] / "fixtures" / "synthetic_cks"
CATS = {"extraction", "condition", "exception", "contradiction", "duplicate", "abstention"}


def load():
    return [json.loads(x) for x in (DIR / "examples.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]


def test_ui09_synthetic_cks_twenty_examples_all_categories():
    rows = load()
    assert len(rows) == 20
    assert len({r["id"] for r in rows}) == 20
    assert {r["category"] for r in rows} == CATS
    for r in rows:
        assert r["synthetic_starter"] is True
        assert r["source_text"].strip() and isinstance(r["expected"], dict) and r["expected"]
        assert r["language"] in {"ko", "en", "mixed"}
    assert {r["language"] for r in rows} >= {"ko", "en"}


def test_ui21_manifest_sha256_matches_file():
    m = json.loads((DIR / "MANIFEST.json").read_text(encoding="utf-8"))
    assert m["files"]["examples.jsonl"]["sha256"] == hashlib.sha256((DIR / "examples.jsonl").read_bytes()).hexdigest()
    assert m["synthetic_starter"] is True and m["count"] == 20
