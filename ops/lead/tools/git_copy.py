"""Mirror the lead's working set or restore it from a clone. See ENV-CHECK.md."""
import argparse
from fnmatch import fnmatchcase
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tomllib
import unicodedata
from urllib.parse import quote, unquote

PKG = Path(__file__).resolve().parents[1]
# How a root can be spelled. The first is the table's own form; a token names the others as {{ROOT:style}}.
STYLES = {
    None: lambda value: value,
    "backslash": lambda value: value.replace("/", "\\"),
    "escaped": lambda value: value.replace("/", "\\\\"),
    "msys": lambda value: re.sub(r"^([A-Za-z]):", lambda m: "/" + m[1].lower(), value),
    "dashed": lambda value: re.sub(r"[^A-Za-z0-9]", "-", value),  # a path as one folder name
}
TOKEN = re.compile(r"\{\{([A-Z][A-Z0-9_]*)(?::(" + "|".join(filter(None, STYLES)) + r"))?\}\}")
FORBIDDEN = {"private", "keys", ".git", ".agents", ".aws", ".codex"}


def read_text(path):
    return path.read_bytes().decode("utf-8-sig").replace("\r\n", "\n")


def redirected(path):
    if path.is_symlink():
        return True
    return path.exists() and bool(
        getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def forbidden_part(part):
    part = part.casefold()
    return part in FORBIDDEN or part.startswith("_private")


def relative(name, *, local=False):
    parts = name.split("/")
    if (not name or any(p in {"", ".", ".."} or p.endswith((" ", "."))
                        or (forbidden_part(p) and not local) for p in parts)
            or ":" in name or "\\" in name):
        raise ValueError(f"unsafe manifest path: {name}")
    return PurePosixPath(name)


def safe(base, name):
    target = base
    if any(redirected(path) for path in (target, *target.parents)):
        raise ValueError(f"redirected root: {target}")
    for part in relative(name).parts:
        target /= part
        if redirected(target):
            raise ValueError(f"redirected path: {target}")
    return target


def files(folder):
    if not folder.exists():
        return
    for path in sorted(folder.iterdir()):
        if forbidden_part(path.name):
            yield path
        elif redirected(path):
            yield path
        elif path.is_dir():
            yield from files(path)
        else:
            yield path


class Manifest:
    def __init__(self, path):
        self.local = {}
        self.repo_only = {}
        self.copies = []
        for line in read_text(path).splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith(("local ", "repo-only ")):
                kind, entry = line.split(" ", 1)
                name, marker, reason = entry.partition(" | ")
                relative(name, local=kind == 'local')
                if not marker or not reason.strip():
                    raise ValueError(f"missing explanation for {name}")
                (self.local if kind == "local" else self.repo_only)[name] = reason
            elif line.startswith("workspace "):
                name = line.removeprefix("workspace ")
                relative(name)
                if "/" in name or any(c in name for c in "*?["):
                    raise ValueError(f"workspace entry must name a root file: {name}")
                self.copies.append((name, True))
            else:
                relative(line)
                if line.startswith("workspace/"):
                    raise ValueError("workspace/ is reserved for workspace records")
                if line.startswith("tools/") and any(c in line for c in "*?["):
                    raise ValueError(f"list copied tools individually: {line}")
                self.copies.append((line, False))

    def local_only(self, name):
        return any(fnmatchcase(name, pattern) for pattern in self.local)

    def source(self, pkg):
        selected = {}
        problems = []
        for path in files(safe(pkg, "tools")):
            name = path.relative_to(pkg).as_posix()
            copied = (name, False) in self.copies
            local = self.local_only(name)
            if copied == local:
                problems.append(f"{'OVERLAP' if copied else 'UNLISTED'} {name}")
        for pattern, workspace in self.copies:
            if workspace:
                matches = [(f"workspace/{pattern}", safe(pkg.parent, pattern))]
            elif any(c in pattern for c in "*?["):
                parts = pattern.split("/")
                fixed = []
                for part in parts:
                    if any(c in part for c in "*?["):
                        break
                    fixed.append(part)
                if not fixed:
                    raise ValueError(f"glob needs a fixed directory: {pattern}")
                matches = [(p.relative_to(pkg).as_posix(), p)
                           for p in files(safe(pkg, "/".join(fixed)))
                           if fnmatchcase(p.relative_to(pkg).as_posix(), pattern)]
            else:
                matches = [(pattern, safe(pkg, pattern))]
            for name, path in matches:
                if not workspace and self.local_only(name):
                    if not any(c in pattern for c in "*?["):
                        problems.append(f"OVERLAP {name}")
                    continue
                base = pkg.parent if workspace else pkg
                safe(base, path.relative_to(base).as_posix())
                if path.is_file():
                    selected[name] = path
                elif not any(c in pattern for c in "*?["):
                    problems.append(f"MISSING {name}")
        return selected, sorted(set(problems))

    def restore_target(self, pkg, name):
        if name.startswith("workspace/"):
            if (name.removeprefix("workspace/"), True) in self.copies:
                return safe(pkg.parent, name.removeprefix("workspace/"))
        elif not self.local_only(name) and any(
            not workspace and fnmatchcase(name, pattern) for pattern, workspace in self.copies
        ):
            return safe(pkg, name)
        raise ValueError(f"unlisted clone file: {name}")


def template(path):
    with path.open("rb") as handle:
        return tomllib.load(handle)["roots"]


def read_roots(path, specs):
    with path.open("rb") as handle:
        roots = tomllib.load(handle)
    if set(roots) != set(specs):
        missing = ", ".join(sorted(set(specs) - set(roots))) or "none"
        unknown = ", ".join(sorted(set(roots) - set(specs))) or "none"
        raise ValueError(f"roots table mismatch (missing: {missing}, unknown: {unknown})")
    normalized = {}
    for key, value in roots.items():
        value = value.replace("\\", "/").rstrip("/")
        if (not re.match(r"^(?:[A-Za-z]:/|/)", value)
                or any(c in value for c in '\r\n"\'{}')
                or ".." in value.split("/")):
            raise ValueError(f"{key} needs a concrete absolute path")
        if value.casefold() in {p.casefold() for p in normalized.values()}:
            raise ValueError(f"duplicate path for {key}")
        normalized[key] = value
    return normalized


def default_roots(pkg, tree, specs):
    values = {"WORKSPACE": pkg.parent, "PACKAGE": pkg, "REPOSITORY": tree}
    for key, spec in specs.items():
        if key not in values:
            default = spec.get("default", ".local/" + key.lower().replace("_", "-"))
            values[key] = pkg.parent / relative(default)
    return {key: values[key] for key in specs}


def write_roots(path, roots):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        for key, value in roots.items():
            handle.write(f'{key} = "{value.as_posix()}"\n')


def styled(value, style):
    return STYLES[style](value)


def encoder(roots):
    spellings = {}
    names = set()  # dashed spellings are parts of a name, the others are paths
    for key, value in roots.items():
        for style in STYLES:
            if style == "dashed" and value.count("/") < 2 and ":" not in value:
                continue  # "/srv" gives "-srv", which is an ordinary word
            spelling = styled(value, style).casefold()
            token = "{{" + key + (":" + style if style else "") + "}}"
            if spellings.setdefault(spelling, token) == token and style == "dashed":
                names.add(spelling)

    def any_of(options):
        return "(?:" + "|".join(map(re.escape, sorted(options, key=len, reverse=True))) + ")"

    rx = r"(?<![\w/\\])" + any_of(set(spellings) - names) + r"(?![\w.-])"
    if names:
        rx += r"|(?<![A-Za-z0-9])" + any_of(names) + r"(?![A-Za-z0-9])"
    rx = re.compile(rx, re.IGNORECASE)
    return lambda text: rx.sub(lambda m: spellings[m.group().casefold()], text)


def expand_tokens(text, roots):
    return TOKEN.sub(lambda m: styled(roots[m[1]], m[2]), text)


def privacy_rules(path, *, public_paths=False):
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    patterns = data["patterns"]
    allow = data.get("allow", {})
    for kind, entries in allow.items():
        if kind not in patterns or not isinstance(entries, list) or any(
            not isinstance(entry, str) for entry in entries
        ):
            raise ValueError(f"invalid privacy allow rules for {kind}")
    kinds = data["public_path_patterns"] if public_paths else patterns
    return [(kind, re.compile(patterns[kind]), tuple(map(re.compile, allow.get(kind, ()))))
            for kind in kinds]


def deny_entries(path):
    """[(line, label, kind, value)] of a deny list; see git_copy.deny.example."""
    entries = []
    for number, line in enumerate(read_text(path).splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r"([A-Za-z][\w-]*)\s*([=~])\s*(\S.*)", line)
        if not match:
            raise ValueError(f"deny list line {number} needs LABEL = TERM or LABEL ~ REGEX: {path}")
        entries.append((number, *match.groups()))
    return entries


def deny_rules(path, example=None):
    """[(label, regex)] of the private names and account identifiers. Nothing is published without them."""
    entries = deny_entries(path) if path.is_file() else []
    if not entries:
        raise ValueError(f"NO_DENY_LIST nothing is published: {path} is missing or empty. "
                         "Create it from git_copy.deny.example")
    invented = {entry[1:] for entry in deny_entries(example)} if example else set()
    rules = []
    for number, label, kind, value in entries:
        if (label, kind, value) in invented:
            raise ValueError(f"NO_DENY_LIST nothing is published: line {number} of {path} "
                             "is still an entry of the example. Replace it")
        value = unicodedata.normalize("NFC", value)
        if kind == "=":
            # The words of a term may be joined in any usual way. Only Latin letters and digits need a
            # boundary: Korean particles follow a name directly.
            left, right = (r"(?<![A-Za-z0-9])" if value[0].isascii() and value[0].isalnum() else "",
                           r"(?![A-Za-z0-9])" if value[-1].isascii() and value[-1].isalnum() else "")
            value = left + r"[\s._-]*".join(map(re.escape, value.split())) + right
        rx = re.compile(value, re.IGNORECASE | re.MULTILINE)
        if rx.search(""):
            raise ValueError(f"deny list line {number} matches everything: {path}")
        rules.append((f"deny:{label} (deny list line {number})", rx))
    return rules


def denied(name, content, deny):
    """Report the file line and the deny list line, never the private term itself."""
    content = unicodedata.normalize("NFC", content)
    for label, rx in deny:
        lines = {content.count("\n", 0, match.start()) + 1 for match in rx.finditer(content)}
        for line_no in sorted(lines):
            yield f"PRIVATE_DATA {masked(name, deny)}:{line_no} {label}"


def masked(name, deny):
    name = unicodedata.normalize("NFC", name)
    for _, rx in deny:
        name = rx.sub("***", name)
    return name


FILE_URI = re.compile(r"""(?i)\bfile:([^\s<>"'`]+)""")
LINE_BREAKS = re.compile(r"[\n\r\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")


def decoded(text):
    """`text` with every percent escape read; only line breaks stay escaped, so line numbers hold."""
    def read(run):
        return LINE_BREAKS.sub(lambda found: quote(found[0]), unquote(run[0]))

    return re.sub(r"(?:%[0-9A-Fa-f]{2})+", read, text) if "%" in text else text


def uri_values(text):
    """The decoded path of every file URI, whole; one that names a server is written as a UNC path."""
    for match in FILE_URI.finditer(text) if "file:" in text.casefold() else ():
        uri, open_brackets = match[1], []
        for position, char in enumerate(uri):  # a bracket that the URI did not open closes the text
            if char in "([{":
                open_brackets.append(char)
            elif char in ")]}" and (not open_brackets or open_brackets.pop() != "([{"[")]}".index(char)]):
                uri = uri[:position]
                break
        uri = uri.rstrip(".,;:!?")
        host, path = "", uri
        if uri.startswith("//"):
            host, slash, path = uri[2:].partition("/")
            host, path = decoded(host), slash + path
        if host.casefold() not in ("", "localhost"):
            yield f"//{host}{decoded(path)}"
        elif path.startswith("/"):
            yield decoded(path)


def reported(rx, allowed, text, whole):
    """Whether a match of `rx` is not excused; a `whole` text is one path and is judged to its end."""
    for match in rx.finditer(text):
        if whole:  # an allowed entry has to cover the match and end where a part of the path ends
            path = text[match.start():]
            ends = [cut.start() for cut in re.finditer(r"[\\/]", path)] + [len(path)]
            candidates = [path[:end] for end in ends if end >= len(match[0])]
        else:
            path = unquote(re.sub(r"(?i)%(?=2f|5c)", "%25", match[0]))  # written separators stay
            candidates = [path, path.rstrip(".")]  # a full stop may end the sentence
        if ".." in re.split(r"[\\/]+", path) or not any(
            rule.fullmatch(candidate) for rule in allowed for candidate in candidates
        ):
            return True
    return False


def findings(name, content, rules):
    for line_no, line in enumerate(content.splitlines(), 1):
        texts = [(line, False), *((value, True) for value in uri_values(line))]
        for kind, rx, allowed in rules:
            if any(reported(rx, allowed, text, whole) for text, whole in texts):
                yield f"PRIVATE_DATA {name}:{line_no} {kind}"


def check_public(tree, rules):
    try:
        tracked = subprocess.check_output(
            ["git", "--no-optional-locks", "-C", str(tree), "ls-files", "--cached",
             "--deduplicate", "-z", "--", "*.md", "*.rst", "*.txt"],
            stderr=subprocess.DEVNULL, timeout=20,
        ).decode("utf-8")
    except (OSError, UnicodeError, subprocess.SubprocessError):
        print("GIT_COPY_ERROR could not list tracked documents")
        return 2
    status = 0
    for name in tracked.split("\0"):
        if not name or name.casefold().startswith("ops/lead/") or any(
            forbidden_part(part) or "credential" in part.casefold() for part in name.split("/")
        ):
            continue
        try:
            content = read_text(safe(tree, name))
        except (OSError, ValueError):
            print(f"PUBLIC_DOC_UNREADABLE {name}")
            return 2
        for finding in findings(name, content, rules):
            print(finding)
            status = 1
    return status


def inventory(lead, manifest):
    return {p.relative_to(lead).as_posix(): p for p in files(lead)
            if p.relative_to(lead).as_posix() not in manifest.repo_only}


RIDES_ALONG = "tools/pt_durations.json"


def mirror(pkg, lead, manifest, roots, rules, deny, check):
    source, problems = manifest.source(pkg)
    present = inventory(lead, manifest)
    encode = encoder(roots)
    texts = {}
    for name, path in sorted(source.items()):
        problems.extend(findings("<manifest filename>", name, rules))
        for label, rx in deny:
            if rx.search(unicodedata.normalize("NFC", name)):
                problems.append(f"PRIVATE_DATA <manifest filename> {masked(name, deny)} {label}")
        texts[name] = encode(read_text(path))
        expand_tokens(texts[name], roots)  # reject tokens the clone cannot restore
        problems.extend(findings(masked(name, deny), texts[name], rules))
        problems.extend(denied(name, texts[name], deny))
    stale = []
    for name, content in texts.items():
        destination = safe(lead, name)
        if name not in present or read_text(destination) != content:
            stale.append(name)
    gone = sorted(set(present) - set(texts))
    # Suite timings change with every suite run: they ride along only when another tool file changes too.
    if RIDES_ALONG in stale and RIDES_ALONG in present and not any(
            n.startswith("tools/") and n != RIDES_ALONG for n in [*stale, *gone]):
        stale.remove(RIDES_ALONG)
    if check or problems:
        for result in [*problems, *(f"STALE {masked(n, deny)}" for n in stale),
                       *(f"UNEXPECTED {masked(n, deny)}" for n in gone)]:
            print(result)
        return int(bool(problems or stale or gone))
    for name in gone:
        if not safe(lead, name).is_file():
            raise ValueError(f"unexpected non-file: {name}")
    for name in stale:
        target = safe(lead, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(texts[name].encode("utf-8"))
    for name in gone:
        safe(lead, name).unlink()
    print(f"COPIED {len(stale)} REMOVED {len(gone)} OF {len(texts)} FILES")
    return 0


def restore(pkg, lead, manifest, roots, rules):
    writes = []
    problems = []
    for name in sorted(inventory(lead, manifest)):
        target = manifest.restore_target(pkg, name)
        content = read_text(safe(lead, name))
        problems.extend(findings(name, content, rules))
        writes.append((name, target, expand_tokens(content, roots)))
    restored = {name for name, _, _ in writes}
    for pattern, workspace in manifest.copies:
        name = f"workspace/{pattern}" if workspace else pattern
        if not any(c in name for c in "*?[") and name not in restored:
            problems.append(f"MISSING {name}")
    if problems:
        print("\n".join(problems))
        return 1
    for name, target, content in writes:
        if target.exists():
            print("KEPT", name)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as handle:
            handle.write(content.encode("utf-8"))
        print("RESTORED", name)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--check-public", action="store_true", help="scan tracked public documents for host paths")
    modes.add_argument("--restore", type=Path, metavar="PKG_FOLDER")
    parser.add_argument("--tree", type=Path, default=PKG.parents[1] if PKG.name == "lead" else PKG.parent / "cognia")
    parser.add_argument("--list", type=Path, default=PKG / "tools/git_copy.list")
    parser.add_argument("--roots", type=Path, default=os.environ.get("GIT_COPY_ROOTS"))
    parser.add_argument("--deny", type=Path, help="private deny list, default private/git_copy.deny")
    args = parser.parse_args(argv)
    try:
        pkg = Path(os.path.abspath(args.restore)) if args.restore else PKG
        tree = args.tree.resolve()
        privacy = args.list.with_name("git_copy.privacy.toml")
        if args.check_public:
            return check_public(tree, privacy_rules(privacy, public_paths=True))
        lead = safe(tree, "ops/lead")
        specs = template(args.list.with_name("git_copy.roots.example"))
        manifest = Manifest(args.list)
        rules = privacy_rules(privacy)
        # A restore publishes nothing, and a fresh clone has no private files yet.
        deny = [] if args.restore else deny_rules(args.deny or pkg / "private/git_copy.deny",
                                                  args.list.with_name("git_copy.deny.example"))
        roots_path = args.roots or pkg / "private/git_copy.roots"
        bootstrap = bool(args.restore and not args.roots and not roots_path.exists())
        if bootstrap:
            defaults = default_roots(pkg, tree, specs)
            roots = {key: value.as_posix() for key, value in defaults.items()}
        else:
            roots = read_roots(roots_path, specs)
        if args.restore:
            if not args.roots and redirected(roots_path.parent):
                raise ValueError("redirected private roots folder")
            status = restore(pkg, lead, manifest, roots, rules)
            if status == 0 and bootstrap:
                write_roots(roots_path, defaults)
            return status
        return mirror(pkg, lead, manifest, roots, rules, deny, args.check)
    except (OSError, ValueError, KeyError, TypeError, re.error) as error:
        print(f"GIT_COPY_ERROR {error}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
