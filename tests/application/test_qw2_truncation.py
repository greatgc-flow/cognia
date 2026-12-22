"""T-D2 / T-D3: an extraction cut at the token limit is not a PASS."""
import json
from types import SimpleNamespace

import pytest

from cognia.application import qw2_compare
from cognia.contracts.lab import GenerateEvent


class _Engine:
    def __init__(self, text, **done):
        self.text, self.done = text, done

    def generate(self, model, messages, params, cancel):
        yield GenerateEvent(seq=0, type="delta", text=self.text)
        yield GenerateEvent(seq=1, type="done", **self.done)


def _run(engine):
    arm = SimpleNamespace(profile=SimpleNamespace(profile_id="llm-extract"), pins={})
    evaluate = qw2_compare._evaluate(arm, {"c1": "ACME Corp signed."})
    result, payload = evaluate(engine, object(), "c1", object())
    return result, json.loads(payload)


def test_length_finish_is_fail_truncated_and_output_is_kept():
    result, output = _run(_Engine("ACM", finish_reason="length"))
    assert result.status == "FAIL"
    assert result.reason.startswith("TRUNCATED")
    assert result.reason.split(":")[0] == "TRUNCATED"  # _snapshot derives error.code by this split
    assert output == {"extraction": "ACM", "finish_reason": "length"}


def test_stop_finish_is_pass_and_output_records_it():
    result, output = _run(_Engine("ACME", finish_reason="stop"))
    assert result.status == "PASS"
    assert output == {"extraction": "ACME", "finish_reason": "stop"}


def test_no_finish_reason_keeps_old_pass_rule_without_the_key():
    result, output = _run(_Engine("ACME"))
    assert result.status == "PASS"
    assert output == {"extraction": "ACME"}


@pytest.mark.parametrize("text", ["", "..."])
def test_unusable_output_is_still_an_error_even_with_stop(text):
    with pytest.raises(Exception):
        _run(_Engine(text, finish_reason="stop"))
