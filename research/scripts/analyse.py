"""Turn raw per-item results into routing outcomes, hypothesis tests, tables and figures.

Usage: python research/scripts/analyse.py [--raw DIR] [--out DIR] [--boot 10000]
Inputs: research/data/*.jsonl, <raw>/<model>.jsonl, <raw>/<model>.meta.jsonl
Outputs: <out>/item_table.parquet, policies.csv, hypotheses.json, tables/*.tex, figures/*.pdf|png
"""
import argparse
import json
import time
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import statsmodels.api as sm
import statsmodels.formula.api as smf
from scipy.stats import spearmanr
from sklearn.metrics import roc_auc_score
from statsmodels.stats.contingency_tables import mcnemar
from statsmodels.stats.multitest import multipletests

import routing as R

ROOT = Path(__file__).resolve().parents[1]
SEA = ["id", "th", "vi", "tl", "ms", "my"]
COMMON = ["en", "zh", "ja", "th"]  # languages present in all three datasets (H1a)
ALPHA, MARGIN, SAVING = 0.05, 0.02, 0.30
INK, INK2, MUTED, GRID = "#0b0b0b", "#52514e", "#898781", "#e1e0d9"
SERIES = {"predictive": "#2a78d6", "cascade": "#eb6834", "heuristic": "#1baf7a"}


# ---------- loading ----------
def load(raw: Path, cfg: dict):
    models = sorted(cfg["models"], key=lambda m: cfg["models"][m]["rung"])
    cases = pd.DataFrame([json.loads(l) for d in cfg["datasets"]
                          for l in (ROOT / "data" / f"{d}.jsonl").read_text(encoding="utf-8").splitlines()])
    T = cases[["id", "group", "dataset", "lang"]].copy()
    T["kind"] = cases["input"].map(lambda x: x["kind"])
    T["text"] = cases["input"].map(lambda x: x["text"])
    feats = pd.json_normalize(cases["features"])
    for col in ["script", "category", "n_chars", "n_digits", "n_options", "n_steps"]:
        T[col] = feats[col] if col in feats else np.nan
    meta, quality = {}, {}
    for k, m in enumerate(models):
        rows = pd.DataFrame([json.loads(l) for l in (raw / f"{m}.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()])
        rows = rows.drop_duplicates("id", keep="last").set_index("id")
        cost = pd.json_normalize(rows["cost"].where(rows["cost"].notna(), {})).set_index(rows.index)
        T[f"c{k}"] = T["id"].map(rows["correct"]).fillna(False).astype(int)  # errors/missing count as wrong
        T[f"conf{k}"] = T["id"].map(rows["confidence"]).astype(float)
        T[f"t{k}"] = T["id"].map(cost["wall_s"]).astype(float)
        T[f"ttft{k}"] = T["id"].map(cost["ttft_s"]).astype(float)
        T[f"tok_in{k}"] = T["id"].map(cost["prompt_tokens"]).astype(float)
        T[f"tok_out{k}"] = T["id"].map(cost["output_tokens"]).astype(float)
        T[f"tps{k}"] = T["id"].map(cost["decode_tok_s"]).astype(float)
        T[f"eraw{k}"] = T["id"].map(cost["energy_j"]).astype(float)
        T[f"vram{k}"] = T["id"].map(cost["vram_mb"]).astype(float)
        T[f"trunc{k}"] = T["id"].map(rows["finish_reason"]).eq("length").astype(int)
        T[f"nopred{k}"] = T["id"].map(rows["pred"]).isna().astype(int)
        quality[m] = {"missing": int((~T["id"].isin(rows.index)).sum()),
                      "errors": int(rows.get("error", pd.Series(dtype=object)).notna().sum())}
        meta[m] = [json.loads(l) for l in (raw / f"{m}.meta.jsonl").read_text().splitlines() if l.strip()]
        # missing wall time (errors) -> that model's median for the dataset, so a failure is never "free"
        T[f"t{k}"] = T[f"t{k}"].fillna(T.groupby("dataset")[f"t{k}"].transform("median"))
        # energy: per-item counter is too coarse (DECISIONS 2026-11-28) -> per-(model, dataset) block mean
        T[f"e{k}"] = T.groupby("dataset")[f"eraw{k}"].transform("mean")
    T["prompt_tokens"] = T["tok_in0"]
    return T.reset_index(drop=True), models, meta, quality


def embed(T, cache: Path):
    if cache.exists():
        E = np.load(cache)
        if len(E) == len(T):
            return E, json.loads(cache.with_suffix(".json").read_text())
    from sentence_transformers import SentenceTransformer
    rev = "614241f622f53c4eeff9890bdc4f31cfecc418b3"  # intfloat/multilingual-e5-small (MIT), pinned
    model = SentenceTransformer("intfloat/multilingual-e5-small", revision=rev, device="cpu")
    t0 = time.perf_counter()
    E = model.encode(["query: " + t for t in T["text"]], batch_size=32, normalize_embeddings=True,
                     show_progress_bar=False)
    info = {"model": "intfloat/multilingual-e5-small", "revision": rev,
            "cpu_ms_per_item": 1000 * (time.perf_counter() - t0) / len(T)}
    np.save(cache, E)
    cache.with_suffix(".json").write_text(json.dumps(info))
    return E, info


# ---------- bootstrap over source groups ----------
class Boot:
    def __init__(self, groups, B, seed):
        self.g = pd.factorize(groups)[0]
        G = self.g.max() + 1
        self.W = np.random.default_rng(seed).multinomial(G, np.full(G, 1 / G), size=B).astype(np.float32)

    def mean(self, x, mask=None):
        """Point estimate and bootstrap draws of a mean of item values (optionally a subset)."""
        m = np.ones(len(x), bool) if mask is None else mask
        G = self.W.shape[1]
        sx = np.bincount(self.g[m], weights=x[m], minlength=G)
        sn = np.bincount(self.g[m], minlength=G).astype(float)
        with np.errstate(invalid="ignore", divide="ignore"):
            return x[m].mean(), (self.W @ sx) / (self.W @ sn)

    def auc(self, y, s, mask=None, B=None):
        m = np.ones(len(y), bool) if mask is None else mask
        y, s, g = y[m], s[m], self.g[m]
        point = roc_auc_score(y, s)
        draws = []
        for w in self.W[: B or len(self.W)]:
            iw = w[g]
            yy = y[iw > 0]
            draws.append(roc_auc_score(y, s, sample_weight=iw) if 0 < yy.mean() < 1 else np.nan)
        return point, np.array(draws)


def ci(draws):
    lo, hi = np.nanpercentile(draws, [2.5, 97.5])
    return [float(lo), float(hi)]


def p_le(draws, value):  # one-sided bootstrap p for H0: statistic <= value
    d = draws[~np.isnan(draws)]
    return float((np.sum(d <= value) + 1) / (len(d) + 1))


# ---------- analysis ----------
def policies(T, X, K, seed):
    out = {}
    for k in range(K):
        out[f"single_{k}"] = R.single(T, K, k)
    out["oracle"] = R.oracle(T, K)
    out["heuristic"] = R.heuristic(T, K, seed)
    pred = R.predictive(T, X, K, seed)
    out["predictive"] = (pred["final"], pred["ran"])
    casc = R.cascade(T, K, seed)
    out["cascade"] = (casc["final"], casc["ran"])
    return out, pred, casc


def summarise(T, K, name, final, ran):
    o = R.outcome(T, K, final, ran)
    return {"policy": name, "accuracy": o["correct"].mean(), "mean_cost_s": o["cost"].mean(),
            "mean_energy_j": o["energy"].mean(), "share_smallest": float(np.mean(final == 0)),
            "escalation_rate": float(np.mean(final != 0)), **{f"share_r{k}": float(np.mean(final == k)) for k in range(K)}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=str(ROOT / "results" / "raw"))
    ap.add_argument("--out", default=str(ROOT / "results" / "processed"))
    ap.add_argument("--boot", type=int, default=10000)
    ap.add_argument("--skip-lolo", action="store_true")
    ap.add_argument("--no-reference-steps-sensitivity", action="store_true",
                    help="also evaluate the predictive router without gold MGSM solution step counts")
    args = ap.parse_args()
    cfg = json.loads((ROOT / "configs" / "run.json").read_text())
    seed = cfg["seed"]
    out = Path(args.out)
    (out / "tables").mkdir(parents=True, exist_ok=True)
    (out / "figures").mkdir(parents=True, exist_ok=True)

    T, models, meta, quality = load(Path(args.raw), cfg)
    K = len(models)
    E, emb_info = embed(T, out / "embeddings.npy")
    X = R.design_matrix(T, E, "both")
    boot = Boot(T["group"], args.boot, seed)
    res = {"models": models, "n_items": len(T), "n_groups": int(T["group"].nunique()),
           "data_quality": quality, "embedding": emb_info, "meta": meta}

    # --- per-model descriptives ---
    desc = []
    for k, m in enumerate(models):
        for d, sub in T.groupby("dataset"):
            desc.append({"model": m, "dataset": d, "accuracy": sub[f"c{k}"].mean(),
                         "wall_s": sub[f"t{k}"].mean(), "ttft_s": sub[f"ttft{k}"].mean(),
                         "decode_tok_s": sub[f"tps{k}"].mean() if d == "mgsm" else np.nan,
                         "tok_in": sub[f"tok_in{k}"].mean(), "tok_out": sub[f"tok_out{k}"].mean(),
                         "energy_j": sub[f"eraw{k}"].mean(), "peak_vram_mb": sub[f"vram{k}"].max(),
                         "truncated": sub[f"trunc{k}"].mean(), "no_answer": sub[f"nopred{k}"].mean()})
    desc = pd.DataFrame(desc)
    desc.to_csv(out / "model_descriptives.csv", index=False)
    acc_cells = T.groupby(["dataset", "lang"])[[f"c{k}" for k in range(K)]].mean()
    acc_cells.columns = models
    acc_cells.to_csv(out / "accuracy_by_cell.csv")

    # --- RQ1: size gap ---
    gap = (T[f"c{K-1}"] - T["c0"]).to_numpy(float)
    rq1 = {"gap_by_dataset": {}, "gap_by_cell": {}}
    for d in T["dataset"].unique():
        p, dr = boot.mean(gap, (T["dataset"] == d).to_numpy())
        rq1["gap_by_dataset"][d] = {"gap": p, "ci": ci(dr)}
    for (d, l), _ in T.groupby(["dataset", "lang"]):
        p, dr = boot.mean(gap, ((T["dataset"] == d) & (T["lang"] == l)).to_numpy())
        rq1["gap_by_cell"][f"{d}:{l}"] = {"gap": p, "ci": ci(dr)}
    common = T["lang"].isin(COMMON).to_numpy()
    gd = {d: boot.mean(gap, common & (T["dataset"] == d).to_numpy()) for d in ["belebele", "mmlu_prox", "mgsm"]}
    h1a_diff = gd["mgsm"][1] - gd["belebele"][1]
    rq1["H1a"] = {"gaps_common_langs": {d: v[0] for d, v in gd.items()},
                  "mgsm_minus_belebele": gd["mgsm"][0] - gd["belebele"][0], "ci": ci(h1a_diff),
                  "p": p_le(h1a_diff, 0.0),
                  "ordering_holds": bool(gd["mgsm"][0] > gd["mmlu_prox"][0] > gd["belebele"][0])}
    per_d, per_d_draws = {}, []
    for d in ["belebele", "mmlu_prox", "mgsm"]:
        dm = (T["dataset"] == d).to_numpy()
        sea = dm & T["lang"].isin(SEA).to_numpy()
        en = dm & (T["lang"] == "en").to_numpy()
        if sea.any():
            ps, ds_ = boot.mean(gap, sea)
            pe, de = boot.mean(gap, en)
            per_d[d] = ps - pe
            per_d_draws.append(ds_ - de)
    h1b = np.nanmean(np.vstack(per_d_draws), 0)
    rq1["H1b"] = {"sea_minus_en_by_dataset": per_d, "mean": float(np.mean(list(per_d.values()))),
                  "ci": ci(h1b), "p": p_le(h1b, 0.0)}
    ms = (T["dataset"] == "mgsm").to_numpy() & T["n_steps"].notna().to_numpy()
    rho, prho = spearmanr(T.loc[ms, "n_steps"], gap[ms])
    rq1["H1c_exploratory"] = {"spearman_rho": float(rho), "p": float(prho), "n": int(ms.sum())}
    long = pd.concat([T.assign(correct=T["c0"], size="small"), T.assign(correct=T[f"c{K-1}"], size="large")])
    long = long.sort_values("group")
    try:
        gee = smf.gee("correct ~ C(size, Treatment('small')) * C(dataset) + C(size, Treatment('small')) * C(lang, Treatment('en'))",
                      groups="group", data=long, family=sm.families.Binomial(),
                      cov_struct=sm.cov_struct.Exchangeable()).fit()
        coefs = pd.DataFrame({"coef": gee.params, "se": gee.bse, "p": gee.pvalues})
        coefs.to_csv(out / "rq1_gee.csv")
        rq1["gee_converged"] = bool(gee.converged)
    except Exception as exc:  # report, don't hide
        rq1["gee_error"] = str(exc)
    res["RQ1"] = rq1

    # --- routing policies ---
    pol, pred, casc = policies(T, X, K, seed)
    rows = [summarise(T, K, n, *fr) for n, fr in pol.items()]
    rnd = R.random_matched(T, K, pred["final"])
    rows.append({"policy": "random_matched", "accuracy": rnd["correct"].mean(), "mean_cost_s": rnd["cost"].mean(),
                 "mean_energy_j": rnd["energy"].mean(), "escalation_rate": 1 - rnd["shares"][0],
                 **{f"share_r{k}": float(rnd["shares"][k]) for k in range(K)}})
    ptab = pd.DataFrame(rows)
    big_cost = ptab.loc[ptab.policy == f"single_{K-1}", "mean_cost_s"].item()
    ptab["gpu_time_saving_vs_largest"] = 1 - ptab["mean_cost_s"] / big_cost
    ptab.to_csv(out / "policies.csv", index=False)
    res["tau_star"] = {"predictive": pred["taus"], "cascade": casc["taus"]}

    # --- RQ2: sufficiency prediction ---
    y0 = T["c0"].to_numpy()
    heur = R.heuristic_cell_score(T, seed)
    a_pred, d_pred = boot.auc(y0, pred["p_small"])
    a_heur, d_heur = boot.auc(y0, heur)
    diff = d_pred - d_heur
    rq2 = {"auroc_predictive": a_pred, "ci_predictive": ci(d_pred), "auroc_heuristic": a_heur,
           "ci_heuristic": ci(d_heur), "diff": a_pred - a_heur, "ci_diff": ci(diff),
           "p_above_chance": p_le(d_pred, 0.5), "p_diff_ge_0.03": p_le(diff, 0.03)}
    rq2["H2_p"] = max(rq2["p_above_chance"], rq2["p_diff_ge_0.03"])
    conf0 = T["conf0"].fillna(-np.inf).replace(-np.inf, -1e9).to_numpy()
    cauc = {}
    for d in T["dataset"].unique():
        m = (T["dataset"] == d).to_numpy()
        cauc[d] = boot.auc(y0, conf0, m, B=2000)
    h2b = cauc["mmlu_prox"][1] - cauc["belebele"][1]
    rq2["confidence_auroc_small"] = {d: {"auroc": v[0], "ci": ci(v[1])} for d, v in cauc.items()}
    rq2["H2b"] = {"prox_minus_belebele": cauc["mmlu_prox"][0] - cauc["belebele"][0], "ci": ci(h2b),
                  "p": p_le(-h2b, 0.0)}
    rq2["by_lang"] = {}
    for l in T["lang"].unique():
        m = (T["lang"] == l).to_numpy()
        if 0 < y0[m].mean() < 1:
            rq2["by_lang"][l] = {"auroc_predictive": float(roc_auc_score(y0[m], pred["p_small"][m])),
                                 "auroc_heuristic": float(roc_auc_score(y0[m], heur[m])),
                                 "auroc_confidence": float(roc_auc_score(y0[m], conf0[m]))}
    res["RQ2"] = rq2

    # --- RQ3: non-inferiority + saving ---
    op = R.outcome(T, K, *pol["predictive"])
    ob = R.outcome(T, K, *pol[f"single_{K-1}"])
    pa, da = boot.mean(op["correct"] - ob["correct"])
    pc, dc = boot.mean(op["cost"])
    pb, db = boot.mean(ob["cost"])
    saving_draws = 1 - dc / db
    tbl = pd.crosstab(op["correct"], ob["correct"]).reindex(index=[0, 1], columns=[0, 1], fill_value=0)
    rq3 = {"acc_diff_vs_largest": pa, "ci": ci(da), "p_noninferior": p_le(da, -MARGIN),
           "gpu_time_saving": 1 - pc / pb, "ci_saving": ci(saving_draws),
           "mcnemar_p": float(mcnemar(tbl.to_numpy(), exact=False, correction=True).pvalue),
           "saving_meets_30pct": bool(1 - pc / pb >= SAVING)}
    # H3b: equal-cost comparisons
    rdiff = boot.mean(op["correct"] - rnd["correct"])
    cc = [R.outcome(T, K, casc["curve_final"][i], casc["curve_ran"][i]) for i in range(len(R.TAUS))]
    j = int(np.argmin([abs(c["cost"].mean() - pc) for c in cc]))
    cdiff = boot.mean(op["correct"] - cc[j]["correct"])
    rq3["H3b"] = {"vs_random_matched": {"diff": rdiff[0], "ci": ci(rdiff[1]), "p": p_le(rdiff[1], 0.0)},
                  "vs_cascade_cost_matched": {"tau": float(R.TAUS[j]), "cascade_cost_s": float(cc[j]["cost"].mean()),
                                              "diff": cdiff[0], "ci": ci(cdiff[1]), "p": p_le(cdiff[1], 0.0)}}
    res["RQ3"] = rq3

    fold_ids = np.full(len(T), -1, dtype=int)
    for fold, (_, test) in enumerate(R.folds(T, seed)):
        fold_ids[test] = fold
    audit = T[["id"]].assign(fold=fold_ids, p_small=pred["p_small"], p_heuristic=heur)
    for name, (final, _) in pol.items():
        audit[name] = final
    audit["cascade_matched"] = casc["curve_final"][j]

    # --- primary tests, Holm ---
    prim = {"H1a": rq1["H1a"]["p"], "H1b": rq1["H1b"]["p"], "H2": rq2["H2_p"], "H3": rq3["p_noninferior"]}
    rej, padj, _, _ = multipletests(list(prim.values()), alpha=ALPHA, method="holm")
    res["primary"] = {h: {"p": p, "p_holm": float(q), "reject_h0": bool(r)} for (h, p), q, r in zip(prim.items(), padj, rej)}
    res["primary"]["H1a"]["supported"] = bool(rej[0] and rq1["H1a"]["ordering_holds"])
    res["primary"]["H1b"]["supported"] = bool(rej[1])
    res["primary"]["H2"]["supported"] = bool(rej[2] and rq2["ci_predictive"][0] > 0.5 and rq2["diff"] >= 0.03)
    res["primary"]["H3"]["supported"] = bool(
        rej[3] and rq3["ci"][0] > -MARGIN and rq3["saving_meets_30pct"])

    if args.no_reference_steps_sensitivity:
        # A constant column preserves the feature pipeline while removing the reference annotation.
        X_no_steps = R.design_matrix(T.assign(n_steps=0), E, "both")
        no_steps = R.predictive(T, X_no_steps, K, seed)
        scores = no_steps["p_small"]
        outcome = R.outcome(T, K, no_steps["final"], no_steps["ran"])
        auc, auc_draws = boot.auc(y0, scores)
        acc_diff, acc_draws = boot.mean(outcome["correct"] - ob["correct"])
        cost, cost_draws = boot.mean(outcome["cost"])
        mgsm = (T["dataset"] == "mgsm").to_numpy()
        audit["no_reference_steps"] = no_steps["final"]
        audit["p_small_no_reference_steps"] = scores
        res["sensitivity_no_reference_steps"] = {
            "auroc_predictive": auc, "ci_auroc": ci(auc_draws),
            "auroc_gain_vs_heuristic": auc - a_heur, "ci_auroc_gain": ci(auc_draws - d_heur),
            "accuracy": outcome["correct"].mean(), "accuracy_diff_vs_largest": acc_diff,
            "ci_accuracy_diff": ci(acc_draws), "mean_cost_s": cost,
            "gpu_time_saving": 1 - cost / pb, "ci_saving": ci(1 - cost_draws / db),
            "mgsm_accuracy": outcome["correct"][mgsm].mean(),
            "mgsm_accuracy_with_reference_steps": op["correct"][mgsm].mean(),
            "tau_star": no_steps["taus"],
        }

    # --- ablations ---
    abl = []
    for feats in ["both", "features", "embedding"]:
        for clf in ["logreg", "knn"]:
            if clf == "knn" and feats != "embedding":
                continue
            r = R.predictive(T, R.design_matrix(T, E, feats), K, seed, clf=clf)
            o = R.outcome(T, K, r["final"], r["ran"])
            audit[f"ablation_rung_{len(abl)}"] = r["final"]
            audit[f"ablation_score_{len(abl)}"] = r["p_small"]
            abl.append({"variant": f"{feats}/{clf}", "ladder": "4-rung", "accuracy": o["correct"].mean(),
                        "mean_cost_s": o["cost"].mean(), "auroc_small": roc_auc_score(y0, r["p_small"])})
    r = R.predictive(T, X, K, seed, rungs=[0, K - 1])
    o = R.outcome(T, K, r["final"], r["ran"])
    audit[f"ablation_rung_{len(abl)}"] = r["final"]
    audit[f"ablation_score_{len(abl)}"] = r["p_small"]
    abl.append({"variant": "both/logreg", "ladder": "2-rung", "accuracy": o["correct"].mean(),
                "mean_cost_s": o["cost"].mean(), "auroc_small": roc_auc_score(y0, r["p_small"])})
    abl = pd.DataFrame(abl)
    abl["gpu_time_saving_vs_largest"] = 1 - abl["mean_cost_s"] / big_cost
    abl.to_csv(out / "ablations.csv", index=False)

    if not args.skip_lolo:  # leave-one-language-out router
        lolo = []
        lolo_rungs = np.full(len(T), -1)
        for l in sorted(T["lang"].unique()):
            m = (T["lang"] == l).to_numpy()
            r = R.predictive(T, X, K, seed, train_mask=~m, test_mask=m)
            lolo_rungs[m] = r["final"][m]
            o = R.outcome(T.loc[m], K, r["final"][m], r["ran"][m])
            o_in = R.outcome(T.loc[m], K, pred["final"][m], pred["ran"][m])
            lolo.append({"lang": l, "acc_lolo": o["correct"].mean(), "cost_lolo": o["cost"].mean(),
                         "acc_in_lang": o_in["correct"].mean(), "cost_in_lang": o_in["cost"].mean(),
                         "acc_largest": T.loc[m, f"c{K-1}"].mean(), "cost_largest": T.loc[m, f"t{K-1}"].mean()})
        pd.DataFrame(lolo).to_csv(out / "lolo.csv", index=False)
        audit["lolo"] = lolo_rungs

    # --- curves for the Pareto figure ---
    curves = {"predictive": [R.outcome(T, K, pred["curve"][i], np.eye(K, dtype=bool)[pred["curve"][i]])
                             for i in range(len(R.TAUS))], "cascade": cc}
    hcurve = []
    for mg in np.linspace(0, 0.3, 31):
        f, rn = R.heuristic(T, K, seed, margin=mg)
        hcurve.append(R.outcome(T, K, f, rn))
    curves["heuristic"] = hcurve
    audit.to_parquet(out / "routing_audit.parquet", index=False)
    T.drop(columns=["text"]).to_parquet(out / "item_table.parquet")
    (out / "hypotheses.json").write_text(json.dumps(res, indent=2, default=float))
    figures(T, K, models, ptab, curves, rq1, out / "figures")
    tables(desc, ptab, abl, res, models, out / "tables")
    print(json.dumps(res["primary"], indent=2))


# ---------- figures ----------
def _style(ax):
    for s in ["top", "right"]:
        ax.spines[s].set_visible(False)
    for s in ["left", "bottom"]:
        ax.spines[s].set_color("#c3c2b7")
    ax.tick_params(colors=INK2, labelsize=7)
    ax.grid(color=GRID, linewidth=0.5)
    ax.set_axisbelow(True)


def figures(T, K, models, ptab, curves, rq1, out: Path):
    plt.rcParams.update({"font.family": "sans-serif", "font.size": 8, "axes.labelcolor": INK2})
    # Fig 1: accuracy vs mean GPU-seconds per item
    fig, ax = plt.subplots(figsize=(3.3, 2.6))
    _style(ax)
    labels = {"predictive": "Predictive router", "cascade": "Confidence cascade", "heuristic": "Language-by-task rule"}
    for name, cur in curves.items():
        xs = [1000 * c["cost"].mean() for c in cur]
        ys = [100 * c["correct"].mean() for c in cur]
        order = np.argsort(xs)
        ax.plot(np.array(xs)[order], np.array(ys)[order], color=SERIES[name], lw=1.5, label=labels[name])
        star = ptab.loc[ptab.policy == name].iloc[0]
        ax.plot(1000 * star.mean_cost_s, 100 * star.accuracy, "o", ms=5, color=SERIES[name], mec="white", mew=1)
    singles = ptab[ptab.policy.str.startswith("single_")]
    ax.plot(1000 * singles.mean_cost_s, 100 * singles.accuracy, color=MUTED, lw=0.8, ls="--", zorder=1)
    for _, r in singles.iterrows():
        k = int(r.policy.split("_")[1])
        ax.plot(1000 * r.mean_cost_s, 100 * r.accuracy, "s", ms=4, color=MUTED)
        ax.annotate(models[k].replace("qwen3-", "").upper(), (1000 * r.mean_cost_s, 100 * r.accuracy),
                    xytext=(3, -8), textcoords="offset points", fontsize=6.5, color=INK2)
    orc = ptab.loc[ptab.policy == "oracle"].iloc[0]
    ax.plot(1000 * orc.mean_cost_s, 100 * orc.accuracy, "*", ms=8, color=INK)
    ax.annotate("Oracle", (1000 * orc.mean_cost_s, 100 * orc.accuracy), xytext=(4, -3), textcoords="offset points",
                fontsize=6.5, color=INK2)
    ax.set_xlabel("Mean model-call time per item (ms)")
    ax.set_ylabel("Accuracy (%)")
    ax.legend(frameon=False, fontsize=6.5, loc="lower right")
    fig.tight_layout()
    for ext in ("pdf", "png"):
        fig.savefig(out / f"pareto.{ext}", dpi=300)
    plt.close(fig)

    # Fig 2: size gap heatmap (diverging, gray midpoint)
    langs = ["en", "zh", "ja", "id", "th", "vi", "tl", "ms", "my"]
    dsets = ["belebele", "mmlu_prox", "mgsm"]
    M = np.full((len(dsets), len(langs)), np.nan)
    for i, d in enumerate(dsets):
        for j, l in enumerate(langs):
            v = rq1["gap_by_cell"].get(f"{d}:{l}")
            if v:
                M[i, j] = 100 * v["gap"]
    from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm
    cmap = LinearSegmentedColormap.from_list("div", ["#e34948", "#f0efec", "#2a78d6"])
    cmap.set_bad("#ffffff")
    lim = max(5, np.nanmax(np.abs(M)))
    fig, ax = plt.subplots(figsize=(3.3, 1.5))
    ax.imshow(M, cmap=cmap, norm=TwoSlopeNorm(0, -lim, lim), aspect="auto")
    for i in range(len(dsets)):
        for j in range(len(langs)):
            if not np.isnan(M[i, j]):
                ax.text(j, i, f"{M[i, j]:.0f}", ha="center", va="center", fontsize=6.5, color=INK)
            else:
                ax.text(j, i, "–", ha="center", va="center", fontsize=6.5, color=MUTED)
    ax.set_xticks(range(len(langs)), langs, fontsize=7)
    ax.set_yticks(range(len(dsets)), ["Belebele", "MMLU-ProX", "MGSM"], fontsize=7)
    ax.tick_params(length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_title(f"Accuracy gap, {models[-1]} − {models[0]} (pp)", fontsize=7.5, color=INK2)
    fig.tight_layout()
    for ext in ("pdf", "png"):
        fig.savefig(out / f"gap_heatmap.{ext}", dpi=300)
    plt.close(fig)


# ---------- LaTeX tables ----------
def tables(desc, ptab, abl, res, models, out: Path):
    d = desc.pivot(index="model", columns="dataset", values="accuracy").reindex(models) * 100
    d.to_latex(out / "accuracy.tex", float_format="%.1f")
    r = desc.groupby("model").agg(wall_s=("wall_s", "mean"), ttft_s=("ttft_s", "mean"),
                                  decode_tok_s=("decode_tok_s", "max"), energy_j=("energy_j", "mean"),
                                  peak_vram_mb=("peak_vram_mb", "max")).reindex(models)
    r.to_latex(out / "resources.tex", float_format="%.3g")
    p = ptab[["policy", "accuracy", "mean_cost_s", "gpu_time_saving_vs_largest", "escalation_rate"]].copy()
    p["accuracy"] *= 100
    p["gpu_time_saving_vs_largest"] *= 100
    p.to_latex(out / "policies.tex", index=False, float_format="%.2f")
    abl.to_latex(out / "ablations.tex", index=False, float_format="%.3f")


if __name__ == "__main__":
    main()
