from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .models import ALLOWED_DIFFICULTIES, ALLOWED_SLIDE_TYPES, ALLOWED_TAXONOMY_LEVELS, TopicRequest


@dataclass(slots=True)
class ValidationResult:
    needs_revision: bool
    severity: str
    issues: list[str]


class StageValidator:
    def validate(self, stage_name: str, payload: dict[str, Any], context: dict[str, Any]) -> ValidationResult:
        if stage_name == "learning_plan":
            return self._validate_learning_plan(payload)
        if stage_name == "slides":
            return self._validate_slides(payload, context)
        if stage_name == "mcqs":
            return self._validate_mcqs(payload, context)
        if stage_name == "quiz":
            return self._validate_quiz(payload)
        if stage_name == "package":
            return self._validate_package(payload)
        return ValidationResult(False, "low", [])

    def _validate_learning_plan(self, payload: dict[str, Any]) -> ValidationResult:
        issues: list[str] = []
        los = payload.get("learning_objectives")
        lesson_plan = payload.get("lesson_plan")
        if not isinstance(los, list):
            issues.append("learning_objectives must be a list")
            los = []
        if not isinstance(lesson_plan, list):
            issues.append("lesson_plan must be a list")
            lesson_plan = []
        if not 4 <= len(los) <= 8:
            issues.append("learning_objectives count must be between 4 and 8")
        if len(los) > 6:
            issues.append("learning_objectives should be compact and contain no more than 6 objectives")
        if len(lesson_plan) > 8:
            issues.append("lesson_plan should contain no more than 8 sections")
        seen_ids: set[str] = set()
        for item in los:
            if not isinstance(item, dict):
                issues.append("each learning objective must be an object")
                continue
            lo_id = str(item.get("id", "")).strip()
            text = str(item.get("text", "")).strip()
            taxonomy = str(item.get("taxonomy_level", "")).strip().lower()
            if not lo_id:
                issues.append("learning objective id missing")
            if not text:
                issues.append(f"learning objective {lo_id or '?'} text missing")
            if len(text) > 180:
                issues.append(f"learning objective {lo_id or '?'} text too long")
            if taxonomy not in ALLOWED_TAXONOMY_LEVELS:
                issues.append(f"learning objective {lo_id or '?'} taxonomy level invalid")
            if lo_id in seen_ids:
                issues.append(f"duplicate learning objective id {lo_id}")
            seen_ids.add(lo_id)

        lo_ids = {item.get("id") for item in los if isinstance(item, dict)}
        for item in lesson_plan:
            if not isinstance(item, dict):
                issues.append("each lesson plan item must be an object")
                continue
            section = str(item.get("section", "")).strip()
            linked_los = item.get("linked_los")
            duration = item.get("duration_min")
            if not section:
                issues.append("lesson plan section missing")
            if len(section) > 180:
                issues.append(f"lesson plan item {section[:40] or '?'} section too long")
            if not isinstance(linked_los, list) or not linked_los:
                issues.append(f"lesson plan item {section or '?'} must link to at least one LO")
            elif not set(linked_los).issubset(lo_ids):
                issues.append(f"lesson plan item {section or '?'} references unknown LO ids")
            if not isinstance(duration, int) or duration <= 0:
                issues.append(f"lesson plan item {section or '?'} duration invalid")

        severity = "high" if any("invalid" in issue or "missing" in issue for issue in issues) else "low"
        return ValidationResult(bool(issues), severity, issues)

    def _validate_slides(self, payload: dict[str, Any], context: dict[str, Any]) -> ValidationResult:
        issues: list[str] = []
        slides = payload.get("slides")
        lo_ids = set(context.get("lo_ids", []))
        if not isinstance(slides, list) or not slides:
            issues.append("slides must be a non-empty list")
            slides = []
        if len(slides) > 8:
            issues.append("slides must contain no more than 8 slides")
        for item in slides:
            if not isinstance(item, dict):
                issues.append("each slide must be an object")
                continue
            slide_id = str(item.get("slide_id", "")).strip()
            slide_type = str(item.get("slide_type", "")).strip()
            title = str(item.get("title", "")).strip()
            linked_los = item.get("linked_los")
            teaching_explanation = str(item.get("teaching_explanation", "")).strip()
            if not slide_id:
                issues.append("slide_id missing")
            if slide_type not in ALLOWED_SLIDE_TYPES:
                issues.append(f"slide {slide_id or '?'} slide_type invalid")
            if not title:
                issues.append(f"slide {slide_id or '?'} title missing")
            if len(title) > 120:
                issues.append(f"slide {slide_id or '?'} title too long")
            if not teaching_explanation:
                issues.append(f"slide {slide_id or '?'} teaching_explanation missing")
            if len(teaching_explanation) > 700:
                issues.append(f"slide {slide_id or '?'} teaching_explanation too long")
            if not isinstance(linked_los, list):
                issues.append(f"slide {slide_id or '?'} linked_los must be a list")
                linked_los = []
            clean_linked_los = [str(lo_id).strip() for lo_id in linked_los if str(lo_id).strip()]
            if slide_type != "overview" and not clean_linked_los:
                issues.append(f"slide {slide_id or '?'} must link to at least one LO")
            if any(lo_id not in lo_ids for lo_id in clean_linked_los):
                issues.append(f"slide {slide_id or '?'} linked_los references unknown LO ids")
            for field_name in ("formulas", "examples", "misconceptions", "checkpoints"):
                value = item.get(field_name)
                if value is not None and (
                    not isinstance(value, list) or any(not isinstance(line, str) for line in value)
                ):
                    issues.append(f"slide {slide_id or '?'} {field_name} must be a list of strings")
                elif isinstance(value, list):
                    max_items = 3 if field_name == "formulas" else 1
                    if len(value) > max_items:
                        issues.append(f"slide {slide_id or '?'} {field_name} has too many entries")
        return ValidationResult(bool(issues), "medium" if issues else "low", issues)

    def _validate_mcqs(self, payload: dict[str, Any], context: dict[str, Any]) -> ValidationResult:
        issues: list[str] = []
        mcqs = payload.get("mcqs")
        lo_ids = set(context.get("lo_ids", []))
        if not isinstance(mcqs, list) or not mcqs:
            issues.append("mcqs must be a non-empty list")
            mcqs = []
        for item in mcqs:
            if not isinstance(item, dict):
                issues.append("each mcq must be an object")
                continue
            question = str(item.get("question", "")).strip()
            options = item.get("options")
            correct_option = str(item.get("correct_option", "")).strip()
            explanation = str(item.get("explanation", "")).strip()
            linked_lo = str(item.get("linked_lo", "")).strip()
            difficulty = str(item.get("difficulty", "")).strip().lower()
            if not question:
                issues.append("mcq question missing")
            if not isinstance(options, list) or len(options) != 4 or any(not str(option).strip() for option in options):
                issues.append(f"mcq '{question or '?'}' options must contain exactly 4 non-empty entries")
            if correct_option not in {"A", "B", "C", "D"}:
                issues.append(f"mcq '{question or '?'}' correct_option must be one of A/B/C/D")
            if not explanation:
                issues.append(f"mcq '{question or '?'}' explanation missing")
            if linked_lo not in lo_ids:
                issues.append(f"mcq '{question or '?'}' linked_lo is unknown")
            if difficulty not in ALLOWED_DIFFICULTIES:
                issues.append(f"mcq '{question or '?'}' difficulty invalid")
        return ValidationResult(bool(issues), "medium" if issues else "low", issues)

    def _validate_quiz(self, payload: dict[str, Any]) -> ValidationResult:
        issues: list[str] = []
        quiz = payload.get("quiz")
        if not isinstance(quiz, list) or not 5 <= len(quiz) <= 8:
            issues.append("quiz must contain between 5 and 8 questions")
            quiz = []
        difficulties: set[str] = set()
        for item in quiz:
            if not isinstance(item, dict):
                issues.append("each quiz item must be an object")
                continue
            question = str(item.get("question", "")).strip()
            sample_answer = str(item.get("sample_answer", "")).strip()
            difficulty = str(item.get("difficulty", "")).strip().lower()
            if not question:
                issues.append("quiz question missing")
            if not sample_answer:
                issues.append(f"quiz question '{question or '?'}' sample_answer missing")
            if difficulty not in ALLOWED_DIFFICULTIES:
                issues.append(f"quiz question '{question or '?'}' difficulty invalid")
            else:
                difficulties.add(difficulty)
        if quiz and len(difficulties) < 2:
            issues.append("quiz should mix at least two difficulty levels")
        return ValidationResult(bool(issues), "medium" if issues else "low", issues)

    def _validate_package(self, payload: dict[str, Any]) -> ValidationResult:
        issues: list[str] = []
        required = ("learning_objectives", "lesson_plan", "slides", "mcqs", "quiz", "metadata")
        for key in required:
            if key not in payload:
                issues.append(f"missing required field: {key}")
        metadata = payload.get("metadata")
        if not isinstance(metadata, dict):
            issues.append("metadata must be an object")
        else:
            for key in ("topic", "estimated_duration", "difficulty"):
                if not str(metadata.get(key, "")).strip():
                    issues.append(f"metadata.{key} missing")
        if not issues:
            learning_plan_result = self._validate_learning_plan(
                {
                    "learning_objectives": payload.get("learning_objectives"),
                    "lesson_plan": payload.get("lesson_plan"),
                }
            )
            issues.extend(f"package learning_plan: {issue}" for issue in learning_plan_result.issues)
            lo_ids = [
                item.get("id")
                for item in payload.get("learning_objectives", [])
                if isinstance(item, dict) and item.get("id")
            ]
            context = {"lo_ids": lo_ids}
            slides_result = self._validate_slides({"slides": payload.get("slides")}, context)
            issues.extend(f"package slides: {issue}" for issue in slides_result.issues)
            mcqs_result = self._validate_mcqs({"mcqs": payload.get("mcqs")}, context)
            issues.extend(f"package mcqs: {issue}" for issue in mcqs_result.issues)
            quiz_result = self._validate_quiz({"quiz": payload.get("quiz")})
            issues.extend(f"package quiz: {issue}" for issue in quiz_result.issues)
        return ValidationResult(bool(issues), "high" if issues else "low", issues)


def _safe_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, list) else []


def repair_learning_plan(payload: dict[str, Any], request: TopicRequest, issues: list[str]) -> dict[str, Any]:
    repaired = dict(payload)
    subtopics = request.subtopics or [request.topic]
    objective_count = min(8, max(4, len(subtopics)))
    taxonomy_cycle = ["understand", "apply", "analyze", "evaluate", "remember", "create"]

    learning_objectives = []
    for index in range(objective_count):
        label = subtopics[index % len(subtopics)]
        learning_objectives.append(
            {
                "id": f"LO{index + 1}",
                "text": f"Explain {label.lower()} in the context of {request.topic.lower()}",
                "taxonomy_level": taxonomy_cycle[index % len(taxonomy_cycle)],
            }
        )

    lesson_plan = []
    for index, objective in enumerate(learning_objectives, start=1):
        lesson_plan.append(
            {
                "section": f"Section {index}: {objective['text']}",
                "linked_los": [objective["id"]],
                "duration_min": 10 if index < len(learning_objectives) else 15,
            }
        )

    repaired["learning_objectives"] = learning_objectives
    repaired["lesson_plan"] = lesson_plan
    return repaired


def repair_slides(payload: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    lo_ids = list(context.get("lo_ids", []))
    learning_objectives = {
        str(item.get("id")): str(item.get("text", "")).strip()
        for item in _safe_list(context.get("learning_objectives"))
        if isinstance(item, dict) and item.get("id")
    }
    repaired_slides = []
    source_slides = _safe_list(payload.get("slides"))
    if not lo_ids:
        lo_ids = ["LO1", "LO2", "LO3", "LO4"]
    if not source_slides:
        source_slides = [{} for _ in lo_ids]
    repaired_slides.append(
        {
            "slide_id": "S1",
            "slide_type": "overview",
            "title": "Module overview and learning path",
            "linked_los": lo_ids,
            "teaching_explanation": "This overview connects the module learning objectives and previews the conceptual path.",
            "formulas": [],
            "examples": [],
            "misconceptions": [],
            "checkpoints": ["Identify which learning objective each major section supports."],
        }
    )
    for index, lo_id in enumerate(lo_ids, start=1):
        source = source_slides[min(index - 1, len(source_slides) - 1)]
        objective_text = learning_objectives.get(lo_id) or f"Core concept for {lo_id}"
        repaired_slides.append(
            {
                "slide_id": f"S{index + 1}",
                "slide_type": "concept",
                "title": _clip(f"{lo_id}: {objective_text}", 120),
                "linked_los": [lo_id],
                "teaching_explanation": _clip(
                    f"Define and explain: {objective_text}",
                    700,
                ),
                "formulas": [],
                "examples": [_clip(f"Mini-example applying {objective_text.lower()}.", 260)],
                "misconceptions": [_clip(f"Clarify a common misconception related to {objective_text.lower()}.", 220)],
                "checkpoints": [_clip(f"Explain {lo_id}: {objective_text}", 180)],
            }
        )
    return {"slides": repaired_slides}


def _clip(value: str, max_chars: int) -> str:
    cleaned = value.strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 3].rstrip() + "..."


def repair_mcqs(payload: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    slides = _safe_list(context.get("slides"))
    lo_ids = list(context.get("lo_ids", []))
    if not lo_ids:
        lo_ids = ["LO1"]
    repaired_mcqs = []
    for index, lo_id in enumerate(lo_ids, start=1):
        slide_title = "the current topic"
        if slides:
            slide = slides[min(index - 1, len(slides) - 1)]
            slide_title = str(slide.get("title") or slide_title)
        repaired_mcqs.append(
            {
                "question": f"Which statement best applies to {slide_title.lower()}?",
                "options": [
                    "Correct concept statement",
                    "Partially related distractor",
                    "Common misconception",
                    "Unrelated distractor",
                ],
                "correct_option": "A",
                "explanation": f"{slide_title} is aligned with {lo_id}.",
                "linked_lo": lo_id,
                "difficulty": "medium" if index % 2 else "hard",
            }
        )
    return {"mcqs": repaired_mcqs}


def repair_quiz(payload: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    lo_ids = list(context.get("lo_ids", [])) or ["LO1"]
    repaired_quiz = []
    difficulties = ["easy", "medium", "hard"]
    for index in range(5):
        lo_id = lo_ids[index % len(lo_ids)]
        difficulty = difficulties[index % len(difficulties)]
        repaired_quiz.append(
            {
                "question": f"Short answer prompt {index + 1} for {lo_id}",
                "sample_answer": f"A concise explanation for {lo_id}",
                "difficulty": difficulty,
                "linked_lo": lo_id,
            }
        )
    return {"quiz": repaired_quiz}


def repair_package(payload: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    repaired = dict(payload)
    request: TopicRequest = context["request"]
    lesson_plan = _safe_list(payload.get("lesson_plan"))
    total_minutes = sum(item.get("duration_min", 0) for item in lesson_plan if isinstance(item, dict))
    difficulty = request.difficulty_override or ("medium" if len(request.subtopics) >= 4 else "easy")
    repaired["metadata"] = {
        "topic": request.topic,
        "estimated_duration": f"{max(30, total_minutes)} minutes",
        "difficulty": difficulty,
        "model_trace": payload.get("metadata", {}).get("model_trace", {}),
        "schema_version": "1.0",
    }
    return repaired
