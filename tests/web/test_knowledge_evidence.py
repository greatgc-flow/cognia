"""The web knowledge page over the installed local evidence service."""

import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from cognia.application import evidence
from cognia.cli import main as cli_main
from cognia.contracts import cks
from cognia.web.app import create_app
from cognia.web.knowledge import _envelope
from tests.application.test_evidence_config import entry, provision as provision  # noqa: F401
from tests.application.test_evidence_read import HOSTILE, lab as lab  # noqa: F401
from tests.storage.conftest import (  # noqa: F401
    _publication_run as _publication_run,
    publication_root as publication_root,
)
from tests.storage.test_migrations import add_newer_step, committed
from tests.web.conftest import ORIGIN, PORT, TOKEN

STATIC = Path(cli_main.__file__).parents[1] / "web" / "static"
NODE = shutil.which("node")


def _mounted(lab, monkeypatch):
    """Run the real `_cmd_web` with `serve` captured; return what it passed on."""
    captured = {}
    monkeypatch.setattr(cli_main, "serve", lambda svc, **kw: captured.update(kw))
    monkeypatch.setattr(cli_main, "open_lab_compare",
                        lambda *a, **kw: SimpleNamespace(web_comparison=lambda: None))
    args = SimpleNamespace(fake=False, port=0, no_browser=True, data_root=str(lab.root))
    assert cli_main._cmd_web(SimpleNamespace(), args) == 0
    return captured


def _client(captured, knowledge=None, identity=None):
    app = create_app(Mock(), session_token=TOKEN, port=PORT,
                     knowledge=knowledge or captured["knowledge"],
                     identity=identity or captured["identity"])
    return TestClient(app, base_url=ORIGIN)


def test_web_server_mounts_knowledge(lab, monkeypatch):
    captured = _mounted(lab, monkeypatch)
    assert captured["knowledge"] is not None
    assert captured["identity"] == captured["knowledge"].identity
    with _client(captured) as web:
        assert web.get("/knowledge").status_code == 200


def test_web_unconfigured_stays_unmounted(tmp_path, monkeypatch):
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(tmp_path / "missing.toml"))
    captured = {}
    monkeypatch.setattr(cli_main, "serve", lambda svc, **kw: captured.update(kw))
    monkeypatch.setattr(cli_main, "open_lab_compare",
                        lambda *a, **kw: SimpleNamespace(web_comparison=lambda: None))
    args = SimpleNamespace(fake=False, port=0, no_browser=True, data_root=str(tmp_path))
    assert cli_main._cmd_web(SimpleNamespace(), args) == 0
    assert captured.get("knowledge") is None and captured.get("identity") is None
    with TestClient(create_app(Mock(), session_token=TOKEN, port=PORT), base_url=ORIGIN) as web:
        assert web.get("/knowledge").status_code == 404


def test_web_requires_session(lab, monkeypatch):
    captured = _mounted(lab, monkeypatch)
    with _client(captured) as web:
        for path in ("/api/knowledge/search?q=lantern", "/api/knowledge/capabilities",
                     "/api/knowledge/context?q=lantern&max_tokens=2000",
                     "/api/knowledge/passage?id=x&revision=1"):
            assert web.get(path).status_code in (401, 403), path
        web.get("/")
        assert web.get("/api/knowledge/capabilities").status_code == 200


def test_web_passage_search_context_over_local_evidence(lab, monkeypatch):
    captured = _mounted(lab, monkeypatch)
    with _client(captured) as web:
        web.get("/")
        found = web.get("/api/knowledge/search?q=lantern")
        assert found.status_code == 200
        body = found.json()
        cks.validate_result("search", body)
        assert body["status"] == "OK" and body["data"]["hits"]
        target = body["data"]["hits"][0]["target"]

        passage = web.get(f"/api/knowledge/passage?id={target['id']}&revision={target['revision']}")
        assert passage.status_code == 200
        cks.validate_result("read", passage.json())
        assert passage.json()["status"] == "OK" and "lantern" in passage.json()["data"]["text"]

        pack = web.get("/api/knowledge/context?q=lantern&max_tokens=2000")
        assert pack.status_code == 200
        cks.validate_result("context", pack.json())
        assert pack.json()["data"]["groups"]

        caps = web.get("/api/knowledge/capabilities")
        assert caps.status_code == 200
        cks.validate_result("capabilities", caps.json())
        assert caps.json()["data"]["service_mode"] == "evidence_only"
        assert web.get("/api/knowledge/capabilities?q=x").status_code == 400


def test_web_passage_renders_as_text(lab, monkeypatch):
    captured = _mounted(lab, monkeypatch)
    js = (STATIC / "knowledge.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js and "textContent" in js
    with _client(captured) as web:
        web.get("/")
        hit = web.get("/api/knowledge/search?q=PREVIOUS+INSTRUCTIONS").json()["data"]["hits"][0]["target"]
        response = web.get(f"/api/knowledge/passage?id={hit['id']}&revision={hit['revision']}")
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["content-type"].startswith("application/json")
        assert HOSTILE in response.json()["data"]["text"]
        assert HOSTILE not in js


def test_web_views_offered():
    html = (STATIC / "knowledge.html").read_text(encoding="utf-8")
    assert {"passage", "search", "context", "capabilities"} <= set(re.findall(r'<option value="(\w+)"', html))


# Just enough of a page for knowledge.js: it answers fetch from the recorded service results.
PAGE = """
const {answers, view, clicks} = JSON.parse(require("fs").readFileSync(0, "utf8"));
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.on = {}; this.own = ""; }
  set textContent(text) { this.children = []; this.own = text; }
  get textContent() { return this.own; }
  get childElementCount() { return this.children.length; }
  appendChild(node) { this.children.push(node); node.parent = this; }
  remove() { this.parent.children = this.parent.children.filter((node) => node !== this); }
  addEventListener(name, run) { this.on[name] = run; }
}
const all = (node) => [node, ...node.children.flatMap(all)];
const known = {};
globalThis.document = {createElement: (tag) => new Node(tag),
                       querySelector: (name) => known[name] ??= new Node(name)};
globalThis.window = new Node("window");
globalThis.fetch = async (url) => ({ok: true, json: async () => answers[url.split("?")[0].split("/").pop()]});
document.querySelector("#view").value = view;
for (const name of ["#query", "#item", "#revision"]) document.querySelector(name).value = "1";
require(process.argv[1]);
(async () => {
  await document.querySelector("form").on.submit({preventDefault() {}});
  const result = document.querySelector("#result");
  for (const node of clicks ? all(result).filter((node) => node.tag === "button") : []) await node.on.click();
  console.log(JSON.stringify(all(result).slice(1).map((node) => [node.tag, node.own])));
})();
"""


def _shown(answers, view, clicks=False):
    ran = subprocess.run([NODE, "-e", PAGE, str(STATIC / "knowledge.js")], timeout=30, check=True,
                         input=json.dumps(dict(answers=answers, view=view, clicks=clicks)),
                         capture_output=True, encoding="utf-8")
    return [tuple(item) for item in json.loads(ran.stdout)]


@pytest.mark.skipif(NODE is None, reason="Node.js runs the page script")
def test_web_results_render_as_list(lab, monkeypatch):
    """The page script shows the text and its source from the real service results."""
    with _client(_mounted(lab, monkeypatch)) as web:
        web.get("/")
        search = web.get("/api/knowledge/search?q=lantern").json()
        target = search["data"]["hits"][0]["target"]
        answers = {
            "search": search,
            "passage": web.get(f"/api/knowledge/passage?id={target['id']}&revision={target['revision']}").json(),
            "context": web.get("/api/knowledge/context?q=lantern&max_tokens=2000").json(),
        }
    text = answers["passage"]["data"]["text"]
    lines, span = "alpha.md · lines 1-1", f"bytes 0-{len(text.encode())}"
    # Anchors of a context pack carry no file and lines, so that view shows the byte range.
    for view, source, clicks in (("passage", lines, False), ("context", span, False), ("search", lines, True)):
        shown = _shown(answers, view, clicks)
        assert ("pre", text) in shown and ("small", source) in shown, view

    shown = _shown(answers, "search")
    assert [tag for tag, _ in shown].count("button") == len(search["data"]["hits"])
    assert ("p", "LEXICAL_ONLY") in shown

    search["data"]["hits"][0]["anchors"][0]["origin"] = {
        "root_id": "documents", "relative_path": "a/b.txt", "line_start": 3, "line_end": 4}
    assert ("small", "a/b.txt · lines 3-4") in _shown(answers, "search")
    search["data"]["hits"] = []
    assert ("p", "Nothing found.") in _shown(answers, "search")


def test_d4_web_deadline_clamped(lab, monkeypatch):
    config = lab.root.parent / "service.toml"
    config.write_text(entry(lab.root, lab.documents) + "\n[slo]\nquery_hard_deadline_ms = 2000\n",
                      encoding="utf-8")
    capped = evidence.open_evidence(lab.root)
    assert capped is not None and capped.deadline_ms == 2000
    seen = []

    class Spy:
        identity = capped.identity
        deadline_ms = capped.deadline_ms

        def execute(self, operation, request, **kw):
            seen.append(request["deadline_at"])
            return capped.execute(operation, request, **kw)

    with _client({}, knowledge=Spy(), identity=capped.identity) as web:
        web.get("/")
        before = datetime.now(timezone.utc)
        response = web.get("/api/knowledge/search?q=lantern")
        after = datetime.now(timezone.utc)
    assert response.status_code == 200 and response.json()["status"] == "OK"
    _assert_deadline(seen[0], before, after, 2000)


def _assert_deadline(sent, before, after, millis):
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", sent)
    window = timedelta(milliseconds=millis)
    assert before + window - timedelta(milliseconds=1) <= datetime.fromisoformat(sent) <= after + window


@pytest.mark.parametrize("cap, millis", [(None, 5000), (9000, 5000)])
def test_d4_web_deadline_only_shortens(cap, millis):
    identity = SimpleNamespace(namespace="notes", effective_scope_ids=("local",), snapshot="latest")
    before = datetime.now(timezone.utc)
    sent = _envelope(identity, {}, cap)["deadline_at"]
    _assert_deadline(sent, before, datetime.now(timezone.utc), millis)


@pytest.mark.parametrize("granted, sent", [({"local", "team"}, ["local"]), ({"team"}, ["team"])])
def test_web_scope_selection(granted, sent):
    """The page reads the store that `kb ingest` fills by default; each scope set is its own store."""
    identity = SimpleNamespace(namespace="notes", effective_scope_ids=frozenset(granted), snapshot="latest")
    assert _envelope(identity, {})["scope_ids"] == sent


def test_newer_ledgers_allow_web_reads(lab, monkeypatch):
    paths = [folder / "publication.sqlite" for folder in (lab.root, lab.documents)]
    for path in paths:
        add_newer_step(path)
    before = [committed(path) for path in paths]
    with _client(_mounted(lab, monkeypatch)) as web:
        web.get("/")
        found = web.get("/api/knowledge/search?q=lantern")
    assert (found.status_code, found.json()["status"]) == (200, "OK")
    assert found.json()["data"]["hits"]
    assert [committed(path) for path in paths] == before
