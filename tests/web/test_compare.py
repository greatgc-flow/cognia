"""D2 comparison oracles using static source and the D1 test app."""

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from cognia.contracts.lab import RunSpec
from cognia.web.app import STATIC_DIR
from tests.web.conftest import Api, ORIGIN


_PREFIX = "/api/compare"
_COMPARE_HTML = STATIC_DIR / "compare.html"
_COMPARE_JS = STATIC_DIR / "compare.js"
_CONTROL_ORDER = ["dataset", "split", "mapping", "start", "cancel"]
_HTML_SINK = re.compile(
    r"""\b(?:innerHTML|outerHTML|insertAdjacentHTML)\b|"""
    r"""\bdocument\s*(?:(?:\?\.|\.)\s*write\b|\[\s*['"]write['"]\s*\])"""
)


@dataclass
class _Label:
    target: str | None
    text: str = ""


@dataclass
class _Control:
    tag: str
    attrs: dict[str, str | None]
    label: _Label | None
    text: str = ""


class _CompareMarkup(HTMLParser):
    def __init__(self, source: Path) -> None:
        super().__init__()
        self.controls: list[_Control] = []
        self.labels: list[_Label] = []
        self._label: _Label | None = None
        self._button: _Control | None = None
        self._value_container: str | None = None
        self.feed(source.read_text(encoding="utf-8"))
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "label":
            self._label = _Label(attributes.get("for"))
            self.labels.append(self._label)
        if tag not in {"input", "select", "textarea", "button"} or attributes.get("type") == "hidden":
            return
        control = _Control(tag, attributes, self._label)
        self.controls.append(control)
        if tag == "button":
            self._button = control
        if tag in {"select", "textarea"}:
            self._value_container = tag

    def handle_endtag(self, tag: str) -> None:
        if tag == "label":
            self._label = None
        if tag == "button":
            self._button = None
        if tag == self._value_container:
            self._value_container = None

    def handle_data(self, data: str) -> None:
        if self._label is not None and self._value_container is None:
            self._label.text += data
        if self._button is not None:
            self._button.text += data

    def unlabeled_controls(self) -> list[str]:
        labeled_ids = {label.target for label in self.labels if label.target and label.text.strip()}
        return [
            control.attrs.get("id") or control.tag
            for control in self.controls
            if control.attrs.get("id") not in labeled_ids
            and not (control.label and control.label.target is None and control.label.text.strip())
            and not (control.attrs.get("aria-label") or "").strip()
            and not control.text.strip()
        ]


@dataclass
class _Runs:
    starts: list[str] = field(default_factory=list)
    reads: list[str] = field(default_factory=list)
    cancels: list[str] = field(default_factory=list)
    receipts: dict[str, dict] = field(default_factory=dict)

    def preview(self, body: dict) -> dict:
        return {"columns": ["query"], "rows": [{"query": "one"}]}

    def start(self, spec: dict) -> dict:
        digest = RunSpec.model_validate(spec).spec_digest
        job_id = f"run-{len(self.starts) + 1}"
        self.starts.append(digest)
        receipt = {"job_id": job_id, "state": "RUNNING", "spec_digest": digest, "seq": 1}
        self.receipts[job_id] = receipt
        return receipt.copy()

    def status(self, job_id: str) -> dict:
        self.reads.append(job_id)
        if job_id not in self.receipts:
            raise ValueError("NOT_FOUND")
        return self.receipts[job_id].copy()

    def cancel(self, job_id: str) -> dict:
        if job_id not in self.receipts:
            raise ValueError("NOT_FOUND")
        self.cancels.append(job_id)
        receipt = self.receipts[job_id]
        receipt.update(state="CANCEL_REQUESTED", seq=receipt["seq"] + 1)
        return receipt.copy()


def _mount_compare(api: Api) -> _Runs:
    # Keep the import local so the missing router fails each API test independently.
    from cognia.web.compare import build_compare_router

    runs = _Runs()
    api.client.app.include_router(build_compare_router(runs.preview, runs.start, runs.status, runs.cancel))
    return runs


def _sample_spec() -> dict:
    return {
        "task": "retrieval",
        "profiles": ["test-embedding"],
        "dataset": {
            "repo": {"kind": "dataset", "repo_id": "org/data", "commit": "a" * 40},
            "config": None,
            "split": "test",
            "seed": 7,
            "row_ids": ["row-1"],
            "field_map": {"query": "query"},
        },
        "prompt_version": "retrieval-v1",
        "seed": 7,
        "max_output_tokens": 32,
        "evaluator": "recall",
        "network_policy": "offline",
    }


def _start_body() -> dict:
    return {"mode": "basic", "spec": _sample_spec()}


def test_ui09_keyboard_static() -> None:
    markup = _CompareMarkup(_COMPARE_HTML)
    ordered = [
        control.attrs["id"]
        for control in markup.controls
        if control.attrs.get("id") in _CONTROL_ORDER and control.attrs.get("tabindex", "0") == "0"
    ]
    assert ordered == _CONTROL_ORDER


def test_ui09_labels() -> None:
    markup = _CompareMarkup(_COMPARE_HTML)
    assert (bool(markup.controls), markup.unlabeled_controls()) == (True, [])


def test_ui13_sinks() -> None:
    assert _HTML_SINK.findall(_COMPARE_JS.read_text(encoding="utf-8")) == []


def test_ui13_csrf(api: Api) -> None:
    runs = _mount_compare(api)
    missing = api.client.post(f"{_PREFIX}/start", json=_start_body(), headers={"Origin": ORIGIN})
    invalid = api.client.post(
        f"{_PREFIX}/start", json=_start_body(), headers={**api.h, "X-CSRF-Token": "invalid"},
    )
    assert (
        (missing.status_code, missing.json().get("error", {}).get("code")),
        (invalid.status_code, invalid.json().get("error", {}).get("code")),
        len(runs.starts),
    ) == ((403, "CSRF"), (403, "CSRF"), 0)


def test_ui09_modes(api: Api) -> None:
    runs = _mount_compare(api)
    basic = _start_body()
    advanced = {
        "mode": "advanced",
        "spec": {**basic["spec"], "contract": "lab/1", "budget_seconds": None, "comparison_axis": None},
    }
    responses = [api.post(f"{_PREFIX}/start", body) for body in (basic, advanced)]
    expected_digest = RunSpec.model_validate(basic["spec"]).spec_digest
    assert (
        [response.status_code for response in responses],
        [response.json().get("spec_digest") for response in responses],
        runs.starts,
    ) == ([200, 200], [expected_digest, expected_digest], [expected_digest, expected_digest])


def test_ui13_reconnect(api: Api) -> None:
    runs = _mount_compare(api)
    start = api.post(f"{_PREFIX}/start", _start_body())
    receipt = start.json()
    job_id = receipt["job_id"]
    status_path = f"{_PREFIX}/status/{job_id}"
    initial = api.get(status_path)
    resumed = api.boot().get(status_path)
    assert (
        start.status_code,
        [(response.status_code, response.json()) for response in (initial, resumed)],
        runs.reads,
        len(runs.starts),
    ) == (200, [(200, receipt), (200, receipt)], [job_id, job_id], 1)


def test_ui09_stop(api: Api) -> None:
    runs = _mount_compare(api)
    started = api.post(f"{_PREFIX}/start", _start_body()).json()
    job_id = started["job_id"]
    markup = _CompareMarkup(_COMPARE_HTML)
    actions = [
        control.tag
        for control in markup.controls
        if "cancel" in (control.attrs.get("id"), control.attrs.get("data-action"))
    ]
    stopped = api.post(f"{_PREFIX}/cancel", {"job_id": job_id})
    assert (
        started["state"], actions, stopped.status_code, stopped.json().get("state"), runs.cancels,
    ) == ("RUNNING", ["button"], 200, "CANCEL_REQUESTED", [job_id])


def test_ui09_shape(api: Api) -> None:
    runs = _mount_compare(api)
    response = api.post(f"{_PREFIX}/start", {"mode": "basic", "spec": []})
    assert (response.status_code, response.json().get("error", {}).get("code"), runs.starts) == (
        400, "BAD_REQUEST", [],
    )
