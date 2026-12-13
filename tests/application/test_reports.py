import csv
import io
import json
import unicodedata
from html.parser import HTMLParser
from typing import Literal
from unittest.mock import Mock, call

import pytest

from cognia.contracts.lab import CaseResult, LabError
from cognia.lab.datasets.anchors import SpanResult, map_span


@pytest.fixture
def authorized_ledger() -> tuple[CaseResult, ...]:
    return (
        CaseResult(case_id="eval/test.jsonl#2", status="PASS", metrics={"exact_match": 1.0}),
        CaseResult(case_id="eval/test.jsonl#0", status="FAIL", metrics={"exact_match": 0.0}),
        CaseResult(case_id="eval/test.jsonl#3", status="ERROR", reason="Evaluator failed"),
        CaseResult(case_id="eval/test.jsonl#1", status="NOT_RUN", reason="Budget exhausted"),
    )


def test_ui11_anchor(authorized_ledger):
    from cognia.application.reports import history

    original = "서울\r\n😀 정답"
    spans = {"city": (0, "서울"), "answer": (6, "정답"), "stale-answer": (5, "정답")}

    def resolve_anchor(anchor_id: str) -> SpanResult:
        start, text = spans[anchor_id]
        return map_span(original, start, text)

    passed, failed, *_ = authorized_ledger
    rows = history(
        authorized_ledger, {passed.case_id: ("answer",), failed.case_id: ("city",)},
        resolve_anchor=resolve_anchor,
    )
    bounds = tuple(
        (row["case_id"], anchor["status"], anchor["byte_start"], anchor["byte_end"])
        for row in rows for anchor in row["anchors"]
    )
    with pytest.raises(LabError) as exc:
        history(authorized_ledger, {passed.case_id: ("stale-answer",)}, resolve_anchor=resolve_anchor)

    assert (bounds, exc.value.info.code) == (
        ((passed.case_id, "OK", 13, 19), (failed.case_id, "OK", 0, 6)),
        "INTEGRITY_FAILED",
    )


def test_ui22_token():
    from cognia.application.reports import export

    hf_token = "hf_" + "SyntheticFixture1234"
    structured_secret = "fixture-opaque-value-254"
    bearer_secret = "fixture-bearer-value-573"
    rows = ({
        "case_id": "case-2",
        "reason": f"Evaluator returned {hf_token}",
        "metadata": {"token": structured_secret, "events": [{"text": f"Bearer {bearer_secret}"}]},
    },)
    formats: tuple[Literal["jsonl", "csv", "html"], ...] = ("jsonl", "csv", "html")
    output = {format: export(rows, format) for format in formats}

    assert [
        (format, location)
        for format, report in output.items()
        for location, secret in (("hf", hf_token), ("field", structured_secret), ("nested", bearer_secret))
        if secret in report
    ] == []


def test_ui22_formula():
    from cognia.application.reports import export

    reasons = ("=SUM(1,2)", " \t+1+2", "\x01-1+2", "\r\n@SUM(1,2)")
    rows = tuple(
        {"case_id": f"case-{index}", "reason": reason}
        for index, reason in enumerate(reasons)
    )
    report = list(csv.reader(io.StringIO(export(rows, "csv"), newline="")))
    active_cells = []
    for row in report:
        for cell in row:
            first = next(
                (char for char in cell if not char.isspace() and unicodedata.category(char) != "Cc"),
                "",
            )
            if first and first in "=+-@":
                active_cells.append(cell)

    reason_column = report[0].index("reason")
    retained_reasons = tuple(
        cell.endswith(expression)
        for cell, expression in zip(
            (row[reason_column] for row in report[1:]),
            ("SUM(1,2)", "1+2", "1+2", "SUM(1,2)"),
            strict=True,
        )
    )
    assert (active_cells, retained_reasons) == ([], (True, True, True, True))


def test_ui14_vote():
    from cognia.application.reports import annotate

    writes = Mock(spec=["append_annotation", "write_approval", "write_canonical"])
    for vote in ("accept", "reject", "uncertain"):
        annotate("run-2", "case-2", vote, append=writes.append_annotation)

    assert writes.mock_calls == [
        call.append_annotation("run-2", "case-2", "accept"),
        call.append_annotation("run-2", "case-2", "reject"),
        call.append_annotation("run-2", "case-2", "uncertain"),
    ]


def test_ui11_history(authorized_ledger):
    from cognia.application.reports import export, history

    class ReportText(HTMLParser):
        def __init__(self):
            super().__init__()
            self.text = []

        def handle_data(self, data: str) -> None:
            self.text.append(data.strip())

    def resolve_anchor(anchor_id: str) -> SpanResult:
        raise AssertionError(f"Unexpected anchor lookup for {anchor_id}")

    rows = history(authorized_ledger, {}, resolve_anchor=resolve_anchor)
    expected_ids = tuple(case.case_id for case in authorized_ledger)
    html = ReportText()
    html.feed(export(rows, "html"))
    html.close()

    assert (
        tuple((row["case_id"], row["status"], row["reason"]) for row in rows),
        tuple(json.loads(line)["case_id"] for line in export(rows, "jsonl").splitlines()),
        tuple(row["case_id"] for row in csv.DictReader(io.StringIO(export(rows, "csv"), newline=""))),
        tuple(value for value in html.text if value in expected_ids),
    ) == (
        tuple((case.case_id, case.status, case.reason) for case in authorized_ledger),
        expected_ids, expected_ids, expected_ids,
    )
