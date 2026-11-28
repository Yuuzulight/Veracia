"""Supplementary analyses requested in review (format failures, session timing, savings by dataset).

Usage: python research/scripts/supplementary.py [--boot 10000]
Inputs: results/processed/{item_table,routing_audit}.parquet, results/raw/<model>.{jsonl,meta.jsonl}
Output: results/processed/supplementary.json
The primary analysis (analyse.py) is unchanged; asserts below check that this script reproduces it.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from analyse import ROOT, SEA, Boot, ci

MODELS = ["qwen3-1.7b", "qwen3-4b", "qwen3-8b", "qwen3-14b"]
K = 4


def h1b(boot, T, c):
    """SEA-minus-English 14B-1.7B gap, cell means averaged within then across datasets (as in analyse.py)."""
    gap = c[:, 3] - c[:, 0]
    per_ds = []
    for ds in ["belebele", "mmlu_prox", "mgsm"]:
        cell = {l: boot.mean(gap, ((T["dataset"] == ds) & (T["lang"] == l)).to_numpy())
                for l in T.loc[T["dataset"] == ds, "lang"].unique()}
        sea = [cell[l] for l in SEA if l in cell]
        per_ds.append((np.mean([p for p, _ in sea]) - cell["en"][0],
                       np.mean([d for _, d in sea], axis=0) - cell["en"][1]))
    return {"by_dataset": {d: float(p) for d, (p, _) in zip(["belebele", "mmlu_prox", "mgsm"], per_ds)},
            "mean": float(np.mean([p for p, _ in per_ds])), "ci": ci(np.mean([d for _, d in per_ds], axis=0)),
            "cells": {f"{ds}:{l}": float(gap[((T["dataset"] == ds) & (T["lang"] == l)).to_numpy()].mean())
                      for ds, l in T[["dataset", "lang"]].drop_duplicates().itertuples(index=False)}}


def saving(boot, t_policy, t_large, mask):
    p, dp = boot.mean(t_policy, mask)
    l, dl = boot.mean(t_large, mask)
    return {"saving": float(1 - p / l), "ci": ci(1 - dp / dl), "n": int(mask.sum())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--boot", type=int, default=10000)
    ap.add_argument("--raw", default=str(ROOT / "results" / "raw"))
    ap.add_argument("--processed", default=str(ROOT / "results" / "processed"))
    args = ap.parse_args()
    proc, raw = Path(args.processed), Path(args.raw)
    seed = json.loads((ROOT / "configs" / "run.json").read_text())["seed"]
    T = pd.read_parquet(proc / "item_table.parquet").merge(pd.read_parquet(proc / "routing_audit.parquet"), on="id")
    boot = Boot(T["group"], args.boot, seed)
    c = T[[f"c{k}" for k in range(K)]].to_numpy(float)
    t = T[[f"t{k}" for k in range(K)]].to_numpy()
    nopred = T[[f"nopred{k}" for k in range(K)]].to_numpy(bool)
    mcq = (T["kind"] == "mcq").to_numpy()
    out = {}

    # 1. Format failures: no valid option letter in the top-20 first-token log-probabilities.
    out["no_answer_rate"] = {m: {f"{ds}:{l}": float(g[f"nopred{k}"].mean())
                                 for (ds, l), g in T[mcq].groupby(["dataset", "lang"])}
                             for k, m in enumerate(MODELS)}

    # 2. Post-generation confidence AUROC for 1.7B correctness, all items vs answered items only.
    y, s = T["c0"].to_numpy(int), T["conf0"].fillna(0).to_numpy()
    conf = {}
    for scope, keep in [("all", np.ones(len(T), bool)), ("answered", ~nopred[:, 0])]:
        r = {ds: boot.auc(y, s, (T["dataset"] == ds).to_numpy() & keep) for ds in ["belebele", "mmlu_prox"]}
        conf[scope] = {ds: {"auroc": float(p), "ci": ci(d)} for ds, (p, d) in r.items()}
        conf[scope]["mmlu_prox_minus_belebele"] = {
            "diff": float(r["mmlu_prox"][0] - r["belebele"][0]), "ci": ci(r["mmlu_prox"][1] - r["belebele"][1])}
    out["confidence_auroc_1.7b"] = conf

    # 3. H1b with unanswered MCQ items credited at chance (1 / number of options) instead of zero.
    n_opt = T["n_options"].where(T["n_options"] > 0, 4).fillna(4).to_numpy()  # Belebele rows carry no count
    chance = np.where(nopred & mcq[:, None], 1 / n_opt[:, None], c)
    out["h1b_scored"] = h1b(boot, T, c)
    out["h1b_no_answer_at_chance"] = h1b(boot, T, chance)

    # 4. Where the time savings come from.
    idx = np.arange(len(T))
    out["by_dataset"] = {}
    for pol in ["predictive", "heuristic", "no_reference_steps"]:
        f = T[pol].to_numpy(int)
        tp, cp = t[idx, f], c[idx, f]
        total = t[:, 3].sum() - tp.sum()
        out["by_dataset"][pol] = {ds: {
            "share_of_14b_time": float(t[m, 3].sum() / t[:, 3].sum()),
            "share_of_saving": float((t[m, 3].sum() - tp[m].sum()) / total),
            "accuracy": float(cp[m].mean()), "accuracy_14b": float(c[m, 3].mean()), "n": int(m.sum())}
            for ds in ["belebele", "mmlu_prox", "mgsm"] for m in [(T["dataset"] == ds).to_numpy()]}

    # 5. Run sessions: mean wall time per segment. The first 2,627 14B rows come from the unmonitored
    #    session without metadata; later segments start at each session's rows_before.
    sessions, legacy = {}, set()
    for m in MODELS:
        rows = [json.loads(l) for l in (raw / f"{m}.jsonl").read_text(encoding="utf-8").splitlines()]
        metas = [json.loads(l) for l in (raw / f"{m}.meta.jsonl").read_text(encoding="utf-8").splitlines()]
        cuts = sorted({0, len(rows)} | {mt.get("rows_before", 0) for mt in metas})
        segs = []
        for a, b in zip(cuts, cuts[1:]):
            df = pd.DataFrame([{"dataset": r["dataset"], "t": r["cost"]["wall_s"]} for r in rows[a:b]])
            segs.append({"rows": [a, b], "mean_wall_s": df.groupby("dataset")["t"].mean().to_dict()})
        sessions[m] = {"segments": segs, "code_sha256": sorted({mt["code_sha256"][:12] for mt in metas})}
        if m == "qwen3-14b":
            legacy = {r["id"] for r in rows[:cuts[1]]}
    out["sessions"] = sessions

    # 6. H3 saving with and without the items timed in the unmonitored 14B session.
    tp = t[idx, T["predictive"].to_numpy(int)]
    not_legacy = ~T["id"].isin(legacy).to_numpy()
    out["h3_saving"] = {"all_items": saving(boot, tp, t[:, 3], np.ones(len(T), bool)),
                        "excluding_unmonitored_14b_rows": saving(boot, tp, t[:, 3], not_legacy)}

    # 7. Each policy minus 14B alone, accuracy (points) and mean model-call time (ms), for the policy figure.
    f_pred, f_rule = T["predictive"].to_numpy(int), T["heuristic"].to_numpy(int)
    shares = np.bincount(f_pred, minlength=K) / len(T)  # random routing in expectation, as in routing.py
    pols = {"predictive": (c[idx, f_pred], t[idx, f_pred]), "heuristic": (c[idx, f_rule], t[idx, f_rule]),
            "random_matched": (c @ shares, t @ shares)}
    out["vs_14b"] = {}
    for name, (cp, tp) in pols.items():
        a, da = boot.mean(cp - c[:, 3])
        s, ds = boot.mean(tp - t[:, 3])
        out["vs_14b"][name] = {"accuracy_pp": float(100 * a), "ci_pp": [100 * x for x in ci(da)],
                               "time_ms": float(1000 * s), "ci_ms": [1000 * x for x in ci(ds)]}

    # Post hoc paired comparison at the two selected operating points.
    c_rule, t_rule = pols["heuristic"]
    c_router, t_router = pols["predictive"]
    a, da = boot.mean(c_rule - c_router)
    s, ds = boot.mean(t_rule - t_router)
    out["rule_minus_predictive"] = {
        "accuracy_pp": float(100 * a), "ci_pp": [100 * x for x in ci(da)],
        "time_ms": float(1000 * s), "ci_ms": [1000 * x for x in ci(ds)],
    }

    # Self-check: reproduce published primary numbers from analyse.py.
    hyp = json.loads((proc / "hypotheses.json").read_text())
    assert abs(out["vs_14b"]["predictive"]["accuracy_pp"] / 100 - hyp["RQ3"]["acc_diff_vs_largest"]) < 1e-9
    assert abs(out["h1b_scored"]["mean"] - hyp["RQ1"]["H1b"]["mean"]) < 1e-9
    assert abs(conf["all"]["mmlu_prox"]["auroc"] - hyp["RQ2"]["confidence_auroc_small"]["mmlu_prox"]["auroc"]) < 1e-9
    assert abs(out["h3_saving"]["all_items"]["saving"] - hyp["RQ3"]["gpu_time_saving"]) < 1e-9
    assert len(legacy) == 2627

    (proc / "supplementary.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({k: out[k] for k in ["confidence_auroc_1.7b", "h3_saving"]}, indent=1))
    print("h1b scored", out["h1b_scored"]["mean"], out["h1b_scored"]["ci"],
          "| at chance", out["h1b_no_answer_at_chance"]["mean"], out["h1b_no_answer_at_chance"]["ci"],
          out["h1b_no_answer_at_chance"]["by_dataset"])


if __name__ == "__main__":
    main()
