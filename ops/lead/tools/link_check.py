"""link_check.py FILE_OR_DIR... : list references to files that do not exist (moved, deleted or renamed).

Checks repository-root paths, workspace paths, dot-relative paths, and inline and reference-style Markdown destinations.
Shorthand relative to a folder implied by the text (such as application/evidence.py or a name below a plan folder) is out of scope.
Tree mode discovers tracked roots. Standalone mode uses known roots. Reads .md, .txt, .sh, .ps1, .py, .conf, .json.
Paths with variables, wildcards or placeholders are skipped. Exit 1 when something is missing.

link_check.py --tree NEW --against OLD: compare two checkouts of the repository (tracked .md and .txt files) and report only the
references that are missing in NEW and were not missing in the same file of OLD. A path that the repository ignores and no
checkout tracks (an environment) is looked up in the working checkout, since a lane checkout has no copy of it. Relative
Markdown destinations and references starting with ./ or ../ are resolved from their document's folder only.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

WORK = Path("{{WORKSPACE}}")
BASES = (WORK, WORK / "cognia", WORK / "_pkg")
TEXT = {".md", ".txt", ".sh", ".ps1", ".py", ".conf", ".json"}
DESTINATION = r"(?P<destination><[^<>\r\n]*>|[^<)\s][^)\s]*)"
DEFINITION = re.compile(r"^ {0,3}\[[^\[\]]+\]:[ \t]*" + DESTINATION)
KNOWN_ROOTS = {"{{HOST_HOME}}", "_pkg", "cognia", "docs", "ops", "src", "tests", "static", "tools"}


def compile_ref(roots=()):
    root_pattern = "|".join(re.escape(root) for root in sorted(KNOWN_ROOTS.union(roots)))
    # Consume URLs before looking for prose paths, including paths inside a URL query.
    return re.compile(
        r"\]\(" + DESTINATION
        + r"""|(?i:https?:|mailto:)[^\s<>"'`]+"""
        + rf"|(?P<prose>(?:(?<![\w/.:-])(?:{root_pattern})/"
        r"|(?<![\w/\\.:+-])\.\.?/)[\w./+-]*[\w+-])"
    )


REF = compile_ref()


def files(args):
    for arg in map(Path, args):
        yield from (p for p in ([arg] if arg.is_file() else sorted(arg.rglob("*")))
                    if p.is_file() and p.suffix.lower() in TEXT)


def missing(path, exists=None, *, refs=REF):
    if exists is None:
        def exists(ref, markdown):
            bases = (path.parent,) if markdown or ref.startswith(("./", "../")) else (path.parent, *BASES)
            return any((base / ref).exists() for base in bases)
    is_markdown = path.suffix.lower() == ".md"
    for number, line in enumerate(path.read_text("utf-8", "replace").splitlines(), 1):
        # A definition's label and title are Markdown syntax, so only check its destination.
        definition = DEFINITION.match(line) if is_markdown else None
        matches = (definition,) if definition else refs.finditer(line)
        reported = set()
        for match in matches:
            destination = match.group("destination")
            markdown = destination is not None
            if markdown:
                if not is_markdown:
                    continue
                ref = destination[1:-1] if destination.startswith("<") else destination
                if ref.lower().startswith(("https:", "http:", "mailto:", "#")):
                    continue
                ref = re.sub(r":\d+(?:-\d+)?$", "", ref.split("#", 1)[0].rstrip(".,);"))
            else:
                ref = match.group("prose")
            if not ref or ref in {"./", "../"} or ref in reported:
                continue
            after = line[match.end():match.end() + 1]
            if (after and after in "*{$<%") or re.search(r"[A-Z]{4,}(?:/|$)|NNN|XXXX", ref):
                continue
            if not exists(ref, markdown):
                reported.add(ref)
                yield number, ref


def local_only(tree, live_repo, relative):
    """True when the repository ignores the path and neither the checkout nor the working checkout tracks it."""
    def git(root, *args):
        return subprocess.run(["git", "-C", str(root), *args, "--", relative.as_posix()], capture_output=True).returncode
    return (git(tree, "check-ignore", "-q") == 0 and git(tree, "ls-files", "--error-unmatch") != 0
            and git(live_repo, "ls-files", "--error-unmatch") != 0)


def checkout_exists(tree, parent, ref, markdown=False):
    target = Path(ref)
    live_repo = WORK / "cognia"
    if target.is_absolute():
        target = Path(os.path.normpath(target))
        if target.is_relative_to(tree):
            candidates = (target,)
        elif target.is_relative_to(live_repo):
            candidates = (tree / target.relative_to(live_repo),)
        else:
            return not target.resolve().is_relative_to(live_repo.resolve()) and target.exists()
    elif markdown or ref.startswith(("./", "../")):
        candidates = (parent / target,)
    elif target.parts and target.parts[0].lower() == "cognia":
        candidates = (tree.joinpath(*target.parts[1:]),)
    elif target.parts and target.parts[0].lower() == "_pkg":
        external = (WORK / target).resolve()
        return external.is_relative_to((WORK / "_pkg").resolve()) and external.exists()
    else:
        candidates = (parent / target, tree / target)
    inside = [candidate.resolve() for candidate in candidates if candidate.resolve().is_relative_to(tree)]
    if any(candidate.exists() for candidate in inside):
        return True
    # An ignored path that no checkout tracks (an environment, a cache) is in one checkout only: the working one answers
    # for it. A tracked path never takes this route, so a file the lane deletes stays missing.
    return any((live_repo / candidate.relative_to(tree)).exists() and local_only(tree, live_repo, candidate.relative_to(tree))
               for candidate in inside)


def tracked_files(tree):
    listed = subprocess.run(["git", "-C", str(tree), "ls-files", "-z", "--"],
                            capture_output=True, encoding="utf-8", check=True).stdout
    return listed.split("\0")


def tracked_roots(names):
    return {name.split("/", 1)[0] for name in names if "/" in name}


def broken(tree, names=None, *, refs=None):
    """(file, reference) for every missing reference of a checkout; the checkout stands for cognia/."""
    tree = tree.resolve()
    if names is None:
        names = tracked_files(tree)
    if refs is None:
        refs = compile_ref(tracked_roots(names))
    return {(name, ref) for name in names if Path(name).suffix.lower() in {".md", ".txt"}
            and (tree / name).resolve().is_relative_to(tree) and (tree / name).is_file()
            for _, ref in missing(tree / name, lambda ref, markdown: checkout_exists(tree, (tree / name).parent, ref, markdown),
                                  refs=refs)}


def main(args):
    if args[:1] == ["--tree"] and len(args) == 4 and args[2] == "--against":
        lane, old = Path(args[1]).resolve(), Path(args[3]).resolve()
        lane_names, old_names = tracked_files(lane), tracked_files(old)
        # Keep the same roots on both sides, even when a whole tracked folder is removed or added.
        refs = compile_ref(tracked_roots(lane_names) | tracked_roots(old_names))
        new = sorted(broken(lane, lane_names, refs=refs) - broken(old, old_names, refs=refs))
        for name, ref in new:
            print(f"{name}: {ref}")
        print(f"{len(new)} newly missing")
        return int(bool(new))
    bad = 0
    paths = list(files(args))
    if not paths:
        print("NO_FILES: name at least one file or folder")
        return 2
    for path in paths:
        for number, ref in missing(path):
            bad += 1
            print(f"{path.as_posix()}:{number}: {ref}")
    print(f"{bad} missing in {len(paths)} files")
    return int(bool(bad))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
