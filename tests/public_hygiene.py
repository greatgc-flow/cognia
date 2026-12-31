"""Scan everything that becomes public for private shapes, denied names and work-step labels.

Shape patterns, allow rules and the deny list format are those of ops/lead/tools/git_copy.py, so
there is one rule set. The scope is tests/fixtures/public_hygiene_scope.toml.

    python -B tests/public_hygiene.py --repo DIR --base SHA --candidate SHA --deny FILE
        --body FILE --title TEXT --tag NAME --annotation TEXT --archive FILE [--receipt FILE]
    python -B tests/public_hygiene.py --verify-receipt FILE --candidate SHA --tag NAME --title TEXT
    python -B tests/public_hygiene.py --repo DIR --tag NAME --verify-tag RECEIPT  (before the tag push)

Exit 0: clean. 1: findings. 2: refused (a surface, the deny list or a decoding is missing).
Output names categories, counts and positions; never matched text or a matched name.
Whatever the scan cannot account for, it refuses.

Known limit: outgoing lines are read hunk by hunk, without the unchanged lines around them. A denied
term split between a changed and an unchanged line and taken out again within the same range is not
seen, nor is a comment that opens outside a style-sheet hunk; the privacy reader reads the patch.
"""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from fnmatch import fnmatchcase
import functools
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import struct
import tarfile
import tomllib
import unicodedata
from typing import NamedTuple
import zipfile
import zlib

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / "ops" / "lead" / "tools"  # not part of the source archive
SCOPE = HERE / "fixtures" / "public_hygiene_scope.toml"
SHOWN = 20          # positions printed per category
DEPTH = 4           # archives inside archives
PARALLEL = 500_000  # characters from which worker processes pay off
# Every setting of ours that changes what `git log` prints is fixed here, not inherited.
GIT_PINS = ("core.quotePath=false", "diff.interHunkContext=0", "diff.noprefix=false",
            "diff.mnemonicPrefix=false", "diff.suppressBlankEmpty=false", "diff.relative=false",
            "diff.submodule=short", "log.showRoot=true", "log.showSignature=false")
DIFF_FLAGS = ("--root", "--diff-merges=separate", "--no-renames", "--no-color", "--no-ext-diff",
              "--no-textconv", "--no-relative", "--inter-hunk-context=0", "--src-prefix=a/",
              "--dst-prefix=b/", "--diff-algorithm=myers", "--no-indent-heuristic", "--submodule=short",
              "--ignore-submodules=none", "-O/dev/null")
PATCH_HEADERS = (b"index ", b"new file mode ", b"deleted file mode ",
                 b"old mode ", b"new mode ", b"\\ No newline")
ZIP_EXTRAS = {0x0001, 0x000A, 0x5455, 0x7875}  # sizes, times and numeric owners only
TAR_TEXT = ((345, 500), (0, 100), (157, 257), (265, 297), (297, 329))  # prefix, name, link, owners


class Refused(Exception):
    """The scan cannot vouch for its input. The message must be safe to print."""


class Item(NamedTuple):
    surface: str
    where: str      # a position that identifies no matched text
    text: str
    name: str = ""  # tracked path, archive member path or full commit id
    file: str = ""  # the path of outgoing lines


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
    # A bytecode folder under ops/lead would count as an unexpected file of the lead copy.
    setting = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = setting
    return module


def load_scope():
    with SCOPE.open("rb") as handle:
        return tomllib.load(handle)


def decode(data, where):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Refused(f"unsupported text decoding: {where}") from None
    if "\0" in text:
        raise Refused(f"unsupported text decoding: {where}")
    return text


def line_of(text, position):
    """The line number as str.splitlines counts, which is how the shared rules number lines."""
    return len((text[:position] + "x").splitlines())


def _scan_shard(items, surfaces, shapes, deny, label, allowed):
    found = []
    for item in items:
        rule = surfaces[item.surface]
        hits = set()
        if rule["private"]:
            plain = shared().plain_uris(item.text)
            likely = [shape for shape in shapes if shape[1].search(plain)]
            if likely:
                for finding in shared().findings("-", item.text, likely):
                    location, kind = finding.removeprefix("PRIVATE_DATA ").rsplit(" ", 1)
                    hits.add((kind, int(location.rsplit(":", 1)[1])))
            texts = {unicodedata.normalize("NFC", text) for text in (item.text, plain)}
            for kind, rx in deny:
                number = re.search(r"deny list line (\d+)", kind)
                kind = f"deny:line {number[1]}" if number else "deny:unnumbered"
                hits.update((kind, line_of(text, m.start())) for text in texts for m in rx.finditer(text))
        if rule["labels"]:
            hits.update(("work_step_label", line_of(item.text, m.start()))
                        for m in label.finditer(item.text) if m.group() not in allowed)
        found.extend(Finding(kind, item.surface, item.where, line, item.name) for kind, line in hits)
    return found


def member_path(name):
    return name.replace("\\", "/").removeprefix("./")


def is_member(path, item):
    """Whether the item holds the tracked file `path`: itself, or the source archive's copy of it."""
    return item.surface in ("tracked_text", "readme", "archive_text") and item.name == path


def excuses(item, number, category, reviewed, syntax):
    """Line `number` without what a scope entry excuses for this category, and the entries that did."""
    used = []
    text = item.text
    for index, entry in enumerate(syntax, 1):
        if entry["category"] == category and fnmatchcase(member_path(item.file or item.name), entry["files"]):
            def cut(match, key=("syntax", index)):
                if match.group("skip") is not None:  # a comment or a string is not the syntax
                    return match.group()
                used.append(key)
                return ""
            text = entry["rx"].sub(cut, text)  # patterns stay within a line, so numbers hold
    line = text.splitlines()[number - 1]
    for index, entry in enumerate(reviewed, 1):
        if entry["category"] == category and entry["line"] == number and is_member(entry["file"], item):
            def drop(match, wanted=entry["sha256"], key=("reviewed", index)):
                if text_digest(match.group()) != wanted:
                    return match.group()
                used.append(key)
                return ""
            line = entry["rx"].sub(drop, line)
    return line, used


def git_line(text, number):
    """The line as Git has it, ending at a line feed only, that holds line `number` of the rules."""
    start = len("".join(text.splitlines(keepends=True)[:number - 1]))
    return text.split("\n")[text.count("\n", 0, start)]


def scan(items, *, scope=None, deny=(), expect=()):
    """[Finding] of the items under the surface table; deny is git_copy.deny_rules output.

    `expect` names the scope lists ("reviewed", "history", "syntax") whose every entry must still
    apply to the tracked file or commit it names.
    """
    scope = scope or load_scope()
    shapes = shared().privacy_rules(TOOLS / "git_copy.privacy.toml")
    by_kind = {shape[0]: shape for shape in shapes}
    history = scope.get("history", [])
    reviewed = [{**entry, "rx": by_kind[entry["category"]][1]} for entry in scope.get("reviewed", [])]
    syntax = [{**entry, "rx": re.compile(f"(?P<skip>{entry.get('skip', '(?!)')})|(?:{entry['pattern']})")}
              for entry in scope.get("syntax", [])]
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
    by_position = {(item.surface, item.where): item for item in items}
    used = set()
    kept = []
    for finding in found:
        if finding.category in by_kind:
            item = by_position[finding.surface, finding.where]
            rest, applied = excuses(item, finding.line, finding.category, reviewed, syntax)
            if applied and not any(shared().findings("-", rest, [by_kind[finding.category]])):
                if item.surface in ("tracked_text", "commit_added", "commit_removed"):
                    used.update(applied)  # an archive copy alone does not keep an entry current
                continue
        kept.append(finding)
    accepted = {(entry["commit"], entry["category"]): number for number, entry in enumerate(history, 1)}
    def outgoing_line(finding):
        return finding.category, git_line(by_position[finding.surface, finding.where].text, finding.line)

    remaining, reviewed_lines = [], set()
    for finding in kept:
        number = accepted.get((finding.name, finding.category))
        if number and finding.surface == "commit_added":
            used.add(("history", number))
            reviewed_lines.add(outgoing_line(finding))
        else:
            remaining.append(finding)
    # Taking an accepted line out again, byte for byte, shows nothing that was not reviewed.
    kept = [finding for finding in remaining
            if finding.surface != "commit_removed" or outgoing_line(finding) not in reviewed_lines]
    for kind, entries in (("reviewed", reviewed), ("history", history), ("syntax", syntax)):
        if kind in expect:
            kept.extend(Finding("stale_scope_entry", "scope", f"{kind} #{number}", 0, "")
                        for number in range(1, len(entries) + 1) if (kind, number) not in used)
    return sorted(kept)


def git(repo, *args, data=None):
    env = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_OPTIONAL_LOCKS="0")
    for name in ("GIT_DIFF_OPTS", "GIT_EXTERNAL_DIFF"):
        env.pop(name, None)
    pins = [part for pin in GIT_PINS for part in ("-c", pin)]
    done = subprocess.run(["git", "-C", str(repo), *pins, *args],
                          input=data, capture_output=True, env=env, timeout=300)
    if done.returncode:
        raise Refused(f"git {args[0]} failed")
    return done.stdout


def names_of(raw):
    return [decode(part, "a path") for part in raw.split(b"\0") if part.strip(b"\n")]


def readme_item(name, text, where):
    return Item("readme", where, text, name)


def require_readmes(items, readmes):
    absent = len(set(readmes) - {item.name for item in items if item.surface == "readme"})
    if absent:
        raise Refused(f"missing required surface: {absent} listed README file(s)")


def working_tree_items(repo, readmes):
    """Tracked names and their current content by tracked mode, for the product suite."""
    entries = {}
    for record in git(repo, "ls-files", "-s", "-z").split(b"\0"):
        if record:
            meta, name = record.split(b"\t", 1)
            entries[decode(name, "a path")] = meta.split()[0]
    root = repo.resolve()
    items = []
    for number, (name, mode) in enumerate(entries.items(), 1):
        where = f"#{number}"
        items.append(Item("tracked_names", where, name, name))
        if mode not in (b"100644", b"100755", b"120000"):
            raise Refused(f"tracked {where} is not a file")
        path = root / name
        linked = mode == b"120000" and path.is_symlink()  # without symlinks it is a regular file
        place = path.parent if linked else path  # a link's own text is read, never its target
        if (not (linked or path.is_file())
                or os.path.normcase(place.resolve()) != os.path.normcase(place)):
            raise Refused(f"tracked {where} is missing or redirected")
        data = os.fsencode(os.readlink(path)) if linked else path.read_bytes()
        text = decode(data, f"tracked {where}")
        items.append(Item("tracked_text", where, text, name))
        if name in readmes:
            items.append(readme_item(name, text, f"tracked {where}"))
    require_readmes(items, readmes)
    return items


def blobs(repo, commit):
    """[(path, bytes)] of a commit, in `git ls-tree -r` order."""
    entries = []
    for record in git(repo, "ls-tree", "-r", "-z", "--full-tree", commit).split(b"\0"):
        if record:
            meta, name = record.split(b"\t", 1)
            _, kind, sha = meta.split()
            if kind != b"blob":
                raise Refused("the tree holds an entry that is not a file")
            entries.append((decode(name, "a path"), sha))
    output = io.BytesIO(git(repo, "cat-file", "--batch",
                            data=b"".join(sha + b"\n" for _, sha in entries)))
    result = []
    for name, _ in entries:
        size = int(output.readline().split()[2])
        result.append((name, output.read(size)))
        output.read(1)
    return result


def tree_items(repo, candidate, readmes):
    """Tracked names and blobs of the candidate."""
    items = []
    for number, (name, data) in enumerate(blobs(repo, candidate), 1):
        text = decode(data, f"tracked #{number}")
        items.append(Item("tracked_names", f"#{number}", name, name))
        items.append(Item("tracked_text", f"#{number}", text, name))
        if name in readmes:
            items.append(readme_item(name, text, f"tracked #{number}"))
    require_readmes(items, readmes)
    return items


def identity(raw):
    """"name <email> seconds zone" without the time."""
    return raw.rsplit(b" ", 2)[0]


def commit_objects(repo, span):
    """Identities and message of each outgoing commit, read from the raw object."""
    shas = git(repo, "rev-list", span).split()
    output = io.BytesIO(git(repo, "cat-file", "--batch", data=b"".join(sha + b"\n" for sha in shas)))
    items = []
    for sha in shas:
        size = int(output.readline().split()[2])
        head, _, message = output.read(size).partition(b"\n\n")
        output.read(1)
        sha = sha.decode("ascii")
        where = f"commit {sha[:12]}"
        headers = [line.split(b" ", 1) for line in head.split(b"\n")]
        if any(header[0] not in (b"tree", b"parent", b"author", b"committer") for header in headers):
            raise Refused(f"unscanned header in {where}")
        for key, value in headers:
            if key in (b"author", b"committer"):
                part = key.decode("ascii")
                items.append(Item("commit_text", f"{where} {part}", decode(identity(value), where), sha))
        items.append(Item("commit_text", f"{where} message", decode(message, where), sha))
    return shas, items


def patch_lines(patch, known):
    """{(commit, surface, path, hunk): [line]} of a -U0 patch; a line not accounted for refuses."""
    sides = {}
    sha, path, hunk, old, new = "", "", 0, 0, 0
    for line in patch.split(b"\n"):
        if old or new:
            if old and line.startswith(b"-"):
                sides.setdefault((sha, "commit_removed", path, hunk), []).append(line[1:])
                old -= 1
            elif new and line.startswith(b"+"):
                sides.setdefault((sha, "commit_added", path, hunk), []).append(line[1:])
                new -= 1
            elif not line.startswith(b"\\ "):
                raise Refused("unexpected line in an outgoing diff")
        elif line.startswith(b"\x01"):
            sha = line[1:].decode("ascii")
            if sha.encode() not in known:
                raise Refused("unexpected commit in an outgoing diff")
        elif line.startswith(b"@@ "):
            match = re.match(rb"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@", line)
            if not match or not sha:
                raise Refused("unexpected hunk in an outgoing diff")
            old, new = (int(count) if count is not None else 1 for count in match.groups())
            hunk += 1
        elif line.startswith(b"diff --git "):
            path = ""
        elif line.startswith((b"--- ", b"+++ ")):  # the destination wins; a deletion keeps the source
            named = line[4:].rstrip(b"\t").strip(b'"').decode("utf-8", "replace")
            path = path if named == "/dev/null" else named[2:]
        elif line and not line.startswith(PATCH_HEADERS):
            raise Refused("unexpected line in an outgoing diff")
    if old or new:
        raise Refused("an outgoing diff is cut short")
    return sides


def commit_items(repo, base, candidate):
    """Messages, identities, paths and added/removed lines of base..candidate, merges per parent.

    A removed line that the base tree holds is public already and is not listed.
    """
    span = f"{base}..{candidate}"
    shas, items = commit_objects(repo, span)
    if not items:
        return []
    paths = names_of(git(repo, "log", *DIFF_FLAGS, "--name-only", "-z", "--format=", span))
    items.extend(Item("commit_text", f"outgoing path #{number}", name)
                 for number, name in enumerate(dict.fromkeys(p.lstrip("\n") for p in paths), 1))
    patch = git(repo, "log", *DIFF_FLAGS, "-p", "-U0", "--text", "--format=%x01%H", span)
    public = {line for _, data in blobs(repo, base) for line in data.split(b"\n")}
    for number, ((sha, surface, file, _), lines) in enumerate(patch_lines(patch, set(shas)).items(), 1):
        where = f"commit {sha[:12]} {surface.removeprefix('commit_')} lines (part {number})"
        if surface == "commit_removed":
            lines = [line for line in lines if line not in public]
        if lines:
            items.append(Item(surface, where, decode(b"\n".join(lines), where), sha, file))
    return items


def check_extra(extra, where):
    while extra:
        if len(extra) < 4:
            raise Refused(f"unaccounted archive data: {where}")
        kind, size = struct.unpack("<HH", extra[:4])
        if kind not in ZIP_EXTRAS or len(extra) < 4 + size:
            raise Refused(f"unsupported archive metadata: {where}")
        extra = extra[4 + size:]


def check_zip(data, archive, where):
    """Every byte belongs to a member that is read, the directory or the comment."""
    refused = Refused(f"unaccounted archive data: {where}")
    position = 0
    for info in sorted(archive.infolist(), key=lambda info: info.header_offset):
        if (info.header_offset != position or data[position:position + 4] != b"PK\x03\x04"
                or info.flag_bits & 1 or "\0" in info.orig_filename):
            raise refused
        name, extra = struct.unpack("<HH", data[position + 26:position + 30])
        start = position + 30 + name + extra
        check_extra(data[start - extra:start], where)
        check_extra(info.extra, where)
        body = data[start:start + info.compress_size]
        if info.compress_type == zipfile.ZIP_DEFLATED:
            stream = zlib.decompressobj(-zlib.MAX_WBITS)
            stream.decompress(body)
            if not stream.eof or stream.unused_data:
                raise refused
        elif info.compress_type != zipfile.ZIP_STORED or info.compress_size != info.file_size:
            raise refused
        if info.is_dir() and info.file_size:
            raise refused
        position = start + info.compress_size
        if info.flag_bits & 8:  # sizes follow the data
            position += 16 if data[position:position + 4] == b"PK\x07\x08" else 12
    if position != archive.start_dir:
        raise refused
    for info in archive.infolist():
        if data[position:position + 4] != b"PK\x01\x02":
            raise refused
        position += 46 + sum(struct.unpack("<HHH", data[position + 28:position + 34]))
    if data[position:position + 4] != b"PK\x05\x06" or position + 22 + len(archive.comment) != len(data):
        raise refused


def gunzip(data, where):
    """(original name, comment, content) of a single gzip stream with nothing after it."""
    refused = Refused(f"unaccounted archive data: {where}")
    if data[2:3] != b"\x08" or data[3] & 0xE4:  # reserved flags and the free extra field
        raise refused
    flags, position, fields = data[3], 10, []
    for flag in (0x08, 0x10):
        value = b""
        if flags & flag:
            end = data.index(0, position)
            value, position = data[position:end], end + 1
        fields.append(decode(value, where))
    position += 2 if flags & 0x02 else 0
    stream = zlib.decompressobj(-zlib.MAX_WBITS)
    content = stream.decompress(data[position:])
    trailer = struct.pack("<II", zlib.crc32(content), len(content) & 0xFFFFFFFF)
    if not stream.eof or stream.unused_data != trailer:
        raise refused
    return fields[0], fields[1], content


def tar_headers(data, where):
    """The text of every header as written, which extension records may override for a reader."""
    position = 0
    while any(block := data[position:position + 512]):
        info = tarfile.TarInfo.frombuf(block, "utf-8", "surrogateescape")
        fields = []
        for start, end in TAR_TEXT:
            value, _, rest = block[start:end].partition(b"\0")
            if any(rest):
                raise Refused(f"unaccounted archive data: {where}")
            fields.append(decode(value, where))
        prefix, name, *others = fields
        texts = [f"{prefix}/{name}" if prefix else name, *others]
        position += 512
        if info.type not in (tarfile.LNKTYPE, tarfile.SYMTYPE, tarfile.DIRTYPE, tarfile.CHRTYPE,
                             tarfile.BLKTYPE, tarfile.FIFOTYPE):
            if not info.isreg():  # an extension record
                texts.append(decode(data[position:position + info.size].rstrip(b"\0"), where))
            position += (info.size + 511) // 512 * 512
        yield "\n".join(filter(None, texts))


def wrapper_of(names):
    """The one folder that holds everything, as in a source archive made with a prefix; else ""."""
    names = [member_path(name).rstrip("/") for name in names]
    top = names[0].partition("/")[0] if names else ""
    inside = [name for name in names if name != top]
    return f"{top}/" if inside and all(name.startswith(f"{top}/") for name in inside) else ""


def archive_items(data, readmes, where="archive", name="", depth=0, top=True):
    """Names, metadata and text of an archive and of every archive or gzip stream inside it."""
    if depth > DEPTH:
        raise Refused(f"archives nested too deeply: {where}")

    def member(number, member_name, content, wrapper):
        inner = f"{where} member #{number}"
        yield Item("archive_names", inner, member_name)
        if content is not None:  # only the outermost archive holds the repository root
            yield from archive_items(content, readmes if top else [], inner,
                                     member_path(member_name).removeprefix(wrapper),
                                     depth + 1, False)

    try:
        if data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                check_zip(data, archive, where)
                if archive.comment:
                    yield Item("archive_text", f"{where} comment", decode(archive.comment, where))
                wrapper = wrapper_of(archive.namelist()) if top else ""
                for number, info in enumerate(archive.infolist(), 1):
                    if info.comment:
                        yield Item("archive_text", f"{where} member #{number} comment",
                                   decode(info.comment, where))
                    content = archive.read(info)
                    yield from member(number, info.filename, None if info.is_dir() else content, wrapper)
            return
        if data.startswith(b"\x1f\x8b"):
            original, comment, content = gunzip(data, where)
            if original:
                yield Item("archive_names", f"{where} gzip name", original)
            if comment:
                yield Item("archive_text", f"{where} gzip comment", comment)
            yield from archive_items(content, readmes, where, name, depth + 1, top)
            return
        if data[257:262] == b"ustar":
            for number, text in enumerate(tar_headers(data, where), 1):
                yield Item("archive_names", f"{where} raw header {number}", text)
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
                wrapper = wrapper_of(archive.getnames()) if top else ""
                for number, info in enumerate(archive, 1):
                    extras = (info.uname, info.gname, info.linkname,
                              *(part for pair in info.pax_headers.items() for part in pair))
                    for index, extra in enumerate(filter(None, extras), 1):
                        yield Item("archive_names", f"{where} member #{number} header {index}", extra)
                    if info.issparse() or not (info.isfile() or info.isdir() or info.issym() or info.islnk()):
                        raise Refused(f"unsupported archive entry: {where} member #{number}")
                    content = None
                    if info.isfile():
                        content = archive.extractfile(info).read()
                        end = info.offset_data + info.size
                        if any(data[end:end + -info.size % 512]):
                            raise Refused(f"unaccounted archive data: {where}")
                    yield from member(number, info.name, content, wrapper)
                for index, extra in enumerate(
                        (part for pair in archive.pax_headers.items() for part in pair), 1):
                    yield Item("archive_names", f"{where} global header {index}", extra)
                tail = data[archive.offset:]  # the end marker and its zero padding
                if len(tail) < 1024 or any(tail):
                    raise Refused(f"unaccounted archive data: {where}")
            return
    except Refused:
        raise
    except Exception as error:  # damaged, encrypted or unknown compression
        raise Refused(f"unreadable archive ({type(error).__name__}): {where}") from None
    if depth == 0:
        raise Refused(f"not a zip or tar archive: {where}")
    text = decode(data, where)
    yield Item("archive_text", where, text, name)
    if name in readmes:
        yield readme_item(name, text, where)


def release_items(args, scope):
    """All surfaces of one release, and the digests that bind a reader's approval to them."""
    readmes = [entry["path"] for entry in scope["labels"]["readme"]]
    candidate = git(args.repo, "rev-parse", "--verify", f"{args.candidate}^{{commit}}").decode().strip()
    base = git(args.repo, "rev-parse", "--verify", f"{args.base}^{{commit}}").decode().strip()
    tree = git(args.repo, "rev-parse", f"{candidate}^{{tree}}").decode().strip()
    items = tree_items(args.repo, candidate, readmes)
    items += commit_items(args.repo, base, candidate)
    bound = {"base": base, "candidate": candidate, "tree": tree, "archives": []}
    for number, path in enumerate(args.archive or [], 1):
        data = path.read_bytes()
        bound["archives"].append(hashlib.sha256(data).hexdigest())
        items.append(Item("archive_names", f"archive {number} file name", path.name))
        items += archive_items(data, readmes, f"archive {number}")
    if args.body:
        data = args.body.read_bytes()
        bound["body"] = hashlib.sha256(data).hexdigest()
        items.append(Item("release_body", "release body", decode(data, "release body")))
    for surface, value in (("tag_name", args.tag), ("tag_annotation", args.annotation),
                           ("tag_title", args.title)):
        if value:
            bound[surface] = text_digest(value)
            items.append(Item(surface, surface.replace("_", " "), value))
    if args.tag:  # the identity that `git tag -a` will write
        tagger = decode(identity(git(args.repo, "var", "GIT_COMMITTER_IDENT").strip()), "tagger")
        bound["tagger"] = text_digest(tagger)
        items.append(Item("tag_tagger", "tagger identity", tagger))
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


def text_digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def differences(receipt, wanted):
    """Names of the receipt fields that do not hold the wanted value."""
    wanted = {"verdict": "PASS", **wanted}
    return [key for key, value in wanted.items() if receipt.get(key) != value]


def tag_fields(repo, tag):
    """The receipt fields that the created tag object has to match."""
    head, _, message = git(repo, "cat-file", "tag", f"refs/tags/{tag}").partition(b"\n\n")
    headers = [line.split(b" ", 1) for line in head.split(b"\n")]
    if [header[0] for header in headers] != [b"object", b"type", b"tag", b"tagger"]:
        raise Refused("the tag object holds other headers than git tag -a writes")
    target, kind, name, tagger = (header[1] for header in headers)
    if kind != b"commit":
        raise Refused("the tag does not name a commit")
    return {"candidate": target.decode("ascii"),
            "tag_name": text_digest(decode(name, "tag name")),
            "tagger": text_digest(decode(identity(tagger), "tagger")),
            "tag_annotation": text_digest(decode(message, "tag annotation").rstrip("\n"))}


def verify(args):
    path = args.verify_tag or args.verify_receipt
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
        if args.verify_tag:
            wanted = tag_fields(args.repo, args.tag)
        else:
            wanted = {"candidate": args.candidate, "tag_name": text_digest(args.tag),
                      "tag_title": text_digest(args.title),
                      "tag_annotation": text_digest(args.annotation or args.title)}
        wrong = differences(receipt, wanted)
    except Refused as error:
        print(f"REFUSED {error}")
        return 2
    except Exception as error:  # a message could carry a private path
        print(f"REFUSED scanner error: {type(error).__name__}")
        return 2
    print("PUBLIC_HYGIENE " + (f"MISMATCH {', '.join(wrong)}" if wrong else "MATCH"))
    return 1 if wrong else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path)
    parser.add_argument("--base", help="what the public branch already has")
    parser.add_argument("--candidate")
    parser.add_argument("--deny", type=Path, help="private deny list, git_copy.py format")
    parser.add_argument("--verify-receipt", type=Path, help="compare a receipt with this release")
    parser.add_argument("--verify-tag", type=Path, help="compare a receipt with the created tag object")
    parser.add_argument("--body", type=Path)
    parser.add_argument("--title")
    parser.add_argument("--tag")
    parser.add_argument("--annotation")
    parser.add_argument("--archive", type=Path, action="append")
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args(argv)
    needed = (("repo", "tag") if args.verify_tag else ("candidate", "tag", "title") if args.verify_receipt
              else ("repo", "base", "candidate", "deny"))
    if any(getattr(args, name) is None for name in needed):
        parser.error("required: " + ", ".join(f"--{name}" for name in needed))
    if args.verify_tag or args.verify_receipt:
        return verify(args)
    receipt = {"verdict": "REFUSED"}
    try:
        scope = load_scope()
        try:
            deny = shared().deny_rules(args.deny, TOOLS / "git_copy.deny.example")
        except (OSError, ValueError, re.error):
            raise Refused("deny list is missing, empty, still the example or malformed") from None
        items, bound = release_items(args, scope)
        findings = scan(items, scope=scope, deny=deny, expect=("reviewed", "history", "syntax"))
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
