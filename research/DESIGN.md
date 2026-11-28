# Research Design (pre-registration draft, v0.1 — 2026-11-27)

Status: **awaiting author approval**. Nothing below has been run. Once approved, this file is frozen;
any later change goes in `DECISIONS.md` with a date and reason, and the paper reports the original
hypotheses whatever the results.

---

## 1. Repository readiness (Veracia audit)

| Component | State | Reuse for this study |
|---|---|---|
| `core/runner.py` | Sequential `predict_fn` → `plugin.score()`, records per-case errors and keeps going | **Reuse as is.** Timings and logprobs go in `EvalResult.metadata`. |
| `core/plugin.py` (`EvalResult`, `MetricPlugin`) | Minimal, generic | **Reuse.** New plugin `veracia/plugins/slm_routing/`. |
| `core/dataset.py` | JSONL loader with required-field validation | **Reuse.** HF datasets are exported to JSONL first, which also pins their versions. |
| `core/report.py` | Markdown summary, worst cases, full table | Reuse for per-model sanity reports. Paper figures are made separately. |
| Tests / CI | pytest plus GitHub Actions, 9 test files | Extend with a small test file for the new plugin and the split logic. |
| Local LLM inference | **None** | Build: a thin HTTP client for `llama-server` (the same pattern as `veritarach_classifier/client.py`). |
| Timing / VRAM / energy | **None** | Build: read timings from the llama-server response, sample power and VRAM with NVML. |
| Grouped splits, routers, statistics, plots | **None** | Build, under `research/`. |
| Environment | RTX 5080 16 GB (driver 621.14), Ryzen 7 5800X, 32 GB RAM, Python 3.14, **CPU-only torch, no inference server, no LaTeX** | Install llama.cpp (CUDA build), a Python 3.12 venv, and Tectonic. |

Unrelated issue found: `veritarach_classifier/client.py` still defaults to the DigitalOcean droplet
that was deleted on 2026-09-09. It is out of scope and has been left alone.

Readiness: **about 25%.** The harness pattern carries over; the inference, measurement, routing and
analysis layers are all new.

## 2. Literature and research gap

All entries were checked against arXiv metadata on 2026-11-27 (title, first author, date, venue
comment). The full verified BibTeX will be built from these IDs.

| Area | Work (arXiv) | What it does / why it matters here |
|---|---|---|
| Cascades | FrugalGPT, Chen et al. 2023 (2305.05176) | LLM cascade over commercial APIs; $ cost; English |
| | AutoMix, Aggarwal et al. 2023 (2310.12963, NeurIPS 2024) | Self-verification, then escalation |
| | Mixture-of-Thoughts cascades, Yue et al. 2023 (2310.03094, ICLR 2024) | Answer-consistency escalation for reasoning |
| | Gupta et al. 2024 (2404.10136) | Token-level uncertainty for cascade deferral |
| | Dekoninck et al. 2024 (2410.10347) | Unified routing plus cascading theory |
| Predictive routing | Hybrid LLM, Ding et al. 2024 (2404.14618, ICLR 2024) | Pre-generation small/large router on query difficulty |
| | RouteLLM, Ong et al. 2024 (2406.18665) | Router learned from preference data; strong/weak pair |
| | FORC, Šakota et al. 2023 (2308.06077) | Meta-model predicts per-model performance before inference |
| | Shnitzer et al. 2023 (2309.15789) | Routing learned from benchmark data |
| Benchmarks | RouterBench (2403.12031), RouterEval (2503.10657), RouterArena (2510.00202), LLMRouterBench (2601.07206) | Offline replay of per-model outcomes; mostly English and API models |
| Performance prediction | ProxyLM, Anugraha et al. 2024 (2406.09334) | Predicts multilingual LM performance with proxies (co-author Winata, a SEACrowd contributor) |
| Energy / local | Siddiqui et al. 2026 (2609.23085) | Energy-measured routing, nine-model pool, **A100**, English benchmarks |
| Multilingual routing (closest) | **Hossen et al. 2026 (2610.23249)** | Confidence-based small→large routing, three families at **1–4B**, **en/bn/hi/ur**, Belebele/MMLU-ProX-Lite/SIB-200, **T4 GPUs**. Finds confidence *near-uninformative for multilingual reasoning*; future work: "estimate escalation benefit". |
| | Wu et al. 2026 (2604.16937, ACL 2026 Findings) | Routes *prompting strategy* (native vs translate), not model size |
| Methodology | Pishehvar et al. 2026 (2610.07354) | Pitfalls in evaluating escalation signals |
| Multilingual / SEA | SEACrowd (2406.10118, EMNLP 2024), SEA-HELM (2502.14301), Global-MMLU (2412.03304), Belebele (2308.16884, ACL 2024), MMLU-ProX (2503.10497), MGSM (2210.03057), Marchisio et al. 2024 on quantisation in multilingual LLMs (2407.03211, Findings EMNLP 2024) | Datasets and context |
| Models | Qwen3 (2505.09388), Gemma 3 (2503.19786) | Candidate families |

**Gap (claimed narrowly).** In a search of arXiv up to November 2026 I found no study that does all of the following:
1. predicts **before generation** whether a small model is sufficient, rather than escalating on post-hoc confidence;
2. covers **Southeast Asian and CJK languages** (the closest multilingual routing study covers English and South Asian languages only);
3. uses a **4-rung size ladder within one model family** (1.7B→14B), so that scale is isolated from tokenizer and training-data differences;
4. reports **measured local resource use** (latency, TTFT, throughput, VRAM, energy) on a **single 16 GB consumer GPU** under realistic quantisation.

Hossen et al. directly motivate point 1. Their finding that confidence fails on multilingual reasoning
is something this study can **attempt to replicate** in new languages, which is a useful result
whichever way it comes out. This is an incremental, replication-plus-extension contribution, and the
paper will describe it that way.

## 3. Proposed title

> **When Is a Small Model Enough? Predicting Small-Model Sufficiency for Multilingual Routing on a Single Consumer GPU**

The alternative keeps the original framing: *Evaluating Small Language Model Sufficiency for
Cost-Aware Routing in Southeast Asian and East Asian Languages under Consumer GPU Constraints.*

## 4. Research questions and hypotheses

Every hypothesis is tested on the **held-out folds only**. α = 0.05, with Holm–Bonferroni correction
across the primary tests (H1a, H1b, H2, H3).

**RQ1. How does task complexity affect the small–large performance gap?**
Gap Δ = acc(Qwen3-14B) − acc(Qwen3-1.7B), measured per item group.
- **H1a:** Δ is larger for multi-step maths (MGSM) than for reading comprehension (Belebele), with knowledge reasoning (MMLU-ProX-Lite) in between.
- **H1b:** Averaged over tasks, Δ is larger for th/vi/id (plus tl/ms/my on Belebele) than for English.
- **H1c (exploratory):** On MGSM, Δ increases with the number of reasoning steps in the reference solution.

**RQ2. Can task characteristics predict whether the small model is sufficient?**
Target y = 1 if the smallest model that the router may pick answers correctly.
- **H2:** The embedding-plus-features predictor reaches AUROC > 0.5 (bootstrap 95% CI excludes 0.5) **and** exceeds the language+task-only heuristic by ≥ 0.03 AUROC.
- **H2b (replication of Hossen et al.):** For MMLU-ProX-Lite, post-generation confidence AUROC for correctness is lower than for Belebele.

**RQ3. Can predictive routing reduce resource use while keeping quality comparable?**
- **H3:** On the operating point chosen on validation folds, predictive routing is **non-inferior** to 14B-only accuracy (lower bound of the 95% paired-bootstrap CI for the difference > −2 pp) **and** uses ≥ 30% less measured GPU time per item.
- **H3b:** At equal mean GPU time, predictive routing has higher accuracy than random routing and the confidence cascade.

The 2 pp margin is fixed now, before any data is seen. If the results fail it, the paper reports a failure.

## 5. Variables

- **Independent:** model size (1.7B / 4B / 8B / 14B), language, task type, item complexity features, routing policy.
- **Dependent:** accuracy (exact match), routing AUROC and routing accuracy (vs oracle), escalation rate, end-to-end latency, TTFT, decode tokens/s, input and output tokens, peak VRAM, GPU energy (NVML, idle-subtracted), accuracy–cost curves (AUC of the Pareto curve).
- **Controlled:** one model family and tokenizer; identical quantisation (Q4_K_M GGUF) for all sizes; greedy decoding (temperature 0) with a fixed seed; thinking mode off; identical prompt templates per task, written in English with the native-language item (fixed prompt language, documented); batch size 1; one model resident at a time; fixed context length; GPU clocks/driver logged; machine otherwise idle during timed runs.

## 6. Datasets (all public, version-pinned by HF commit hash)

| Dataset | Task / complexity proxy | Languages | Items |
|---|---|---|---|
| Belebele | Reading comprehension (low reasoning) | en, zh, ja, id, th, vi, **tl, ms, my** | 900 × 9 = 8,100 |
| MMLU-ProX-Lite | Knowledge + reasoning, 10 options, 14 categories | en, zh, ja, id, th, vi | 658 × 6 = 3,948 |
| MGSM | Multi-step maths, generative, chain of thought | en, zh, ja, th (id/vi not available) | 250 × 4 = 1,000 |

About 13k items × 4 models ≈ 52k predictions. All three datasets are **parallel across languages**,
which lets the analysis separate language effects from item effects. Licences will be checked and
recorded before use.

## 7. Models and inference

- **Primary:** Qwen3-1.7B, 4B, 8B, 14B, official GGUF, Q4_K_M, served by `llama-server` (llama.cpp CUDA build for Blackwell), `enable_thinking=false`. Selection criteria: open weights; stated multilingual support including SEA languages; four sizes in one family; the largest still fits in 16 GB with its KV cache.
- **Ablation (only if time allows):** Gemma 3 4B and 12B (QAT Q4) as a second family, to test whether the router transfers across families.
- **Scoring:** multiple-choice answers are scored from next-token logprobs over the option letters. This gives a deterministic answer plus a confidence, with essentially prefill-only cost. MGSM is a generative chain of thought; the final number is extracted and exact-matched.
- **Resource accounting:** routing is evaluated by **offline replay** of per-item measurements (every model runs on every item once), following RouterBench and Hossen et al. A cascade costs small + large. Router overhead (embedding time) is measured and added. Model-swap and load time are reported separately, not hidden: four Q4 models need about 18 GB and do not fit in VRAM together.
- **Money:** the main results use measured GPU-seconds and Wh only. An illustrative electricity-cost conversion is shown separately with its tariff stated. API prices are **not** used as an equivalent.

## 8. Routing policies compared

1. Smallest-only (1.7B) 2. Largest-only (14B) 3. Random at a matched escalation rate
4. **Heuristic:** a rule table fit on training folds (language × task → cheapest model reaching the 14B accuracy within the margin)
5. **Predictive:** per-model correctness classifiers P(correct | x, m) using a multilingual sentence embedding (multilingual-e5-small, CPU) plus cheap features (language, script, task, token length, digit count, category); logistic regression, with kNN as an ablation. Rule: choose the cheapest m with P ≥ τ, with τ tuned on validation folds.
6. **Confidence cascade:** run 1.7B, escalate up the ladder while the option-probability or mean token logprob is below τ.
7. **Oracle:** the cheapest correct model (upper bound).

## 9. Leakage control

- **Grouped 5-fold cross-fitting by source item ID.** All translations of an item (and all questions on a Belebele passage) stay in the same fold. Without this, the router would see the English version of a test question during training. This is the main leakage risk in parallel multilingual data.
- Inside each training fold, an inner grouped split is used for τ and hyperparameters. The outer fold is touched once.
- Every item gets exactly one out-of-fold routing decision, so the pooled test set has n ≈ 13k.
- **Contamination:** MMLU and GSM8K derivatives are probably in Qwen3's pretraining data. This inflates absolute accuracy but affects all sizes. It is stated as a threat to validity and probed with an exploratory per-language comparison.

## 10. Sample size and statistics

- **Power (H3):** paired McNemar, discordance ≈ 10%, effect 2 pp, α = 0.05, power 0.8 → n ≈ 1,960. Pooled out-of-fold n ≈ 13k exceeds this. Per-language analyses (n = 900 Belebele, 658 MMLU-ProX) are adequately powered for differences of about 4–5 pp and are reported as secondary.
- **CIs:** item-level paired bootstrap (10k resamples, resampling *source groups* to respect parallel structure) for accuracy, AUROC, cost and their differences.
- **Tests:** McNemar for paired accuracy; DeLong or bootstrap for AUROC; non-inferiority via the CI bound; mixed-effects logistic regression `correct ~ size × task + size × language + (1|item)` for RQ1.
- **Ablations:** features-only vs embedding-only vs both; 2-model vs 4-model ladder; leave-one-language-out router (does a router trained without Thai still work on Thai?).
- **Failure analysis:** a manual look at ~50 cases where the router was confident but wrong, by language.
- **Timing reliability:** a 200-item subset per model is timed 3× and reported as mean ± SD; the first-call warm-up is discarded.

## 11. Success criteria and threats

Success means the study is executed as pre-registered and reported honestly. A rejected H3 is still
a valid result. Threats: quantisation interacts with language (Marchisio et al.); single family and
single GPU; prompt-template sensitivity; a English instruction wrapper; MGSM lacks id/vi; offline
replay ignores concurrency and batching; contamination; one seed under greedy decoding (variance
comes from items, not sampling).

## 12. Compute estimate (to be confirmed by a 100-item pilot)

| Block | Estimate |
|---|---|
| MCQ prefill-only, ~12k items × 4 models | ~1.5–2.5 GPU-h |
| MGSM chain of thought, 1k × 4 models (~250 output tok) | ~2–3 GPU-h |
| Timing repeats + pilot | ~1 GPU-h |
| **Total** | **~5–7 GPU-h**, one overnight run |
| Downloads | llama.cpp ~0.3 GB, four GGUF models ~18 GB, embedding model ~0.5 GB, datasets <0.5 GB |

## 13. Implementation plan (separate from Veracia's general functionality)

```
veracia/plugins/slm_routing/   client.py (llama-server), metrics.py (plugin), nvml.py
research/
  DESIGN.md  DECISIONS.md  AI_ASSISTANCE.md
  configs/            models.yaml, run.yaml (seeds, quant, template versions)
  scripts/            prepare_data.py, run_benchmark.py, build_routers.py, analyse.py, figures.py
  data/  results/raw/  results/processed/  figures/
  paper/              ACL template, main.tex, refs.bib
  briefing/           interview briefing
```
Raw per-item results are written as JSONL (one line per item × model) with model SHA, dataset
revision, prompt hash and seed.

## 14. Paper outline (ACL short, 4–6 pages)

1. Intro (gap, 3 contributions) 2. Related work (cascades / predictive routing / multilingual & SEA evaluation)
3. RQs and hypotheses (pre-registered, dated) 4. Method (routers, grouped cross-fitting, cost accounting)
5. Setup (hardware, models, data) 6. Results: RQ1 gap heatmap (language × task); RQ2 AUROC table; RQ3 accuracy–GPU-time Pareto plot plus a non-inferiority table
7. Discussion 8. Limitations 9. Conclusion. AI-assistance statement; marked as "independent preliminary report — not peer reviewed".

## 15. Timeline and contingencies (deadline 2026-12-04, 7 days)

| Day | Work |
|---|---|
| 27–28 Nov | Environment, data prep, client/plugin, 100-item pilot, check timings |
| 28–29 Nov | Full overnight run |
| 29–30 Nov | Routers, cross-fitting, statistics, figures |
| 1–2 Dec | Paper draft, bibliography |
| 2–3 Dec | Internal review rounds, fixes |
| 3–4 Dec | Briefing, CV/application summaries, buffer |

Planned cuts, in order: drop the Gemma ablation → drop the 4B/8B rungs (2-model study) → drop
Belebele tl/ms/my → MGSM English plus Thai only. Hypotheses are not changed by any cut. **Five
consecutive clean review rounds will probably not fit in the remaining time.** The paper and log will
report the number of rounds actually completed rather than claim five.

## 16. Decisions needing the author's approval

1. Title, RQs, hypotheses, the 2 pp margin and the 30% threshold above.
2. Qwen3 as the sole primary family (and Q4_K_M).
3. Downloads: llama.cpp release binary (GitHub ggml-org), Qwen GGUF models (HF `Qwen/`), multilingual-e5-small, the three datasets, Tectonic (LaTeX).
4. Authorship: you as sole author, with an AI-assistance statement in the paper and `research/AI_ASSISTANCE.md`.
5. Placement: research code inside the Veracia repo under `research/` plus one plugin (as opposed to a separate repo).
