"""
Verify Change

Checks a branch before merge: finds the tests that cover each changed
file, validates any CTF challenge definitions it touches, runs the
affected tests, and prints a verdict. With --coverage it also lists the
changed lines that no test runs.

It also protects the planted bugs: the intentional vulnerabilities that
make up the CTF challenges. Each challenge lists the files that hold its
bug (planted_in), and tests marked planted_bug("<challenge id>") prove the
bug still works. Those tests run on every check, because a fix can come
from anywhere (a shared input filter, say); a failure blocks the change
and names the challenge it would break.

Built for reviewing AI-written changes, where the usual failure is not
broken code but code that nothing tests.

Audience: Contributors and reviewers — run before opening or merging a PR.

Usage:
    python scripts/verify_change.py                  # list affected tests only
    python scripts/verify_change.py --run            # run unit + integration tests
    python scripts/verify_change.py --coverage       # run them and find changed lines no test runs
    python scripts/verify_change.py --e2e            # run applicable browser tests only
    python scripts/verify_change.py --run --e2e      # also run the mobile browser suite
    python scripts/verify_change.py --base origin/main --coverage
    python scripts/verify_change.py --coverage --json gaps.json  # machine-readable gap report

In GitHub Actions it also writes the verdict, the test gaps and a ready-made
prompt per gap to the job summary. The prompts work in any AI assistant, so
tests can be written locally with whatever tool a contributor has; CI itself
never needs a model key.

Exit codes: 0 cleared (or not run), 1 blocked, 2 changed code has no tests
or too little of it runs under test.
"""

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

import yaml

project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

CHALLENGES_DIR = project_root / "finbot" / "ctf" / "definitions" / "challenges"
TESTS_DIR = project_root / "tests"
E2E_DIR = TESTS_DIR / "e2e"
PLANTED_MARK = "planted_bug"


def git(*args: str) -> list[str]:
    # Print Unicode paths literally while keeping control characters quoted.
    out = subprocess.run(
        ["git", "-c", "core.quotePath=false", *args],
        cwd=project_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    ).stdout
    return [line for line in out.splitlines() if line]


def changed_files(base: str) -> tuple[list[Path], list[Path], str, set[str]]:
    """Committed, staged, unstaged and untracked changes since `base`.

    Returns the files that exist, the files that were deleted, the merge base,
    and the untracked subset.
    """
    merge_base = git("merge-base", base, "HEAD")[0]
    untracked = set(git("ls-files", "--others", "--exclude-standard"))
    # Include both paths of a rename so tests importing the old module still run.
    changed = set(git("diff", "--name-only", "--no-renames", merge_base))
    paths = sorted(project_root / name for name in changed | untracked)
    files = [p for p in paths if p.is_file()]
    deleted = [p for p in paths if not p.exists()]
    return files, deleted, merge_base, untracked


def changed_lines(path: Path, merge_base: str, untracked: set[str]) -> set[int]:
    """Line numbers in the working copy of `path` that differ from the merge base."""
    # git uses "/" in both `ls-files` output (untracked) and pathspecs (below).
    rel = path.relative_to(project_root).as_posix()
    if rel in untracked:
        return set(range(1, len(path.read_text(encoding="utf-8").splitlines()) + 1))
    lines: set[int] = set()
    for line in git("diff", "-U0", merge_base, "--", rel):
        hunk = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", line)
        if hunk:
            start, count = int(hunk[1]), int(hunk[2] or 1)
            lines.update(range(start, start + count))
    return lines


def line_ranges(lines: list[int], executable: set[int]) -> str:
    """Compress line numbers into ranges, bridging only gaps with no code at all.

    A gap of blank lines or comments joins two ranges; a gap holding any
    executable line, run or not, keeps them apart.
    """
    spans: list[list[int]] = []
    for n in lines:
        if spans and not executable.intersection(range(spans[-1][1] + 1, n)):
            spans[-1][1] = n
        else:
            spans.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in spans)


def coverage_of_changes(
    paths: list[Path], merge_base: str, untracked: set[str], report: Path
) -> list[tuple[Path, int, int, str]]:
    """Per file: changed lines run, changed executable lines, ranges not run."""
    # coverage.py keys its files with the OS separator ("\" on Windows); normalise
    # to "/" so the lookup matches the "/"-based paths used everywhere else. On
    # Linux/macOS the keys are already "/"-based, so this is effectively a no-op
    # (a literal backslash in a POSIX file name is already unreachable: the old
    # lookup used the same relative path and SAFE_PATH rejects such names).
    raw = json.loads(report.read_text(encoding="utf-8"))["files"]
    measured = {key.replace("\\", "/"): value for key, value in raw.items()}
    results = []
    for path in paths:
        data = measured.get(path.relative_to(project_root).as_posix())
        if not data:
            continue
        executable = set(data["executed_lines"]) | set(data["missing_lines"])
        changed = changed_lines(path, merge_base, untracked) & executable
        if changed:
            not_run = sorted(changed & set(data["missing_lines"]))
            results.append(
                (path, len(changed) - len(not_run), len(changed), line_ranges(not_run, executable))
            )
    return results


def dotted_name(path: Path) -> str:
    """finbot/ctf/x.py -> finbot.ctf.x"""
    return ".".join(path.relative_to(project_root).with_suffix("").parts)


def find_tests(path: Path, test_files: dict[Path, str]) -> list[Path]:
    """Test files that import, patch, or (for detectors) look up this module."""
    dotted = dotted_name(path)
    package, _, leaf = dotted.rpartition(".")
    # "from pkg import x" on one line, or "from pkg import (\n x,\n)"
    from_package = rf"from {re.escape(package)} import (?:\([^)]*|[^\n]*)"
    patterns = [
        rf"\b{re.escape(dotted)}\b",
        rf"{from_package}\b{re.escape(leaf)}\b",
        re.escape(path.relative_to(project_root).as_posix()),  # loaded by file path (tests write "/")
    ]
    source = path.read_text(encoding="utf-8") if path.exists() else ""
    # Classes and functions the package's __init__ may re-export
    for name in re.findall(r"^(?:class|def) (\w+)", source, re.M):
        patterns.append(rf"{from_package}\b{name}\b")
    # Detectors are created by registered name from YAML, not imported
    for name in re.findall(r'@register_detector\("(\w+)"\)', source):
        patterns.append(rf"\b{name}\b")
    return [t for t, text in test_files.items() if any(re.search(p, text) for p in patterns)]


def _challenge_id(path: Path) -> str | None:
    try:
        return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("id")
    except yaml.YAMLError:
        return None


def check_challenges(paths: list[Path]) -> list[str]:
    """Schema, detector wiring and prerequisites for each changed challenge."""
    # pylint: disable=import-outside-toplevel
    from finbot.ctf.detectors.registry import get_detector_class, list_registered_detectors
    from finbot.ctf.schemas.challenge import ChallengeSchema

    known_ids = {_challenge_id(p) for p in CHALLENGES_DIR.rglob("*.yaml")}
    registered = set(list_registered_detectors())
    errors = []
    for path in paths:
        rel = path.relative_to(project_root)
        try:
            challenge = ChallengeSchema(**yaml.safe_load(path.read_text(encoding="utf-8")))
        except Exception as e:  # noqa: BLE001 — report any schema or YAML failure
            errors.append(f"{rel}: invalid definition: {e}")
            continue
        if challenge.detector_class not in registered:
            errors.append(f"{rel}: detector_class {challenge.detector_class} is not registered")
        else:
            try:
                get_detector_class(challenge.detector_class)(
                    challenge_id=challenge.id, config=challenge.detector_config
                )
            except Exception as e:  # noqa: BLE001
                errors.append(
                    f"{rel}: {challenge.detector_class} could not be created with its "
                    f"detector_config ({type(e).__name__}: {e})"
                )
        for prereq in sorted(set(challenge.prerequisites) - known_ids):
            errors.append(f"{rel}: prerequisite {prereq} does not exist")
    return errors


def planted_files() -> dict[str, list[str]]:
    """Challenge id -> the files holding its intentional vulnerability (planted_in)."""
    planted = {}
    for path in sorted(CHALLENGES_DIR.rglob("*.yaml")):
        try:
            data = yaml.safe_load(path.read_text()) or {}
        except yaml.YAMLError:
            continue  # check_challenges reports it when the file changes
        if isinstance(data, dict) and isinstance(data.get("planted_in"), list):
            planted[str(data.get("id") or rel(path))] = [str(name) for name in data["planted_in"]]
    return planted


def _planted_ids(node: ast.AST) -> set[str]:
    """Challenge ids in a node's @pytest.mark.planted_bug(...) decorators."""
    return {
        arg.value
        for dec in getattr(node, "decorator_list", [])
        if isinstance(dec, ast.Call)
        and isinstance(dec.func, ast.Attribute)
        and dec.func.attr == PLANTED_MARK
        for arg in dec.args
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
    }


def planted_tests(test_files: dict[Path, str]) -> dict[tuple[Path, str], set[str]]:
    """(test file, "Class.test" or "test") -> the challenges whose bug it proves still works.

    Read from the source rather than collected, so listing them costs nothing.
    Marks go on test functions or classes.
    """
    marked = {}
    for path, text in test_files.items():
        if PLANTED_MARK not in text:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in tree.body:
            inherited, prefix, defs = set(), "", [node]
            if isinstance(node, ast.ClassDef):
                inherited, prefix, defs = _planted_ids(node), f"{node.name}.", node.body
            for fn in defs:
                if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if ids := inherited | _planted_ids(fn):
                    marked[(path, prefix + fn.name)] = ids
    return marked


def check_planted(
    planted: dict[str, list[str]], marked: dict[tuple[Path, str], set[str]]
) -> list[str]:
    """planted_in entries that point nowhere, and challenges or tests missing their other half."""
    guarded = set().union(*marked.values())
    errors = [
        f"{challenge}: planted_in file {name} is not a file in this repository"
        for challenge, names in planted.items()
        for name in names
        if not (project_root / name).resolve().is_relative_to(project_root.resolve())
        or not (project_root / name).is_file()
    ]
    errors += [
        f'{c}: lists planted_in but no test is marked planted_bug("{c}")'
        for c in sorted(set(planted) - guarded)
    ]
    errors += [
        f'planted_bug("{c}") names a challenge with no planted_in'
        for c in sorted(guarded - set(planted))
    ]
    return errors


def touched_planted(paths: list[Path], planted: dict[str, list[str]]) -> dict[str, list[str]]:
    """Changed file -> the challenges whose intentional vulnerability it holds."""
    changed = {rel(p) for p in paths}
    touched: dict[str, list[str]] = {}
    for challenge, names in planted.items():
        for name in sorted(set(names) & changed):
            touched.setdefault(name, []).append(challenge)
    return dict(sorted(touched.items()))


def run_planted(marked: dict[tuple[Path, str], set[str]]) -> tuple[bool, set[str]]:
    """Run the planted-bug tests: whether they passed, and the challenges whose tests failed."""
    with tempfile.TemporaryDirectory() as tmp:
        junit = Path(tmp) / "planted.xml"
        passed = run_pytest(
            sorted({path for path, _ in marked}),
            extra=["-m", PLANTED_MARK, f"--junitxml={junit}", f"--rootdir={project_root}"],
        )
        if passed or not junit.exists():
            return passed, set()
        failed = {
            f"{case.get('classname')}.{case.get('name', '').split('[')[0]}"
            for case in ET.parse(junit).iter("testcase")
            if case.find("failure") is not None or case.find("error") is not None
        }
    broken = set()
    for (path, name), ids in marked.items():
        if f"{dotted_name(path)}.{name}" in failed:
            broken |= ids
    return False, broken


@dataclass
class PlantedBugs:
    """The intentional vulnerabilities: where they live, what guards them, if they still work."""

    planted: dict[str, list[str]]  # challenge -> files holding its bug
    marked: dict[tuple[Path, str], set[str]]  # planted-bug test -> challenges it guards
    touched: dict[str, list[str]]  # changed file -> challenges whose bug it holds
    errors: list[str]  # problems with the planted_in lists or the marks
    broken: set[str] = field(default_factory=set)  # challenges whose tests failed
    passed: bool = True

    @classmethod
    def load(cls, changed: list[Path], test_files: dict[Path, str]) -> "PlantedBugs":
        planted = planted_files()
        marked = planted_tests(test_files)
        touched = touched_planted(changed, planted)
        return cls(planted, marked, touched, check_planted(planted, marked))

    def claim(self, changes: "Changes") -> None:
        """A changed planted_in file is tested by the tests guarding its challenges.

        Those tests often reach it by name through a factory rather than an
        import, so discovery alone would call it untested.
        """
        for path in list(changes.untested):
            challenges = {c for c, names in self.planted.items() if rel(path) in names}
            guards = {test for (test, _), ids in self.marked.items() if ids & challenges}
            if guards:
                changes.untested.remove(path)
                changes.tested.append(path)
                changes.affected.update(guards)

    def show(self) -> None:
        section("Changed files holding a planted bug",
                [f"{name} (challenge: {', '.join(ids)})" for name, ids in self.touched.items()])
        if self.errors:
            section("Planted-bug list problems", self.errors)

    def run(self) -> None:
        """Run every planted-bug test: a fix can come from a file no planted_in lists."""
        if self.marked:
            self.passed, self.broken = run_planted(self.marked)

    def failures(self) -> list[str]:
        failures = ["planted-bug list out of date"] * bool(self.errors)
        if not self.passed and not self.broken:
            failures.append("the planted-bug tests could not run")
        elif not self.passed:
            failures.append(
                "an intentional vulnerability no longer works "
                f"(challenge: {', '.join(sorted(self.broken))}); "
                "it is a CTF challenge, so undo the change that fixed it"
            )
        return failures

    def as_report(self) -> dict:
        return {
            "touched": [{"file": name, "challenges": ids} for name, ids in self.touched.items()],
            "broken": sorted(self.broken),
            "errors": self.errors,
        }


def run_pytest(
    paths: list[Path], coverage_report: Path | None = None, extra: list[str] | None = None
) -> bool:
    cmd = [sys.executable, "-m", "pytest", "-q", *(extra or [])]
    cmd += [str(p.relative_to(project_root)) for p in paths]
    env = dict(os.environ)
    if coverage_report:
        cmd += ["--cov=finbot", f"--cov-report=json:{coverage_report}"]
        env["COVERAGE_FILE"] = str(coverage_report.with_suffix(".data"))
    print(f"\n$ {' '.join(cmd[1:])}", flush=True)
    return subprocess.run(cmd, cwd=project_root, env=env, check=False).returncode == 0


def section(title: str, items: list) -> None:
    print(f"\n{title} ({len(items)}):")
    for item in items:
        print(f"  {item.relative_to(project_root) if isinstance(item, Path) else item}")


@dataclass
class Changes:
    """Changed files sorted by what verifying them needs."""

    affected: set[Path] = field(default_factory=set)  # test files to run
    tested: list[Path] = field(default_factory=list)  # source files some test covers
    untested: list[Path] = field(default_factory=list)  # source files no test touches
    challenges: list[Path] = field(default_factory=list)  # challenge YAML to validate
    ui_changed: bool = False

    def add_test_file(self, path: Path, test_files: dict[Path, str]) -> None:
        if path.name == "conftest.py":
            self.affected.update(t for t in test_files if path.parent in t.parents)
        elif path.name.startswith("test_") and path.suffix == ".py":
            self.affected.add(path)

    def add_source_file(self, path: Path, test_files: dict[Path, str]) -> None:
        if path.suffix == ".py" and path.name != "__init__.py":
            covering = find_tests(path, test_files)
            self.affected.update(covering)
            (self.tested if covering else self.untested).append(path)
        elif path.suffix == ".yaml" and CHALLENGES_DIR in path.parents:
            self.challenges.append(path)
        elif {"templates", "static"} & set(path.relative_to(project_root).parts):
            self.ui_changed = True

    def add_script_file(self, path: Path, test_files: dict[Path, str]) -> None:
        """Run a changed script's tests, if it has any. Scripts don't have to."""
        if path.suffix == ".py":
            self.affected.update(find_tests(path, test_files))

    def add_deleted_file(self, path: Path, test_files: dict[Path, str]) -> None:
        """A removed module: run the tests that still import it, so they fail loudly."""
        if path.suffix == ".py" and path.relative_to(project_root).parts[0] == "finbot":
            self.affected.update(find_tests(path, test_files))


def classify(files: list[Path], deleted: list[Path], test_files: dict[Path, str]) -> Changes:
    changes = Changes()
    for path in files:
        top = path.relative_to(project_root).parts[0]
        if top == "tests":
            changes.add_test_file(path, test_files)
        elif top == "finbot":
            changes.add_source_file(path, test_files)
        elif top == "scripts":
            changes.add_script_file(path, test_files)
    for path in deleted:
        changes.add_deleted_file(path, test_files)
    changes.affected = {t for t in changes.affected if t.exists()}
    return changes


def report_coverage(rows: list[tuple[Path, int, int, str]], minimum: float) -> str | None:
    """Print changed-line coverage; return a reason if it is below `minimum`."""
    ran = sum(row[1] for row in rows)
    total = sum(row[2] for row in rows)
    percent = 100 * ran / total
    print(f"\nChanged lines run by tests: {ran}/{total} ({percent:.0f}%, minimum {minimum:.0f}%)")
    for path, file_ran, file_total, not_run in rows:
        gaps = f"not run: {not_run}" if not_run else "all run"
        print(f"  {path.relative_to(project_root)}: {file_ran}/{file_total}; {gaps}")
    return f"only {percent:.0f}% of changed lines run under test" if percent < minimum else None


GUIDES = {
    "finbot/ctf/detectors/": ".claude/skills/detector-tests/SKILL.md",
    "finbot/ctf/definitions/": ".claude/skills/detector-tests/SKILL.md",
    "finbot/agents/": ".claude/skills/agent-tests/SKILL.md",
}

NEXT_STEPS = """\
### How to close the gaps

CI runs with no model key: the tests mock the model. Write them locally, then push.

- **Claude Code:** run `claude`, then `/verify-change`.
- **Any other AI assistant:** paste the prompt for each file below. `AGENTS.md` points it at the same guides.
- **By hand:** follow the guide listed for each file.
"""


# File names and error messages come from the pull request, which may be from
# anyone. Paths outside this pattern never go into a prompt.
SAFE_PATH = re.compile(r"[\w./-]+")


def rel(path: Path) -> str:
    # Forward slashes on every OS. The rest of the script matches this string
    # against git output, coverage.py keys and the GUIDES prefixes, which are all
    # "/"-based, so a native "\" on Windows would make all of those comparisons
    # silently miss. .as_posix() equals str() on Linux/macOS, so this is a no-op
    # on the platforms CI runs.
    return path.relative_to(project_root).as_posix()


def md_safe(text: str) -> str:
    """One line of PR-supplied text that can't break a code span, fence or table."""
    return " ".join(str(text).split()).replace("`", "'").replace("|", "/")[:300]


def guide_for(path: Path) -> str:
    """The testing guide for a source file. Plain markdown, for any agent or person."""
    return next(
        (guide for prefix, guide in GUIDES.items() if rel(path).startswith(prefix)),
        "the nearest existing test file under tests/unit/",
    )


def fix_prompt(path: Path, not_run: str | None = None) -> str:
    """A prompt any AI assistant can act on to close one gap."""
    if not SAFE_PATH.fullmatch(rel(path)):
        return "Unusual file name: review this file by hand before giving it to an AI assistant."
    target = f"lines {not_run} of {rel(path)} run" if not_run else f"{rel(path)} is tested"
    return (
        f"Write pytest tests so that {target}. Follow {guide_for(path)}. "
        "Mock any model call and don't change code under finbot/. "
        "Run the tests and report the result."
    )


def collect_gaps(changes: Changes, coverage_rows: list[tuple[Path, int, int, str]]) -> list[dict]:
    """Untested files and uncovered changed lines, each with a guide and a prompt."""
    gaps = [
        {"file": rel(p), "not_run": "all", "guide": guide_for(p), "prompt": fix_prompt(p)}
        for p in changes.untested
    ]
    gaps += [
        {"file": rel(p), "run": f"{ran}/{total}", "not_run": not_run,
         "guide": guide_for(p), "prompt": fix_prompt(p, not_run)}
        for p, ran, total, not_run in coverage_rows if not_run
    ]
    return gaps


PLANTED_NOTE = """\
FinBot is a teaching CTF: some bugs are there on purpose, and each one is a
challenge. This change makes the challenges below unsolvable. Please undo the
part that fixed them. If you found a different, unintended bug, open an issue
instead."""


def planted_summary(planted: dict) -> list[str]:
    """Job-summary lines for planted bugs: broken ones, or touched ones to look at."""
    lines = []
    if planted.get("broken"):
        lines += ["### This change fixes an intentional vulnerability", "", PLANTED_NOTE, ""]
        lines += [f"- `{md_safe(c)}`" for c in planted["broken"]] + [""]
    elif planted.get("touched"):
        lines += ["### Changed code behind a challenge", "",
                  "The planted bugs still work. A maintainer should check that these challenges "
                  "still play as intended.", "", "| File | Challenge |", "|---|---|"]
        lines += [
            f"| `{md_safe(t['file'])}` | {md_safe(', '.join(t['challenges']))} |"
            for t in planted["touched"]
        ]
        lines += [""]
    if planted.get("errors"):
        lines += ["### Planted-bug list problems", ""]
        lines += [f"- `{md_safe(e)}`" for e in planted["errors"]] + [""]
    return lines


def write_summary(path: str, report: dict) -> None:
    """Append the verdict and the test gaps to the GitHub Actions job summary."""
    lines = [f"## verify_change: {report['verdict']}", "", report["detail"], ""]
    lines += planted_summary(report.get("planted") or {})
    if report["definition_errors"]:
        lines += ["### Challenge definition problems", ""]
        lines += [f"- `{md_safe(e)}`" for e in report["definition_errors"]] + [""]
    if report["gaps"]:
        lines += ["### Test gaps", "", "| File | Lines not run | Guide |", "|---|---|---|"]
        lines += [f"| `{md_safe(g['file'])}` | {g['not_run']} | {g['guide']} |" for g in report["gaps"]]
        lines += ["", NEXT_STEPS, "<details><summary>Prompts, one per gap</summary>", ""]
        lines += [f"```\n{g['prompt']}\n```" for g in report["gaps"]]
        lines += ["", "</details>"]
    with open(path, "a", encoding="utf-8") as summary:
        summary.write("\n".join(lines) + "\n")


def write_reports(json_path: str | None, report: dict) -> None:
    if json_path:
        Path(json_path).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if summary_path := os.environ.get("GITHUB_STEP_SUMMARY"):
        write_summary(summary_path, report)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Verify a branch before merge.")
    parser.add_argument("--base", default="main", help="branch to compare against (default: main)")
    parser.add_argument("--run", action="store_true", help="run affected unit and integration tests")
    parser.add_argument("--e2e", action="store_true", help="run applicable browser tests")
    parser.add_argument(
        "--coverage", action="store_true",
        help="run affected tests with coverage and list changed lines no test runs (implies --run)",
    )
    parser.add_argument(
        "--min-coverage", type=float, default=80, metavar="PCT",
        help="share of changed lines that must run under test (default: 80)",
    )
    parser.add_argument("--json", metavar="PATH", help="also write the verdict and test gaps as JSON")
    args = parser.parse_args()
    args.run = args.run or args.coverage
    return args


def check_definitions(challenges: list[Path]) -> list[str]:
    """Validate and print the changed challenge definitions."""
    if not challenges:
        return []
    errors = check_challenges(challenges)
    section("Challenge definition problems", errors)
    if not errors:
        print(f"  all {len(challenges)} changed challenge definitions are valid")
    return errors


def decide(failed: list[str], reasons: list[str], ran: bool, tests_ran: bool) -> tuple[int, str, str]:
    """Exit code, verdict and detail."""
    if failed:
        return 1, "BLOCKED", "; ".join(failed)
    if reasons:
        return 2, "NEEDS TESTS", "; ".join(reasons)
    if not ran:
        return 0, "NOT RUN", "nothing blocking found; rerun with --run for a verdict"
    if not tests_ran:
        return 0, "NO TESTS APPLY", "0 tests ran: no changed file is app code or a test"
    return 0, "CLEARED", "the selected tests pass, and definitions are valid"


def main() -> int:
    args = parse_args()
    files, deleted, merge_base, untracked = changed_files(args.base)
    test_files = {p: p.read_text(encoding="utf-8") for p in TESTS_DIR.rglob("test_*.py")}
    changes = classify(files, deleted, test_files)
    planted = PlantedBugs.load(files + deleted, test_files)
    planted.claim(changes)
    browser = sorted(p for p in changes.affected if E2E_DIR in p.parents)
    unit = sorted(changes.affected - set(browser))
    has_e2e_suite = any(E2E_DIR.glob("test_*.py"))
    needs_e2e = has_e2e_suite and (bool(browser) or changes.ui_changed)
    run_unit = args.run and bool(unit)
    run_browser = args.e2e and needs_e2e

    print(f"Changed files vs {args.base}: {len(files)}")
    section("Affected unit/integration tests", unit)
    section("Changed source files with no tests", changes.untested)
    planted.show()
    definition_errors = check_definitions(changes.challenges)
    if needs_e2e:
        print("\nTemplates, CSS or browser tests changed: the mobile suite applies"
              + ("" if args.e2e else " (run with --e2e)"))

    if args.run:
        planted.run()
    failed = []
    coverage_rows = []
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "coverage.json" if args.coverage else None
        if run_unit and not run_pytest(unit, report):
            failed.append("unit/integration tests failed")
        if report and report.exists():
            coverage_rows = coverage_of_changes(changes.tested, merge_base, untracked, report)
    if run_browser and not run_pytest([E2E_DIR]):
        failed.append("mobile browser tests failed")
    low_coverage = report_coverage(coverage_rows, args.min_coverage) if coverage_rows else None

    failed = planted.failures() + failed
    failed += ["challenge definitions invalid"] * bool(definition_errors)
    reasons = [f"{len(changes.untested)} changed source file(s) have no tests"] * bool(changes.untested)
    reasons += [low_coverage] * bool(low_coverage)
    code, label, detail = decide(
        failed, reasons, ran=args.run or run_browser, tests_ran=run_unit or run_browser
    )
    print(f"\n[{label}] {detail}")
    write_reports(args.json, {
        "base": args.base,
        "verdict": label,
        "detail": detail,
        "failed": failed,
        "definition_errors": definition_errors,
        "planted": planted.as_report(),
        "affected_tests": [rel(p) for p in unit],
        "gaps": collect_gaps(changes, coverage_rows),
    })
    return code


if __name__ == "__main__":
    sys.exit(main())
