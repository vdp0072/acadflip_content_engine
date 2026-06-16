from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .checkpoints import canonical_json
from .models import JobRecord, StageCheckpoint, StageMetrics


def init_postgres_schema(database_url: str) -> None:
    psycopg = _psycopg()
    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    state TEXT NOT NULL,
                    request JSONB,
                    result JSONB,
                    error TEXT,
                    current_stage TEXT,
                    completed_stages JSONB NOT NULL DEFAULT '[]'::jsonb,
                    metrics_summary JSONB,
                    request_hash TEXT,
                    stage_hashes JSONB NOT NULL DEFAULT '{}'::jsonb,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS stage_checkpoints (
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                    stage_name TEXT NOT NULL,
                    input_hash TEXT NOT NULL,
                    output_hash TEXT NOT NULL,
                    payload JSONB NOT NULL,
                    raw_payload JSONB NOT NULL,
                    metrics JSONB NOT NULL,
                    validator_issues JSONB NOT NULL DEFAULT '[]'::jsonb,
                    repaired BOOLEAN NOT NULL DEFAULT false,
                    model_name TEXT NOT NULL,
                    dependency_hashes JSONB NOT NULL DEFAULT '{}'::jsonb,
                    schema_version TEXT NOT NULL DEFAULT '1.0',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    PRIMARY KEY (job_id, stage_name)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS artifacts (
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    text_content TEXT,
                    json_content JSONB,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    PRIMARY KEY (job_id, name)
                )
                """
            )
            cur.execute("CREATE INDEX IF NOT EXISTS idx_jobs_updated_at ON jobs(updated_at DESC)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_artifacts_job_id ON artifacts(job_id)")
        conn.commit()


class PostgresJobRegistry:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        init_postgres_schema(database_url)

    def create(self, job_id: str, payload: dict[str, Any]) -> None:
        self.update(job_id, payload)

    def update(self, job_id: str, payload: dict[str, Any]) -> None:
        psycopg = _psycopg()
        request = payload.get("request")
        result = payload.get("result")
        metrics_summary = None
        if isinstance(result, dict) and isinstance(result.get("metrics_summary"), dict):
            metrics_summary = result["metrics_summary"]
        state = str(payload.get("state") or "queued")
        current_stage = payload.get("current_stage") if "current_stage" in payload else None
        completed_stages = payload.get("completed_stages") if "completed_stages" in payload else None
        stage_hashes = payload.get("stage_hashes") if "stage_hashes" in payload else None
        existing = self.get(job_id)
        if existing is not None:
            if "current_stage" not in payload:
                current_stage = existing.get("current_stage")
            if completed_stages is None:
                completed_stages = existing.get("completed_stages", [])
            if stage_hashes is None:
                stage_hashes = existing.get("stage_hashes", {})
        else:
            completed_stages = completed_stages or []
            stage_hashes = stage_hashes or {}
        with psycopg.connect(self.database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO jobs (
                        job_id, state, request, result, error, current_stage,
                        completed_stages, metrics_summary, request_hash, stage_hashes, updated_at
                    )
                    VALUES (
                        %s, %s, %s::jsonb, %s::jsonb, %s, %s,
                        %s::jsonb,
                        %s::jsonb, %s,
                        %s::jsonb,
                        now()
                    )
                    ON CONFLICT (job_id) DO UPDATE SET
                        state = EXCLUDED.state,
                        request = COALESCE(EXCLUDED.request, jobs.request),
                        result = EXCLUDED.result,
                        error = EXCLUDED.error,
                        current_stage = COALESCE(EXCLUDED.current_stage, jobs.current_stage),
                        completed_stages = EXCLUDED.completed_stages,
                        metrics_summary = EXCLUDED.metrics_summary,
                        request_hash = COALESCE(EXCLUDED.request_hash, jobs.request_hash),
                        stage_hashes = EXCLUDED.stage_hashes,
                        updated_at = now()
                    """,
                    (
                        job_id,
                        state,
                        _json_dumps(request),
                        _json_dumps(result),
                        payload.get("error"),
                        current_stage,
                        _json_dumps(completed_stages),
                        _json_dumps(metrics_summary),
                        payload.get("request_hash"),
                        _json_dumps(stage_hashes),
                    ),
                )
            conn.commit()

    def get(self, job_id: str) -> dict[str, Any] | None:
        row = self._fetch_one("SELECT * FROM jobs WHERE job_id = %s", (job_id,))
        return _job_row_to_payload(row) if row else None

    def list_jobs(self) -> list[dict[str, Any]]:
        rows = self._fetch_all("SELECT * FROM jobs ORDER BY updated_at DESC, job_id DESC", ())
        return [_job_row_to_payload(row) for row in rows]

    def _fetch_one(self, query: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
        psycopg = _psycopg()
        dict_row = _dict_row()
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                cur.execute(query, params)
                return cur.fetchone()

    def _fetch_all(self, query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        psycopg = _psycopg()
        dict_row = _dict_row()
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                cur.execute(query, params)
                return list(cur.fetchall())


class PostgresCheckpointStore:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        init_postgres_schema(database_url)

    def save_stage(self, checkpoint: StageCheckpoint) -> None:
        psycopg = _psycopg()
        with psycopg.connect(self.database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO stage_checkpoints (
                        job_id, stage_name, input_hash, output_hash, payload, raw_payload,
                        metrics, validator_issues, repaired, model_name, dependency_hashes,
                        schema_version, created_at
                    )
                    VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb, %s, %s, %s::jsonb, %s, %s)
                    ON CONFLICT (job_id, stage_name) DO UPDATE SET
                        input_hash = EXCLUDED.input_hash,
                        output_hash = EXCLUDED.output_hash,
                        payload = EXCLUDED.payload,
                        raw_payload = EXCLUDED.raw_payload,
                        metrics = EXCLUDED.metrics,
                        validator_issues = EXCLUDED.validator_issues,
                        repaired = EXCLUDED.repaired,
                        model_name = EXCLUDED.model_name,
                        dependency_hashes = EXCLUDED.dependency_hashes,
                        schema_version = EXCLUDED.schema_version,
                        created_at = EXCLUDED.created_at
                    """,
                    (
                        checkpoint.job_id,
                        checkpoint.stage_name,
                        checkpoint.input_hash,
                        checkpoint.output_hash,
                        _json_dumps(checkpoint.payload),
                        _json_dumps(checkpoint.raw_payload),
                        _json_dumps(checkpoint.metrics.to_dict()),
                        _json_dumps(checkpoint.validator_issues),
                        checkpoint.repaired,
                        checkpoint.model_name,
                        _json_dumps(checkpoint.dependency_hashes),
                        checkpoint.schema_version,
                        checkpoint.created_at,
                    ),
                )
            conn.commit()

    def load_stage(self, job_id: str, stage_name: str) -> StageCheckpoint | None:
        row = self._fetch_one(
            "SELECT * FROM stage_checkpoints WHERE job_id = %s AND stage_name = %s",
            (job_id, stage_name),
        )
        if row is None:
            return None
        return _checkpoint_row_to_model(row)

    def save_job(self, job: JobRecord) -> None:
        psycopg = _psycopg()
        with psycopg.connect(self.database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO jobs (
                        job_id, state, result, error, current_stage, completed_stages,
                        request_hash, stage_hashes, updated_at
                    )
                    VALUES (%s, %s, %s::jsonb, %s, %s, %s::jsonb, %s, %s::jsonb, %s)
                    ON CONFLICT (job_id) DO UPDATE SET
                        state = EXCLUDED.state,
                        result = EXCLUDED.result,
                        error = EXCLUDED.error,
                        current_stage = EXCLUDED.current_stage,
                        completed_stages = EXCLUDED.completed_stages,
                        request_hash = EXCLUDED.request_hash,
                        stage_hashes = EXCLUDED.stage_hashes,
                        updated_at = EXCLUDED.updated_at
                    """,
                    (
                        job.job_id,
                        job.state,
                        _json_dumps(job.result),
                        job.error,
                        job.current_stage,
                        _json_dumps(job.completed_stages),
                        job.request_hash,
                        _json_dumps(job.stage_hashes),
                        job.updated_at,
                    ),
                )
            conn.commit()

    def load_job(self, job_id: str) -> JobRecord | None:
        row = self._fetch_one("SELECT * FROM jobs WHERE job_id = %s", (job_id,))
        if row is None or not row.get("request_hash"):
            return None
        return JobRecord(
            job_id=row["job_id"],
            request_hash=row["request_hash"],
            state=row["state"],
            current_stage=row.get("current_stage"),
            completed_stages=list(row.get("completed_stages") or []),
            result=row.get("result"),
            error=row.get("error"),
            updated_at=_iso(row.get("updated_at")),
            stage_hashes=dict(row.get("stage_hashes") or {}),
        )

    def list_stages(self, job_id: str) -> list[str]:
        rows = self._fetch_all(
            "SELECT stage_name FROM stage_checkpoints WHERE job_id = %s ORDER BY stage_name",
            (job_id,),
        )
        return [str(row["stage_name"]) for row in rows]

    def _fetch_one(self, query: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
        psycopg = _psycopg()
        dict_row = _dict_row()
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                cur.execute(query, params)
                return cur.fetchone()

    def _fetch_all(self, query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        psycopg = _psycopg()
        dict_row = _dict_row()
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                cur.execute(query, params)
                return list(cur.fetchall())


@dataclass(frozen=True, slots=True)
class StoredArtifact:
    name: str
    content_type: str
    size_bytes: int
    updated_at: str
    content: str


class FileArtifactStore:
    def __init__(self, output_root: str | Path) -> None:
        self.output_root = Path(output_root)

    def save_artifacts(self, job_id: str, artifacts: dict[str, tuple[str, str]]) -> None:
        job_dir = self.output_root / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        for name, (_content_type, content) in artifacts.items():
            (job_dir / name).write_text(content, encoding="utf-8")

    def list_artifacts(self, job_id: str) -> list[StoredArtifact]:
        job_dir = self.output_root / job_id
        if not job_dir.exists():
            return []
        items: list[StoredArtifact] = []
        for path in sorted(job_dir.iterdir()):
            if not path.is_file():
                continue
            items.append(
                StoredArtifact(
                    name=path.name,
                    content_type=_content_type_for_name(path.name),
                    size_bytes=path.stat().st_size,
                    updated_at=datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(),
                    content=path.read_text(encoding="utf-8"),
                )
            )
        return items

    def get_artifact(self, job_id: str, name: str) -> StoredArtifact | None:
        path = self.output_root / job_id / name
        if not path.exists() or not path.is_file():
            return None
        return StoredArtifact(
            name=path.name,
            content_type=_content_type_for_name(path.name),
            size_bytes=path.stat().st_size,
            updated_at=datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(),
            content=path.read_text(encoding="utf-8"),
        )


class PostgresArtifactStore:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        init_postgres_schema(database_url)

    def save_artifacts(self, job_id: str, artifacts: dict[str, tuple[str, str]]) -> None:
        psycopg = _psycopg()
        with psycopg.connect(self.database_url) as conn:
            with conn.cursor() as cur:
                for name, (content_type, content) in artifacts.items():
                    json_content = None
                    if content_type == "application/json":
                        json_content = json.loads(content)
                    cur.execute(
                        """
                        INSERT INTO artifacts (job_id, name, content_type, size_bytes, text_content, json_content, updated_at)
                        VALUES (%s, %s, %s, %s, %s, %s::jsonb, now())
                        ON CONFLICT (job_id, name) DO UPDATE SET
                            content_type = EXCLUDED.content_type,
                            size_bytes = EXCLUDED.size_bytes,
                            text_content = EXCLUDED.text_content,
                            json_content = EXCLUDED.json_content,
                            updated_at = now()
                        """,
                        (
                            job_id,
                            name,
                            content_type,
                            len(content.encode("utf-8")),
                            content,
                            _json_dumps(json_content),
                        ),
                    )
            conn.commit()

    def list_artifacts(self, job_id: str) -> list[StoredArtifact]:
        rows = self._fetch_all(
            "SELECT name, content_type, size_bytes, text_content, updated_at FROM artifacts WHERE job_id = %s ORDER BY name",
            (job_id,),
        )
        return [_artifact_row_to_model(row) for row in rows]

    def get_artifact(self, job_id: str, name: str) -> StoredArtifact | None:
        row = self._fetch_one(
            "SELECT name, content_type, size_bytes, text_content, updated_at FROM artifacts WHERE job_id = %s AND name = %s",
            (job_id, name),
        )
        return _artifact_row_to_model(row) if row else None

    def _fetch_one(self, query: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
        psycopg = _psycopg()
        dict_row = _dict_row()
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                cur.execute(query, params)
                return cur.fetchone()

    def _fetch_all(self, query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        psycopg = _psycopg()
        dict_row = _dict_row()
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                cur.execute(query, params)
                return list(cur.fetchall())


def _psycopg() -> Any:
    try:
        import psycopg
    except ImportError as exc:  # pragma: no cover - depends on optional deployment dependency
        raise RuntimeError("Postgres support requires installing psycopg[binary]") from exc
    return psycopg


def _dict_row() -> Any:
    try:
        from psycopg.rows import dict_row
    except ImportError as exc:  # pragma: no cover - depends on optional deployment dependency
        raise RuntimeError("Postgres support requires installing psycopg[binary]") from exc
    return dict_row


def _json_dumps(value: Any) -> str:
    return canonical_json(value)


def _job_row_to_payload(row: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "job_id": row["job_id"],
        "state": row["state"],
        "request": row.get("request"),
        "result": row.get("result"),
        "error": row.get("error"),
        "current_stage": row.get("current_stage"),
        "completed_stages": list(row.get("completed_stages") or []),
        "updated_at": _iso(row.get("updated_at")),
        "request_hash": row.get("request_hash"),
        "stage_hashes": dict(row.get("stage_hashes") or {}),
    }
    return payload


def _checkpoint_row_to_model(row: dict[str, Any]) -> StageCheckpoint:
    return StageCheckpoint(
        stage_name=row["stage_name"],
        job_id=row["job_id"],
        input_hash=row["input_hash"],
        output_hash=row["output_hash"],
        payload=row["payload"],
        raw_payload=row["raw_payload"],
        metrics=StageMetrics(**row["metrics"]),
        validator_issues=list(row.get("validator_issues") or []),
        repaired=bool(row.get("repaired")),
        model_name=row["model_name"],
        dependency_hashes=dict(row.get("dependency_hashes") or {}),
        created_at=_iso(row.get("created_at")) or "",
        schema_version=row.get("schema_version") or "1.0",
    )


def _artifact_row_to_model(row: dict[str, Any]) -> StoredArtifact:
    return StoredArtifact(
        name=row["name"],
        content_type=row["content_type"],
        size_bytes=int(row["size_bytes"]),
        updated_at=_iso(row.get("updated_at")) or "",
        content=row.get("text_content") or "",
    )


def _content_type_for_name(name: str) -> str:
    if name.endswith(".json"):
        return "application/json"
    if name.endswith(".csv"):
        return "text/csv"
    return "text/plain"


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)
