#!/usr/bin/env python
"""Print the repository guard tests of a lane's change as pytest node ids, one per line.

lane_guards.py --root DIR --base REF [PATH...]

A guard test checks the repository's own files, so a change can break it without touching it: it fails in the full suite
although every test the lane wrote passes. The guards are read off the test sources, no test is named here. A test (with
the helpers and fixtures it uses) guards a changed path when it
  - reads that file by a path anchored at the repository root (from __file__),
  - walks a directory that holds it (rglob, glob, iterdir, os.walk, copytree, git ls-files), or
  - builds a package from the repository (then every changed path outside tests/ is its input).
A path that only places a child process (PYTHONPATH, cwd, sys.path) is no input.
Changed paths: REF...HEAD plus the uncommitted ones of DIR. Tests under a PATH (already run whole) are left out.
"""
import argparse
import ast
import subprocess
import sys
from pathlib import Path, PurePosixPath

WALKS = {"rglob", "glob", "iterdir", "walk", "scandir", "copytree"}
BUILDS = {"build_wheel", "build_sdist", "build_editable", "WheelBuilder", "SdistBuilder"}
PASSES = {"resolve", "absolute"}
HERE = PurePosixPath(".")


class Module:
    def __init__(self, rel, tree):
        self.rel, self.tree = rel, tree
        self.paths = {}  # module name -> anchored repository path
        self.defs = {}   # function or Class::method name -> node
        self.uses = {}   # imported name -> (module, name)
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                for alias in node.names:
                    self.uses[alias.asname or alias.name] = (node.module, alias.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.defs[node.name] = node
            elif isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        self.defs[f"{node.name}::{item.name}"] = item
        for node in tree.body:
            self.bind(node, self.paths)

    def bind(self, node, names):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            path = self.path(node.value, names)
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if path is not None and isinstance(target, ast.Name):
                    names[target.id] = path

    def path(self, node, names):
        """The repository path that an expression names when it is anchored at this file, else None."""
        if isinstance(node, ast.Name):
            return names.get(node.id)
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in ("Path", "str") and len(node.args) == 1:
                arg = node.args[0]
                if isinstance(arg, ast.Name) and arg.id == "__file__":
                    return self.rel
                return self.path(arg, names)
            if isinstance(func, ast.Attribute):
                base = self.path(func.value, names)
                if base is None:
                    return None
                if func.attr in PASSES:
                    return base
                if func.attr == "joinpath":
                    return self.join(base, node.args)
        if isinstance(node, ast.Attribute) and node.attr == "parent":
            base = self.path(node.value, names)
            return None if base is None or base == HERE else base.parent
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "parents":
            base = self.path(node.value.value, names)
            index = node.slice.value if isinstance(node.slice, ast.Constant) else None
            if base is not None and isinstance(index, int) and 0 <= index < len(base.parents):
                return base.parents[index]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            base = self.path(node.left, names)
            return None if base is None else self.join(base, [node.right])
        return None

    @staticmethod
    def join(base, parts):
        """Append the literal parts; a computed part ends the path at the directory known so far."""
        for part in parts:
            if not (isinstance(part, ast.Constant) and isinstance(part.value, str)):
                break
            base /= part.value
        return base


class Facts:
    def __init__(self):
        self.reads, self.anchored, self.walks, self.walks_all, self.builds = set(), False, False, False, False


def called(node):
    func = node.func
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""


def places_only(node):
    """Sub-expressions that only tell a child process where it is."""
    if isinstance(node, ast.Dict):
        return [v for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant) and k.value == "PYTHONPATH"]
    if isinstance(node, ast.Call):
        out = [k.value for k in node.keywords if k.arg in ("cwd", "PYTHONPATH")]
        func = node.func
        if isinstance(func, ast.Attribute) and ast.unparse(func.value) == "sys.path":
            out += node.args
        if called(node) in ("chdir", "syspath_prepend", "setenv", "is_relative_to", "relative_to"):
            out += node.args
        return out
    return []


class Repo:
    def __init__(self, root):
        self.modules = {}
        for file in sorted((root / "tests").rglob("*.py")):
            rel = PurePosixPath(file.relative_to(root).as_posix())
            try:
                tree = ast.parse(file.read_bytes())
            except (SyntaxError, ValueError):
                continue  # the suite itself reports a file that cannot be parsed
            self.modules[".".join(rel.with_suffix("").parts)] = Module(rel, tree)
        for module in self.modules.values():
            for name, (source, original) in module.uses.items():
                other = self.modules.get(source)
                if other and original in other.paths:
                    module.paths[name] = other.paths[original]

    def target(self, module, name):
        """The function that a name in a module stands for: a local one, an imported one, or a conftest fixture."""
        if name in module.defs:
            return module, name
        if name in module.uses:
            source, original = module.uses[name]
            other = self.modules.get(source)
            return (other, original) if other and original in other.defs else None
        for folder in module.rel.parents:
            other = self.modules.get(".".join((folder / "conftest").parts))
            if other and name in other.defs:
                return other, name
        return None

    def scan(self, module, name, facts, seen):
        if (module.rel, name) in seen:
            return
        seen.add((module.rel, name))
        node = module.defs[name]
        names = dict(module.paths)
        for inner in ast.walk(node):
            module.bind(inner, names)
        placed = set()
        for inner in ast.walk(node):
            for part in places_only(inner):
                placed.update(map(id, ast.walk(part)))
        used = [a.arg for a in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]]

        def visit(expr):
            path = module.path(expr, names)
            if path is not None and not isinstance(expr, ast.Constant):
                facts.anchored = True
                if path != HERE and id(expr) not in placed and isinstance(getattr(expr, "ctx", ast.Load()), ast.Load):
                    facts.reads.add(path)
                return  # the longest path only: its parts are not inputs of their own
            if isinstance(expr, ast.Call):
                last = called(expr)
                facts.builds |= last in BUILDS
                if last in WALKS:
                    facts.walks = True
                    receiver = expr.func.value if isinstance(expr.func, ast.Attribute) else None
                    facts.walks_all |= any(module.path(e, names) == HERE for e in [receiver, *expr.args] if e is not None)
            elif isinstance(expr, ast.Constant) and expr.value == "ls-files":
                facts.walks = facts.walks_all = True
            elif isinstance(expr, ast.Name):
                used.append(expr.id)
            for child in ast.iter_child_nodes(expr):
                visit(child)

        for statement in [*node.decorator_list, *node.body]:
            visit(statement)
        for item in used:
            if "::" in name and f"{name.split('::')[0]}::{item}" in module.defs:
                self.scan(module, f"{name.split('::')[0]}::{item}", facts, seen)
            found = self.target(module, item)
            if found:
                self.scan(*found, facts, seen)


def guards(facts, changed):
    for path in changed:
        if facts.builds and facts.anchored and path.parts[0] != "tests":
            return True
        if facts.walks_all or path in facts.reads:
            return True
        if facts.walks and any(folder in facts.reads for folder in path.parents):
            return True
    return False


def changed_paths(root, base):
    out = set()
    for args in (["diff", "--no-renames", "--name-only", "-z", f"{base}...HEAD"],
                 ["diff", "--no-renames", "--name-only", "-z", "HEAD"],
                 ["ls-files", "--others", "--exclude-standard", "-z"]):
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=True)
        out.update(PurePosixPath(p) for p in done.stdout.decode("utf-8", "surrogateescape").split("\0") if p)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("whole", nargs="*")
    a = ap.parse_args()
    root = a.root.resolve()
    whole = [(root / p).resolve() for p in a.whole]
    changed = changed_paths(root, a.base)
    repo = Repo(root)
    for module in repo.modules.values():
        file = root / module.rel
        if not module.rel.name.startswith("test_") or any(file == w or w in file.parents for w in whole):
            continue
        for name in module.defs:
            if not name.split("::")[-1].startswith("test_"):
                continue
            facts = Facts()
            repo.scan(module, name, facts, set())
            if guards(facts, changed):
                print(f"{module.rel}::{name}")


if __name__ == "__main__":
    sys.exit(main())
