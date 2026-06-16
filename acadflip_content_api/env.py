from __future__ import annotations

import os
from pathlib import Path


def load_env_file(*paths: str | Path) -> None:
    candidates = [Path(path) for path in paths] if paths else [Path.cwd() / ".env"]
    repo_root = Path(__file__).resolve().parent.parent / ".env"
    if repo_root not in candidates:
        candidates.append(repo_root)

    for candidate in candidates:
        if candidate.is_file():
            _load_single_env_file(candidate)


def _load_single_env_file(path: Path) -> None:
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        if key not in os.environ:
            os.environ[key] = value
