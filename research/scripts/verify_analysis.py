"""Verify the headline statistics independently from raw rows and held-out decisions.

Uses explicit policy replay, weighted rank concordance instead of sklearn's ROC
routine, and a separate implementation of cluster resampling and Holm adjustment.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy.stats import chi2, spearmanr

from verify_results import ROOT, audit, expected_cases, records


def close(label, actual, expected):
    np.testing.assert_allclose(actual, expected, rtol=1e-9, atol=1e-10, err_msg=label)


class ClusterSamples:
    def __init__(self, groups, seed, draws):
        index = {group: i for i, group in enumerate(dict.fromkeys(groups))}
        self.ids = np.array([index[g] for g in groups])
        count = len(index)
        self.weights = np.random.default_rng(seed).multinomial(count, [1 / count] * count, size=draws)

    def mean(self, value, mask=None):
        if mask is None:
            mask = np.ones(len(value), dtype=bool)
        ids = self.ids[mask]
        size = self.weights.shape[1]
        totals = np.bincount(ids, value[mask], minlength=size)
        counts = np.bincount(ids, minlength=size)
        return value[mask].mean(), np.divide(self.weights @ totals, self.weights @ counts)

    def auc(self, y, score, mask=None, draws=None):
        idx = np.argsort(score, kind="stable")
        if mask is not None:
            idx = idx[mask[idx]]
        starts = np.r_[0, np.flatnonzero(np.diff(score[idx])) + 1]
        classes = y[idx]

        def auc(weight):
            positive = np.add.reduceat(weight * classes, starts, axis=1)
            negative = np.add.reduceat(weight * (1 - classes), starts, axis=1)
            normalizer = positive.sum(axis=1) * negative.sum(axis=1)
            pairs = (positive * (negative.cumsum(axis=1) - 0.5 * negative)).sum(axis=1)
            return np.divide(pairs, normalizer, out=np.full(len(pairs), np.nan), where=normalizer > 0)

        weights = self.weights[:draws]
        sampled = [auc(weights[i:i + 32, self.ids[idx]]) for i in range(0, len(weights), 32)]
        return auc(np.ones((1, len(idx))))[0], np.concatenate(sampled) if sampled else np.array([])


def prob_le(draws, boundary):
    valid = draws[np.isfinite(draws)]
    return (1 + np.count_nonzero(valid <= boundary)) / (len(valid) + 1)


def interval(draws):
    return np.nanpercentile(draws, [2.5, 97.5])


def verify_gee(directory, correct, groups, datasets, langs, rq1):
    if "gee_error" in rq1:
        print(f"GEE output unavailable: {rq1['gee_error']}")
        return
    columns = {"Intercept": np.ones(2 * len(correct))}
    large = np.repeat([0., 1.], len(correct))
    size = "C(size, Treatment('small'))[T.large]"
    columns[size] = large
    for variable, values, reference in (("C(dataset)", datasets, "belebele"),
                                         ("C(lang, Treatment('en'))", langs, "en")):
        for value in sorted(set(values) - {reference}):
            name = f"{variable}[T.{value}]"
            indicator = np.tile(values == value, 2).astype(float)
            columns[name] = indicator
            columns[f"{size}:{name}"] = large * indicator
    actual = pd.read_csv(directory / "rq1_gee.csv", index_col=0)
    design = pd.DataFrame(columns)[actual.index.tolist()]
    y = np.r_[correct[:, 0], correct[:, -1]]
    groups = np.tile(groups, 2)
    order = np.argsort(groups)
    fit = sm.GEE(y[order], design.iloc[order], groups[order], family=sm.families.Binomial(),
                 cov_struct=sm.cov_struct.Exchangeable()).fit()
    if not fit.converged:
        raise ValueError("Independent GEE fit did not converge")
    np.testing.assert_allclose(actual[["coef", "se", "p"]], np.c_[fit.params, fit.bse, fit.pvalues],
                               rtol=1e-7, atol=1e-9, err_msg="GEE coefficients")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT / "results" / "raw")
    parser.add_argument("--processed", type=Path, default=ROOT / "results" / "processed")
    parser.add_argument("--boot", type=int, default=10_000)
    args = parser.parse_args()
    cfg = json.loads((ROOT / "configs" / "run.json").read_text(encoding="utf-8"))
    data = {case["id"]: case for d in cfg["datasets"] for case in records(ROOT / "data" / f"{d}.jsonl")}
    # Use the seeded order for raw coverage and the original dataset order for analysis.
    keys = expected_cases(cfg)
    result = json.loads((args.processed / "hypotheses.json").read_text(encoding="utf-8"))
    audit_rows = pd.read_parquet(args.processed / "routing_audit.parquet")
    if list(audit_rows["id"]) != list(data) or len(audit_rows) != result["n_items"]:
        raise ValueError("Incorrect held-out output identities")
    groups = [c["group"] for c in data.values()]
    if pd.DataFrame({"group": groups, "fold": audit_rows["fold"]}).groupby("group")["fold"].nunique().max() != 1:
        raise ValueError("A source group crosses outer folds")
    if set(audit_rows["fold"]) != set(range(5)):
        raise ValueError("Expected five outer folds")
    ds = np.array([c["dataset"] for c in data.values()])
    lang = np.array([c["lang"] for c in data.values()])
    models = sorted(cfg["models"], key=lambda m: cfg["models"][m]["rung"])
    correct, cost, energy, confidence = [], [], [], []
    descriptives = pd.read_csv(args.processed / "model_descriptives.csv").set_index(["model", "dataset"])
    for name in models:
        quality, rows = audit(args.raw, name, keys, cfg)
        if quality["issues"] or len(rows) != len(data) or any("error" in row for row in rows.values()):
            raise ValueError(f"{name} does not have a complete clean result")
        rows = [rows[key] for key in data]
        correct.append([int(row["correct"]) for row in rows])
        cost.append([row["cost"]["wall_s"] for row in rows])
        confidence.append([row["confidence"] if row["confidence"] is not None else -1e9 for row in rows])
        e = np.array([row["cost"]["energy_j"] for row in rows])
        for dataset in cfg["datasets"]:
            mask = ds == dataset
            section = descriptives.loc[(name, dataset)]
            local = [row for row, keep in zip(rows, mask) if keep]
            for field, value in {
                "accuracy": np.mean([r["correct"] for r in local]),
                "wall_s": np.mean([r["cost"]["wall_s"] for r in local]),
                "ttft_s": np.mean([r["cost"]["ttft_s"] for r in local]),
                "tok_in": np.mean([r["cost"]["prompt_tokens"] for r in local]),
                "tok_out": np.mean([r["cost"]["output_tokens"] for r in local]),
                "energy_j": np.mean([r["cost"]["energy_j"] for r in local]),
                "decode_tok_s": np.mean([r["cost"]["decode_tok_s"] for r in local]) if dataset == "mgsm" else np.nan,
                "peak_vram_mb": max(r["cost"]["vram_mb"] for r in local),
                "no_answer": np.mean([r["pred"] is None for r in local]),
                "truncated": np.mean([r["finish_reason"] == "length" for r in local]),
            }.items():
                close(f"{name} {dataset} {field}", section[field], value)
            e[mask] = e[mask].mean()
        energy.append(e)
    C, T, E = (np.array(x).T for x in (correct, cost, energy))
    index = np.arange(len(C))
    fold = audit_rows["fold"].to_numpy()
    predicted = audit_rows["predictive"].to_numpy()
    heuristic_scores = np.empty(len(C))
    heuristic_rungs = np.empty(len(C), dtype=int)
    for f in range(5):
        for d, l in set(zip(ds, lang)):
            train = (fold != f) & (ds == d) & (lang == l)
            test = (fold == f) & (ds == d) & (lang == l)
            if not test.any():
                continue
            avg = C[train].mean(axis=0)
            heuristic_scores[test] = avg[0]
            heuristic_rungs[test] = np.flatnonzero(avg >= avg[-1] - 0.02)[0]
    close("heuristic held-out scores", audit_rows["p_heuristic"], heuristic_scores)
    close("heuristic held-out actions", audit_rows["heuristic"], heuristic_rungs)
    close("oracle", audit_rows["oracle"], C.argmax(axis=1))

    def replay(rungs, is_cascade=False):
        paid = np.arange(C.shape[1]) <= rungs[:, None] if is_cascade else np.arange(C.shape[1]) == rungs[:, None]
        return C[index, rungs], (T * paid).sum(axis=1), (E * paid).sum(axis=1)

    table = pd.read_csv(args.processed / "policies.csv").set_index("policy")
    for name, row in table.iterrows():
        if name == "random_matched":
            shares = np.bincount(predicted, minlength=len(models)) / len(predicted)
            values = C @ shares, T @ shares, E @ shares
        else:
            rungs = audit_rows[name].to_numpy()
            if not np.isin(rungs, np.arange(len(models))).all():
                raise ValueError(f"{name}: invalid rung")
            values = replay(rungs, name == "cascade")
            shares = np.bincount(rungs, minlength=len(models)) / len(rungs)
        close(name, row[["accuracy", "mean_cost_s", "mean_energy_j"]], [x.mean() for x in values])
        close(f"{name} rung shares", row[[f"share_r{i}" for i in range(len(models))]], shares)
        close(f"{name} GPU-time saving", row["gpu_time_saving_vs_largest"], 1 - values[1].mean() / T[:, -1].mean())

    ablations = pd.read_csv(args.processed / "ablations.csv")
    auc_point = ClusterSamples(groups, cfg["seed"], 0)
    for i, row in ablations.iterrows():
        a_y, a_t, _ = replay(audit_rows[f"ablation_rung_{i}"].to_numpy())
        a_auc, _ = auc_point.auc(C[:, 0], audit_rows[f"ablation_score_{i}"].to_numpy())
        close(f"Ablation {i}", row[["accuracy", "mean_cost_s", "auroc_small", "gpu_time_saving_vs_largest"]].to_numpy(float),
              [a_y.mean(), a_t.mean(), a_auc, 1 - a_t.mean() / T[:, -1].mean()])
    if "lolo" in audit_rows:
        y_lolo, t_lolo, _ = replay(audit_rows["lolo"].to_numpy())
        y_in, t_in, _ = replay(predicted)
        for language, row in pd.read_csv(args.processed / "lolo.csv").set_index("lang").iterrows():
            mask = lang == language
            close(f"LOLO {language}", row, [y_lolo[mask].mean(), t_lolo[mask].mean(), y_in[mask].mean(),
                                             t_in[mask].mean(), C[mask, -1].mean(), T[mask, -1].mean()])

    boot = ClusterSamples(groups, cfg["seed"], args.boot)
    rq1, rq2, rq3 = (result[k] for k in ("RQ1", "RQ2", "RQ3"))
    verify_gee(args.processed, C, groups, ds, lang, rq1)
    gap = C[:, -1] - C[:, 0]
    for d in cfg["datasets"]:
        point, draws = boot.mean(gap, ds == d)
        close(f"{d} gap", rq1["gap_by_dataset"][d]["gap"], point)
        close(f"{d} CI", rq1["gap_by_dataset"][d]["ci"], interval(draws))
    for d, l in set(zip(ds, lang)):
        point, draws = boot.mean(gap, (ds == d) & (lang == l))
        result_cell = rq1["gap_by_cell"][f"{d}:{l}"]
        close(f"{d} {l} gap", [result_cell["gap"], *result_cell["ci"]], [point, *interval(draws)])
    common = np.isin(lang, ["en", "zh", "ja", "th"])
    mean_gap = {d: boot.mean(gap, common & (ds == d)) for d in cfg["datasets"]}
    h1a = mean_gap["mgsm"][1] - mean_gap["belebele"][1]
    for d, (point, _) in mean_gap.items():
        close(f"H1a {d}", rq1["H1a"]["gaps_common_langs"][d], point)
    close("H1a CI", rq1["H1a"]["ci"], interval(h1a))
    sea = np.isin(lang, ["id", "th", "vi", "tl", "ms", "my"])
    h1b = np.mean([boot.mean(gap, (ds == d) & sea)[1] -
                  boot.mean(gap, (ds == d) & (lang == "en"))[1] for d in cfg["datasets"]], axis=0)
    close("H1b CI", rq1["H1b"]["ci"], interval(h1b))
    for d, value in rq1["H1b"]["sea_minus_en_by_dataset"].items():
        close(f"H1b {d}", value, gap[(ds == d) & sea].mean() - gap[(ds == d) & (lang == "en")].mean())
    steps = np.array([c["features"].get("n_steps") or np.nan for c in data.values()])
    has_steps = np.isfinite(steps) & (ds == "mgsm")
    rho, rho_p = spearmanr(steps[has_steps], gap[has_steps])
    close("H1c", [rq1["H1c_exploratory"][key] for key in ("spearman_rho", "p", "n")],
          [rho, rho_p, has_steps.sum()])

    ap, bp = boot.auc(C[:, 0], audit_rows["p_small"].to_numpy())
    ah, bh = boot.auc(C[:, 0], heuristic_scores)
    close("predictive AUC", [rq2["auroc_predictive"], *rq2["ci_predictive"]], [ap, *interval(bp)])
    close("heuristic AUC", [rq2["auroc_heuristic"], *rq2["ci_heuristic"]], [ah, *interval(bh)])
    close("AUC increment", [rq2["diff"], *rq2["ci_diff"]], [ap - ah, *interval(bp - bh)])
    for l, estimates in rq2["by_lang"].items():
        for method, scores in (("predictive", audit_rows["p_small"].to_numpy()),
                               ("heuristic", heuristic_scores), ("confidence", np.array(confidence[0]))):
            point, _ = auc_point.auc(C[:, 0], scores, lang == l)
            close(f"{l} {method} AUC", estimates[f"auroc_{method}"], point)
    confidence_triplets = {}
    for d in cfg["datasets"]:
        point, draws = boot.auc(C[:, 0], np.array(confidence[0]), ds == d, draws=2_000)
        confidence_triplets[d] = (point, draws)
        estimates = rq2["confidence_auroc_small"][d]
        close(f"{d} confidence AUC", [estimates["auroc"], *estimates["ci"]], [point, *interval(draws)])
    prox, reading = confidence_triplets["mmlu_prox"], confidence_triplets["belebele"]
    close("H2b", [rq2["H2b"]["prox_minus_belebele"], *rq2["H2b"]["ci"], rq2["H2b"]["p"]],
          [prox[0] - reading[0], *interval(prox[1] - reading[1]), prob_le(reading[1] - prox[1], 0)])

    y_pred, t_pred, _ = replay(predicted)
    diff, bi = boot.mean(y_pred - C[:, -1])
    pc, pc_draws = boot.mean(t_pred)
    bc, bc_draws = boot.mean(T[:, -1])
    close("H3 accuracy and saving", [rq3["acc_diff_vs_largest"], rq3["gpu_time_saving"]],
          [diff, 1 - pc / bc])
    close("H3 accuracy CI", rq3["ci"], interval(bi))
    close("H3 saving CI", rq3["ci_saving"], interval(1 - pc_draws / bc_draws))
    if "sensitivity_no_reference_steps" in result:
        sensitivity = result["sensitivity_no_reference_steps"]
        y, t, _ = replay(audit_rows["no_reference_steps"].to_numpy())
        a, a_draws = boot.auc(C[:, 0], audit_rows["p_small_no_reference_steps"].to_numpy())
        delta, delta_draws = boot.mean(y - C[:, -1])
        t_mean, t_draws = boot.mean(t)
        close("sensitivity AUROC", [sensitivity["auroc_predictive"], *sensitivity["ci_auroc"]],
              [a, *interval(a_draws)])
        close("sensitivity AUROC gain", [sensitivity["auroc_gain_vs_heuristic"], *sensitivity["ci_auroc_gain"]],
              [a - ah, *interval(a_draws - bh)])
        close("sensitivity accuracy", [sensitivity["accuracy"], sensitivity["accuracy_diff_vs_largest"],
                                       *sensitivity["ci_accuracy_diff"]], [y.mean(), delta, *interval(delta_draws)])
        close("sensitivity time saving", [sensitivity["gpu_time_saving"], *sensitivity["ci_saving"]],
              [1 - t_mean / bc, *interval(1 - t_draws / bc_draws)])
        close("sensitivity MGSM accuracy", [sensitivity["mgsm_accuracy"],
                                           sensitivity["mgsm_accuracy_with_reference_steps"]],
              [y[ds == "mgsm"].mean(), y_pred[ds == "mgsm"].mean()])
    gain = np.count_nonzero(y_pred > C[:, -1])
    loss = np.count_nonzero(y_pred < C[:, -1])
    expected_p = chi2.sf((abs(gain - loss) - 1) ** 2 / (gain + loss), 1) if gain + loss else np.nan
    close("McNemar", rq3["mcnemar_p"], expected_p)
    shares = np.bincount(predicted, minlength=len(models)) / len(predicted)
    for label, outcome in (("vs_random_matched", C @ shares),
                           ("vs_cascade_cost_matched", replay(audit_rows["cascade_matched"].to_numpy(), True)[0])):
        point, draws = boot.mean(y_pred - outcome)
        estimate = rq3["H3b"][label]
        close(label, [estimate["diff"], *estimate["ci"], estimate["p"]],
              [point, *interval(draws), prob_le(draws, 0)])

    p = {"H1a": prob_le(h1a, 0), "H1b": prob_le(h1b, 0),
         "H2": max(prob_le(bp, 0.5), prob_le(bp - bh, 0.03)), "H3": prob_le(bi, -0.02)}
    ordered = sorted(p, key=p.get)
    adjusted = np.minimum(1, np.maximum.accumulate([(4 - i) * p[h] for i, h in enumerate(ordered)]))
    criteria = {
        "H1a": mean_gap["mgsm"][0] > mean_gap["mmlu_prox"][0] > mean_gap["belebele"][0],
        "H1b": True,
        "H2": interval(bp)[0] > 0.5 and ap - ah >= 0.03,
        "H3": interval(bi)[0] > -0.02 and 1 - pc / bc >= 0.30,
    }
    for h, q in zip(ordered, adjusted):
        primary = result["primary"][h]
        close(h, [primary["p"], primary["p_holm"]], [p[h], q])
        if primary["reject_h0"] != (q <= 0.05) or primary["supported"] != (q <= 0.05 and criteria[h]):
            raise ValueError(f"{h} decision differs from the approved criteria")
    print("Verified model descriptives, held-out groups, policy replay, H1–H3 and Holm adjustment.")


if __name__ == "__main__":
    main()
