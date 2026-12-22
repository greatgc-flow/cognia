"""Live test: the real multilingual-e5-small from a local pin (manual, CPU, offline).

Set COGNIA_LIVE_DATA_ROOT to the data root that holds the pin; without it the test skips.
"""

import json
import math
import os
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.live

CALIBRATION = Path(__file__).with_name("semantic_calibration.json")


def _root() -> Path:
    raw = os.environ.get("COGNIA_LIVE_DATA_ROOT")
    if not raw:
        pytest.skip("COGNIA_LIVE_DATA_ROOT is not set")
    root = Path(raw)
    if not (root / "qw2" / "pins" / "e5-small.json").is_file():
        pytest.skip("the e5-small pin is absent")
    return root


def _cos(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))


def test_real_e5_small():
    from cognia.application.semantic_model import open_embedder
    from cognia.retrieval.semantic import DEFAULT_FLOOR, SemanticSettings

    root = _root()
    data = json.loads(CALIBRATION.read_text(encoding="utf-8"))
    settings = SemanticSettings("e5-small", DEFAULT_FLOOR)

    def build():
        embedder = open_embedder(settings, root)
        scores = {}
        for key in ("paraphrase", "unrelated"):
            scores[key] = []
            for left, right in data[key]:
                a = embedder.embed_query(left)
                b = embedder.embed_passages([right])[0]
                scores[key].append(_cos(a, b))
        return embedder, scores

    start = time.perf_counter()
    embedder, first = build()
    elapsed = time.perf_counter() - start
    other, second = build()
    other.close()

    assert embedder.dimension == 384
    vec = embedder.embed_query("sample")
    embedder.close()
    assert len(vec) == 384
    assert abs(math.sqrt(sum(x * x for x in vec)) - 1) < 1e-3

    count = sum(len(data[k]) for k in data) * 2
    print(f"throughput: {count / elapsed:.1f} texts/s")
    for key in first:
        ordered = sorted(first[key])
        print(f"{key}: min={ordered[0]:.3f} median={ordered[len(ordered) // 2]:.3f} max={ordered[-1]:.3f}")

    # per invented triple (paraphrase pair i against unrelated pair i): paraphrase scores higher
    for para, unrel in zip(first["paraphrase"], first["unrelated"]):
        assert para > unrel

    def ranks(scores):
        merged = scores["paraphrase"] + scores["unrelated"]
        return sorted(range(len(merged)), key=lambda i: (-merged[i], i))

    assert ranks(first) == ranks(second)
