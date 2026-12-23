"""A search hit names the file under the import root and the lines of the passage."""


def test_hit_names_file_and_line(home, capsys):
    (home.documents / ".cognia-root").write_bytes(b"my notes\n")
    folder = home.documents / "회의 자료"
    folder.mkdir()
    (folder / "notes.txt").write_bytes("첫 줄\r\n검토 watermark\r\n".encode())
    code, result = home.kb(["ingest", "--root-id", "documents", "--relative-path", "회의 자료/notes.txt",
                            "--idempotency-key", "first"], capsys)
    assert (code, result["status"]) == (0, "ACCEPTED"), result

    code, result = home.kb(["search", "watermark", "--mode", "fts"], capsys)

    assert (code, result["status"], len(result["data"]["hits"])) == (0, "OK", 1), result
    [anchor] = result["data"]["hits"][0]["anchors"]
    assert anchor.get("origin") == {
        "root_id": "documents", "relative_path": "회의 자료/notes.txt", "line_start": 2, "line_end": 2,
    }
