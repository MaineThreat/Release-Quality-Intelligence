from pathlib import Path

import pytest

from rqi.executor import LocalExecutor
from rqi.report import run_benchmark

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "benchmark"


@pytest.fixture(scope="session")
def bench_results():
    """The whole benchmark, executed once per test session (about 30 s)."""
    return run_benchmark(BENCH, LocalExecutor(), attempts=5)
