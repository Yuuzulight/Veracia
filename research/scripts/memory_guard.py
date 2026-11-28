"""Host and device memory monitoring for the Windows research workstation."""
import argparse
import csv
import ctypes
import os
import threading
import time
from contextlib import ExitStack
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path

import pynvml

TARGET = 90.0
STOP = 92.0  # reserve three percentage points before the 95% ceiling
CEILING = 95.0
INTERVAL = 0.25
MEMORY_MARGIN = 512 * 2**20
# Apply observed footprints for this ladder and reserve 10 GiB for 1.7B.
LOAD_RAM = {"qwen3-14b": int(17.26 * 2**30), "qwen3-8b": 14 * 2**30,
            "qwen3-4b": int(11.5 * 2**30), "qwen3-1.7b": 10 * 2**30}


class MemoryPressure(RuntimeError):
    """Stop the run and leave completed rows available for resume."""


class MemoryStatus(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
        (name, ctypes.c_uint64) for name in (
            "physical", "available", "pagefile", "page_available", "virtual",
            "virtual_available", "extended_available")
    ]


def memory_reader():
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        status = MemoryStatus(length=ctypes.sizeof(MemoryStatus))

        def ram():
            if not kernel.GlobalMemoryStatusEx(ctypes.byref(status)):
                raise ctypes.WinError(ctypes.get_last_error())
            return status.physical - status.available, status.physical
    else:
        def ram():
            with open("/proc/meminfo", encoding="ascii") as f:
                info = {line.split(":")[0]: int(line.split()[1]) for line in f}
            return (info["MemTotal"] - info["MemAvailable"]) * 1024, info["MemTotal"] * 1024

    handle = pynvml.nvmlDeviceGetHandleByIndex(0)

    def read():
        used, total = ram()
        vram = pynvml.nvmlDeviceGetMemoryInfo(handle)
        if not total or not vram.total:
            raise RuntimeError("Memory capacity telemetry unavailable")
        return used, total, vram.used, vram.total

    return read


class MemoryGuard:
    def __init__(self, path, label, abort, reader=None):
        self.path, self.label, self.abort = path, label, abort
        self.read = reader
        self.stop = threading.Event()
        self.failure = None
        self.lock = threading.Lock()
        self.latest = None
        self.stack = ExitStack()

    def __enter__(self):
        with ExitStack() as setup:
            if self.read is None:
                pynvml.nvmlInit()
                setup.callback(pynvml.nvmlShutdown)
                self.read = memory_reader()
            new = not self.path.exists() or not self.path.stat().st_size
            self.log = setup.enter_context(self.path.open("a", newline="", encoding="utf-8"))
            self.writer = csv.writer(self.log)
            if new:
                self.writer.writerow(["utc", "pid", "run", "ram_pct", "vram_pct", "event"])
            self.sample()
            self.check()
            self.thread = threading.Thread(target=self.monitor, name="memory-watchdog", daemon=True)
            self.thread.start()
            self.stack = setup.pop_all()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join()
        self.stack.close()

    def sample(self):
        with self.lock:
            self.latest = self.read()
            used, total, gpu_used, gpu_total = self.latest
            ram, vram = 100 * used / total, 100 * gpu_used / gpu_total
            peak = max(ram, vram)
            event = ("ceiling" if peak > CEILING else "stop" if peak >= STOP else
                     "target" if peak >= TARGET else "sample")
            self.writer.writerow([datetime.now(timezone.utc).isoformat(), os.getpid(), self.label,
                                  f"{ram:.4f}", f"{vram:.4f}", event])
            self.log.flush()
            if peak >= STOP and self.failure is None:
                self.failure = f"Memory guard tripped at {ram:.2f}% RAM / {vram:.2f}% VRAM ({event})"
            return self.latest

    def monitor(self):
        try:
            while not self.stop.wait(INTERVAL):
                self.sample()
                self.check()
        except Exception as exc:
            self.failure = str(exc) or type(exc).__name__
            print(self.failure, flush=True)
            self.abort()
            if isinstance(exc, MemoryPressure):
                # Record the release tail before any new model can load.
                for _ in range(8):
                    try:
                        used, total, gpu_used, gpu_total = self.sample()
                        if max(100 * used / total, 100 * gpu_used / gpu_total) < TARGET:
                            break
                    except Exception as read_error:
                        print(f"Could not confirm memory release: {read_error}", flush=True)
                        break
                    time.sleep(INTERVAL)

    def check(self):
        if self.failure:
            raise MemoryPressure(self.failure)

    def preflight(self, name, model_path):
        used, total, gpu_used, gpu_total = self.sample()
        self.check()
        weights = Path(model_path).stat().st_size
        # Loading can hold the mapped weights and a staging copy concurrently.
        host_budget = LOAD_RAM.get(name, 2 * weights)
        device_budget = weights + 1024 * 2**20  # context, compute and CUDA runtime reserve
        ram = 100 * (used + host_budget + MEMORY_MARGIN) / total
        vram = 100 * (gpu_used + device_budget) / gpu_total
        print(f"[{name}] estimated load peak: {ram:.2f}% RAM / {vram:.2f}% VRAM", flush=True)
        if max(ram, vram) >= TARGET:
            raise MemoryPressure(f"Insufficient launch headroom for {name} (target < {TARGET:.0f}%)")
        return {"ram_percent": ram, "vram_percent": vram}


class WindowsProcess:
    """Retain a handle to one specific process, even if its PID is later reused."""

    def __init__(self, pid):
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.OpenProcess.restype = wintypes.HANDLE
        self.kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.handle = self.kernel.OpenProcess(0x00100001, False, pid)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())

    def running(self):
        result = self.kernel.WaitForSingleObject(self.handle, 0)
        if result not in (0, 258):
            raise ctypes.WinError(ctypes.get_last_error())
        return result == 258

    def terminate(self):
        if self.running() and not self.kernel.TerminateProcess(self.handle, 75) and self.running():
            raise ctypes.WinError(ctypes.get_last_error())

    def close(self):
        self.kernel.CloseHandle(self.handle)


def main():
    parser = argparse.ArgumentParser(description="Attach memory monitoring to an existing Veracia session")
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--runner-pid", type=int, required=True)
    parser.add_argument("--server-pid", type=int, required=True)
    parser.add_argument("--wrapper-pid", type=int, required=True)
    parser.add_argument("--meta", type=Path, required=True, help="current model's pending metadata file")
    args = parser.parse_args()
    with ExitStack() as stack:
        processes = []
        for pid in (args.wrapper_pid, args.runner_pid, args.server_pid):
            process = WindowsProcess(pid)
            stack.callback(process.close)
            processes.append(process)
        _, runner, server = processes

        def abort():
            # Stop the launcher and writer first, so a lost request cannot be recorded as a result.
            for process in processes:
                process.terminate()

        try:
            with MemoryGuard(args.log, "legacy-14b", abort) as guard:
                print("Monitoring the existing Veracia benchmark", flush=True)
                while runner.running() and server.running():
                    guard.check()
                    guard.stop.wait(INTERVAL)
                # The legacy runner writes metadata after unloading, then waits 10 s before the next load.
                for _ in range(20):
                    guard.check()
                    if args.meta.exists() and args.meta.stat().st_size and not server.running():
                        break
                    guard.stop.wait(INTERVAL)
                guard.check()
                print("Legacy server exited. Stopping legacy launchers before the next model.", flush=True)
                abort()
        except BaseException:
            abort()
            raise


if __name__ == "__main__":
    main()
