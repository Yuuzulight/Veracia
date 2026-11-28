"""Check full and repeat run coverage, then write quality and timing summaries."""
import argparse
import csv
import hashlib
import json
import math
import statistics
from collections import Counter
from pathlib import Path

from run_benchmark import ROOT, load_cases


def read_jsonl(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def validate_session(path, model, expected_count, cfg, prefix_rows=0):
    sessions = read_jsonl(path)
    written = prefix_rows
    for session in sessions:
        if session["model"] != model:
            raise ValueError(f"{path}: wrong model in metadata")
        idle_w, idle_vram = session["idle_w_before"], session["vram_mb_before_load"]
        if not (0 <= idle_w <= cfg["idle_max_w"] and 0 <= idle_vram <= cfg["idle_max_vram_mb"]):
            raise ValueError(f"{path}: idle baseline exceeds benchmark limits")
        if "rows_written" not in session:  # the original launcher wrote one record after it finished
            if len(sessions) != 1 or "finished" not in session or "load_s" not in session:
                raise ValueError(f"{path}: ambiguous legacy metadata")
            return sessions
        if session["rows_before"] != written:
            raise ValueError(f"{path}: metadata continuity error at row {written}")
        written += session["rows_written"]
    if written != expected_count or sessions[-1]["status"] != "completed":
        raise ValueError(f"{path}: metadata does not attest to {expected_count} completed rows")
    return sessions


def legacy_checkpoint(path, model):
    note = path.with_name("legacy-14b-checkpoint.json")
    if model != "qwen3-14b" or not note.is_file():
        return None
    evidence = json.loads(note.read_text(encoding="utf-8"))
    if (evidence["model"] != model or evidence["rows"] <= 0 or
            evidence["idle_metadata_available"] is not False):
        raise ValueError(f"{note}: invalid legacy checkpoint record")
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for _ in range(evidence["rows"]):
            line = f.readline()
            if not line.endswith(b"\n"):
                raise ValueError(f"{path}: missing row from legacy checkpoint")
            digest.update(line)
    if digest.hexdigest() != evidence["sha256"]:
        raise ValueError(f"{path}: legacy checkpoint hash does not match")
    return evidence


def audit_run(path, cases, cfg):
    results, metadata = {}, {}
    for model in cfg["models"]:
        source = path / f"{model}.jsonl"
        rows = read_jsonl(source)
        by_id = {row["id"]: row for row in rows}
        if len(rows) != len(cases) or by_id.keys() != cases.keys():
            raise ValueError(f"{source}: expected {len(cases)} unique IDs, found {len(rows)} rows and "
                             f"{len(by_id)} unique IDs")
        for key, row in by_id.items():
            if row["model"] != model or any(row[k] != cases[key][k] for k in ("dataset", "lang", "label")):
                raise ValueError(f"{source}: wrong case metadata for {key}")
            if not row.get("error"):
                wall_s = row["cost"]["wall_s"]
                if not math.isfinite(wall_s) or wall_s <= 0:
                    raise ValueError(f"{source}: invalid timing for {key}")
        results[model] = by_id
        session_path = path / f"{model}.meta.jsonl"
        prefix = legacy_checkpoint(source, model)
        sessions = validate_session(session_path, model, len(cases), cfg, prefix["rows"] if prefix else 0)
        metadata[model] = {
            "rows": len(rows), "prediction_sha256": sha256(source),
            "metadata_sha256": sha256(session_path), "sessions": sessions,
        }
        if prefix:
            metadata[model]["legacy_checkpoint"] = prefix
            print(f"{path.name} {model}: {prefix['rows']} preserved rows lack original idle metadata")
        print(f"{path.name} {model}: verified {len(rows)} unique IDs and {len(sessions)} session record(s)")
    return results, metadata


def quality_counts(rows, cases):
    counts = {}
    for key, row in rows.items():
        cell = row["dataset"], row["lang"]
        result = counts.setdefault(cell, Counter())
        mcq = cases[key]["input"]["kind"] == "mcq"
        result["n"] += 1
        result["correct"] += bool(row.get("correct"))
        result["errors"] += bool(row.get("error"))
        result["no_answer"] += mcq and row.get("pred") is None and not row.get("error")
        result["truncated"] += not mcq and row.get("finish_reason") == "length"
    return [{"dataset": dataset, "lang": lang, **counts[dataset, lang]} for dataset, lang in sorted(counts)]


def timing_summary(full, repeats):
    timing = []
    for model, full_rows in full.items():
        for dataset in ("all", "belebele", "mmlu_prox", "mgsm"):
            runs = [repeat[model] for repeat in repeats]
            ids = [key for key, row in runs[0].items() if dataset == "all" or row["dataset"] == dataset]
            if not all("cost" in run[key] for run in runs for key in ids):
                raise ValueError(f"{model} {dataset}: repeat contains a request without timing")
            means = [statistics.mean(run[key]["cost"]["wall_s"] for key in ids) for run in runs]
            timing.append({
                "model": model, "dataset": dataset, "n": len(ids),
                "r1_mean_wall_s": means[0], "r2_mean_wall_s": means[1], "r3_mean_wall_s": means[2],
                "mean_wall_s": statistics.mean(means), "sd_between_repeat_means_s": statistics.stdev(means),
                "prediction_changes_vs_full": [sum(run[key].get("pred") != full_rows[key].get("pred")
                                                   for key in ids) for run in runs],
            })
    return timing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=ROOT / "results")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    cfg = json.loads((ROOT / "configs" / "run.json").read_text())
    full_cases = {case["id"]: case for case in load_cases(cfg, None)}
    repeat_cases = {case["id"]: case for case in load_cases(cfg, 201)}
    full, full_meta = audit_run(args.results / "raw", full_cases, cfg)
    repeat_runs = [audit_run(args.results / "repeats" / f"r{r}", repeat_cases, cfg) for r in range(1, 4)]
    timing = timing_summary(full, [rows for rows, _ in repeat_runs])
    quality = [{"model": model, **row} for model, rows in full.items() for row in quality_counts(rows, full_cases)]
    out = args.out or args.results / "processed"
    out.mkdir(parents=True, exist_ok=True)
    with (out / "quality_by_cell.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(quality[0]))
        writer.writeheader()
        writer.writerows(quality)
    (out / "timing_repeats.json").write_text(json.dumps(timing, indent=2) + "\n", encoding="utf-8")
    meta = {"full": full_meta, "repeats": [meta for _, meta in repeat_runs]}
    (out / "session_metadata.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
