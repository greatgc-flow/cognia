"""Every check kind of env_check.py on temp folders, one passing and one failing case each.

python -B -m pytest -p no:cacheprovider tools/test_env_check.py
"""
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import env_check as ec  # noqa: E402
import retention as rt  # noqa: E402

NOW = time.time()


def put(path, text="x", age_hours=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    if age_hours:
        aged(path, age_hours)
    return path.as_posix()


def aged(path, hours):
    os.utime(path, (NOW - hours * 3600,) * 2)


def found(kind, **check):
    return ec.KINDS[kind](check, ec.make_context(now=NOW))


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t" + "@" + "example.invalid",
                    "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/nonexistent", *args],
                   check=True, capture_output=True)


def make_repo(path):
    subprocess.run(["git", "init", "-q", "-b", "dev", str(path)], check=True, capture_output=True)
    git(path, "commit", "-q", "--allow-empty", "-m", "one")
    return path


def head(repo):
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True,
                          text=True).stdout.strip()


def test_epoch(tmp_path):
    later = put(tmp_path / "later", str(int(NOW + 7 * 3600)))
    soon = put(tmp_path / "soon", str(int(NOW + 5 * 3600)))
    past = put(tmp_path / "past", str(int(NOW - 3600)))
    assert found("epoch", targets=[later, (tmp_path / "gone").as_posix()], optional=True, warn_hours=6) == []
    out = found("epoch", targets=[soon, past], warn_hours=6)
    assert len(out) == 2 and "passes in" in out[0] and "passed" in out[1]


def test_date(tmp_path):
    tz = dt.timezone(dt.timedelta(hours=9))
    day = lambda n: dt.datetime.fromtimestamp(NOW + n * 86400, tz).strftime("%Y-%m-%d %H:%M")
    pattern = r'^\w*UNTIL="?(\d{4}-\d\d-\d\d(?: \d\d:\d\d)?)'
    ok = put(tmp_path / "ok.conf", f'CC_ONLY_UNTIL="{day(10)}"\n')
    bad = put(tmp_path / "bad.conf", f'A_UNTIL="{day(1)}"\nB_UNTIL="{day(-1)}"\n')
    assert found("date", targets=[ok], pattern=pattern, warn_days=2) == []
    out = found("date", targets=[bad], pattern=pattern, warn_days=2)
    assert len(out) == 2 and " in " in out[0] and "passed" in out[1]


def test_variables_give_the_folder_name_form_of_a_path():
    variables = rt.config_variables({"vars": {"W": "J" + ":/one/two.three", "M": "x/{W:dashed}/memory"}})
    dashed = "J-" + "-one-two-three"
    assert variables["M"] == f"x/{dashed}/memory"
    assert rt.substitute([{"{W}": "{W:dashed} {W:other}"}], variables) == [
        {variables["W"]: dashed + " {W:other}"}]


def test_lock(tmp_path):
    put(tmp_path / "live" / "pid", str(os.getpid()))
    base = dict(max_age_minutes=60, no_pid_minutes=10)
    assert found("lock", targets=[(tmp_path / "live").as_posix()], **base) == []
    (tmp_path / "orphan").mkdir()
    aged(tmp_path / "orphan", 1)
    aged(tmp_path / "live", 2)
    out = found("lock", targets=[(tmp_path / n).as_posix() for n in ("orphan", "live")], **base)
    assert any("no pid" in p for p in out) and any("live pid" in p for p in out)


def test_lock_dead_pid(tmp_path):
    put(tmp_path / "dead.lock" / "pid", "999999999")
    out = found("lock", targets=[(tmp_path / "*.lock").as_posix()], max_age_minutes=60)
    assert len(out) == 1 and "is gone" in out[0]


def test_leftover(tmp_path):
    put(tmp_path / "new.req")
    assert found("leftover", targets=[(tmp_path / "*.req").as_posix()], max_age_hours=6) == []
    put(tmp_path / "old.req", age_hours=7)
    out = found("leftover", targets=[(tmp_path / "*.req").as_posix()], max_age_hours=6)
    assert len(out) == 1 and "old.req" in out[0]


def test_size(tmp_path):
    put(tmp_path / "d" / "a", "x" * 3000)
    put(tmp_path / "d" / "sub" / "b")
    target = [(tmp_path / "d").as_posix()]
    assert found("size", targets=target, max_files=2, max_kb=10, max_mb=1) == []
    assert len(found("size", targets=target, max_files=1, max_kb=2)) == 2


def test_parse(tmp_path):
    good = [put(tmp_path / "a.json", '{"a": 1}'), put(tmp_path / "a.toml", "a = 1")]
    bad = [put(tmp_path / "b.json", "{"), put(tmp_path / "b.toml", "a =")]
    assert found("parse", targets=good) == []
    assert len(found("parse", targets=bad)) == 2
    assert "missing target" in found("parse", targets=[(tmp_path / "no.json").as_posix()])[0]


def test_pycompile(tmp_path):
    good = put(tmp_path / "good.py", "a = 1\n")
    bad = put(tmp_path / "bad.py", "def (:\n")
    assert found("pycompile", targets=[good]) == []
    assert "bad.py:1" in found("pycompile", targets=[bad])[0]
    assert not (tmp_path / "__pycache__").exists()


def test_config_paths(tmp_path):
    exe = put(tmp_path / "py.exe")
    good = put(tmp_path / "good.json", '{"permissions": {"allow": ["Bash(%s -m x:*)", "Bash(git log:*)"]}}' % exe)
    bad = put(tmp_path / "bad.json", '{"permissions": {"allow": ["Bash(%s.gone -m x:*)"]}, '
                                     '"m": {"installLocation": "%s"}}' % (exe, exe))
    keys = ["permissions.allow"]
    assert found("config_paths", targets=[good], keys=keys) == []
    assert "missing" in found("config_paths", targets=[bad], keys=keys)[0]
    elsewhere = (tmp_path / "other").as_posix()
    assert "outside" in found("config_paths", targets=[bad], keys=["*.installLocation"], under=elsewhere)[0]
    # An allowed outside path is silent; a missing one is still reported.
    assert found("config_paths", targets=[bad], keys=["*.installLocation"], under=elsewhere, outside_ok=[exe]) == []
    assert "missing" in found("config_paths", targets=[bad], keys=keys, outside_ok=[exe + ".gone"])[0]


def test_marketplace_exception_is_one_local_path(tmp_path):
    suffix = ".engram/claude/plugins/marketplaces/claude-plugins-official"
    allowed = tmp_path / "allowed" / suffix
    other = tmp_path / "other" / suffix
    for location in (allowed, other):
        location.mkdir(parents=True)
    settings = put(tmp_path / "marketplaces.json", json.dumps({
        "allowed": {"installLocation": allowed.as_posix()},
        "other": {"installLocation": other.as_posix()},
    }))
    config = put(tmp_path / "env_checks.toml", f'''
[[check]]
id = "marketplace-paths"
kind = "config_paths"
targets = [{json.dumps(settings)}]
keys = ["*.installLocation"]
under = "{tmp_path.as_posix()}/current"
''')
    put(tmp_path / "env_checks.local.toml",
        f"marketplace_outside_path = '{(allowed.parent / '..' / allowed.parent.name / allowed.name).as_posix().upper()}'\n")
    _, checks = ec.load(config)
    assert ec.config_paths(checks[0], ec.make_context()) == [
        f"marketplaces.json: {other.as_posix()} is outside {tmp_path.as_posix()}/current"]


def test_doc_paths(tmp_path):
    put(tmp_path / "tools" / "run.sh")
    base = dict(extensions=["sh", "py", "md"], bare_extensions=["sh", "py"],
                bases=[tmp_path.as_posix()], search_dirs=[(tmp_path / "tools").as_posix()])
    good = put(tmp_path / "good.md", "Use `tools/run.sh` or run.sh; see go-SUFFIX.sh and rev-<S>.py.\n"
                                     "old/away.py is not cloned here\n")
    bad = put(tmp_path / "bad.md", "Use tools/gone.sh and waiter.py.\n")
    extra = dict(ignore=["SUFFIX"], skip_lines="not cloned")
    assert found("doc_paths", targets=[good], **base, **extra) == []
    out = found("doc_paths", targets=[bad], **base, **extra)
    assert [p.split()[0] for p in out] == ["tools/gone.sh", "waiter.py"]


def test_identical(tmp_path):
    put(tmp_path / "copy" / "a.sh", "one\r\n")
    put(tmp_path / "live" / "a.sh", "one\n")
    put(tmp_path / "live" / "only_live.sh")
    pair = dict(a=(tmp_path / "copy").as_posix(), b=(tmp_path / "live").as_posix())
    assert found("identical", **pair, ignore_cr=True) == []
    assert found("identical", **pair) == ["a.sh differs"]
    put(tmp_path / "copy" / "gone.sh")
    assert "gone.sh has no counterpart" in found("identical", **pair, ignore_cr=True)


def test_git_kinds(tmp_path):
    repo = make_repo(tmp_path / "repo")
    doc = put(tmp_path / "resume.txt", f"BASE head `{head(repo)[:9]}`")
    wt = dict(repo=repo.as_posix(), base="dev", branches="lane/*")
    ahead = dict(repo=repo.as_posix(), ref="dev", upstream="up")
    lag = dict(targets=[doc], repo=repo.as_posix(), ref="dev", pattern=r"head `(\w+)", max_behind=0)
    git(repo, "branch", "up")
    assert found("git_worktrees", **wt) == []
    assert found("git_ahead", **ahead) == []
    assert found("git_ref_lag", **lag) == []
    git(repo, "worktree", "add", "-q", "-b", "lane/done", str(tmp_path / "done"))
    git(repo, "branch", "lane/old")
    git(repo, "commit", "-q", "--allow-empty", "-m", "two")
    out = found("git_worktrees", **wt)
    assert any("lane/done) is merged" in p for p in out) and "branch lane/old is merged" in out
    assert "1 commits ahead" in found("git_ahead", **ahead)[0]
    assert "1 commits behind" in found("git_ref_lag", **lag)[0]
    assert "names no commit id" in found("git_ref_lag", **{**lag, "pattern": r"absent `(\w+)"})[0]


def test_memory_index(tmp_path):
    put(tmp_path / "MEMORY.md", "- [A](a.md)\n")
    put(tmp_path / "a.md")
    assert found("memory_index", folder=tmp_path.as_posix()) == []
    put(tmp_path / "b.md")
    put(tmp_path / "MEMORY.md", "- [A](a.md)\n- [C](c.md)\n")
    out = found("memory_index", folder=tmp_path.as_posix())
    assert len(out) == 2 and "c.md" in out[0] and "b.md" in out[1]


def test_forbid(tmp_path):
    good = put(tmp_path / "good.sh", "a\nb\n")
    bad = put(tmp_path / "bad.sh", "a\nb\r\n")
    assert found("forbid", targets=[good], pattern=r"\r$") == []
    assert found("forbid", targets=[bad], pattern=r"\r$")[0].endswith("bad.sh:2")


def test_compare(tmp_path):
    a = put(tmp_path / "a", "X = 1_000\nP=60\nW=2000\n")
    v = lambda name: {"file": a, "pattern": rf"^{name}\s*=\s*([\d_]+)"}
    assert found("compare", relation="equal", values=[v("X"), v("X")]) == []
    assert found("compare", relation="equal", values=[v("X"), v("W")])
    assert found("compare", relation="below_product", factor=0.01, values=[v("X"), v("W"), v("P")]) == []
    assert found("compare", relation="below_product", factor=0.01, values=[v("W"), v("X"), v("P")])


def test_exists(tmp_path):
    assert found("exists", targets=[put(tmp_path / "f")]) == []
    assert found("exists", targets=[(tmp_path / "g").as_posix()])


def test_quota(tmp_path):
    plan = {"v": "2.0", "pool_cols": ["state", "ref", "left_pct"],
            "pools": [["ok", "quota:cc:C-7D", 95.0], ["fast", "quota:ag:G-7D", 4.5], ["n/a", "quota:x:Y", None]]}
    script = put(tmp_path / "diag.py", f"import json\nprint(json.dumps(json.loads({json.dumps(plan)!r})))\n")
    base = dict(command=[sys.executable, script], version="2")
    assert found("quota", min_left={"^quota:cc:": 15}, **base) == []
    assert found("quota", min_left={"^quota:ag:": 5}, **base) == ["ag:G-7D 4.5" "% left < 5% (fast)"]
    with pytest.raises(RuntimeError, match="format"):
        found("quota", min_left={}, command=base["command"], version="3")


def test_forbidden_paths_are_never_read(tmp_path):
    secret = put(tmp_path / "_pkg" / "private" / "s.json", "{")
    put(tmp_path / "Keys" / "k.json", "{")
    put(tmp_path / ".credentials.json", "{")
    assert found("parse", targets=[secret, (tmp_path / "**" / "*.json").as_posix()]) == []
    assert found("size", targets=[tmp_path.as_posix()], max_files=0) == []


def test_report_and_exit_codes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ec, "OUT", tmp_path / "out" / "last.txt")
    gone = (tmp_path / "gone").as_posix()
    table = '[[check]]\nid = "{}"\nkind = "{}"\nseverity = "{}"\ntargets = ["{}"]\nfix = "do it"\n'
    ok = put(tmp_path / "ok.toml", table.format("a", "exists", "HIGH", tmp_path.as_posix()))
    assert ec.main(["--config", ok]) == 0
    assert capsys.readouterr().out.startswith("ENV OK (1 checks, ")
    many = [table.format(f"low{i}", "exists", "LOW", gone) for i in range(14)]
    low = put(tmp_path / "low.toml", "".join(many))
    assert ec.main(["--config", low]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 12 and lines[-1].startswith("... 3 more cut")
    mixed = put(tmp_path / "mixed.toml", "".join(many) + table.format("broken", "nosuch", "LOW", gone)
                + table.format("worst", "exists", "HIGH", gone))
    assert ec.main(["--config", mixed]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("HIGH worst: ") and lines[1].startswith("MED broken: check broken")
    assert "worst" in ec.OUT.read_text(encoding="utf-8")
    assert ec.main(["--config", mixed, "--only", "low1,low2"]) == 0
    assert len(capsys.readouterr().out.splitlines()) == 3
    assert ec.main(["--config", mixed, "--list"]) == 0
    assert "LOW  low0 (exists)" in capsys.readouterr().out
    assert ec.main(["--config", mixed, "--only", "nope"]) == 2
    assert ec.main(["--config", gone]) == 2


def test_shipped_data_is_well_formed():
    _, checks = ec.load(ec.HERE / "env_checks.toml")
    for c in checks:
        assert c["kind"] in ec.KINDS and c["severity"] in ec.SEVERITIES and c["fix"], c["id"]


def retention_rule(**changes):
    return {"id": "test-retention", "path": "tmp", "mode": "entries", "match": ["*"],
            "max_age_days": 7, "action": "delete", **changes}


def test_retention_dry_run(tmp_path):
    source = Path(put(tmp_path / "tmp" / "old", "original", 9 * 24))
    before = source.stat().st_mtime_ns
    assert rt.run(tmp_path, {"retention": [retention_rule()]}) == 0
    assert source.read_text() == "original"
    assert source.stat().st_mtime_ns == before
    report = tmp_path / rt.REPORT_DIR / "retention-dry-run.jsonl"
    row = json.loads(report.read_text())
    assert row["event"] == "matched"
    assert row["detail"]["files"] == 1 and row["detail"]["bytes"] == 8


def test_retention_keeps_protected_paths_and_custom_keeps(tmp_path):
    folder = tmp_path / "tmp"
    kept = [folder / n for n in ("mergeq", "env-check", "custom")]
    for directory in kept:
        put(directory / "old", age_hours=9 * 24)
        aged(directory, 9 * 24)
    old = folder / "old"
    put(old / "old", age_hours=9 * 24)
    aged(old, 9 * 24)
    assert rt.run(tmp_path, {"retention": [retention_rule(keep=["custom"])]}, apply=True) == 0
    assert all((p / "old").is_file() for p in kept)
    assert not old.exists()


def test_retention_dot_keep_holds_dot_entries_not_the_rule_folder(tmp_path):
    folder = tmp_path / "box"
    kept = [Path(put(folder / n, age_hours=9 * 24)) for n in (".marker", ".state/inner.txt")]
    due = [Path(put(folder / n, age_hours=9 * 24)) for n in ("note.txt", "sub/note.txt")]
    rule = retention_rule(path="box", mode="files", keep=[".*"])
    assert rt.run(tmp_path, {"retention": [rule]}, apply=True) == 0
    assert all(p.is_file() for p in kept)
    assert not any(p.exists() for p in due)
    assert folder.is_dir()


def test_retention_age_boundary_and_newest_descendant(tmp_path):
    folder = tmp_path / "tmp"
    old = Path(put(folder / "past-boundary"))
    boundary = Path(put(folder / "at-boundary"))
    mixed = folder / "mixed"
    young = Path(put(mixed / "nested" / "young"))
    cutoff = 1_800_000_000 * 10**9
    for path, stamp in ((old, cutoff - 10_000), (boundary, cutoff),
                        (young, cutoff + 10_000), (mixed, cutoff - 10_000),
                        (young.parent, cutoff - 10_000)):
        os.utime(path, ns=(stamp, stamp))
    matches, errors = rt.scan(tmp_path, retention_rule(), cutoff + 7 * rt.DAY_NS)
    assert not errors
    assert [item.path for item in matches] == [old]


def test_retention_archive_index_and_same_month_updates(tmp_path):
    rule = retention_rule(path="briefs", mode="files", max_age_days=30,
                          action="archive", archive_target="briefs/archive")
    now = int(dt.datetime(2026, 12, 25, tzinfo=dt.timezone.utc).timestamp()) * 10**9
    then = int(dt.datetime(2026, 10, 12, tzinfo=dt.timezone.utc).timestamp()) * 10**9
    expected = {}
    for name in ("one.md", "nested/two.md"):
        rel = f"briefs/{name}"
        source = Path(put(tmp_path / rel, name))
        os.utime(source, ns=(then, then))
        expected[rel] = hashlib.sha256(name.encode()).hexdigest()
        assert rt.run(tmp_path, {"retention": [rule]}, apply=True, now_ns=now) == 0
        assert not source.exists()
    archive = tmp_path / "briefs/archive/2026-10.zip"
    with zipfile.ZipFile(archive) as z:
        assert json.loads(z.read("_index.json")) == expected
        assert {n: hashlib.sha256(z.read(n)).hexdigest() for n in expected} == expected
        assert sorted(z.namelist()) == sorted([*expected, "_index.json"])


def test_retention_refuses_escape(tmp_path):
    for outside in ("../outside", str(tmp_path.parent)):
        with pytest.raises(ValueError, match="unsafe workspace path"):
            rt.run(tmp_path, {"retention": [retention_rule(path=outside)]}, apply=True)
        with pytest.raises(ValueError, match="unsafe workspace path"):
            rt.run(tmp_path, {"retention": [retention_rule(
                mode="files", action="archive", archive_target=outside)]}, apply=True)
    assert not (tmp_path / rt.REPORT_DIR).exists()


def test_retention_check_reports_limits_read_only(tmp_path):
    put(tmp_path / "tmp" / "recent")
    ctx = {**ec.make_context(now=NOW), "root": tmp_path}
    assert ec.retention(retention_rule(max_files=0), ctx) == [
        "tmp has 1 files and 0.00 MB (limits 0 files, none MB)"
    ]
    assert not (tmp_path / rt.REPORT_DIR).exists()



def test_byte_budget_and_configured_cap(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ec, "OUT", tmp_path / "results" / "full.txt")
    report = Path(put(tmp_path / "rules.md", "abcd"))
    config = put(tmp_path / "check.toml", f'''
line_cap = 2

[[start_budget]]
id = "startup"
path = "{report.as_posix()}"
bytes = 3
''')
    assert ec.main(["--config", config]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert "MED startup:" in lines[0] and "4 bytes > 3 bytes" in lines[0]
    assert "HIGH=0 MED=1 LOW=0" in lines[1] and str(ec.OUT) in lines[1]


def test_prereq_reports_old_and_missing_items(tmp_path, capsys):
    config = put(tmp_path / "prereq.toml", '''
[[prerequisite]]
id = "python"
command = ["{python}", "--version"]
minimum = "999.0"
required = true
hint = "Install newer Python."
[[prerequisite]]
id = "optional-tool"
command = ["invented-command-for-environment-test", "--version"]
minimum = "1.0"
required = false
hint = "Ask the owner."
''')
    assert ec.main(["--config", config, "--prereq", "--presence-only-optional"]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert "python old" in lines[0] and "optional-tool missing" in lines[1]


def test_retention_age_sweep_keeps_aged_user_path_run(tmp_path):
    run = tmp_path / "tmp" / "user-path" / "run"
    record = Path(put(run / "results.jsonl", age_hours=9 * 24))
    old = tmp_path / "tmp" / "old"
    put(old / "file", age_hours=9 * 24)
    for directory in (run, run.parent, old):
        aged(directory, 9 * 24)
    assert rt.run(tmp_path, {"retention": [retention_rule()]}, apply=True) == 0
    assert record.is_file()
    assert not old.exists()


def test_merged_lane_retention_archives_briefs_and_removes_only_merged_scratch(tmp_path):
    repo = tmp_path / "repo"
    make_repo(repo)
    git(repo, "branch", "-M", "dev")
    git(repo, "branch", "lane/closed-lane")
    git(repo, "branch", "lane/other-closed")
    git(repo, "checkout", "-b", "lane/active-lane")
    put(repo / "not-merged", "active work")
    git(repo, "add", "not-merged")
    git(repo, "commit", "-qm", "active work")
    root = tmp_path / "_pkg"
    members = (
        "briefs/rev-closed-lane.md",
        "briefs/rev-closed-lane.fix1.prior1.md",
        "briefs/rev-closed-lane.astra1.out.md",
    )
    scratch = ("tmp/rev/closed-lane-12-34-56/source", "tmp/user-path/closed-lane/state")
    retained = (
        "briefs/rev-active-lane.md", "briefs/queue.txt", "briefs/w8-closed-lane.block.txt",
        "tmp/rev/closed-lane-extra/source", "tmp/user-path/active-lane/state",
        "briefs/rev-other-closed.md", "briefs/.lane-other-closed.lock/active",
    )
    for name in (*members, *scratch, *retained):
        put(root / name, name)
    rule = {
        "id": "merged", "policy": "merged_lane", "action": "archive", "max_age_days": 0,
        "archive_target": "briefs/archive/merged",
        "source": {"kind": "git", "repo": str(repo), "base": "refs/heads/dev",
                   "ref_prefix": "refs/heads/lane/"},
        "artifacts": [
            {"path": "briefs", "action": "archive", "pattern": r"rev-(?P<lane>[a-z0-9_-]+)\..+"},
            {"path": "tmp/rev", "action": "delete",
             "pattern": r"(?P<lane>[a-z0-9_-]+?)(?:-\d+-\d+-\d+)?"},
            {"path": "tmp/user-path", "action": "delete", "pattern": r"(?P<lane>[a-z0-9_-]+)"},
        ],
    }
    data = {"retention": [rule]}
    assert rt.run(root, data) == 0
    assert all((root / item).is_file() for item in (*members, *scratch, *retained))
    assert rt.run(root, data, apply=True) == 0
    assert all(not (root / item).exists() for item in (*members, *scratch))
    assert all((root / item).is_file() for item in retained)
    with zipfile.ZipFile(root / "briefs/archive/merged/closed-lane.zip") as archive:
        expected = {item: hashlib.sha256(item.encode()).hexdigest() for item in members}
        assert json.loads(archive.read("_index.json")) == expected
        assert {item: hashlib.sha256(archive.read(item)).hexdigest() for item in members} == expected
    assert rt.run(root, data, apply=True) == 0


def test_compare_numbers_and_names(tmp_path):
    def values(*texts):
        return [{"file": put(tmp_path / f"f{i}", text), "pattern": r"^gate=(\w+)$"} for i, text in enumerate(texts)]

    assert found("compare", relation="equal", values=values("gate=1_000", "gate=1000")) == []
    assert "values differ" in found("compare", relation="equal", values=values("gate=91", "gate=0"))[0]
    assert found("compare", relation="equal", values=values("gate=PASS", "gate=PASS")) == []
    assert "=OTHER" in found("compare", relation="equal", values=values("gate=PASS", "gate=OTHER"))[0]
    assert "values differ" in found("compare", relation="equal", values=values("gate=PASS", "gate=91"))[0]
    assert "no value for" in found("compare", relation="equal", values=values("gate=PASS", "none"))[0]
    assert found("compare", relation="below_product", factor=2, values=values("gate=3", "gate=2")) == []
    assert "is not below" in found("compare", relation="below_product", values=values("gate=3", "gate=2"))[0]


def test_retention_rejects_unknown_rule_data(tmp_path):
    with pytest.raises(ValueError, match="unknown retention fields"):
        rt.run(tmp_path, {"retention": [retention_rule(typo=7)]})
    with pytest.raises(ValueError, match="unknown retention policy"):
        rt.run(tmp_path, {"retention": [retention_rule(policy="old")]})
