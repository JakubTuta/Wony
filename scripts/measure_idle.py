"""
What a running Wony costs while nobody is talking to it.

    python scripts/measure_idle.py                    # ten minutes
    python scripts/measure_idle.py --minutes 2 --label "wake word on"

It watches the running Wony and everything it started (MCP servers, the browser),
so run it before and after a change, in the same state: text only, wake word on,
dashboard open, or an hour after a voice chat (on the panel: just started, screen
asleep, or an hour after a chat). The touch panel is a process of its own: give
its pid with --pid (`pgrep -o labwc`) to measure that. Needs psutil
(requirements/system.txt). CPU is in percent of one core. Network is the whole
computer's, so keep the rest of it quiet while measuring.
"""

import argparse
import glob
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import psutil  # noqa: E402

from helpers.system import instance  # noqa: E402

_SAMPLE_SECONDS = 5.0
_MB = 1024 * 1024


def _tree(pid: int) -> list:
    try:
        root = psutil.Process(pid)
        return [root] + root.children(recursive=True)
    except psutil.NoSuchProcess:
        return []


def _switches(process: "psutil.Process", proc: str = "/proc") -> dict:
    """{thread id: context switches so far}. Linux counts them per thread and
    psutil reads only the main one's; elsewhere its figure is the whole process,
    given here as one entry."""
    counts = {}
    for path in glob.glob(os.path.join(proc, str(process.pid), "task", "*", "status")):
        try:
            with open(path, encoding="utf-8", errors="replace") as status:
                counts[os.path.basename(os.path.dirname(path))] = sum(
                    int(line.split()[1]) for line in status if "ctxt_switches:" in line
                )
        except OSError:
            continue  # the thread ended while being read
    if counts:
        return counts
    switches = process.num_ctx_switches()
    return {"": switches.voluntary + switches.involuntary}


def _reading(process: "psutil.Process") -> tuple:
    """(cpu seconds, switches per thread, resident bytes, private bytes, threads)."""
    with process.oneshot():
        times = process.cpu_times()
        return (
            times.user + times.system,
            _switches(process),
            process.memory_info().rss,
            # RAM only this process holds, what closing Wony would free. Not
            # "private bytes", which counts space merely set aside.
            process.memory_full_info().uss,
            process.num_threads(),
        )


def measure(pid: int, seconds: float) -> dict:
    last: dict = {}
    cpu = switches = 0.0
    memory, private, threads, processes = [], [], [], []
    network = psutil.net_io_counters()
    started = time.monotonic()

    while True:
        readings = {}
        for process in _tree(pid):
            try:
                readings[process.pid] = _reading(process)
            except psutil.Error:
                continue
        if not readings:
            raise SystemExit("Wony stopped while it was being measured.")
        for key, reading in readings.items():
            if key in last:
                cpu += reading[0] - last[key][0]
                before = last[key][1]
                switches += sum(n - before[tid] for tid, n in reading[1].items() if tid in before)
        last = readings
        memory.append(sum(r[2] for r in readings.values()))
        private.append(sum(r[3] for r in readings.values()))
        threads.append(sum(r[4] for r in readings.values()))
        processes.append(len(readings))

        left = seconds - (time.monotonic() - started)
        if left <= 0:
            break
        time.sleep(min(_SAMPLE_SECONDS, left))

    elapsed = time.monotonic() - started
    after = psutil.net_io_counters()
    return {
        "CPU (% of one core)": f"{100 * cpu / elapsed:.2f}",
        "thread switches / s": f"{switches / elapsed:.0f}",
        "memory, resident (MB)": f"{sum(memory) / len(memory) / _MB:.0f}",
        "memory, its own (MB)": f"{sum(private) / len(private) / _MB:.0f}",
        "threads": f"{max(threads)}",
        "processes": f"{max(processes)}",
        "network, whole PC (KB/min)": f"{(after.bytes_sent + after.bytes_recv - network.bytes_sent - network.bytes_recv) / 1024 / elapsed * 60:.0f}",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure what an idle Wony uses.")
    parser.add_argument("--minutes", type=float, default=10.0)
    parser.add_argument("--pid", type=int, help="default: the Wony running from this folder")
    parser.add_argument("--label", default="", help="the state being measured")
    args = parser.parse_args()

    pid = args.pid or instance.holder_pid()
    if not pid or not psutil.pid_exists(pid):
        raise SystemExit("Wony is not running. Start it, or give --pid.")

    print(f"Measuring process {pid} for {args.minutes:g} minutes…")
    result = measure(pid, args.minutes * 60)
    print(f"\n{args.label or 'Idle'}")
    for name, value in result.items():
        print(f"  {name:<28}{value:>8}")


if __name__ == "__main__":
    main()
