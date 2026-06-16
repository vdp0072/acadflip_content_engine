from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .models import TopicRequest


STAGE_MAX_OUTPUT_TOKENS = {
    "learning_plan": 1500,
    "slides": 8000,
    "mcqs": 3200,
    "quiz": 1600,
    "package": 800,
}

GENERATION_PROMPTS = {
    "learning_plan": (
        "Generate a compact learning outline and learning plan with 4 to 6 learning objectives "
        "and 4 to 8 lesson-plan sections. Organize the supplied topic and subtopics into a logical sequence "
        "from prerequisites to core concepts to applications. "
        "Align the content to the audience level, topic, subtopics, and any supplied source material. "
        "Keep objective text and lesson-plan section names concise; do not expand into lecture notes here. "
    ),
    "slides": (
        "Generate a concise text-only slide deck for self-paced learning. "
        "The deck should explain central concepts clearly without producing long lecture-note paragraphs. "
        "Map slide content to the supplied learning objectives and lesson plan. "
        "Return 1 overview slide, 1 concept or worked-example slide per learning objective, and 1 summary/checkpoint slide. "
        "Do not exceed 8 slides total. "
        "Each slide should contain: title, a compact teaching explanation, key formulas/definitions where relevant, "
        "at most one worked example or mini-example, at most one common misconception, and one brief learner checkpoint where useful. "
        "Use slide_type to identify overview, concept, worked_example, checkpoint, or summary slides. "
        "Use linked_los as a list; overview slides may link to multiple learning objectives, while concept and example slides "
        "should link to the specific learning objective they teach. "
        "Prefer clarity, conceptual buildup, and engineering-student-friendly explanations. "
        "Do not include diagram hints, visual directions, image prompts, or non-text asset instructions. "
        "Do not repeat earlier concepts unnecessarily. Each slide must logically follow the previous section. "
        "Maintain consistent terminology throughout. "
    ),
    "mcqs": (
        "Generate strong multiple-choice questions with exactly four answer options, one correct option, and a clear explanation. "
        "Use non-trivial distractors and keep the questions aligned to the learning objectives. "
    ),
    "quiz": "Generate short-answer quiz questions with mixed difficulty and no unnecessary duplication. ",
    "package": (
        "Merge the provided stage outputs into a final interactive deck package with metadata. "
        "Do not invent new content unless necessary for consistency. "
    ),
}

DEFAULT_GENERATION_PROMPT = "Return only JSON that matches the provided schema."
VALIDATOR_PROMPT = (
    "You are validating the {stage_name} stage of an educational content pipeline. "
    "Check for conceptual clarity, redundancy, coverage gaps, and alignment to the request. "
    "Return a concise JSON review only."
)
VALIDATOR_STAGE_RUBRICS = {
    "slides": (
        "Slide-specific rubric: verify the deck follows the learning arc from overview/prerequisites to core concepts, "
        "worked examples, checkpoints, and summary/application. Check that overview slides use linked_los appropriately, "
        "concept/example slides map to the right learning objective, and no introductory slide is incorrectly mapped only "
        "to a late LO. Require high-density notes-style explanations, formulas/definitions where relevant, examples, "
        "misconceptions, and checkpoints. Reject visual directions, diagram hints, image prompts, and thin bullet-only slides."
    ),
    "learning_plan": (
        "Learning-plan rubric: verify the supplied topic and subtopics are sequenced from prerequisites to core concepts "
        "to applications, with 4 to 8 clear learning objectives and coherent lesson-plan links."
    ),
    "mcqs": (
        "MCQ rubric: verify each question has one unambiguous correct answer, plausible distractors, a useful explanation, "
        "and alignment to a valid learning objective."
    ),
    "quiz": (
        "Quiz rubric: verify short-answer questions cover the learning objectives, mix difficulty levels, and avoid redundancy."
    ),
}
ESCALATION_REVIEW_PROMPT = " This is an escalation review for a high-severity issue."
SOURCE_MATERIAL_INSTRUCTIONS = [
    "Use the provided source material to align terminology and emphasis.",
    "Prefer details and examples drawn from the supplied notes when they are relevant.",
    "Do not ignore the source material when it conflicts with generic topic knowledge.",
]


@dataclass(slots=True)
class PromptRequest:
    instructions: str
    user_text: str
    max_output_tokens: int


def build_stage_prompt_request(
    stage_name: str,
    request: TopicRequest,
    context: dict[str, Any],
    validator_feedback: list[str] | None,
) -> PromptRequest:
    request_payload = {
        "request": prompt_request_dict(request),
        "context": prompt_context_for_stage(stage_name, context),
        "validator_feedback": validator_feedback or [],
    }
    user_payload = request_payload
    if stage_name == "slides":
        user_payload = {
            "request": prompt_request_dict(request),
            "slide_context": build_slide_context(context),
            "validator_feedback": validator_feedback or [],
        }

    feedback_text = "\n".join(f"- {issue}" for issue in validator_feedback or []) or "- none"
    stage_prompt = GENERATION_PROMPTS.get(stage_name)
    if stage_prompt is None:
        return PromptRequest(
            instructions=DEFAULT_GENERATION_PROMPT,
            user_text=json.dumps(user_payload, ensure_ascii=True, indent=2),
            max_output_tokens=800,
        )

    instructions = (
        stage_prompt
        + source_material_text(context)
        + f"Validator feedback:\n{feedback_text}\n"
        + DEFAULT_GENERATION_PROMPT
    )
    return PromptRequest(
        instructions=instructions,
        user_text=json.dumps(user_payload, ensure_ascii=True, indent=2),
        max_output_tokens=STAGE_MAX_OUTPUT_TOKENS[stage_name],
    )


def build_review_prompt_request(
    stage_name: str,
    request: TopicRequest,
    payload: dict[str, Any],
    context: dict[str, Any],
    issues: list[str] | None,
    escalated: bool,
) -> PromptRequest:
    request_payload = {
        "request": prompt_request_dict(request),
        "payload": payload,
        "context": prompt_context_for_stage(stage_name, context),
        "issues": issues or [],
        "escalated": escalated,
    }
    issue_text = "\n".join(f"- {item}" for item in issues or []) or "- none"
    instructions = VALIDATOR_PROMPT.format(stage_name=stage_name)
    stage_rubric = VALIDATOR_STAGE_RUBRICS.get(stage_name)
    if stage_rubric:
        instructions += f"\n{stage_rubric}"
    if escalated:
        instructions += ESCALATION_REVIEW_PROMPT
    instructions += f"\nPrior issues:\n{issue_text}"
    return PromptRequest(
        instructions=instructions,
        user_text=json.dumps(request_payload, ensure_ascii=True, indent=2),
        max_output_tokens=900,
    )


def source_material_text(context: dict[str, Any]) -> str:
    source_material = context.get("source_material")
    if not isinstance(source_material, dict) or not source_material:
        return ""

    parts: list[str] = ["Source material guidance:"]
    lecture_notes = str(source_material.get("lecture_notes", "")).strip()
    reference_material = str(source_material.get("reference_material", "")).strip()
    if lecture_notes:
        parts.append(f"Lecture notes excerpt:\n{lecture_notes}")
    if reference_material:
        parts.append(f"Reference material excerpt:\n{reference_material}")
    instructions = source_material.get("instructions", [])
    if isinstance(instructions, list) and instructions:
        parts.append("Source usage rules:")
        parts.extend(f"- {str(item).strip()}" for item in instructions if str(item).strip())
    return "\n".join(parts) + "\n"


def json_safe_context(context: dict[str, Any]) -> dict[str, Any]:
    safe: dict[str, Any] = {}
    for key, value in context.items():
        if key == "request" and hasattr(value, "to_dict"):
            safe[key] = value.to_dict()
        elif hasattr(value, "to_dict"):
            safe[key] = value.to_dict()
        else:
            safe[key] = value
    return safe


def prompt_request_dict(request: TopicRequest) -> dict[str, Any]:
    return {
        "topic": request.topic,
        "subtopics": request.subtopics,
        "target_audience": request.target_audience,
        "difficulty_override": request.difficulty_override,
    }


def prompt_context_for_stage(stage_name: str, context: dict[str, Any]) -> dict[str, Any]:
    safe = json_safe_context(context)
    safe.pop("source_material", None)
    if stage_name == "slides":
        return {}
    return safe


def build_slide_context(context: dict[str, Any]) -> dict[str, Any]:
    learning_objectives = context.get("learning_objectives", [])
    lesson_plan = context.get("lesson_plan", [])
    return {
        "learning_objectives": learning_objectives,
        "lesson_plan": lesson_plan,
        "objective_count": len(learning_objectives),
        "lesson_plan_count": len(lesson_plan),
        "deck_style": "compact_self_paced_learning_deck",
        "max_slides": min(8, len(learning_objectives) + 2 if learning_objectives else 6),
        "slide_requirements": [
            "Explain central concepts clearly and compactly",
            "Use teaching_explanation, not only bullets",
            "Include formulas/definitions where relevant",
            "Include at most one worked example or mini-example per slide",
            "Mention at most one common misconception where useful",
            "Add one learner checkpoint where useful",
            "Use linked_los as a list and map overview slides to multiple LOs when appropriate",
            "Do not include diagram hints or visual asset directions",
        ],
        "slide_targets": [
            {
                "lo_id": lo.get("id"),
                "topic": lo.get("text"),
                "expected_slide_span": ["concept_or_worked_example"],
            }
            for lo in learning_objectives
            if isinstance(lo, dict)
        ],
        "progression_summary": build_progression_summary(learning_objectives, lesson_plan),
        "continuity_guardrails": [
            "No repetition of earlier concepts",
            "Must logically follow previous section",
            "Maintain consistent terminology",
        ],
    }


def build_progression_summary(learning_objectives: list[Any], lesson_plan: list[Any]) -> list[str]:
    summaries: list[str] = []
    for index, item in enumerate(lesson_plan, start=1):
        if not isinstance(item, dict):
            continue
        section = str(item.get("section", "")).strip()
        linked_los = item.get("linked_los", [])
        lo_texts = []
        for lo in learning_objectives:
            if isinstance(lo, dict) and lo.get("id") in linked_los:
                lo_texts.append(str(lo.get("text", "")).strip())
        summary = f"Section {index}: {section}"
        if lo_texts:
            summary += f" | links to: {', '.join(lo_texts)}"
        summaries.append(summary)
    return summaries
