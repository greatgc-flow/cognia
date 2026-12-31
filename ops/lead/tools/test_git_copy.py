"""Offline tests for copying, privacy validation and portable restore."""
from pathlib import Path

from urllib.parse import quote

import pytest

import git_copy as copy


HERE = Path(__file__).resolve().parent


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_check_public_scans_tracked_docs_without_echoing_paths(tmp_path, monkeypatch, capsys):
    host_path = "Q" + ":/synthetic-host/work"
    example = "Q" + ":/path/to/work"
    tracked = write(tmp_path / "docs" / "guide.md", f"`{example}`\n`{host_path}`\n")
    for name in ("untracked.md", "ops/lead/README.md", "Keys/notes.md", "docs/credentials.txt"):
        write(tmp_path / name, host_path)
    names = b"docs/guide.md\0ops/lead/README.md\0Keys/notes.md\0docs/credentials.txt\0"

    def tracked_files(command, **kwargs):
        assert command == ["git", "--no-optional-locks", "-C", str(tmp_path), "ls-files",
                           "--cached", "--deduplicate", "-z", "--", "*.md", "*.rst", "*.txt"]
        return names

    monkeypatch.setattr("subprocess.check_output", tracked_files)
    args = ["--check-public", "--tree", str(tmp_path), "--list", str(HERE / "git_copy.list")]
    assert copy.main(args) == 1
    assert capsys.readouterr().out == "PRIVATE_DATA docs/guide.md:2 drive_path\n"
    write(tracked, f"`{example}`\n")
    assert copy.main(args) == 0
    tracked.unlink()
    assert copy.main(args) == 2
    assert capsys.readouterr().out == "PUBLIC_DOC_UNREADABLE docs/guide.md\n"


@pytest.fixture
def sample(tmp_path):
    workspace = tmp_path / "original"
    pkg = workspace / "_pkg"
    lead = tmp_path / "repo" / "ops" / "lead"
    manifest = copy.Manifest(write(pkg / "tools" / "manifest",
                                   "tools/manifest\ntools/tool.py\nworkspace AGENTS.md\n"
                                   "local tools/notes.txt | local notes\n"))
    workspace_root = workspace.as_posix()
    windows = "J" + ":/sample/resource"
    literal = copy.styled(windows, "backslash")
    escaped = copy.styled(windows, "escaped")
    slash = chr(92)
    body = f"open {workspace_root}/present\n{literal}{slash}file\n{escaped}{slash * 2}file\n"
    write(pkg / "tools" / "tool.py", body)
    write(workspace / "AGENTS.md", workspace_root + "/present\n")
    return pkg, lead, manifest, {"WORKSPACE": workspace_root, "SYSTEM": windows}


def test_manifest_roundtrip(sample, tmp_path, capsys):
    pkg, lead, manifest, roots = sample
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    write(pkg / "tools" / "notes.txt", "local")
    assert copy.mirror(pkg, lead, manifest, roots, rules, (), False) == 0
    tracked = (lead / "tools" / "tool.py").read_text(encoding="utf-8")
    token = lambda name: "{" * 2 + name + "}" * 2
    assert tracked.splitlines() == [
        "open " + token("WORKSPACE") + "/present",
        token("SYSTEM:backslash") + "\\file",
        token("SYSTEM:escaped") + "\\\\file",
    ]
    destination = tmp_path / "target with spaces" / "_pkg"
    new_roots = {"WORKSPACE": destination.parent.as_posix(),
                 "SYSTEM": (tmp_path / "another system").as_posix()}
    assert copy.restore(destination, lead, manifest, new_roots, rules) == 0
    assert (destination.parent / "AGENTS.md").read_text(encoding="utf-8") == (
        new_roots["WORKSPACE"] + "/present\n"
    )
    assert copy.mirror(destination, lead, manifest, new_roots, rules, (), True) == 0
    assert not (lead / "tools" / "notes.txt").exists()
    write(destination.parent / "AGENTS.md", "local edits")
    assert copy.restore(destination, lead, manifest, new_roots, rules) == 0
    assert "KEPT workspace/AGENTS.md" in capsys.readouterr().out


def test_durations_ride_along_only_with_tool_changes(sample, capsys):
    pkg, lead, manifest, roots = sample
    listing = (pkg / "tools" / "manifest").read_text(encoding="utf-8")
    manifest = copy.Manifest(write(pkg / "tools" / "manifest", listing + "tools/pt_durations.json\n"))
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    times = write(pkg / "tools" / "pt_durations.json", "{}")
    run = lambda check: copy.mirror(pkg, lead, manifest, roots, rules, (), check)
    tracked = lead / "tools" / "pt_durations.json"
    assert run(False) == 0 and tracked.read_text(encoding="utf-8") == "{}"
    write(times, '{"a": 1}')
    write(pkg.parent / "AGENTS.md", "a documents change\n")
    assert run(False) == 0 and tracked.read_text(encoding="utf-8") == "{}"
    assert run(True) == 0
    write(pkg / "tools" / "tool.py", "a tool change\n")
    capsys.readouterr()
    assert run(True) == 1 and "STALE tools/pt_durations.json" in capsys.readouterr().out
    assert run(False) == 0 and tracked.read_text(encoding="utf-8") == '{"a": 1}'
    tracked.unlink()
    assert run(True) == 1


def test_copy_preflight_blocks_unlisted_and_private_data(sample, capsys):
    pkg, lead, manifest, roots = sample
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    write(pkg / "tools" / "unlisted.py", "unknown tool")
    sensitive = ["Q" + ":/unmapped", "synthetic" + "@" + "made-up-mail.com",
                 "session" + "_" + "a" * 18]
    write(pkg.parent / "AGENTS.md", "\n".join(sensitive) + "\n")
    assert copy.mirror(pkg, lead, manifest, roots, rules, (), False) == 1
    output = capsys.readouterr().out
    assert "UNLISTED tools/unlisted.py" in output
    for number, (kind, value) in enumerate(zip(("drive_path", "email", "session"), sensitive), 1):
        assert f"PRIVATE_DATA workspace/AGENTS.md:{number} {kind}\n" in output
        assert value not in output
    assert not lead.exists()


def test_email_allow_rules_and_decorators():
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    allowed_domains = ("example.com", "EXAMPLE.ORG", "example.net", "sample.invalid",
                       "sample.example", "sample.test", "users.noreply.github.com")
    allowed = ["demo" + "@" + domain for domain in allowed_domains]
    allowed.append("noreply" + "@" + "anthropic.com")
    non_addresses = ["@pytest.mark.live", "`@pytest.mark.live`", "**@someone.team**",
                     "demo" + "@" + "sample.c", "demo" + "@" + "sample.c0m"]
    assert not list(copy.findings("sample", " ".join(allowed + non_addresses), rules))

    blocked = ["first.last+tag" + "@" + "example.com.au", "demo" + "@" + "anthropic.com"]
    for address in blocked:
        assert list(copy.findings("sample", f"{allowed[0]}, {address}.", rules)) == ["PRIVATE_DATA sample:1 email"]


def test_drive_path_allow_rules_apply_to_exact_prefix_components():
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    examples = ("Users/you", "Users/YourName", "src/cognia", "Cognia",
                "cognia-backup-1", "path/to", "...")
    for example in examples:
        allowed = "Q" + ":/" + example + "/file"
        for style in (None, "backslash", "escaped"):
            assert not list(copy.findings("sample", copy.styled(allowed, style), rules))

    allowed = "Q" + ":/Users/you/file"
    blocked = ["Q" + ":/Users/young/file", "Q" + ":/CogniaActual/file",
               "Q" + ":/work/Cognia/file"]
    for path in blocked:
        assert list(copy.findings("sample", f"{allowed} {path}", rules)) == ["PRIVATE_DATA sample:1 drive_path"]
    spaced = "Q" + ":/Cognia Private/file"
    assert list(copy.findings("sample", f'"{spaced}"', rules)) == ["PRIVATE_DATA sample:1 drive_path"]


def test_findings_report_each_class_once_per_line_without_matched_text():
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    path = "Q" + ":/" + "x" * 37
    line = f"{path} {path}-longer"
    assert list(copy.findings("sample", line, rules)) == ["PRIVATE_DATA sample:1 drive_path"]


def test_restore_refuses_unlisted_files_without_writing(sample, tmp_path):
    pkg, lead, manifest, roots = sample
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    assert copy.mirror(pkg, lead, manifest, roots, rules, (), False) == 0
    write(lead / "tools" / "unlisted.py", "unknown tool")
    target = tmp_path / "restore"
    with pytest.raises(ValueError, match="unlisted clone file"):
        copy.restore(target / "_pkg", lead, manifest, roots, rules)
    assert not target.exists()


def test_encoder_prefers_specific_root_and_observes_boundaries():
    prefix = "J" + ":/sample"
    convert = copy.encoder({"HOST": prefix, "WORKSPACE": prefix + "/work"})
    expected = "{" * 2 + "WORKSPACE" + "}" * 2
    assert convert(prefix + "/work/script") == expected + "/script"
    assert convert(prefix + "-backup") == prefix + "-backup"


def test_hint_only_root_gets_a_portable_bootstrap_path(tmp_path):
    specs = copy.template(HERE / "git_copy.roots.example")
    pkg = tmp_path / "_pkg"
    roots = copy.default_roots(pkg, tmp_path / "repo", specs)
    assert roots["PRACTICE_HOST"] == tmp_path / ".local" / "practice-host"


def test_manifest_does_not_walk_excluded_private_directory(sample, monkeypatch):
    pkg, _, _, _ = sample
    manifest = copy.Manifest(write(pkg / "manifest",
                                   "plan/audit/*\nlocal plan/audit/_private* | owner-only\n"))
    write(pkg / "plan" / "audit" / "report", "sample")
    excluded = pkg / "plan" / "audit" / "_private-test"
    excluded.mkdir()
    original = Path.iterdir

    def checked_iterdir(path):
        assert path != excluded
        return original(path)

    monkeypatch.setattr(Path, "iterdir", checked_iterdir)
    selected, problems = manifest.source(pkg)
    assert "plan/audit/report" in selected
    # No tools are copied by this fixture's manifest.
    assert all(problem.startswith("UNLISTED tools/") for problem in problems)


STYLES = (None, "backslash", "escaped", "msys", "dashed")


@pytest.mark.parametrize("style", STYLES)
def test_every_spelling_of_a_root_is_tokenized_and_restored(style):
    roots = {"HOST": "J" + ":/Sample", "WORKSPACE": "J" + ":/Sample/work.area"}
    spelled = copy.styled(roots["WORKSPACE"], style)
    lead_in = "x/projects/" if style == "dashed" else "x "
    token = "{" * 2 + "WORKSPACE" + (f":{style}" if style else "") + "}" * 2
    encode = copy.encoder(roots)
    text = f"{lead_in}{spelled}/file"
    assert encode(text) == f"{lead_in}{token}/file"
    assert encode(text.upper()) == f"{lead_in.upper()}{token}/FILE"
    assert copy.expand_tokens(encode(text), roots) == text
    moved = {"HOST": "K" + ":/", "WORKSPACE": "K" + ":/new place"}
    assert copy.expand_tokens(token, moved) == copy.styled(moved["WORKSPACE"], style)


def test_a_short_root_has_no_dashed_spelling():
    encode = copy.encoder({"HOST": "/srv"})
    assert encode("run-srv /srv/x") == "run-srv " + "{" * 2 + "HOST" + "}" * 2 + "/x"


@pytest.mark.parametrize("kind, parts", [
    ("drive_path", ("file:///J", ":/invented/place")),
    ("shell_drive_path", ("/j", "/invented/place")),
    ("shell_drive_path", ("/mnt/", "j/invented")),
    ("shell_drive_path", ("/cygdrive/", "j/invented")),
    ("home_path", ("/home", "/invented")),
    ("home_path", ("/Users", "/invented")),
    ("home_path", ("~inv", "ented/")),
    ("dashed_path", ("projects/J-", "-invented-place")),
    ("unc_path", (chr(92) * 2 + "invented", chr(92) + "share")),
    ("unc_path", (chr(92) * 4 + "invented", chr(92) * 2 + "share")),
    ("unc_path", ("//inv", "ented/share")),
    ("credential", ("AK" + "IA", "ABCDEFGHIJKLMNOP")),
    ("credential", ("AI" + "za", "b" * 35)),
    ("credential", ("gl" + "pat-", "c" * 20)),
    ("credential", ("-----BEGIN RSA PRI", "VATE KEY-----")),
    ("quota_figure", ("37", "% left")),
    ("quota_figure", ("used: ", "12.5%")),
    ("quota_figure", ("Max ", "20x")),
    ("quota_figure", ("plan", ": pro")),
    ("quota_figure", ("2030-01-02 03:04", " 55;")),
])
def test_unknown_private_shapes_are_reported(kind, parts):
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    found = list(copy.findings("sample", "see '" + "".join(parts) + "'", rules))
    assert f"PRIVATE_DATA sample:1 {kind}" in found


def test_ordinary_text_is_not_a_private_shape():
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    text = "$DIR/d/x a/b/c https://example.com/d/x ~/file s/d/e/g wide--dash -c--x /home/you 80% done 1//2"
    assert not list(copy.findings("sample", text, rules))


def test_allowed_path_must_not_climb():
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    climbing = "Q" + ":/Cognia/../invented"
    assert list(copy.findings("sample", climbing, rules)) == ["PRIVATE_DATA sample:1 drive_path"]


def test_deny_list_reports_label_and_line_but_not_the_term(sample, tmp_path, capsys):
    pkg, lead, manifest, roots = sample
    deny = copy.deny_rules(write(tmp_path / "deny", (
        "# invented\nperson = Zorba Quill\nnative = \uac00\ub098\ub2e4\nseats ~ seat [0-9]+\n")))
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    write(pkg.parent / "AGENTS.md",
          "zorba.quill\nZorbaQuill\nxzorba quill\n\uac00\ub098\ub2e4\uac00\nseat 12\nzorba\nquill\n")
    assert copy.mirror(pkg, lead, manifest, roots, rules, deny, False) == 1
    output = capsys.readouterr().out
    expected = [(1, "person", 2), (2, "person", 2), (6, "person", 2), (4, "native", 3), (5, "seats", 4)]
    assert [line for line in output.splitlines() if not line.startswith("STALE ")] == [
        f"PRIVATE_DATA workspace/AGENTS.md:{line} deny:{label} (deny list line {source})"
        for line, label, source in expected]
    assert not lead.exists()


def test_deny_list_covers_file_names(sample, tmp_path, capsys):
    pkg, lead, _, roots = sample
    manifest = copy.Manifest(write(pkg / "tools" / "manifest",
                                   "tools/manifest\ntools/tool.py\nplan/*.txt\nworkspace AGENTS.md\n"))
    write(pkg / "plan" / "zorba_quill.txt", "plain")
    deny = copy.deny_rules(write(tmp_path / "deny", "person = Zorba Quill\n"))
    assert copy.mirror(pkg, lead, manifest, roots, [], deny, False) == 1
    output = capsys.readouterr().out
    assert "PRIVATE_DATA <manifest filename> plan/***.txt deny:person" in output
    assert "zorba" not in output.lower() and not lead.exists()


@pytest.mark.parametrize("text, message", [
    (None, "missing or empty"), ("", "missing or empty"), ("# only a comment\n\n", "missing or empty"),
    ("example", "still an entry of the example"), ("no separator\n", "line 1 needs"),
    ("label ~ x*\n", "line 1 matches everything"),
])
@pytest.mark.parametrize("mode", [["--check"], []])
def test_nothing_is_published_without_a_deny_list(tmp_path, capsys, text, message, mode):
    deny = tmp_path / "deny"
    if text is not None:
        write(deny, (HERE / "git_copy.deny.example").read_text(encoding="utf-8") if text == "example" else text)
    assert copy.main([*mode, "--deny", str(deny), "--tree", str(tmp_path / "repo")]) == 2
    output = capsys.readouterr().out.splitlines()
    assert len(output) == 1 and output[0].startswith("GIT_COPY_ERROR ") and message in output[0]
    assert not (tmp_path / "repo").exists()


def test_default_deny_list_is_in_the_private_folder(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(copy, "PKG", tmp_path / "_pkg")
    assert copy.main(["--check", "--tree", str(tmp_path / "repo"), "--list", str(HERE / "git_copy.list")]) == 2
    assert str(Path("_pkg/private/git_copy.deny")) in capsys.readouterr().out


@pytest.mark.parametrize(("parts", "kind"), [
    (("file://", "/home/", "invented"), "home_path"),
    (("file://", "localhost", "/Users/", "Invented"), "home_path"),
    (("file:", "/home/", "invented"), "home_path"),
    (("\\\\?\\", "Q:", "\\invented\\notes.txt"), "drive_path"),
    (("\\\\\\\\?\\\\", "Q:", "\\\\invented\\\\notes.txt"), "drive_path"),
])
def test_uri_and_extended_path_spellings_are_reported(parts, kind):
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    assert list(copy.findings("file", "".join(parts), rules)) == [f"PRIVATE_DATA file:1 {kind}"]


@pytest.mark.parametrize("parts", [
    ("file://", "/home/", "you/notes.txt"),
    ("file://", "localhost", "/Users/", "YourName"),
    ("\\\\?\\", "Q:\\example\\notes.txt"),
    ("\\\\\\\\?\\\\", "Q:\\\\example\\\\notes.txt"),
    ("https://example.invalid", "/home/", "invented"),
])
def test_allowed_uri_and_extended_path_spellings_pass(parts):
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    assert list(copy.findings("file", "".join(parts), rules)) == []


@pytest.mark.parametrize(("parts", "kind"), [
    (("file://", "/home/", "%C3%A9mile/notes.txt"), "home_path"),
    (("file://", "/%55sers/", "Invented%20Name"), "home_path"),
    (("file://", "localhost", "/home/", "%e3%81%82"), "home_path"),
    (("file://", "invented-server", "/share/notes.txt"), "unc_path"),
    (("file://", "invented%2Dserver", "/share"), "unc_path"),
    (("file:////", "invented-server", "/share"), "unc_path"),
    (("file:///", "Q%3A/invented/notes.txt"), "drive_path"),
])
def test_file_uris_are_read_decoded(parts, kind):
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    assert list(copy.findings("file", "see " + "".join(parts), rules)) == [f"PRIVATE_DATA file:1 {kind}"]


@pytest.mark.parametrize("parts", [
    ("file://", "/home/", "%79ou/notes.txt"),
    ("file://", "/tmp/", "a%0Ab%20c"),
    ("file:///", "Q:/example/a%20b.txt"),
    ("https://example.invalid", "/home/", "%C3%A9mile"),
    ("profile://invented-server", "/share"),
])
def test_other_uris_stay_as_written(parts):
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    assert list(copy.findings("file", "see " + "".join(parts) + "\nnext", rules)) == []


@pytest.mark.parametrize(("parts", "kind"), [
    (("file:///", "Q:", "/example%20notes/report.txt"), "drive_path"),
    (("file:///", "Q%3A/example%20notes/report.txt"), "drive_path"),
    (("file:///", "Q%3A/example%28old%29/report.txt"), "drive_path"),
    (("file://", "/home/", "%79ou%20Invented"), "home_path"),
])
def test_decoding_never_hides_a_path_that_a_placeholder_only_begins(parts, kind):
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    assert list(copy.findings("file", "".join(parts), rules)) == [f"PRIVATE_DATA file:1 {kind}"]


# Every path example in every spelling. Positives are reported, allowed ones are not.
DRIVE, BS = "J" + ":/", chr(92)
POSITIVE_PATHS = [
    ("drive_path", DRIVE + "invented/place"),
    ("shell_drive_path", "/j" + "/invented/place"),
    ("shell_drive_path", "/mnt/" + "j/invented"),
    ("shell_drive_path", "/cygdrive/" + "j/invented"),
    ("home_path", "/home" + "/invented"),
    ("home_path", "/Users" + "/Invented"),
    ("home_path", "~inv" + "ented/"),
    ("dashed_path", "projects/J-" + "-invented-place"),
    ("unc_path", "//inv" + "ented/share"),
    ("unc_path", BS * 2 + "invented" + BS + "share"),
    ("unc_path", BS * 4 + "invented" + BS * 2 + "share"),
    ("drive_path", BS * 2 + "?" + BS + "J" + ":" + BS + "invented" + BS + "notes.txt"),
    # An escaped separator in a written path is part of a folder's name, not a way below a placeholder.
    ("drive_path", DRIVE + "example%2F2026/report.txt"),
    ("drive_path", DRIVE + "example%5C2026/report.txt"),
]
ALLOWED_PATHS = [DRIVE + tail for tail in ("example", "Users/you", "Users/YourName/notes", "path/to",
                                          "src/cognia", "Cognia", "cognia-backup-1")] + [
    "C" + ":/Program Files/Git", "C" + ":/Windows", "/home/you", "/Users/YourName", "/home/user", "/home/runner", "/j/example",
    BS * 2 + "?" + BS + "J" + ":" + BS + "example" + BS + "notes.txt",
]


def spellings(path):
    """{name: text}: the path as written, and as each kind of file URI where it can be one."""
    # In prose a path ends at a space, so one with a space is written quoted.
    written = f"`{path}`" if " " in path else path
    forms = {"plain": written, "punctuated": f"see {written}.", "bracketed": f"({written})",
             "linked": f"[x]({written})", "quoted": f'"{path}",'}
    if path.startswith(("/", DRIVE, "C" + ":/", "projects/")):
        # A share names a server as the authority; every other path follows an empty one or localhost.
        share = path.startswith("//")
        root = ("file:" if share else "file:///") + quote(path if share else path.lstrip("/"), safe="/:~")
        forms |= {"uri": root, "space": root + "/a%20b.txt", "non-ascii": root + "/%C3%A9.txt",
                  "parenthesis": root + "/%28old%29.txt", "uri linked": f"[x]({root})",
                  "uri punctuated": f"see {root}.", "uri comma": f"{root}, then",
                  "uri angle": f"<{root}>"}
        forms |= ({"four slashes": "file://" + path} if share else
                  {"localhost": root.replace("file:///", "file://localhost/")})
    return forms


def test_every_path_example_in_every_spelling():
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")

    def found(text):
        return [finding.rsplit(" ", 1)[1] for finding in copy.findings("x", text, rules)]

    missed = [(name, text) for kind, path in POSITIVE_PATHS
              for name, text in spellings(path).items() if kind not in found(text)]
    reported = [(name, text) for path in ALLOWED_PATHS
                for name, text in spellings(path).items() if found(text)]
    assert (missed, reported) == ([], [])


@pytest.mark.parametrize("uri", [
    DRIVE + "example%20notes/report.txt", DRIVE.replace(":", "%3A") + "example%28old%29/report.txt",
    "home/you%20Invented", "home/you%20Invented/notes", "Users/%79ou%20Invented",
    "tmp/" + DRIVE + "invented%29",
])
def test_an_encoded_character_belongs_to_the_path(uri):
    rules = copy.privacy_rules(HERE / "git_copy.privacy.toml")
    assert list(copy.findings("x", "[x](file:///" + uri + ")", rules))
