"""Commit the conformance report only while remote main is still the tested commit."""

from pathlib import Path
import subprocess
import sys


REPORT = "reports/conformance/yini-test-suite.txt"


def git(root: Path, *args: str, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, check=True, **kwargs)


def revision(root: Path, ref: str) -> str:
    return git(root, "rev-parse", ref, capture_output=True, text=True).stdout.strip()


def main_matches(root: Path, tested_sha: str) -> bool:
    git(root, "fetch", "--no-tags", "origin", "refs/heads/main")
    return revision(root, "FETCH_HEAD") == tested_sha


def publish_report(root: Path, tested_sha: str) -> int:
    report = root / REPORT
    if not report.is_file() or report.stat().st_size == 0:
        print("No nonempty conformance report was produced.")
        return 0

    if revision(root, "HEAD") != tested_sha:
        raise RuntimeError("The checkout does not match the tested commit.")
    if not main_matches(root, tested_sha):
        print("Skipping report update because main has advanced.")
        return 0

    # Track only this file, including the first report beneath the ignore rule.
    git(root, "add", "--force", "--", REPORT)
    diff = subprocess.run(
        ["git", "diff", "--cached", "--quiet", "--", REPORT], cwd=root
    )
    if diff.returncode == 0:
        print("The conformance report is unchanged.")
        return 0
    if diff.returncode != 1:
        diff.check_returncode()

    git(
        root,
        "-c", "user.name=github-actions[bot]",
        "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit", "--only",
        "-m", "chore: update YINI conformance report",
        "-m", f"Tested commit: {tested_sha}",
        "--", REPORT,
    )

    push = subprocess.run(["git", "push", "origin", "HEAD:refs/heads/main"], cwd=root)
    if push.returncode != 0:
        # A normal push rejects a report if another commit wins the race.
        if not main_matches(root, tested_sha):
            print("Skipping report update because main advanced during publication.")
            return 0
        return push.returncode
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python scripts/publish_conformance_report.py <tested-sha>")
    try:
        raise SystemExit(publish_report(Path(__file__).resolve().parent.parent, sys.argv[1]))
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode)
