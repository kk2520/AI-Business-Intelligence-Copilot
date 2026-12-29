"""Run the whole test suite in parallel and check that no test was skipped by accident.

Usage, from the project root:  python tools/run_tests.py

It runs exactly the same tests as "python -m unittest discover tests", but splits them
over several processes, because the tests of the user interface are slow.
"""

import os
import subprocess
import sys
import unittest
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# More processes than this make the interface tests hit their time limits.
WORKERS = min(8, os.cpu_count() or 1)
# Test files that start the app. Their tests are spread over the processes.
SLOW_WORDS = ("_app", "_view", "_pages")


def list_tests(suite: unittest.TestSuite) -> list[str]:
    ids = []
    for item in suite:
        ids += list_tests(item) if isinstance(item, unittest.TestSuite) else [item.id()]
    return ids


def run(ids: list[str]) -> tuple[int, str]:
    paths = [str(ROOT), str(ROOT / "tests"), os.environ.get("PYTHONPATH", "")]
    environment = os.environ | {"PYTHONPATH": os.pathsep.join(paths)}
    result = subprocess.run(
        [sys.executable, "-m", "unittest", *ids],
        cwd=ROOT, env=environment, capture_output=True, text=True, encoding="utf-8",
        errors="replace",
    )  # fmt: skip
    return result.returncode, result.stderr


def main() -> int:
    sys.path.insert(0, str(ROOT))
    ids = list_tests(unittest.defaultTestLoader.discover(str(ROOT / "tests")))
    slow = [i for i in ids if any(word in i.split(".")[0] for word in SLOW_WORDS)]
    groups = defaultdict(list)
    for position, test in enumerate(slow):
        groups[position % (WORKERS - 1 or 1)].append(test)
    groups["fast"] = [i for i in ids if i not in set(slow)]

    ran, failed = 0, False
    with ThreadPoolExecutor(WORKERS) as pool:
        for code, output in pool.map(run, [g for g in groups.values() if g]):
            summary = [line for line in output.splitlines() if line.startswith("Ran ")]
            ran += int(summary[0].split()[1]) if summary else 0
            if code:
                failed = True
                print(output)
    print(f"Found {len(ids)} tests, ran {ran}: {'FAILED' if failed else 'OK'}")
    return int(failed or ran != len(ids))


if __name__ == "__main__":
    sys.exit(main())
