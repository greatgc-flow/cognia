"""Restore and check a repository ref in two disposable directories."""
import argparse
import os
import shutil
import stat
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
from uuid import uuid4


class Proof:
    def __init__(self, folder):
        self.folder = folder
        self.passed = 0
        self.failures = []
        self.env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
        self.env.pop("GIT_COPY_ROOTS", None)
        for name in ("TMP", "TEMP", "TMPDIR"):
            self.env[name] = str(folder)

    def command(self, label, argv, cwd, timeout=180, show_output=False, env=None, output_prefixes=()):
        log = self.folder / "command.log"
        try:
            with log.open("wb") as output:
                result = subprocess.run(argv, cwd=cwd, env=self.env if env is None else env, stdout=output,
                                        stderr=subprocess.STDOUT, timeout=timeout)
            with log.open("rb") as output:
                output.seek(max(0, log.stat().st_size - 8192))
                lines = output.read().decode("utf-8", errors="replace").splitlines()
            for line in lines:
                if show_output or line.startswith(output_prefixes):
                    print(line)
            if result.returncode:
                useful = [s.strip() for s in lines if s.strip()]
                # Keep each check to one failure line. Prerequisites already emitted their details.
                self.failures.append(f"{label} (exit {result.returncode})"
                                     + (f" · {' / '.join(useful[-3:])[:400]}" if useful else ""))
                return False
        except (OSError, subprocess.TimeoutExpired) as error:
            self.failures.append(f"{label} · {error}")
            return False
        self.passed += 1
        return True

    def shell_test(self, name, tools, proof):
        if Path(name).name != name or not name.endswith(".sh"):
            raise ValueError(f"invalid shell self-test: {name}")
        argv = ["bash", name]
        limit = proof["shell_timeout_seconds"]
        part_limit = proof.get("shell_part_timeout_seconds", {}).get(name)
        if part_limit is None:
            self.command(name, argv, tools, timeout=limit)
            return
        try:
            listing = subprocess.run([*argv, "--list"], cwd=tools, env=self.env,
                                     text=True, capture_output=True, check=True, timeout=limit)
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            detail = getattr(error, "stderr", None) or ""
            self.failures.append(f"{name} --list · {error} {detail.strip()[:320]}".rstrip())
            return
        parts = listing.stdout.split()
        if not parts or len(set(parts)) != len(parts):
            self.failures.append(f"{name} --list · expected a list of distinct parts")
            return
        # Allow even a one-job run to report every failure. Each part has ten
        # additional seconds to stop its processes after its own deadline.
        limit = max(limit, len(parts) * (part_limit + 10) + 60)
        env = {**self.env, "MERGE_SELFTEST_PART_TIMEOUT": str(part_limit)}
        self.command(name, argv, tools, timeout=limit, env=env, output_prefixes=("PART ", "RESULT "))

    def checkout_repository(self, git, repository, clone):
        args = [*git, "clone", "--no-hardlinks", "--no-checkout", "--"]
        if self.command("clone", [*args, repository, str(clone)], self.folder):
            return True
        if not Path(repository).is_dir():
            return False

        # Local transport can depend on a shell. A bundle is also a local Git
        # transport and requires no server, shell or changes to the source repo.
        original = self.failures.pop()
        bundle = self.folder / "source.bundle"
        with bundle.open("wb") as output:
            result = subprocess.run(
                [*git, "-C", repository, "bundle", "create", "-", "--all"],
                env=self.env, stdout=output, stderr=subprocess.PIPE, text=True, timeout=180,
            )
        if result.returncode:
            self.failures.append(original)
            self.failures.append(f"local bundle (exit {result.returncode}) · {result.stderr.strip()[:320]}")
            return False
        if clone.exists():
            remove_folder(clone)
        if not self.command("clone from local bundle", [*args, str(bundle), str(clone)], self.folder):
            self.failures.insert(0, original)
            return False
        print("Cloned through a local Git bundle.")
        return True

    def verify(self, repository, ref, suite):
        clone = self.folder / "clone"
        workspace = self.folder / "workspace"
        workspace.mkdir()
        (self.folder / "no-hooks").mkdir()
        git = ["git", "-c", f"core.hooksPath={self.folder / 'no-hooks'}"]
        if not self.checkout_repository(git, repository, clone):
            return
        # A named branch need not be the remote's default branch.
        branch = subprocess.run([*git, "show-ref", "--verify", "--quiet", f"refs/remotes/origin/{ref}"],
                                cwd=clone, env=self.env, timeout=10)
        revision = f"refs/remotes/origin/{ref}" if branch.returncode == 0 else ref
        resolved = subprocess.run([*git, "rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}"],
                                  cwd=clone, env=self.env, capture_output=True, text=True, timeout=10)
        if resolved.returncode:
            self.failures.append(f"resolve ref {ref} (exit {resolved.returncode})")
            return
        if not self.command("checkout", [*git, "checkout", "--detach", resolved.stdout.strip()], clone):
            return
        package = workspace / "_pkg"
        python = [sys.executable, "-B"]
        if not self.command("restore", [*python, "ops/lead/tools/git_copy.py", "--restore", str(package)], clone):
            return
        tools = package / "tools"
        # The clone has no private deny list. An invented term satisfies the gate and matches nothing.
        deny = self.folder / "deny"
        deny.write_text(f"proof = {uuid4().hex}\n", encoding="utf-8")
        self.command("copy check", [*python, "git_copy.py", "--check", "--tree", str(clone), "--deny", str(deny)], tools)
        self.command("prerequisites", [*python, "env_check.py", "--prereq", "--presence-only-optional"], tools,
                     show_output=True)
        tests = sorted(p.name for p in tools.glob("test_*.py"))
        if tests:
            self.command("tool pytest", [*python, "-m", "pytest", "-p", "no:cacheprovider", "-q",
                                         *tests], tools)
        else:
            self.failures.append("tool pytest · no test_*.py files restored")
        with (tools / "env_checks.toml").open("rb") as handle:
            config = tomllib.load(handle)
        proof = config.get("proof", {})
        for name in proof.get("shell_tests", []):
            self.shell_test(name, tools, proof)
        if suite and self.command("uv sync", ["uv", "sync", "--locked"], clone, timeout=1800):
            suite_env = self.env.pop("PYTEST_DISABLE_PLUGIN_AUTOLOAD")
            try:
                self.command("non-live suite", ["uv", "run", "--no-sync", "python", "-B", "-m", "pytest",
                                                "-p", "no:cacheprovider", "-q", "-m", "not live"],
                             clone, timeout=3600)
            finally:
                self.env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = suite_env



def remove_folder(folder):
    def retry_readonly(operation, name, error):
        path = Path(name)
        if (os.name != "nt" or not isinstance(error, PermissionError)
                or not path.resolve().is_relative_to(folder) or path.is_symlink()):
            raise error
        mode = path.stat().st_mode
        if mode & stat.S_IWRITE:
            raise error
        path.chmod(mode | stat.S_IWRITE)
        operation(name)

    shutil.rmtree(folder, onexc=retry_readonly)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", help="local repository path or URL")
    parser.add_argument("ref", nargs="?", default="dev")
    parser.add_argument("--suite", action="store_true")
    parser.add_argument("--temp-dir", type=Path, help="parent for the disposable proof directories")
    args = parser.parse_args(argv)
    local = Path(args.repository)
    repository = str(local.resolve()) if local.exists() else args.repository
    proof = None
    failed = []
    try:
        parent = (args.temp_dir or Path(tempfile.gettempdir())).resolve()
        folder = parent / f"clone-proof-{uuid4().hex}"
        folder.mkdir()
        try:
            proof = Proof(folder)
            proof.verify(repository, args.ref, args.suite)
        finally:
            remove_folder(folder)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        failed.append(f"proof setup, execution or cleanup · {error}")
    errors = [*(proof.failures if proof else []), *failed]
    for error in errors:
        print(f"FAIL {' '.join(error.splitlines())}")
    print(f"RESULT pass={proof.passed if proof else 0} fail={len(errors)}")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
