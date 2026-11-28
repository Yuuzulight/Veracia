"""Letter-restricted rescoring of multiple-choice format failures (DECISIONS.md, 2026-11-29 amendment).

Usage:
  python research/scripts/rescore_mcq.py --models qwen3-1.7b qwen3-8b   # rescore failures + 50-item check
  python research/scripts/rescore_mcq.py --merge                        # write results/amended_raw/

Only items whose original top-20 first-token log-probabilities held no valid option letter are rescored.
A seeded sample of answered items is rescored too, and --merge refuses to run unless every one of them
reproduces its original prediction. Timings, energy and MGSM rows are copied unchanged.
"""
import argparse
import json
import random
import shutil
import sys
from contextlib import ExitStack

import requests

import memory_guard
from memory_guard import MemoryGuard, MemoryPressure
from run_benchmark import ROOT, benchmark_lock, load_cases

sys.path.insert(0, str(ROOT.parent))
from veracia.plugins.slm_routing.client import LETTERS, LlamaServer, mcq_messages  # noqa: E402

RAW, OUT, AMENDED = ROOT / "results" / "raw", ROOT / "results" / "rescored", ROOT / "results" / "amended_raw"
CHECK_N = 50


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def letter_probs(url, messages, n_options, seed):
    """Probability of each valid letter as the first token, renormalised over the valid letters only.

    A grammar limits the first token to the valid letters; with temperature 1 and no truncation samplers,
    the post-sampling probabilities are the model's softmax restricted to those letters.
    """
    templated = requests.post(f"{url}/apply-template", timeout=60, json={
        "messages": messages, "chat_template_kwargs": {"enable_thinking": False}})
    templated.raise_for_status()
    r = requests.post(f"{url}/completion", timeout=600, json={
        "prompt": templated.json()["prompt"], "n_predict": 1, "n_probs": n_options, "post_sampling_probs": True,
        "grammar": f"root ::= [{LETTERS[0]}-{LETTERS[n_options - 1]}]", "temperature": 1.0, "top_k": 0,
        "top_p": 1.0, "min_p": 0.0, "seed": seed, "cache_prompt": False})
    r.raise_for_status()
    top = r.json()["completion_probabilities"][0]["top_probs"]
    probs = {t["token"]: t["prob"] for t in top if t["token"] in LETTERS[:n_options]}
    z = sum(probs.values())
    if not probs or z <= 0:
        raise RuntimeError(f"No valid letter returned: {top}")
    return {k: v / z for k, v in probs.items()}


def targets(name, cases, seed):
    original = {r["id"]: r for r in read_jsonl(RAW / f"{name}.jsonl")}
    failures = [c for c in cases if original[c["id"]]["pred"] is None]
    answered = [c for c in cases if original[c["id"]]["pred"] is not None]
    check = random.Random(f"{seed}-{name}").sample(answered, CHECK_N)
    return [(c, "failure") for c in failures] + [(c, "check") for c in check], original


def rescore(cfg, name, cases):
    OUT.mkdir(parents=True, exist_ok=True)
    out_path = OUT / f"{name}.jsonl"
    done = {r["id"] for r in read_jsonl(out_path)} if out_path.exists() else set()
    work, original = targets(name, cases, cfg["seed"])
    todo = [(c, role) for c, role in work if c["id"] not in done]
    print(f"[{name}] {len(done)} done, {len(todo)} to rescore", flush=True)
    if not todo:
        return
    spec = cfg["models"][name]
    server = LlamaServer(cfg["llama_server"], spec["path"], cfg["port"], cfg["ctx"])
    with MemoryGuard(OUT / "memory.csv", name, server.interrupt) as guard, ExitStack() as stack:
        guard.preflight(name, spec["path"])
        stack.callback(server.close)
        server.start(guard.check)
        with out_path.open("a", encoding="utf-8") as f:
            for i, (case, role) in enumerate(todo, 1):
                guard.check()
                inp = case["input"]
                probs = letter_probs(server.url, mcq_messages(inp["text"], inp["options"]),
                                     len(inp["options"]), cfg["seed"])
                pred = max(probs, key=probs.get)
                f.write(json.dumps({"id": case["id"], "model": name, "role": role, "label": case["label"],
                                    "pred": pred, "confidence": probs[pred], "correct": pred == case["label"],
                                    "option_probs": probs, "original_pred": original[case["id"]]["pred"]},
                                   ensure_ascii=False) + "\n")
                f.flush()
                if i % 250 == 0:
                    print(f"[{name}] {i}/{len(todo)}", flush=True)
        guard.check()


def merge(cfg, cases):
    AMENDED.mkdir(parents=True, exist_ok=True)
    for name in cfg["models"]:
        new = {r["id"]: r for r in read_jsonl(OUT / f"{name}.jsonl")}
        work, _ = targets(name, cases, cfg["seed"])
        missing = [c["id"] for c, _ in work if c["id"] not in new]
        mismatched = [r["id"] for r in new.values() if r["role"] == "check" and r["pred"] != r["original_pred"]]
        if missing or mismatched:
            raise SystemExit(f"[{name}] {len(missing)} items not rescored, {len(mismatched)} check mismatches")
        rows = []
        for row in read_jsonl(RAW / f"{name}.jsonl"):
            r = new.get(row["id"])
            if r and r["role"] == "failure":
                row.update(pred=r["pred"], confidence=r["confidence"], correct=r["correct"],
                           option_probs=r["option_probs"], rescored=True)
            rows.append(json.dumps(row, ensure_ascii=False))
        (AMENDED / f"{name}.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
        shutil.copy(RAW / f"{name}.meta.jsonl", AMENDED / f"{name}.meta.jsonl")
        n_fail = sum(r["role"] == "failure" for r in new.values())
        print(f"[{name}] merged {n_fail} rescored failures; {CHECK_N}/{CHECK_N} check items matched", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="*", default=[])
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--admit-pct", type=float, default=memory_guard.TARGET,
                    help="launch admission limit; may rise to the watchdog stop line, never above it")
    args = ap.parse_args()
    if not memory_guard.TARGET <= args.admit_pct <= memory_guard.STOP:
        raise SystemExit(f"--admit-pct must be between {memory_guard.TARGET} and {memory_guard.STOP}")
    memory_guard.TARGET = args.admit_pct  # the 92% stop and 95% ceiling are unchanged
    cfg = json.loads((ROOT / "configs" / "run.json").read_text())
    cases = [c for c in load_cases(cfg, None) if c["input"]["kind"] == "mcq"]
    with benchmark_lock():
        try:
            for name in args.models:
                rescore(cfg, name, cases)
        except MemoryPressure as exc:
            raise SystemExit(str(exc)) from exc
        if args.merge:
            merge(cfg, cases)


if __name__ == "__main__":
    main()
