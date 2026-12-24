"""What a user reads when adding a file is refused or spelled the Windows way (wave 1237, lane REASONS)."""

import pytest

from cognia.application import refusal

from .test_evidence import config as config, failed_read, ingest_args, kb as kb
from .test_evidence import _publication_run as _publication_run, publication_root as publication_root, success


def test_missing_root_marker_is_named(config, kb) -> None:
    marker = config.import_root / ".cognia-root"
    marker.unlink()
    error = failed_read(kb(ingest_args("review-notes.txt", "no-marker")), "NOT_FOUND")["error"]
    assert error["safe_message"] == refusal.REASONS["ROOT_UNMARKED"][1].format(root_id="documents")
    assert not marker.exists()


@pytest.mark.parametrize("spelling", ["회의 자료\\notes.txt", ".\\회의 자료\\notes.txt", "./회의 자료/notes.txt"])
def test_windows_path_spellings(config, kb, spelling) -> None:
    folder = config.import_root / "회의 자료"
    folder.mkdir()
    (folder / "notes.txt").write_bytes("검토 watermark\n".encode())
    plain = success(kb(ingest_args("회의 자료/notes.txt", "slash")), "ACCEPTED")["data"]
    other = success(kb(ingest_args(spelling, "spelled")), "ACCEPTED")["data"]
    assert other["source_ref"] == plain["source_ref"]


def test_absolute_path_says_give_a_relative_one(config, kb) -> None:
    error = failed_read(kb(ingest_args("C:\\Users\\someone\\notes.txt", "absolute")), "INVALID_REQUEST")["error"]
    assert error["safe_message"].splitlines()[0] == refusal.REASONS["PATH_ABSOLUTE"][1]


def test_large_file_names_the_limit(config, kb) -> None:
    (config.import_root / "big.txt").write_bytes(b"a" * 1_600_001)
    error = failed_read(kb(ingest_args("big.txt", "big")), "BUDGET_EXHAUSTED")["error"]
    assert error["safe_message"] == "File is 1,600,001 bytes; the limit is 1,048,576 bytes (1 MiB). Split the file."


def test_reused_key_says_use_a_new_one(config, kb) -> None:
    success(kb(ingest_args("review-notes.txt", "same-key")), "ACCEPTED")
    error = failed_read(kb(ingest_args("repair-notes.txt", "same-key")), "CONFLICT")["error"]
    assert error["safe_message"] == refusal.REASONS["KEY_REUSED"][1]
