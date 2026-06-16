from __future__ import annotations

import time
import uuid
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from pathlib import Path

from .checkpoints import FileCheckpointStore, digest
from .llm import (
    DeterministicStructuredProvider,
    LLMStageValidator,
    LLMResponseParseError,
    StructuredProvider,
    build_default_llm_validator,
    build_default_provider,
)
from .model_config import CODE_MODEL_NAME, ESCALATION_MODEL, STAGE_MODELS, VALIDATOR_MODEL, model_trace
from .models import (
    InteractiveDeck,
    JobRecord,
    LessonPlanItem,
    LearningObjective,
    MCQ,
    Metadata,
    QuizQuestion,
    Slide,
    StageCheckpoint,
    StageMetrics,
    TopicRequest,
)
from .prompts import SOURCE_MATERIAL_INSTRUCTIONS
from .pricing import build_run_cost_record, render_cost_breakdown_csv, write_cost_artifacts
from .validation import (
    ValidationResult,
    StageValidator,
    repair_learning_plan,
    repair_mcqs,
    repair_package,
    repair_quiz,
    repair_slides,
)

logger = logging.getLogger(__name__)


STAGE_DEPENDENCIES = {
    "learning_plan": [],
    "slides": ["learning_plan"],
    "mcqs": ["learning_plan", "slides"],
    "quiz": ["learning_plan", "slides", "mcqs"],
    "package": ["learning_plan", "slides", "mcqs", "quiz"],
}


@dataclass(slots=True)
class PipelineConfig:
    checkpoint_root: str = ".acadflip_checkpoints"
    output_root: str = "output"
    max_retries: int = 2
    schema_version: str = "1.0"
    cost_per_1k_tokens: float = 0.0
    validator_model: str = VALIDATOR_MODEL
    escalation_model: str = ESCALATION_MODEL


@dataclass(slots=True)
class PipelineResult:
    job_id: str
    deck: InteractiveDeck
    job_record: JobRecord
    checkpoints: list[StageCheckpoint] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "deck": self.deck.to_dict(),
            "job_record": self.job_record.to_dict(),
            "checkpoints": [checkpoint.to_dict() for checkpoint in self.checkpoints],
            "metrics_summary": _summarize_checkpoints(self.checkpoints),
        }


class GenerationPipeline:
    def __init__(
        self,
        provider: StructuredProvider | None = None,
        llm_validator: LLMStageValidator | None = None,
        checkpoint_store: FileCheckpointStore | None = None,
        artifact_store: Any | None = None,
        validator: StageValidator | None = None,
        config: PipelineConfig | None = None,
    ) -> None:
        self.config = config or PipelineConfig()
        self.provider = provider or build_default_provider(self.config.cost_per_1k_tokens)
        self.llm_validator = llm_validator or build_default_llm_validator(self.config.cost_per_1k_tokens)
        self.checkpoints = checkpoint_store or FileCheckpointStore(self.config.checkpoint_root)
        self.artifact_store = artifact_store
        self.validator = validator or StageValidator()

    def generate(self, request_payload: dict[str, Any], job_id: str | None = None) -> PipelineResult:
        request = TopicRequest.from_dict(request_payload)
        if not request.topic:
            raise ValueError("topic is required")
        if not request.subtopics:
            raise ValueError("subtopics must not be empty")
        if not request.target_audience:
            raise ValueError("target_audience is required")

        job_id = job_id or str(uuid.uuid4())
        request_hash = digest(request.to_dict())
        existing_job = self.checkpoints.load_job(job_id)
        job = existing_job or JobRecord(job_id=job_id, request_hash=request_hash, state="running")
        job.request_hash = request_hash
        job.state = "running"
        job.current_stage = None
        job.completed_stages = []
        job.result = None
        job.error = None
        job.stage_hashes = {}
        job.state = "running"
        job.updated_at = _now()
        self.checkpoints.save_job(job)

        stage_outputs: dict[str, Any] = {}
        checkpoints: list[StageCheckpoint] = []
        stage_hashes: dict[str, str] = {}

        for stage_name in ("learning_plan", "slides", "mcqs", "quiz", "package"):
            context = self._build_context(request, stage_outputs)
            dependency_hashes = {
                dep: stage_hashes.get(dep, "")
                for dep in STAGE_DEPENDENCIES[stage_name]
            }
            input_payload = self._build_stage_input(stage_name, request, stage_outputs)
            input_hash = digest({"request": request.to_dict(), "stage": stage_name, "input": input_payload, "deps": dependency_hashes})
            cached = self.checkpoints.load_stage(job_id, stage_name)
            if cached and cached.input_hash == input_hash:
                stage_outputs[stage_name] = cached.payload
                stage_hashes[stage_name] = cached.output_hash
                checkpoints.append(cached)
                if stage_name not in job.completed_stages:
                    job.completed_stages.append(stage_name)
                job.current_stage = stage_name
                job.stage_hashes[stage_name] = cached.output_hash
                job.updated_at = _now()
                self.checkpoints.save_job(job)
                continue

            if stage_name == "package":
                stage_result = self._run_package_stage(
                    request=request,
                    job_id=job_id,
                    stage_outputs=stage_outputs,
                    input_payload=input_payload,
                    dependency_hashes=dependency_hashes,
                )
                stage_outputs[stage_name] = stage_result["payload"]
                stage_hashes[stage_name] = stage_result["output_hash"]
                checkpoints.append(stage_result["checkpoint"])
                if stage_name not in job.completed_stages:
                    job.completed_stages.append(stage_name)
                job.current_stage = stage_name
                job.stage_hashes[stage_name] = stage_result["output_hash"]
                job.updated_at = _now()
                self.checkpoints.save_job(job)
                continue

            stage_result = self._run_stage(
                stage_name=stage_name,
                request=request,
                job_id=job_id,
                context=context,
                input_payload=input_payload,
                dependency_hashes=dependency_hashes,
            )
            stage_outputs[stage_name] = stage_result["payload"]
            stage_hashes[stage_name] = stage_result["output_hash"]
            checkpoints.append(stage_result["checkpoint"])
            if stage_name not in job.completed_stages:
                job.completed_stages.append(stage_name)
            job.current_stage = stage_name
            job.stage_hashes[stage_name] = stage_result["output_hash"]
            job.updated_at = _now()
            self.checkpoints.save_job(job)

        deck = self._package_deck(stage_outputs, request)
        job.state = "completed"
        job.current_stage = "package"
        job.result = deck.to_dict()
        job.updated_at = _now()
        self.checkpoints.save_job(job)

        result = PipelineResult(job_id=job_id, deck=deck, job_record=job, checkpoints=checkpoints)
        self._persist_output_artifacts(result, request, stage_outputs)
        return result

    def _run_stage(
        self,
        stage_name: str,
        request: TopicRequest,
        job_id: str,
        context: dict[str, Any],
        input_payload: dict[str, Any],
        dependency_hashes: dict[str, str],
    ) -> dict[str, Any]:
        start = time.perf_counter()
        model_name = STAGE_MODELS[stage_name]
        retry_count = 0
        validator_issues: list[str] = []
        payload: dict[str, Any] = {}
        raw_payload: dict[str, Any] = {}
        repaired = False
        validator_prompt_tokens = 0
        validator_completion_tokens = 0
        validator_cost_usd = 0.0
        validator_model: str | None = None
        validator_escalated = False

        while retry_count <= self.config.max_retries:
            try:
                generation = self.provider.generate(
                    stage_name=stage_name,
                    request=request,
                    context=context,
                    model_name=model_name,
                    validator_feedback=validator_issues or None,
                )
            except LLMResponseParseError as exc:
                retry_count += 1
                logger.warning("%s generation parse failure: %s", stage_name, exc)
                if retry_count > self.config.max_retries:
                    raise RuntimeError(
                        f"{stage_name} JSON parse failed after {self.config.max_retries} retries: {exc}"
                    ) from exc
                validator_issues = [
                    (
                        f"Previous {stage_name} response was incomplete or invalid JSON "
                        f"(finish_reason={exc.finish_reason or 'unknown'}, raw_text_length={exc.raw_text_length}). "
                        "Return a smaller complete JSON payload within the schema limits."
                    )
                ]
                continue
            raw_payload = generation.payload
            payload = dict(raw_payload)
            rule_validation = self.validator.validate(stage_name, payload, context)
            validator_issues = list(rule_validation.issues)

            if rule_validation.needs_revision:
                repaired_payload = self._repair_stage(stage_name, payload, request, context, validator_issues)
                if repaired_payload is None:
                    retry_count += 1
                    if retry_count > self.config.max_retries:
                        raise RuntimeError(
                            f"{stage_name} failed validation after {self.config.max_retries} retries: {validator_issues}"
                        )
                    continue
                repaired = True
                payload = repaired_payload
                repair_validation = self.validator.validate(stage_name, payload, context)
                validator_issues = list(repair_validation.issues)
                if repair_validation.needs_revision:
                    retry_count += 1
                    if retry_count > self.config.max_retries:
                        raise RuntimeError(
                            f"{stage_name} failed validation after {self.config.max_retries} retries: {validator_issues}"
                        )
                    continue
                validator_issues = []

            if stage_name != "package":
                try:
                    llm_review = self.llm_validator.review(
                        stage_name=stage_name,
                        request=request,
                        payload=payload,
                        context=context,
                        model_name=self.config.validator_model,
                        issues=validator_issues or None,
                    )
                except LLMResponseParseError as exc:
                    retry_count += 1
                    logger.warning("%s validator parse failure: %s", stage_name, exc)
                    if retry_count > self.config.max_retries:
                        raise RuntimeError(
                            f"{stage_name} validator JSON parse failed after {self.config.max_retries} retries: {exc}"
                        ) from exc
                    continue
                validator_model = llm_review.model_name
                validator_prompt_tokens += llm_review.prompt_tokens
                validator_completion_tokens += llm_review.completion_tokens
                validator_cost_usd += llm_review.estimated_cost_usd
                if llm_review.needs_revision:
                    validator_issues = list(llm_review.issues)
                    if llm_review.severity == "high":
                        try:
                            escalated_review = self.llm_validator.review(
                                stage_name=stage_name,
                                request=request,
                                payload=payload,
                                context=context,
                                model_name=self.config.escalation_model,
                                issues=validator_issues,
                                escalated=True,
                            )
                        except LLMResponseParseError as exc:
                            retry_count += 1
                            logger.warning("%s escalation parse failure: %s", stage_name, exc)
                            if retry_count > self.config.max_retries:
                                raise RuntimeError(
                                    f"{stage_name} escalation JSON parse failed after {self.config.max_retries} retries: {exc}"
                                ) from exc
                            continue
                        validator_model = escalated_review.model_name
                        validator_prompt_tokens += escalated_review.prompt_tokens
                        validator_completion_tokens += escalated_review.completion_tokens
                        validator_cost_usd += escalated_review.estimated_cost_usd
                        validator_escalated = True
                        validator_issues = list(escalated_review.issues)

                    repaired_payload = self._repair_stage(stage_name, payload, request, context, validator_issues)
                    if repaired_payload is None:
                        retry_count += 1
                        if retry_count > self.config.max_retries:
                            raise RuntimeError(
                                f"{stage_name} failed validation after {self.config.max_retries} retries: {validator_issues}"
                            )
                        continue
                    repaired = True
                    payload = repaired_payload
                    repair_validation = self.validator.validate(stage_name, payload, context)
                    validator_issues = list(repair_validation.issues)
                    if repair_validation.needs_revision:
                        retry_count += 1
                        if retry_count > self.config.max_retries:
                            raise RuntimeError(
                                f"{stage_name} failed validation after {self.config.max_retries} retries: {validator_issues}"
                            )
                        continue

            break

        metrics = StageMetrics(
            prompt_tokens=generation.prompt_tokens,
            completion_tokens=generation.completion_tokens,
            total_tokens=generation.prompt_tokens + generation.completion_tokens,
            estimated_cost_usd=generation.estimated_cost_usd,
            validator_prompt_tokens=validator_prompt_tokens,
            validator_completion_tokens=validator_completion_tokens,
            validator_total_tokens=validator_prompt_tokens + validator_completion_tokens,
            validator_estimated_cost_usd=validator_cost_usd,
            validator_model=validator_model,
            validator_escalated=validator_escalated,
            latency_ms=max(0, int((time.perf_counter() - start) * 1000)),
            retry_count=retry_count,
            repaired=repaired,
        )
        output_hash = digest(payload)
        checkpoint = StageCheckpoint(
            stage_name=stage_name,
            job_id=job_id,
            input_hash=digest({"request": request.to_dict(), "stage": stage_name, "input": input_payload, "deps": dependency_hashes}),
            output_hash=output_hash,
            payload=payload,
            raw_payload=raw_payload,
            metrics=metrics,
            validator_issues=validator_issues,
            repaired=repaired,
            model_name=model_name,
            dependency_hashes=dependency_hashes,
            created_at=_now(),
            schema_version=self.config.schema_version,
        )
        self.checkpoints.save_stage(checkpoint)
        return {"payload": payload, "output_hash": output_hash, "checkpoint": checkpoint}

    def _run_package_stage(
        self,
        request: TopicRequest,
        job_id: str,
        stage_outputs: dict[str, Any],
        input_payload: dict[str, Any],
        dependency_hashes: dict[str, str],
    ) -> dict[str, Any]:
        start = time.perf_counter()
        deck = self._package_deck(
            {
                "learning_plan": stage_outputs["learning_plan"],
                "slides": stage_outputs["slides"],
                "mcqs": stage_outputs["mcqs"],
                "quiz": stage_outputs["quiz"],
            },
            request,
        )
        payload = deck.to_dict()
        output_hash = digest(payload)
        checkpoint = StageCheckpoint(
            stage_name="package",
            job_id=job_id,
            input_hash=digest({"request": request.to_dict(), "stage": "package", "input": input_payload, "deps": dependency_hashes}),
            output_hash=output_hash,
            payload=payload,
            raw_payload=payload,
            metrics=StageMetrics(
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                estimated_cost_usd=0.0,
                latency_ms=max(0, int((time.perf_counter() - start) * 1000)),
                retry_count=0,
                repaired=False,
            ),
            validator_issues=[],
            repaired=False,
            model_name=CODE_MODEL_NAME,
            dependency_hashes=dependency_hashes,
            created_at=_now(),
            schema_version=self.config.schema_version,
        )
        self.checkpoints.save_stage(checkpoint)
        return {"payload": payload, "output_hash": output_hash, "checkpoint": checkpoint}

    def _repair_stage(
        self,
        stage_name: str,
        payload: dict[str, Any],
        request: TopicRequest,
        context: dict[str, Any],
        issues: list[str],
    ) -> dict[str, Any] | None:
        if stage_name == "learning_plan":
            return repair_learning_plan(payload, request, issues)
        if stage_name == "slides":
            return repair_slides(payload, context)
        if stage_name == "mcqs":
            return repair_mcqs(payload, context)
        if stage_name == "quiz":
            return repair_quiz(payload, context)
        if stage_name == "package":
            return repair_package(payload, context)
        return None

    def _build_context(self, request: TopicRequest, stage_outputs: dict[str, Any]) -> dict[str, Any]:
        context: dict[str, Any] = {"request": request}
        source_material = self._build_source_material_context(request)
        if source_material:
            context["source_material"] = source_material
        if "learning_plan" in stage_outputs:
            context["learning_objectives"] = stage_outputs["learning_plan"].get("learning_objectives", [])
            context["lesson_plan"] = stage_outputs["learning_plan"].get("lesson_plan", [])
            context["lo_ids"] = [
                item["id"] for item in stage_outputs["learning_plan"].get("learning_objectives", [])
            ]
        if "slides" in stage_outputs:
            context["slides"] = stage_outputs["slides"].get("slides", [])
        if "mcqs" in stage_outputs:
            context["mcqs"] = stage_outputs["mcqs"].get("mcqs", [])
        if "quiz" in stage_outputs:
            context["quiz"] = stage_outputs["quiz"].get("quiz", [])
        if "package" in stage_outputs:
            context["metadata"] = stage_outputs["package"].get("metadata", {})
        return context

    def _build_source_material_context(self, request: TopicRequest) -> dict[str, Any]:
        source_material: dict[str, Any] = {}
        if request.lecture_notes:
            source_material["lecture_notes"] = self._truncate_text(request.lecture_notes, 4000)
        if request.reference_material:
            source_material["reference_material"] = self._truncate_text(request.reference_material, 4000)
        if source_material:
            source_material["instructions"] = SOURCE_MATERIAL_INSTRUCTIONS
        return source_material

    def _truncate_text(self, text: str, max_chars: int) -> str:
        cleaned = str(text).strip()
        if len(cleaned) <= max_chars:
            return cleaned
        return cleaned[: max_chars - 20].rstrip() + " ...[truncated]"

    def _build_stage_input(
        self,
        stage_name: str,
        request: TopicRequest,
        stage_outputs: dict[str, Any],
    ) -> dict[str, Any]:
        if stage_name == "learning_plan":
            return request.to_dict()
        if stage_name == "slides":
            return stage_outputs.get("learning_plan", {})
        if stage_name == "mcqs":
            return {
                "learning_plan": stage_outputs.get("learning_plan", {}),
                "slides": stage_outputs.get("slides", {}),
            }
        if stage_name == "quiz":
            return {
                "learning_plan": stage_outputs.get("learning_plan", {}),
                "slides": stage_outputs.get("slides", {}),
                "mcqs": stage_outputs.get("mcqs", {}),
            }
        if stage_name == "package":
            return {
                "learning_plan": stage_outputs.get("learning_plan", {}),
                "slides": stage_outputs.get("slides", {}),
                "mcqs": stage_outputs.get("mcqs", {}),
                "quiz": stage_outputs.get("quiz", {}),
            }
        return {}

    def _package_deck(self, stage_outputs: dict[str, Any], request: TopicRequest) -> InteractiveDeck:
        lp = stage_outputs["learning_plan"]
        slides = stage_outputs["slides"]["slides"]
        mcqs = stage_outputs["mcqs"]["mcqs"]
        quiz = stage_outputs["quiz"]["quiz"]

        learning_objectives = [LearningObjective(**item) for item in lp["learning_objectives"]]
        lesson_plan = [LessonPlanItem(**item) for item in lp["lesson_plan"]]
        slide_items = [Slide(**_normalize_slide(item)) for item in slides]
        mcq_items = [MCQ(**item) for item in mcqs]
        quiz_items = [QuizQuestion(**item) for item in quiz]

        total_minutes = sum(item.duration_min for item in lesson_plan)
        difficulty = request.difficulty_override or ("medium" if len(request.subtopics) >= 4 else "easy")
        metadata = Metadata(
            topic=request.topic,
            estimated_duration=f"{max(30, total_minutes)} minutes",
            difficulty=difficulty,
            model_trace=model_trace(),
        )
        package_payload = {
            "learning_objectives": [item.to_dict() for item in learning_objectives],
            "lesson_plan": [item.to_dict() for item in lesson_plan],
            "slides": [item.to_dict() for item in slide_items],
            "mcqs": [item.to_dict() for item in mcq_items],
            "quiz": [item.to_dict() for item in quiz_items],
            "metadata": metadata.to_dict(),
        }
        validation = self.validator.validate("package", package_payload, {"request": request})
        if validation.needs_revision:
            repaired = repair_package(package_payload, {"request": request})
            package_payload = repaired
            validation = self.validator.validate("package", package_payload, {"request": request})
        if validation.needs_revision:
            raise RuntimeError(f"final deck failed validation: {validation.issues}")
        return InteractiveDeck(
            learning_objectives=learning_objectives,
            lesson_plan=lesson_plan,
            slides=slide_items,
            mcqs=mcq_items,
            quiz=quiz_items,
            metadata=Metadata(**package_payload["metadata"]),
        )

    def _persist_output_artifacts(
        self,
        result: PipelineResult,
        request: TopicRequest,
        stage_outputs: dict[str, Any],
    ) -> None:
        output_dir = Path(self.config.output_root) / result.job_id
        output_dir.mkdir(parents=True, exist_ok=True)
        deck = result.deck.to_dict()
        cost_record = build_run_cost_record(result.job_id, result.checkpoints)
        artifacts = {
            "request.json": request.to_dict(),
            "learning_plan.json": stage_outputs.get("learning_plan", {}),
            "slides.json": {"slides": deck["slides"]},
            "mcqs.json": stage_outputs.get("mcqs", {}),
            "quiz.json": stage_outputs.get("quiz", {}),
            "deck.json": deck,
            "metrics_summary.json": result.to_dict()["metrics_summary"],
            "checkpoints.json": [checkpoint.to_dict() for checkpoint in result.checkpoints],
            "cost_per_run.json": cost_record,
        }
        for filename, payload in artifacts.items():
            (output_dir / filename).write_text(
                json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        write_cost_artifacts(self.config.output_root, result.job_id, cost_record)
        if self.artifact_store is not None:
            stored_artifacts = {
                filename: ("application/json", json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False))
                for filename, payload in artifacts.items()
            }
            stored_artifacts["cost_breakdown.csv"] = ("text/csv", render_cost_breakdown_csv(cost_record))
            self.artifact_store.save_artifacts(result.job_id, stored_artifacts)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_slide(item: dict[str, Any]) -> dict[str, Any]:
    linked_los = item.get("linked_los")
    if not isinstance(linked_los, list):
        linked_lo = str(item.get("linked_lo", "")).strip()
        linked_los = [linked_lo] if linked_lo else []
    teaching_explanation = str(item.get("teaching_explanation", "")).strip()
    if not teaching_explanation:
        content = item.get("content")
        if isinstance(content, list):
            teaching_explanation = "\n".join(str(line).strip() for line in content if str(line).strip())
    return {
        "slide_id": item["slide_id"],
        "slide_type": str(item.get("slide_type") or ("overview" if not linked_los else "concept")),
        "title": item["title"],
        "linked_los": [str(lo_id).strip() for lo_id in linked_los if str(lo_id).strip()],
        "teaching_explanation": teaching_explanation,
        "formulas": _string_list(item.get("formulas")),
        "examples": _string_list(item.get("examples")),
        "misconceptions": _string_list(item.get("misconceptions")),
        "checkpoints": _string_list(item.get("checkpoints")),
    }


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _summarize_checkpoints(checkpoints: list[StageCheckpoint]) -> dict[str, Any]:
    stage_summaries: list[dict[str, Any]] = []
    total_prompt_tokens = 0
    total_completion_tokens = 0
    total_validator_prompt_tokens = 0
    total_validator_completion_tokens = 0
    total_estimated_cost_usd = 0.0
    total_validator_estimated_cost_usd = 0.0
    total_latency_ms = 0

    for checkpoint in checkpoints:
        metrics = checkpoint.metrics
        total_prompt_tokens += metrics.prompt_tokens
        total_completion_tokens += metrics.completion_tokens
        total_validator_prompt_tokens += metrics.validator_prompt_tokens
        total_validator_completion_tokens += metrics.validator_completion_tokens
        total_estimated_cost_usd += metrics.estimated_cost_usd
        total_validator_estimated_cost_usd += metrics.validator_estimated_cost_usd
        total_latency_ms += metrics.latency_ms
        stage_summaries.append(
            {
                "stage_name": checkpoint.stage_name,
                "model_name": checkpoint.model_name,
                "latency_ms": metrics.latency_ms,
                "prompt_tokens": metrics.prompt_tokens,
                "completion_tokens": metrics.completion_tokens,
                "total_tokens": metrics.total_tokens,
                "estimated_cost_usd": metrics.estimated_cost_usd,
                "validator_model": metrics.validator_model,
                "validator_escalated": metrics.validator_escalated,
                "validator_prompt_tokens": metrics.validator_prompt_tokens,
                "validator_completion_tokens": metrics.validator_completion_tokens,
                "validator_total_tokens": metrics.validator_total_tokens,
                "validator_estimated_cost_usd": metrics.validator_estimated_cost_usd,
                "retry_count": metrics.retry_count,
                "repaired": metrics.repaired,
            }
        )

    cost_record = build_run_cost_record("", checkpoints)
    return {
        "stage_count": len(checkpoints),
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
