"""Independently audit result coverage, labels, scores, costs and timing repeats."""
import argparse
import csv
import hashlib
import json
import math
import random
import statistics
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def records(path):
    with path.open("rb") as f:
        for line in f:
            if not line.endswith(b"\n"):
                break  # a live writer may still be flushing the final row
            if line.strip():
                yield json.loads(line)


def expected_cases(config, pilot=None):
    datasets = [list(records(ROOT / "data" / f"{d}.jsonl")) for d in config["datasets"]]
    rng = random.Random(config["seed"])
    selected = [case for group in datasets for case in
                (rng.sample(group, pilot // len(datasets)) if pilot else group)]
    rng.shuffle(selected)
    return {case["id"]: case for case in selected}


def audit(directory, model, cases, config):
    path = directory / f"{model}.jsonl"
    meta_path = directory / f"{model}.meta.jsonl"
    seen, issues, strata = {}, [], defaultdict(Counter)
    elapsed = defaultdict(list)
    digest = hashlib.sha256()
    if path.exists():
        with path.open("rb") as f:
            for i, line in enumerate(f, 1):
                if not line.endswith(b"\n"):
                    issues.append(f"unterminated row {i}")
                    break
                digest.update(line)
                try:
                    row = json.loads(line)
                    key = row["id"]
                    case = cases[key]
                    if key in seen or row["model"] != model or any(
                        row[k] != case[k] for k in ("dataset", "lang", "label")
                    ):
                        raise ValueError("duplicate or mismatched identity")
                    seen[key] = row
                    counts = strata[case["dataset"]]
                    counts["rows"] += 1
                    if "error" in row:
                        counts["runtime_errors"] += 1
                        continue
                    pred, label = row["pred"], case["label"]
                    mcq = case["input"]["kind"] == "mcq"
                    if mcq:
                        options = "ABCDEFGHIJ"[:len(case["input"]["options"])]
                        if pred is not None and (not isinstance(pred, str) or len(pred) != 1 or pred not in options):
                            raise ValueError("invalid option")
                        correct = pred == label
                        counts["format_failures"] += pred is None
                    else:
                        correct = pred is not None and math.isfinite(pred) and abs(pred - label) < 1e-6
                        counts["missing_numbers"] += pred is None
                        counts["token_cap_hits"] += row["finish_reason"] == "length"
                    if row["correct"] is not correct:
                        raise ValueError("score disagrees with pinned label")
                    confidence = row["confidence"]
                    if confidence is not None and (
                        not math.isfinite(confidence) or (mcq and not 0 <= confidence <= 1)
                    ):
                        raise ValueError("invalid confidence")
                    cost = row["cost"]
                    for k in ("wall_s", "ttft_s", "energy_j", "vram_mb", "prompt_tokens", "output_tokens"):
                        if not math.isfinite(cost[k]) or cost[k] < 0:
                            raise ValueError(f"invalid cost {k}")
                    if cost["wall_s"] <= 0 or cost["prompt_tokens"] <= 0:
                        raise ValueError("missing request timing or prompt tokens")
                    counts["correct"] += correct
                    elapsed[case["dataset"]].append(cost["wall_s"])
                except (KeyError, ValueError, TypeError) as exc:
                    issues.append(f"row {i}: {exc}")
    if list(seen) != list(cases)[:len(seen)]:
        issues.append("checkpoint order differs from the seeded case order")
    meta = list(records(meta_path)) if meta_path.exists() else []
    if len(seen) == len(cases) and not meta:
        issues.append("missing session metadata")
    for session in meta:
        if session["model"] != model:
            issues.append("session metadata identifies a different model")
        if "idle_w_before" in session and session["idle_w_before"] > config["idle_max_w"]:
            issues.append("idle power exceeded admission threshold")
        if "vram_mb_before_load" in session and session["vram_mb_before_load"] > config["idle_max_vram_mb"]:
            issues.append("idle VRAM exceeded admission threshold")
    if meta and "rows_before" in meta[-1] and meta[-1]["rows_before"] + meta[-1]["rows_written"] != len(seen):
        issues.append("last session row count disagrees with checkpoint")
    metrics = {}
    for d, counts in strata.items():
        metrics[d] = {**counts, "accuracy": counts["correct"] / counts["rows"],
                      "mean_wall_s": statistics.fmean(elapsed[d]) if elapsed[d] else None}
    all_times = [t for group_times in elapsed.values() for t in group_times]
    return {
        "rows": len(seen), "expected": len(cases), "sha256": digest.hexdigest() if path.exists() else None,
        "accuracy": sum(c["correct"] for c in strata.values()) / len(seen) if seen else None,
        "mean_wall_s": statistics.fmean(all_times) if all_times else None,
        "issues": issues, "sessions": meta, "by_dataset": metrics,
    }, seen


def memory_summary(directory):
    summary = {}
    for path in sorted(directory.rglob("memory*.csv")):
        peaks = defaultdict(lambda: {"samples": 0, "peak_ram_pct": 0, "peak_vram_pct": 0,
                                     "at_or_above_target": 0, "above_ceiling": 0})
        with path.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                ram, vram = (float(row[k]) for k in ("ram_pct", "vram_pct"))
                values = peaks[row["run"]]
                values["samples"] += 1
                values["peak_ram_pct"] = max(ram, values["peak_ram_pct"])
                values["peak_vram_pct"] = max(vram, values["peak_vram_pct"])
                values["at_or_above_target"] += max(ram, vram) >= 90
                values["above_ceiling"] += max(ram, vram) > 95
        summary[path.relative_to(directory).as_posix()] = peaks
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=ROOT / "results")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--require-complete", action="store_true")
    args = parser.parse_args()
    config = json.loads((ROOT / "configs" / "run.json").read_text(encoding="utf-8"))
    cases, pilot = expected_cases(config), expected_cases(config, 201)
    memory = memory_summary(args.results)
    report = {"groups": len({c["group"] for c in cases.values()}), "full": {}, "repeats": {},
              "memory": memory}
    complete = True
    for model in config["run_order"]:
        full, rows = audit(args.results / "raw", model, cases, config)
        report["full"][model] = full
        repeats, means, agreements = [], [], []
        for i in range(1, 4):
            run, sample = audit(args.results / "repeats" / f"r{i}", model, pilot, config)
            pairs = [(rows[key], sample[key]) for key in sample.keys() & rows.keys()]
            agreements.append({"compared": len(pairs),
                               "same_prediction": sum(a["pred"] == b["pred"] for a, b in pairs)})
            repeats.append(run)
            if run["rows"] == len(pilot) and run["mean_wall_s"] is not None:
                means.append(run["mean_wall_s"])
        report["repeats"][model] = {"runs": repeats, "agreement_with_full": agreements,
                                   "mean_run_wall_s": statistics.fmean(means) if len(means) == 3 else None,
                                   "sd_run_wall_s": statistics.stdev(means) if len(means) == 3 else None}
        for run in [full, *repeats]:
            complete &= run["rows"] == run["expected"] and not run["issues"] and not any(
                d.get("runtime_errors", 0) for d in run["by_dataset"].values())
    report["complete"] = complete
    report["monitored_ceiling_met"] = not any(
        run["above_ceiling"] for groups in memory.values() for run in groups.values())
    payload = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload, encoding="utf-8")
    else:
        print(payload, end="")
    if args.require_complete and not (complete and report["monitored_ceiling_met"]):
        raise SystemExit("Research coverage or monitored memory audit did not pass")


if __name__ == "__main__":
    main()
