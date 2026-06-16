from __future__ import annotations

import json
import os
import secrets
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response

from .checkpoints import FileCheckpointStore
from .llm import LLMStageValidator, StructuredProvider
from .pipeline import GenerationPipeline, PipelineConfig
from .pricing import build_run_cost_record
from .schemas import (
    ArtifactItem,
    AuthLoginRequest,
    AuthLoginResponse,
    GenerationAcceptedResponse,
    HealthResponse,
    JobArtifactsResponse,
    JobListItem,
    JobListResponse,
    JobStatusResponse,
    TopicRequestModel,
)
from .storage import FileArtifactStore, PostgresArtifactStore, PostgresCheckpointStore, PostgresJobRegistry


class JobRegistry:
    def __init__(self, root_dir: str | Path) -> None:
        self._root_dir = Path(root_dir) / "jobs"
        self._root_dir.mkdir(parents=True, exist_ok=True)
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def _job_path(self, job_id: str) -> Path:
        return self._root_dir / f"{job_id}.json"

    def _write_job(self, job_id: str, payload: dict[str, Any]) -> None:
        self._job_path(job_id).write_text(
            json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True),
            encoding="utf-8",
        )

    def _load_job(self, job_id: str) -> dict[str, Any] | None:
        path = self._job_path(job_id)
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def create(self, job_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self._jobs[job_id] = payload
            self._write_job(job_id, payload)

    def update(self, job_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self._jobs[job_id] = payload
            self._write_job(job_id, payload)

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            if job_id in self._jobs:
                return self._jobs[job_id]
        loaded = self._load_job(job_id)
        if loaded is None:
            return None
        with self._lock:
            self._jobs[job_id] = loaded
        return loaded

    def list_jobs(self) -> list[dict[str, Any]]:
        jobs: list[dict[str, Any]] = []
        for path in sorted(self._root_dir.glob("*.json")):
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                jobs.append(payload)
        return jobs

    def find_completed_by_request_key(self, request_key: str) -> dict[str, Any] | None:
        matches = [
            payload
            for payload in self.list_jobs()
            if payload.get("state") == "completed" and _job_request_key(payload) == request_key
        ]
        if not matches:
            return None
        matches.sort(key=lambda item: (item.get("updated_at") or "", item.get("job_id") or ""), reverse=True)
        return matches[0]


def create_app(
    checkpoint_root: str | Path = ".acadflip_checkpoints",
    output_root: str | Path = "output",
    database_url: str | None = None,
    provider: StructuredProvider | None = None,
    llm_validator: LLMStageValidator | None = None,
) -> FastAPI:
    app = FastAPI(title="AcadFlip Content Generation API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins(),
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def admin_auth_middleware(request: Request, call_next):
        if request.method == "OPTIONS" or request.url.path in {"/health", "/auth/login"}:
            return await call_next(request)
        auth_header = request.headers.get("Authorization", "")
        expected = f"Bearer {_admin_token()}"
        if not secrets.compare_digest(auth_header, expected):
            return JSONResponse({"detail": "unauthorized"}, status_code=401)
        return await call_next(request)
    database_url = database_url or os.getenv("DATABASE_URL")
    if database_url:
        registry = PostgresJobRegistry(database_url)
        checkpoint_store = PostgresCheckpointStore(database_url)
        artifact_store = PostgresArtifactStore(database_url)
    else:
        registry = JobRegistry(checkpoint_root)
        checkpoint_store = FileCheckpointStore(checkpoint_root)
        artifact_store = FileArtifactStore(output_root)
    output_root_path = Path(output_root)
    pipeline = GenerationPipeline(
        provider=provider,
        llm_validator=llm_validator,
        checkpoint_store=checkpoint_store,
        artifact_store=artifact_store,
        config=PipelineConfig(checkpoint_root=str(checkpoint_root), output_root=str(output_root)),
    )

    app.state.registry = registry
    app.state.pipeline = pipeline
    app.state.artifact_store = artifact_store

    def _metrics_summary_from_checkpoints(job_id: str) -> dict[str, Any] | None:
        checkpoints: list[dict[str, Any]] = []
        for stage_name in pipeline.checkpoints.list_stages(job_id):
            checkpoint = pipeline.checkpoints.load_stage(job_id, stage_name)
            if checkpoint is not None:
                checkpoints.append(checkpoint.to_dict())
        if not checkpoints:
            return None

        stage_summaries: list[dict[str, Any]] = []
        total_prompt_tokens = 0
        total_completion_tokens = 0
        total_validator_prompt_tokens = 0
        total_validator_completion_tokens = 0
        total_estimated_cost_usd = 0.0
        total_validator_estimated_cost_usd = 0.0
        total_latency_ms = 0

        checkpoint_models = []
        for checkpoint in checkpoints:
            metrics = checkpoint.get("metrics", {})
            if not isinstance(metrics, dict):
                continue
            checkpoint_models.append((checkpoint, metrics))
            prompt_tokens = int(metrics.get("prompt_tokens", 0))
            completion_tokens = int(metrics.get("completion_tokens", 0))
            validator_prompt_tokens = int(metrics.get("validator_prompt_tokens", 0))
            validator_completion_tokens = int(metrics.get("validator_completion_tokens", 0))
            latency_ms = int(metrics.get("latency_ms", 0))
            total_prompt_tokens += prompt_tokens
            total_completion_tokens += completion_tokens
            total_validator_prompt_tokens += validator_prompt_tokens
            total_validator_completion_tokens += validator_completion_tokens
            total_estimated_cost_usd += float(metrics.get("estimated_cost_usd", 0.0))
            total_validator_estimated_cost_usd += float(metrics.get("validator_estimated_cost_usd", 0.0))
            total_latency_ms += latency_ms
            stage_summaries.append(
                {
                    "stage_name": checkpoint.get("stage_name"),
                    "model_name": checkpoint.get("model_name"),
                    "latency_ms": latency_ms,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": int(metrics.get("total_tokens", prompt_tokens + completion_tokens)),
                    "estimated_cost_usd": float(metrics.get("estimated_cost_usd", 0.0)),
                    "validator_model": metrics.get("validator_model"),
                    "validator_escalated": bool(metrics.get("validator_escalated", False)),
                    "validator_prompt_tokens": validator_prompt_tokens,
                    "validator_completion_tokens": validator_completion_tokens,
                    "validator_total_tokens": int(
                        metrics.get("validator_total_tokens", validator_prompt_tokens + validator_completion_tokens)
                    ),
                    "validator_estimated_cost_usd": float(metrics.get("validator_estimated_cost_usd", 0.0)),
                    "retry_count": int(metrics.get("retry_count", 0)),
                    "repaired": bool(metrics.get("repaired", False)),
                }
            )

        from .models import StageCheckpoint, StageMetrics

        cost_checkpoints = []
        for checkpoint, metrics in checkpoint_models:
            cost_checkpoints.append(
                StageCheckpoint(
                    stage_name=str(checkpoint.get("stage_name", "")),
                    job_id=str(checkpoint.get("job_id", job_id)),
                    input_hash=str(checkpoint.get("input_hash", "")),
                    output_hash=str(checkpoint.get("output_hash", "")),
                    payload={},
                    raw_payload={},
                    metrics=StageMetrics(**metrics),
                    validator_issues=[],
                    repaired=bool(checkpoint.get("repaired", False)),
                    model_name=str(checkpoint.get("model_name", "")),
                    dependency_hashes={},
                    created_at=str(checkpoint.get("created_at", "")),
                )
            )
        cost_record = build_run_cost_record(job_id, cost_checkpoints)
        return {
            "stage_count": len(stage_summaries),
            "total_prompt_tokens": total_prompt_tokens,
            "total_completion_tokens": total_completion_tokens,
            "total_tokens": total_prompt_tokens + total_completion_tokens,
            "total_estimated_cost_usd": round(total_estimated_cost_usd, 6),
            "validator_prompt_tokens": total_validator_prompt_tokens,
            "validator_completion_tokens": total_validator_completion_tokens,
            "validator_total_tokens": total_validator_prompt_tokens + total_validator_completion_tokens,
            "validator_estimated_cost_usd": round(total_validator_estimated_cost_usd, 6),
            "total_latency_ms": total_latency_ms,
            "cost_per_run_usd": cost_record["cost_per_run_usd"],
            "cost_status": cost_record["cost_status"],
            "missing_model_rates": cost_record["missing_model_rates"],
            "stages": stage_summaries,
        }

    def _job_snapshot(job: dict[str, Any]) -> dict[str, Any]:
        job_id = str(job.get("job_id", ""))
        checkpoint_job = pipeline.checkpoints.load_job(job_id)
        result = job.get("result") if isinstance(job.get("result"), dict) else None
        metrics_summary = None
        if result and isinstance(result.get("metrics_summary"), dict):
            metrics_summary = result["metrics_summary"]
        else:
            metrics_summary = _metrics_summary_from_checkpoints(job_id)

        snapshot: dict[str, Any] = {
            "job_id": job_id,
            "state": str(job.get("state") or (checkpoint_job.state if checkpoint_job else "queued")),
            "current_stage": checkpoint_job.current_stage if checkpoint_job else None,
            "completed_stages": list(checkpoint_job.completed_stages) if checkpoint_job else [],
            "updated_at": checkpoint_job.updated_at if checkpoint_job else job.get("updated_at"),
            "result": result,
            "error": job.get("error"),
            "metrics_summary": metrics_summary,
        }
        return snapshot

    def _artifact_dir(job_id: str) -> Path:
        return output_root_path / job_id

    def _artifact_manifest(job_id: str) -> list[ArtifactItem]:
        artifacts: list[ArtifactItem] = []
        for artifact in artifact_store.list_artifacts(job_id):
            artifacts.append(
                ArtifactItem(
                    name=artifact.name,
                    size_bytes=artifact.size_bytes,
                    updated_at=artifact.updated_at,
                    download_url=f"/jobs/{job_id}/artifacts/{artifact.name}",
                )
            )
        return artifacts

    def _run_job(job_id: str, payload: dict[str, Any]) -> None:
        try:
            registry.update(job_id, {**payload, "job_id": job_id, "state": "running"})
            result = pipeline.generate(payload["request"], job_id=job_id)
            registry.update(
                job_id,
                {
                    "job_id": job_id,
                    "state": "completed",
                    "request": payload["request"],
                    "result": result.to_dict(),
                },
            )
        except Exception as exc:  # pragma: no cover - defensive server path
            registry.update(
                job_id,
                {
                    "job_id": job_id,
                    "state": "failed",
                    "request": payload.get("request"),
                    "error": str(exc),
                },
            )

    def _start_job(job_id: str, request_payload: dict[str, Any]) -> None:
        threading.Thread(target=_run_job, args=(job_id, {"request": request_payload}), daemon=True).start()

    for job in registry.list_jobs():
        if job.get("state") in {"queued", "running"} and isinstance(job.get("request"), dict):
            _start_job(str(job.get("job_id")), job["request"])

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(status="ok")

    @app.post("/auth/login", response_model=AuthLoginResponse)
    def login(payload: AuthLoginRequest) -> AuthLoginResponse:
        username = os.getenv("ACADFLIP_ADMIN_USER", "admin")
        password = os.getenv("ACADFLIP_ADMIN_PASSWORD", "Pixa123")
        if not (
            secrets.compare_digest(payload.username, username)
            and secrets.compare_digest(payload.password, password)
        ):
            raise HTTPException(status_code=401, detail="invalid credentials")
        return AuthLoginResponse(token=_admin_token(), username=username)

    @app.post("/modules/generate", response_model=GenerationAcceptedResponse, status_code=202)
    def generate_module(payload: TopicRequestModel) -> GenerationAcceptedResponse:
        payload_data = payload.model_dump()
        force_regenerate = bool(payload_data.pop("force_regenerate", False))
        request_key = _request_key(payload_data)
        if not force_regenerate:
            existing = _find_completed_by_request_key(registry, request_key)
            if existing is not None:
                job_id = str(existing["job_id"])
                return GenerationAcceptedResponse(
                    job_id=job_id,
                    status=str(existing.get("state") or "completed"),
                    status_url=f"/jobs/{job_id}",
                    reused=True,
                    request_key=request_key,
                )
        job_id = str(uuid.uuid4())
        request_payload = payload_data
        registry.create(
            job_id,
            {"job_id": job_id, "state": "queued", "request": request_payload, "request_key": request_key},
        )
        _start_job(job_id, request_payload)
        return GenerationAcceptedResponse(
            job_id=job_id,
            status="queued",
            status_url=f"/jobs/{job_id}",
            reused=False,
            request_key=request_key,
        )

    @app.get("/jobs", response_model=JobListResponse)
    def list_jobs() -> JobListResponse:
        jobs = [_job_snapshot(job) for job in registry.list_jobs()]
        jobs.sort(key=lambda item: (item.get("updated_at") or "", item["job_id"]), reverse=True)
        return JobListResponse(
            jobs=[
                JobListItem.model_validate(
                    {
                        "job_id": item["job_id"],
                        "state": item["state"],
                        "current_stage": item["current_stage"],
                        "completed_stages": item["completed_stages"],
                        "updated_at": item["updated_at"],
                        "error": item["error"],
                        "metrics_summary": item["metrics_summary"],
                    }
                )
                for item in jobs
            ]
        )

    @app.get("/jobs/{job_id}", response_model=JobStatusResponse)
    def get_job(job_id: str) -> JobStatusResponse:
        job = registry.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job not found")
        snapshot = _job_snapshot(job)
        return JobStatusResponse.model_validate(snapshot)

    @app.get("/jobs/{job_id}/artifacts", response_model=JobArtifactsResponse)
    def list_job_artifacts(job_id: str) -> JobArtifactsResponse:
        job = registry.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job not found")
        manifest = _artifact_manifest(job_id)
        if not manifest:
            raise HTTPException(status_code=404, detail="artifacts not found")
        cost_per_run_usd = None
        cost_status = None
        cost_record = artifact_store.get_artifact(job_id, "cost_per_run.json")
        if cost_record is not None:
            payload = json.loads(cost_record.content)
            if isinstance(payload, dict):
                cost_per_run_usd = payload.get("cost_per_run_usd")
                cost_status = payload.get("cost_status")
        return JobArtifactsResponse(
            job_id=job_id,
            artifacts=manifest,
            cost_per_run_usd=cost_per_run_usd,
            cost_status=cost_status,
        )

    @app.get("/jobs/{job_id}/artifacts/{artifact_name}")
    def get_job_artifact(job_id: str, artifact_name: str) -> Response:
        job = registry.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job not found")
        if not artifact_name or "/" in artifact_name or artifact_name.startswith(".") or ".." in artifact_name:
            raise HTTPException(status_code=404, detail="artifact not found")
        artifact = artifact_store.get_artifact(job_id, artifact_name)
        if artifact is None:
            raise HTTPException(status_code=404, detail="artifact not found")
        headers = {"Content-Disposition": f'inline; filename="{artifact.name}"'}
        response = Response(content=artifact.content, media_type=artifact.content_type, headers=headers)
        response.filename = artifact.name  # type: ignore[attr-defined]
        return response

    return app


def _cors_origins() -> list[str]:
    raw = os.getenv("ACADFLIP_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
    origins = [item.strip() for item in raw.split(",") if item.strip()]
    return origins or ["http://localhost:5173"]


def _admin_token() -> str:
    return os.getenv("ACADFLIP_ADMIN_TOKEN", "acadflip-admin-local")


def _request_key(request_payload: dict[str, Any]) -> str:
    topic = _normalize_key_part(str(request_payload.get("topic", "")))
    audience = _normalize_key_part(str(request_payload.get("target_audience", "")))
    return f"{topic}::{audience}"


def _normalize_key_part(value: str) -> str:
    return " ".join(value.strip().casefold().split())


def _job_request_key(job: dict[str, Any]) -> str:
    request_key = job.get("request_key")
    if isinstance(request_key, str) and request_key:
        return request_key
    request_payload = job.get("request")
    if isinstance(request_payload, dict):
        return _request_key(request_payload)
    return ""


def _find_completed_by_request_key(registry: Any, request_key: str) -> dict[str, Any] | None:
    finder = getattr(registry, "find_completed_by_request_key", None)
    if callable(finder):
        return finder(request_key)
    matches = [
        payload
        for payload in registry.list_jobs()
        if payload.get("state") == "completed" and _job_request_key(payload) == request_key
    ]
    if not matches:
        return None
    matches.sort(key=lambda item: (item.get("updated_at") or "", item.get("job_id") or ""), reverse=True)
    return matches[0]


app = create_app()
