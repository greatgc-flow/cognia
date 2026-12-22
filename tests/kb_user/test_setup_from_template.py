"""The shipped service.example.toml works after changing only the two folders."""

from tests.kb_user.conftest import TEMPLATE


def test_template_entry_works_with_cli_defaults(home, capsys):
    (home.documents / ".cognia-root").write_bytes(b"my notes\n")
    (home.documents / "notes.txt").write_bytes("회의 자료\nwatermark review\n".encode())
    code, result = home.kb(
        ["ingest", "--root-id", "documents", "--relative-path", "notes.txt", "--idempotency-key", "first"], capsys)
    assert (code, result["status"], result["error"]) == (0, "ACCEPTED", None), result
    code, result = home.kb(["search", "watermark", "--mode", "fts"], capsys)
    assert (code, result["status"], len(result["data"]["hits"])) == (0, "OK", 1), result


def test_template_comments_name_the_setup_rules():
    text = TEMPLATE.read_text(encoding="utf-8")
    assert 'namespace = "local"' in text
    for needle in ("--data-root", "COGNIA_HOME", ".cognia-root"):
        assert needle in text
