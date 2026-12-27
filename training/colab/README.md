# Veracia Colab sweep

Upload [the notebook](veracia_multi_model_sweep.ipynb) to a fresh Python 3.11+ Colab runtime with CUDA PyTorch. Choose the matching accelerator in Runtime > Change runtime type. Set TIER, SELECT and PER_LANGUAGE before Run all. Authorize Drive. Default smoke coverage uses two models and eight cases per language. Use SELECT = SIZES[TIER] for the complete tier.

| Target | Allowed Qwen3 sizes (billions) |
|---|---|
| L4 | 0.6, 4, 8, 14 |
| A100 | 0.6, 4, 8, 14, 32 |

Each official card declares Apache-2.0, checked individually for
[0.6B](https://huggingface.co/Qwen/Qwen3-0.6B), [4B](https://huggingface.co/Qwen/Qwen3-4B), [8B](https://huggingface.co/Qwen/Qwen3-8B), [14B](https://huggingface.co/Qwen/Qwen3-14B), [32B](https://huggingface.co/Qwen/Qwen3-32B).
The notebook checks [Hub metadata](https://huggingface.co/docs/huggingface_hub/v0.36.0/en/package_reference/hf_api) again before loading each resolved SHA. Only safetensors weights are loaded. Dataset terms are separate.
See [NF4 loading](https://huggingface.co/docs/transformers/v4.57.1/quantization/bitsandbytes) and [Qwen3 logits](https://huggingface.co/docs/transformers/v4.57.1/model_doc/qwen3).

Check the live compute units/hour in Colab Resources before starting. Budget rate times connected hours including installation, downloads and idle time. Disconnect and delete the runtime after Drive sync. [Availability and limits vary](https://research.google.com/colaboratory/faq.html). Full precision downloads remain cached on runtime disk even though inference uses 4-bit weights. Check free disk before large sweeps. A fresh A100 run with SELECT = ["14", "32"] reduces cache demand. Fit, runtime, billing, package compatibility, Drive writes and inference are untested.

## Reading the results

MyDrive/Veracia/<RUN>/ contains results.json and leaderboard.md, updated after each task and model. RUN uses UTC. Keep the notebook alongside them. Repeat with the same base, seed, ordered sizes, sample count and environment. For exact model revisions pass revision=recorded_sha to model_info for each ID using the JSON revision fields. Hardware and timings can vary.

* Hecate ships 12 empty contexts. TF-IDF retrieves up to three positive matches from the pinned project README. Answer token coverage by excerpts and by expected answer serve as lexical faithfulness and relevance proxies. The plugin flags faithfulness below 0.5. This smoke test cannot establish factual grounding, refusal quality or production retrieval accuracy.
* Veritarach uses all 47 holdout texts and restricted A/B next-token probabilities. F1 treats ai_generated as positive.
* Belebele uses the first N items per language across nine languages. The repository MCQ prompt and four-letter conditional probabilities feed SLMRoutingPlugin. Complete aligned sweeps also run the research five-fold grouped confidence cascade. Its simulated cost sums measured calls through the selected rung. Small prefixes are exploratory. This omits MGSM and MMLU-ProX.
* Single-device sequential inference disables thinking. Mean synchronized seconds include tokenization and prediction, exclude retrieval indexing and model loading, and include cold calls. Peak allocated PyTorch MiB includes weights and excludes external allocations. Energy is unavailable and serialized as null. Scores exclude failed calls. Inspect errors and coverage before comparing models. Interrupted tasks require rerunning.

The notebook calls library APIs directly because the research CLI manages a local llama-server and NVML. CPU checks use real datasets, plugins and routing with fixture predictions. From the repository root install with python -m pip install ".[dev]" nbformat pandas "scikit-learn>=1.6" nvidia-ml-py and run python -m pytest -q tests training/colab/test_colab.py.
