# Extent of AI Assistance

This file records who did what in the study under `research/`. Dates are in Singapore time (UTC+8).
AI tools did most of the execution and drafting. The author set the question and constraints, approved
the design and every deviation, and is solely responsible for all scientific claims and final outputs.

**Status:** awaiting the author's final review before publication.

## Tools

| Tool | Provider | Used | Main role |
|---|---|---|---|
| Claude Code | Anthropic | 27–29 Nov 2026 | Literature search, study design drafts, code, pre-publication review and revision, scoring-amendment rescoring and amended analysis |
| Antigravity | Google DeepMind (Gemini) | 28 Nov 2026 | Live benchmark monitoring, review of this file |
| Codex | OpenAI | from 28 Nov 2026 | Run auditing and recovery, analysis, results and manuscript drafting, application materials |

## Author

Aurora Ong, independent researcher.

- Set the research question, scope, timeline and constraints: no fabricated results or citations,
  honest reporting of negative results, and a dated study plan before data collection.
- Reviewed, approved and froze the study design (`DESIGN.md` v0.1) on 27 November 2026, including the
  hypotheses, the 2-point non-inferiority margin, the 30% GPU-time threshold, the model family and the datasets.
- Decided on 28 November 2026 that the study stays in `research/` on the Qwen3 1.7B–14B ladder, separate
  from the untracked `experiments/` setup. Required that the approved method not change without a documented
  reason and explicit approval, and that results, statistics and reproducibility materials be reviewed
  before completion was declared.
- Provided the workstation (RTX 5080 16 GB) and directed benchmark execution and verification.
- Approved the post hoc analysis that removes the MGSM reference-solution step count from the router inputs.
- Before publication, independently recomputed the reported results from the output files, checked each
  citation against its source, and reviewed all the study code. These checks found no discrepancies.
- Answered a section-by-section interview on the paper in their own words, made the remaining framing
  decisions (leading with the deployable 5.0% saving, the letter-restricted scoring amendment, the
  rule-versus-router comparison, the Southeast Asian claim), then rewrote the abstract, motivation, results
  framing and conclusion, and added the post hoc rule-versus-router comparison to `scripts/supplementary.py`.
- Wrote the paper's AI-assistance statement.

## Work by research phase

### Question and literature
- **Author:** research question and scope.
- **Claude Code:** literature search and gap analysis. Generated the first `paper/refs.bib` from the arXiv API
  (`scripts/build_bib.py`). The bibliography was later replaced with curated publisher records, listed in
  `paper/CITATIONS.md`.

### Study design
- **Claude Code:** drafted `DESIGN.md` v0.1, the hypotheses and the pre-data statistical plan (`DECISIONS.md`).
- **Author:** approved and froze the design; approved each later entry in `DECISIONS.md`.

### Implementation
- **Claude Code:** data preparation (`scripts/prepare_data.py`), the Veracia `slm_routing` plugin, the benchmark
  runner (`scripts/run_benchmark.py`), routing policies (`scripts/routing.py`), the analysis and plotting pipeline
  (`scripts/analyse.py`) and automated tests.
- **Codex:** RAM and VRAM launch checks and live monitoring (`scripts/memory_guard.py`), and checks of per-language
  outcome counts and matched timing repeats.

### Data collection
- **Author:** provided the hardware and directed the runs.
- **Antigravity:** monitored live runs and hardware telemetry without changing the method or interrupting runs.
- **Codex:** audited the launcher, idle-power metadata, memory monitoring and result coverage; preserved completed
  results and interrupted checkpoints; resumed the interrupted runs (see `EXECUTION.md`).

### Verification and analysis
- **Codex:** compared the prepared cases with the pinned upstream data, recomputed stored prediction scores
  against the labels, ran the primary analysis and verifiers, and implemented the approved post hoc analysis.
- **Claude Code (pre-publication review):** added `scripts/supplementary.py`, which writes
  `results/processed/supplementary.json`. It covers format-failure rates, confidence AUROC on answered items,
  H1b with unanswered items credited at chance, time savings by dataset, timing by run session, and the H3
  saving without the first 14B session, and each policy's difference from 14B with confidence intervals.
  The script checks that it reproduces the primary results. In `analyse.py`, only the Pareto figure's
  labels and time units changed; a full rerun reproduced every other analysis output exactly.
- **Claude Code (scoring amendment, 2026-11-29):** after the author decided on letter-restricted scoring and
  recorded the amendment in `DECISIONS.md`, wrote `scripts/rescore_mcq.py` and ran it under the memory guard.
  It rescored the 2,527 format-failure items across the four models; a seeded 50-item check per model
  reproduced all 200 original predictions. For the 14B run the author raised the launch admission limit from
  90% to 92% (stop line 92% and 95% ceiling unchanged); its peak was 72% RAM. Claude Code then merged the
  results into `results/amended_raw/`, ran the amended analysis and supplementary analysis into
  `results/amended/`, and redrew the policy and Pareto figures from them. The original results are unchanged.

### Writing
- **Claude Code:** drafted the first non-results sections of `paper/main.tex` (Introduction, Related Work,
  Hypotheses, Method, Experimental Setup).
- **Codex:** wrote the results, abstract and conclusion from the verified outputs, added the tables and the
  accuracy–time figure, and built the manuscript, research CV and application materials.
- **Claude Code (pre-publication review):** reviewed the manuscript, statistics, figures and all 27 citations
  against publisher and arXiv records, then revised `paper/main.tex` to report the supplementary results, the
  planned analyses already computed (ablations, leave-one-language-out, GEE, H1c, timing spread, VRAM and
  energy) and the deviations from the plan. It then made the review's remaining fixes: consistent policy
  names and units, the reversed H1a result, bootstrap p-value reporting, within-language AUROC, a redrawn
  policy figure (`paper/draw_veracia_figures.py`), table placement and a shorter abstract. At the author's
  request it committed the study code and results.
- **Author:** directed each revision and decided what to keep, then rewrote the abstract, motivation, results
  framing and conclusion, wrote the AI-assistance statement, and updated the paper with the amended results.

## How AI output was checked

- Every reported metric, table and figure comes from `results/raw/*.jsonl`, processed by `scripts/analyse.py`
  or `scripts/supplementary.py`. Numbers in `paper/main.tex` were copied from those outputs.
- Independent verifier scripts (`scripts/verify_*.py`) recheck the data, results and analysis. These scripts were
  also AI-written.
- The author recomputed the reported numbers by hand from the CSV and JSON outputs, spot-checked raw
  predictions against their labels, and reviewed all the study code.
- Citations were checked against publisher and arXiv records (`paper/CITATIONS.md`), and the author checked
  each cited claim against its source.
- AI-assisted reviews are internal quality checks, not peer review.

## Protocol rules

- **No hand-written results:** every metric must trace to a script output listed above.
- **Frozen hypotheses:** the primary hypotheses, the 2-point margin and the 30% threshold were fixed before
  full-run data collection. Any deviation needs a dated entry in `DECISIONS.md` and explicit author approval.
