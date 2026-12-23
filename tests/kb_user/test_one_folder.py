"""One data root for the CLI and the web: either may come first or run alongside the other."""

import os
from contextlib import suppress
from hashlib import sha256
from unittest.mock import Mock

import pytest

from cognia.application import wiring
from cognia.contracts.ports import NotFound
from cognia.storage import namespace

ADD = ["ingest", "--root-id", "documents", "--relative-path", "notes.txt", "--idempotency-key", "k"]
BUSY_TEXT = "The knowledge base is busy (another cognia command is writing). Retry when it has finished."


@pytest.fixture(autouse=True)
def documents(home, monkeypatch):
    (home.documents / ".cognia-root").write_bytes(b"cognia\n")
    (home.documents / "notes.txt").write_bytes(b"The watermark is checked before the backup runs.\n")
    monkeypatch.setattr(wiring, "_build_owned_service", lambda *args, **kwargs: Mock())


def _open(name, folder):
    return namespace.open_namespace(
        name, authorities=[(name, folder / "publication.sqlite")], import_roots={},
    )


def _lab_name(folder):
    return "lab:" + os.path.normcase(str(folder))


def _old_web_state(folder):
    """Leave the folder as a web run before this change left it: locked and bound by the lab."""
    root = namespace.prepare_data_root(folder)
    with _open(_lab_name(root), root):
        pass


def _hashes(folder):
    return {
        path.relative_to(folder).as_posix(): sha256(path.read_bytes()).hexdigest()
        for path in folder.rglob("*") if path.is_file()
    }


def _assert_added(home, capsys):
    code, result = home.kb(ADD, capsys)
    assert (code, result["status"]) == (0, "ACCEPTED"), result["error"]


def test_web_opens_after_a_file_was_added(home, capsys):
    _assert_added(home, capsys)

    with wiring.build_service(home.service).store._ownership:
        assert (home.service / "lab" / "publication.sqlite").is_file()


def test_add_works_on_a_folder_the_old_web_bound(home, capsys):
    _old_web_state(home.service)

    _assert_added(home, capsys)
    with wiring.build_service(home.service).store._ownership:
        pass


def test_add_and_search_work_while_the_web_runs(home, capsys):
    with wiring.build_service(home.service).store._ownership:
        _assert_added(home, capsys)
        code, result = home.kb(["search", "watermark", "--mode", "fts"], capsys)
        assert code == 0
        assert len(result["data"]["hits"]) == 1


def test_add_while_another_command_writes_says_busy(home, capsys):
    with _open("local", home.service):
        code, result = home.kb(ADD, capsys)

    assert code == 1
    assert result["error"] == {"code": "UNAVAILABLE", "retryable": True, "safe_message": BUSY_TEXT}


def test_folder_of_a_third_namespace_stays_refused(home, capsys):
    with _open("other", home.service):
        pass
    bound = (home.service / ".namespace.binding").read_bytes()

    code, result = home.kb(ADD, capsys)

    assert (code, result["status"]) == (1, "FAILED")
    with pytest.raises(NotFound), _open("local", home.service):
        pass
    assert (home.service / ".namespace.binding").read_bytes() == bound


def test_lab_binding_of_a_different_folder_is_not_adopted(home):
    with _open(_lab_name(home.base / "elsewhere"), home.service):
        pass
    bound = (home.service / ".namespace.binding").read_bytes()

    with pytest.raises(NotFound), _open("local", home.service):
        pass
    assert (home.service / ".namespace.binding").read_bytes() == bound


def test_local_claim_held_elsewhere_stays_refused(home):
    other = home.base / "other"
    other.mkdir()
    _old_web_state(home.service)
    bound = (home.service / ".namespace.binding").read_bytes()

    with _open("local", other):
        with pytest.raises(NotFound), _open("local", home.service):
            pass
    # Still refused once released: the record names the other folder.
    with pytest.raises(NotFound), _open("local", home.service):
        pass
    assert (home.service / ".namespace.binding").read_bytes() == bound


def test_adoption_moves_and_loses_nothing(home):
    _old_web_state(home.service)
    (home.service / "jobs.sqlite3").write_bytes(b"jobs")
    (home.service / "qw2" / "pins").mkdir(parents=True)
    (home.service / "qw2" / "pins" / "pin.json").write_bytes(b"{}")
    before = _hashes(home.service)

    # Refused before this change, adopted after it; the files are the same either way.
    with suppress(NotFound), _open("local", home.service):
        pass

    after = _hashes(home.service)
    assert after.keys() == before.keys()
    before.pop(".namespace.binding")
    after.pop(".namespace.binding")
    assert after == before
