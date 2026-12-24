"""One cause-to-message table for add-file refusals (wave 1237, lane REASONS)."""

from dataclasses import dataclass, field
from pathlib import Path

import pytest

from cognia.application import ingest, refusal
from cognia.contracts.ports import NotFound

from .test_evidence import ROOT_ID, config as config, failed_read, ingest_args, kb as kb
from .test_evidence import _publication_run as _publication_run, publication_root as publication_root
from .test_ingest import capture, capture_rows, private_root as private_root


@dataclass(frozen=True)
class Case:
    path: str | None = None            # None: the reason is raised by another lane; refusal.explain() is asserted directly
    prepare: str = ""
    facts: dict = field(default_factory=dict)


CASES = {
    "ROOT_UNMARKED": Case("review-notes.txt", "unmark", {"root_id": ROOT_ID}),
    "PATH_ABSOLUTE": Case("C:\\Users\\someone\\notes.txt"),
    "PATH_UNSAFE": Case("folder/../review-notes.txt", facts={"rule": "'.' or '..' part"}),
    "FILE_MISSING": Case("absent.txt", facts={"root_id": ROOT_ID}),
    "FILE_NOT_PLAIN": Case("folder", "folder"),
    "TOO_LARGE": Case("big.txt", "big", {"size": 1_600_001, "limit": 1_048_576}),
    "KEY_REUSED": Case("review-notes.txt", "reuse"),
    "REMOVED_SINCE": Case(), "REBUILD_REQUIRED": Case(),
    "JOB_WAITING": Case(facts={"job_id": "capture-" + "a" * 32 + "-1"}),
    "NOT_PUBLISHED": Case(),
}


def assert_covered(cases, reasons) -> None:
    assert set(cases) == set(reasons)


def test_every_reason_has_a_case() -> None:
    assert_covered(CASES, refusal.REASONS)


def test_a_reason_without_a_case_fails_the_meta_assert() -> None:
    with pytest.raises(AssertionError):
        assert_covered(CASES, {**refusal.REASONS, "NEW_ROW": ("NOT_FOUND", "x")})


def prepare(config, how: str) -> None:
    root = config.import_root
    if how == "unmark":
        (root / ".cognia-root").unlink()
    elif how == "folder":
        (root / "folder").mkdir()
    elif how == "big":
        (root / "big.txt").write_bytes(b"a" * 1_600_001)


@pytest.mark.parametrize("key", sorted(CASES))
def test_each_refusal_has_its_reason(key, config, kb) -> None:
    case = CASES[key]
    code, text = refusal.REASONS[key][0], refusal.REASONS[key][1].format(**case.facts)
    if case.path is None:
        assert refusal.explain(refusal.Refused(key, **case.facts)) == (code, text)
        return
    prepare(config, case.prepare)
    if case.prepare == "reuse":
        first = kb(ingest_args(case.path, "same-key"))
        assert first[1]["status"] == "ACCEPTED"
        response = kb(ingest_args("repair-notes.txt", "same-key"))
    else:
        response = kb(ingest_args(case.path, "reason-key"))
    error = failed_read(response, code)["error"]
    message = error["safe_message"]
    if key in {"PATH_ABSOLUTE", "FILE_MISSING"}:
        message = message.splitlines()[0]
    assert (error["code"], message) == (code, text)


def test_refused_is_a_not_found() -> None:
    assert issubclass(refusal.Refused, NotFound)


def test_backslash_and_slash_are_one_source(private_root: Path) -> None:
    root = private_root
    (root / "a").mkdir()
    (root / "a" / "b.txt").write_bytes(b"one source\n")
    results = [capture(root, spelling, "one-key") for spelling in ("a\\b.txt", "a/b.txt", ".\\a\\b.txt", "./a/b.txt")]
    assert len({result.request_digest for result in results}) == 1
    assert len({result.result["data"]["source_ref"]["id"] for result in results}) == 1
    assert capture_rows(root, "SELECT COUNT(*) FROM source") == [(1,)]


UNSAFE = {
    "./../x": "'.' or '..' part", "a\\..\\b": "'.' or '..' part", ".\\..\\x": "'.' or '..' part",
    "a//b": "empty folder name", "a/": "empty folder name", "./": "empty folder name",
    "notes:b": "forbidden character", "a\x01b": "forbidden character", "a*b": "forbidden character",
}


@pytest.mark.parametrize("path", UNSAFE)
def test_unsafe_paths_stay_refused(tmp_path, path) -> None:
    # The source check refuses them by itself, whoever calls it.
    for check in (refusal.spell, lambda name: ingest._check_source(tmp_path, name)):
        with pytest.raises(refusal.Refused) as refused:
            check(path)
        assert (refused.value.reason, refused.value.facts) == ("PATH_UNSAFE", {"rule": UNSAFE[path]})


@pytest.mark.parametrize("path", ["/etc/x", "C:foo", "\\\\server\\share\\x"])
def test_full_paths_stay_refused(path) -> None:
    with pytest.raises(refusal.Refused) as refused:
        refusal.spell(path)
    assert refused.value.reason == "PATH_ABSOLUTE"
