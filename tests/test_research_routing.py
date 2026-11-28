import sys
from pathlib import Path

import pytest

pytest.importorskip("sklearn")  # research extras are not installed in CI
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research" / "scripts"))
import routing as R  # noqa: E402


def _table(n_groups=60, langs=("en", "th", "id"), K=4, seed=0):
    rng = np.random.default_rng(seed)
    rows = []
    for g in range(n_groups):
        for l in langs:
            row = {"group": f"g{g}", "lang": l, "dataset": "d", "kind": "mcq"}
            for k in range(K):
                row |= {f"c{k}": int(rng.random() < 0.4 + 0.15 * k), f"conf{k}": rng.random(),
                        f"t{k}": 1.0 + k, f"e{k}": 10.0 + k}
            rows.append(row)
    return pd.DataFrame(rows)


def test_folds_never_split_a_group():
    T = _table()
    for tr, te in R.folds(T, seed=1):
        assert not set(T["group"].iloc[tr]) & set(T["group"].iloc[te])


def test_oracle_bounds_every_single_model_and_cascade_pays_for_each_rung():
    T, K = _table(), 4
    o = R.outcome(T, K, *R.oracle(T, K))
    for k in range(K):
        assert o["correct"].mean() >= R.outcome(T, K, *R.single(T, K, k))["correct"].mean()
    c = R.cascade(T, K, seed=1)
    ran_costs = (T[[f"t{k}" for k in range(K)]].to_numpy() * c["ran"]).sum(1)
    assert np.allclose(R.outcome(T, K, c["final"], c["ran"])["cost"], ran_costs)
    assert (c["ran"][np.arange(len(T)), c["final"]]).all()  # the answering rung was run


def test_choose_picks_cheapest_rung_above_tau():
    P = np.array([[0.9, 0.9, 0.9, 0], [0.1, 0.8, 0.9, 0], [0.1, 0.1, 0.1, 0]])
    final, _ = R._choose(P, 0.5, [0, 1, 2, 3], 4)
    assert final.tolist() == [0, 1, 3]
