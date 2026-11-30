"""Check report capture and publication without using the project remote."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parent
REPORT = Path("reports/conformance/yini-test-suite.txt")


class CaptureTests(unittest.TestCase):
    def test_output_and_status_are_preserved_and_previous_report_is_replaced(self):
        for status in (0, 7):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as directory:
                # 1. Arrange.
                root = Path(directory)
                scripts = root / "scripts"
                scripts.mkdir()
                runner = scripts / "run_conformance_tests.py"
                shutil.copyfile(SCRIPTS / runner.name, runner)
                suite = root / "yini_test"
                suite.mkdir()
                (suite / "__init__.py").touch()
                (suite / "__main__.py").write_text(
                    "import os, sys\n"
                    "from pathlib import Path\n"
                    "root = Path.cwd()\n"
                    "adapter = root / ('yini-test-adapter.exe' if os.name == 'nt' else 'yini-test-adapter')\n"
                    "assert sys.argv[1:] == ['all', '--all-modes', '--adapter', str(adapter), "
                    "'--input', '{input}', '--mode', '{mode}']\n"
                    "assert os.environ['PYTHONUNBUFFERED'] == '1'\n"
                    "os.write(1, b'stdout: begin\\n')\n"
                    "os.write(2, b'stderr: begin\\n')\n"
                    "sys.stdout.buffer.write(b'x' * 200000)\n"
                    "sys.stdout.buffer.flush()\n"
                    "sys.stderr.buffer.write(b'y' * 200000)\n"
                    "sys.stderr.buffer.flush()\n"
                    "os.write(1, b'\\nstdout: end\\n')\n"
                    "os.write(2, b'stderr: end\\n')\n"
                    "raise SystemExit(int(os.environ['SUITE_EXIT']))\n",
                    encoding="utf-8",
                )
                env = {**os.environ, "PYTHONPATH": str(root), "SUITE_EXIT": str(status)}
                # The passing run starts without a report directory.
                if status:
                    (root / REPORT).parent.mkdir(parents=True)
                    (root / REPORT).write_text("obsolete report\n" * 100000)

                # 2. Act.
                result = subprocess.run(
                    [sys.executable, str(runner)],
                    cwd=scripts,
                    env=env,
                    capture_output=True,
                    timeout=30,
                )

                # 3. Assert.
                expected = (
                    b"stdout: begin\nstderr: begin\n"
                    + b"x" * 200000
                    + b"y" * 200000
                    + b"\nstdout: end\nstderr: end\n"
                )
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(result.stdout, expected)
                self.assertEqual(result.stderr, b"")
                self.assertEqual((root / REPORT).read_bytes(), expected)


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.remote = self.root / "origin.git"
        self.work = self.root / "checkout"
        self.git(self.root, "init", "--bare", "--initial-branch=main", str(self.remote))
        self.git(self.root, "clone", str(self.remote), str(self.work))
        self.configure(self.work)
        (self.work / ".gitignore").write_text(
            "/reports/conformance/\n/yini-test-adapter\n*.exe\n", encoding="utf-8"
        )
        (self.work / "source.txt").write_text("Tested source.\n", encoding="utf-8")
        (self.work / "unrelated.txt").write_text("Original.\n", encoding="utf-8")
        self.git(self.work, "add", ".gitignore", "source.txt", "unrelated.txt")
        self.git(self.work, "commit", "-m", "Tested source")
        self.git(self.work, "push", "origin", "main")
        self.tested = self.git(self.work, "rev-parse", "HEAD")
        scripts = self.work / "scripts"
        scripts.mkdir()
        self.publisher = scripts / "publish_conformance_report.py"
        shutil.copyfile(SCRIPTS / self.publisher.name, self.publisher)

    def git(self, root, *args):
        return subprocess.run(
            ["git", *args], cwd=root, check=True, capture_output=True, text=True
        ).stdout.strip()

    def configure(self, root):
        self.git(root, "config", "user.name", "Test User")
        self.git(root, "config", "user.email", "test@example.invalid")
        self.git(root, "config", "commit.gpgsign", "false")
        self.git(root, "config", "core.autocrlf", "false")

    def report(self, content):
        path = self.work / REPORT
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def publish(self, tested=None):
        return subprocess.run(
            [sys.executable, str(self.publisher), tested or self.tested],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def remote_head(self):
        return self.git(self.remote, "rev-parse", "main")

    def stage_unrelated_output(self):
        (self.work / "unrelated.txt").write_text("Staged change.\n", encoding="utf-8")
        (self.work / "yini-test-adapter").write_bytes(b"Generated executable.")
        (self.work / "other-output.txt").write_text("Untracked output.\n", encoding="utf-8")
        self.git(self.work, "add", "unrelated.txt")

    def assert_report_commit(self, tested, content):
        head = self.remote_head()
        self.assertNotEqual(head, tested)
        self.assertEqual(self.git(self.remote, "rev-parse", "main^"), tested)
        self.assertEqual(
            self.git(self.remote, "diff-tree", "--no-commit-id", "--name-only", "-r", head),
            REPORT.as_posix(),
        )
        self.assertEqual(self.git(self.remote, "show", f"main:{REPORT.as_posix()}"), content.strip())
        self.assertIn(f"Tested commit: {tested}", self.git(self.remote, "log", "-1", "--format=%B"))
        identity = "github-actions[bot]\n41898282+github-actions[bot]@users.noreply.github.com"
        self.assertEqual(self.git(self.remote, "log", "-1", "--format=%an%n%ae"), identity)
        self.assertEqual(self.git(self.remote, "log", "-1", "--format=%cn%n%ce"), identity)
        self.assertEqual(self.git(self.work, "diff", "--cached", "--name-only"), "unrelated.txt")
        self.assertEqual(self.git(self.remote, "show", "main:unrelated.txt"), "Original.")

    def advance_main(self):
        other = self.root / "concurrent"
        self.git(self.root, "clone", "--branch=main", str(self.remote), str(other))
        self.configure(other)
        (other / "source.txt").write_text("Newer source.\n", encoding="utf-8")
        self.git(other, "add", "source.txt")
        self.git(other, "commit", "-m", "Newer main")
        self.git(other, "push", "origin", "main")
        return self.git(other, "rev-parse", "HEAD")

    def hook(self, hooks, name, body):
        helper = hooks / f"{name}.py"
        helper.write_text(body, encoding="utf-8")
        script = hooks / name
        # Git for Windows runs hooks through its bundled POSIX shell.
        script.write_text(
            "#!/bin/sh\nexec " + shlex.quote(Path(sys.executable).as_posix())
            + " " + shlex.quote(helper.as_posix()) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        script.chmod(0o755)

    def test_first_publication_and_tracked_update_only_commit_report(self):
        # 1. Arrange.
        self.report("First report, including failed results.\n")
        self.stage_unrelated_output()
        ignored = self.git(self.work, "check-ignore", REPORT.as_posix())
        self.assertEqual(ignored, REPORT.as_posix())

        # 2. Act.
        first = self.publish()

        # 3. Assert.
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assert_report_commit(self.tested, "First report, including failed results.\n")
        self.assertEqual(self.git(self.work, "ls-files", REPORT.as_posix()), REPORT.as_posix())

        # 1. Arrange.
        tested = self.remote_head()
        self.report("Replacement report.\n")

        # 2. Act.
        later = self.publish(tested)

        # 3. Assert.
        self.assertEqual(later.returncode, 0, later.stderr)
        self.assert_report_commit(tested, "Replacement report.\n")

    def test_missing_and_empty_reports_are_skipped(self):
        for content in (None, ""):
            with self.subTest(content=content):
                # 1. Arrange.
                if content is not None:
                    self.report(content)

                # 2. Act.
                result = self.publish()

                # 3. Assert.
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("No nonempty", result.stdout)
                self.assertEqual(self.remote_head(), self.tested)
                self.assertEqual(self.git(self.work, "diff", "--cached", "--name-only"), "")

    def test_unchanged_report_is_skipped(self):
        # 1. Arrange.
        self.report("Already published.\n")
        self.git(self.work, "add", "--force", "--", REPORT.as_posix())
        self.git(self.work, "commit", "-m", "Existing report")
        self.git(self.work, "push", "origin", "main")
        tested = self.remote_head()
        self.stage_unrelated_output()

        # 2. Act.
        result = self.publish(tested)

        # 3. Assert.
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("unchanged", result.stdout)
        self.assertEqual(self.remote_head(), tested)
        self.assertEqual(self.git(self.work, "diff", "--cached", "--name-only"), "unrelated.txt")

    def test_superseded_report_is_skipped_before_commit(self):
        # 1. Arrange.
        self.report("Outdated report.\n")
        self.stage_unrelated_output()
        newer = self.advance_main()

        # 2. Act.
        result = self.publish()

        # 3. Assert.
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("main has advanced", result.stdout)
        self.assertEqual(self.remote_head(), newer)
        self.assertEqual(self.git(self.work, "rev-parse", "HEAD"), self.tested)
        self.assertEqual(self.git(self.work, "diff", "--cached", "--name-only"), "unrelated.txt")

    def test_concurrent_main_update_is_not_overwritten(self):
        # 1. Arrange.
        self.report("Outdated report.\n")
        other = self.root / "concurrent"
        self.git(self.root, "clone", "--branch=main", str(self.remote), str(other))
        self.configure(other)
        (other / REPORT).parent.mkdir(parents=True)
        (other / REPORT).write_text("Newer report.\n", encoding="utf-8")
        self.git(other, "add", "--force", "--", REPORT.as_posix())
        self.git(other, "commit", "-m", "Newer report")
        newer = self.git(other, "rev-parse", "HEAD")
        self.hook(
            self.work / ".git/hooks", "pre-push",
            "import os, subprocess\n"
            "for name in subprocess.check_output(['git', 'rev-parse', '--local-env-vars'], "
            "text=True).splitlines():\n"
            "    os.environ.pop(name, None)\n"
            f"subprocess.check_call(['git', '-C', {str(other)!r}, 'push', 'origin', 'main'])\n",
        )

        # 2. Act.
        result = self.publish()

        # 3. Assert.
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("advanced during publication", result.stdout)
        self.assertEqual(self.remote_head(), newer)
        self.assertEqual(self.git(self.remote, "show", f"main:{REPORT.as_posix()}"), "Newer report.")
        self.assertEqual(self.git(self.remote, "rev-list", "--count", "main"), "2")

    def test_genuine_push_rejection_is_an_error(self):
        # 1. Arrange.
        self.report("Rejected report.\n")
        self.hook(
            self.remote / "hooks", "pre-receive",
            "import sys\nprint('Publication rejected.', file=sys.stderr)\nraise SystemExit(1)\n",
        )

        # 2. Act.
        result = self.publish()

        # 3. Assert.
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Publication rejected.", result.stderr)
        self.assertNotIn("Skipping report update", result.stdout)
        self.assertEqual(self.remote_head(), self.tested)

    def test_fetch_failure_is_an_error(self):
        # 1. Arrange.
        self.report("Unverifiable report.\n")
        self.git(self.work, "remote", "set-url", "origin", str(self.root / "missing.git"))

        # 2. Act.
        result = self.publish()

        # 3. Assert.
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.remote_head(), self.tested)
        self.assertEqual(self.git(self.work, "rev-parse", "HEAD"), self.tested)

    def test_mismatched_checkout_is_an_error(self):
        # 1. Arrange.
        self.report("Report for a different checkout.\n")

        # 2. Act.
        result = self.publish("0" * 40)

        # 3. Assert.
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("checkout does not match", result.stderr)
        self.assertEqual(self.remote_head(), self.tested)


if __name__ == "__main__":
    unittest.main()
