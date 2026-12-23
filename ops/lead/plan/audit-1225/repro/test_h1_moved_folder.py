"""H1. A data folder that is moved, copied or restored cannot be written again."""

import shutil


def test_ingest_works_after_the_data_folder_moves(kb):
    old = kb.base / "service"
    old.mkdir()
    kb.configure(old)
    assert kb.ingest("alpha.txt", "lantern schedule\n")["status"] == "ACCEPTED"

    new = kb.base / "moved"
    shutil.move(old, new)
    kb.configure(new)
    assert kb.kb("search", "lantern")["status"] == "OK"  # reads still work
    result = kb.ingest("beta.txt", "orchard plan\n")
    assert result["status"] == "ACCEPTED", result["error"]


def test_a_second_data_folder_on_the_same_user_can_ingest(kb):
    first, second = kb.base / "first", kb.base / "second"
    first.mkdir()
    second.mkdir()
    kb.configure(first)
    assert kb.ingest("alpha.txt", "lantern schedule\n")["status"] == "ACCEPTED"

    kb.configure(second)  # a fresh, empty folder, for example a trial set-up
    result = kb.ingest("beta.txt", "orchard plan\n")
    assert result["status"] == "ACCEPTED", result["error"]


def test_lab_service_starts_after_the_data_folder_moves(kb, monkeypatch):
    from cognia.application.wiring import build_service

    monkeypatch.delenv("COGNIA_SERVICE_CONFIG", raising=False)
    old, new = kb.base / "lab", kb.base / "lab-moved"
    build_service(old).store.close()
    shutil.move(old, new)
    build_service(new).store.close()  # fails: STORAGE_UNAVAILABLE
