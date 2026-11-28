# Extent of AI Assistance

This study was carried out with substantial assistance from AI coding tools. This file records the
division of work for the research study in `research/` (dates in SGT, UTC+8). The author is solely
responsible for all scientific claims, methodological decisions and final outputs, and will review
and finalise this record before publication.

## Tools Used
- **Claude Code** (Anthropic's Claude; used 2026-11-27 to 2026-11-28): literature search, design and
  statistical-plan drafting, implementation, and initial manuscript scaffolding.
- **Antigravity** (Google DeepMind, Gemini; used 2026-11-28): live benchmark monitoring and review of
  this disclosure document.
- **Codex** (OpenAI; used from 2026-11-28): benchmark follow-through, run auditing, author-approved
  sensitivity analysis, manuscript and application materials.

## Author (Human)

Aurora Ong, independent researcher.

- Set the research question, scope, constraints (no fabricated results or citations, honest reporting
  of negative results, pre-registration before data collection) and submission timeline.
- Reviewed, approved and froze the pre-registered research design (`DESIGN.md` v0.1) on 2026-11-27,
  including the hypotheses, 2 pp non-inferiority margin, 30% GPU-time saving threshold, model family
  and dataset selection.
- Decided on 2026-11-28 that the canonical study remains in `research/` on the Qwen3 1.7B–14B ladder
  (excluding the separate untracked `experiments/` setup), mandated that the approved methodology must
  not be modified without documented justification and explicit approval, and required independent
  review of results, statistical analysis and reproducibility materials before completion is declared.
- Provided the workstation (RTX 5080 16 GB) and directed benchmark execution and verification.
- Identified the study's canonical scope and approved a separate sensitivity analysis that removes
  the MGSM reference-solution step count from the router inputs while preserving the primary specification.

## AI Assistants — Completed Work to Date
- **Claude Code (2026-11-27 to 2026-11-28):**
  - Conducted the literature search, drafted the gap analysis, and generated `paper/refs.bib` from
    the arXiv API (`scripts/build_bib.py`, 27 entries checked against arXiv metadata).
  - Drafted `DESIGN.md` v0.1, the hypotheses and the pre-data statistical plan (`DECISIONS.md`) for
    author approval.
  - Implemented the study codebase: data preparation (`scripts/prepare_data.py`), the Veracia
    `slm_routing` plugin, benchmark runner (`scripts/run_benchmark.py`), routing policies
    (`scripts/routing.py`), analysis/plotting pipeline (`scripts/analyse.py`), and automated tests.
  - Drafted the initial non-results sections of `paper/main.tex` (Introduction, Related Work,
    Hypotheses, Method and Experimental Setup; Results, Discussion, Conclusion and Abstract remain
    placeholders pending data).
- **Antigravity (2026-11-28):**
  - Monitored live benchmark execution and hardware telemetry without modifying the approved
    methodology or interrupting active runs.
  - Reviewed and tightened this disclosure document for scope and accuracy.
- **Codex (from 2026-11-28):**
  - Audited the active launcher, GPU idle metadata, memory monitoring and result coverage.
  - Implemented and exercised RAM/VRAM launch checks and live monitoring, and preserved
    the completed results and interrupted checkpoints.
  - Independently compared the prepared cases with the pinned upstream data and recomputed
    stored prediction scores against the prepared labels.
  - Updated and compiled the interim manuscript using the audited 1.7B checkpoint and timing passes.
  - Identified the availability problem with the reference-solution feature and added an optional
    sensitivity analysis after the author approved it.
  - Added reproducible checks for per-language outcome counts and matched timing repeats.
  - Incorporated independently verified results, tables and the accuracy--time figure into the manuscript,
    then rebuilt the manuscript, research CV and application materials.

## Protocol Invariants (Planned & Enforced)
- **No hand-written results:** Every reported metric, table and figure in the final report will be
  generated directly from `results/raw/*.jsonl` produced by `scripts/run_benchmark.py` and processed
  by `scripts/analyse.py`.
- **Frozen hypotheses:** Primary hypotheses, the 2 pp non-inferiority margin and the 30% GPU-time
  saving threshold were fixed before full-run data collection and will not be altered post hoc. Any
  methodological deviation requires a dated entry in `DECISIONS.md` and explicit author approval.
- **Internal review is not peer review:** Any AI-assisted review passes run after results land will
  be treated strictly as internal quality checks, not independent peer review.
