"""Run every model on every case once and record correctness plus measured cost per item.

Usage:
  python research/scripts/run_benchmark.py --models qwen3-1.7b qwen3-14b [--pilot 100] [--out DIR]

Results append to <out>/<model>.jsonl (resumable: ids already present are skipped).
"""
import argparse
import hashlib
import json
import platform
import random
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from memory_guard import MemoryGuard, MemoryPressure

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repo root, so no PYTHONPATH is needed
from veracia.core.dataset import load_dataset
from veracia.core.runner import Runner
from veracia.plugins.slm_routing.client import (Gpu, LlamaServer, chat, math_messages, mcq_messages,
                                                option_distribution)
from veracia.plugins.slm_routing.metrics import SLMRoutingPlugin

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = ["id", "group", "dataset", "lang", "input", "label", "features"]


def load_cases(cfg, pilot: int | None):
    cases = [c for d in cfg["datasets"] for c in load_dataset(str(ROOT / "data" / f"{d}.jsonl"), REQUIRED)]
    rng = random.Random(cfg["seed"])
    if pilot:  # stratified pilot: equal share per dataset
        per = pilot // len(cfg["datasets"])
        cases = [c for d in cfg["datasets"] for c in rng.sample([x for x in cases if x["dataset"] == d], per)]
    rng.shuffle(cases)  # interleave datasets/languages so thermal drift is not confounded with them
    return cases


def make_predict(cfg, server_url, gpu):
    def predict(inp):
        if inp["kind"] == "mcq":
            out = chat(server_url, gpu, mcq_messages(inp["text"], inp["options"]),
                       cfg["mcq"]["max_tokens"], cfg["seed"], cfg["mcq"]["top_logprobs"])
            first = out["token_logprobs"][0]["top_logprobs"] if out["token_logprobs"] else []
            out["option_probs"] = option_distribution(first, len(inp["options"]))
        else:
            out = chat(server_url, gpu, math_messages(inp["text"]),
                       cfg["math"]["max_tokens"], cfg["seed"], cfg["math"]["top_logprobs"])
        return out
    return predict


def code_hash():
    """SHA-256 over the code that produces results, since runs may happen before a commit."""
    h = hashlib.sha256()
    for p in sorted([*(ROOT.parent / "veracia").rglob("*.py"), Path(__file__), ROOT / "configs" / "run.json"]):
        h.update(p.read_bytes())
    return h.hexdigest()


def idle_watts(gpu, seconds):
    e0 = gpu.energy_mj()
    time.sleep(seconds)
    return (gpu.energy_mj() - e0) / 1000 / seconds


@contextmanager
def benchmark_lock():
    """Serialize benchmark writers, including repeats that use the same GPU."""
    path = ROOT / "results" / ".benchmark.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as f:
        f.seek(0)
        try:
            if platform.system() == "Windows":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise SystemExit("Another research benchmark holds the lock") from exc
        yield


def checkpoint(out_path, name, cases):
    """Read IDs incrementally and preserve any interrupted final write in a sidecar."""
    done = set()
    if not out_path.exists():
        return done
    expected = {c["id"]: c for c in cases}
    with out_path.open("r+b") as f:
        while line := f.readline():
            start = f.tell() - len(line)
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except (UnicodeDecodeError, json.JSONDecodeError):
                if line.endswith(b"\n"):
                    raise
                digest = hashlib.sha256(line).hexdigest()
                out_path.with_name(f"{out_path.name}.partial-{digest}").write_bytes(line)
                f.seek(start)
                f.truncate()
                print(f"[{name}] retained an interrupted final write in a sidecar", flush=True)
                break
            row_id = row["id"]
            case = expected.get(row_id)
            if (row_id in done or case is None or row["model"] != name or
                    any(row[k] != case[k] for k in ("dataset", "lang", "label"))):
                raise ValueError(f"Invalid checkpoint row in {out_path}: {row_id}")
            done.add(row_id)
            if not line.endswith(b"\n"):
                f.write(b"\n")
    return done


def save_session(path, meta):
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(meta) + "\n")


def run_model(cfg, name, cases, out_dir: Path):
    out_path = out_dir / f"{name}.jsonl"
    done = checkpoint(out_path, name, cases)
    todo = [c for c in cases if c["id"] not in done]
    print(f"[{name}] {len(done)} done, {len(todo)} to run", flush=True)
    if not todo:
        return

    gpu, spec = Gpu(), cfg["models"][name]
    meta = {"model": name, **spec, "gpu": gpu.info(), "host": platform.processor(),
            "started": datetime.now(timezone.utc).isoformat(),
            "git_commit": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                                         cwd=ROOT.parent).stdout.strip(),
            "code_sha256": code_hash(), "rows_before": len(done),
            "memory_guard_sha256": hashlib.sha256(Path(__file__).with_name("memory_guard.py").read_bytes()).hexdigest()}
    server = LlamaServer(cfg["llama_server"], spec["path"], cfg["port"], cfg["ctx"])
    meta_path = out_dir / f"{name}.meta.jsonl"  # one line per (resumed) session

    rows_written = 0
    status = "interrupted"
    try:
        with MemoryGuard(out_dir / "memory.csv", name, server.interrupt) as guard, ExitStack() as cleanup_stack:
            meta["idle_w_before"] = idle_watts(gpu, cfg["idle_baseline_s"])
            meta["vram_mb_before_load"] = gpu.vram_mb()
            meta["estimated_load_peak"] = guard.preflight(name, spec["path"])
            cleanup_stack.callback(server.close)
            t0 = time.perf_counter()
            try:
                server.start(guard.check)
                meta["load_s"], meta["vram_mb_after_load"], meta["server_cmd"] = (
                    time.perf_counter() - t0, gpu.vram_mb(), server.cmd)
                predict = make_predict(cfg, server.url, gpu)
                for c in cases[: cfg["warmup_requests"]]:  # discarded
                    guard.check()
                    predict(c["input"])
                runner = Runner(predict_fn=predict, metric_plugin=SLMRoutingPlugin())
                with out_path.open("a", encoding="utf-8") as f:
                    for i, case in enumerate(todo, 1):
                        guard.check()
                        r = runner.run([case])[0]
                        guard.check()
                        if server.proc.poll() is not None:
                            raise RuntimeError(f"llama-server exited while processing {case['id']}")
                        rec = {"id": case["id"], "model": name, "dataset": case["dataset"], "lang": case["lang"],
                               "label": case["label"], "pred": r.actual, "confidence": r.confidence, **r.metadata}
                        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        f.flush()
                        rows_written = i
                        if i % 500 == 0:
                            print(f"[{name}] {i}/{len(todo)}", flush=True)
            except Exception:
                guard.check()  # report a watchdog trip instead of the resulting connection error
                raise
        guard.check()
        status = "completed"
    except MemoryPressure as exc:
        status = "blocked" if server.proc is None else status
        meta["memory_stop"] = str(exc)
        raise
    finally:
        meta.update(finished=datetime.now(timezone.utc).isoformat(), status=status, rows_written=rows_written)
        save_session(meta_path, meta)


def require_idle_gpu(cfg):
    """Refuse to start timed runs while another workload (a game, LM Studio...) is on the GPU."""
    gpu = Gpu()
    watts, vram = idle_watts(gpu, cfg["idle_baseline_s"]), gpu.vram_mb()
    print(f"GPU before run: {watts:.0f} W, {vram:.0f} MB used", flush=True)
    if watts > cfg["idle_max_w"] or vram > cfg["idle_max_vram_mb"]:
        raise SystemExit(f"GPU is busy (limits {cfg['idle_max_w']} W / {cfg['idle_max_vram_mb']} MB). "
                         "Close games, LM Studio and other GPU apps, or pass --force.")


def keep_awake():
    if platform.system() == "Windows":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)  # CONTINUOUS | SYSTEM_REQUIRED


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "configs" / "run.json"))
    ap.add_argument("--models", nargs="+")
    ap.add_argument("--pilot", type=int)
    ap.add_argument("--out", default=str(ROOT / "results" / "raw"))
    ap.add_argument("--force", action="store_true", help="skip the idle-GPU check")
    args = ap.parse_args()
    cfg = json.loads(Path(args.config).read_text())
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    with benchmark_lock():
        keep_awake()
        cases = load_cases(cfg, args.pilot)
        for name in args.models or cfg["run_order"]:
            if not args.force:
                require_idle_gpu(cfg)  # another workload may have started since the previous model
            try:
                run_model(cfg, name, cases, out_dir)
            except MemoryPressure as exc:
                print(f"[{name}] {exc}. Checkpoint retained at {out_dir}.", file=sys.stderr, flush=True)
                raise SystemExit(75) from exc


if __name__ == "__main__":
    main()
