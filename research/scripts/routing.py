"""Routing policies evaluated with grouped cross-fitting (DESIGN.md sections 8-9, DECISIONS.md 2026-11-28).

All policies consume an item table T (one row per case) with, for each model rung k:
  c{k}  correct (0/1)   conf{k}  confidence   t{k}  wall seconds   e{k}  energy (block mean, J)
plus `group`, `dataset`, `lang`, `kind` and feature columns. Rung 0 is the smallest model.
Each policy returns `final` (rung whose answer is used) and `ran` (n x K bool: rungs that were run).
"""
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GroupKFold
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

TAUS = np.round(np.linspace(0, 1, 101), 2)
SELECT_SLACK = 0.01  # tau* rule: train accuracy >= largest-model accuracy - 1 pp
CAT = ["lang", "dataset", "script", "category"]
NUM = ["n_chars", "n_digits", "n_options", "n_steps", "prompt_tokens"]


def outcome(T, K, final, ran):
    c = T[[f"c{k}" for k in range(K)]].to_numpy()
    t = T[[f"t{k}" for k in range(K)]].to_numpy()
    e = T[[f"e{k}" for k in range(K)]].to_numpy()
    idx = np.arange(len(T))
    return {"correct": c[idx, final].astype(float), "cost": (t * ran).sum(1), "energy": (e * ran).sum(1)}


def single(T, K, k):
    ran = np.zeros((len(T), K), bool)
    ran[:, k] = True
    return np.full(len(T), k), ran


def oracle(T, K):
    c = T[[f"c{k}" for k in range(K)]].to_numpy().astype(bool)
    final = np.where(c.any(1), c.argmax(1), 0)  # cheapest correct model; nobody correct -> cheapest
    ran = np.zeros((len(T), K), bool)
    ran[np.arange(len(T)), final] = True
    return final, ran


def _choose(P, tau, rungs, K):
    """Cheapest allowed rung whose predicted P(correct) >= tau, else the largest model."""
    final = np.full(len(P), K - 1)
    for k in reversed([r for r in rungs if r < K - 1]):
        final = np.where(P[:, k] >= tau, k, final)
    ran = np.zeros((len(P), K), bool)
    ran[np.arange(len(P)), final] = True
    return final, ran


def _pick_tau(T, K, curve_fn):
    """tau* = cheapest tau meeting the accuracy rule on (out-of-fold) training predictions."""
    target = T[f"c{K-1}"].mean() - SELECT_SLACK
    best = (np.inf, TAUS[-1] + 0.01)
    for tau in TAUS:
        o = outcome(T, K, *curve_fn(tau))
        if o["correct"].mean() >= target and o["cost"].mean() < best[0]:
            best = (o["cost"].mean(), tau)
    return best[1]


def design_matrix(T, emb, features):
    parts = []
    if features in ("both", "features"):
        cat = pd.get_dummies(T[CAT].astype(str)).to_numpy(float)
        num = np.log1p(T[NUM].fillna(0).clip(lower=0).to_numpy(float))
        parts += [cat, num]
    if features in ("both", "embedding"):
        parts.append(emb)
    return np.hstack(parts)


def _model(clf):
    if clf == "knn":
        return make_pipeline(StandardScaler(), KNeighborsClassifier(n_neighbors=20))
    return make_pipeline(StandardScaler(), LogisticRegression(C=1.0, max_iter=3000))


def _fit_predict(X_tr, y_tr, X_te, clf):
    if y_tr.min() == y_tr.max():  # degenerate fold: constant prediction
        return np.full(len(X_te), float(y_tr[0]))
    return _model(clf).fit(X_tr, y_tr).predict_proba(X_te)[:, 1]


def _probs(T, X, tr, te, K, rungs, clf):
    P = np.zeros((len(te), K))
    for k in rungs:
        if k < K - 1:
            P[:, k] = _fit_predict(X[tr], T[f"c{k}"].to_numpy()[tr], X[te], clf)
    return P


def _oof_probs(T, X, idx, K, rungs, clf, seed, n_splits=4):
    P = np.zeros((len(idx), K))
    for a, b in GroupKFold(n_splits, shuffle=True, random_state=seed).split(idx, groups=T["group"].to_numpy()[idx]):
        P[b] = _probs(T, X, idx[a], idx[b], K, rungs, clf)
    return P


def folds(T, seed, n_splits=5):
    return list(GroupKFold(n_splits, shuffle=True, random_state=seed).split(T, groups=T["group"]))


def predictive(T, X, K, seed, rungs=None, clf="logreg", train_mask=None, test_mask=None):
    """Cross-fitted predictive router. Returns tau*-decisions, per-tau curves and P(small correct)."""
    rungs = list(range(K)) if rungs is None else rungs
    n = len(T)
    final, ran = np.full(n, -1), np.zeros((n, K), bool)
    curve = np.full((len(TAUS), n), -1)
    p_small = np.full(n, np.nan)
    taus = []
    for tr, te in folds(T, seed):
        if train_mask is not None:
            tr = tr[train_mask[tr]]
        if test_mask is not None:
            te = te[test_mask[te]]
        if len(te) == 0:
            continue
        P_in = _oof_probs(T, X, tr, K, rungs, clf, seed)
        tau = _pick_tau(T.iloc[tr], K, lambda t: _choose(P_in, t, rungs, K))
        P = _probs(T, X, tr, te, K, rungs, clf)
        final[te], ran[te] = _choose(P, tau, rungs, K)
        for i, t in enumerate(TAUS):
            curve[i, te] = _choose(P, t, rungs, K)[0]
        p_small[te] = P[:, 0]
        taus.append(tau)
    return {"final": final, "ran": ran, "curve": curve, "p_small": p_small, "taus": taus}


def heuristic(T, K, seed, margin=0.02):
    """Per (dataset, lang) cell: cheapest model within `margin` of the largest model on training folds."""
    final = np.full(len(T), K - 1)
    for tr, te in folds(T, seed):
        acc = T.iloc[tr].groupby(["dataset", "lang"])[[f"c{k}" for k in range(K)]].mean()
        rule = {cell: next(k for k in range(K) if row[f"c{k}"] >= row[f"c{K-1}"] - margin)
                for cell, row in acc.iterrows()}
        cells = list(zip(T["dataset"].iloc[te], T["lang"].iloc[te]))
        final[te] = [rule.get(cell, K - 1) for cell in cells]
    ran = np.zeros((len(T), K), bool)
    ran[np.arange(len(T)), final] = True
    return final, ran


def heuristic_cell_score(T, seed):
    """Training-fold accuracy of the smallest model in the item's (dataset, lang) cell (RQ2 baseline)."""
    s = np.zeros(len(T))
    for tr, te in folds(T, seed):
        acc = T.iloc[tr].groupby(["dataset", "lang"])["c0"].mean()
        s[te] = [acc.get(cell, acc.mean()) for cell in zip(T["dataset"].iloc[te], T["lang"].iloc[te])]
    return s


def _percentiles(train_vals, test_vals):
    ref = np.sort(train_vals)
    return np.searchsorted(ref, test_vals, side="right") / max(len(ref), 1)


def cascade(T, K, seed):
    """Run rungs in order; escalate while the confidence percentile is below tau. Pays for every rung run."""
    n = len(T)
    U = np.zeros((n, K))
    final, ran = np.full(n, -1), np.zeros((n, K), bool)
    curve_final, curve_ran = np.full((len(TAUS), n), -1), np.zeros((len(TAUS), n, K), bool)
    taus = []

    def decide(Uf, tau):
        f = np.full(len(Uf), K - 1)
        for k in reversed(range(K - 1)):
            f = np.where(Uf[:, k] >= tau, k, f)
        r = np.arange(K)[None, :] <= f[:, None]
        return f, r

    for tr, te in folds(T, seed):
        Utr = np.zeros((len(tr), K))
        for k in range(K):
            conf = T[f"conf{k}"].fillna(-np.inf).to_numpy()
            for kind in T["kind"].unique():
                m_tr = (T["kind"].to_numpy()[tr] == kind)
                m_te = (T["kind"].to_numpy()[te] == kind)
                ref = conf[tr][m_tr]
                Utr[m_tr, k] = _percentiles(ref, ref)
                U[te[m_te], k] = _percentiles(ref, conf[te][m_te])
        tau = _pick_tau(T.iloc[tr], K, lambda t: decide(Utr, t))
        final[te], ran[te] = decide(U[te], tau)
        for i, t in enumerate(TAUS):
            curve_final[i, te], curve_ran[i, te] = decide(U[te], t)
        taus.append(tau)
    return {"final": final, "ran": ran, "curve_final": curve_final, "curve_ran": curve_ran, "taus": taus}


def random_matched(T, K, final_ref):
    """Expected outcome of random routing with the same allocation shares as `final_ref`."""
    shares = np.bincount(final_ref, minlength=K) / len(final_ref)
    c = T[[f"c{k}" for k in range(K)]].to_numpy()
    t = T[[f"t{k}" for k in range(K)]].to_numpy()
    e = T[[f"e{k}" for k in range(K)]].to_numpy()
    return {"correct": c @ shares, "cost": t @ shares, "energy": e @ shares, "shares": shares}
