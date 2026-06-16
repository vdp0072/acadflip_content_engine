from __future__ import annotations


CODE_MODEL_NAME = "code"

STAGE_MODELS = {
    "learning_plan": "gpt-5.2",
    "slides": "gpt-5.2",
    "mcqs": "gpt-4.1-mini",
    "quiz": "gpt-4.1-mini",
    "package": CODE_MODEL_NAME,
}

VALIDATOR_MODEL = "gpt-5.4-mini"
ESCALATION_MODEL = "gpt-5.4"


def model_trace() -> dict[str, str]:
    return dict(STAGE_MODELS)
