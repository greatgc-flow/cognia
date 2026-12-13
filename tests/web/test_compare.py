"""D2 comparison oracles using static source and the D1 test app."""

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

import pytest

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
        self.preview_regions: list[tuple[str, str | None, str | None, bool]] = []
        self._label: _Label | None = None
        self._button: _Control | None = None
        self._value_container: str | None = None
        self.feed(source.read_text(encoding="utf-8"))
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if attributes.get("id") == "preview-rows":
            self.preview_regions.append(
                (tag, attributes.get("role"), attributes.get("tabindex"), bool(attributes.get("aria-label")))
            )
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
    previews: list[dict] = field(default_factory=list)
    starts: list[str] = field(default_factory=list)
    reads: list[str] = field(default_factory=list)
    cancels: list[str] = field(default_factory=list)
    receipts: dict[str, dict] = field(default_factory=dict)

    def preview(self, body: dict) -> dict:
        self.previews.append(body)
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
        self.cancels.append(job_id)
        if job_id not in self.receipts:
            raise ValueError("NOT_FOUND")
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


def _preview_body() -> dict:
    return {"repo": {"kind": "dataset", "repo_id": "org/data"}, "split": "test"}


def _mutation_body(route: str) -> dict:
    return {
        "preview": _preview_body(),
        "start": _start_body(),
        "cancel": {"job_id": "run-1"},
    }[route]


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


def test_ui09_keyboard_preview_region() -> None:
    assert _CompareMarkup(_COMPARE_HTML).preview_regions == [("pre", "region", "0", True)]


def test_ui13_sinks() -> None:
    assert _HTML_SINK.findall(_COMPARE_JS.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("route", ["preview", "start", "cancel"])
def test_ui13_csrf(api: Api, route: str) -> None:
    runs = _mount_compare(api)
    path = f"{_PREFIX}/{route}"
    body = _mutation_body(route)
    missing = api.client.post(path, json=body, headers={"Origin": ORIGIN})
    invalid = api.client.post(
        path, json=body, headers={**api.h, "X-CSRF-Token": "invalid"},
    )
    assert (
        (missing.status_code, missing.json().get("error", {}).get("code")),
        (invalid.status_code, invalid.json().get("error", {}).get("code")),
        (runs.previews, runs.starts, runs.cancels),
    ) == ((403, "CSRF"), (403, "CSRF"), ([], [], []))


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


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"repo": {"kind": "model", "repo_id": "org/data"}}, id="model-repo"),
        pytest.param({"seed": 0}, id="seed-only"),
        pytest.param({"field_map": {"query": "text"}}, id="field-map-only"),
    ],
)
def test_ui09_preview_bad_request(api: Api, fields: dict) -> None:
    runs = _mount_compare(api)
    response = api.post(f"{_PREFIX}/preview", {**_preview_body(), **fields})
    assert (response.status_code, response.json().get("error", {}).get("code"), runs.previews) == (
        400, "BAD_REQUEST", [],
    )


@pytest.mark.parametrize("route", ["preview", "start", "cancel"])
def test_ui09_extra_field_rejected(api: Api, route: str) -> None:
    runs = _mount_compare(api)
    response = api.post(f"{_PREFIX}/{route}", {**_mutation_body(route), "unexpected": True})
    assert (
        response.status_code, response.json().get("error", {}).get("code"), runs.previews, runs.starts, runs.cancels,
    ) == (400, "BAD_REQUEST", [], [], [])


def test_ui09_preview_callback_defaults(api: Api) -> None:
    runs = _mount_compare(api)
    expected = {
        "repo": {"kind": "dataset", "repo_id": "org/data", "revision": "main"},
        "split": "test",
        "config": None,
        "seed": None,
        "field_map": None,
    }
    responses = [api.post(f"{_PREFIX}/preview", body) for body in (_preview_body(), expected)]
    assert ([response.status_code for response in responses], runs.previews) == ([200, 200], [expected, expected])


@pytest.mark.parametrize(
    ("seed", "field_map"),
    [
        pytest.param(-1, {"query": "text"}, id="negative-seed"),
        pytest.param(2**31, {"query": "text"}, id="oversized-seed"),
        pytest.param(0, {str(index): "text" for index in range(65)}, id="too-many-mappings"),
        pytest.param(0, {"": "text"}, id="empty-key"),
        pytest.param(0, {"k" * 129: "text"}, id="long-key"),
        pytest.param(0, {"query": ""}, id="empty-value"),
        pytest.param(0, {"query": "v" * 129}, id="long-value"),
    ],
)
def test_ui09_preview_bounds_rejected(api: Api, seed: int, field_map: dict[str, str]) -> None:
    runs = _mount_compare(api)
    response = api.post(f"{_PREFIX}/preview", {**_preview_body(), "seed": seed, "field_map": field_map})
    assert (response.status_code, response.json().get("error", {}).get("code"), runs.previews) == (
        400, "BAD_REQUEST", [],
    )


@pytest.mark.parametrize("seed", [0, 2**31 - 1])
def test_ui09_preview_bounds_accepted(api: Api, seed: int) -> None:
    runs = _mount_compare(api)
    field_map = {"q": "v", **{f"{index:03}" + "k" * 125: "v" * 128 for index in range(63)}}
    response = api.post(f"{_PREFIX}/preview", {**_preview_body(), "seed": seed, "field_map": field_map})
    assert (response.status_code, [(body["seed"], body["field_map"]) for body in runs.previews]) == (
        200, [(seed, field_map)],
    )


@pytest.mark.parametrize("job_id", ["r", "r" * 200], ids=["minimum-id", "maximum-id"])
def test_ui13_reconnect_not_found(api: Api, job_id: str) -> None:
    runs = _mount_compare(api)
    response = api.get(f"{_PREFIX}/status/{job_id}")
    assert (response.status_code, response.json().get("error", {}).get("code"), runs.reads) == (
        404, "NOT_FOUND", [job_id],
    )


def test_ui13_reconnect_status_id_too_long(api: Api) -> None:
    runs = _mount_compare(api)
    response = api.get(f"{_PREFIX}/status/{'r' * 201}")
    assert (response.status_code, response.json().get("error", {}).get("code"), runs.reads) == (
        400, "BAD_REQUEST", [],
    )
