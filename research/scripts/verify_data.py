"""Compare prepared cases with the pinned upstream records, without rewriting data."""
import hashlib
import json
from collections import Counter, defaultdict

import pyarrow.parquet as pq
from huggingface_hub import hf_hub_download

from verify_results import ROOT, records

LETTERS = "ABCDEFGHIJ"
BELEBELE = dict(zip("en zh ja id th vi tl ms my".split(),
                    "eng_Latn zho_Hans jpn_Jpan ind_Latn tha_Thai vie_Latn tgl_Latn zsm_Latn mya_Mymr".split()))
REVISIONS = json.loads((ROOT / "data" / "REVISIONS.json").read_text(encoding="utf-8"))


def get(repo, file):
    return hf_hub_download(repo, file, repo_type="dataset", revision=REVISIONS[repo], local_files_only=True)


def verify_dataset(name, upstream):
    path = ROOT / "data" / f"{name}.jsonl"
    local = list(records(path))
    cases = {case["id"]: case for case in local}
    if len(cases) != len(local):
        raise ValueError(f"{name}: duplicate identifiers")
    questions = defaultdict(set)
    for case_id, group, text, options, label, features in upstream:
        case = cases.pop(case_id)
        if (case["group"], case["input"]["text"], case["input"].get("options"), case["label"]) != (
            group, text, options, label
        ) or any(case["features"].get(key) != value for key, value in features.items()):
            raise ValueError(f"{name}: upstream mismatch at {case_id}")
        if options is not None and label not in LETTERS[:len(options)]:
            raise ValueError(f"{name}: answer letter out of range at {case_id}")
        questions[(case["lang"], text, tuple(options or ()))].add(group)
    if cases:
        raise ValueError(f"{name}: {len(cases)} unmatched local cases")
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    return {"rows": len(local), "sha256": digest, "groups": len({c["group"] for c in local}),
            "languages": Counter(c["lang"] for c in local),
            "identical_inputs_across_groups": sum(len(v) > 1 for v in questions.values())}


def belebele():
    for lang, code in BELEBELE.items():
        with open(get("facebook/belebele", f"data/{code}.jsonl"), encoding="utf-8") as source:
            for line in source:
                row = json.loads(line)
                qid = row["link"]
                yield (f"belebele:{lang}:{qid}:{row['question_number']}", f"belebele:{qid}",
                       row["flores_passage"] + "\n\nQuestion: " + row["question"],
                       [row[f"mc_answer{i}"] for i in range(1, 5)],
                       LETTERS[int(row["correct_answer_num"]) - 1], {})


def prox():
    for lang in "en zh ja id th vi".split():
        for split in ("validation", "test"):
            rows = pq.read_table(get("li-lab/MMLU-ProX-Lite", f"{lang}/{split}-00000-of-00001.parquet"))
            for row in rows.to_pylist():
                key = f"{row['src']}:{row['question_id_src']}"
                options = [row[f"option_{i}"] for i in range(10)]
                indices = [i for i, option in enumerate(options) if isinstance(option, str)
                           and option.strip() and option.strip() != "N/A"]
                answer_index = LETTERS.index(row["answer"])
                if answer_index not in indices or indices.index(answer_index) != answer_index:
                    raise ValueError(f"Compacting missing options shifts the correct answer: {lang}:{key}")
                yield (f"mmlu_prox:{lang}:{key}", f"mmlu_prox:{key}", row["question"],
                       [options[i] for i in indices], row["answer"], {"category": row["category"]})


def mgsm():
    source = pq.read_table(get("openai/gsm8k", "main/test-00000-of-00001.parquet")).to_pylist()
    references = {row["question"].strip(): row["answer"].partition("####")[0].strip() for row in source}
    english = None
    for lang in "en zh ja th".split():
        rows = pq.read_table(get("juletxara/mgsm", f"{lang}/test-00000-of-00001.parquet")).to_pylist()
        if lang == "en":
            english = rows
        if len(rows) != len(english):
            raise ValueError(f"MGSM {lang} has a different row count from English")
        for i, (row, en) in enumerate(zip(rows, english)):
            if row["answer_number"] != en["answer_number"]:
                raise ValueError(f"MGSM presumed translation changes the answer: {lang}:{i}")
            reference = references.get(en["question"].strip())
            yield (f"mgsm:{lang}:{i}", f"mgsm:{i}", row["question"], None, row["answer_number"],
                   {"n_steps": len(reference.splitlines()) if reference else None})


if __name__ == "__main__":
    print(json.dumps({name: verify_dataset(name, source()) for name, source in
                      (("belebele", belebele), ("mmlu_prox", prox), ("mgsm", mgsm))}, indent=2))
