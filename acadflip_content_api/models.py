from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


ALLOWED_TAXONOMY_LEVELS = ("remember", "understand", "apply", "analyze", "evaluate", "create")
ALLOWED_DIFFICULTIES = ("easy", "medium", "hard")
ALLOWED_SLIDE_TYPES = ("overview", "concept", "worked_example", "checkpoint", "summary")


@dataclass(slots=True)
class TopicRequest:
    topic: str
    subtopics: list[str]
    target_audience: str
    lecture_notes: str | None = None
    reference_material: str | None = None
    difficulty_override: str | None = None

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "TopicRequest":
        topic = str(payload.get("topic", "")).strip()
        subtopics_raw = payload.get("subtopics", [])
        target_audience = str(payload.get("target_audience", "")).strip()

        if not isinstance(subtopics_raw, list):
            subtopics_raw = []
        subtopics = [str(item).strip() for item in subtopics_raw if str(item).strip()]

        return cls(
            topic=topic,
            subtopics=subtopics,
            target_audience=target_audience,
            lecture_notes=(str(payload["lecture_notes"]).strip() if payload.get("lecture_notes") else None),
            reference_material=(
                str(payload["reference_material"]).strip() if payload.get("reference_material") else None
            ),
            difficulty_override=(
                str(payload["difficulty_override"]).strip() if payload.get("difficulty_override") else None
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class LearningObjective:
    id: str
    text: str
    taxonomy_level: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class LessonPlanItem:
    section: str
    linked_los: list[str]
    duration_min: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class Slide:
    slide_id: str
    slide_type: str
    title: str
    linked_los: list[str]
    teaching_explanation: str
    formulas: list[str] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)
    misconceptions: list[str] = field(default_factory=list)
    checkpoints: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class MCQ:
    question: str
    options: list[str]
    correct_option: str
    explanation: str
    linked_lo: str
    difficulty: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class QuizQuestion:
    question: str
    sample_answer: str
    difficulty: str
    linked_lo: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class Metadata:
    topic: str
    estimated_duration: str
    difficulty: str
    model_trace: dict[str, str] = field(default_factory=dict)
    schema_version: str = "1.0"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class InteractiveDeck:
    learning_objectives: list[LearningObjective]
    lesson_plan: list[LessonPlanItem]
    slides: list[Slide]
    mcqs: list[MCQ]
    quiz: list[QuizQuestion]
    metadata: Metadata

    def to_dict(self) -> dict[str, Any]:
        return {
            "learning_objectives": [item.to_dict() for item in self.learning_objectives],
            "lesson_plan": [item.to_dict() for item in self.lesson_plan],
            "slides": [item.to_dict() for item in self.slides],
            "mcqs": [item.to_dict() for item in self.mcqs],
            "quiz": [item.to_dict() for item in self.quiz],
            "metadata": self.metadata.to_dict(),
        }


@dataclass(slots=True)
class StageMetrics:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    validator_prompt_tokens: int = 0
    validator_completion_tokens: int = 0
    validator_total_tokens: int = 0
    validator_estimated_cost_usd: float = 0.0
    validator_model: str | None = None
    validator_escalated: bool = False
    latency_ms: int = 0
    retry_count: int = 0
    repaired: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class StageCheckpoint:
    stage_name: str
    job_id: str
    input_hash: str
    output_hash: str
    payload: dict[str, Any]
    raw_payload: dict[str, Any]
    metrics: StageMetrics
    validator_issues: list[str]
    repaired: bool
    model_name: str
    dependency_hashes: dict[str, str]
    created_at: str
    schema_version: str = "1.0"

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["metrics"] = self.metrics.to_dict()
        return payload


@dataclass(slots=True)
class JobRecord:
    job_id: str
    request_hash: str
    state: str
    current_stage: str | None = None
    completed_stages: list[str] = field(default_factory=list)
    result: dict[str, Any] | None = None
    error: str | None = None
    updated_at: str | None = None
    stage_hashes: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
