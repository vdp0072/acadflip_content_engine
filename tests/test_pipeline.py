from __future__ import annotations

import tempfile
import unittest
import csv
import json
from pathlib import Path

from acadflip_content_api.checkpoints import FileCheckpointStore
from acadflip_content_api.llm import (
    DeterministicStructuredProvider,
    LLMResponseParseError,
    NoOpLLMStageValidator,
    OpenAIProviderConfig,
    OpenAIResponsesStructuredProvider,
    StageGeneration,
)
from acadflip_content_api.model_config import CODE_MODEL_NAME, ESCALATION_MODEL, STAGE_MODELS, model_trace
from acadflip_content_api.pipeline import GenerationPipeline, PipelineConfig
from acadflip_content_api.prompts import build_stage_prompt_request
from acadflip_content_api.validation import StageValidator, ValidationResult, repair_learning_plan


class CountingProvider(DeterministicStructuredProvider):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []

    def generate(self, stage_name, request, context, model_name, validator_feedback=None):
        self.calls.append(stage_name)
        return super().generate(stage_name, request, context, model_name, validator_feedback)


class InvalidLearningPlanProvider(DeterministicStructuredProvider):
    def generate(self, stage_name, request, context, model_name, validator_feedback=None):
        generated = super().generate(stage_name, request, context, model_name, validator_feedback)
        if stage_name == "learning_plan":
            return StageGeneration(
                payload={"learning_objectives": [{"id": "LO1", "text": "", "taxonomy_level": "bad"}], "lesson_plan": []},
                raw_text="broken",
                model_name=model_name,
                prompt=generated.prompt,
                prompt_tokens=generated.prompt_tokens,
                completion_tokens=generated.completion_tokens,
                estimated_cost_usd=generated.estimated_cost_usd,
            )
        return generated


class InvalidSlidesProvider(DeterministicStructuredProvider):
    def generate(self, stage_name, request, context, model_name, validator_feedback=None):
        generated = super().generate(stage_name, request, context, model_name, validator_feedback)
        if stage_name == "slides":
            return StageGeneration(
                payload={
                    "slides": [
                        {
                            "slide_id": "",
                            "title": "",
                            "content": [],
                            "linked_lo": "BAD",
                        }
                    ]
                },
                raw_text="broken",
                model_name=model_name,
                prompt=generated.prompt,
                prompt_tokens=generated.prompt_tokens,
                completion_tokens=generated.completion_tokens,
                estimated_cost_usd=generated.estimated_cost_usd,
            )
        return generated


class FlakyQuizProvider(DeterministicStructuredProvider):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []
        self.fail_quiz_once = True

    def generate(self, stage_name, request, context, model_name, validator_feedback=None):
        self.calls.append(stage_name)
        if stage_name == "quiz" and self.fail_quiz_once:
            self.fail_quiz_once = False
            raise RuntimeError("quiz stage unavailable")
        return super().generate(stage_name, request, context, model_name, validator_feedback)


class FlakyParseProvider(DeterministicStructuredProvider):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []
        self.fail_learning_plan_once = True

    def generate(self, stage_name, request, context, model_name, validator_feedback=None):
        self.calls.append(stage_name)
        if stage_name == "learning_plan" and self.fail_learning_plan_once:
            self.fail_learning_plan_once = False
            raise LLMResponseParseError(
                stage_name="learning_plan",
                model_name=model_name,
                response_kind="generation",
                raw_text_length=32831,
                finish_reason="length",
            )
        return super().generate(stage_name, request, context, model_name, validator_feedback)


class FlakySlidesParseProvider(DeterministicStructuredProvider):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, list[str]]] = []
        self.fail_slides_once = True

    def generate(self, stage_name, request, context, model_name, validator_feedback=None):
        self.calls.append((stage_name, list(validator_feedback or [])))
        if stage_name == "slides" and self.fail_slides_once:
            self.fail_slides_once = False
            raise LLMResponseParseError(
                stage_name="slides",
                model_name=model_name,
                response_kind="generation",
                raw_text_length=31271,
                finish_reason="incomplete",
            )
        return super().generate(stage_name, request, context, model_name, validator_feedback)


class UnrecoverableLearningPlanValidator(StageValidator):
    def validate(self, stage_name: str, payload: dict[str, object], context: dict[str, object]):
        result = super().validate(stage_name, payload, context)
        if stage_name != "learning_plan":
            return result
        issues = list(result.issues)
        issues.append("learning objective text must include ESSENTIAL")
        return ValidationResult(True, "high", issues)


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = FileCheckpointStore(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _pipeline(self, provider=None):
        return GenerationPipeline(
            provider=provider or DeterministicStructuredProvider(),
            llm_validator=NoOpLLMStageValidator(),
            checkpoint_store=self.store,
            config=PipelineConfig(checkpoint_root=self.tmp.name, output_root=f"{self.tmp.name}/output"),
        )

    def test_happy_path_generates_valid_deck(self):
        pipeline = self._pipeline()
        result = pipeline.generate(
            {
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
        )

        deck = result.deck.to_dict()
        self.assertEqual(deck["metadata"]["topic"], "Second Law of Thermodynamics")
        self.assertGreaterEqual(len(deck["learning_objectives"]), 4)
        self.assertGreaterEqual(len(deck["slides"]), 4)
        self.assertNotIn("diagram_hint", deck["slides"][0])
        self.assertEqual(deck["slides"][0]["slide_type"], "overview")
        self.assertIsInstance(deck["slides"][0]["linked_los"], list)
        self.assertIn("teaching_explanation", deck["slides"][0])
        self.assertGreaterEqual(len(deck["mcqs"]), 4)
        self.assertEqual(len(deck["quiz"]), 5)

    def test_result_includes_metrics_summary(self):
        pipeline = self._pipeline()
        result = pipeline.generate(
            {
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
        )

        result_dict = result.to_dict()
        summary = result_dict["metrics_summary"]
        self.assertEqual(summary["stage_count"], 5)
        self.assertGreater(summary["total_prompt_tokens"], 0)
        self.assertGreater(summary["total_completion_tokens"], 0)
        self.assertEqual(len(summary["stages"]), 5)
        self.assertEqual([stage["stage_name"] for stage in summary["stages"]], [
            "learning_plan",
            "slides",
            "mcqs",
            "quiz",
            "package",
        ])
        self.assertGreaterEqual(summary["total_latency_ms"], 0)

    def test_repair_fixes_invalid_learning_plan(self):
        pipeline = self._pipeline(InvalidLearningPlanProvider())
        result = pipeline.generate(
            {
                "topic": "Entropy",
                "subtopics": ["Entropy", "Irreversibility", "Heat Transfer", "State Functions"],
                "target_audience": "2nd year Mechanical Engineering",
            }
        )
        deck = result.deck.to_dict()
        self.assertGreaterEqual(len(deck["learning_objectives"]), 4)
        self.assertEqual(deck["learning_objectives"][0]["id"], "LO1")
        self.assertTrue(deck["lesson_plan"])

    def test_parse_failure_is_retried_for_learning_plan(self):
        provider = FlakyParseProvider()
        pipeline = self._pipeline(provider)
        result = pipeline.generate(
            {
                "topic": "Entropy",
                "subtopics": ["Entropy", "Irreversibility", "Heat Transfer", "State Functions"],
                "target_audience": "2nd year Mechanical Engineering",
            },
            job_id="job-parse-retry",
        )

        self.assertEqual(result.job_record.state, "completed")
        self.assertGreaterEqual(provider.calls.count("learning_plan"), 2)
        self.assertIsNotNone(self.store.load_stage("job-parse-retry", "learning_plan"))

    def test_slides_parse_retry_adds_compaction_feedback(self):
        provider = FlakySlidesParseProvider()
        pipeline = self._pipeline(provider)
        result = pipeline.generate(
            {
                "topic": "Entropy",
                "subtopics": ["Entropy", "Irreversibility", "Heat Transfer", "State Functions"],
                "target_audience": "2nd year Mechanical Engineering",
            },
            job_id="job-slides-parse-retry",
        )

        self.assertEqual(result.job_record.state, "completed")
        slide_calls = [feedback for stage, feedback in provider.calls if stage == "slides"]
        self.assertEqual(len(slide_calls), 2)
        self.assertEqual(slide_calls[0], [])
        self.assertTrue(any("smaller complete JSON" in item for item in slide_calls[1]))

    def test_repair_fixes_invalid_slides_payload(self):
        pipeline = self._pipeline(InvalidSlidesProvider())
        result = pipeline.generate(
            {
                "topic": "Entropy",
                "subtopics": ["Entropy", "Irreversibility", "Heat Transfer", "State Functions"],
                "target_audience": "2nd year Mechanical Engineering",
            }
        )
        deck = result.deck.to_dict()
        slide_checkpoint = next(cp for cp in result.checkpoints if cp.stage_name == "slides")
        self.assertTrue(slide_checkpoint.repaired)
        self.assertGreaterEqual(len(deck["slides"]), 4)
        self.assertTrue(all(isinstance(slide["linked_los"], list) for slide in deck["slides"]))
        self.assertTrue(any(slide["slide_type"] == "overview" for slide in deck["slides"]))
        self.assertTrue(all("diagram_hint" not in slide for slide in deck["slides"]))

    def test_output_artifacts_are_persisted(self):
        pipeline = self._pipeline()
        result = pipeline.generate(
            {
                "topic": "Entropy",
                "subtopics": ["Entropy", "Irreversibility", "Heat Transfer", "State Functions"],
                "target_audience": "2nd year Mechanical Engineering",
            },
            job_id="artifact-job",
        )

        output_dir = Path(self.tmp.name) / "output" / result.job_id
        self.assertTrue((output_dir / "deck.json").is_file())
        self.assertTrue((output_dir / "slides.json").is_file())
        self.assertTrue((output_dir / "learning_plan.json").is_file())
        self.assertTrue((output_dir / "metrics_summary.json").is_file())
        self.assertTrue((output_dir / "cost_per_run.json").is_file())
        self.assertTrue((output_dir / "cost_breakdown.csv").is_file())
        self.assertTrue((Path(self.tmp.name) / "output" / "cost_per_run.csv").is_file())
        self.assertTrue((Path(self.tmp.name) / "output" / "cost_breakdown.csv").is_file())

        cost_record = json.loads((output_dir / "cost_per_run.json").read_text(encoding="utf-8"))
        self.assertEqual(cost_record["job_id"], result.job_id)
        self.assertIn("timestamp_utc", cost_record)
        self.assertIn("cost_per_run_usd", cost_record)
        self.assertIn("breakdown", cost_record)
        self.assertEqual(cost_record["cost_status"], "complete")
        self.assertEqual(cost_record["missing_model_rates"], [])
        self.assertGreater(cost_record["cost_per_run_usd"], 0)
        self.assertGreater(len(cost_record["breakdown"]), 0)
        self.assertEqual(
            {
                "model",
                "input_tokens",
                "output_tokens",
                "input_cost_usd",
                "output_cost_usd",
                "total_cost_usd",
            }
            - set(cost_record["breakdown"][0]),
            set(),
        )

        with (Path(self.tmp.name) / "output" / "cost_per_run.csv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(rows[-1]["job_id"], result.job_id)
        self.assertEqual(rows[-1]["cost_status"], "complete")
        with (output_dir / "cost_breakdown.csv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(rows[-1]["job_id"], result.job_id)
        self.assertIn("usage_type", rows[-1])
        self.assertIn("input_cost_usd", rows[-1])
        self.assertIn("output_cost_usd", rows[-1])
        with (Path(self.tmp.name) / "output" / "cost_breakdown.csv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(rows[-1]["job_id"], result.job_id)
        self.assertIn("timestamp_utc", rows[-1])

    def test_resume_reuses_cached_stages(self):
        provider = CountingProvider()
        pipeline = self._pipeline(provider)
        request = {
            "topic": "Heat Engines",
            "subtopics": ["Efficiency", "Work Output", "Thermal Reservoirs", "Cycle Analysis"],
            "target_audience": "2nd year Mechanical Engineering",
        }
        first = pipeline.generate(request, job_id="job-1")
        first_call_count = len(provider.calls)
        second = pipeline.generate(request, job_id="job-1")
        self.assertEqual(first.job_id, second.job_id)
        self.assertEqual(first.deck.to_dict(), second.deck.to_dict())
        self.assertEqual(first_call_count, len(provider.calls))

    def test_dependency_invalidation_recomputes_downstream_stages(self):
        provider = CountingProvider()
        pipeline = self._pipeline(provider)
        base_request = {
            "topic": "Thermodynamic Cycles",
            "subtopics": ["Cycle A", "Cycle B", "Cycle C", "Cycle D"],
            "target_audience": "2nd year Mechanical Engineering",
        }
        first = pipeline.generate(base_request, job_id="job-2")
        initial_hashes = dict(first.job_record.stage_hashes)
        provider.calls.clear()

        updated_request = {
            "topic": "Thermodynamic Cycles",
            "subtopics": ["Cycle A", "Cycle B", "Cycle C", "Cycle E"],
            "target_audience": "2nd year Mechanical Engineering",
        }
        second = pipeline.generate(updated_request, job_id="job-2")

        self.assertIn("learning_plan", provider.calls)
        self.assertIn("slides", provider.calls)
        self.assertIn("mcqs", provider.calls)
        self.assertIn("quiz", provider.calls)
        self.assertNotIn("package", provider.calls)
        self.assertNotEqual(initial_hashes["learning_plan"], second.job_record.stage_hashes["learning_plan"])
        self.assertNotEqual(initial_hashes["slides"], second.job_record.stage_hashes["slides"])
        self.assertNotEqual(initial_hashes["package"], second.job_record.stage_hashes["package"])
        self.assertNotEqual(first.deck.to_dict(), second.deck.to_dict())

    def test_partial_failure_resume_reuses_completed_stage_checkpoints(self):
        provider = FlakyQuizProvider()
        pipeline = self._pipeline(provider)
        request = {
            "topic": "Entropy",
            "subtopics": ["Entropy", "Irreversibility", "Heat Transfer", "State Functions"],
            "target_audience": "2nd year Mechanical Engineering",
        }

        with self.assertRaises(RuntimeError):
            pipeline.generate(request, job_id="job-failure-resume")

        self.assertIsNotNone(self.store.load_stage("job-failure-resume", "learning_plan"))
        self.assertIsNotNone(self.store.load_stage("job-failure-resume", "slides"))
        self.assertIsNotNone(self.store.load_stage("job-failure-resume", "mcqs"))
        self.assertIsNone(self.store.load_stage("job-failure-resume", "quiz"))

        provider.calls.clear()
        result = pipeline.generate(request, job_id="job-failure-resume")

        self.assertEqual(result.job_record.state, "completed")
        self.assertEqual(provider.calls, ["quiz"])

    def test_llm_validator_escalation_records_high_severity_review(self):
        provider = CountingProvider()

        class EscalatingValidator(NoOpLLMStageValidator):
            def __init__(self) -> None:
                self.calls: list[tuple[str, str, bool]] = []

            def review(self, stage_name, request, payload, context, model_name, issues=None, escalated=False):
                self.calls.append((stage_name, model_name, escalated))
                if escalated:
                    return super().review(stage_name, request, payload, context, model_name, issues, escalated)
                if stage_name == "slides":
                    from acadflip_content_api.llm import LLMValidationResult

                    return LLMValidationResult(
                        needs_revision=True,
                        severity="high",
                        issues=["slides need stronger conceptual linkage"],
                        summary="slides are too thin",
                        model_name=model_name,
                        prompt="review",
                        raw_text='{"needs_revision": true}',
                        prompt_tokens=3,
                        completion_tokens=7,
                        estimated_cost_usd=0.0,
                        escalated=False,
                    )
                return super().review(stage_name, request, payload, context, model_name, issues, escalated)

        validator = EscalatingValidator()
        pipeline = GenerationPipeline(
            provider=provider,
            llm_validator=validator,
            checkpoint_store=self.store,
            config=PipelineConfig(checkpoint_root=self.tmp.name, output_root=f"{self.tmp.name}/output"),
        )
        result = pipeline.generate(
            {
                "topic": "Entropy",
                "subtopics": ["Entropy", "Irreversibility", "Heat Transfer", "State Functions"],
                "target_audience": "2nd year Mechanical Engineering",
            }
        )

        self.assertEqual(result.job_record.state, "completed")
        slide_checkpoint = next(cp for cp in result.checkpoints if cp.stage_name == "slides")
        self.assertTrue(slide_checkpoint.metrics.validator_escalated)
        self.assertEqual(slide_checkpoint.metrics.validator_model, ESCALATION_MODEL)
        self.assertTrue(any(call[0] == "slides" and call[2] for call in validator.calls))

    def test_retry_exhaustion_raises_for_unrecoverable_learning_plan(self):
        provider = DeterministicStructuredProvider()
        pipeline = GenerationPipeline(
            provider=provider,
            llm_validator=NoOpLLMStageValidator(),
            checkpoint_store=self.store,
            validator=UnrecoverableLearningPlanValidator(),
            config=PipelineConfig(checkpoint_root=self.tmp.name, output_root=f"{self.tmp.name}/output", max_retries=0),
        )

        with self.assertRaises(RuntimeError) as ctx:
            pipeline.generate(
                {
                    "topic": "Entropy",
                    "subtopics": ["Entropy", "Irreversibility", "Heat Transfer", "State Functions"],
                    "target_audience": "2nd year Mechanical Engineering",
                },
                job_id="job-retry-exhaustion",
            )

        self.assertIn("learning_plan failed validation after 0 retries", str(ctx.exception))
        self.assertIsNone(self.store.load_stage("job-retry-exhaustion", "learning_plan"))


class ModelConfigTests(unittest.TestCase):
    def test_quality_first_model_allocation(self):
        self.assertEqual(STAGE_MODELS["learning_plan"], "gpt-5.2")
        self.assertEqual(STAGE_MODELS["slides"], "gpt-5.2")
        self.assertEqual(STAGE_MODELS["mcqs"], "gpt-4.1-mini")
        self.assertEqual(STAGE_MODELS["quiz"], "gpt-4.1-mini")
        self.assertEqual(STAGE_MODELS["package"], CODE_MODEL_NAME)
        self.assertEqual(model_trace()["package"], CODE_MODEL_NAME)


class RepairTests(unittest.TestCase):
    def test_repair_learning_plan_builds_complete_stage(self):
        from acadflip_content_api.models import TopicRequest

        request = TopicRequest(
            topic="Thermodynamics",
            subtopics=["Entropy", "Heat Engines"],
            target_audience="2nd year Mechanical Engineering",
        )
        repaired = repair_learning_plan({"learning_objectives": [], "lesson_plan": []}, request, ["broken"])
        self.assertGreaterEqual(len(repaired["learning_objectives"]), 4)
        self.assertGreaterEqual(len(repaired["lesson_plan"]), 4)


class PromptContractTests(unittest.TestCase):
    def test_slides_prompt_uses_compact_context_without_source_material_duplication(self):
        from acadflip_content_api.models import TopicRequest

        request = TopicRequest(
            topic="Second Law of Thermodynamics",
            subtopics=["Kelvin-Planck Statement", "Clausius Statement", "Entropy", "Irreversibility"],
            target_audience="2nd year Mechanical Engineering",
            lecture_notes="L" * 2000,
            reference_material="R" * 2000,
        )
        context = {
            "request": request,
            "source_material": {
                "lecture_notes": "L" * 1000,
                "reference_material": "R" * 1000,
                "instructions": ["Use source material."],
            },
            "learning_objectives": [
                {"id": "LO1", "text": "Explain the Kelvin-Planck statement.", "taxonomy_level": "understand"},
                {"id": "LO2", "text": "Explain the Clausius statement.", "taxonomy_level": "understand"},
                {"id": "LO3", "text": "Apply entropy balances.", "taxonomy_level": "apply"},
                {"id": "LO4", "text": "Analyze irreversibility.", "taxonomy_level": "analyze"},
            ],
            "lesson_plan": [
                {"section": "Second Law statements", "linked_los": ["LO1", "LO2"], "duration_min": 15},
                {"section": "Entropy and irreversibility", "linked_los": ["LO3", "LO4"], "duration_min": 20},
            ],
        }

        prompt = build_stage_prompt_request("slides", request, context, None)
        payload = json.loads(prompt.user_text)

        self.assertNotIn("context", payload)
        self.assertIn("slide_context", payload)
        self.assertNotIn("lecture_notes", payload["request"])
        self.assertNotIn("reference_material", payload["request"])
        self.assertEqual(payload["slide_context"]["max_slides"], 6)
        self.assertLess(len(prompt.user_text), 5000)

    def test_openai_slide_schema_caps_slide_and_list_counts(self):
        provider = OpenAIResponsesStructuredProvider(OpenAIProviderConfig(api_key="test"))
        schema = provider._slides_schema()
        slide_schema = schema["properties"]["slides"]
        slide_item = slide_schema["items"]["properties"]

        self.assertEqual(slide_schema["maxItems"], 8)
        self.assertEqual(slide_item["examples"]["maxItems"], 1)
        self.assertEqual(slide_item["misconceptions"]["maxItems"], 1)
        self.assertEqual(slide_item["checkpoints"]["maxItems"], 1)

    def test_local_validator_rejects_oversized_slide_payload(self):
        payload = {
            "slides": [
                {
                    "slide_id": f"S{index}",
                    "slide_type": "concept",
                    "title": "Title",
                    "linked_los": ["LO1"],
                    "teaching_explanation": "Explanation",
                    "formulas": [],
                    "examples": ["one", "two"],
                    "misconceptions": [],
                    "checkpoints": [],
                }
                for index in range(1, 10)
            ]
        }
        result = StageValidator().validate("slides", payload, {"lo_ids": ["LO1"]})

        self.assertTrue(result.needs_revision)
        self.assertIn("slides must contain no more than 8 slides", result.issues)
        self.assertTrue(any("examples has too many entries" in issue for issue in result.issues))


if __name__ == "__main__":
    unittest.main()
