from pathlib import Path
import json
import sys
import threading

import pytest

pytest.importorskip("pynvml")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research" / "scripts"))
from memory_guard import MemoryGuard, MemoryPressure
from run_benchmark import benchmark_lock, checkpoint


@pytest.mark.parametrize("second", [(92, 100, 10, 100), (40, 100, 96, 100)])
def test_runtime_pressure_aborts_and_logs(tmp_path, second):
    readings = iter([(60, 100, 40, 100), second, (60, 100, 40, 100)])
    aborted = threading.Event()
    path = tmp_path / "memory.csv"
    with MemoryGuard(path, "test", aborted.set, lambda: next(readings)) as guard:
        assert aborted.wait(2)
        with pytest.raises(MemoryPressure, match="tripped"):
            guard.check()
    events = path.read_text().splitlines()
    assert events[-2].endswith((",stop", ",ceiling"))
    assert events[-1].endswith(",sample")


def test_startup_denied_on_unsafe_baseline(tmp_path):
    with pytest.raises(MemoryPressure):
        with MemoryGuard(tmp_path / "memory.csv", "test", lambda: None, lambda: (0, 100, 92, 100)):
            pytest.fail("startup reached the guarded operation")


def test_preflight_accounts_for_loading_spike(tmp_path):
    model = tmp_path / "test.gguf"
    model.write_bytes(b"dummy")
    gib = 2**30
    with MemoryGuard(tmp_path / "memory.csv", "test", lambda: None,
                     lambda: (13 * gib, 32 * gib, 2 * gib, 16 * gib)) as guard:
        with pytest.raises(MemoryPressure, match="launch headroom"):
            guard.preflight("qwen3-14b", model)


def test_checkpoint_recovers_torn_tail_and_preserves_rows(tmp_path):
    file = tmp_path / "results.jsonl"
    case = {"id": "one", "dataset": "sample", "lang": "vi", "label": "B"}
    complete = (json.dumps(dict(case, model="model")) + "\n").encode()
    incomplete = b'{"id":"two","lang":'
    file.write_bytes(complete + incomplete)
    assert checkpoint(file, "model", [case]) == {"one"}
    assert file.read_bytes() == complete
    assert next(tmp_path.glob("*.partial-*")).read_bytes() == incomplete
    assert checkpoint(file, "model", [case]) == {"one"}


def test_checkpoint_rejects_duplicates(tmp_path):
    file = tmp_path / "results.jsonl"
    case = {"id": "one", "dataset": "sample", "lang": "vi", "label": "B"}
    row = (json.dumps(dict(case, model="model")) + "\n").encode()
    file.write_bytes(row * 2)
    with pytest.raises(ValueError, match="checkpoint"):
        checkpoint(file, "model", [case])
    assert file.read_bytes() == row * 2


def test_benchmark_lock_rejects_second_writer(monkeypatch, tmp_path):
    import run_benchmark

    monkeypatch.setattr(run_benchmark, "ROOT", tmp_path)
    with benchmark_lock(), pytest.raises(SystemExit, match="holds the lock"), benchmark_lock():
        pytest.fail("a second writer acquired the lock")
    with benchmark_lock():
        pass
