"""Run the shared conformance suite and replace its combined output report."""

import os
from pathlib import Path
import subprocess
import sys


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    report_path = root / "reports/conformance/yini-test-suite.txt"
    adapter = root / ("yini-test-adapter.exe" if os.name == "nt" else "yini-test-adapter")
    command = [
        sys.executable,
        "-m",
        "yini_test",
        "all",
        "--all-modes",
        "--adapter",
        str(adapter),
        "--input",
        "{input}",
        "--mode",
        "{mode}",
    ]

    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("wb") as report:
        # Merge the streams in the child so both are drained in their write order.
        with subprocess.Popen(
            command,
            cwd=root,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        ) as suite:
            while chunk := suite.stdout.read1(65536):
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
                report.write(chunk)
                report.flush()
            status = suite.wait()

    return status if status >= 0 else 128 - status


if __name__ == "__main__":
    raise SystemExit(main())
