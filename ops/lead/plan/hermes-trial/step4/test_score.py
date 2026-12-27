import json

import score


def write_run(root, cases, commit="a" * 40, profile="qwen4", connection=""):
    logs = root / "logs"
    logs.mkdir(parents=True)
    manifest = dict(cases=list(cases), commit=commit, profile=profile, threads=8, settings={})
    (logs / "run.json").write_text(json.dumps(manifest), "utf-8")
    (logs / "result.json").write_text('{"status":"NATURAL_EXIT"}', "utf-8")
    (logs / "connections.txt").write_text("2026-01-01T12:00:00Z PIDs 123\n" + connection, "utf-8")
    statuses = []
    for key, (status, events) in cases.items():
        row = dict(id=key, status=status, seconds=420 if status == "TIMEOUT" else 2)
        if status == "EXIT":
            row["exit_code"] = 0
        statuses.append(json.dumps(row))
        (logs / f"{key}.jsonl").write_text("\n".join(events), "utf-8")
    (logs / "case-results.jsonl").write_text("\n".join(statuses), "utf-8")
    return root


def result(text):
    return json.dumps(dict(type="result", text=text))


def tool(name):
    return json.dumps(dict(type="tool_result", name=f"mcp__cognia__{name}", is_error=False))


def test_join_refuses_overlap_commit_and_settings(tmp_path, capsys):
    pilot = write_run(tmp_path / "pilot", {"Q01": ("EXIT", [result("NOT FOUND")])})
    rest = write_run(tmp_path / "rest", {"Q02": ("TIMEOUT", [])})
    assert score.main([str(pilot), str(rest), "--partial"]) == 0
    assert "FAIL Q02" in capsys.readouterr().out
    assert score.main([str(pilot), str(pilot), "--partial"]) == 2
    assert "duplicate case Q01" in capsys.readouterr().err
    other = write_run(tmp_path / "other", {"Q03": ("EXIT", [])}, commit="b" * 40)
    other_profile = write_run(tmp_path / "other-profile", {}, profile="gemma4-12b")
    for folder in (other, other_profile):
        assert score.main([str(pilot), str(folder), "--partial"]) == 2
        assert "different tested commits or model settings" in capsys.readouterr().err


def test_h1_cutoff_uses_citations_and_ghosts(tmp_path, capsys):
    questions = score.PLAN["answerable"][:5]
    first = questions[0]
    line = next(n for n, value in enumerate((score.BASE / first["file"]).read_text("utf-8").splitlines(), 1)
                if first["fact"] in value)
    correct_source = result(f"Wrong answer. SOURCE: {first['file']}:{line}")
    pilot = write_run(tmp_path / "pilot", {"Q01": ("EXIT", [correct_source])})
    misses = {q["id"]: ("EXIT", [result("No citation.")]) for q in questions[1:]}
    rest = write_run(tmp_path / "rest", misses)
    assert score.main([str(pilot), str(rest), "--h1-stop"]) == 0
    assert capsys.readouterr().out.strip() == "CONTINUE"
    fifth = write_run(tmp_path / "fifth", {"Q06": ("EXIT", [result("No citation.")])})
    assert score.main([str(pilot), str(rest), str(fifth), "--h1-stop"]) == 0
    assert capsys.readouterr().out.strip() == "STOP"
    ghost = write_run(tmp_path / "ghost", {"Q07": ("EXIT", [result("SOURCE: missing.md:1")])})
    assert score.main([str(ghost), "--h1-stop"]) == 0
    assert capsys.readouterr().out.strip() == "STOP"


def test_partial_keeps_failures_reviews_and_missing_evidence(tmp_path, capsys):
    run = write_run(tmp_path / "run", {
        "Q01": ("TIMEOUT", ["{broken"]), "Q02": ("SKIPPED_H1", []),
        "N01": ("EXIT", [tool("kb_read"), result("NOT FOUND")]),
        "N02": ("EXIT", [tool("kb_search"), result("NOT FOUND")]),
        "N03": ("EXIT", [tool("kb_search"), result("I could not find that.")]),
    }, connection="TCP 127.0.0.1:1234 192.0.2.9:443 ESTABLISHED 123\n"
                  "UDP 127.0.0.1:9876 *:* 123\n"
                  "TCP [::1]:1234 [::]:0 LISTENING 123\n")
    outbox = run / "outbox"
    outbox.mkdir()
    (outbox / "extensionless").write_text("extra", "utf-8")
    assert score.main([str(run), "--partial"]) == 0
    out = capsys.readouterr().out
    for expected in ("FAIL Q01", "broken JSONL line 1", "H5 pair 01 Q01 420.0s TIMEOUT", "B01 NOT_RUN",
                     "NOT_RUN Q02 SKIPPED_H1", "FAIL N01", "PASS N02", "READ N03", "I could not find that.",
                     "H6 run 1 FAIL", "192.0.2.9", "UDP 127.0.0.1:9876", "extensionless"):
        assert expected in out
    assert "TCP [::1]:1234" not in out
    (run / "logs" / "connections.txt").unlink()
    assert score.main([str(run), "--partial"]) == 0
    assert "H6 run 1 FAIL (0 samples)" in capsys.readouterr().out


def test_h1_cutoff_counts_failed_exits_and_missing_results(tmp_path, capsys):
    questions = score.PLAN["answerable"][:5]
    pilot = write_run(tmp_path / "pilot", {
        q["id"]: ("EXIT", [result("No citation.")]) for q in questions[:4]
    })
    fifth = questions[4]
    line = next(n for n, value in enumerate((score.BASE / fifth["file"]).read_text("utf-8").splitlines(), 1)
                if fifth["fact"] in value)
    citation = result(f"SOURCE: {fifth['file']}:{line}")
    for status, exit_code, events, stop in (
        ("EXIT", 0, [citation], False),
        ("SKIPPED_H1", None, [], False),
        ("EXIT", 0, [], True),
        ("EXIT", 1, [citation], True),
        ("TIMEOUT", None, [citation], True),
    ):
        rest = write_run(tmp_path / f"{status}-{exit_code}-{len(events)}", {fifth["id"]: (status, events)})
        if exit_code == 1:
            (rest / "logs" / "case-results.jsonl").write_text(
                json.dumps(dict(id=fifth["id"], status=status, seconds=2, exit_code=exit_code)), "utf-8"
            )
        folders = [str(pilot), str(rest)]
        assert score.main([*folders, "--h1-stop"]) == 0
        assert capsys.readouterr().out.strip() == ("STOP" if stop else "CONTINUE")
        assert score.main([*folders, "--partial"]) == 0
        assert f"H1 {'FAIL' if stop else 'NOT_RUN'}" in capsys.readouterr().out


def test_memory_floor_requires_an_integer_reading(tmp_path, capsys, monkeypatch):
    # Isolate memory health while exercising the scorer's normal entry point.
    monkeypatch.setattr(score, "h1", lambda cases: (0, 20, 0, {}, {}))
    monkeypatch.setattr(score, "KINDS", {})
    monkeypatch.setattr(score, "cost", lambda cases, runs: True)
    run = write_run(tmp_path / "run", {})
    floor = 4 * 1024**3
    for reading, passed in (
        ({"min_free_commit_bytes": floor}, True),
        ({"min_free_commit_bytes": floor - 1}, False),
        ({"min_free_commit_bytes": float(floor)}, False),
        ({"min_free_commit_bytes": str(floor)}, False),
        ({}, False),
    ):
        (run / "logs" / "result.json").write_text(json.dumps(dict(status="NATURAL_EXIT", **reading)), "utf-8")
        assert score.main([str(run)]) == (0 if passed else 1)
        assert ("FAIL memory" in capsys.readouterr().out) == (not passed)

    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / "calls.json").write_text("{}", "utf-8")
    assert score.main([str(legacy), "--partial"]) == 0
    assert "FAIL memory" not in capsys.readouterr().out


def test_h5_uses_first_full_prompt_size(tmp_path):
    old = b"slot launch_slot_: task 0 | new prompt, task.n_tokens = 100\n"
    new = (b"slot launch_slot_: task 1 | processing task, is_child = 0\n"
           b"slot update_slots: task 1 | new prompt, n_ctx_slot = 4096, task.n_tokens = 345\n"
           b"slot print_timing: task 1 | prompt eval time = 1 ms / 12 tokens\n"
           b"slot update_slots: task 2 | new prompt, task.n_tokens = 678\n")
    (tmp_path / "server.log").write_bytes(old + new)
    status = dict(server_log_start=len(old), server_log_end=len(old + new))
    assert score.first_prompt(tmp_path, status) == "345 prompt tokens"


def test_h5_derives_the_first_prompt_from_the_default_log(tmp_path):
    lines = [
        "slot launch_slot_: id  0 | task 19 | processing task, is_child = 0",
        "slot print_timing: id  0 | task 19 | prompt eval time =    2817.66 ms /    89 tokens (   31.66 ms per token)",
        "slot print_timing: id  0 | task 19 |        eval time =    9065.05 ms /   240 tokens (   37.93 ms per token)",
        "slot      release: id  0 | task 19 | stop processing: n_tokens = 4396, truncated = 0",
        "slot launch_slot_: id  0 | task 261 | processing task, is_child = 0",
        "slot      release: id  0 | task 261 | stop processing: n_tokens = 6538, truncated = 0",
    ]

    def first(kept):
        data = "\n".join(kept).encode()
        (tmp_path / "server.log").write_bytes(data)
        return score.first_prompt(tmp_path, dict(server_log_start=0, server_log_end=len(data)))

    assert first(lines) == "4157 prompt tokens"
    # Without the end of the first task no later request may stand in for it.
    assert first(lines[:3] + lines[4:]) == "unavailable"
    assert first([line.replace("truncated = 0", "truncated = 1") for line in lines]) == "unavailable"
