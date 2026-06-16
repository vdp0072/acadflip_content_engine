from __future__ import annotations

import json
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from typing import Any

from .models import JobRecord, StageCheckpoint


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest(value: Any) -> str:
    return sha256(canonical_json(value).encode("utf-8")).hexdigest()


class FileCheckpointStore:
    def __init__(self, root_dir: str | Path) -> None:
        self.root_dir = Path(root_dir)
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def _job_dir(self, job_id: str) -> Path:
        path = self.root_dir / job_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def save_stage(self, checkpoint: StageCheckpoint) -> None:
        path = self._job_dir(checkpoint.job_id) / f"{checkpoint.stage_name}.json"
        path.write_text(canonical_json(checkpoint.to_dict()), encoding="utf-8")

    def load_stage(self, job_id: str, stage_name: str) -> StageCheckpoint | None:
        path = self._job_dir(job_id) / f"{stage_name}.json"
        if not path.exists():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        from .models import StageMetrics

        metrics_payload = payload["metrics"]
        metrics = StageMetrics(**metrics_payload)
        return StageCheckpoint(
            stage_name=payload["stage_name"],
            job_id=payload["job_id"],
            input_hash=payload["input_hash"],
            output_hash=payload["output_hash"],
            payload=payload["payload"],
            raw_payload=payload["raw_payload"],
            metrics=metrics,
            validator_issues=list(payload.get("validator_issues", [])),
            repaired=bool(payload.get("repaired", False)),
            model_name=payload["model_name"],
            dependency_hashes=dict(payload.get("dependency_hashes", {})),
            created_at=payload["created_at"],
            schema_version=payload.get("schema_version", "1.0"),
        )

    def save_job(self, job: JobRecord) -> None:
        path = self._job_dir(job.job_id) / "job.json"
        path.write_text(canonical_json(job.to_dict()), encoding="utf-8")

    def load_job(self, job_id: str) -> JobRecord | None:
        path = self._job_dir(job_id) / "job.json"
        if not path.exists():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        return JobRecord(**payload)

    def list_stages(self, job_id: str) -> list[str]:
        job_dir = self._job_dir(job_id)
        return sorted(
            path.stem for path in job_dir.glob("*.json") if path.name != "job.json"
        )

