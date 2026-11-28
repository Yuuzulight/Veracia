# Small-model sufficiency routing study

An independent preliminary study built on Veracia. It asks when a small open model is enough, and whether
a router can predict that before generation, across English, Chinese, Japanese and six Southeast Asian
languages on a single 16 GB GPU. The pre-registered design is [DESIGN.md](DESIGN.md), every change since
is in [DECISIONS.md](DECISIONS.md), and who did what is in [AI_ASSISTANCE.md](AI_ASSISTANCE.md).

## Layout

| Path | Contents |
|---|---|
| `scripts/prepare_data.py` | Downloads Belebele, MMLU-ProX-Lite, MGSM (+ GSM8K for step counts) at pinned revisions → `data/*.jsonl` |
| `../veracia/plugins/slm_routing/` | llama-server client with measurement, and the scoring plugin |
| `scripts/run_benchmark.py` | Runs each model on every item through Veracia's `Runner` → `results/raw/<model>.jsonl` |
| `scripts/memory_guard.py` | RAM and VRAM launch estimates and quarter-second telemetry |
| `scripts/run_study.ps1` | Resumes the full run and all three timing repeats on Windows |
| `scripts/routing.py` | Routing policies and grouped cross-fitting |
| `scripts/audit_results.py` | Checks exact item coverage and idle metadata, then reports per-language outcomes and timing repeatability |
| `scripts/analyse.py` | Hypothesis tests, tables and figures → `results/processed/` |
| `scripts/run_analysis.py` | Runs the complete analysis with memory monitoring and publishes verified outputs |
| `scripts/verify_data.py`, `scripts/verify_results.py`, `scripts/verify_analysis.py` | Independent checks of upstream inputs, saved scores, policy replay and headline statistics |
| `scripts/build_bib.py` | Builds `paper/refs.bib` from the arXiv API |
| `configs/run.json` | All inference settings, seeds and model paths |
| `paper/` | ACL-style LaTeX source |

## Environment

- Windows 11, RTX 5080 16 GB (driver 621.14), Ryzen 7 5800X, 32 GB RAM
- llama.cpp **b12815** (`llama-b12815-bin-win-cuda-13.5-x64.zip` + matching cudart) in `D:/tools/llama.cpp/b12815`
- Python 3.12.14 venv and the package versions in `configs/requirements-windows.lock.txt`.
  The embedding model runs on CPU.
- Models: use the pinned sources and final GGUF hashes below. To rebuild Qwen3-1.7B Q4_K_M:
  `python llama.cpp-b12815/convert_hf_to_gguf.py Qwen3-1.7B-hf --outtype bf16 --outfile Qwen3-1.7B-BF16.gguf`, then
  `llama-quantize Qwen3-1.7B-BF16.gguf Qwen3-1.7B-Q4_K_M.gguf Q4_K_M`
- LaTeX: Tectonic 0.17.0 (`TECTONIC_CACHE_DIR` must be writable)

| GGUF | Source revision | SHA-256 of GGUF |
|---|---|---|
| Qwen3-1.7B-Q4_K_M | Qwen/Qwen3-1.7B@70d244cc86ccca08cf5af4e1e306ecf908b1ad5e (BF16 source) | `7aa8e994cda456b0abe4a1104a90da34538a006c8f41ae33513735a483be1ae5` |
| Qwen3-4B-Q4_K_M | Qwen/Qwen3-4B-GGUF@bc640142c66e1fdd12af0bd68f40445458f3869b | `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5` |
| Qwen3-8B-Q4_K_M | Qwen/Qwen3-8B-GGUF@7c41481f57cb95916b40956ab2f0b139b296d974 | `d98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785` |
| Qwen3-14B-Q4_K_M | Qwen/Qwen3-14B-GGUF@530227a7d994db8eca5ab5ced2fb692b614357fd | `500a8806e85ee9c83f3ae08420295592451379b4f8cf2d0f41c15dffeb6b81f0` |

## Reproduce

From the repository root:

```powershell
uv venv --python 3.12.14 .venv-research
$python = '.venv-research/Scripts/python.exe'
uv pip install --python $python --index-url https://download.pytorch.org/whl/cpu 'torch==2.15.0+cpu'
uv pip install --python $python -r research/configs/requirements-windows.lock.txt -e .
uv pip check --python $python
```

```bash
.venv-research/Scripts/python research/scripts/prepare_data.py
```

Run on an idle GPU. Admission checks the original 80 W and 3,500 MiB idle limits and requires a
conservative model-load estimate below 90% physical RAM and device VRAM. The watchdog samples at
roughly 250 ms, logs samples at or above 90%, and stops the benchmark's server at a sampled 92% to
leave three percentage points before the ceiling. A stopped run exits with code 75. Polling captures
sampled peaks, and the guard controls the server it launched. See [EXECUTION.md](EXECUTION.md) for
observed peaks, interruptions and known gaps.

```powershell
& research/scripts/run_study.ps1
```

The launcher runs the full experiment and the three 201-item timing passes. Run the same command
again after restoring memory headroom. The runner serializes access, skips saved IDs and retains a
torn last record in a separate file before retrying it. Each output directory contains a `memory.csv`
log and per-model session metadata. To resume a specific model, pass `--models qwen3-14b` to
`run_benchmark.py` with the original output directory. For a repeat, also pass `--pilot 201` and
the corresponding `--out research/results/repeats/rN`.

Analysis and paper:

```bash
.venv-research/Scripts/python research/scripts/run_analysis.py
```

This command validates upstream inputs, raw coverage, held-out decisions and bootstrap statistics
before it publishes the analysis. It serializes access with the benchmark. If memory pressure stops
it, any partial output stays in an `analysis-incomplete-*` directory and can be regenerated.
The audit writes `quality_by_cell.csv`, `timing_repeats.json` and `session_metadata.json` under
`results/processed/`. Repeat timing is summarized as the mean and sample standard deviation of the
three per-pass means on the same 201 items. The optional sensitivity analysis recomputes the predictive
router without the reference-solution step count while retaining the primary results.

Belebele and MGSM list CC BY-SA 4.0. MMLU-ProX-Lite and GSM8K list MIT. Re-create the prepared
inputs from the pinned revisions in `data/REVISIONS.json` and keep their upstream attribution.
[Belebele](https://huggingface.co/datasets/facebook/belebele)
[MGSM](https://huggingface.co/datasets/juletxara/mgsm)
[MMLU-ProX-Lite](https://huggingface.co/datasets/li-lab/MMLU-ProX-Lite)
[GSM8K](https://huggingface.co/datasets/openai/gsm8k)

```bash
cd research/paper && tectonic main.tex
```
