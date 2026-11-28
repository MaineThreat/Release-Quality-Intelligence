"""First-look analysis of an unfamiliar repository: what is here, how is it tested, how does it run?

Static and read-only (nothing is executed). Produces an inventory a reviewer would otherwise build by hand:
languages, source vs test files, test function counts, untested modules, CI configuration, dependency manifests,
and Dockerfile findings (unpinned bases, root user, remote ADD, unpinned installs, missing healthcheck).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".pytest_cache", ".ruff_cache"}
LANG = {".py": "Python", ".js": "JavaScript", ".mjs": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript",
        ".go": "Go", ".java": "Java", ".rs": "Rust", ".sql": "SQL", ".sh": "Shell", ".yml": "YAML", ".yaml": "YAML",
        ".toml": "TOML", ".tf": "Terraform", ".md": "Markdown", ".html": "HTML", ".css": "CSS"}
TEST_FN = re.compile(r"^\s*(async\s+)?def\s+test_\w+|^\s*(test|it)\(\s*[\"']", re.M)
CI_FILES = (".github/workflows", ".gitlab-ci.yml", "Jenkinsfile", "azure-pipelines.yml", ".circleci")
MANIFESTS = ("pyproject.toml", "requirements.txt", "package.json", "go.mod", "Cargo.toml", "pom.xml", "Pipfile")


@dataclass
class DockerFinding:
    file: str
    line: int
    rule: str
    detail: str


@dataclass
class RepoReport:
    root: str
    languages: dict[str, int] = field(default_factory=dict)
    source_files: int = 0
    test_files: int = 0
    test_functions: int = 0
    untested_modules: list[str] = field(default_factory=list)
    ci: list[str] = field(default_factory=list)
    manifests: list[str] = field(default_factory=list)
    dockerfiles: list[str] = field(default_factory=list)
    docker_findings: list[DockerFinding] = field(default_factory=list)


def _walk(root: Path):
    for p in root.rglob("*"):
        if p.is_file() and not (set(p.relative_to(root).parts) & SKIP_DIRS):
            yield p


def _is_test(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return (name.startswith("test_") or name.endswith(("_test.py", ".test.js", ".test.mjs", ".spec.ts", ".test.ts"))
            or "/tests/" in f"/{rel}" or name == "conftest.py")


def lint_dockerfile(path: Path, rel: str) -> list[DockerFinding]:
    out, has_user, has_health = [], False, False
    lines = path.read_text(errors="replace").splitlines()
    for i, raw in enumerate(lines, 1):
        line = raw.strip()
        up = line.upper()
        if up.startswith("FROM "):
            image = line.split()[1]
            unpinned = ":" not in image.split("/")[-1] or image.endswith(":latest")
            if "$" not in image and unpinned and "@sha256" not in image:
                out.append(DockerFinding(rel, i, "unpinned_base", f"base image '{image}' is not pinned to a version"))
        elif up.startswith("USER "):
            has_user = line.split()[1] not in ("root", "0")
        elif up.startswith("HEALTHCHECK"):
            has_health = True
        elif up.startswith("ADD ") and re.search(r"https?://", line):
            out.append(DockerFinding(rel, i, "remote_add", "ADD from a URL: no checksum, prefer a verified download"))
        pinned = re.search(r"==|-r |--requirement|\.\[|-e \.|\s\.\s*$", line)
        if "pip install" in line and not pinned and "--upgrade pip" not in line:
            out.append(DockerFinding(rel, i, "unpinned_install", "pip install without version pins"))
        if "apt-get install" in line and "--no-install-recommends" not in line:
            out.append(DockerFinding(rel, i, "apt_recommends", "apt-get install without --no-install-recommends"))
    if not has_user:
        out.append(DockerFinding(rel, len(lines), "runs_as_root", "no non-root USER: the container runs as root"))
    if not has_health:
        out.append(DockerFinding(rel, len(lines), "no_healthcheck", "no HEALTHCHECK instruction"))
    return out


def analyze(root: Path) -> RepoReport:
    root = root.resolve()
    rep = RepoReport(str(root))
    langs: Counter = Counter()
    sources, tested_names = [], set()
    for p in _walk(root):
        rel = p.relative_to(root).as_posix()
        if p.suffix in LANG:
            langs[LANG[p.suffix]] += 1
        if p.name == "Dockerfile" or p.name.endswith(".Dockerfile"):
            rep.dockerfiles.append(rel)
            rep.docker_findings += lint_dockerfile(p, rel)
        if p.name in MANIFESTS:
            rep.manifests.append(rel)
        if any(rel.startswith(c) or rel == c for c in CI_FILES):
            rep.ci.append(rel)
        if p.suffix in (".py", ".js", ".mjs", ".ts"):
            if _is_test(rel):
                rep.test_files += 1
                text = p.read_text(errors="replace")
                rep.test_functions += len(TEST_FN.findall(text))
                tested_names |= set(re.findall(r"(?:from|import)\s+([\w.]+)", text))
                tested_names |= set(re.findall(r"from ['\"]\.*/?([\w/.-]+)['\"]", text))
            else:
                rep.source_files += 1
                sources.append(p)
    rep.languages = dict(langs.most_common())
    imported = {n.split(".")[-1] for n in tested_names} | {n.split("/")[-1].split(".")[0] for n in tested_names}
    rep.untested_modules = sorted(p.relative_to(root).as_posix() for p in sources
                                  if p.suffix == ".py" and p.stem not in imported and p.stem != "__init__")[:50]
    return rep


def to_markdown(rep: RepoReport) -> str:
    lines = [f"# Repository analysis: `{Path(rep.root).name}`", "",
             f"- Languages (files): {', '.join(f'{k} {v}' for k, v in rep.languages.items()) or 'none'}",
             f"- Source files: {rep.source_files} · test files: {rep.test_files} · test functions: {rep.test_functions}",
             f"- CI: {', '.join(rep.ci) or 'none found'}",
             f"- Dependency manifests: {', '.join(rep.manifests) or 'none found'}",
             f"- Dockerfiles: {', '.join(rep.dockerfiles) or 'none'}", ""]
    if rep.untested_modules:
        lines += ["## Modules no test imports (candidates for coverage)", ""]
        lines += [f"- `{m}`" for m in rep.untested_modules] + [""]
    if rep.docker_findings:
        lines += ["## Dockerfile findings", "", "| File | Line | Rule | Detail |", "|---|---|---|---|"]
        lines += [f"| `{f.file}` | {f.line} | {f.rule} | {f.detail} |" for f in rep.docker_findings]
    return "\n".join(lines) + "\n"
