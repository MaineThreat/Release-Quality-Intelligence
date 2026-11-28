"""Execute a task's hidden tests in a workspace, several times, and capture *what happened and where*.

Two executors with the same contract:

* ``LocalExecutor``  - a subprocess with a clean environment (fast; used by the unit tests).
* ``DockerExecutor`` - a hardened container: no network, read-only root filesystem and workspace, non-root user,
  memory/CPU/PID limits. Reproducible across machines; used in CI.

Each attempt fixes ``PYTHONHASHSEED`` to its attempt number, so hash-order-dependent (flaky) tests are exposed
*deterministically*: the same benchmark gives the same verdicts on every machine.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET  # nosec B405 - parses pytest's own JUnit output from a sandboxed run
from dataclasses import dataclass, field
from pathlib import Path

ATTEMPTS = 5
# bandit B108: this is the container's own private tmpfs mount point, not a path on the host.
CONTAINER_TMPFS = "/tmp:rw,noexec,nosuid"  # nosec B108
TIMEOUT_S = 60
_FRAME = re.compile(r"^(?P<path>[\w./-]+\.py):(?P<line>\d+): (?P<exc>\w+)", re.M)
_CONFTEST = re.compile(r"ImportError while loading conftest '(?P<path>[^']+)'")
_MISSING = re.compile(r"ModuleNotFoundError: No module named '(?P<mod>[\w.]+)'")


@dataclass
class TestOutcome:
    test_id: str
    status: str            # passed | failed | error | skipped
    message: str = ""
    location: str = ""     # file:line of the innermost frame inside the workspace


@dataclass
class Attempt:
    seed: int
    returncode: int
    duration_s: float
    phase: str             # "tests" when tests ran; "startup" when pytest could not even collect
    outcomes: dict[str, TestOutcome] = field(default_factory=dict)
    startup_error: str = ""
    error_location: str = ""
    missing_module: str = ""
    output_tail: str = ""

    @property
    def failed(self) -> set[str]:
        return {t for t, o in self.outcomes.items() if o.status in ("failed", "error")}

    @property
    def passed(self) -> bool:
        return self.phase == "tests" and self.returncode == 0 and not self.failed


def _innermost_frame(text: str) -> str:
    frames = [f"{m['path']}:{m['line']}" for m in _FRAME.finditer(text or "")]
    return frames[-1] if frames else ""


def parse_junit(path: Path) -> dict[str, TestOutcome]:
    root = ET.parse(path).getroot()  # nosec B314 - see module import
    out: dict[str, TestOutcome] = {}
    for tc in root.iter("testcase"):
        tid = f"{tc.get('classname', '')}::{tc.get('name', '')}".strip(":")
        status, msg, loc = "passed", "", ""
        for kind in ("failure", "error", "skipped"):
            el = tc.find(kind)
            if el is not None:
                status = {"failure": "failed", "error": "error", "skipped": "skipped"}[kind]
                msg = (el.get("message") or "")[:400]
                loc = _innermost_frame(el.text or "")
                break
        out[tid] = TestOutcome(tid, status, msg, loc)
    return out


def _interpret(seed: int, rc: int, duration: float, junit: Path, output: str) -> Attempt:
    tail = output[-2000:]
    if junit.exists() and junit.stat().st_size:
        outcomes = parse_junit(junit)
        collection = [o for o in outcomes.values() if o.status == "error" and not o.test_id.count("::")]
        if outcomes and not collection:
            return Attempt(seed, rc, duration, "tests", outcomes, output_tail=tail)
    conf = _CONFTEST.search(output)
    miss = _MISSING.search(output)
    loc = conf["path"].split("/work/")[-1] if conf else _innermost_frame(output)
    return Attempt(seed, rc, duration, "startup",
                   startup_error=("conftest failed to import" if conf else "collection or startup failure"),
                   error_location=os.path.basename(loc) if conf else loc,
                   missing_module=miss["mod"] if miss else "", output_tail=tail)


class LocalExecutor:
    name = "local"

    def run(self, workspace: Path, attempts: int = ATTEMPTS) -> list[Attempt]:
        out = []
        for seed in range(attempts):
            with tempfile.TemporaryDirectory(prefix="rqi-out-") as od:
                junit = Path(od) / "junit.xml"
                env = {"PATH": os.environ.get("PATH", ""), "PYTHONHASHSEED": str(seed),
                       "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(workspace)}
                t0 = time.perf_counter()
                try:
                    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",  # nosec B603
                                        f"--junitxml={junit}", "tests_hidden"], cwd=workspace, env=env,
                                       capture_output=True, text=True, timeout=TIMEOUT_S)
                    rc, output = p.returncode, p.stdout + p.stderr
                except subprocess.TimeoutExpired as e:
                    rc, output = 124, f"TIMEOUT after {TIMEOUT_S}s\n{e.stdout or ''}"
                out.append(_interpret(seed, rc, time.perf_counter() - t0, junit, output))
        return out


class DockerExecutor:
    """Hardened, network-less container per attempt. ``image`` is built once from benchmark/env/Dockerfile."""

    name = "docker"

    def __init__(self, image: str = "rqi-bench-env:latest"):
        self.image = image
        if shutil.which("docker") is None:
            raise RuntimeError("docker is not available")

    def run(self, workspace: Path, attempts: int = ATTEMPTS) -> list[Attempt]:
        out = []
        for seed in range(attempts):
            od = Path(tempfile.mkdtemp(prefix="rqi-out-"))  # mode 0700
            # Never root inside the container, never a world-writable directory outside it: run as the invoking
            # user, or - when invoked as root - as the image's unprivileged user, owning only this output directory.
            uid, gid = os.getuid(), os.getgid()
            if uid == 0:
                uid = gid = 10001
                os.chown(od, uid, gid)
            cmd = ["docker", "run", "--rm", "--network", "none", "--read-only", "--tmpfs", CONTAINER_TMPFS,
                   "--memory", "512m", "--cpus", "1", "--pids-limit", "256", "--user", f"{uid}:{gid}",
                   "--security-opt", "no-new-privileges", "--cap-drop", "ALL",
                   "-e", f"PYTHONHASHSEED={seed}", "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONPATH=/work",
                   "-v", f"{workspace}:/work:ro", "-v", f"{od}:/out", "-w", "/work", self.image,
                   "python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--junitxml=/out/junit.xml",
                   "tests_hidden"]
            t0 = time.perf_counter()
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_S + 30)  # nosec B603
                rc, output = p.returncode, p.stdout + p.stderr
            except subprocess.TimeoutExpired:
                rc, output = 124, "TIMEOUT"
            out.append(_interpret(seed, rc, time.perf_counter() - t0, od / "junit.xml", output))
            shutil.rmtree(od, ignore_errors=True)
        return out


def measure(workspace: Path, call: str, input_expr: str, repeats: int = 3) -> float:
    """Best-of-N wall time (seconds) of ``module:function`` on ``input_expr``, in a separate process."""
    mod, fn = call.split(":")
    # ``input_expr`` comes from the benchmark's own task.yaml (trusted content, reviewed like code).
    code = "\n".join([
        "import sys, time",
        f"sys.path.insert(0, {str(workspace)!r})",
        f"from {mod} import {fn} as f",
        f"data = {input_expr}",
        "best = float('inf')",
        f"for _ in range({repeats}):",
        "    d = list(data); t0 = time.perf_counter(); f(d); best = min(best, time.perf_counter() - t0)",
        "print(best)",
    ])
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=TIMEOUT_S,  # nosec B603
                       env={"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"})
    if p.returncode != 0:
        raise RuntimeError(f"performance probe failed: {p.stderr[-300:]}")
    return float(p.stdout.strip())
