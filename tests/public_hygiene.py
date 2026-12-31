"""Scan everything that becomes public for private shapes, denied names and work-step labels.

Shape patterns, allow rules and the deny list format are those of ops/lead/tools/git_copy.py, so
there is one rule set. The scope is tests/fixtures/public_hygiene_scope.toml.

    python -B tests/public_hygiene.py --repo DIR --base SHA --candidate SHA --deny FILE
        --body FILE --title TEXT --tag NAME --annotation TEXT --archive FILE [--receipt FILE]

Exit 0: clean. 1: findings. 2: refused (a surface, the deny list or a decoding is missing).
Output names categories, counts and positions; never matched text or a matched name.
"""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from fnmatch import fnmatchcase
import functools
import gzip
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tomllib
import unicodedata
from typing import NamedTuple
import zipfile

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / "ops" / "lead" / "tools"  # not part of the source archive
SCOPE = HERE / "fixtures" / "public_hygiene_scope.toml"
SHOWN = 20          # positions printed per category
DEPTH = 4           # archives inside archives
PARALLEL = 500_000  # characters from which worker processes pay off


class Refused(Exception):
    """The scan cannot vouch for its input. The message must be safe to print."""


class Item(NamedTuple):
    surface: str
    where: str      # a position that identifies no matched text
    text: str
    name: str = ""  # tracked path, only for the suite's own reports


class Finding(NamedTuple):
    category: str
    surface: str
    where: str
    line: int
    name: str


@functools.cache
def shared():
    spec = importlib.util.spec_from_file_location("public_hygiene_git_copy", TOOLS / "git_copy.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_scope(path=SCOPE):
    with path.open("rb") as handle:
        return tomllib.load(handle)


def decode(data, where):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Refused(f"unsupported text decoding: {where}") from None
    if "\0" in text:
        raise Refused(f"unsupported text decoding: {where}")
    return text


def _scan_shard(items, surfaces, shapes, deny, label, allowed):
    found = []
    for item in items:
        rule = surfaces[item.surface]
        hits = set()
        if rule["private"]:
            text = unicodedata.normalize("NFC", item.text)
            likely = [shape for shape in shapes if shape[1].search(item.text)]
            if likely:
                for finding in shared().findings("-", item.text, likely):
                    location, kind = finding.removeprefix("PRIVATE_DATA ").rsplit(" ", 1)
                    hits.add((kind, int(location.rsplit(":", 1)[1])))
            for kind, rx in deny:
                hits.update((kind, text.count("\n", 0, m.start()) + 1) for m in rx.finditer(text))
        if rule["labels"]:
            hits.update(("work_step_label", item.text.count("\n", 0, m.start()) + 1)
                        for m in label.finditer(item.text) if m.group() not in allowed)
        found.extend(Finding(kind, item.surface, item.where, line, item.name) for kind, line in hits)
    return found


def scan(items, *, scope=None, deny=()):
    """[Finding] of the items under the surface table; deny is git_copy.deny_rules output."""
    scope = scope or load_scope()
    shapes = shared().privacy_rules(TOOLS / "git_copy.privacy.toml")
    args = (scope["surfaces"], shapes, list(deny), re.compile(scope["labels"]["pattern"]),
            frozenset(scope["labels"]["allow"]))
    workers = min(8, os.cpu_count() or 1)
    if workers < 2 or sum(len(item.text) for item in items) < PARALLEL:
        found = _scan_shard(items, *args)
    else:
        shards = [[] for _ in range(workers)]
        sizes = [0] * workers
        for item in sorted(items, key=lambda item: -len(item.text)):
            smallest = sizes.index(min(sizes))
            shards[smallest].append(item)
            sizes[smallest] += len(item.text)
        with ProcessPoolExecutor(workers) as pool:
            jobs = [pool.submit(_scan_shard, shard, *args) for shard in shards]
            found = [finding for job in jobs for finding in job.result()]
    return sorted(found)


def git(repo, *args, data=None):
    env = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_OPTIONAL_LOCKS="0")
    done = subprocess.run(["git", "-C", str(repo), "-c", "core.quotePath=false", *args],
                          input=data, capture_output=True, env=env, timeout=300)
    if done.returncode:
        raise Refused(f"git {args[0]} failed")
    return done.stdout


def names_of(raw):
    return [decode(part, "a path") for part in raw.split(b"\0") if part.strip(b"\n")]


def working_tree_items(repo):
    """Tracked names and their current content, for the product suite."""
    items = []
    for number, name in enumerate(names_of(git(repo, "ls-files", "-z", "--deduplicate")), 1):
        items.append(Item("tracked_names", f"#{number}", name, name))
        path = repo / name
        if path.is_file():  # a deleted or redirected entry has no content of its own
            items.append(Item("tracked_text", f"#{number}", decode(path.read_bytes(), f"tracked #{number}"), name))
    return items


def tree_items(repo, candidate, readme_names):
    """Tracked names and blobs of the candidate, numbered in `git ls-tree -r` order."""
    entries = []
    for record in git(repo, "ls-tree", "-r", "-z", "--full-tree", candidate).split(b"\0"):
        if record:
            meta, name = record.split(b"\t", 1)
            _, kind, sha = meta.split()
            if kind != b"blob":
                raise Refused("the tree holds an entry that is not a file")
            entries.append((decode(name, "a path"), sha))
    output = io.BytesIO(git(repo, "cat-file", "--batch",
                            data=b"".join(sha + b"\n" for _, sha in entries)))
    items = []
    for number, (name, _) in enumerate(entries, 1):
        size = int(output.readline().split()[2])
        text = decode(output.read(size), f"tracked #{number}")
        output.read(1)
        items.append(Item("tracked_names", f"#{number}", name, name))
        items.append(Item("tracked_text", f"#{number}", text, name))
        if fnmatchcase(name.rsplit("/", 1)[-1].casefold(), readme_names):
            items.append(Item("readme", f"tracked #{number}", text, name))
    return items


def commit_items(repo, base, candidate):
    """Messages, identities, paths and added/removed lines of base..candidate, merges per parent."""
    span = f"{base}..{candidate}"
    log = ("log", "--no-show-signature", "--encoding=UTF-8", "--diff-merges=separate", "--no-renames")
    fields = git(repo, "log", "--no-show-signature", "--encoding=UTF-8", "-z",
                 "--format=%H%x00%an <%ae>%x00%cn <%ce>%x00%B", span).split(b"\0")
    items = []
    for sha, author, committer, message in zip(*[iter(fields)] * 4):
        where = f"commit {sha[:12].decode('ascii')}"
        for part, data in (("author", author), ("committer", committer), ("message", message)):
            items.append(Item("commit_text", f"{where} {part}", decode(data, where)))
    if not items:
        return []
    paths = names_of(git(repo, *log, "--name-only", "-z", "--format=", span))
    items.extend(Item("commit_text", f"outgoing path #{number}", name)
                 for number, name in enumerate(dict.fromkeys(p.lstrip("\n") for p in paths), 1))
    patch = git(repo, *log, "-p", "-U0", "--text", "--no-color", "--no-ext-diff", "--no-textconv",
                "--format=%x01%H", span)
    sides = {}
    sha, old, new = "", 0, 0
    for line in patch.split(b"\n"):
        if old or new:
            if line.startswith(b"-"):
                sides.setdefault((sha, "commit_removed"), []).append(line[1:])
                old -= 1
            elif line.startswith(b"+"):
                sides.setdefault((sha, "commit_added"), []).append(line[1:])
                new -= 1
        elif line.startswith(b"\x01"):
            sha = line[1:13].decode("ascii")
        elif match := re.match(rb"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@", line):
            old, new = (int(count) if count is not None else 1 for count in match.groups())
    for (sha, surface), lines in sides.items():
        where = f"commit {sha} {surface.removeprefix('commit_')} lines"
        items.append(Item(surface, where, decode(b"\n".join(lines), where)))
    return items


def archive_items(data, readme_names, where="archive", name="", depth=0):
    """Names and text of an archive and of every archive or gzip stream inside it."""
    if depth > DEPTH:
        raise Refused(f"archives nested too deeply: {where}")

    def member(number, member_name, content):
        inner = f"{where} member #{number}"
        yield Item("archive_names", inner, member_name)
        if content is not None:
            yield from archive_items(content, readme_names, inner, member_name, depth + 1)

    try:
        if data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if archive.comment:
                    yield Item("archive_text", f"{where} comment", decode(archive.comment, where))
                for number, info in enumerate(archive.infolist(), 1):
                    if info.comment:
                        yield Item("archive_text", f"{where} member #{number} comment",
                                   decode(info.comment, where))
                    yield from member(number, info.filename,
                                      None if info.is_dir() else archive.read(info))
            return
        if data.startswith(b"\x1f\x8b"):
            yield from archive_items(gzip.decompress(data), readme_names, where, name, depth + 1)
            return
        if data[257:262] == b"ustar":
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
                for number, info in enumerate(archive, 1):
                    for extra in (info.uname, info.gname, info.linkname, *info.pax_headers.values()):
                        if extra:
                            yield Item("archive_names", f"{where} member #{number} header", extra)
                    if not (info.isfile() or info.isdir() or info.issym() or info.islnk()):
                        raise Refused(f"unsupported archive entry: {where} member #{number}")
                    yield from member(number, info.name,
                                      archive.extractfile(info).read() if info.isfile() else None)
            return
    except Refused:
        raise
    except Exception as error:  # damaged, encrypted or unknown compression
        raise Refused(f"unreadable archive ({type(error).__name__}): {where}") from None
    if depth == 0:
        raise Refused(f"not a zip or tar archive: {where}")
    text = decode(data, where)
    yield Item("archive_text", where, text)
    if fnmatchcase(name.rsplit("/", 1)[-1].casefold(), readme_names):
        yield Item("readme", where, text)


def release_items(args, scope):
    """All surfaces of one release, and the digests that bind a reader's approval to them."""
    readme_names = scope["labels"]["readme_names"]
    candidate = git(args.repo, "rev-parse", "--verify", f"{args.candidate}^{{commit}}").decode().strip()
    base = git(args.repo, "rev-parse", "--verify", f"{args.base}^{{commit}}").decode().strip()
    tree = git(args.repo, "rev-parse", f"{candidate}^{{tree}}").decode().strip()
    items = tree_items(args.repo, candidate, readme_names)
    items += commit_items(args.repo, base, candidate)
    bound = {"base": base, "candidate": candidate, "tree": tree, "archives": []}
    for number, path in enumerate(args.archive or [], 1):
        data = path.read_bytes()
        bound["archives"].append(hashlib.sha256(data).hexdigest())
        items.append(Item("archive_names", f"archive {number} file name", path.name))
        items += archive_items(data, readme_names, f"archive {number}")
    if args.body:
        data = args.body.read_bytes()
        bound["body"] = hashlib.sha256(data).hexdigest()
        items.append(Item("release_body", "release body", decode(data, "release body")))
    for surface, value in (("tag_name", args.tag), ("tag_annotation", args.annotation),
                           ("tag_title", args.title)):
        if value:
            bound[surface] = value
            items.append(Item(surface, surface.replace("_", " "), value))
    present = {item.surface for item in items if item.text.strip()}
    # A range may remove or add nothing; the other surfaces cannot be empty.
    if "commit_text" in present:
        present |= {"commit_added", "commit_removed"}
    missing = [surface for surface in scope["surfaces"] if surface not in present]
    if missing:
        raise Refused("missing required surface: " + ", ".join(missing))
    return items, bound


def report(findings, out=print):
    counts = Counter(finding.category for finding in findings)
    for category, count in sorted(counts.items()):
        out(f"{category}: {count}")
        for finding in [f for f in findings if f.category == category][:SHOWN]:
            out(f"  {finding.surface} {finding.where} line {finding.line}")
        if count > SHOWN:
            out(f"  ... {count - SHOWN} more")
    return dict(counts)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--base", required=True, help="what the public branch already has")
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--deny", type=Path, required=True, help="private deny list, git_copy.py format")
    parser.add_argument("--body", type=Path)
    parser.add_argument("--title")
    parser.add_argument("--tag")
    parser.add_argument("--annotation")
    parser.add_argument("--archive", type=Path, action="append")
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args(argv)
    receipt = {"verdict": "REFUSED"}
    try:
        scope = load_scope()
        try:
            deny = shared().deny_rules(args.deny, TOOLS / "git_copy.deny.example")
        except (OSError, ValueError, re.error):
            raise Refused("deny list is missing, empty, still the example or malformed") from None
        items, bound = release_items(args, scope)
        findings = scan(items, scope=scope, deny=deny)
        receipt = {"verdict": "FINDINGS" if findings else "PASS", **bound,
                   "scanned": dict(Counter(item.surface for item in items)),
                   "findings": report(findings),
                   "deny_sha256": digest(args.deny),
                   "rules_sha256": [digest(path) for path in (
                       Path(__file__), SCOPE, TOOLS / "git_copy.py", TOOLS / "git_copy.privacy.toml")]}
        status = 1 if findings else 0
    except Refused as error:
        print(f"REFUSED {error}")
        status = 2
    except Exception as error:  # a message could carry a private path
        print(f"REFUSED scanner error: {type(error).__name__}")
        status = 2
    if args.receipt:
        args.receipt.write_text(json.dumps(receipt, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"PUBLIC_HYGIENE {receipt['verdict']}")
    return status


if __name__ == "__main__":
    sys.exit(main())
