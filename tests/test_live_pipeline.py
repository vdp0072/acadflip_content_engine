from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

from acadflip_content_api.env import load_env_file
from acadflip_content_api.llm import (
    DeterministicStructuredProvider,
    OpenAIResponsesStructuredProvider,
    OpenAIStageValidator,
    StageGeneration,
)
from acadflip_content_api.model_config import ESCALATION_MODEL
from acadflip_content_api.pipeline import GenerationPipeline, PipelineConfig


load_env_file()
_LIVE_OPENAI_TESTS_ENABLED = os.getenv("ACADFLIP_ENABLE_LIVE_OPENAI_TESTS", "").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
_OPENAI_API_KEY_PRESENT = bool(os.getenv("OPENAI_API_KEY", "").strip())


@unittest.skipUnless(
    _LIVE_OPENAI_TESTS_ENABLED and _OPENAI_API_KEY_PRESENT,
    "Set ACADFLIP_ENABLE_LIVE_OPENAI_TESTS=1 and OPENAI_API_KEY to run live OpenAI integration tests.",
)
class LivePipelineTests(unittest.TestCase):
    def test_live_pipeline_completes_end_to_end(self) -> None:
        request = {
            "topic": "Second Law of Thermodynamics",
            "subtopics": [
                "Kelvin-Planck Statement",
                "Clausius Statement",
                "Entropy",
                "Irreversibility",
                "Heat Engines",
            ],
            "target_audience": "2nd year Mechanical Engineering",
        }

        with tempfile.TemporaryDirectory(prefix="acadflip_live_pipeline_test_") as tmp:
            with patch.dict(os.environ, {"OPENAI_TIMEOUT_SECONDS": os.getenv("OPENAI_TIMEOUT_SECONDS", "180")}, clear=False):
                pipeline = GenerationPipeline(
                    provider=OpenAIResponsesStructuredProvider.from_env(),
                    llm_validator=OpenAIStageValidator.from_env(),
                    checkpoint_store=None,
                    config=PipelineConfig(checkpoint_root=tmp, output_root=f"{tmp}/output"),
                )
                result = pipeline.generate(request)

        deck = result.deck.to_dict()
        self.assertEqual(result.job_record.state, "completed")
        self.assertEqual(result.job_record.completed_stages, ["learning_plan", "slides", "mcqs", "quiz", "package"])
        self.assertEqual(deck["metadata"]["topic"], request["topic"])
        self.assertGreaterEqual(len(deck["learning_objectives"]), 4)
        self.assertLessEqual(len(deck["learning_objectives"]), 8)
        self.assertGreater(len(deck["slides"]), 0)
        self.assertGreater(len(deck["mcqs"]), 0)
        self.assertGreaterEqual(len(deck["quiz"]), 5)

        stage_metrics = {checkpoint.stage_name: checkpoint.metrics for checkpoint in result.checkpoints}
        self.assertIn("learning_plan", stage_metrics)
        self.assertIn("slides", stage_metrics)
        self.assertIn("mcqs", stage_metrics)
        self.assertIn("quiz", stage_metrics)
        self.assertIn("package", stage_metrics)
        self.assertGreater(stage_metrics["learning_plan"].validator_total_tokens, 0)
        self.assertGreater(stage_metrics["slides"].validator_total_tokens, 0)
        self.assertGreater(stage_metrics["mcqs"].validator_total_tokens, 0)
        self.assertGreater(stage_metrics["quiz"].validator_total_tokens, 0)
        self.assertIsNone(stage_metrics["package"].validator_model)

    def test_live_pipeline_triggers_validator_escalation_on_bad_slides(self) -> None:
        class BadSlidesProvider(DeterministicStructuredProvider):
            def generate(self, stage_name, request, context, model_name, validator_feedback=None):
                generated = super().generate(stage_name, request, context, model_name, validator_feedback)
                if stage_name == "slides":
                    payload = {
                        "slides": [
                            {
                                "slide_id": "S1",
                                "slide_type": "concept",
                                "title": "Cooking pasta",
                                "linked_los": [context["lo_ids"][0]],
                                "teaching_explanation": "Boil water, add salt, and serve with sauce.",
                                "formulas": [],
                                "examples": ["Use a pot of water."],
                                "misconceptions": ["Do not overcook noodles."],
                                "checkpoints": ["Name one pasta ingredient."],
                            },
                            {
                                "slide_id": "S2",
                                "slide_type": "concept",
                                "title": "Baking bread",
                                "linked_los": [context["lo_ids"][1]],
                                "teaching_explanation": "Mix flour, knead dough, and bake until golden.",
                                "formulas": [],
                                "examples": ["Use yeast and flour."],
                                "misconceptions": ["Do not skip proofing."],
                                "checkpoints": ["Name one bread ingredient."],
                            },
                        ]
                    }
                    return StageGeneration(
                        payload=payload,
                        raw_text="bad slides",
                        model_name=model_name,
                        prompt=generated.prompt,
                        prompt_tokens=generated.prompt_tokens,
                        completion_tokens=generated.completion_tokens,
                        estimated_cost_usd=generated.estimated_cost_usd,
                    )
                return generated

        request = {
            "topic": "Second Law of Thermodynamics",
            "subtopics": [
                "Kelvin-Planck Statement",
                "Clausius Statement",
                "Entropy",
                "Irreversibility",
                "Heat Engines",
            ],
            "target_audience": "2nd year Mechanical Engineering",
        }

        with tempfile.TemporaryDirectory(prefix="acadflip_live_escalation_test_") as tmp:
            with patch.dict(
                os.environ,
                {"OPENAI_TIMEOUT_SECONDS": os.getenv("OPENAI_TIMEOUT_SECONDS", "180")},
                clear=False,
            ):
                pipeline = GenerationPipeline(
                    provider=BadSlidesProvider(),
                    llm_validator=OpenAIStageValidator.from_env(),
                    checkpoint_store=None,
                    config=PipelineConfig(checkpoint_root=tmp, output_root=f"{tmp}/output", escalation_model=ESCALATION_MODEL),
                )
                result = pipeline.generate(request)

        slide_checkpoint = next(cp for cp in result.checkpoints if cp.stage_name == "slides")
        self.assertTrue(slide_checkpoint.metrics.validator_escalated)
        self.assertEqual(slide_checkpoint.metrics.validator_model, ESCALATION_MODEL)
        self.assertEqual(result.job_record.state, "completed")


if __name__ == "__main__":
    unittest.main()
