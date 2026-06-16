from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .storage import PostgresArtifactStore, PostgresCheckpointStore, PostgresJobRegistry, init_postgres_schema


def import_files_to_postgres(database_url: str, checkpoint_root: str, output_root: str) -> dict[str, int]:
    init_postgres_schema(database_url)
    registry = PostgresJobRegistry(database_url)
    checkpoints = PostgresCheckpointStore(database_url)
    artifacts = PostgresArtifactStore(database_url)

    imported_jobs = 0
    imported_checkpoints = 0
    imported_artifacts = 0

    checkpoint_path = Path(checkpoint_root)
    job_registry_dir = checkpoint_path / "jobs"
    if job_registry_dir.exists():
        for path in sorted(job_registry_dir.glob("*.json")):
            payload = _read_json(path)
            job_id = str(payload.get("job_id") or path.stem)
            registry.update(job_id, payload)
            imported_jobs += 1

    for job_dir in sorted(path for path in checkpoint_path.iterdir() if path.is_dir() and path.name != "jobs"):
        job_path = job_dir / "job.json"
        if job_path.exists():
            job_payload = _read_json(job_path)
            job_id = str(job_payload.get("job_id") or job_dir.name)
            registry.update(
                job_id,
                {
                    "job_id": job_id,
                    "state": job_payload.get("state", "completed"),
                    "result": job_payload.get("result"),
                    "error": job_payload.get("error"),
                    "current_stage": job_payload.get("current_stage"),
                    "completed_stages": job_payload.get("completed_stages", []),
                    "request_hash": job_payload.get("request_hash"),
                    "stage_hashes": job_payload.get("stage_hashes", {}),
                },
            )
            imported_jobs += 1
        for stage_path in sorted(job_dir.glob("*.json")):
            if stage_path.name == "job.json":
                continue
            from .checkpoints import FileCheckpointStore

            checkpoint = FileCheckpointStore(checkpoint_path).load_stage(job_dir.name, stage_path.stem)
            if checkpoint is not None:
                if registry.get(checkpoint.job_id) is None:
                    registry.update(checkpoint.job_id, {"job_id": checkpoint.job_id, "state": "completed"})
                checkpoints.save_stage(checkpoint)
                imported_checkpoints += 1

    output_path = Path(output_root)
    if output_path.exists():
        for artifact_dir in sorted(path for path in output_path.iterdir() if path.is_dir()):
            payloads: dict[str, tuple[str, str]] = {}
            for artifact_path in sorted(path for path in artifact_dir.iterdir() if path.is_file()):
                content_type = "application/json" if artifact_path.suffix == ".json" else "text/csv"
                payloads[artifact_path.name] = (content_type, artifact_path.read_text(encoding="utf-8"))
            if payloads:
                if registry.get(artifact_dir.name) is None:
                    registry.update(artifact_dir.name, {"job_id": artifact_dir.name, "state": "completed"})
                artifacts.save_artifacts(artifact_dir.name, payloads)
                imported_artifacts += len(payloads)

    return {
        "jobs": imported_jobs,
        "checkpoints": imported_checkpoints,
        "artifacts": imported_artifacts,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Import file-backed AcadFlip data into Postgres.")
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--checkpoint-root", default=".acadflip_checkpoints")
    parser.add_argument("--output-root", default="output")
    args = parser.parse_args()
    result = import_files_to_postgres(args.database_url, args.checkpoint_root, args.output_root)
    print(json.dumps(result, sort_keys=True))


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, dict) else {}


if __name__ == "__main__":
    main()
