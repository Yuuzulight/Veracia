import ast
import json
from pathlib import Path

import nbformat


def test_notebook(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    monkeypatch.chdir(root)
    monkeypatch.syspath_prepend(str(root))
    nb = nbformat.read(Path(__file__).with_name("veracia_multi_model_sweep.ipynb"), as_version=4)
    nbformat.validate(nb)
    scope = {"Path": Path}
    for cell in nb.cells:
        if cell.cell_type == "code":
            ast.parse(cell.source)
            if cell.id in {"config", "metrics"}:
                exec(cell.source, scope)
    batches = scope["datasets"](5)
    assert [len(x) for x in batches.values()] == [12, 47, 45]
    assert any(c["context"] for c in batches["rag"])
    models = []
    for k in range(2):
        tasks = {}
        for task, batch in batches.items():
            results, rows = [], []
            for case in batch:
                actual = {"rag": dict(answer="example", faithfulness=.4, relevance=.75),
                          "classifier": dict(label=case.get("label"), confidence=.8),
                          "mcq": dict(option_probs={case.get("label"): 1.},
                                      cost=dict(wall_s=k+1, energy_j=float("nan"), vram_mb=123))}
                result = scope["plugins"][task].score(case, actual[task])
                results.append(result)
                rows.append(dict(id=case.get("id"), group=case.get("group"),
                                 confidence=result.confidence, correct=result.metadata.get("correct"),
                                 wall_s=k+1))
            tasks[task] = dict(metrics=scope["aggregate"](task, results), rows=rows,
                               errors=[], mean_s=k+1, peak_mib=123)
        assert tasks["rag"]["metrics"]["pct_hallucination"] == 1
        assert tasks["classifier"]["metrics"]["f1"] == 1
        assert tasks["mcq"]["metrics"]["peak_vram_mb"] == 123
        models.append(dict(id=str(k), tasks=tasks))
    run = dict(models=models, cascade=scope["cascade"](models))
    assert run["cascade"]["accuracy"] == 1
    json.dumps(run, allow_nan=False)
    models.append(dict(id="failed", tasks={}))
    md = scope["leaderboard"](run)
    for fragment in ("avg_faithfulness|0.4000", "f1|1.0000", "accuracy|1.0000",
                     "model failed", "Cascade accuracy 1.0000"):
        assert fragment in md
    assert scope["aggregate"]("mcq", []) == {}
