"""link_check.py FILE_OR_DIR... : list references to files that do not exist (moved, deleted or renamed).

Checks repository-root paths, workspace paths, dot-relative paths, and inline and reference-style Markdown destinations.
Shorthand relative to a folder implied by the text (such as application/evidence.py or a name below a plan folder) is out of scope.
Paths written with backslashes are out of scope (tests run the command blocks in the root README.md).
Bare file names in prose are out of scope. Explicit Markdown destinations may name a file directly.
Tree mode discovers tracked and ignored roots. Standalone mode uses known roots. Reads .md, .txt, .sh, .ps1, .py, .conf, .json.
Paths with variables, wildcards or placeholders are skipped. Exit 1 when something is missing.

link_check.py --tree NEW --against OLD: compare two checkouts of the repository (tracked .md and .txt files) and report only the
references that are missing in NEW and were not missing in the same file of OLD. References under ignored top-level
environment folders use OLD for lookup, with a guard against hiding tracked deletions. Relative
Markdown destinations and references starting with ./ or ../ are resolved from their document's folder only.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

from closed_folders import is_closed, walk

WORK = Path("{{WORKSPACE}}")
BASES = (WORK, WORK / "cognia", WORK / "_pkg")
TEXT = {".md", ".txt", ".sh", ".ps1", ".py", ".conf", ".json"}
DESTINATION = r"(?P<destination><[^<>\r\n]*>|[^<)\s][^)\s]*)"
DEFINITION = re.compile(r"^ {0,3}\[[^\[\]]+\]:[ \t]*" + DESTINATION)
KNOWN_ROOTS = {"{{HOST_HOME}}", "_pkg", "cognia", "docs", "ops", "src", "tests", "static", "tools"}
STANDALONE_ENV_ROOTS = {".venv", ".worktrees"}
EXCLUDED_ENV_ROOTS = {".git", ".pytest_cache", "__pycache__"}


def compile_ref(roots=(), *, workspace=None):
    if workspace is None:
        roots = KNOWN_ROOTS.union(roots, STANDALONE_ENV_ROOTS)
        workspace = WORK
    else:
        roots = KNOWN_ROOTS.union(roots)
    workspace_prefix = workspace.as_posix().rstrip("/")
    root_pattern = "|".join(re.escape(root) for root in sorted(roots))
    # Consume URLs before looking for prose paths, including paths inside a URL query.
    return re.compile(
        r"\]\(" + DESTINATION
        + r"""|(?i:https?:|mailto:)[^\s<>"'`]+"""
        + rf"|(?P<prose>(?<![\w/\\.:+-])(?:(?P<workspace>{re.escape(workspace_prefix)}/)"
        + rf"|(?:{root_pattern})/|\.\.?/)[\w./+-]*[\w+-])"
    )


REF = compile_ref()


def files(args):
    for arg in map(Path, args):
        if arg.is_file():
            if arg.suffix.lower() in TEXT and not is_closed(arg, explicit_file=True):
                yield arg
        else:
            yield from sorted(Path(here) / name for here, _, names in walk(arg) for name in names
                              if Path(name).suffix.lower() in TEXT and (Path(here) / name).is_file())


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
            if not ref or ref in {"./", "../"} or "\\" in ref or ref in reported:
                continue
            after = line[match.end():match.end() + 1]
            path_part = ref if markdown else ref.removeprefix(match.group("workspace") or "")
            if (after and after in "*{$<%\\") or re.search(r"[A-Z]{4,}(?:/|$)|NNN|XXXX", path_part):
                continue
            if not exists(ref, markdown):
                reported.add(ref)
                yield number, ref


def git_path_status(root, relative, *args):
    return subprocess.run(["git", "-C", str(root), *args, "--", relative], capture_output=True).returncode


def tracks(tree, relative):
    return git_path_status(tree, relative.as_posix(), "ls-files", "--error-unmatch") == 0


def local_only(tree, live_repo, relative):
    """True when the repository ignores the path and neither the checkout nor the working checkout tracks it."""
    return (git_path_status(tree, relative.as_posix(), "check-ignore", "-q") == 0
            and not tracks(tree, relative) and not tracks(live_repo, relative))


def workspace_root(live_repo):
    # The repository copy can still contain the workspace token used by git_copy.py.
    return WORK if WORK.is_absolute() else live_repo.parent


def checkout_exists(tree, parent, ref, markdown=False, *, live_repo=None, environment_roots=None):
    target = Path(ref)
    if live_repo is None:
        live_repo = WORK / "cognia"
    workspace = workspace_root(live_repo)
    if environment_roots is None:
        environment_roots = ignored_roots(live_repo)
    if target.is_absolute():
        target = Path(os.path.normpath(target))
        if target.is_relative_to(live_repo):
            candidates = (tree / target.relative_to(live_repo),)
        elif target.is_relative_to(tree):
            candidates = (target,)
        elif target.is_relative_to(workspace / "cognia"):
            candidates = (tree / target.relative_to(workspace / "cognia"),)
        else:
            return not target.resolve().is_relative_to(live_repo.resolve()) and target.exists()
    elif markdown or ref.startswith(("./", "../")):
        candidates = (parent / target,)
    elif target.parts and target.parts[0].lower() == "cognia":
        candidates = (tree.joinpath(*target.parts[1:]),)
    elif target.parts and target.parts[0].lower() == "_pkg":
        external = (workspace / target).resolve()
        return external.is_relative_to((workspace / "_pkg").resolve()) and external.exists()
    elif target.parts and target.parts[0] in environment_roots:
        candidates = (tree / target,)
    else:
        candidates = (parent / target, tree / target)
    for candidate in candidates:
        normalized = Path(os.path.normpath(candidate))
        if environment_roots and normalized.is_relative_to(tree):
            relative = normalized.relative_to(tree)
            if relative.parts and relative.parts[0] in environment_roots and not tracks(tree, relative):
                # A lane copy of an untracked environment path cannot satisfy a reference.
                if (live_repo / relative).exists() and not tracks(live_repo, relative):
                    return True
                continue
        resolved = candidate.resolve()
        if not resolved.is_relative_to(tree):
            continue
        if resolved.exists():
            return True
        relative = resolved.relative_to(tree)
        if (live_repo / relative).exists() and local_only(tree, live_repo, relative):
            return True
    return False


def tracked_files(tree):
    listed = subprocess.run(["git", "-C", str(tree), "ls-files", "-z", "--"],
                            capture_output=True, encoding="utf-8", check=True).stdout
    return listed.split("\0")


def tracked_roots(names):
    return {name.split("/", 1)[0] for name in names if "/" in name}


def ignored_roots(live_repo):
    _, dirs, _ = next(walk(live_repo), (None, [], []))
    return {name for name in dirs if name not in EXCLUDED_ENV_ROOTS and not name.endswith(".egg-info")
            and git_path_status(live_repo, name + "/", "check-ignore", "-q") == 0}


def broken(tree, names=None, *, refs=None, live_repo=None, environment_roots=None):
    """(file, reference) for every missing reference of a checkout; the checkout stands for cognia/."""
    tree = tree.resolve()
    if names is None:
        names = tracked_files(tree)
    if live_repo is None:
        live_repo = WORK / "cognia"
    if environment_roots is None:
        environment_roots = ignored_roots(live_repo)
    if refs is None:
        refs = compile_ref(tracked_roots(names) | environment_roots, workspace=workspace_root(live_repo))
    return {(name, ref) for name in names if Path(name).suffix.lower() in {".md", ".txt"}
            and (tree / name).resolve().is_relative_to(tree) and not is_closed(tree / name)
            and (tree / name).is_file()
            for _, ref in missing(
                tree / name, lambda ref, markdown: checkout_exists(
                    tree, (tree / name).parent, ref, markdown, live_repo=live_repo, environment_roots=environment_roots),
                refs=refs)}


def main(args):
    tree_mode = len(args) == 4 and args[0] == "--tree" and args[2] == "--against"
    inputs = args[1::2] if tree_mode else args
    for arg in inputs:
        if arg.startswith("-"):
            kind = "MISPLACED_OPTION" if arg in {"--tree", "--against"} else "UNKNOWN_OPTION"
            print(f"{kind}: {arg!r}", file=sys.stderr)
            return 2
    paths = list(map(Path, inputs))
    for path in paths:
        if not path.exists():
            print(f"NO_PATH: {str(path)!r}", file=sys.stderr)
            return 2
    try:
        for path in paths:
            if is_closed(path, explicit_file=not tree_mode):
                print(f"CLOSED_PATH: {str(path)!r}", file=sys.stderr)
                return 2
    except (OSError, ValueError) as error:
        print(f"PATH_POLICY_ERROR: {error}", file=sys.stderr)
        return 2

    if tree_mode:
        lane, old = (path.resolve() for path in paths)
        lane_names, old_names = tracked_files(lane), tracked_files(old)
        environment_roots = ignored_roots(old)
        # Keep the same roots on both sides, even when a whole tracked folder is removed or added.
        roots = tracked_roots(lane_names) | tracked_roots(old_names) | environment_roots
        refs = compile_ref(roots, workspace=workspace_root(old))
        options = {"refs": refs, "live_repo": old, "environment_roots": environment_roots}
        new = sorted(broken(lane, lane_names, **options) - broken(old, old_names, **options))
        for name, ref in new:
            print(f"{name}: {ref}")
        print(f"{len(new)} newly missing")
        return int(bool(new))
    bad = 0
    paths = list(files(paths))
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
