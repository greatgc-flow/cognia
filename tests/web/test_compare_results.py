"""The comparison page shows what each model answered (RQ-C1, C2, C3, C6, D2 page part)."""

import json

from cognia.contracts.lab import CaseResult
from tests.web.test_compare_live import _ARM_IDS, evidence_body, ranking_row
from tests.web.test_qw2_controls import _drive


_ARMS = ("lexical", "e5-small", "e5-large", "llm-extract")


def _scenario(data, body):
    return "const data = " + json.dumps(data) + ";\n" + body


def _real_row(case_id, arm, output, **fields):
    result = CaseResult(
        case_id=case_id, profile_id=arm, status=fields.pop("status", "PASS"),
        output_ref=None if output is None else f"{arm}/{case_id}.json", **fields,
    )
    return {**result.model_dump(mode="json"), "output": output}


def test_c1_rankings_show_status_reason_metrics_and_output():
    rows = [
        _real_row("case-1", "lexical", {"extraction": "ACME", "finish_reason": "stop"}, metrics={"recall": 1.0}),
        _real_row("case-2", "lexical", {"extraction": "<b>x</b>"}, status="FAIL", reason="TRUNCATED: cut"),
        _real_row("case-3", "lexical", {"cosine": 0.5}),
        _real_row("case-4", "lexical", {"extraction": "y" * 300}),
    ]
    _drive(_scenario({"arms": [{"arm_id": "lexical", "rows": rows}]}, r"""
(async () => {
  const p = await openPage(complete, {rankings: data});
  const items = p.byId("rankings").nodes().filter(x => x.tag === "li").map(x => x.textContent);
  assert.equal(items.length, 4);
  assert.match(items[0], /case-1/);
  assert.match(items[0], /PASS/);
  assert.match(items[0], /recall=1/);
  assert.match(items[0], /ACME/);
  assert.doesNotMatch(items[0], /unverified|undefined|null/);
  assert.match(items[1], /FAIL/);
  assert.match(items[1], /TRUNCATED: cut/);
  assert.match(items[1], /<b>x<\/b>/);
  assert.match(items[1], /unverified/);       // extraction output without finish_reason
  assert.match(items[2], /cosine/);
  assert.doesNotMatch(items[2], /unverified/);  // not an extraction output
  assert.ok(items[3].length < 300 && items[3].includes("…"), "long output must be cut");
  assert.ok(p.byId("rankings").nodes().every(x => x.tag !== "b"));
  p.check();
})().then(() => console.log("done"));
"""))


def test_c2_evidence_lists_each_arm_output_next_to_source():
    evidence = {"text": "Source passage", "outputs": {"a": {"extraction": "X"}, "b": {"cosine": 0.5}}}
    cases = [{**_real_row("case-1", "lexical", None, status="NOT_RUN", reason="x: y")}]
    _drive(_scenario({"evidence": evidence, "cases": cases}, r"""
(async () => {
  const p = await openPage(complete, {cases: data.cases, evidence: data.evidence});
  p.button(/case-1/).click();
  await settle();
  const shown = p.byId("evidence").textContent;
  assert.match(shown, /Source passage/);
  assert.match(shown, /a: .*X/);
  assert.match(shown, /b: .*0\.5/);
  assert.equal(p.requests("evidence/parent?case_id=case-1").length, 1);
  p.check();
})().then(() => console.log("done"));
"""))


def test_c3_fake_rows_match_real_server_shape():
    row = ranking_row("smoke-1", "lexical")
    evidence = evidence_body()

    assert set(row) == set(CaseResult.model_fields) | {"output"}
    assert set(evidence) == {"text", "outputs"}
    assert set(evidence["outputs"]) == set(_ARM_IDS) == set(_ARMS)


def test_c6_server_message_is_shown_and_output_stays_text():
    hostile = "<img src=x onerror=alert(1)>"
    rows = [_real_row("case-1", "lexical", {"extraction": hostile, "finish_reason": "stop"})]
    _drive(_scenario({"arms": [{"arm_id": "lexical", "rows": rows}], "hostile": hostile}, r"""
(async () => {
  const p = await openPage(complete, {rankings: {arms: data.arms}});
  const root = p.byId("rankings");
  assert.ok(root.nodes().every(x => x.tag !== "img"), "output must not become an element");
  assert.ok(root.textContent.includes(data.hostile));

  const message = "Another comparison is running";
  const failing = await openPage(complete, {fail: "manifest/parent", failMessage: message, failStatus: 409});
  failing.button(/download.*manifest/i).click();
  await settle();
  assert.equal(failing.byId("error").textContent, message);

  const replay = await openPage(complete, {fail: "replay", failMessage: message, failStatus: 409});
  const input = replay.visible().find(x => x.tag === "input" && x.type === "file");
  input.files = [new File([raw], "selected.json", {type: "application/json"})];
  input.fire("change");
  replay.button(/replay/i).click();
  await settle();
  assert.equal(replay.byId("error").textContent, message);
  const running = await openPage(active, {fail: "cancel", failMessage: message, failStatus: 409});
  running.button(/cancel.*e5-small/i).click();
  await settle();
  assert.equal(running.byId("error").textContent, message);
  p.check();
  failing.check();
  replay.check();
  running.check();
})().then(() => console.log("done"));
"""))
