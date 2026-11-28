import re
import statistics

from veracia.core.plugin import EvalResult, MetricPlugin

_ANSWER = re.compile(r"Answer\s*[:：]\s*\$?\s*(-?[\d,]*\.?\d+)", re.IGNORECASE)
_NUMBER = re.compile(r"-?[\d,]*\.?\d+")


def extract_number(text: str) -> float | None:
    """Last 'Answer: N' if present, otherwise the last number in the text."""
    hits = _ANSWER.findall(text) or _NUMBER.findall(text)
    for raw in reversed(hits):
        try:
            return float(raw.replace(",", ""))
        except ValueError:
            continue
    return None


class SLMRoutingPlugin(MetricPlugin):
    """Scores one model's answer; `actual` is the dict produced by the benchmark predict_fn."""

    def score(self, case: dict, actual: dict) -> EvalResult:
        if case["input"]["kind"] == "mcq":
            dist = actual["option_probs"]
            pred = max(dist, key=dist.get) if dist else None
            confidence = dist.get(pred) if pred else 0.0
            correct = pred == case["label"]
        else:
            pred = extract_number(actual["content"])
            lps = [t["logprob"] for t in actual["token_logprobs"]]
            confidence = statistics.fmean(lps) if lps else None  # mean token logprob
            correct = pred is not None and abs(pred - case["label"]) < 1e-6
        return EvalResult(
            input=case["id"], expected=case["label"], actual=pred, confidence=confidence,
            metadata={"correct": correct, "cost": actual["cost"],
                      "finish_reason": actual.get("finish_reason")},
        )

    def aggregate(self, results: list[EvalResult]) -> dict:
        ok = [r for r in results if "error" not in r.metadata]
        if not ok:
            return {"n": len(results), "errors": len(results)}
        return {
            "n": len(results),
            "errors": len(results) - len(ok),
            "accuracy": sum(r.metadata["correct"] for r in ok) / len(results),
            "mean_wall_s": statistics.fmean(r.metadata["cost"]["wall_s"] for r in ok),
            "mean_energy_j": statistics.fmean(r.metadata["cost"]["energy_j"] for r in ok),
            "peak_vram_mb": max(r.metadata["cost"]["vram_mb"] for r in ok),
        }
