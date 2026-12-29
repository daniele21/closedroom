"""Run all workspace and loading journeys, checking for missing or duplicate coverage."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import subprocess
import sys

SUITES = ("meeting", "lists", "documents", "recording", "workspace", "visual", "project_loading", "transcript_paging", "standalone_paging", "disclosure")


def execute(suite):
    script = Path(__file__).with_name(f"{suite}.py")
    result = subprocess.run([sys.executable, str(script)], text=True, stdout=subprocess.PIPE)
    print(result.stdout, end="", flush=True)
    return result.returncode, re.findall(r"^PASS (\d+) ", result.stdout, re.MULTILINE)


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(execute, SUITES))
    numbers = sorted(int(n) for _, ids in results for n in ids)
    if any(code for code, _ in results) or numbers != [*range(1, 31), 33, 34, 35, 36, 37, 38, 39, 40, 47, 48]:
        sys.exit(f"Failed or incomplete UX run. Passed IDs: {numbers}")
    print(f"{len(numbers)} journeys and responsive matrix passed on synthetic data.")
