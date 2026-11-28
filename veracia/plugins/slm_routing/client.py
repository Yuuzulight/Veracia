"""Local llama-server process management plus a measured chat call.

Every call returns the model output together with its cost measurements: server-side prompt and
decode timings, client-side wall time, GPU energy from the NVML counter, and device VRAM in use.
"""
import math
import subprocess
import time

import pynvml
import requests

LETTERS = "ABCDEFGHIJ"


class Gpu:
    def __init__(self, index: int = 0):
        pynvml.nvmlInit()
        self.handle = pynvml.nvmlDeviceGetHandleByIndex(index)

    def energy_mj(self) -> int:
        return pynvml.nvmlDeviceGetTotalEnergyConsumption(self.handle)

    def vram_mb(self) -> float:
        return pynvml.nvmlDeviceGetMemoryInfo(self.handle).used / 2**20

    def info(self) -> dict:
        return {"name": pynvml.nvmlDeviceGetName(self.handle),
                "driver": pynvml.nvmlSystemGetDriverVersion(),
                "vram_total_mb": pynvml.nvmlDeviceGetMemoryInfo(self.handle).total / 2**20}


class LlamaServer:
    def __init__(self, exe: str, model_path: str, port: int = 8091, ctx: int = 4096, extra: list | None = None):
        self.url = f"http://127.0.0.1:{port}"
        self.cmd = [exe, "-m", model_path, "--port", str(port), "-c", str(ctx), "-ngl", "999",
                    "--parallel", "1", "--no-webui", *(extra or [])]
        self.proc = None

    def start(self, check=lambda: None):
        check()
        self.proc = subprocess.Popen(self.cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 300
            while time.monotonic() < deadline:
                check()
                if self.proc.poll() is not None:
                    raise RuntimeError(f"llama-server exited with {self.proc.returncode}: {' '.join(self.cmd)}")
                try:
                    if requests.get(f"{self.url}/health", timeout=2).status_code == 200:
                        check()
                        return self
                except requests.ConnectionError:
                    pass
                time.sleep(0.5)
            raise TimeoutError("llama-server did not become healthy")
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self.start()

    def interrupt(self):
        if self.proc is not None:
            self.proc.terminate()

    def close(self):
        if self.proc is not None:
            self.interrupt()
            self.proc.wait(timeout=60)

    def __exit__(self, *exc):
        self.close()


def mcq_messages(text: str, options: list[str]) -> list[dict]:
    opts = "\n".join(f"{LETTERS[i]}. {o}" for i, o in enumerate(options))
    return [{"role": "user", "content":
             f"{text}\n\n{opts}\n\nAnswer with the letter of the correct option only."}]


def math_messages(text: str) -> list[dict]:
    return [{"role": "user", "content":
             "Solve the following math problem. Reason step by step, then give the final answer "
             f"on the last line in the form 'Answer: <number>'.\n\nProblem: {text}"}]


def option_distribution(top_logprobs: list[dict], n_options: int) -> dict:
    """Renormalised probability over the valid option letters, from the first token's top-k."""
    best = {}
    for t in top_logprobs:
        letter = t["token"].strip().rstrip(".").upper()
        if len(letter) == 1 and letter in LETTERS[:n_options]:
            best[letter] = max(best.get(letter, -math.inf), t["logprob"])
    if not best:
        return {}
    z = sum(math.exp(v) for v in best.values())
    return {k: math.exp(v) / z for k, v in best.items()}


def chat(server_url: str, gpu: Gpu, messages: list[dict], max_tokens: int, seed: int,
         top_logprobs: int) -> dict:
    body = {"messages": messages, "max_tokens": max_tokens, "temperature": 0.0, "seed": seed,
            "logprobs": True, "top_logprobs": top_logprobs, "cache_prompt": False,
            "chat_template_kwargs": {"enable_thinking": False}}
    e0, t0 = gpu.energy_mj(), time.perf_counter()
    r = requests.post(f"{server_url}/v1/chat/completions", json=body, timeout=600)
    wall = time.perf_counter() - t0
    energy = gpu.energy_mj() - e0
    r.raise_for_status()
    out = r.json()
    choice = out["choices"][0]
    timings = out.get("timings", {})
    return {
        "content": choice["message"]["content"],
        "finish_reason": choice.get("finish_reason"),
        "token_logprobs": (choice.get("logprobs") or {}).get("content") or [],
        "cost": {
            "wall_s": wall,
            "ttft_s": (timings.get("prompt_ms", 0) + (timings.get("predicted_ms", 0) /
                       max(timings.get("predicted_n", 1), 1))) / 1000,
            "prompt_tokens": timings.get("prompt_n"),
            "output_tokens": timings.get("predicted_n"),
            "prompt_ms": timings.get("prompt_ms"),
            "decode_ms": timings.get("predicted_ms"),
            "decode_tok_s": timings.get("predicted_per_second"),
            "energy_j": energy / 1000,
            "vram_mb": gpu.vram_mb(),
        },
    }
