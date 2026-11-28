"""Run the complete research analysis under memory monitoring and publish verified output."""
import argparse
import os
import runpy
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from memory_guard import MemoryGuard, MemoryPressure, TARGET
from run_benchmark import ROOT, benchmark_lock


def run_script(name, *args):
    path = Path(__file__).with_name(f"{name}.py")
    original = sys.argv
    try:
        sys.argv = [str(path), *map(str, args)]
        runpy.run_path(str(path), run_name="__main__")
    finally:
        sys.argv = original


def publish(staged, destination):
    previous = None
    if destination.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        previous = destination.with_name(f"{destination.name}.previous-{stamp}")
        destination.rename(previous)
    try:
        staged.rename(destination)
    except OSError:
        if previous is not None:
            previous.rename(destination)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    results = args.results.resolve()
    with benchmark_lock():
        if not (results / "raw").is_dir():
            raise SystemExit("No raw benchmark results are available")
        staged = Path(tempfile.mkdtemp(prefix="analysis-incomplete-", dir=results))
        try:
            with MemoryGuard(results / "memory-analysis.csv", "analysis", lambda: os._exit(75)) as guard:
                used, total, device, capacity = guard.sample()
                if max(100 * (used + 6 * 2**30) / total, 100 * device / capacity) >= TARGET:
                    raise MemoryPressure("Insufficient memory headroom for analysis")
                run_script("verify_data")
                run_script("verify_results", "--results", results, "--require-complete",
                           "--out", staged / "verification.json")
                run_script("audit_results", "--results", results, "--out", staged)
                run_script("analyse", "--raw", results / "raw", "--out", staged, "--no-reference-steps-sensitivity")
                run_script("verify_analysis", "--raw", results / "raw", "--processed", staged)
                guard.check()
            guard.check()
            publish(staged, results / "processed")
        except MemoryPressure as exc:
            raise SystemExit(str(exc)) from exc
        finally:
            if staged.exists() and staged.resolve().parent == results:
                shutil.rmtree(staged)


if __name__ == "__main__":
    main()
