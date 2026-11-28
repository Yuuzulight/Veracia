import pytest

pytest.importorskip("pynvml")  # research extras are not installed in CI
from veracia.plugins.slm_routing.client import option_distribution  # noqa: E402
from veracia.plugins.slm_routing.metrics import SLMRoutingPlugin, extract_number


def test_option_distribution_renormalises_valid_letters_only():
    top = [{"token": "B", "logprob": -0.1}, {"token": " B", "logprob": -3.0},
           {"token": "A", "logprob": -2.5}, {"token": "Z", "logprob": -0.05}, {"token": "E", "logprob": -1.0}]
    dist = option_distribution(top, n_options=4)  # E and Z are not options
    assert set(dist) == {"A", "B"}
    assert abs(sum(dist.values()) - 1) < 1e-9 and dist["B"] > dist["A"]


def test_extract_number_prefers_answer_line():
    assert extract_number("3 apples + 4 = 7\nAnswer: 1,250") == 1250.0
    assert extract_number("so the total is 18 dollars") == 18.0
    assert extract_number("答案：答 Answer：42") == 42.0
    assert extract_number("no digits") is None


def test_score_mcq_and_math():
    p = SLMRoutingPlugin()
    cost = {"wall_s": 0.1, "energy_j": 1.0, "vram_mb": 100}
    mcq = p.score({"id": "x", "label": "B", "input": {"kind": "mcq"}},
                  {"option_probs": {"A": 0.3, "B": 0.7}, "cost": cost})
    assert mcq.metadata["correct"] and mcq.confidence == 0.7
    math = p.score({"id": "y", "label": 18.0, "input": {"kind": "math"}},
                   {"content": "Answer: 18", "token_logprobs": [{"logprob": -0.2}], "cost": cost})
    assert math.metadata["correct"] and math.confidence == -0.2
