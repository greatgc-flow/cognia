"""GGUFVAR: the engine-missing texts name the repair command."""
import pytest

from cognia.application.models import PlanSelection
from cognia.contracts import lab as c
from cognia.testing.fakes import FakeHostProbe, build_fake_service

TINY = "acme/tiny-gguf"


def test_engine_missing_text_names_install(tmp_path):
    svc = build_fake_service(tmp_path, host=FakeHostProbe(engines={"llama.cpp": "missing"}), engine_version=None)
    engine_check = next(check for check in svc.doctor().checks if check.id == "engine")
    assert not engine_check.ok
    plan = svc.plan(TINY, PlanSelection())
    with pytest.raises(c.LabError) as exc:
        svc.install(plan, plan.plan_digest, "k")
    assert exc.value.info.code == "ENGINE_MISSING"
    for text in (engine_check.action, exc.value.info.action):
        assert text is not None
        assert "missing or damaged" in text and "--install-runtime" in text
