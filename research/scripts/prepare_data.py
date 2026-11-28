"""Download the three benchmarks at pinned revisions and write one unified JSONL per dataset.

Every case carries a `group` id shared by all translations of the same source item, so that
cross-fitting folds can be split by group (see DESIGN.md section 9).
"""
import json
import re
from pathlib import Path

import pandas as pd
from huggingface_hub import hf_hub_download

OUT = Path(__file__).resolve().parents[1] / "data"
LETTERS = "ABCDEFGHIJ"

REVISIONS = {
    "facebook/belebele": "7899cdfa4e1e0d733fd77c848e2c273cb1d32be2",
    "li-lab/MMLU-ProX-Lite": "e82aafb9460529687d3c7e51b401d8dd1dd309dd",
    "juletxara/mgsm": "b2f13d426afe3be8d69a7e739b36724db8b66bbc",
    "openai/gsm8k": "740312add88f781978c0658806c59bc2815b9866",
}
BELEBELE_LANGS = {
    "eng_Latn": "en", "zho_Hans": "zh", "jpn_Jpan": "ja", "ind_Latn": "id", "tha_Thai": "th",
    "vie_Latn": "vi", "tgl_Latn": "tl", "zsm_Latn": "ms", "mya_Mymr": "my",
}
PROX_LANGS = ["en", "zh", "ja", "id", "th", "vi"]
MGSM_LANGS = ["en", "zh", "ja", "th"]
SCRIPT = {"en": "Latn", "id": "Latn", "vi": "Latn", "tl": "Latn", "ms": "Latn",
          "zh": "Hans", "ja": "Jpan", "th": "Thai", "my": "Mymr"}


def _get(repo, filename):
    return hf_hub_download(repo, filename, repo_type="dataset", revision=REVISIONS[repo])


def _features(lang, text, **extra):
    return {"lang": lang, "script": SCRIPT[lang], "n_chars": len(text),
            "n_digits": sum(c.isdigit() for c in text), **extra}


def belebele():
    cases = []
    for code, lang in BELEBELE_LANGS.items():
        for row in pd.read_json(_get("facebook/belebele", f"data/{code}.jsonl"), lines=True).itertuples():
            options = [getattr(row, f"mc_answer{i}") for i in range(1, 5)]
            text = f"{row.flores_passage}\n\nQuestion: {row.question}"
            cases.append({
                "id": f"belebele:{lang}:{row.link}:{row.question_number}",
                "group": f"belebele:{row.link}",  # passage-level: both questions on a passage share a fold
                "dataset": "belebele", "lang": lang,
                "input": {"kind": "mcq", "text": text, "options": options},
                "label": LETTERS[int(row.correct_answer_num) - 1],
                "features": _features(lang, text, task="reading", category="reading"),
            })
    return cases


def mmlu_prox():
    cases = []
    for lang in PROX_LANGS:
        for split in ("validation", "test"):
            df = pd.read_parquet(_get("li-lab/MMLU-ProX-Lite", f"{lang}/{split}-00000-of-00001.parquet"))
            for row in df.itertuples():
                options = [o for o in (getattr(row, f"option_{i}") for i in range(10))
                           if isinstance(o, str) and o.strip() and o.strip() != "N/A"]
                cases.append({
                    "id": f"mmlu_prox:{lang}:{row.src}:{row.question_id_src}",
                    "group": f"mmlu_prox:{row.src}:{row.question_id_src}",
                    "dataset": "mmlu_prox", "lang": lang,
                    "input": {"kind": "mcq", "text": row.question, "options": options},
                    "label": row.answer,
                    "features": _features(lang, row.question, task="knowledge", category=row.category,
                                          n_options=len(options)),
                })
    return cases


def _gsm8k_steps():
    """MGSM is the first 250 GSM8K test problems; reasoning steps = lines in the reference solution."""
    df = pd.read_parquet(_get("openai/gsm8k", "main/test-00000-of-00001.parquet"))
    return {q.strip(): len(a.split("####")[0].strip().splitlines()) for q, a in zip(df.question, df.answer)}


def mgsm():
    steps = _gsm8k_steps()
    frames = {lang: pd.read_parquet(_get("juletxara/mgsm", f"{lang}/test-00000-of-00001.parquet"))
              for lang in MGSM_LANGS}
    en = frames["en"].question.str.strip().tolist()
    matched = sum(q in steps for q in en)
    assert matched >= 240, f"only {matched}/250 MGSM items matched GSM8K"
    cases = []
    for lang, df in frames.items():
        assert len(df) == 250
        for i, row in enumerate(df.itertuples()):
            cases.append({
                "id": f"mgsm:{lang}:{i}", "group": f"mgsm:{i}",  # row order is parallel across languages
                "dataset": "mgsm", "lang": lang,
                "input": {"kind": "math", "text": row.question},
                "label": float(row.answer_number),
                "features": _features(lang, row.question, task="math", category="math",
                                      n_steps=steps.get(en[i])),
            })
    return cases


def main():
    OUT.mkdir(exist_ok=True)
    for name, build in [("belebele", belebele), ("mmlu_prox", mmlu_prox), ("mgsm", mgsm)]:
        cases = build()
        ids = [c["id"] for c in cases]
        assert len(ids) == len(set(ids)), f"{name}: duplicate ids"
        with open(OUT / f"{name}.jsonl", "w", encoding="utf-8") as f:
            for c in cases:
                f.write(json.dumps(c, ensure_ascii=False) + "\n")
        langs = pd.Series([c["lang"] for c in cases]).value_counts().to_dict()
        print(f"{name}: {len(cases)} cases, {len({c['group'] for c in cases})} groups, {langs}")
    (OUT / "REVISIONS.json").write_text(json.dumps(REVISIONS, indent=2))


if __name__ == "__main__":
    main()
