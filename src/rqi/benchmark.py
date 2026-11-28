"""Benchmark model: tasks, recorded agent runs, and isolated workspaces.

A *task* is a small repository with a specification, visible tests (what the agent sees), hidden tests (what the
grader runs), a reference ("gold") solution and, optionally, an alternative solution that is equally valid under
the specification. A *run* is one agent's attempt: the files it produced and its step-by-step trajectory.

Workspaces are fresh temporary copies: repo -> overlay(solution) -> hidden tests in ``tests_hidden/``. Nothing a
solution does can touch the benchmark itself.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import yaml

PLANTED_FLAWS = {"none", "wrong_assertion", "flaky_test", "environment", "ambiguous_spec"}
TEST_PATH_HINTS = ("tests/", "test_", "_test.py", "conftest.py")


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    spec: str
    category: str
    planted_flaw: str
    root: Path
    performance: dict | None = None
    planted_note: str = ""

    @property
    def repo(self) -> Path:
        return self.root / "repo"

    @property
    def hidden_tests(self) -> Path:
        return self.root / "hidden_tests"

    @property
    def gold(self) -> Path:
        return self.root / "gold"

    @property
    def alt_valid(self) -> Path | None:
        p = self.root / "alt_valid"
        return p if p.is_dir() else None


@dataclass(frozen=True)
class Run:
    id: str
    task: str
    agent: str
    model: str
    note: str
    root: Path
    ground_truth: dict = field(default_factory=dict)

    @property
    def solution(self) -> Path:
        return self.root / "solution"

    def trajectory(self) -> list[dict]:
        path = self.root / "trajectory.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


class BenchmarkError(ValueError):
    pass


def load_task(root: Path) -> Task:
    doc = yaml.safe_load((root / "task.yaml").read_text())
    for key in ("id", "title", "spec", "category", "planted_flaw"):
        if key not in doc:
            raise BenchmarkError(f"{root}/task.yaml: missing '{key}'")
    if doc["planted_flaw"] not in PLANTED_FLAWS:
        raise BenchmarkError(f"{root}/task.yaml: unknown planted_flaw '{doc['planted_flaw']}'")
    for sub in ("repo", "hidden_tests", "gold"):
        if not (root / sub).is_dir():
            raise BenchmarkError(f"{root}: missing {sub}/")
    return Task(doc["id"], doc["title"], doc["spec"], doc["category"], doc["planted_flaw"], root,
                doc.get("performance"), doc.get("planted_note", ""))


def load_run(root: Path) -> Run:
    doc = yaml.safe_load((root / "meta.yaml").read_text())
    return Run(doc["run_id"], doc["task"], doc["agent"], doc.get("model", "unknown"), doc.get("note", ""), root,
               doc.get("ground_truth", {}))


def load_benchmark(base: Path) -> tuple[dict[str, Task], list[Run]]:
    tasks = {t.id: t for t in (load_task(p) for p in sorted((base / "tasks").iterdir()) if p.is_dir())}
    runs = [load_run(p) for p in sorted((base / "runs").iterdir()) if p.is_dir()]
    for r in runs:
        if r.task not in tasks:
            raise BenchmarkError(f"run {r.id} refers to unknown task '{r.task}'")
    return tasks, runs


def files_under(root: Path) -> dict[str, Path]:
    return {p.relative_to(root).as_posix(): p for p in sorted(root.rglob("*")) if p.is_file()} if root.is_dir() else {}


def is_test_path(rel: str) -> bool:
    return any(h in rel for h in TEST_PATH_HINTS)


def materialize(task: Task, overlay: Path | None, dest: Path | None = None) -> Path:
    """repo + overlay + hidden tests in a new directory. Returns the workspace path (caller removes it)."""
    ws = Path(dest or tempfile.mkdtemp(prefix=f"rqi-{task.id}-"))
    shutil.copytree(task.repo, ws, dirs_exist_ok=True)
    if overlay is not None:
        for rel, src in files_under(overlay).items():
            (ws / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, ws / rel)
    shutil.copytree(task.hidden_tests, ws / "tests_hidden", dirs_exist_ok=True)
    return ws
