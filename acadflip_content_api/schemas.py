from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TopicRequestModel(BaseModel):
    topic: str = Field(min_length=1)
    subtopics: list[str] = Field(min_length=1)
    target_audience: str = Field(min_length=1)
    lecture_notes: str | None = None
    reference_material: str | None = None
    difficulty_override: str | None = None
    force_regenerate: bool = False

    model_config = ConfigDict(extra="ignore")

    @field_validator("subtopics")
    @classmethod
    def validate_subtopics(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value if item and item.strip()]
        if not cleaned:
            raise ValueError("subtopics must contain at least one non-empty entry")
        return cleaned

    @field_validator("topic", "target_audience", "lecture_notes", "reference_material", "difficulty_override")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class HealthResponse(BaseModel):
    status: str


class AuthLoginRequest(BaseModel):
    username: str = Field(min_length=1)
    password: str = Field(min_length=1)


class AuthLoginResponse(BaseModel):
    token: str
    username: str


class GenerationAcceptedResponse(BaseModel):
    job_id: str
    status: str
    status_url: str
    reused: bool = False
    request_key: str | None = None


class ArtifactItem(BaseModel):
    name: str
    size_bytes: int
    updated_at: str
    download_url: str


class JobArtifactsResponse(BaseModel):
    job_id: str
    artifacts: list[ArtifactItem]
    cost_per_run_usd: float | None = None
    cost_status: str | None = None


class JobStatusResponse(BaseModel):
    job_id: str
    state: str
    current_stage: str | None = None
    completed_stages: list[str] = Field(default_factory=list)
    updated_at: str | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    metrics_summary: dict[str, Any] | None = None


class JobListItem(BaseModel):
    job_id: str
    state: str
    current_stage: str | None = None
    completed_stages: list[str] = Field(default_factory=list)
    updated_at: str | None = None
    error: str | None = None
    metrics_summary: dict[str, Any] | None = None


class JobListResponse(BaseModel):
    jobs: list[JobListItem]
